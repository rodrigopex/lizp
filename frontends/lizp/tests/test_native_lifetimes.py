"""Lizp ownership and object argument diagnostics."""

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from frontends.lizp.machine_contract import analyze_contract, export_contract, read_contract
from frontends.lizp.reader import Diagnostic
from frontends.lizp.trait_build import compile_trait_behavior, read_trait
from frontends.lizp.vm_build import read_machine
from tools import bvm_package as p


SAMPLE = Path(__file__).resolve().parents[3] / "samples/host/native_lifetimes"


class NativeLifetimesTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.trait_path = self.root / "trait.lizp"
        self.trait_path.write_bytes((SAMPLE / "trait.lizp").read_bytes())
        self.trait = read_trait(self.trait_path)
        self.source = self.root / "source.lizp"

    def compile(self, body, trait=None):
        self.source.write_text("(import std)\n(behavior example :requires native-values\n"
                               " :args ((src (const sample)) (delta u32) (flag bool))\n"
                               f"{body})\n")
        return compile_trait_behavior(self.source, trait or self.trait)[0]

    def test_diagnostics(self):
        cases = (
            ("(make-calibration)", "require an owning let"),
            ("(let ((x (make-sample))) delta)", "lacks a reviewed construction grant"),
            ("(let ((x (make-calibration :limit 1 :limit 2))) delta)", "unique writable scalar member"),
            ("(let ((x (make-calibration :limit 65536))) delta)", "u16 default exceeds"),
            ("(let ((x (make-calibration :limit t))) delta)", "type mismatch"),
            ("(let ((x (copy-structure (field (field src calibration) limit)))) delta)",
             "requires a native structure"),
            ("(let ((x (make-alarm))) (let ((y (copy-structure x))) delta))", "reviewed copy grant"),
            ("(defvar x (copy-structure (field src calibration))) delta", "cannot copy"),
            ("(defvar x (make-calibration :limit (board.default 1))) delta", "calls are not allowed"),
            ("(defvar x (make-calibration) :type alarm) delta", "requires :type calibration"),
            ("(let ((x (make-calibration))) (setf x (field src calibration)))", "cannot rebind"),
            ("(let ((x (make-calibration))) x)", "not scalar values"),
            ("(board.adjust (field src calibration) delta (field src calibration))", "wrong type or rights"),
            ("(let ((x (make-calibration))) (board.adjust x delta x))", "overlap"),
            ("(let ((x (make-calibration))) (field x limit)) (board.inspect x)",
             "native object binding or lexical alias"),
            ("(let ((x (make-alarm))) (board.inspect x))", "wrong type or rights"),
        )
        for source, message in cases:
            with self.subTest(source=source), self.assertRaisesRegex(Diagnostic, message) as error:
                self.compile(source)
            self.assertEqual(error.exception.span.source, str(self.source))

    def test_mixed_depth_reuse_and_inlined_slots(self):
        compiled = self.compile("""
          (defun inspect () :returns u32
            (let ((inner (make-calibration :limit 4))) (board.inspect inner)))
          (let ((outer (make-calibration)))
            (if flag (inspect) (let ((other (copy-structure (field src calibration))))
                                (board.inspect other))))
          (let ((sibling (make-calibration))) (board.inspect sibling))
        """)
        self.assertEqual(compiled.report.owned_registers, ((20, 2, 0),))
        self.assertEqual(compiled.report.scope_depth, 2)
        self.assertEqual(compiled.report.enter_plans, 4)

    def test_provisioning_not_part_of_trait_identity(self):
        self.compile("(let ((x (copy-structure (field src calibration)))) (board.inspect x))")
        machine_path = self.root / "machine.lizp"
        machine_path.write_text((SAMPLE / "machine.lizp").read_text().replace("(calibration 3 2)",
                                                                            "(calibration 0 2)"))
        machine = read_machine(machine_path, trait_path=self.trait_path, behavior_source=SAMPLE / "initial.lizp")
        contract = self.root / "machine-contract.lizp"
        contract.write_bytes(export_contract(machine)[1])
        with self.assertRaisesRegex(Diagnostic, "requires 1 local and 0 persistent"):
            analyze_contract(self.source, contract_path=contract)
        self.assertNotIn(":c-struct", contract.read_text())
        self.assertIn("(mut calibration) type.u32 (const calibration)", contract.read_text())

    def test_unqualified_profile_cannot_declare_value_types(self):
        self.trait_path.write_text(self.trait_path.read_text().replace(" :package-version 5", ""))
        with self.assertRaisesRegex(Diagnostic, "unknown or duplicate declaration option: :value"):
            read_trait(self.trait_path)

    def test_non_symbol_native_name_has_source_diagnostic(self):
        self.trait_path.write_text(self.trait_path.read_text().replace("defnative board.adjust", "defnative 123"))
        with self.assertRaisesRegex(Diagnostic, "expected a qualified native name") as error:
            read_trait(self.trait_path)
        self.assertEqual(error.exception.span.source, str(self.trait_path))

    def test_object_arguments_cannot_extend_scalar_intrinsics(self):
        native = ("(defnative lizp.scalar.u32.add :id 41 :args ((const calibration) u32 u32)"
                  " :returns u32 :effects nonblocking :binding frame :c-function board_add)")
        trait = self.trait_path.read_text()
        self.trait_path.write_text(trait.rstrip()[:-1] + "\n  " + native + ")\n")
        with self.assertRaisesRegex(Diagnostic, "scalar intrinsics cannot take native object arguments"):
            read_trait(self.trait_path)

        self.trait_path.write_text(trait)
        machine = read_machine(SAMPLE / "machine.lizp", trait_path=self.trait_path,
                               behavior_source=SAMPLE / "initial.lizp")
        contract = self.root / "machine-contract.lizp"
        exported = export_contract(machine)[1].decode()
        grant = ("(native lizp.scalar.u32.add :id 41 :args ((const calibration) u32 u32)"
                 " :returns u32 :effects nonblocking)")
        contract.write_text(exported.rstrip()[:-1] + "\n  " + grant + ")\n")
        with self.assertRaisesRegex(Diagnostic, "scalar intrinsics cannot take native object arguments"):
            read_contract(contract)

    def test_adapter_symbol_reuse_compares_full_prototype(self):
        native = ("(defnative board.inspect-alarm :id 41 :args ((const alarm))"
                  " :returns u32 :effects nonblocking :binding adapter :c-function board_inspect)")
        self.trait_path.write_text(self.trait_path.read_text().rstrip()[:-1] + "\n  " + native + ")\n")
        with self.assertRaisesRegex(Diagnostic, "binding symbol board_inspect is reused with an incompatible"):
            read_trait(self.trait_path)

    def test_manual_host_lifetime_policy_validation(self):
        native = p.NativeContract(18, p.Effect.NONBLOCKING, p.Signature())
        entry = p.EntryContract(1, p.Profile.THREAD, p.Signature(), 1)
        provision = p.Provisioning(1, (entry,), {18: native}, frozenset(), 4096, 1, 1, 1, 128)
        life = p.LifetimePolicy({20: (1, 0)}, frozenset({20}), {18: (p.ObjectOperand(0, 20, p.READ),)}, 1)
        location = p.LocationPolicy((), {20: {1: p.MemberGrant(p.READ, p.Representation.U16)}}, 1, life)
        for changes in (
            {"registers": None}, {"registers": {20: (True, 0)}}, {"copy_types": None},
            {"natives": None}, {"natives": {18: None}},
            {"natives": {18: (p.ObjectOperand(False, 20, p.READ),)}},
            {"natives": {18: (p.ObjectOperand(0, 20, True),)}},
        ):
            with self.subTest(changes=changes), self.assertRaises(p.ConfigurationError):
                p.analyze_fixed(b"", provision, locations=replace(location, lifetime=replace(life, **changes)))


if __name__ == "__main__":
    unittest.main()
