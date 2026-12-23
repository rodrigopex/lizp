import unittest
from unittest.mock import patch

from frontends.lizp import scalar, static_versions
from frontends.lizp.lower import lower_sources
from frontends.lizp.reader import Diagnostic, read
from frontends.lizp.resolve import FixtureExports
from frontends.lizp.static_eval import EvalLimits, check, evaluate, evaluate_constants, evaluate_file
from frontends.lizp.tests.static_core import read_core
from frontends.lizp.static_values import StringValue
from frontends.lizp.tests.test_lower import interface


SOURCE = "format.lizp"
GRAPH = "(feature-group marker)\n"


def quote(text):
    escapes = {"\\": r"\\", '"': r'\"', "\n": r"\n", "\t": r"\t", "\r": r"\r"}
    return '"' + "".join(escapes.get(char, char) for char in text) + '"'


class _StaticCases(unittest.TestCase):
    def file(self, text):
        return evaluate_file(read_core(text, SOURCE))

    def value(self, expression):
        node, = read(expression, SOURCE)
        return evaluate(node).value.value

    def error(self, source, message, use=None):
        with self.assertRaisesRegex(Diagnostic, message) as caught:
            self.file(source)
        error = caught.exception
        if use is not None:
            self.assertEqual(source[error.span.start:error.span.end], use)
        return error


