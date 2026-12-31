"""Host compiler, wire boundaries and production isolation checks."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from run import HERE, ROOT, prepare

DIRECT = "--slots" in sys.argv
if DIRECT:
    sys.argv.remove("--slots")


class TypedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.out = Path(temp.name).resolve()
        prepare(cls.out, direct=DIRECT)
        import compiler
        import fixtures
        cls.compiler = compiler
        fixtures.generate(cls.out, include_alternative=False)
        cls.text = (cls.out / "calibration.manifest").read_text()
        cls.interface = compiler.contract(cls.text)
        cls.image = (cls.out / "calibrate.bvm").read_bytes()

    def test_invalid_source(self):
        typed = "(a u16) (b f32) (c f32)"
        for params, expression, error in (
            ("(a u16) (b f32)", "b", "arity"),
            ("(a u16) (b f32) (b f32)", "b", "duplicate"),
            ("a b c", "b", "expected .name u16"),
            ("(a u16) b (c f32)", "b", "expected .name f32"),
            ("(a u16) (b u32) (c f32)", "c", "b: calibration requires f32, got u32"),
            ("(a f32) (b u16) (c f32)", "c", "a: calibration requires u16, got f32"),
            ("(a u16) (b f64) (c f32)", "c", "unsupported scalar"),
            (typed, "a", "result type"), (typed, "(+ a b)", "overload"),
            (typed, "(* b a)", "overload"), (typed, "(f32 c)", "overload"),
            (typed, "(unknown b)", "overload")):
            source = f"(behavior x ({params}) :requires calibration {expression})"
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, error):
                self.compiler.compile_body(self.interface, source)

    def test_f32_literal_and_order(self):
        source = "(behavior x ((a u16) (b f32) (c f32)) :requires calibration (+ (f32 2) c))"
        _, image, _ = self.compiler.compile_body(self.interface, source)
        pkg = self.compiler.pkg
        analysis = pkg.analyze(image, self.interface.limits)
        code = image[analysis.entries[0].code_offset:]
        prefix = b"" if DIRECT else bytes.fromhex("030200 030100 030000")
        self.assertEqual(code, prefix + bytes.fromhex("0103 00000040 020200 070000 00"))
        self.assertEqual(analysis.imports, (103,))

    def test_transfer_cost_and_renaming(self):
        source = ("(behavior another ((n u16) (gain f32) (bias f32)) :requires calibration "
                  "(+ (* (f32 n) gain) bias))")
        _, image, report = self.compiler.compile_body(self.interface, source)
        self.assertEqual(self.image, image)
        self.assertEqual((len(image), report.stack_cells, report.fuel, report.scratch_bytes),
                         (130, 2, 7, 82) if DIRECT else (139, 3, 10, 129))
        self.assertEqual(image[:4], b"BVMA" if DIRECT else b"BVMT")
        with self.assertRaisesRegex(ValueError, "unsupported typed manifest"):
            self.compiler.contract(self.text.replace("typed-manifest 2" if DIRECT else "typed-manifest 1",
                                                     "typed-manifest 1" if DIRECT else "typed-manifest 2"))

    def test_slot_boundary(self):
        if not DIRECT:
            self.assertEqual(self.image[-28:-19], bytes.fromhex("030200 030100 030000"))
            return
        pkg = self.compiler.pkg
        entry = self.interface.entry
        def analyze(text):
            return pkg.analyze_code_resources(self.compiler.isa.assemble(text),
                                              entry.signature.args + (pkg.Type.F32,), (),
                                              1, entry.profile, entry.signature)
        # The first non-argument slot is still writable, even with a stack
        # ceiling smaller than the arity. A STORE into a parameter is not.
        self.assertEqual(analyze("LOAD 1\nSTORE 3\nLOAD 3\nHALT").stack_cells, 1)
        for i in range(3):
            with self.subTest(slot=i), self.assertRaisesRegex(pkg.AnalysisError, "read-only"):
                analyze(f"LOAD {i}\nSTORE {i}\nLOAD 2\nHALT")
        with self.assertRaisesRegex(pkg.AnalysisError, "underflow"):
            analyze("DROP\nLOAD 1\nHALT")

    def test_capacity_and_all_truncations(self):
        pkg = self.compiler.pkg
        for n in range(len(self.image)):
            with self.subTest(size=n), self.assertRaises(pkg.AnalysisError):
                pkg.analyze(self.image[:n], self.interface.limits)
        report = pkg.analyze(self.image, self.interface.limits)
        body, = report.entries
        minimum = (len(self.image), body.stack_cells, len(report.slot_types), len(report.imports),
                   body.scratch_bytes, body.fuel)
        for i, value in enumerate(minimum):
            limits = [192, 4, 3, 4, 256, 24]
            limits[i] = value - 1
            text = self.text.replace("192 4 3 4 256 24", " ".join(map(str, limits)))
            with self.subTest(bounds=limits), self.assertRaises(pkg.AnalysisError):
                pkg.analyze(self.image, self.compiler.contract(text).limits)

    def test_production_vm_rejects_experimental_magic(self):
        core = [ROOT / "core" / f"{n}.c" for n in
                ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
        exe = self.out / "stock"
        subprocess.run(["cc", "-std=c11", "-Os", "-Wall", "-Wextra", "-Werror",
                        "-I", ROOT / "core", HERE / "stock.c", *core, "-o", exe], check=True)
        subprocess.run([exe], input=self.image, check=True)


if __name__ == "__main__":
    unittest.main()
