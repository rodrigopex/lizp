import unittest

from places import Diagnostic, Lower, read, vector_contract, workload


class PlaceTests(unittest.TestCase):
    def lower(self, text):
        node, = read(text)
        return Lower({"samples": ("u8", 8), "channels": ("channel", 4)}).expr(
            node, {"input": "input"})

    def test_vectors(self):
        for expression, expected in (
            ("(length samples)", "8"),
            ("(array-dimension channels 0)", "4"),
            ("(array-rank samples)", "1"),
            ("(array-total-size channels)", "4"),
            ("(array-in-bounds-p samples 7)", "t"),
            ("(array-in-bounds-p samples -1)", "nil"),
            ("(array-in-bounds-p samples 8)", "nil"),
        ):
            self.assertEqual(self.lower(expression), expected)
        for shape in ("()", "(0)", "(-1)", "(t)", "(*)", "(1 2)", "(65536)"):
            form, = read(f"(defextern v (variable (array u8 {shape})))")
            with self.assertRaisesRegex(Diagnostic, "fixed nonempty"):
                vector_contract(form)

    def test_constant_indices(self):
        for index in ("-1", "8", "(+ 7 1)", "(length samples)"):
            for expression in ("(aref samples {})", "(setf (aref samples {}) 1)"):
                with self.assertRaisesRegex(Diagnostic, "index outside"):
                    self.lower(expression.format(index))
        self.assertEqual(self.lower("(aref samples (+ 4 3))"), "(samples.read 7)")

    def test_read_only_and_aggregate(self):
        for expression, reason in (
            ("(with-slots ((x limit)) (aref channels input) (setf x 1))", "read-only"),
            ("(setf (aref channels input) 1)", "whole C object"),
            ("(with-slots (duty duty) (aref channels 0) duty)", "duplicate alias"),
            ("(with-slots (duty) (aref channels 4) duty)", "index outside"),
            ("(with-slots (missing) (aref channels 0) missing)", "unknown slot"),
        ):
            with self.assertRaisesRegex(Diagnostic, reason):
                self.lower(expression)

    def test_single_evaluation(self):
        _, programs = workload()
        self.assertEqual(programs["adjust"].count("probe.index"), 1)
        self.assertEqual(programs["ordered"].count("probe.index"), 1)
        self.assertEqual(programs["ordered"].count("probe.value"), 1)

    def test_expansion_bounds(self):
        self.assertEqual(self.lower(
            "(dotimes (i (length samples)) (setf (aref samples i) input))"
        ).count("samples.write"), 8)
        for bound in ("input", "17", "-1"):
            with self.assertRaisesRegex(Diagnostic, "static bound"):
                self.lower(f"(dotimes (i {bound}) i)")
        with self.assertRaisesRegex(Diagnostic, "index outside"):
            self.lower("(dotimes (i 9) (aref samples i))")
        with self.assertRaisesRegex(Diagnostic, "expansion limit"):
            self.lower("(dotimes (i 16) " * 5 + "i" + ")" * 5)


if __name__ == "__main__":
    unittest.main()
