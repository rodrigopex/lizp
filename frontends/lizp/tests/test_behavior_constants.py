import json
import re
import tempfile
import unittest
from pathlib import Path

from frontends.lizp.analysis import Location, check, inspect
from frontends.lizp.cli import main
from frontends.lizp.ir import Cell, Op, Scalar
from frontends.lizp.lower import lower_forms, lower_sources
from frontends.lizp.macros import Expander
from frontends.lizp.reader import Diagnostic, Limits, read
from frontends.lizp.resolve import EntryBinding, FixtureExports
from frontends.lizp.tests.test_lower import FIXTURES, IRInstance, interface, lower


class BehaviorConstantLoweringTests(unittest.TestCase):
    def test_text_and_read_forms_use_typed_immediates_and_keep_spans(self):
        text = """(defconst Base (+ 1 4) :type u32)
(defconst size (let ((step 3)) (if t (+ base (u32 step)) (/ base 0))))
(defconst off nil)
(behavior demo (defentry run () :returns u32 (if off 0 SIZE)))"""
        filename = "original.lizp"
        options = dict(fixtures=FixtureExports(), interfaces=(interface(EntryBinding("run", 3)),))
        forms = read(text, filename)
        compiled = lower_forms({"logical-name": forms}, **options)
        self.assertEqual(compiled, lower_sources({filename: text}, **options))
        behavior, = compiled.behaviors
        self.assertEqual((behavior.imports, behavior.slots, compiled.warnings), ((), (), ()))
        entry, = behavior.entries
        self.assertEqual((entry.name, entry.id, entry.result), ("run", 3, Scalar.U32))
        self.assertEqual([(ins.op, ins.operand) for ins in entry.code],
                         [(Op.PUSH, Cell(Scalar.U32, 8)), (Op.HALT, None)])
        self.assertEqual((entry.code[0].span.source, entry.code[0].span.line), (filename, 4))

    def test_constants_are_file_local_and_shared_by_behaviors_in_that_file(self):
        opts = dict(fixtures=FixtureExports(),
                    interfaces=(interface(), interface(behavior="second", id_=8)))
        source = "(defconst cap 7) (behavior demo cap)"
        for sources, values in (
                ({"a": source + " (behavior second cap)"}, [7, 7]),
                ({"a": source, "b": "(defconst cap 9) (behavior second cap)"}, [7, 9])):
            behaviors = lower_sources(sources, **opts).behaviors
            self.assertEqual([IRInstance(b).invoke()[0] for b in behaviors], values)
        with self.assertRaisesRegex(Diagnostic, "b:1:18: unknown or unexposed name: cap"):
            lower_sources({"a": source, "b": "(behavior second cap)"}, **opts)

    def test_local_and_callable_names_keep_existing_precedence(self):
        behavior, = lower("""
(defconst n t)
(defconst feat-value 16)
(defconst limit 8)
(defconst arg 7)
(defconst ns 2)
(behavior demo
  (defvar n 1)
  (defvar cached feat-value)
  (defun from-param ((n i32)) n)
  (setf n (from-param (+ arg ns)))
  (+ (+ n (let ((n 2)) (setf n 3) n))
     (+ cached (+ (arg limit) (i32 ns.sub.limit)))))
(import test as ns)
(use ns)
""").behaviors
        instance = IRInstance(behavior)
        self.assertEqual(instance.invoke(), (78,))
        self.assertIn(("test.arg", (8,)), instance.calls)
        self.assertEqual(instance.data[:2], [9, 16])
        shadow, = lower("(import test) (use test.sub) (defconst limit 8) "
                        "(behavior demo limit)").behaviors
        self.assertEqual(IRInstance(shadow).invoke(), (8,))
        # A persistent name still cannot be read in another persistent initializer.
        with self.assertRaisesRegex(Diagnostic, "state reads are not allowed"):
            lower("(defconst n 3) (behavior demo (defvar n 1) (defvar other n) other)")
        self.assertEqual(IRInstance(lower("(behavior demo (let ((feat 2)) feat))")
                                    .behaviors[0]).invoke(), (2,))

    def test_invalid_mixed_forms_and_lexical_uses(self):
        for text, error in (
                ("(behavior demo 0)\n(defconst n 1)", "must precede all behavior"),
                ("(when t (defconst n 1)) (behavior demo n)", "expected \\(behavior"),
                ("(behavior demo (if nil (defconst n 1) 0))", "direct top-level"),
                ("(defconst n 1) (defconst N 2) (behavior demo n)", "duplicate static binding"),
                ("(defconst i32 1) (behavior demo i32)", "reserved behavior constant name"),
                ("(defconst n 1) (behavior demo (setf n 2))", "immutable constant: n"),
                ("(defconst n 1) (behavior demo (defvar m n :type u32) m)", "type mismatch"),
                ("(defconst n other) (defconst other 1) (behavior demo n)", "unknown static name"),
                ("(defvar n 1) (behavior demo n)", "expected \\(behavior"),
                ("(deffeature device) (behavior demo 0)", "expected \\(behavior"),
                ("(feature device :compatible example) (behavior demo 0)", "expected \\(behavior"),
                ("(feature-group device) (behavior demo 0)", "expected \\(behavior"),
                ("(import test) (use test.sub) (defconst n limit) (behavior demo n)",
                 "unknown static name: limit"),
                ("(behavior demo (if t 1 (/ 1 0)))", "division by zero"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(Diagnostic, error):
                lower(text)

    def test_only_literal_declarations_enter_static_evaluation(self):
        for initializer, error in (
                ("(when t t)", "effects-only when"),
                ("(if t nil (dotimes (i 0) (defconst hidden 7)))", "effects-only dotimes"),
                ("(if t 1 feat.label.member)", "unsupported static reference"),
                ("(if t 1 (setf n 0))", "pure static expression"),
                ("(answer)", "unsupported static form: answer"),
        ):
            text = f"(defmacro answer () `7)\n(defconst n {initializer})\n(behavior demo n)"
            with self.subTest(initializer=initializer), self.assertRaisesRegex(Diagnostic, error):
                lower(text, tier="templates")
        for text, error in (
                ("(defmacro declare () `(defconst n 1))\n(declare)\n(behavior demo n)",
                 "requires unexpanded reader syntax"),
                ("(defmacro declare () `(defconst n 1))\n(behavior demo (declare))",
                 "direct top-level"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(Diagnostic, error) as caught:
                lower(text, tier="templates")
            self.assertTrue(caught.exception.trace)
        with self.assertRaisesRegex(Diagnostic, "must precede all behavior"):
            lower("(defmacro declare () `(behavior demo n))\n(declare)\n(defconst n 1)",
                  tier="templates")
        with self.assertRaisesRegex(Diagnostic, "AST node limit"):
            lower_forms({"f": read("(defconst n 1) (behavior demo n)")},
                        fixtures=FIXTURES, interfaces=(interface(),), limits=Limits(ast_nodes=7))
        with self.assertRaisesRegex(Diagnostic, "expansion depth limit"):
            lower_forms({"f": read("(defconst n (+ (+ 1 1) 1)) (behavior demo n)")},
                        fixtures=FIXTURES, interfaces=(interface(),), limits=Limits(depth=2))

    def test_preexpanded_initializer_cannot_bypass_static_validation(self):
        for tier, text, rewrite_line in (
                ("builtins", "(defconst n (dotimes (i 0) feat.a.x))\n(behavior demo n)", 1),
                ("templates", "(defmacro answer () `7)\n(defconst n (+ 0 (answer)))\n"
                 "(behavior demo n)", 2),
        ):
            with self.subTest(tier=tier):
                forms = Expander(tier).expand(read(text, "original.lizp"))
                self.assertFalse(forms[0].span.trace)
                with self.assertRaisesRegex(Diagnostic, "requires unexpanded reader syntax") as caught:
                    lower_forms({"logical": forms}, fixtures=FIXTURES, interfaces=(interface(),))
                frame = caught.exception.trace[0]
                self.assertEqual((frame.source, frame.line), ("original.lizp", rewrite_line))


class BehaviorConstantBuildTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def compile(self, text, *options, output, source="behavior.lizp"):
        (self.root / source).write_text(text, encoding="utf-8")
        out = self.root / output
        self.assertEqual(main([str(self.root / source), "--out-dir", str(out), *options]), 0)
        return {path.name: path.read_bytes() for path in out.iterdir()}

    def test_native_package_and_both_instance_paths_match_literal_artifacts(self):
        contract = """(interface 4100)
(entry-abi :default 0 () u32 thread)
(entry-abi reset 8 () u32 thread)
(defnative app.observe :id 17 :args (u32) :returns void :effects nonblocking
 :c-function app_observe :binding adapter)
(import app)
"""
        body = """(behavior policy
  (defvar state {cap} :type u32)
  (app.observe {cap})
  state
  (defentry reset () (setf state {cap})))"""
        shared = contract + "(defconst cap (+ 3000000000 1) :type u32)\n" + body.format(cap="cap")
        literal = contract + body.format(cap="(u32 3000000001)")
        base = ["--declarations", "api.h"]
        instance = [*base, "--embedded-instance", "bvm_behavior_policy"]
        for mode, opts in (
                ("package", [*base, "--emit", "package"]),
                ("instance", [*instance, "--grant", "17"]),
                ("linked", [*instance, "--grant", "17", "--trusted-embedded"])):
            with self.subTest(mode=mode):
                actual = self.compile(shared, *opts, output=f"{mode}-actual")
                self.assertEqual(actual, self.compile(literal, *opts, output=f"{mode}-literal"))
                self.assertNotIn("lizp_generated.h", actual)
                report = json.loads(actual["resources.json"])
                self.assertEqual((report["data_cells"], report["binding_slots"]), (1, 1))
        issue, = check(["behavior.lizp", *instance, "--out-dir", "unused"],
                       directory=self.root, overrides={"behavior.lizp": shared})
        self.assertIn("ungranted native", issue.message)

    def test_trait_selection_and_explicit_preload_share_the_same_constants(self):
        trait = self.root / "trait.lizp"
        policy = self.root / "behavior.lizp"
        trait.write_text("(vm-trait unit :id 123 :input u32 :result u32)", encoding="utf-8")
        source = """(defconst value 8 :type u32)
(defmacro get () `value)
(behavior initial :requires unit :input x (get))
(behavior next :requires unit :input value value)
(behavior unselected :requires unit :input x missing)
"""
        package = ["--emit", "package", "--trait", str(trait), "--tier", "templates"]
        initial = self.compile(source, *package, "--behavior", "INITIAL", output="initial")
        next_ = self.compile(source, *package, "--behavior", "next", output="next")
        literal = self.compile("(behavior initial :requires unit :input x 8)",
                               *package, output="literal")
        self.assertEqual(initial, literal)
        self.assertNotEqual(initial["package.bvmp"], next_["package.bvmp"])
        self.assertEqual(json.loads(initial["resources.json"])["binding_slots"], 0)
        policy.write_text(source, encoding="utf-8")
        machine = self.compile("(vm demo :implements unit :preload initial)", "--emit", "vm",
                               "--trait", str(trait), "--declarations", "api.h",
                               "--behavior-source", str(policy), "--tier", "templates",
                               source="machine.lizp", output="machine")
        embedded = re.search(rb"demo_package\[\] = \{([^}]+)\}", machine["bvm_machine_demo.c"])
        self.assertEqual(bytes(int(byte, 16) for byte in embedded[1].split(b",")),
                         initial["package.bvmp"])
        for text, message in (
                (source + "(defconst late 7)", "must precede all behavior"),
                ("(defconst unused (/ 1 0))\n" + source, "division by zero"),
                (source.replace("x (get)", "x (if t value (/ value 0))"), "division by zero"),
        ):
            issue, = check(["behavior.lizp", *package, "--behavior", "initial",
                            "--out-dir", "unused"], directory=self.root,
                           overrides={"behavior.lizp": text})
            self.assertIn(message, issue.message)
            self.assertEqual(issue.location.file, str(policy))

    def test_roles_without_behavior_constants_reject_direct_declarations(self):
        constant = "(defconst n 1)\n"
        vm = "(vm demo :implements unit :preload initial)"
        trait = "(vm-trait unit :id 123 :input u32 :result u32)"
        sources = {"behavior.lizp": "(behavior initial :requires unit :input x x)",
                   "trait.lizp": trait, "machine.lizp": vm}
        vm_options = ["--emit", "vm", "--declarations", "api.h", "--trait", "trait.lizp",
                      "--behavior-source", "behavior.lizp"]
        for source, opts, target, text, message in (
                ("raw.lizp", ["--emit", "raw"], "raw.lizp", "(behavior demo 0)", "not raw"),
                ("behavior.lizp", ["--emit", "package", "--trait", "trait.lizp"],
                 "trait.lizp", trait, "one (vm-trait"),
                ("machine.lizp", vm_options, "machine.lizp", vm, "one (vm NAME"),
                ("machine.lizp", ["--emit", "vm-access"], "machine.lizp", vm, "one (vm NAME"),
        ):
            with self.subTest(mode=opts):
                issue, = check([source, *opts, "--out-dir", "unused"], directory=self.root,
                               overrides={**sources, target: constant + text})
                self.assertEqual(issue.severity, "error")
                self.assertIn(message, issue.message)
        self.assertFalse((self.root / "unused").exists())

    def test_check_reports_static_selection_warnings_and_original_locations(self):
        args = ["behavior.lizp", "--declarations", "api.h",
                "--embedded-instance", "bvm_behavior_policy", "--out-dir", "unused"]
        filename = str(self.root / "behavior.lizp")
        source = ("(interface 7)\n"
                  "(defconst cap (if nil (u32 -2) (u32 -1)))\n"
                  "(behavior policy cap)\n")
        (issue,), index = inspect(args, directory=self.root, overrides={"behavior.lizp": source})
        start = source.index("(u32 -1)")
        self.assertEqual(issue.severity, "warning")
        self.assertIn("potentially lossy", issue.message)
        self.assertEqual(issue.location, Location(filename, start, start + 8, 2, 32))
        reference, = [ref for ref in index.references if ref.name == "cap"]
        self.assertEqual((reference.kind, reference.detail), ("constant", "u32 = 4294967295"))
        self.assertEqual(reference.target, Location(filename, source.index("(defconst"),
                                                    source.index("\n", start), 2, 1))
        invalid = source.replace("(u32 -2)", "feat.device.size")
        issue, = check(args, directory=self.root, overrides={"behavior.lizp": invalid})
        start = invalid.index("feat.device.size")
        self.assertEqual(issue.severity, "error")
        self.assertEqual(issue.location, Location(filename, start, start + 16, 2, 23))
        self.assertFalse((self.root / "unused").exists())
