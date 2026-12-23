import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from frontends.lizp.analysis import check, check_static
from frontends.lizp.lower import lower_forms
from frontends.lizp.reader import Diagnostic, Limits, Span, read, scan
from frontends.lizp.resolve import EntryBinding, FixtureExports, FixtureInterface
from frontends.lizp.static_build import render_static
from frontends.lizp.static_compose import compose
from frontends.lizp.static_eval import evaluate_constants, evaluate_file
from frontends.lizp.tests.static_core import read_core
from frontends.lizp.static_values import STRING


class StringReaderTests(unittest.TestCase):
    def test_tokens_and_payload_are_distinct(self):
        text = r'''; "comment
"MiXeD; ()',@` \"\\\n\r\t\u{1}\u{00007F}\u{10ffff}λ"Tail""'''
        word, tail, empty = read(text, "strings")
        self.assertEqual(word.value, "MiXeD; ()',@` \"\\\n\r\t\x01\x7f\U0010ffffλ")
        self.assertEqual(word.span, Span("strings", text.index('"', text.index("\n")),
                                         text.index("Tail"), 2, 1))
        self.assertEqual(tail.name, "tail")
        self.assertEqual(empty.value, "")
        self.assertEqual([t.kind for t in scan(text, comments=True)],
                         ["comment", "string", "atom", "string"])
        self.assertEqual(read('""', limits=Limits(ast_nodes=1))[0].value, "")
        with self.assertRaisesRegex(Diagnostic, "AST node limit"):
            read('""""', limits=Limits(ast_nodes=1))

    def test_escape_errors_at_backslash_and_controls_at_their_source(self):
        prefix = '; λ\n  "🖐'
        for bad, message in (
            (r"\q", "unknown"), (r"\101", "unknown"), (r"\x41", "unknown"),
            (r"\u1", "expected"), (r"\u{}", "ASCII hex"), (r"\u{FfFFFF0}", "ASCII hex"),
            (r"\u{０}", "ASCII hex"), (r"\u{ff", "ASCII hex"),
            (r"\u{0}", "NUL"), (r"\u{d800}", "scalar"), (r"\u{DFFF}", "scalar"),
            (r"\u{110000}", "scalar"), ("\\\r\n", "line continuation"),
            ("\t", "raw control"), ("\0", "raw control"), ("\x1f", "raw control"),
            ("\x7f", "raw control"), ("\x9f", "raw control"),
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(Diagnostic, message) as caught:
                read(prefix + bad + '"', "strings")
            span = caught.exception.span
            self.assertEqual((span.start, span.line, span.column), (len(prefix), 2, 5))
            self.assertGreater(span.end, span.start)
        for bad in ('"unfinished', '"unfinished\\', '"one\ntwo"', '"one\rtwo"'):
            with self.subTest(bad=bad), self.assertRaisesRegex(Diagnostic, "unterminated") as caught:
                read("\n " + bad, "strings")
            self.assertEqual(caught.exception.span, Span("strings", 2, 3, 2, 2))

    def test_both_byte_limits_are_inclusive(self):
        opening = Span("strings", 2, 3, 2, 2)
        for valid, invalid, message in (
            ('"' + 'é' * 384 + '"', '"' + 'é' * 384 + 'a"', "768 decoded"),
            ('"' + '🌍' * 192 + '"', '"' + '🌍' * 193 + '"', "768 decoded"),
            ('"' + r'\u{000041}' * 409 + 'aaaa"', '"' + r'\u{000041}' * 409 + 'aaaaa"', "4096 source"),
        ):
            with self.subTest(message=message):
                self.assertTrue(read("\n " + valid, "strings")[0].value)
                with self.assertRaisesRegex(Diagnostic, message) as caught:
                    read("\n " + invalid, "strings")
                self.assertEqual(caught.exception.span, opening)
        with self.assertRaisesRegex(Diagnostic, "source size"):
            read('"é"', limits=Limits(source_bytes=3))
        with self.assertRaisesRegex(Diagnostic, "token length"):
            read("x" * 257)


class StaticStringTests(unittest.TestCase):
    def compile(self, source):
        return evaluate_file(read_core(source, "strings"))

    def error(self, source, message, use, origin=None):
        with self.assertRaisesRegex(Diagnostic, message) as caught:
            self.compile(source)
        span = caught.exception.span
        self.assertEqual(source[span.start:span.end], use)
        if origin:
            self.assertIn(f"expected type from strings:{origin}", caught.exception.message)

    def test_file_and_graph_value_paths(self):
        file_source = r'''
(defvar profile "Normal")
(defconst previous (let ((s profile)) (progn "unused" s)) :type STRING)
(when (/= (setf profile (if t "café" "")) "caf\u{E9}") (assert nil))
(assert (/= profile "cafe\u{301}"))
(assert (not (= profile "CAFÉ")))
(assert (or t (= "" "unselected")))
'''
        self.assertEqual(self.compile(file_source).exports[0].cell.value, "Normal")
        graph_source = r'''
(defconst forward feat.station.title)
(defconst public (if (= forward feat.station.public-title) forward feat.missing.value))
(deffeature service
  (defprop title string :default "")
  (defprop optional string)
  (defconst public-title title))
(deffeature named-service :include service (defprop title string :default previous))
(feature-group services :label services
  (defconst banner profile)
  (feature station :label station :compatible named-service :title profile)
  (feature fallback :label fallback :compatible named-service)
  (feature empty :label empty :compatible service))
(assert (= feat.fallback.public-title "Normal"))
(assert (= feat.empty.title ""))
(assert (= feat.services.banner forward))
'''
        result = self.compile(file_source + graph_source)
        self.assertEqual([(x.name, x.cell.type, x.cell.value) for x in result.exports],
                         [("previous", STRING, "Normal"), ("forward", STRING, "café"),
                          ("public", STRING, "café")])
        self.assertTrue(all(not node.enabled for node in result.nodes))
        self.assertIsNone(result.nodes[-1].properties["optional"].cell)

    def test_local_type_contexts_include_unselected_paths(self):
        for source, message, use, origin in (
            ('(defvar x "")\n(setf x 1)', "expected type.string", "1", "1:9"),
            ('(defconst x 1 :type string)', "expected type.string", "1", "1:21"),
            ('(defconst x (if t "" 1))', "expected type.string", "1", "1:19"),
            ('(= "" nil)', "expected type.string", "nil", "1:4"),
            ('(= 1 "")', "expected type.i32/type.u32", '""', "1:4"),
            ('(< "a" "b")', "expected type.i32/type.u32", '"a"', None),
            ('(when nil (+ 1 "1"))', "expected type.i32/type.u32", '"1"', None),
            ('(i32 "42")', "expected type.i32/type.u32", '"42"', None),
            ('(not "")', "expected type.bool", '""', None),
            ('(when "" (feature-group x))', "expected type.bool", '""', None),
            ('(feature-group x :enabled "")', "expected type.bool", '""', None),
            ('(deffeature s (defprop title string :min 1))', "requires an integer property", ":min", None),
            ('(deffeature s (defprop title string :default 0))', "expected type.string", "0", "1:30"),
            ('(deffeature s (defprop title string))\n(feature x :compatible s :title nil)',
             "expected type.string", "nil", "1:30"),
            ('(deffeature s (defprop title string :required t))\n(feature x :compatible s :enabled t)',
             "missing required property: title", "x", None),
        ):
            with self.subTest(source=source):
                self.error(source, message, use, origin)

    def test_restricted_demand_never_selects_structure_by_string_truthiness(self):
        prefix = '(defvar flag feat.g.title)\n(setf flag "bad")\n'
        suffix = '(feature-group g :label g (defconst title "ok"))'
        self.error(prefix + '(when flag (feature-group g))\n' + suffix, "expected type.bool", "flag")
        self.error(prefix + '(feature-group item :enabled flag)\n' + suffix, "expected type.bool", "flag")
        result = self.compile('(defconst select "yes")\n'
                              '(when (= select "yes") (feature-group item :enabled (/= select "")))')
        self.assertEqual([(node.name.name, node.enabled) for node in result.nodes], [("item", True)])

    def test_selected_deferred_type_errors(self):
        nodes = '''
(feature-group group :label g
  (defconst number (u32 3))
  (defconst title "ok"))
'''
        for prefix, message, use in (
            ('(assert (= feat.g.title feat.g.number))', "expected type.string", "feat.g.number"),
            ('(assert (= feat.g.number feat.g.title))', "expected type.u32", "feat.g.title"),
            ('(assert (< feat.g.title feat.g.title))', "expected type.i32/type.u32", "feat.g.title"),
            ('(defconst x (if t feat.g.number ""))', "expected type.string", "feat.g.number"),
            ('(defconst x (if t feat.g.title u32.min))', "expected type.u32", "feat.g.title"),
            ('(defvar s feat.g.title)\n(setf s feat.g.number)', "expected type.string", "feat.g.number"),
            ('(defvar s feat.g.title)\n(setf s 2)', "expected type.string", "2"),
            ('(assert feat.g.title)', "expected type.bool", "feat.g.title"),
            ('(defconst x (u32 feat.g.title))', "expected type.i32/type.u32", "feat.g.title"),
        ):
            with self.subTest(prefix=prefix):
                self.error(prefix + nodes, message, use)
        self.error('(when (= feat.g.title "") (feature-group blocked))' + nodes,
                   "forbidden dotted dependency", '(= feat.g.title "")')
        self.assertEqual(self.compile('(defconst x (if nil feat.g.number ""))' + nodes)
                         .exports[0].cell.value, "")

    def test_deferred_type_diagnostics_keep_use_and_context(self):
        nodes = '(feature-group group :label g (defconst title "ok"))'
        for rhs in ("4294967295", "(+ 2147483647 1)", "(+ 4294967295 1)"):
            with self.subTest(rhs=rhs):
                self.error(f'(defvar x feat.g.title)\n(setf x {rhs})\n' + nodes,
                           "expected type.string", rhs, "1:9")
        for test in ("t", "(not nil)"):
            with self.subTest(test=test):
                source = f'(defconst x (if {test} feat.g.title 1))\n' + nodes
                self.error(source, "expected type.i32/type.u32", "feat.g.title",
                           f"1:{source.index('1))') + 1}")

    def test_header_byte_budget_counts_shared_present_values_in_order(self):
        source = '(defconst seed "' + 'a' * 768 + '")\n'
        source += '(defconst tail "' + 'b' * 64 + '")\n'
        source += '(feature-group g (defconst value seed))\n'
        source += "".join(f'(feature-group g{i} (defconst value seed))\n' for i in range(1300))
        result = self.compile(source)
        outputs, _ = render_static(result)
        self.assertIn(r'\142' * 64, outputs[0][1])
        self.error_at_render(source.replace('b' * 64, 'b' * 65), "(defconst tail")
        order = """
(defconst global "g")
(deffeature s (defconst first "c") (defprop p string :default "p"))
(feature a :compatible s (feature-group child (defconst next "b")))
(feature-group b (defconst last "d"))
"""
        for limit, crossing in enumerate(("(defprop p", "(defconst first", "(defconst next",
                                          "(defconst last", "(defconst global")):
            with self.subTest(limit=limit), patch("frontends.lizp.static_build._HEADER_STRING_BYTES", limit):
                self.error_at_render(order, crossing)

        repeated = """\
(deffeature s (defprop p string :default "v"))
(feature first :compatible s)
(feature second :compatible s)
"""
        with patch("frontends.lizp.static_build._HEADER_STRING_BYTES", 1):
            with self.assertRaisesRegex(Diagnostic, r"member p of node second at strings:3:10") as caught:
                render_static(self.compile(repeated))
        self.assertEqual(caught.exception.span.line, 1)

    def error_at_render(self, source, starts_with):
        with self.assertRaisesRegex(Diagnostic, "string export limit") as caught:
            render_static(self.compile(source))
        self.assertTrue(source[caught.exception.span.start:].startswith(starts_with))

    def test_behavior_shared_constants_and_raw_do_not_accept_strings(self):
        for source in ('(defconst x "")', '(defconst x 0 :type string)',
                       '(defconst x (if t 1 (progn "hidden" 2)))'):
            with self.subTest(source=source), self.assertRaisesRegex(Diagnostic, "static backend"):
                evaluate_constants(read(source))
        with tempfile.TemporaryDirectory() as root:
            for source in ('(behavior b (if t 1 "hidden"))', '(defconst x "") (behavior b 1)'):
                issues = check(["policy.lizp", "--emit", "raw", "--out-dir", "out"], directory=root,
                               overrides={"policy.lizp": source})
                self.assertIn("static backend", issues[0].message)
                self.assertEqual(issues[0].location.start, source.index('"'))

    def test_behavior_ast_ingress_rejects_strings_before_expansion(self):
        for source in ('(behavior b "123")',
                       '(behavior b (dotimes (k 0) "hidden") 1)',
                       '(defmacro unused () `"hidden") (behavior b 1)',
                       '(defmacro ignore (arg) `1) (behavior b (ignore "hidden"))'):
            with self.subTest(source=source):
                with self.assertRaisesRegex(Diagnostic, "static backend") as caught:
                    lower_forms({"strings": read(source, "strings")}, fixtures=FixtureExports(),
                                interfaces=(FixtureInterface("b", 1, (EntryBinding(None, 0),)),),
                                tier="templates")
                self.assertEqual(caught.exception.span.start, source.index('"'))

    def test_utf8_and_fragment_locations_match_direct_and_composed_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second = root / "first.lizp", root / "second.lizp"
            first.write_bytes('(defvar x "déjà")'.encode())
            second.write_bytes('; 🌍\r\n(setf x "é'.encode() + b"\xe2\x82!")
            direct = check([str(second), "--emit", "static", "--out-dir", "out"], directory=root)
            composed = check_static([first, second], directory=root, output_dir="out")
            self.assertEqual(direct, composed)
            issue, = composed
            self.assertEqual((issue.location.start, issue.location.line, issue.location.column),
                             (len('; 🌍\r\n(setf x "é'), 2, 11))
            self.assertIn("valid UTF-8", issue.message)
            first.write_text('(defvar x "incomplete', encoding="utf-8")
            second.write_text('completed")', encoding="utf-8")
            with self.assertRaisesRegex(Diagnostic, "unterminated") as caught:
                compose([first, second])
            self.assertEqual(caught.exception.span, Span(str(first), 10, 11, 1, 11))
            first.write_text('(defvar x "déjà")', encoding="utf-8")
            second.write_text('(setf x 1)', encoding="utf-8")
            issue, = check_static([first, second], directory=root, output_dir="out")
            self.assertEqual((issue.location.file, issue.location.column), (str(second), 9))
            self.assertIn(f"expected type from {first}:1:9", issue.message)
