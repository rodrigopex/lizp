from pathlib import Path
import tempfile
import unittest

from frontends.lizp.machine_contract import read_contract
from frontends.lizp.reader import Diagnostic
from frontends.lizp.trait_build import compile_trait_behavior, read_trait
from frontends.lizp.vm_build import analyze_vm
from tools import bvm_package as p


class TypedMachineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.trait = root / "trait.lizp"
        self.source = root / "body.lizp"
        self.vm = root / "vm.lizp"
        self.contract = root / "machine-contract.lizp"
        self.vm.write_text("(vm sample :implements typed :preload sample)")

    def compile(self, signature, body):
        self.trait.write_text(f"(vm-trait typed :id 7 {signature})")
        self.source.write_text(f"(behavior sample :requires typed {body})")
        return compile_trait_behavior(self.source, read_trait(self.trait))[0]

    def test_scalar_combinations_and_read_only_binding_identity(self):
        cases = (
            (":args () :result void", ":args () (progn)", (), (), 0),
            (":args () :result bool", ":args () t", (), (p.Type.BOOL,), 1),
            (":args (i32) :result void", ":args ((x i32)) x", (p.Type.I32,), (), 1),
            (":args (bool i32 u32) :result u32", ":args ((b bool) (i i32) (u type.u32)) u",
             (p.Type.BOOL, p.Type.I32, p.Type.U32), (p.Type.U32,), 1),
            (":args (i32) :result i32", ":args ((x i32)) (let ((x 42)) (setf x -1) x)",
             (p.Type.I32,), (p.Type.I32,), 1),
        )
        for signature, body, inputs, results, peak in cases:
            with self.subTest(body=body):
                pkg = self.compile(signature, body)
                r = pkg.report
                self.assertEqual(pkg.data[:6], b"BVMP\3\0")
                self.assertEqual(r.argument_cells, len(inputs))
                self.assertEqual(r.stack_cells, peak)
                provision = p.Provisioning(
                    7, (p.EntryContract(1, p.Profile.THREAD, p.Signature(inputs, results),
                                        r.entries[0].fuel),), {}, frozenset(),
                    r.package_bytes, r.stack_cells, r.data_cells, r.binding_slots,
                    r.verifier_scratch_bytes)
                analysis = p.analyze_fixed(pkg.data, provision, typed=True)
                self.assertEqual(analysis.slot_types[:len(inputs)], inputs)
                with self.assertRaises(p.AnalysisError) as caught:
                    p.analyze(pkg.data, provision)
                self.assertEqual(caught.exception.outcome, p.Outcome.VERSION)

    def test_argument_count_limits_and_unused_argument_cells(self):
        types = " ".join(["i32"] * 255)
        params = " ".join(f"(p{i} i32)" for i in range(255))
        pkg = self.compile(f":args ({types}) :result i32", f":args ({params}) p254")
        self.assertEqual(pkg.report.data_cells, 255)
        self.assertEqual(pkg.report.stack_cells, 1)
        self.assertEqual(pkg.data[-4:], b"\x02\xfe\x00\x00")  # LOAD 254, HALT.
        with self.assertRaisesRegex(Diagnostic, "at most 255"):
            self.compile(f":args ({types} i32) :result i32", ":args () 0")

    def test_located_source_errors(self):
        signature = ":args (bool i32) :result i32"
        cases = (
            (":args ((flag bool)) 1", "requires 2 parameter"),
            (":args ((flag bool) (x u32)) 1", "requires type.i32"),
            (":args ((flag bool) (x i32)) (setf x 1)", "read-only machine argument"),
            (":args ((flag bool) (flag i32)) 1", "duplicate identifier"),
            (":args (flag x) 1", "expected \\(name type\\)"),
            (":args ((flag bool) (x i32)) t", "type"),
            (":args ((flag bool) (x i32)) (defvar values 0 :type f32) x",
             "f32 is unsupported in package v3"),
            (":args ((flag bool) (x i32)) &x", "unsupported in package v3"),
            (":input x 1", "requires :args"),
            (":args ((flag bool) (x i32)) :package-version 1 1", "requires :args"),
        )
        for body, message in cases:
            with self.subTest(body=body), self.assertRaisesRegex(Diagnostic, message) as caught:
                self.compile(signature, body)
            self.assertEqual(caught.exception.span.source, str(self.source))
        for signature in (":args (void) :result i32", ":args (f32) :result i32",
                          ":args () :result (i32 u32)", ":input u32 :args () :result i32",
                          ":args () :result i32 :libraries (zephyr)", ":args () :result i32 :msleep ()",
                          ":args () :result i32 "
                          "(defnative board.wait :id 8 :args () :returns void :effects may-block "
                          ":c-function wait_value :binding frame)"):
            with self.subTest(signature=signature), self.assertRaises(Diagnostic) as caught:
                self.compile(signature, ":args () 1")
            self.assertEqual(caught.exception.span.source, str(self.trait))

    def test_versioned_contract_and_zero_storage_limits(self):
        pkg = self.compile(":args () :result void", ":args () (progn)")
        self.assertEqual((pkg.report.package_bytes, pkg.report.verifier_scratch_bytes), (64, 6))
        outputs, _ = analyze_vm(self.vm, declarations="board.h", trait_path=self.trait,
                                behavior_source=self.source, export_machine_contract=True)
        data = next(contents for name, contents, _ in outputs if name == self.contract.name)
        self.contract.write_bytes(data)
        contract = read_contract(self.contract)
        self.assertTrue(contract.trait.typed)
        self.assertEqual(contract.limits[":stack-cells"][0], 0)
        self.assertIn(b":version 2 :package-version 3", data)
        self.assertIn(b":args () :result void", data)
        for before, after in ((b":version 2", b":version 1"), (b":package-version 3", b":package-version 1"),
                              (b":args ()", b":input u32"), (b":entry-id 1", b":entry-id 2")):
            self.contract.write_bytes(data.replace(before, after))
            with self.subTest(after=after), self.assertRaises(Diagnostic) as caught:
                read_contract(self.contract)
            self.assertEqual(caught.exception.span.source, str(self.contract))


if __name__ == "__main__":
    unittest.main()
