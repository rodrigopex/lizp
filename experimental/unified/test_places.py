"""Host-side source checks and wire goldens for the unified data trial."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from experiment import HERE, discover, export, prepare


class PlaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        prepare(root)
        import compile_places
        cls.compiler = compile_places
        cls.schemas = []
        for revision in (0, 1):
            out = root / str(revision)
            out.mkdir()
            api, _ = discover(out, None, revision)
            cls.schemas.append(export(root, out, api))
        cls.schema = cls.schemas[0]
        cls.source = (HERE / "transfer.lizp").read_text()

    def compile(self, text):
        return self.compiler.compile_body(self.schema, text)

    def test_wire(self):
        program = self.compile(self.source)
        self.assertEqual(program.code, bytes.fromhex("020100 020000 070000 030200 020200 00"))
        self.assertEqual([op.id for op in program.imports], [0x53544411])
        self.assertEqual(program.rows, (bytes.fromhex("02 02 01 02 03 00 00"),
                                        bytes.fromhex("02 00 03 00 00 04 01"),
                                        bytes.fromhex("02 01 03 00 00 04 03")))
        self.assertEqual(len(program.encode()), 112)
        nested = self.compile((HERE / "nested.lizp").read_text())
        self.assertEqual(nested.code, program.code)
        self.assertNotEqual(nested.rows, program.rows)
        self.assertNotEqual(nested.encode()[18:50], program.encode()[18:50])

    def test_only_required_locations(self):
        inspect = self.compile((HERE / "inspect.lizp").read_text())
        self.assertEqual(inspect.imports, ())
        self.assertEqual(len(inspect.rows), 2)
        self.assertEqual(inspect.rows[1][-1], self.compiler.READ)
        self.assertEqual(inspect.code, bytes.fromhex("020100 00"))

    def test_alias_preserves_rights_and_identity(self):
        body = self.source[self.source.index("(setf"):-2]
        prefix = self.source[:self.source.index("(setf")]
        for obj in ("src", "dst"):
            text = prefix + f"(let ((out {obj})) " + body.replace("dst", "out") + "))"
            if obj == "src":
                with self.assertRaisesRegex(ValueError, "const"):
                    self.compile(text)
            else:
                self.assertEqual(self.compile(text).encode(), self.compile(self.source).encode())
        nested = (HERE / "nested.lizp").read_text()
        with self.assertRaisesRegex(ValueError, "const"):
            self.compile(nested.replace("calibration target", "calibration reading"))

    def test_source_rejections(self):
        for old, new in (("(const sensor-sample)", "sensor-sample"),
                         ("(delta u32)", "(delta f32)"), ("(delta u32)", "delta"),
                         ("(delta u32)", "(src u32)"), ("transfer\n", "other\n"),
                         ("id dst", "id src"), ("id src", "id delta"),
                         ("id src", "temperature src"), ("(sensor-sample-id src)", "src"),
                         ("(sensor-sample-id dst)", "delta")):
            with self.subTest(change=new), self.assertRaises(ValueError):
                self.compile(self.source.replace(old, new))

    def test_manifest_and_history(self):
        self.assertEqual(*self.schemas)
        text = self.schema.render()
        for old, new in (("(const sensor-sample)", "sensor-sample"), ("u16", "i16"),
                         ("sensor-sample 2", "sensor-sample 1"),
                         ("id 3", "id 256"), ("inline-safe", "nonblocking"),
                         ("limits (192", "limits (193"), ("manifest 1", "manifest 2")):
            with self.subTest(change=new), self.assertRaises(ValueError):
                self.compiler.Schema.parse(text.replace(old, new))

    def test_local_contract_and_wire(self):
        schema = replace(self.schema, locals_enabled=True)
        self.assertEqual(self.compiler.Schema.parse(schema.render()), schema)
        self.assertEqual(self.compile(self.source).encode(),
                         self.compiler.compile_body(schema, self.source).encode())
        for name, mode in (("copy", 2), ("make", 1)):
            source = (HERE / f"{name}.lizp").read_text()
            with self.assertRaisesRegex(ValueError, "unavailable local"):
                self.compile(source)
            program = self.compiler.compile_body(schema, source)
            self.assertEqual(program.local_count, 1)
            self.assertEqual(program.rows[0][-2:], bytes((schema.nested, mode)))
            self.assertEqual(program.rows[1][1], 2)
            self.assertEqual(program.imports[-1], self.compiler.PUBLISH)
            self.assertEqual(program.rows[1][-1], 3 if name == "copy" else 2)
            # A discarded assignment does not need to read the result back.
            self.assertEqual(program.resources.fuel, 6 if name == "copy" else 4)
        self.assertEqual(self.compile(self.source).local_count, 0)

    def test_local_authority_and_lifetime(self):
        schema = replace(self.schema, locals_enabled=True)
        source = (HERE / "copy.lizp").read_text()
        for old, new in (("sensor-sample-calibration src", "sensor-sample-calibration dst"),
                         ("(sensor-sample-calibration src)", "src"),
                         ("(sensor.publish adjusted)", "adjusted"),
                         ("(sensor.publish adjusted)", "(sensor.publish (sensor-sample-calibration src))"),
                         ("(sensor.publish adjusted)", "(let ((other (make-calibration))) (sensor.publish other))"),
                         ("(adjusted (copy-structure", "(delta (copy-structure"),
                         ("(calibration-scale adjusted)", "(sensor-sample-id adjusted)")):
            with self.subTest(change=new), self.assertRaises(ValueError):
                self.compiler.compile_body(schema, source.replace(old, new))
        alias = source.replace("(sensor.publish adjusted)", "(let ((ref adjusted)) (sensor.publish ref))")
        self.assertEqual(self.compiler.compile_body(schema, alias).encode(),
                         self.compiler.compile_body(schema, source).encode())
        with self.assertRaises(ValueError):
            self.compiler.Schema.parse(schema.render().replace("source.calibration", "destination.calibration"))

    def test_reject_unreviewed_whole_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            api, _ = discover(root, None, False)
            api["types"]["struct calibration"].append(["link", ["*", "u32"]])
            with self.assertRaisesRegex(ValueError, "reviewed value type"):
                export(root, root, api, locals_enabled=True)

    def test_lexical_peak_and_defaults(self):
        schema = replace(self.schema, locals_enabled=True, scoped=True)
        self.assertEqual(self.compiler.Schema.parse(schema.render()), schema)
        source = (HERE / "scoped.lizp").read_text()
        program = self.compiler.compile_body(schema, source)
        self.assertEqual(program.local_count, 2)  # outer + either sibling
        self.assertEqual([row[1] for row in program.rows[1:]], [0, 2, 3])
        self.assertEqual((program.resources.instruction_count, program.resources.fuel), (23, 21))
        self.assertEqual(program.resources.scratch_bytes, 274)
        self.assertEqual(self.compiler.compile_body(schema, self.source).encode(),
                         self.compile(self.source).encode())
        # An alias sees the outer register, not a new zero-initialized one.
        alias = source.replace("(sensor.publish outer)", "(let ((a outer)) (sensor.publish a))")
        self.assertEqual(self.compiler.compile_body(schema, alias).encode(), program.encode())

    def test_scope_boundaries(self):
        schema = replace(self.schema, locals_enabled=True, scoped=True)
        source = (HERE / "scoped.lizp").read_text()
        for old, new in (("publish outer", "publish first"),
                         ("scale second", "scale first"),
                         (":scale delta", ":offset delta"),
                         (":scale delta", ":scale (calibration-scale first)"),
                         ("(calibration-scale first)", "(let ((third (make-calibration))) delta)"),
                         ("(make-calibration)", "(copy-structure outer)")):
            with self.subTest(change=new), self.assertRaises(ValueError):
                self.compiler.compile_body(schema, source.replace(old, new))


if __name__ == "__main__":
    unittest.main()
