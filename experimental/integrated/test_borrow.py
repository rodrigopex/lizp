from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from borrow import HERE, compile_behavior, lower, parameters
from frontends.lizp.reader import read


def form(text):
    node, = read(text, "test.lizp")
    return node


ARGS = "((source (const sensor-sample)) (destination sensor-sample) (increment u32))"


def policy(body, args="src dst n", trait="transfer"):
    return lower(form(f"(behavior update ({args}) :requires {trait} {body})"),
                 "transfer", parameters(form(ARGS)))


class BorrowTests(unittest.TestCase):
    def test_lexical_aliases_keep_position_and_rights(self):
        write = "(setf (sensor-sample-id dst) (sensor-sample-id src))"
        alias = "(let ((x dst)) (let ((y x)) (setf (sensor-sample-id y) (sensor-sample-id src))))"
        self.assertEqual(policy(write), policy(alias))
        self.assertIn("(arg1.write-id (arg0.read-id))", policy(alias))
        self.assertIn("(arg0.read-id)", policy("(sensor-sample-id dst)", "dst src n"))

    def test_const_survives_alias_and_renaming(self):
        for body in ("(setf (sensor-sample-id src) n)",
                     "(let ((out src)) (setf (sensor-sample-id out) n))"):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "read-only"):
                policy(body)
        with self.assertRaisesRegex(ValueError, "read-only"):
            policy("(setf (sensor-sample-id dst) n)", "dst src n")

    def test_no_scalar_cast_escape_or_implicit_copy(self):
        for body in ("src", "(+ dst 1)", "(sensor-sample-id n)", "(setf dst src)",
                     "(defvar cached src)", "(let ((saved src)) saved)", "(arg1.write-id n)",
                     "(sensor-sample-valid src)", "(sensor-sample-id 0)"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                policy(body)

    def test_bad_signatures(self):
        for args in (ARGS.replace("const", "*"), ARGS.replace("sensor-sample", "calibration"),
                     ARGS.replace("destination", "source"), ARGS.replace("u32", "i32")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                parameters(form(args))
        for args in ("src dst", "src dst n extra", "src src n"):
            with self.subTest(args=args), self.assertRaises(ValueError):
                policy("1", args)
        with self.assertRaises(ValueError):
            policy("1", trait="another")

    def test_manifest_to_package(self):
        from run import generate
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            manifest = generate(out)
            source = out / "inline.lizp"
            source.write_text("(behavior transfer-id (s d n) :requires transfer "
                              "(setf (sensor-sample-id d) (+ (sensor-sample-id s) n)))")
            self.assertEqual(compile_behavior(manifest, source).data, (out / "transfer.bvm").read_bytes())
            manifest.write_text(manifest.read_text().replace("(destination sensor-sample)",
                                                            "(destination (const sensor-sample))"))
            with self.assertRaisesRegex(ValueError, "read-only"):
                compile_behavior(manifest, HERE / "transfer.lizp")


if __name__ == "__main__":
    unittest.main()
