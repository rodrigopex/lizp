"""Check each staged ISA in its own interpreter so imports cannot cross modes."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from experiment import HERE, prepare


class ArrayCompiler(unittest.TestCase):
    def test_lowerings(self):
        for mode in ("native", "indexed", "places", "records"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                prepare(root, plans=True, arrays=mode)
                subprocess.run([sys.executable, "-I", "-S", "-B", __file__, root, mode], check=True)


def check(root, mode):
    sys.path.insert(0, str(root))
    from compile_places import Schema, compile_body, isa, pkg, ENTRY, WORD
    from experiment import discover, export

    api, _ = discover(root, None, False, mode == "records")
    schema = export(root, root, api, True, True, arrays=mode)
    case = unittest.TestCase()
    case.assertEqual(Schema.parse(schema.render()), schema)
    if mode == "records":
        check_records(root, schema, case)
    with case.assertRaises(ValueError):
        Schema.parse(schema.render().replace("u16 8", "u16 9"))
    for shape in (["array", "u16", 7], ["array", "i16", 8], ["*", "u16"]):
        next(pair for pair in api["types"]["struct sensor_sample"][1:] if pair[0] == "history")[1] = shape
        with case.assertRaisesRegex(ValueError, "history shape"):
            export(root, root, api, True, True, arrays=mode)

    text = (HERE / "history.lizp").read_text()
    program = compile_body(schema, text)
    case.assertEqual((program.resources.stack_cells, program.resources.fuel,
                      program.resources.scratch_bytes), (3, 8, 103))
    case.assertEqual(isa.assemble(isa.disassemble(program.code)), program.code)
    case.assertEqual(len(program.imports), 4 if mode == "native" else 2)
    read = compile_body(schema, (HERE / "read.lizp").read_text())
    if mode != "native":
        case.assertEqual(read.rows[1], bytes((WORD, 0, schema.history, 8, 0, pkg.Type.U16, 1)))
        case.assertEqual(program.rows[-1][-1], 2)  # No reload of the stored value.
        op = "ALOAD" if mode == "indexed" else "LOAD"
        case.assertEqual(read.code, isa.assemble(f"LOAD 0\n{op} 1\nHALT"))
        with case.assertRaises(pkg.AnalysisError):
            pkg.analyze_code_resources(isa.assemble(f"PUSH bool true\n{op} 1\nHALT"),
                                       (WORD, WORD), (), ENTRY.id, ENTRY.profile, ENTRY.signature, indexed={1})
    for old, new in (("history dst", "history src"), ("history src", "history index"),
                     ("probe.index index", "probe.index src"), ("history dst", "history missing")):
        with case.assertRaises(ValueError):
            compile_body(schema, text.replace(old, new))
    with case.assertRaisesRegex(ValueError, "unavailable array"):
        compile_body(Schema(1, 2, 3, 1, 1, 2, True, True), (HERE / "read.lizp").read_text())


def check_records(root, schema, case):
    from compile_places import Schema, compile_body, isa, pkg, ENTRY, WORD
    from experiment import discover, export
    source = (HERE / "channel.lizp").read_text()
    program = compile_body(schema, source)
    case.assertEqual(program.resources.stack_cells, 2)
    case.assertEqual(program.resources.fuel, 13)
    case.assertEqual(program.code[:8], isa.assemble("LOAD 0\nNATIVE 0\nENTER 4"))
    case.assertEqual(isa.disassemble(program.code).count("ENTER"), 1)
    # Direct member access and renamed slots designate the same places.
    direct = source.replace("(min (sensor-sample-id src) maximum)",
                            "(min (sensor-sample-id src) (channel-limit channel))")
    case.assertEqual(compile_body(schema, direct).encode(), program.encode())
    for old, new in (("channels dst", "channels src"), ("setf duty", "setf maximum"),
                     ("setf duty", "setf enabled"), ("maximum limit", "maximum unknown"),
                     ("maximum limit", "duty limit"), ("apply channel", "apply src"),
                     ("apply channel", "apply duty"), ("if enabled", "if duty"),
                     ("probe.index index", "sensor-sample-calibration src")):
        with case.assertRaises((ValueError, pkg.AnalysisError)):
            compile_body(schema, source.replace(old, new))
    with case.assertRaises(pkg.AnalysisError):
        pkg.analyze_code_resources(isa.assemble("PUSH bool false\nENTER 4\nLOAD 0\nLEAVE\nHALT"),
                                   (WORD,), (), ENTRY.id, ENTRY.profile, ENTRY.signature)
    for old, new in (("readonly", "writable"), (":source 3", ":source 4"), ("bool", "u16")):
        with case.assertRaises(ValueError):
            Schema.parse(schema.render().replace(old, new))
    api, _ = discover(root, None, True, True)
    case.assertEqual(export(root, root, api, True, True, arrays="records"), schema)
    next(pair for pair in api["types"]["struct channel"][1:] if pair[0] == "duty")[1] = "i16"
    with case.assertRaisesRegex(ValueError, "channel shape"):
        export(root, root, api, True, True, arrays="records")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[2] in ("native", "indexed", "places", "records"):
        check(Path(sys.argv[1]), sys.argv[2])
    else:
        unittest.main()
