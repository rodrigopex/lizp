import tempfile
import unittest
from pathlib import Path

from compare import generate
from lower import Calls, Diagnostic, read


class CallTests(unittest.TestCase):
    def lower(self, source):
        node, = read(source)
        return Calls(2, 4, False).body(node)

    def test_wrong_type_const_and_scalar_confusion(self):
        for call, reason in (
            ("reference-sample factory-calibration 1", "writable sample"),
            ("factory-calibration factory-calibration 1", "writable sample"),
            ("(aref samples 0) reference-sample 1", "expected calibration"),
            ("input factory-calibration 1", "bound object"),
            ("(aref samples input) factory-calibration reference-sample", "not a scalar"),
            ("(aref samples 4) factory-calibration 1", "outside vector"),
        ):
            with self.assertRaisesRegex(Diagnostic, reason):
                self.lower(f"(sensor.calibrate {call})")

    def test_authority_and_capacity(self):
        with self.assertRaisesRegex(Diagnostic, "ungranted"):
            self.lower("(let ((s (make-sample 1))) (sensor.calibrate s factory-calibration 1))")
        with self.assertRaisesRegex(Diagnostic, "bank exhausted"):
            self.lower("(let ((a (make-sample 0)) (b (make-sample 1)) (c (make-sample 2)))"
                       " (sensor.calibrate a factory-calibration 1))")

    def test_capture_and_reuse(self):
        body = self.lower("(let ((s (aref samples (probe.index input))))"
                          " (sensor.calibrate s factory-calibration 1)"
                          " (sensor.calibrate s factory-calibration 2))")
        self.assertEqual(body.count("probe.index"), 1)
        self.assertEqual(body.count("(call.vector selected-0 "), 2)

    def test_binding_cost_depends_on_distinct_imports_not_vector_length(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            fixed = generate(out, 16, 4, False)
            select = (out / "select.bin").read_bytes()
            self.assertEqual(fixed["distinct"].binding_slots - fixed["same"].binding_slots, 15)
            indexed = generate(out, 16, 256, True)
            self.assertEqual(indexed["distinct"].binding_slots, indexed["same"].binding_slots)
            self.assertEqual((out / "select.bin").read_bytes(), select)


if __name__ == "__main__":
    unittest.main()
