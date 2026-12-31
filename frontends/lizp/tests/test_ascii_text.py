import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from frontends.lizp.analysis import inspect
from frontends.lizp.machine_contract import analyze_contract, read_contract
from frontends.lizp.reader import Diagnostic
from frontends.lizp.trait_build import compile_known_behaviors, compile_trait_behavior, read_trait
from frontends.lizp.vm_build import analyze_vm
from samples.host.native_locations.run import boundaries
from tools import bvm_package as p


ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "samples/host/ascii_text"
ARGS = "((input (const reading)) (fail bool))"


class AsciiTextTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.trait = self.directory / "trait.lizp"
        self.source = self.directory / "source.lizp"
        self.trait.write_text((SAMPLE / "trait.lizp").read_text())

    def compile(self, body, prelude="", **options):
        self.source.write_text(f"{prelude}\n(behavior run :requires ascii-display :args {ARGS} {body})\n")
        return compile_trait_behavior(self.source, read_trait(self.trait), **options)[0]

    def test_typed_formats_and_three_plan_kinds(self):
        compiled = self.compile("""
            (let ((line (make-string-buffer 25)) (literal "immutable"))
              (when (format line "~a:~a~~" (u32 4294967295) (i32 -2147483648))
                (display.text line))
              (display.text literal))
            (u32 0)""")
        self.assertEqual((compiled.report.text_bytes, compiled.report.text_scopes), (25, 1))
        _, _, start, end = boundaries(compiled.data)
        _, _, plans = p.location_records(compiled.data[start:end], 1, 1, indexed=True)
        self.assertEqual(plans.text.buffers, ((0, 25),))
        fmt, buf, lit = plans.text.sites.values()
        self.assertEqual((fmt.kind, buf.kind, lit.kind), (p.TEXT_FORMAT, p.TEXT_VIEW, p.TEXT_LITERAL))
        self.assertEqual(fmt.data, b"\x02\x02\x01\0\0\x01\0:\x01\0~")
        self.assertEqual(lit.data, b"immutable\0")

    def test_negative_source_and_no_escape(self):
        for body, error in (
            ('(display.text "é") (u32 0)', "ASCII without NUL"),
            (r'(display.text "\u{0}") (u32 0)', "NUL"),
            (r'(display.text "\u{80}") (u32 0)', "ASCII without NUL"),
            ('(display.text (field input calibration)) (u32 0)', "ASCII literal or lexical"),
            ('(display.text 0) (u32 0)', "ASCII literal or lexical"),
            ('(let ((b (make-string-buffer 0))) (u32 0))', "literal capacity"),
            ('(let ((b (make-string-buffer 65536))) (u32 0))', "literal capacity"),
            ('(let ((b (make-string-buffer (u32 8)))) (u32 0))', "literal capacity"),
            ('(make-string-buffer 1) (u32 0)', "owning let"),
            ('(let ((b (make-string-buffer 1))) b)', "not a scalar"),
            ('(let ((b (make-string-buffer 1))) (setf b 0))', "cannot rebind text"),
            ('(let ((b (make-string-buffer 1))) (display.text b)) (display.text b) (u32 0)',
             "ASCII literal or lexical"),
            ('(defvar text-value "literal") (u32 0)', "not a scalar"),
            ('(format "read only" "changed") (u32 0)', "mutable string buffer"),
            ('(let ((b (make-string-buffer 1))) (format b "~a" fail)) (u32 0)', "type mismatch"),
            ('(let ((b (make-string-buffer 1))) (format b "~a")) (u32 0)', "matching operand"),
            ('(let ((b (make-string-buffer 1))) (format b "~s" (u32 0))) (u32 0)', "directives"),
            ('(let ((b (make-string-buffer 1)) (template "~a")) (format b template 0)) (u32 0)',
             "expected an ASCII string literal"),
        ):
            with self.subTest(body=body), self.assertRaisesRegex(Diagnostic, error):
                self.compile(body)
        self.trait.write_text(self.trait.read_text().replace(
            "(member value", "(member raw :id 3 :type u16 :extent 2 :rights read :c-member raw) (member value"))
        with self.assertRaisesRegex(Diagnostic, "ASCII literal or lexical"):
            self.compile("(display.text (field input raw)) (u32 0)")

    def test_storage_and_template_limits(self):
        compiled = self.compile("""
            (let ((first (make-string-buffer 65535))) (display.text first))
            (let ((next (make-string-buffer 65535))) (display.text next))
            (u32 0)""")
        self.assertEqual((compiled.report.text_bytes, compiled.report.text_scopes), (65535, 1))
        with self.assertRaisesRegex(Diagnostic, "storage exceeds 65535"):
            self.compile("(let ((first (make-string-buffer 65535)) (next (make-string-buffer 1))) (u32 0))")
        def capacity(n):
            return f'(let ((b (make-string-buffer 1))) (format b "{"~a" * n}" {"0 " * n})) (u32 0)'

        self.assertEqual(self.compile(capacity(255)).report.stack_cells, 255)
        with self.assertRaisesRegex(Diagnostic, "at most 255"):
            self.compile(capacity(256))
        oversized = ("(display.text \"" + "x" * 768 + "\") ") * 85
        with self.assertRaisesRegex(Diagnostic, "extension exceeds 65535"):
            self.compile(oversized + "(u32 0)")

    def test_automatic_known_workload_and_independent_limits(self):
        self.trait.write_text("(vm-trait text-demo :id 42 :package-version 6 :text ascii :args () :result bool)")
        self.source.write_text("""(behavior run :requires text-demo :args ()
                                (let ((a (make-string-buffer 3)) (b (make-string-buffer 4)))
                                  (format a "")))""")
        declaration = self.directory / "vm.lizp"
        declaration.write_text("(vm demo :implements text-demo)")

        def outputs():
            return dict((name, data) for name, data, _ in analyze_vm(
                declaration, declarations="board_api.h", trait_path=self.trait,
                known_behavior_sources=(self.source,), export_machine_contract=True)[0])

        files = outputs()
        report = json.loads(files["vm_resources.json"])
        self.assertEqual(report["capacities"][":text-bytes"], 7)
        self.assertEqual(report["capacities"][":text-scopes"], 2)
        self.assertEqual(report["memory"]["private_components"]["text_bytes"], 7)
        self.assertIn(".type_count = 0", files["bvm_machine_demo.c"])
        contract = self.directory / "contract.lizp"
        contract.write_bytes(files["machine-contract.lizp"])
        self.assertTrue(read_contract(contract).trait.locations.text)
        analyze_contract(self.source, contract_path=contract)
        for key, have, lack in (("text-bytes", 7, 6), ("text-scopes", 2, 1)):
            contract.write_bytes(files["machine-contract.lizp"].replace(f":{key} {have}".encode(),
                                                                      f":{key} {lack}".encode()))
            with self.assertRaisesRegex(Diagnostic, f":{key}: behavior requires"):
                analyze_contract(self.source, contract_path=contract)
            declaration.write_text(f"(vm demo :implements text-demo :{key} {lack})")
            with self.assertRaisesRegex(Diagnostic, f":{key} does not fit known workload"):
                outputs()
        self.trait.write_text(self.trait.read_text().replace("version 6", "version 5"))
        with self.assertRaisesRegex(Diagnostic, ":text ascii requires package v6"):
            read_trait(self.trait)

    def test_pre_text_package_bytes(self):
        # Recorded from an extracted archive of #18 (8db8d3a), not an emitter golden
        # regenerated by this test. v6 exercises dense nonzero selection ordinals.
        golden = (
            ("host/machine_contract", "replacement", "trait", "5d46c2935f1e788eb3d9d585db6e4febb5ba39cc23e7c2d2f23cd99b97c0705c"),
            ("zephyr/msleep", "policy", "sleepy", "0f2e996adf9377eacade762911c0c9d305d686ff37c2baa6d5d8b1a1c07f78be"),
            ("host/typed_machine", "replacement", "trait", "757d34aa66054876312f894b99846b802978263323cbbfaf19e9b6755cf88eba"),
            ("host/native_locations", "replacement", "trait", "8a03b9fc896a5b6ad8e0161be0547087cecbed20cd7b07e8b4dac2ff1316e418"),
            ("host/native_lifetimes", "replacement", "trait", "863365a00b5647d548ca5e100e5ee29c54fe174cb3c41b67169e7d67146e6194"),
            ("host/indexed_locations", "replacement", "trait", "857dfeccf2df1b0359c70ae13d758ef01bae028e632aa4ea4743c1426cfcc3f0"),
        )
        for version, (sample, behavior, trait, sha) in enumerate(golden, 1):
            with self.subTest(version=version):
                source = ROOT / "samples" / sample
                compiled = compile_trait_behavior(source / f"{behavior}.lizp", read_trait(source / f"{trait}.lizp"))[0]
                self.assertEqual(compiled.data[4], version)
                self.assertEqual(hashlib.sha256(compiled.data).hexdigest(), sha)
        no_text = self.compile("(u32 0)")
        _, _, _, end = boundaries(no_text.data)
        self.assertEqual(no_text.data[end - 4:end], bytes(4))

    def test_native_signatures_are_visible_to_analysis(self):
        files = dict((name, data) for name, data, _ in analyze_vm(
            SAMPLE / "fixed.lizp", declarations="board_api.h", trait_path=self.trait,
            behavior_source=SAMPLE / "initial.lizp", export_machine_contract=True)[0])
        exported = self.directory / "contract.lizp"
        exported.write_bytes(files["machine-contract.lizp"])
        for option, source in (("--trait", self.trait), ("--machine-contract", exported)):
            with self.subTest(option=option):
                issues, index = inspect([str(SAMPLE / "replacement.lizp"), "--emit", "package",
                                         option, str(source), "--out-dir", str(self.directory / "out")],
                                        directory=ROOT)
                self.assertEqual(issues, ())
                self.assertEqual(index.natives["display.text"].args, ("text",))
                self.assertEqual(index.natives["display.frame"].args, ("text",))

    def test_selection_does_not_apply_text_policy_to_other_traits(self):
        other_trait = self.directory / "old.lizp"
        other_trait.write_text("(vm-trait old :id 80 :args () :result u32)")
        old = "(behavior old-body :requires old :args () (u32 7))"
        current = f'(behavior new-body :requires ascii-display :args {ARGS} (display.text "new") (u32 5))'
        trait = read_trait(other_trait)
        self.source.write_text(old)
        reference, _ = compile_trait_behavior(self.source, trait)
        self.source.write_text(old + "\n" + current)
        chosen, _ = compile_trait_behavior(self.source, trait, behavior_name="old-body")
        self.assertEqual(reference.data, chosen.data)
        inferred, = compile_known_behaviors(self.source, trait, tier="builtins")
        self.assertEqual(inferred[:2], ("old-body", reference))
        compile_trait_behavior(self.source, read_trait(self.trait), behavior_name="new-body")
        self.source.write_text(old.replace("(u32 7)", '"not allowed"') + "\n" + current)
        with self.assertRaisesRegex(Diagnostic, "only supported by the static backend"):
            compile_trait_behavior(self.source, trait, behavior_name="old-body")

    def test_resource_analysis_rejects_incompatible_text_profile(self):
        plans = p.LifetimePlans(((65535, 0),), (), {}, p.TextPlans(
            ((0, 1),), {3: p.TextSite(p.TEXT_FORMAT, 0, bytes(3))}))
        code = b"\x08\0\0\x07\xff\xff\x04\x09\0"
        resources = p.analyze_code_resources(code, (), (), 1, p.Profile.THREAD, p.Signature(),
                                             typed=True, lifetime=plans)
        self.assertEqual((resources.stack_cells, resources.fuel), (1, 5))
        for profile, typed in ((p.Profile.INLINE, True), (p.Profile.THREAD, False)):
            with self.subTest(profile=profile, typed=typed), self.assertRaises(p.AnalysisError) as error:
                p.analyze_code_resources(code, (), (), 1, profile, p.Signature(),
                                         typed=typed, lifetime=plans)
            self.assertEqual(error.exception.outcome, p.Outcome.PROFILE)
