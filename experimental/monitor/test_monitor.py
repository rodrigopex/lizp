from dataclasses import replace
from pathlib import Path
import subprocess
import tempfile
import unittest

from run import HERE, MEMORY, UNIFIED, discover, provision, setup, typed


class MonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        setup(cls.root)
        import policy
        cls.policy = policy
        cls.machine = (HERE / "machine.lizp").read_text()
        cls.source = (HERE / "factory.lizp").read_text()
        api, _ = discover(cls.root, None, False)
        cls.contract, cls.image = provision(cls.root, cls.root, api, cls.machine)

    def test_factory_and_update(self):
        program = self.policy.compile_policy(self.contract, self.source)
        update = self.policy.compile_policy(self.contract, (HERE / "update.lizp").read_text())
        self.assertEqual(program.encode(), self.image)
        self.assertEqual(self.image[:4], b"BVMF")
        self.assertNotEqual(update.code, program.code)
        self.assertEqual(update.rows[-1][2:6], (10).to_bytes(4, "little"))
        self.assertEqual((program.resources.stack_cells, program.resources.scratch_bytes,
                          program.resources.fuel), (2, 282, 24))
        self.assertEqual(self.policy.isa.assemble(self.policy.isa.disassemble(program.code)), program.code)

    def test_capacity(self):
        for limits in (dict(fuel=23), dict(stack=1), dict(scratch=281)):
            with self.subTest(limits=limits), self.assertRaisesRegex(ValueError, "capacity"):
                self.policy.compile_policy(replace(self.contract, **limits), self.source)
        api, flags = discover(self.root, None, False)
        cc, options, _ = typed.toolchain(self.root, None, "m3")
        for cap in (1, 512):
            provision(self.root, self.root, api, self.machine.replace("64)", f"64 :memory {cap})"))
            result = subprocess.run([cc, *options, *flags, "-I", UNIFIED, "-I", MEMORY,
                                     "-include", self.root / "profile.h", "-fsyntax-only", HERE / "monitor.c"],
                                    capture_output=True, text=True)
            if cap == 1:
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("monitor exceeds :memory", result.stderr)
            else:
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_bad_source(self):
        for old, new in (("alarm-count 0", "alarm-count -1"), ("alarm-count 0", "alarm-count 4294967296"),
                         ("copy-structure", "make-alarm"), ("sensor.calibrate adjusted", "sensor.calibrate reading"),
                         ("alarm.activate adjusted", "alarm.activate message"), ("buffer 64", "buffer 65"),
                         ("temperature ~a C", "temperature ~a \xb0C"), ("Alarm ~a", "Alarm %n"),
                         ("display.text message", "display.text adjusted"), ("incf alarm-count", "incf reading")):
            with self.subTest(change=new), self.assertRaises(ValueError):
                self.policy.compile_policy(self.contract, self.source.replace(old, new))

    def test_contract(self):
        for old, new in (("ascii-buffer 5", "ascii-buffer 4"), ("(copy 1)", "(copy 0)"),
                         ("const sensor-sample", "sensor-sample"), ("persistent u32", "persistent i32")):
            with self.subTest(change=new), self.assertRaises(ValueError):
                self.policy.Contract.parse(self.contract.render().replace(old, new))
        api, _ = discover(self.root, None, True)
        self.assertEqual(provision(self.root, self.root, api, self.machine), (self.contract, self.image))
        api["types"]["struct calibration"].append(["link", ["*", "u32"]])
        with self.assertRaisesRegex(ValueError, "copyable calibration"):
            provision(self.root, self.root, api, self.machine)


if __name__ == "__main__":
    unittest.main()
