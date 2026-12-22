"""Editor-facing scanning and side-effect-free checking."""

import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest

from frontends.lizp import facts, options
from frontends.lizp.analysis import Issue, Location, check, inspect
from frontends.lizp.reader import Diagnostic, Limits, read, scan
from frontends.lizp.tests import lizp_sources

ROOT = Path(__file__).resolve().parents[3]
MSLEEP = ROOT / "samples/zephyr/msleep"
WARNING = "W_ZEPHYR_MSLEEP"


def msleep_args(out_dir, policy=MSLEEP / "policy.lizp", trait=MSLEEP / "sleepy.lizp"):
    return [str(MSLEEP / "machine.lizp"), "--emit", "vm", "--trait", str(trait),
            "--behavior-source", str(policy), "--declarations", "app.h",
            "--out-dir", str(out_dir)]


class ScanTest(unittest.TestCase):
    def test_kinds_and_spans(self):
        text = "(a ,@b) ; note\n'#x1F `c"
        tokens = list(scan(text, "s", comments=True))
        self.assertEqual([(t.kind, t.text) for t in tokens], [
            ("open", "("), ("atom", "a"), ("prefix", ",@"), ("atom", "b"),
            ("close", ")"), ("comment", "; note"), ("prefix", "'"),
            ("atom", "#x1F"), ("prefix", "`"), ("atom", "c")])
        comment, radix = tokens[5], tokens[7]
        self.assertEqual((comment.span.start, comment.span.end,
                          comment.span.line, comment.span.column), (8, 14, 1, 9))
        self.assertEqual((radix.span.line, radix.span.column), (2, 2))
        self.assertEqual(text[radix.span.start:radix.span.end], "#x1F")

    def test_comments_are_skipped_by_default(self):
        self.assertEqual([t.kind for t in scan("; only\n(x)")], ["open", "atom", "close"])

    def test_unbalanced_input_does_not_raise(self):
        self.assertEqual([t.kind for t in scan("((a", "s")], ["open", "open", "atom"])
        self.assertEqual([t.kind for t in scan(")")], ["close"])

    def test_overlong_token_continues_scanning(self):
        tokens = list(scan("x" * 300 + " (y)"))
        self.assertEqual([t.kind for t in tokens], ["overlong", "open", "atom", "close"])
        self.assertEqual((tokens[0].text, tokens[0].span.start, tokens[0].span.end), ("", 0, 257))
        self.assertEqual((tokens[2].span.start, tokens[2].span.column), (302, 303))

    def test_reader_keeps_overlong_diagnostic(self):
        with self.assertRaises(Diagnostic) as raised:
            read("(a " + "x" * 300 + ")", "s")
        self.assertEqual(raised.exception.message, "reader token length limit exceeded")
        self.assertEqual((raised.exception.span.start, raised.exception.span.end), (3, 260))

    def test_non_ascii_comment_offsets_count_code_points(self):
        text = "; é😀\n(x)"
        atom = [t for t in scan(text) if t.kind == "atom"][0]
        self.assertEqual((atom.span.start, atom.span.line, atom.span.column), (6, 2, 2))
        self.assertEqual(read(text)[0].items[0].span.start, atom.span.start)

    def test_every_repository_source_scans_like_the_reader(self):
        """The reader's atom and string leaves must match scanned token spans."""
        def leaves(node, out):
            items = getattr(node, "items", None)
            if items is None:
                out.append((node.span.start, node.span.end))
            else:
                for item in items:
                    leaves(item, out)
            return out
        sources = list(lizp_sources())
        self.assertGreater(len(sources), 10)
        for path in sources:
            text = path.read_text(encoding="utf-8")
            scanned = [t for t in scan(text, str(path))
                       if t.kind in {"atom", "string"}]
            try:
                forms = read(text, str(path), Limits())
            except Diagnostic:
                continue  # Deliberately rejected fixtures are covered by their own tests.
            read_leaves = []
            for form in forms:
                leaves(form, read_leaves)
            # Prefix tokens become synthetic symbols sharing the prefix span.
            prefixes = {(t.span.start, t.span.end) for t in scan(text) if t.kind == "prefix"}
            self.assertEqual([leaf for leaf in read_leaves if leaf not in prefixes],
                             [(t.span.start, t.span.end) for t in scanned], path)


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "never-created"

    def assertNothingWritten(self):
        self.assertFalse(self.out.exists())

    def test_sample_warning_has_location_and_writes_nothing(self):
        issue, = check(msleep_args(self.out), directory=ROOT)
        self.assertEqual((issue.severity, issue.code), ("warning", WARNING))
        self.assertEqual(issue.location.file, str(MSLEEP / "policy.lizp"))
        self.assertEqual((issue.location.line, issue.location.column), (3, 18))
        self.assertNothingWritten()

    def test_relative_arguments_resolve_against_directory(self):
        relative = [os.path.relpath(arg, ROOT) if arg.startswith(str(ROOT)) else arg
                    for arg in msleep_args(self.out)]
        issue, = check(relative, directory=ROOT)
        self.assertEqual(issue.location.file, str(MSLEEP / "policy.lizp"))
        self.assertNothingWritten()

    def test_override_replaces_file_text_and_locates_semantic_error(self):
        policy = MSLEEP / "policy.lizp"
        text = policy.read_text(encoding="utf-8").replace("z.msleep", "z.nosleep")
        issue, = check(msleep_args(self.out), directory=ROOT,
                       overrides={str(policy): text})
        self.assertEqual(issue.severity, "error")
        self.assertEqual(issue.message, "unknown fixture export: zephyr.nosleep")
        self.assertEqual(issue.location, Location(str(policy), 98, 126, 3, 18))
        self.assertNothingWritten()

    def test_override_paths_may_be_relative_to_directory(self):
        text = "(vm-trait sleepy :id 0 :input u32 :result u32)"
        issue, = check(msleep_args(self.out), directory=ROOT,
                       overrides={"samples/zephyr/msleep/sleepy.lizp": text})
        self.assertEqual(issue.severity, "error")

    def test_error_in_trait_is_reported_in_the_trait_file(self):
        trait = MSLEEP / "sleepy.lizp"
        text = trait.read_text(encoding="utf-8").replace(":result u32", ":result u32 :bogus 1")
        issue, = check(msleep_args(self.out), directory=ROOT, overrides={str(trait): text})
        self.assertEqual(issue.severity, "error")
        self.assertEqual(issue.location.file, str(trait))
        self.assertNothingWritten()

    def test_reader_error_is_located(self):
        policy = MSLEEP / "policy.lizp"
        issue, = check(msleep_args(self.out), directory=ROOT,
                       overrides={str(policy): "(behavior step\n  (oops"})
        self.assertEqual((issue.severity, issue.message), ("error", "reader: unclosed list"))
        self.assertEqual((issue.location.file, issue.location.line, issue.location.column),
                         (str(policy), 2, 3))

    def test_macro_expansion_trace(self):
        policy = Path(self.tmp.name) / "policy.lizp"
        policy.write_text(
            "(import zephyr as z)\n(defmacro pause (x) `(z.msleep ,x))\n"
            "(behavior step :requires sleepy :input n :package-version 2\n"
            "  (app.remaining (pause (app.duration n)))\n  n)\n", encoding="utf-8")
        args = msleep_args(self.out, policy=policy) + ["--tier", "templates"]
        issue, = check(args, directory=ROOT)
        self.assertEqual(issue.code, WARNING)
        self.assertEqual(issue.location.file, str(policy))
        self.assertTrue(issue.trace)
        self.assertTrue(all(frame.file == str(policy) for frame in issue.trace))
        self.assertNothingWritten()

    def test_usage_error_is_returned_not_raised(self):
        issue, = check([str(MSLEEP / "policy.lizp"), "--emit", "bogus", "--out-dir", "x"],
                       directory=ROOT)
        self.assertEqual(issue.severity, "error")
        self.assertIsNone(issue.location)
        self.assertIn("invalid choice", issue.message)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            issue, = check(["--help"], directory=ROOT)
        self.assertEqual((issue.severity, out.getvalue()), ("error", ""))

    def test_missing_file_is_an_error(self):
        issue, = check(msleep_args(self.out, policy=Path(self.tmp.name) / "absent.lizp"),
                       directory=ROOT)
        self.assertEqual((issue.severity, issue.location), ("error", None))

    def test_oversized_override_is_rejected(self):
        policy = MSLEEP / "policy.lizp"
        big = " " * (Limits().source_bytes + 1)
        issue, = check(msleep_args(self.out), directory=ROOT, overrides={str(policy): big})
        self.assertEqual(issue, Issue("error", "reader source size limit exceeded"))

    def test_overrides_do_not_leak_past_the_call(self):
        policy = MSLEEP / "policy.lizp"
        check(msleep_args(self.out), directory=ROOT, overrides={str(policy): "(oops"})
        issue, = check(msleep_args(self.out), directory=ROOT)
        self.assertEqual(issue.code, WARNING)

    def test_instance_mode_matches_lizpc_validation(self):
        hello = ROOT / "samples/zephyr/hello/hello.lizp"
        base = [str(hello), "--declarations", "hello_native.h",
                "--embedded-instance", "bvm_behavior_hello", "--out-dir", str(self.out)]
        self.assertEqual(check(base + ["--trusted-embedded"], directory=ROOT), ())
        issue, = check(base, directory=ROOT)
        self.assertEqual((issue.severity, issue.message), ("error", "defnative requires :id"))
        self.assertEqual(issue.location.file, str(hello))
        self.assertNothingWritten()

    def test_instance_check_honors_reload_trimming_before_fuel_check(self):
        args = ["counter.lizp", "--declarations", "counter.h",
                "--embedded-instance", "bvm_behavior_counter", "--out-dir", str(self.out)]
        source = {"counter.lizp": "(interface 5)\n(entry-abi :default 0 () i32 thread 4)\n"
                                  "(behavior counter (defvar n 0) (setf n 2) n)\n"}
        issue, = check(args, directory=ROOT, overrides=source)
        self.assertIn("fuel 6 exceeds ceiling 4", issue.message)
        self.assertEqual(check(args + ["--trim-discarded-reloads"],
                               directory=ROOT, overrides=source), ())
        self.assertNothingWritten()