class StaticFormatTests(_StaticCases):
    def test_examples_and_template_escapes(self):
        examples = (
            ('(format "{{{1}}} {0} {1}" "bytes" 3)', "{3} bytes 3"),
            ('(format "{:#010x} {:+d} {:,} {:#_b}" (u32 255) 4 1048576 31)',
             "0x000000ff +4 1,048,576 0b1_1111"),
            ('(format "[{:.1s}] [{:*^4}] {}" "éλ" t nil)', "[é] [*t**] nil"),
            ('(format "{:o}/{:X}/{:x}" 15 255 -1)', "17/FF/-1"),
            (r'(format "\u{7B}0\u{7D} {{\n}}" "λ")', "λ {\n}"),
            ('(format "no {{}}, no args")', "no {}, no args"),
            ('(format "")', ""),
        )
        for expression, expected in examples:
            with self.subTest(expression=expression):
                self.assertEqual(self.value(expression), expected)
                result = self.file(GRAPH + f"(defconst result {expression})")
                self.assertEqual(result.exports[0].cell, StringValue(expected))

    def test_scalar_fields_match_python(self):
        groups = (
            ("-2147483648", -2147483648,
             ("", "d", "#b", "#o", "#x", "#X", "15,d", "_", "_b", "_o", "_X",
              "*>18d", "🍋^15", " =+16,d", "+016,d", "0>16", "0=16", "15_")),
            ("u32.max", 4294967295,
             ("", " #014x", "*>+17d", "+#014_X", "013,d", "🚀^13", "-16b", "=+13")),
            (quote("éλz"), "éλz",
             ("", "s", "4", "^4", "🟢^4.2s", "<7.0", ".768", "\\<6", '">6s', "0>6")),
            ("t", "t", (".0", "4.1s", "^4", "*<8", "🟢>3.1")),
            ("nil", "nil", ("", ".2", ">7.1s", "^8", "6s")),
        )
        for argument, value, specs in groups:
            for spec in specs:
                with self.subTest(argument=argument, spec=spec):
                    template = quote("{:" + spec + "}")
                    self.assertEqual(self.value(f"(format {template} {argument})"), format(value, spec))

    def test_selected_arguments_run_once_in_source_order(self):
        expression = '(format "{1} {0} {1}" (u32 -1) (i32 u32.max))'
        for prefix in ("", GRAPH):
            with self.subTest(prefix=prefix):
                source = prefix + f"(defconst text {expression})"
                result = self.file(source)
                self.assertEqual(result.exports[0].cell.value, "-1 4294967295 -1")
                self.assertEqual([source[warning.span.start:warning.span.end] for warning in result.warnings],
                                 ["(u32 -1)", "(i32 u32.max)"])
        self.error('(defconst line (format "{1} {0}" (/ 1 0) (+ i32.max 1)))',
                   "division by zero", "0")

    def test_format_is_pure_and_does_not_hide_structural_dependencies(self):
        self.error('(defvar n 1) (format "{}" (if t n (setf n 3)))', "pure static", "(setf n 3)")
        self.error('(format "{}" (when t 1))', "expected a scalar value", "(when t 1)")
        text = '''
(defvar title "")
(setf title (format "{:+d}" 3))
(deffeature s (defprop title string :default title))
(when (= title "+3")
  (feature item :label item :compatible s :title (format "{}" title)))
(defconst result (format "[{}]" feat.item.title))
'''
        self.assertEqual(self.file(text).exports[0].cell.value, "[+3]")
        self.error('''
(feature-group later :label later (defconst n 1))
(defconst tag (format "{}" feat.later.n))
(when (= tag "1") (feature-group conditional))
''', "forbidden dotted dependency in structural guard")

    def test_grammar_and_literal_requirement_apply_to_dead_paths(self):
        failures = (
            ('(format)', "written string literal"),
            ('(format name)', "written string literal"),
            ('(format (progn "{}") 1)', "written string literal"),
            ('(format "{" 1)', r"unmatched '\{'"),
            ('(format "}")', r"unmatched '\}'"),
            ('(format "{} {}" 1)', "missing format argument 1"),
            ('(format "{2}" 1 2)', "missing format argument 2"),
            ('(format "{1}" 1 2)', "unused format argument 0"),
            ('(format "{{}}" 1)', "unused format argument 0"),
            ('(format "{} {0}" 1)', "mix automatic and explicit"),
            ('(format "{0} {}" 1)', "mix automatic and explicit"),
            ('(format "{0:{1}}" 1 2)', "nested field"),
        )
        failures += tuple((f'(format "{{{name}}}" 1)', "unsupported format field")
                          for name in ("name", "0.x", "0[0]", "!r", "0!s", "0!a", "00", "64", "-1", "９"))
        failures += tuple((f'(format "{{:{spec}}}" 1)', "unsupported specifier")
                          for spec in ("n", "%", ".2f", ",x", "#d", "#", "00d", ".01", "１", "5 d"))
        failures += ((r'(format "{:\n^3}" "a")', "invalid fill"),)
        for expr, message in failures:
            with self.subTest(expr=expr):
                self.error(f"(when nil {expr})", message)
        self.error('(when nil (format "{name}" 1))', "unsupported format field", '"{name}"')
        self.error('(defconst alias "{}") (format alias 1)', "written string literal", "alias")

    def test_static_and_pending_type_checks(self):
        for expr, argument, want, actual in (
            ('(format "{:x}" "x")', '"x"', "type.i32/type.u32", "type.string"),
            ('(format "{:d}" nil)', "nil", "type.i32/type.u32", "type.bool"),
            ('(format "{:s}" (u32 1))', "(u32 1)", "type.string/type.bool", "type.u32"),
            ('(format "{:=5}" "x")', '"x"', "type.i32/type.u32", "type.string"),
            ('(format "{:05}" t)', "t", "type.i32/type.u32", "type.bool"),
        ):
            with self.subTest(expr=expr):
                error = self.error(f"(when nil {expr})", f"expects {want}, got {actual}", argument)
                self.assertIn("template at format.lizp:", error.message)
        self.error('''
(feature-group graph :label graph (defconst flag nil))
(format "{:d}" feat.graph.flag)
''', "expects type.i32/type.u32, got type.bool", "feat.graph.flag")
        self.assertEqual(self.file('(when nil (format "{:d}" feat.absent.flag))').exports, ())
        self.error('(when nil (format "{:s}" (+ 1 feat.g.n)))',
                   "expects type.string/type.bool, got type.i32/type.u32", "(+ 1 feat.g.n)")
        for source in ('(when nil (format "{0:s} {0} {0:d}" feat.missing.x))',
                       '(assert t :message (format "{0:x} {0:s}" feat.missing.x))'):
            self.error(source, "incompatible format fields", "feat.missing.x")

    def test_pending_write_types_do_not_force_previous_values_to_format(self):
        for old, new, expected in (
            ("0", "1", "1"),
            ("nil", "t", "t"),
            ('"before"', '"after"', "after"),
            ("(u32 0)", "(+ 2 3)", "5"),
        ):
            with self.subTest(old=old, new=new):
                result = self.file(f'''
(defvar n feat.g.v)
(setf n {new})
(when (= (format "{{}}" n) "{expected}") (feature-group child))
(feature-group enabled :enabled (= (format "{{}}" n) "{expected}"))
(feature-group g :label g (defconst v {old}))
''')
                child, enabled, _ = result.nodes
                self.assertEqual(child.name.name, "child")
                self.assertTrue(enabled.enabled)
                result = self.file(f'''
(defconst first feat.g.out)
(feature-group g :label g
  (defvar n feat.g.v)
  (setf n {new})
  (defconst out (format "{{}}" n))
  (defconst v {old}))
''')
                self.assertEqual(result.exports[0].cell.value, expected)

    def test_incompatible_provisional_payloads_raise_located_language_errors(self):
        for old, new, annotation, spec, message in (
            ("0", "1", "string", "s", "expects type.string/type.bool, got type.i32/type.u32"),
            ('"old"', '"new"', "i32", "d", "expects type.i32/type.u32, got type.string"),
        ):
            with self.subTest(annotation=annotation):
                forms = f'''
(defvar n feat.g.v)
(setf n {new})
(defconst typed n :type {annotation})
'''
                # The raw producer may disagree with the declared type until
                # validation. It must never reach Python's scalar formatter.
                source = forms + f'''
(when (= (format "{{:{spec}}}" typed) "") (feature-group child))
(feature-group g :label g (defconst v {old}))
'''
                self.error(source, message, "typed")
                source = f'''
(assert nil :message feat.g.out)
(feature-group g :label g {forms}
  (defconst out (format "{{:{spec}}}" typed))
  (defconst v {old}))
'''
                error = self.error(source, "static assertion failed", "nil")
                self.assertIn("could not evaluate assertion message at", error.message)
                self.assertIn(message, error.message)

    def test_count_and_byte_boundaries(self):
        args = " 1" * 64
        fields = "".join("{" + str(i) + "}" for i in reversed(range(64)))
        self.assertEqual(self.value(f'(format "{fields}"{args})'), "1" * 64)
        self.assertEqual(self.value('(format "' + "{}" * 64 + '"' + args + ')'), "1" * 64)
        self.error(f'(when nil (format "{fields}"{args} 2))', "at most 64 arguments", "2")
        self.error(f'(when nil (format "{fields}{{0}}"{args}))', "exceeds 64 fields")
        self.error('(when nil (format "{:769}" ""))', "width exceeds 768", '"{:769}"')
        self.error('(when nil (format "{:.769}" ""))', "precision exceeds 768", '"{:.769}"')
        for expression in ('(format "{:768}" "")', '(format "é{:é<383}" "")',
                           '(format "{:.768}" "' + 'é' * 384 + '")'):
            self.assertEqual(len(self.value(expression).encode("utf-8")), 768)
        for expression in ('(format "{:768}x" "")', '(format "é{:é<384}" "")',
                           '(format "{0}{0}" "' + 'é' * 193 + '")'):
            with self.subTest(expression=expression):
                self.error(expression, "result exceeds 768 UTF-8 bytes", expression)
                self.assertEqual(self.file(f"(when nil {expression})").exports, ())

    def test_parsing_and_appending_charge_work(self):
        form, = read('(format "ééé")', SOURCE)
        self.assertEqual(check(form, limits=EvalLimits(work=6)).value, "type.string")
        with self.assertRaisesRegex(Diagnostic, "work limit"):
            check(form, limits=EvalLimits(work=5))
        self.assertEqual(evaluate(form, limits=EvalLimits(work=14)).value.value, "ééé")
        with self.assertRaisesRegex(Diagnostic, "work limit"):
            evaluate(form, limits=EvalLimits(work=13))

    def test_format_is_not_available_to_shared_constants_or_behavior(self):
        form = read('(defconst s (format "text"))', SOURCE)
        with self.assertRaisesRegex(Diagnostic, "unsupported static form: format"):
            evaluate_constants(form)
        options = dict(fixtures=FixtureExports(), interfaces=(interface(),))
        with self.assertRaises(Diagnostic):
            lower_sources({SOURCE: '(behavior demo (format "{}" 1))'}, **options)


