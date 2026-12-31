"""Golden packages and source-level boundaries for the BVMF trial."""
from pathlib import Path
import tempfile
import unittest

from experiment import HERE, discover, export, prepare


class TextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        prepare(cls.root, plans=True)
        import compile_places
        import text_plan
        cls.compiler = compile_places
        cls.text = text_plan
        api, _ = discover(cls.root, None, False)
        cls.schema = export(cls.root, cls.root, api, True, True, text_mode=True)
        cls.report = (HERE / "report.lizp").read_text()
        cls.notice = (HERE / "notice.lizp").read_text()

    def compile(self, source):
        return self.compiler.compile_body(self.schema, source)

    def test_typed_report(self):
        program = self.compile(self.report)
        self.assertEqual(program.encode()[:4], b"BVMF")
        self.assertEqual(program.imports, (self.text.FORMAT, self.text.DISPLAY))
        self.assertEqual(program.code[:2], bytes((8, self.text.BUFFER_PLAN)))
        self.assertEqual(program.code[-2:], b"\x09\x00")
        self.assertEqual(program.text[:3], bytes((24, 64, 5)))
        self.assertEqual((program.resources.fuel, program.resources.stack_cells), (9, 2))
        self.assertEqual(program.encode(), self.compile(self.report.replace("~a: ~a", "%u: %d")).encode())
        self.assertNotEqual(program.encode()[18:50],
                            self.compile(self.report.replace("Sensor", "Probe!")).encode()[18:50])

    def test_literal_is_not_a_format(self):
        image = self.compile(self.notice)
        self.assertEqual(image.local_count, 0)
        self.assertEqual(image.imports, (self.text.CONSTANT,))
        self.assertEqual(image.text[5:], b"Alarme: 100% ~a C\0")
        self.assertEqual(image.code, bytes.fromhex("07000000"))
        self.assertEqual(self.text.literal(""), bytes(3))
        self.assertEqual(len(self.text.literal("x" * 127)), 130)
        for value in ("x" * 128, "a\0b", "\x80"):
            with self.assertRaises(ValueError):
                self.text.literal(value)

    def test_limits_include_terminator_and_ascii_only(self):
        self.assertEqual(self.text.format_plan("~a: ~a", 5)[1], 5)
        for fmt, size in (("~a: ~a", 4), ("~a\xb0~a", 8), ("%u%d", 2), ("~a", 8), ("%d%u", 8),
                          ("%n%d", 8), ("~a~a~a", 8), ("%u%d%", 8), ("~a\0~a", 8)):
            with self.subTest(fmt=fmt), self.assertRaises(ValueError):
                self.text.format_plan(fmt, size)
        self.assertIn(b"%~", self.text.format_plan("%u%%~~%d", 5))

    def test_reject_ungranted_or_mistyped_objects(self):
        for old, new in (("buffer 64", "buffer 65"), ("buffer 64", "buffer 0"),
                         ("temperature sample", "id sample"), ("temperature sample", "temperature dst"),
                         ("id sample", "temperature sample"), ("id sample", "history sample"),
                         ("display.text message", "display.text dst"),
                         ("format message", "format sample")):
            with self.subTest(change=new), self.assertRaises(ValueError):
                self.compile(self.report.replace(old, new))
        manifest = self.schema.render()
        for old, new in (("buffer 5", "buffer 0"), ("i32", "u32"), ("bool 16", "bool 17")):
            with self.assertRaises(ValueError):
                self.compiler.Schema.parse(manifest.replace(old, new))
        api, _ = discover(self.root, None, True)
        field = next(row for row in api["types"]["struct sensor_sample"][1:] if row[0] == "temperature")
        field[1] = "u32"
        with self.assertRaisesRegex(ValueError, "signed 32-bit"):
            export(self.root, self.root, api, True, True, text_mode=True)


if __name__ == "__main__":
    unittest.main()
