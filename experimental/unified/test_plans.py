"""Run the generic ISA compiler in isolation from the other trial encodings."""
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from experiment import HERE, prepare


class PlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        prepare(cls.root, plans=True)
        # A separate interpreter prevents imports of another staged ISA.
        (cls.root / "compile_places.py").write_bytes((HERE / "compile_places.py").read_bytes())
        cls.source = (HERE / "state.lizp").read_text()

    def compile(self, source, *, state=True, error=None):
        (self.root / "input.lizp").write_text(source)
        script = """
import sys
sys.path.insert(0, '.')
from compile_places import *
schema = Schema(1, 2, 3, 1, 1, 2, True, True, sys.argv[1] == '1')
program = compile_body(Schema.parse(schema.render()), Path('input.lizp').read_text())
assert isa.assemble(isa.disassemble(program.code)) == program.code
sys.stdout.buffer.write(program.encode())
"""
        p = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", script, str(int(state))],
                           cwd=self.root, capture_output=True)
        if error:
            self.assertNotEqual(p.returncode, 0)
            self.assertIn(error, p.stderr.decode())
            return
        self.assertEqual(p.returncode, 0, p.stderr.decode())
        return p.stdout

    def test_generic_encoding(self):
        image = self.compile(self.source)
        self.assertEqual(image[:4], b"BVMG")
        length = struct.unpack_from("<H", image, 12)[0]
        # ENTER copy, LOAD delta, ENTER alarm; no object-specific opcode.
        self.assertEqual(image[-length:][:7], bytes.fromhex("08 01 02 00 00 08 02"))
        self.assertEqual(image[-2:], b"\x09\x00")  # LEAVE, HALT
        self.assertEqual(self.compile((HERE / "scoped.lizp").read_text(), state=False),
                         self.compile((HERE / "scoped.lizp").read_text()))

    def test_persistent_only_and_default_boundaries(self):
        prefix = self.source.split("  (let", 1)[0]
        for args, value in (("", 0), (" :scale 0", 0), (" :scale 65535", 65535)):
            image = self.compile(prefix.replace(" :scale 10", args) + " (calibration-scale config))")
            # The persistent initializer is not part of the invocation code.
            self.assertEqual(image[-4:], bytes.fromhex("02 01 00 00"))
            self.assertEqual(image[-11:-4], bytes((2, 4, 2)) + struct.pack("<H", value) + bytes((4, 1)))
            self.assertEqual(image[-12], 0xc0)  # persistent, no local slots

    def test_reject_invalid_state(self):
        for bad in ("-1", "65536", "delta", "t", "(sensor-sample-id src)"):
            with self.subTest(default=bad):
                self.compile(self.source.replace(":scale 10", ":scale " + bad), error="constant u16")
        self.compile(self.source, state=False, error="unsupported persistent")
        self.compile(self.source.replace("defvar config", "defvar src"), error="duplicate persistent")
        self.compile(self.source.replace("(make-calibration :scale 10)",
                                         "(copy-structure (sensor-sample-calibration src))"),
                     error="unsupported persistent")

    def test_typed_scope_rules(self):
        self.compile(self.source.replace("(alarm-code event)", "(calibration-scale event)"),
                     error="unavailable field")
        self.compile(self.source.replace("(alarm-code event)", "(sensor.publish event)"),
                     error="innermost local calibration")
        # Stay within the lexical depth limit so only the alarm bank is exhausted.
        prefix = self.source.split("  (let", 1)[0]
        self.compile(prefix + "(let ((a (make-alarm))) (let ((b (make-alarm))) delta)))",
                     error="alarm register unavailable")


if __name__ == "__main__":
    unittest.main()