class StaticAssertionMessageTests(_StaticCases):
    def test_message_is_checked_but_evaluated_only_on_failure(self):
        text = '''
(defvar n 7)
(assert t :message (format "{}" (/ 1 0)))
(assert t :message (format "{:768}x" ""))
(assert t :message (format "{:d}" feat.missing.value))
(when nil (assert nil :message feat.missing.value))
(assert t :message (format "{}" (u32 -1)))
(defconst exported n)
'''
        result = self.file(text)
        self.assertEqual(tuple(export.cell.value for export in result.exports), (7,))
        self.assertEqual(result.warnings, ())
        for assertion, error, use in (
            ('(assert t :message 1)', "expected type.string", "1"),
            ('(assert t "note")', "only accepts the :message", '"note"'),
            ('(assert t :message)', "requires a value", ":message"),
            ('(assert t :message "one" :message "two")', "only one", ":message"),
            ('(assert t :message unknown)', "unknown static name", "unknown"),
            ('(assert t :message (setf n "x"))', "pure static", '(setf n "x")'),
            ('(assert t :message (format "{:x}" "bad"))', "got type.string", '"bad"'),
            ('(assert nil :message (format "{"))', "unmatched", '"{"'),
        ):
            with self.subTest(assertion=assertion):
                self.error(f'(defvar n "") (when nil {assertion})', error, use)

    def test_failure_reports_values_source_order_and_message(self):
        for prefix in ("", GRAPH):
            text = prefix + '(defvar size 12)\n(assert (<= size 10) :message (format "{} exceeds {}" size 10))'
            with self.subTest(prefix=prefix):
                error = self.error(text, "static assertion failed", "(<= size 10)")
                line = 2 if not prefix else 3
                self.assertEqual(error.message.splitlines(), [
                    "static assertion failed: condition evaluated to nil (type.bool)",
                    f"  operand at {SOURCE}:{line}:13 [offsets {text.index('size 10')}.."
                    f"{text.index('size 10') + 4}): 12 (type.i32); binding size at {SOURCE}:{line - 1}:9",
                    f"  operand at {SOURCE}:{line}:18 [offsets {text.index('10')}.."
                    f"{text.index('10') + 2}): 10 (type.i32)",
                    "  message: 12 exceeds 10",
                ])

    def test_root_condition_is_evaluated_once_and_short_circuits(self):
        for prefix in ("", GRAPH):
            with self.subTest(prefix=prefix):
                first = "(= (+ 1 1) 2)"
                skipped = "(= (/ 1 0) 0)" if not prefix else "(= feat.absent.value 0)"
                text = prefix + f"(assert (and {first} nil {skipped}))"
                # Observe the only addition across both evaluator routes.
                with patch.object(scalar, "integer_math", wraps=scalar.integer_math) as math:
                    with patch.object(static_versions, "integer_math", math):
                        error = self.error(text, "static assertion failed", f"(and {first} nil {skipped})")
                self.assertEqual([call.args[0] for call in math.call_args_list], ["+", "="])
                self.assertIn("t (type.bool)", error.message)
                self.assertEqual(error.message.count("operand at"), 2)
                self.assertNotIn("absent", error.message)
                self.assertNotIn("division", error.message)

    def test_operand_limit_counts_only_evaluated_operands(self):
        for prefix in ("", GRAPH):
            text = prefix + "(assert (and" + " t" * 10 + " nil (= (/ 1 0) 0)))"
            error = self.error(text, "static assertion failed")
            self.assertEqual(error.message.count("operand at"), 8)
            self.assertIn("3 more evaluated operand(s) omitted", error.message)

    def test_if_and_let_report_only_their_direct_operands(self):
        for prefix in ("", GRAPH):
            for condition, expected in (
                ("(if t nil (= (/ 1 0) 0))", ["t", "nil"]),
                ("(let ((n (+ 1 2))) t (= n 0))", ["3", "t", "nil"]),
                ("(or (= 1 2) nil)", ["nil", "nil"]),
            ):
                with self.subTest(prefix=prefix, condition=condition):
                    error = self.error(prefix + f"(assert {condition})", "static assertion failed", condition)
                    self.assertEqual([line.split(": ", 1)[1].split(" ", 1)[0]
                                      for line in error.message.splitlines()[1:]], expected)

    def test_multiline_operand_keeps_original_end_offset(self):
        operand = "(+ 1\n  2)"
        for prefix in ("", GRAPH):
            text = prefix + f"; 🌍\r\n(assert (= {operand} 0))"
            with self.subTest(prefix=prefix):
                error = self.error(text, "static assertion failed", f"(= {operand} 0)")
                start = text.index(operand)
                line = 2 + bool(prefix)
                self.assertIn(f"operand at {SOURCE}:{line}:12 [offsets {start}..{start + len(operand)}): "
                              "3 (type.i32)", error.message)

    def test_restricted_assertions_report_produced_type_without_forcing_fixed_type(self):
        routes = (
            "(feature-group g :label g :enabled {flag} (defconst v {old}))",
            "(when {flag} (feature-group child)) (feature-group g :label g (defconst v {old}))",
        )
        for route in routes:
            for flag in ("t", "ok"):
                source = '''
(defvar n feat.g.v)
(setf n nil)
(defvar ok t)
(setf ok (progn (assert (and n t) :message (format "{}" n)) t))
''' + route.format(flag=flag, old="t")
                with self.subTest(route=route, flag=flag):
                    error = self.error(source, "static assertion failed", "(and n t)")
                    self.assertIn("nil (type.bool); binding n", error.message)
                    self.assertIn("message: nil", error.message)

            for annotation, replacement, old, detail in (
                ("string", "1", "0", "1 (type.i32/type.u32, pending)"),
                ("i32", '"next"', '"previous"', '"next" (type.string)'),
            ):
                source = f'''
(defvar n feat.g.v)
(setf n {replacement})
(defconst typed n :type {annotation})
(defvar ok t)
(setf ok (progn (assert (progn typed nil)) t))
''' + route.format(flag="ok", old=old)
                with self.subTest(route=route, annotation=annotation):
                    error = self.error(source, "static assertion failed", "(progn typed nil)")
                    self.assertIn(detail + "; binding typed", error.message)
                    ordinary = source.replace(route.format(flag="ok", old=old),
                                              route.format(flag="t", old=old))
                    self.error(ordinary, "type mismatch", "n")

    def test_graph_demand_uses_assertion_source_versions_and_reports_origins(self):
        error = self.error('''
(defvar n 3)
(deffeature device
  (defprop capacity i32 :default 8)
  (assert (>= n capacity) :message (format "{}/{}" n feat.unit.capacity)))
(setf n 20)
(feature unit :label unit :compatible device)
''', "static assertion failed", "(>= n capacity)")
        self.assertIn(f"schema device, feature unit at {SOURCE}:7:10", error.message)
        self.assertIn("3 (type.i32); binding n", error.message)
        self.assertIn("8 (type.i32); binding capacity", error.message)
        self.assertIn("message: 3/8", error.message)
        error = self.error(GRAPH + '''
(defvar n 4)
(assert (= n feat.unit.capacity) :message (format "at assert: {}" n))
(setf n 5)
(feature-group unit :label unit (defconst capacity 5))
''', "static assertion failed", "(= n feat.unit.capacity)")
        self.assertIn("at assert: 4", error.message)
        self.assertIn(f"5 (type.i32); member feat.unit.capacity at {SOURCE}:", error.message)

    def test_message_errors_preserve_primary_condition_but_condition_errors_do_not(self):
        for prefix in ("", GRAPH):
            for detail, cause in (('(format "{}" (/ 1 0))', "division by zero"),
                                  ('(format "{:768}x" "")', "result exceeds 768 UTF-8 bytes")):
                error = self.error(prefix + f"(assert (<= 12 10) :message {detail})",
                                   "static assertion failed", "(<= 12 10)")
                self.assertIn("12 (type.i32)", error.message)
                self.assertIn(f"could not evaluate assertion message at {SOURCE}:", error.message)
                self.assertIn(cause, error.message)
            error = self.error(prefix + '(assert (= (/ 1 0) 1) :message "unused")',
                               "division by zero", "0")
            self.assertNotIn("assertion", error.message)
        cycle = '''
(assert nil :message (format "{}" feat.g.x))
(feature-group g :label g (defconst x feat.g.x))
'''
        self.assertNotIn("could not evaluate", self.error(
            cycle.replace("assert nil", "assert t"), "static value cycle", "feat.g.x").message)
        error = self.error(cycle, "static assertion failed", "nil")
        self.assertIn("could not evaluate assertion message at format.lizp:3:", error.message)
        self.assertIn("static value cycle", error.message)
        error = self.error('(assert nil :message feat.absent.value)', "static assertion failed", "nil")
        self.assertIn("missing node label: absent", error.message)

    def test_diagnostic_limits_are_utf8_bytes_and_escapes_are_atomic(self):
        operand = quote("é" * 119 + "\n\t\\" * 80)
        message = quote("\t" * 650)
        for prefix in ("", GRAPH):
            error = self.error(prefix + f'(assert (= {operand} "") :message {message})',
                               "static assertion failed")
            lines = error.message.splitlines()
            self.assertEqual(len(lines), 4)
            value = lines[1].split(": ", 1)[1].removesuffix(" (type.string)")
            detail = lines[-1].removeprefix("  message: ")
            self.assertTrue(value.endswith('… [truncated]"'))
            self.assertTrue(detail.endswith("… [truncated]"))
            self.assertLessEqual(len(value.encode("utf-8")), 256)
            self.assertLessEqual(len(detail.encode("utf-8")), 1024)
            self.assertRegex(value, r'^"é+(?:\\[nrt\\])*… \[truncated\]"$')
            self.assertRegex(detail, r"^(?:\\t)+… \[truncated\]$")


if __name__ == "__main__":
    unittest.main()
