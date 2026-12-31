from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from frontends.lizp.machine_contract import analyze_contract, read_contract
from frontends.lizp.reader import Diagnostic
from frontends.lizp.trait_build import compile_trait_behavior, package_outputs, read_trait
from frontends.lizp.vm_build import analyze_vm
from samples.host.native_locations.run import location_policy
from samples.host.typed_machine.run import provisioning
from tools import bvm_package as p


TRAIT = """(vm-trait reading :id 42 :args ((const root :id 10) (mut root :id 11) u32) :result u32
  (native-struct root :id 20 :c-struct private_root
    (member open :id 1 :type leaf :rights read-write :c-member private_open)
    (member closed :id 2 :type leaf :rights read :c-member private_closed))
  (native-struct leaf :id 21 :c-struct private_leaf
    (member number :id 1 :type u16 :rights read-write :c-member hidden_count)))"""
ARGS = ":args ((src (const root)) (dst root) (delta u32))"


class NativeLocationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name)
        self.trait, self.body = path / "trait.lizp", path / "body.lizp"
        self.vm, self.contract = path / "vm.lizp", path / "machine-contract.lizp"
        self.vm.write_text("(vm sample :implements reading :preload sample)", encoding="ascii")
        self.trait.write_text(TRAIT, encoding="ascii")

    def compile(self, expression, args=ARGS):
        self.body.write_text(f"(behavior sample :requires reading {args} {expression})", encoding="ascii")
        return compile_trait_behavior(self.body, read_trait(self.trait))[0]

    def export(self):
        outputs, _ = analyze_vm(self.vm, declarations="private_header.h", trait_path=self.trait,
                                behavior_source=self.body, export_machine_contract=True)
        data = next(content for name, content, _ in outputs if name == self.contract.name)
        self.contract.write_bytes(data)
        return data

    def test_explicit_public_contract_and_exact_location_limit(self):
        pkg = self.compile("(setf (field (field dst open) number) (field (field src open) number))")
        data = self.export()
        self.assertIn(b":version 3 :package-version 4", data)
        self.assertIn(b":location-slots 2", data)
        self.assertIn(b"(const root :id 10) (mut root :id 11) type.u32", data)
        self.assertNotIn(b"private_", data)
        self.assertNotIn(b"hidden_count", data)
        self.assertEqual(analyze_contract(self.body, contract_path=self.contract)[0], package_outputs(pkg))
        contract = read_contract(self.contract)
        self.assertEqual(p.analyze_fixed(pkg.data, provisioning(contract),
                                         locations=location_policy(contract)).location_slots, 2)
        self.assertEqual(pkg.report.data_cells, 1)
        self.assertEqual(pkg.report.object_arguments, 2)
        self.assertEqual(pkg.report.private_cells, 0)
        self.contract.write_bytes(data.replace(b":location-slots 2", b":location-slots 1"))
        with self.assertRaisesRegex(Diagnostic, "location-slots: behavior requires 2"):
            analyze_contract(self.body, contract_path=self.contract)
        self.vm.write_text("(vm sample :implements reading :preload sample :location-slots 1)")
        with self.assertRaisesRegex(Diagnostic, "location-slots does not fit preload"):
            self.export()

    def test_repeated_alias_uses_one_place_and_no_scalar_slot(self):
        direct = self.compile("(setf (field (field dst open) number) delta)")
        aliased = self.compile("""(let ((out dst)) (let ((nested (field out open)))
                                   (setf (field nested number) delta)))""")
        self.assertEqual(direct, aliased)
        self.assertEqual(aliased.report.location_slots, 1)
        self.assertEqual(aliased.report.data_cells, 1)

    def test_host_rejects_malformed_manual_grants(self):
        pkg = self.compile("(field (field src open) number)")
        self.export()
        contract = read_contract(self.contract)
        policy = location_policy(contract)
        for type_id, member_id, changes in (
            (21, 1, {"rights": 7}),
            (21, 1, {"child_type_id": 20}),
            (20, 1, {"child_type_id": 22}),
            (21, 1, {"representation": 9}),
        ):
            types = {tid: dict(members) for tid, members in policy.types.items()}
            types[type_id][member_id] = replace(types[type_id][member_id], **changes)
            with self.subTest(changes=changes), self.assertRaises(p.ConfigurationError):
                p.analyze_fixed(pkg.data, provisioning(contract), locations=replace(policy, types=types))

    def test_empty_scalar_signature_and_unused_borrow(self):
        self.trait.write_text(TRAIT.replace(
            "(const root :id 10) (mut root :id 11) u32) :result u32",
            "(const root :id 10)) :result void"))
        pkg = self.compile("(progn)", ":args ((src (const root)))")
        self.assertEqual((pkg.report.stack_cells, pkg.report.data_cells, pkg.report.location_slots), (0, 0, 0))
        self.assertEqual((pkg.report.package_bytes, pkg.report.verifier_scratch_bytes), (77, 6))
        self.export()
        contract = read_contract(self.contract)
        self.assertEqual(p.analyze_fixed(pkg.data, provisioning(contract),
                                         locations=location_policy(contract)).location_slots, 0)

    def test_location_diagnostics(self):
        for expression, message in (
            ("(setf (field (field src open) number) delta)", "read-only native field path"),
            ("(let ((out (field dst closed))) (setf (field out number) delta))",
             "read-only native field path"),
            ("(let ((x src)) (let ((x (field x open))) (setf (field x number) delta)))",
             "read-only native field path"),
            ("(let ((dst src)) (setf (field (field dst open) number) delta))", "read-only native field path"),
            ("(setf (field dst open) src)", "cannot assign to a borrowed aggregate"),
            ("(setf dst src)", "cannot rebind"),
            ("(field (field dst unknown) number)", "unknown member"),
            ("(field delta number)", "field origin must be a borrowed object"),
            ("(field (field (field dst open) number) field)", "scalar field cannot have a member"),
            ("dst", "borrowed objects are not scalar"),
            ("(if t dst src)", "borrowed objects are not scalar"),
            ("(defvar save (field (field dst open) number)) save", "persistent initializer"),
            ("(setf (field (field dst open) number) t)", "type"),
        ):
            with self.subTest(expression=expression), self.assertRaisesRegex(Diagnostic, message) as caught:
                self.compile(expression)
            self.assertEqual(caught.exception.span.source, str(self.body))
        with self.assertRaisesRegex(Diagnostic, r"src requires \(const root\)"):
            self.compile("delta", ARGS.replace("(src (const root))", "(src root)"))

    def test_declaration_diagnostics(self):
        for original, replacement, message in (
            (":id 20", ":id 0", "type ID"),
            (":id 21", ":id 20", "duplicate type ID"),
            (":id 11", ":id 10", "duplicate object authority ID"),
            ("closed :id 2", "closed :id 1", "duplicate member"),
            ("private_closed", "private_open", "duplicate member"),
            ("number :id 1 :type u16", "number :id 1 :type root", "recursive member"),
            (":c-member hidden_count", ":c-member switch", "non-reserved C identifier"),
            ("(const root :id 10)", "(const root)", "expected \\(const"),
            ("(const root :id 10)", "(const missing :id 10)", "unknown borrowed type"),
            (":rights read ", ":rights write ", "read or read-write"),
        ):
            with self.subTest(replacement=replacement), self.assertRaisesRegex(Diagnostic, message) as caught:
                self.trait.write_text(TRAIT.replace(original, replacement), encoding="ascii")
                read_trait(self.trait)
            self.assertEqual(caught.exception.span.source, str(self.trait))

        self.trait.write_text(TRAIT, encoding="ascii")
        self.compile("delta")
        data = self.export()
        for original, replacement, message in (
            (b"(native-struct root :id 20", b"(native-struct root :id 20 :c-struct private",
             "unknown or duplicate"),
            (b":package-version 4", b":package-version 3", "package-version"),
            (b":location-slots 0", b"", "requires :location-slots"),
        ):
            with self.subTest(replacement=replacement), self.assertRaisesRegex(Diagnostic, message):
                self.contract.write_bytes(data.replace(original, replacement))
                read_contract(self.contract)

    def test_maximum_path_depth_includes_alias_prefix(self):
        self.trait.write_text("""(vm-trait reading :id 42 :args ((const root :id 1)) :result u32
          (native-struct root :id 1 :c-struct root
            (member child :id 1 :type middle :rights read :c-member child))
          (native-struct middle :id 2 :c-struct middle
            (member child :id 1 :type inner :rights read :c-member child))
          (native-struct inner :id 3 :c-struct inner
            (member child :id 1 :type leaf :rights read :c-member child))
          (native-struct leaf :id 4 :c-struct leaf
            (member key :id 1 :type u32 :rights read :c-member key)
            (member child :id 2 :type extra :rights read :c-member child))
          (native-struct extra :id 5 :c-struct extra
            (member key :id 1 :type u32 :rights read :c-member key)))""")
        args = ":args ((src (const root)))"
        pkg = self.compile("(field (field (field (field src child) child) child) key)", args)
        self.assertEqual(pkg.report.location_slots, 1)
        with self.assertRaisesRegex(Diagnostic, "field path exceeds depth 4"):
            self.compile("""(let ((alias (field (field src child) child)))
                             (field (field (field alias child) child) key))""", args)


if __name__ == "__main__":
    unittest.main()
