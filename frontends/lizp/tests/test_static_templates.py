import unittest

from frontends.lizp.reader import Diagnostic
from frontends.lizp.tests.static_core import read_core as read
from frontends.lizp.scalar import Cell, Scalar
from frontends.lizp.static_eval import EvalLimits, evaluate_constants, evaluate_file


SOURCE = "templates.lizp"


class StaticTemplateTests(unittest.TestCase):
    def evaluate(self, source, **options):
        return evaluate_file(iter(read(source, SOURCE)), **options)

    def assert_error(self, source, message, highlight, *, occurrence=0, **options):
        with self.assertRaisesRegex(Diagnostic, message) as caught:
            self.evaluate(source, **options)
        span = caught.exception.span
        start = -1
        for _ in range(occurrence + 1):
            start = source.index(highlight, start + 1)
        self.assertEqual((span.source, span.start, span.end), (SOURCE, start, start + len(highlight)))
        self.assertEqual((span.line, span.column),
                         (source.count("\n", 0, start) + 1, start - source.rfind("\n", 0, start)))

    def test_reverse_order_inheritance_and_distinct_global_captures(self):
        source = """\
(defvar mark 5 :type u32)
(deffeature net.child :include net.parent
  (defprop width u32 :min (let ((copy mark)) copy))
  (defprop dependent u32 :default inherited)
  (defvar private (+ later inherited))
  (let ((mark private)) (setf mark (+ mark 1)))
  (defprop later u32 :default width)
  (defconst child-only private))
(setf mark 7)
(deffeature net.parent
  (defprop width u32 :min 2 :max 8 :default mark)
  (defvar private (/ width 0))
  (setf private (+ private 1))
  (defconst inherited private)
  (assert nil))
(setf mark 20)
(assert (= mark 20))
(defconst answer mark)
"""
        result = self.evaluate(source)
        self.assertEqual(result, self.evaluate(source))
        self.assertEqual([(decl.name, decl.span.line) for decl in result.schema_names],
                         [("net.child", 2), ("net.parent", 10)])
        self.assertEqual([(export.name, export.cell) for export in result.exports],
                         [("answer", Cell(Scalar.U32, 20))])
        self.assertEqual(result.warnings, ())

        # Values come from each option's own declaration site, not the current
        # globals or the consuming schema's environment.
        self.assert_error(source.replace("(defvar mark 5", "(defvar mark 8"),
                          "default for property width violates :min", "(let ((copy mark)) copy)")

    def test_unavailable_values_do_not_execute_schema_calculations(self):
        source = """\
(deffeature template
  (defprop p i32 :required t :min (/ 1 denominator))
  (defprop denominator i32)
  (defprop from-property i32 :default (if flag (/ 1 0) p))
  (defprop flag bool)
  (defvar state (/ 1 0))
  (defconst output (u32 -1))
  (defprop from-local i32 :default (+ (i32 u32.max) state))
  (defprop from-constant u32 :default output)
  (assert (= (/ 1 0) 0))
  (+ i32.max 1))
(defconst actual (u32 -1))
"""
        result = self.evaluate(source)
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("lossy explicit cast", result.warnings[0].message)
        self.assertEqual(result.warnings[0].span.line, 12)

    def test_dead_property_reads_and_arithmetic_in_decidable_options(self):
        source = """\
(deffeature template
  (defprop p u32 :default (if t 1 other) :min 1 :max (if nil (/ 1 0) 2))
  (defprop other u32 :required t)
  (defprop present bool :default (or t (not absent)))
  (defprop absent bool))
"""
        self.assertEqual(self.evaluate(source).warnings, ())
        self.assert_error(source.replace(":min 1", ":min 2"), "default for property p violates :min",
                          "(if t 1 other)")

    def test_all_written_schema_expressions_receive_local_checks(self):
        cases = (
            ("(defprop p void)", "expected a static type", "void"),
            ("(defprop p bool :min nil)", ":min requires an integer property", ":min"),
            ("(defprop p u32 :max -1)", "integer literal out of range for type.u32", "-1"),
            ("(defprop p i32 :default (if t 1 nil))", "type mismatch", "nil"),
            ("(defprop p bool :default (and nil (> missing 1)))", "unknown static name", "missing"),
            ("(defconst c before)\n(defvar before 1)", "unknown static name: before", "before"),
            ("(defprop p i32 :default (/ x 1))\n(defprop x bool)", "type mismatch", "x"),
            ("(when nil (defprop p u32))", "must be a direct schema member", "defprop"),
            ("(progn (feature-group x))", "feature-group is not supported", "feature-group"),
            ("(defprop label i32)", "reserved public member name", "label"),
            ("(defconst enabled t)", "reserved public member name", "enabled"),
            ("(defvar p (progn (assert t) 1))", "assert is not allowed in a pure", "(assert t)"),
            ("(defprop p i32 :default (if nil (setf state 1) 0))\n(defvar state 0)",
             "setf is not allowed in a pure", "(setf state 1)"),
            ("(defprop p i32 :default (progn (assert t) 1))",
             "assert is not allowed in a pure", "(assert t)"),
            ("(dotimes (i 0) (assert 1))", "type mismatch", "1"),
            ("(when nil (assert))", "assert expects 1 operand", "(assert)"),
            ("(assert (let () (assert t) t))", "assert is not allowed in a pure", "(assert t)"),
        )
        for body, error, highlight in cases:
            with self.subTest(body=body):
                self.assert_error(f"(deffeature demo {body})", error, highlight)

    def test_schema_lexical_scopes_are_read_only_across_boundaries(self):
        cases = (
            ("(defvar global 0)\n(deffeature demo (setf global 1))",
             "read-only assignment target: global", "global", 1),
            ("(deffeature demo (defprop item i32) (when nil (setf item 1)))",
             "read-only assignment target: item", "item", 1),
            ("(deffeature child :include base (setf public nil))\n"
             "(deffeature base (defconst public t))",
             "read-only assignment target: public", "public", 0),
            ("(deffeature child :include base (defconst use secret))\n"
             "(deffeature base (defvar secret 1))",
             "unknown static name: secret", "secret", 0),
            ("(deffeature child :include base (defprop derived i32))\n"
             "(deffeature base (defconst use derived))",
             "unknown static name: derived", "derived", 1),
            ("(deffeature demo (defprop prop i32 :max later))\n(defconst later 16)",
             "unknown static name: later", "later", 0),
        )
        for source, error, highlight, occurrence in cases:
            with self.subTest(source=source):
                self.assert_error(source, error, highlight, occurrence=occurrence)
        result = self.evaluate("""
(defconst cap 1)
(deffeature demo
  (defprop early i32 :default cap :max 1)
  (defvar state cap)
  (defconst cap 2)
  (setf state (+ cap state))
  (dotimes (cap 1) (setf cap state)))
""")
        self.assertEqual([export.cell.value for export in result.exports], [1])

    def test_bounds_validated_at_every_level(self):
        cases = (
            ("(deffeature demo (defprop p i32 :min 8 :max 7))", "empty bounds", "7"),
            ("(deffeature demo (defprop p i32 :max 5 :default 6))", "default.*violates :max", "6"),
            ("(deffeature base (defprop p i32 :min 3 :max 8))\n"
             "(deffeature child :include base (defprop p i32 :min 1))",
             "cannot weaken inherited :min", "1"),
            ("(deffeature child :include base (defprop p i32 :max 9))\n"
             "(deffeature base (defprop p i32 :max 8))",
             "cannot weaken inherited :max", "9"),
            ("(deffeature base (defprop p i32 :max 8))\n"
             "(deffeature child :include base (defprop p i32 :min 9))", "empty bounds", "9"),
            ("(deffeature base (defprop p i32 :max 8 :default 8))\n"
             "(deffeature child :include base (defprop p i32 :max 7))",
             "default.*violates :max", "7"),
            ("(deffeature base (defprop p i32 :max 8 :default 8))\n"
             "(deffeature child :include base (defprop p i32 :max 7 :default 6))",
             None, None),
            ("(deffeature base (defprop p i32 :max 8 :default 8))\n"
             "(deffeature child :include base (defprop p i32 :max 7 :required t))",
             None, None),
            ("(deffeature base (defprop p i32 :min 3) (defprop flag i32))\n"
             "(deffeature child :include base (defprop p i32 :min flag))\n"
             "(deffeature leaf :include child (defprop p i32 :min 1))",
             "cannot weaken inherited :min", "1"),
            ("(deffeature base (defprop p i32 :max 8) (defprop cap i32))\n"
             "(deffeature child :include base (defprop p i32 :max cap :default 9))",
             "default.*violates :max", "9"),
        )
        for source, error, highlight in cases:
            with self.subTest(source=source):
                if error is None:
                    self.assertEqual(self.evaluate(source).exports, ())
                else:
                    self.assert_error(source, error, highlight)

    def test_assertions_checked_then_run_only_in_selected_static_code(self):
        result = self.evaluate("""
(defvar n 0)
(if t (assert t) (assert nil))
(when nil (assert (= (/ 1 0) 0)))
(dotimes (i 0) (assert nil))
(let ((one 1))
  (dotimes (i 3)
    (setf n (+ n one))
    (assert (= n (+ i 1)))))
(assert (= n 3))
(defconst answer n)
""")
        self.assertEqual(result.exports[0].cell, Cell(Scalar.I32, 3))
        cases = (
            ("(let ((pass nil)) (when t (assert pass)))", "static assertion failed", "pass", 1),
            ("(dotimes (i 2) (assert (= i 0)))", "static assertion failed", "(= i 0)", 0),
            ("(when nil (assert missing))", "unknown static name", "missing", 0),
            ("(defvar x t)\n(assert (if t t (setf x nil)))", "setf is not allowed in a pure", "(setf x nil)", 0),
            ("(defconst x (if t 1 (progn (assert t) 2)))", "assert is not allowed in a pure", "(assert t)", 0),
            ("(let ((x (assert t))) x)", "expected a scalar value", "(assert t)", 0),
            ("(assert nil)\n(deffeature demo (defconst x missing))", "unknown static name", "missing", 0),
        )
        for source, error, highlight, occurrence in cases:
            with self.subTest(source=source):
                self.assert_error(source, error, highlight, occurrence=occurrence)
        with self.assertRaisesRegex(Diagnostic, "assert is not allowed in a pure"):
            evaluate_constants(read("(defconst x (if t 1 (progn (assert nil) 2)))", SOURCE))
        with self.assertRaisesRegex(Diagnostic, "expected a direct top-level defconst"):
            evaluate_constants(read("(deffeature unused)", SOURCE))

    def test_template_setup_and_global_execution_share_limits(self):
        template = "(deffeature demo (defprop item i32 :default (let ((x 2)) x) :min 1))"
        scalar = "(dotimes (i 2) (assert t))"
        for name, limit in (("work", 60), ("storage", 34)):
            with self.subTest(limit=name):
                limits = EvalLimits(**{name: limit})
                self.evaluate(template, limits=limits)
                self.evaluate(scalar, limits=limits)
                with self.assertRaisesRegex(Diagnostic, f"static evaluation {name} limit exceeded") as caught:
                    self.evaluate(scalar + "\n" + template, limits=limits)
                self.assertEqual(caught.exception.span.source, SOURCE)
        chain = "(deffeature base)\n(deffeature child :include base)\n(deffeature leaf :include child)"
        self.assert_error(chain, "static schema inheritance depth limit exceeded", "child",
                          occurrence=1, limits=EvalLimits(depth=2))

    def test_inherited_constraint_cache_hits_and_deferred_misses_charge_work(self):
        for operand, work in (("1", 75), ("p", 77)):
            source = (f"(deffeature b (defprop p i32 :min {operand} :max 9 :default 8))\n"
                      "(deffeature c :include b (defprop p i32))")
            with self.subTest(operand=operand):
                self.evaluate(source, limits=EvalLimits(work=work))
                self.assert_error(source, "static evaluation work limit exceeded", "8",
                                  limits=EvalLimits(work=work - 1))

    def test_schema_index_errors_precede_local_checking(self):
        self.assert_error("unknown\n(deffeature duplicate)\n(deffeature duplicate)",
                          "duplicate schema: duplicate", "duplicate", occurrence=1)
        self.assert_error("(deffeature child :include missing)\n(assert unknown)",
                          "unknown parent schema: missing", "missing")
        self.assert_error("(deffeature a (assert template-name))\n(assert global-name)",
                          "unknown static name: global-name", "global-name")
        self.assert_error("(deffeature child :include base (assert child-name))\n"
                          "(deffeature base (assert base-name))",
                          "unknown static name: base-name", "base-name")


if __name__ == "__main__":
    unittest.main()