class InspectTest(unittest.TestCase):
    """Compiler facts for navigation."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "never-created"
        self.policy = str(MSLEEP / "policy.lizp")
        self.trait = str(MSLEEP / "sleepy.lizp")

    def refs(self, index, line):
        return {(r.location.column, r.kind, r.name): r for r in index.references
                if r.location.file == self.policy and r.location.line == line}

    def test_msleep_catalog(self):
        issues, index = inspect(msleep_args(self.out), directory=ROOT)
        self.assertEqual(issues, check(msleep_args(self.out), directory=ROOT))
        self.assertEqual(sorted(index.natives), ["app.duration", "app.remaining", "zephyr.msleep"])
        duration = index.natives["app.duration"]
        self.assertEqual((duration.id, duration.args, duration.result, duration.effects,
                          duration.binding, duration.c_function),
                         (1, ("u32",), "i32", "nonblocking", "adapter", "app_duration"))
        self.assertIsNone(index.natives["app.remaining"].result)
        self.assertEqual(index.natives["zephyr.msleep"].effects, "may-block")
        self.assertTrue({"app", "zephyr"} <= index.namespaces)
        self.assertEqual(index.traits["sleepy"].file, self.trait)
        self.assertFalse(self.out.exists())

    def test_declaration_location_is_in_the_trait_file(self):
        _, index = inspect(msleep_args(self.out), directory=ROOT)
        name = index.natives["app.duration"].name_location
        self.assertEqual((name.file, name.line, name.column), (self.trait, 4, 14))
        text = Path(self.trait).read_text(encoding="utf-8")
        self.assertEqual(text[name.start:name.end], "app.duration")
        declaration = index.natives["app.duration"].declaration
        self.assertTrue(text[declaration.start:declaration.end].startswith("(defnative app.duration"))
        ref = self.refs(index, 3)[(29, "native", "app.duration")]
        self.assertEqual(ref.target, name)

    def test_alias_resolves_to_canonical_name(self):
        _, index = inspect(msleep_args(self.out), directory=ROOT)
        scope = index.scopes[self.policy]
        self.assertEqual(scope.aliases, {"z": "zephyr"})
        self.assertIn("zephyr", scope.imports)
        self.assertEqual(scope.alias_locations["z"].line, 1)
        ref = self.refs(index, 3)[(19, "native", "zephyr.msleep")]
        self.assertEqual(ref.location.end - ref.location.start, len("z.msleep"))

    def test_local_references_point_at_their_binding(self):
        _, index = inspect(msleep_args(self.out), directory=ROOT)
        uses = [r for r in index.references if r.kind == "local" and r.name == "n"]
        self.assertEqual([(r.location.line, r.location.column) for r in uses], [(3, 42), (4, 3)])
        self.assertTrue(all(r.target == uses[0].target and r.target.line == 2 for r in uses))

    def test_partial_index_survives_a_later_error(self):
        text = Path(self.policy).read_text(encoding="utf-8").replace("z.msleep", "z.nosleep")
        issues, index = inspect(msleep_args(self.out), directory=ROOT,
                                overrides={self.policy: text})
        self.assertEqual(issues[0].message, "unknown fixture export: zephyr.nosleep")
        self.assertIn("app.duration", index.natives)
        self.assertEqual(index.scopes[self.policy].aliases, {"z": "zephyr"})
        self.assertIn((4, "native", "app.remaining"), self.refs(index, 3))

    def test_override_text_is_indexed(self):
        text = Path(self.policy).read_text(encoding="utf-8").replace(
            "(import zephyr as z)", "(import zephyr as zz)").replace("z.msleep", "zz.msleep")
        issues, index = inspect(msleep_args(self.out), directory=ROOT,
                                overrides={self.policy: text})
        self.assertEqual([i.severity for i in issues], ["warning"])
        self.assertEqual(index.scopes[self.policy].aliases, {"zz": "zephyr"})

    def test_recording_is_scoped_to_the_call(self):
        inspect(msleep_args(self.out), directory=ROOT)
        self.assertIsNone(facts.active())

    def test_usage_error_gives_an_empty_index(self):
        issues, index = inspect(["--no-such-option"], directory=ROOT)
        self.assertEqual(issues[0].severity, "error")
        self.assertEqual((dict(index.natives), index.references), ({}, ()))


class OptionTablesTest(unittest.TestCase):
    """The parsers accept exactly the shared option tables."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "never-created"

    def first_error(self, trait_text=None, policy_text=None):
        overrides = {}
        if trait_text is not None:
            overrides[str(MSLEEP / "sleepy.lizp")] = trait_text
        if policy_text is not None:
            overrides[str(MSLEEP / "policy.lizp")] = policy_text
        issues = check(msleep_args(self.out), directory=ROOT, overrides=overrides)
        errors = [i for i in issues if i.severity == "error"]
        return errors[0].message if errors else None

    def test_required_options_are_allowed_options(self):
        self.assertLessEqual(options.DEFNATIVE_REQUIRED, options.DEFNATIVE_OPTIONS)
        self.assertLessEqual(options.NATIVE_OPTIONS, options.DEFNATIVE_OPTIONS)
        self.assertLessEqual(options.TRAIT_REQUIRED, options.TRAIT_OPTIONS)
        self.assertLessEqual(options.BEHAVIOR_REQUIRED, options.BEHAVIOR_OPTIONS)
        self.assertTrue(set(options.VM_LIMITS).isdisjoint(options.VM_FLAGS))
        self.assertIn("may-block", options.EFFECTS)

    def test_unknown_options_are_rejected_everywhere(self):
        trait = (MSLEEP / "sleepy.lizp").read_text(encoding="utf-8")
        policy = (MSLEEP / "policy.lizp").read_text(encoding="utf-8")
        self.assertIsNone(self.first_error())
        self.assertIn(":bogus", self.first_error(
            trait_text=trait.replace(":result u32", ":result u32 :bogus 1")))
        self.assertIn(":bogus", self.first_error(
            trait_text=trait.replace(":max-call-ms 1000", ":max-call-ms 1000 :bogus 1")))
        self.assertIn(":bogus", self.first_error(
            trait_text=trait.replace(":binding adapter)", ":binding adapter :bogus 1)", 1)))
        self.assertIsNotNone(self.first_error(
            policy_text=policy.replace(":package-version 2", ":package-version 2 :bogus 1")))

    def test_every_effect_and_binding_value_is_accepted(self):
        trait = (MSLEEP / "sleepy.lizp").read_text(encoding="utf-8")
        for effect in options.EFFECTS:
            for binding in options.BINDING_KINDS:
                text = trait.replace(":effects nonblocking :binding adapter)",
                                     f":effects {effect} :binding {binding})", 1)
                message = self.first_error(trait_text=text)
                self.assertFalse(message and ("effects" in message or "binding kind" in message),
                                 (effect, binding, message))


if __name__ == "__main__":
    unittest.main()
