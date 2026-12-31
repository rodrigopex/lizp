import tempfile
import unittest
from pathlib import Path

from run import HERE, INDIVIDUAL, SMALL, declarations, generate, lower, read, unpack


class BankTests(unittest.TestCase):
    def setUp(self):
        self.forms = [unpack(f) for f in read((HERE / "workload.lizp").read_text())]
        self.types = [f for f in self.forms if f[0] == "defctype"]
        _, self.fields = declarations(self.types)
        self.bodies = {name: body for kind, name, *body in self.forms if kind == "behavior"}

    def test_lexical_peaks(self):
        def peak(name, groups):
            return dict(lower(self.bodies[name], groups, self.fields)[1])

        self.assertEqual(peak("reuse", INDIVIDUAL), {0: 1, 1: 1})
        self.assertEqual(peak("reuse", (SMALL,)), {0: 1})
        self.assertEqual(peak("tune", INDIVIDUAL), {0: 1, 1: 2})
        self.assertEqual(peak("tune", (SMALL,)), {0: 3})

    def test_explicit_capacity_too_small(self):
        self.forms = [f for f in self.forms if f[0] != "vm"]
        self.forms.append(["vm", "reserved", ":registers", [["sample", 1]]])
        with tempfile.TemporaryDirectory() as out:
            with self.assertRaisesRegex(ValueError, "sample requires 2, provisioned 1"):
                generate(Path(out), "reserved", self.forms)

    def test_bad_field_and_escape(self):
        for source in ("(let ((s (make-sample 1))) (calibration-offset s))",
                       "(let ((s (make-sample 1))) (sample-humidity s)) (sample-humidity s)"):
            with self.assertRaisesRegex(ValueError, "invalid field access"):
                lower([unpack(f) for f in read(source)], INDIVIDUAL, self.fields)


if __name__ == "__main__":
    unittest.main()
