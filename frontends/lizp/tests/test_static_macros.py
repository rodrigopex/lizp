"""One bounded static expansion across CLI, build and editor checks."""

from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from frontends.lizp.analysis import check, check_static, inspect_static
from frontends.lizp.reader import Diagnostic, Limits, read
from frontends.lizp.static_build import render_prepared
from frontends.lizp.static_compose import build, compose
from frontends.lizp.static_eval import EvalLimits, evaluate_file
from frontends.lizp.static_expand import STATIC_LIMITS, _MacroBudget
from frontends.lizp.static_kconfig import KconfigLiteral, completion_prefix, prepare_static_forms, substitute_kconfig
from frontends.lizp.static_prelude import PreludeOptions


ROOT = Path(__file__).resolve().parents[3]


def prepared(text, *, tier="templates", limits=STATIC_LIMITS):
    return prepare_static_forms(read(text, "source.lizp"), None, tier=tier, limits=limits)


class StaticExpansionTests(unittest.TestCase):
    def test_helper_names_are_reserved_without_prelude_and_diagnostics_keep_both_sites(self):
        with self.assertRaisesRegex(Diagnostic, "reserved name"):
            prepare_static_forms(read("(defun defproperties () t)", "app.lizp"), None,
                                 tier="programmable", prelude=PreludeOptions(False))
        for first, second in (("defun", "defun"), ("defun", "defmacro"), ("defmacro", "defun")):
            text = f"({first} abc () t)\n({second} ABC () nil)"
            with self.subTest(first=first, second=second), self.assertRaisesRegex(
                    Diagnostic, "duplicate .* abc") as problem:
                prepared(text, tier="programmable")
            self.assertEqual(problem.exception.span.line, 2)
            self.assertEqual(problem.exception.related[0][0].line, 1)

    def test_static_helper_syntax_operations_and_one_property(self):
        text = """\
(defun property-form (slot)
  (if (consp slot)
      (if (symbolp (car slot)) (cons 'defprop slot) (error (car slot) "expected property name"))
      (error slot "expected property row")))
(defmacro one-property (slot) (property-form slot))
(defun classify (value)
  (if (keywordp value) (eq value ':Default) nil))
(defmacro syntax-rules ()
  (let ((fresh (gensym)) (other (gensym)))
    `(and ,(classify :DEFAULT)
          ,(symbolp :default) ,(symbolp 'CAPACITY) ,(symbolp fresh)
          ,(symbolp t) ,(symbolp nil) ,(symbolp ())
          ,(eq fresh fresh) ,(eq 'CAPACITY 'capacity) ,(eq nil ())
          (not ,(eq fresh other)) (not ,(eq fresh 'fresh))
          (not ,(symbolp 0)) (not ,(symbolp "symbol")) (not ,(symbolp '(x)))
          (not ,(keywordp 'ordinary)) (not ,(keywordp fresh))
          (not ,(consp '())) (not ,(consp nil)))))
(assert (syntax-rules))
(deffeature s (one-property (capacity u32 :default 8)))
(feature x :compatible s :enabled t :label s)
"""
        # Classify syntax in the evaluator, then hand the resulting declaration
        # and booleans to the static backend without evaluating the property name.
        direct = "(deffeature s (defprop capacity u32 :default 8))\n" \
                 "(feature x :compatible s :enabled t :label s)"
        self.assertEqual(render_prepared(prepared(text, tier="programmable")),
                         render_prepared(prepared(direct)))

    def test_helper_definitions_and_calls_keep_lexical_scope(self):
        text = """\
(defmacro define (name args body) `(progn (defun ,name ,args ,body)))
(progn (define earlier () t)
  (defun bridge (val) (if val (earlier) nil))
  (defmacro use-helper (bridge)
    (labels ((earlier () nil)
             (local (val) (bridge val)))
      (local bridge))))
(assert (use-helper t))
"""
        render_prepared(prepared(text, tier="programmable"))
        for text, message in (
                ("(defmacro m () (later)) (defun later () t) (assert (m))", "unsupported form"),
                ("(defun f () (later)) (defun later () t) (defmacro m () (f)) (m)", "unsupported form"),
                ("(defun f () (missing)) (defmacro m () (labels ((missing () t)) (f))) (m)",
                 "unsupported form"),
                ("(defun f () x) (defmacro m (x) (let ((x t)) (f))) (m nil)", "unbound variable"),
                ("(defun f () x) (defconst x t) (defmacro m () (f)) (m)", "unbound variable"),
                ("(defun f () kconfig.LOG) (defmacro m () (f)) (m)", "unbound variable"),
                ("(defun f () t) (defconst x (f))", "unsupported static form: f"),
                ("(defun f () t) (when (f) (assert t))", "unsupported static form: f"),
                ("(defun f () 1) (deffeature s (defprop p u32 :default (f)))",
                 "unsupported static form: f"),
                ("(defun f () t) (assert (f))", "unsupported static form: f"),
                ("(when nil (defun f () t))", "expected top-level declaration"),
                ("(defmacro m () `(defun f () t)) (deffeature s (m))",
                 "expected top-level declaration"),
                ("(defmacro m () `(defun f () t)) (defconst x (m))",
                 "expected top-level declaration"),
                ("(defun f (x) x x)", "expected \\(defun"),
                ("(defun f (&optional x) x)", "required positional"),
                ("(defun f (x :key) x)", "required positional"),
                ("(defun f (x X) x)", "duplicate parameter"),
                ("(defun x.y () t)", "qualified helper names"),
                ("(defun defproperties () t)", "duplicate macro defproperties"),
                ("(defun cons () t)", "reserved name"),
                ("(defmacro symbolp () t)", "reserved name"),
                ("(defun error () t)", "reserved name"),
                ("(defmacro m () (labels ((eq () t)) (eq))) (m)", "invalid function parameters"),
                ("(defun f (x) x) (defmacro m () (f)) (m)", "helper call arity: f"),
                ("(defun f (x) x) (defmacro m () (f t (error t \"eager\"))) (m)", "helper call arity: f")):
            with self.subTest(text=text), self.assertRaisesRegex(Diagnostic, message):
                render_prepared(prepared(text, tier="programmable"))

    def test_helper_arguments_evaluate_once_in_order_and_errors_are_located(self):
        source = """\
(defun same (a b) (eq a b))
(defmacro once ()
  (if (same (gensym) (gensym)) (error t "expected two identities") t))
(assert (once))
"""
        render_prepared(prepared(source, tier="programmable",
                                 limits=replace(Limits(), value_nodes=4)))
        source = """\
(defun first (a b) a)
(defun reject (x) (error x "first operand"))
(defmacro m (x y) (first (reject x) (error y "second operand")))
(assert (m bad worse))
"""
        with self.assertRaisesRegex(Diagnostic, "first operand") as problem:
            prepared(source, tier="programmable")
        self.assertEqual(problem.exception.span.start, source.index("bad"))
        self.assertEqual([span.line for span in problem.exception.trace], [4, 3])
        for expr, message in (
                ("(eq 0 nil)", "eq expects symbols"),
                ("(eq nil '(x))", "eq expects symbols"),
                ('(eq "t" t)', "eq expects symbols"),
                ("(error x x)", "literal message"),
                ("(error)", "expects 2 operand"),
                ("(symbolp)", "expects 1 operand"),
                ("(keywordp x x)", "expects 1 operand"),
                ("(consp x x)", "expects 1 operand")):
            with self.subTest(expr=expr), self.assertRaisesRegex(Diagnostic, message):
                prepared(f"(defmacro m (x) {expr}) (m t)", tier="programmable")
        message = r"\t" * 700
        with self.assertRaises(Diagnostic) as problem:
            prepared(f'(defmacro m (x) (error x "{message}")) (m t)', tier="programmable")
        self.assertLessEqual(len(problem.exception.message.encode("utf-8")), 1024)
        self.assertTrue(problem.exception.message.endswith("… [truncated]"))

    def test_helper_recursion_and_labels_share_evaluator_limits(self):
        source = """\
(defun descend (n)
  (if (= n 0) t (descend (- n 1))))
(defmacro countdown (n) (descend n))
"""
        for count, limits in ((3, replace(Limits(), evaluator_recursion=9)), (30, Limits())):
            render_prepared(prepared(source + f"(assert (countdown {count}))",
                                     tier="programmable", limits=limits))
            with self.assertRaisesRegex(Diagnostic, "recursion limit exceeded") as problem:
                prepared(source + f"(assert (countdown {count + 1}))",
                         tier="programmable", limits=limits)
            self.assertTrue(problem.exception.trace)
        render_prepared(prepared("""\
(defun odd (n)
  (labels ((oddp (x) (if (= x 0) nil (evenp (- x 1))))
           (evenp (x) (if (= x 0) t (oddp (- x 1)))))
    (oddp n)))
(defmacro parity (n) (odd n))
(assert (parity 3))
""", tier="programmable"))

    def test_tiers_source_order_and_generated_top_level_definitions(self):
        text = """\
(defmacro define (name value) `(progn (defmacro ,name () ,value)))
(progn (define one (quasiquote 1)) (defconst answer (one)))
(assert (= answer 1))
"""
        for tier in ("templates", "programmable"):
            with self.subTest(tier=tier):
                render_prepared(prepared(text, tier=tier))
        with self.assertRaisesRegex(Diagnostic, "requires templates or programmable"):
            prepared(text, tier="builtins")
        with self.assertRaisesRegex(Diagnostic, "unsupported static form: one"):
            render_prepared(prepared("(assert (one)) (defmacro one () `t)"))
        with self.assertRaisesRegex(Diagnostic, "unsupported static form: one"):
            render_prepared(prepared("(assert (one))"))  # no persistent macro table

    def test_context_restrictions_at_every_tier(self):
        for text, message in (
            ("(defmacro m (x) `,(car x))", "unquotes must name parameters"),
            ("(defmacro m () '(assert t))", "expected one quasiquoted template"),
            ("(defmacro assert () `t)", "reserved name"),
            ("(defmacro feature () `t)", "reserved name"),
            ("(defmacro m () `(defstruct s)) (m)", "defstruct requires programmable"),
            ("(defmacro m () `(defun f () 0)) (m)", "defun requires programmable"),
            ("(defmacro m () `(defmacro n () 1)) (m)", "expected one quasiquoted template"),
            ("(defmacro m () `(defmacro x () 0)) (when nil (m))", "expected top-level declaration"),
            ("(defmacro m () `(progn (defmacro x () 0))) (dotimes (i 0) (m))",
             "expected top-level declaration"),
            ("(defmacro m () `(defmacro x () 0)) (deffeature s (m))",
             "expected top-level declaration"),
            ("(defmacro m () `(defmacro x () 0)) (feature-group g (m))",
             "expected top-level declaration"),
            ("(defmacro m () `(progn (defprop p bool))) (deffeature s (if nil (m)))",
             "direct schema member declaration"),
            ("(defmacro m () `(defconst p 1)) (feature-group g (let () (progn (m))))",
             "must be a direct top-level, schema or node declaration"),
            ("(defmacro m () `:enabled) (feature-group g (m) t)",
             "cannot supply a header option"),
            ("(defmacro m () `:include) (deffeature s (m) base)",
             "cannot supply a header option"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(Diagnostic, message):
                render_prepared(prepared(text))

    def test_static_controls_keep_selection_and_value_rules(self):
        text = """\
(defmacro group (name) `(feature-group ,name :enabled t :label ,name))
(defmacro same (x) `,x)
(when nil (progn (group absent)))
(dotimes (i 0) (group absent))
(when (same t) (group present))
(defvar n 0)
(dotimes (i 3) (setf n (+ n i)))
(assert (= n 3))
"""
        (header,), _ = render_prepared(prepared(text))
        self.assertIn("#define LZ_STATIC_LABEL_MARK_present ", header[1])
        self.assertNotIn("#define LZ_STATIC_LABEL_MARK_absent ", header[1])
        with self.assertRaisesRegex(Diagnostic, "expected a scalar value, got an effects-only form"):
            render_prepared(prepared("(defmacro m () `(when t 1)) (defconst x (m))"))
        with self.assertRaisesRegex(Diagnostic, "setf is not allowed"):
            render_prepared(prepared("(defvar x t) (defmacro m () `(setf x nil)) "
                                     "(when (m) (feature-group empty))"))

    def test_only_operands_expand_and_programmable_quotes_are_data(self):
        text = """\
(defmacro ignore (data) `t)
(defmacro val () `7)
(defmacro msg () `"must stay lazy")
(deffeature schema (defprop val u32 :default (val)))
(feature val :compatible schema :label val :enabled t :val (val))
(assert (ignore (defmacro forbidden () invalid)) :message (msg))
(let ((val (val))) (assert (= val 7)))
"""
        render_prepared(prepared(text))
        render_prepared(prepared("(defmacro data () (car '(t (data) kconfig.UNKNOWN))) (assert (data))",
                                 tier="programmable"))
        for text, message in (
            ('(defconst x (format (val) 1))', "written string literal"),
            ("(dotimes (i (val)) (assert t))", "integer literal"),
            ("(feature f :compatible (val))", "literal simple or qualified schema name"),
            ("(defconst x 7 :type (val))", "expected a static type"),
            ("(deffeature s (defprop p u32 :required (val)))", "takes literal t"),
            ("(setf (val) 1)", "expected an unqualified"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(Diagnostic, message):
                render_prepared(prepared("(defmacro val () `7) " + text))

    def test_programmable_gensym_is_lexical_not_a_readable_name(self):
        text = """\
(defmacro add-one (value)
  (let ((a (gensym)) (b (gensym)))
    `(let ((,a ,value) (,b 1)) (setf ,a (+ ,a ,b)))))
(defmacro loop ()
  (let ((i (gensym))) `(dotimes (,i 3) (setf sum (+ sum ,i)))))
(defvar sum 0)
(defvar output 0)
(loop)
(assert (= sum 3))
(let ((a 4) (b 9))
  (setf output (add-one a))
  (assert (= a 4))
  (assert (= b 9)))
(assert (= output 5))
"""
        render_prepared(prepared(text, tier="programmable"))
        for code, message in (
            ("(defmacro m () (gensym)) (assert (m))", "unknown static name: <generated>"),
            ("(defmacro m () (let ((g (gensym))) `(defconst ,g 1))) (m)",
             "expected an unqualified non-reserved binding name"),
        ):
            with self.subTest(code=code), self.assertRaisesRegex(Diagnostic, message):
                render_prepared(prepared(code, tier="programmable"))

    def test_independent_roots_and_recursion(self):
        source = "(defmacro m () `t) (progn (assert (m)) (progn (assert (m))))"
        for field, exact, failure in (
            ("rewrites", 1, "rewrite limit"),
            ("evaluator_work", 2, "work limit"),
            ("value_nodes", 1, "value size"),
            ("depth", 3, "expansion depth limit"),
        ):
            with self.subTest(field=field):
                prepared(source, limits=replace(Limits(), **{field: exact}))
                with self.assertRaisesRegex(Diagnostic, failure):
                    prepared(source, limits=replace(Limits(), **{field: exact - 1}))
        programmable = "(defmacro m () (if t t nil)) (assert (m))"
        prepared(programmable, tier="programmable", limits=replace(Limits(), evaluator_recursion=1))
        with self.assertRaisesRegex(Diagnostic, "recursion limit"):
            prepared(programmable, tier="programmable", limits=replace(Limits(), evaluator_recursion=0))
        with self.assertRaisesRegex(Diagnostic, "recursion limit"):
            prepared("(defmacro m () (labels ((f () (f))) (f))) (assert (m))",
                     tier="programmable")
        with self.assertRaisesRegex(Diagnostic, "rewrite limit") as caught:
            prepared("(defmacro m () `(m)) (m)")
        self.assertEqual(len(caught.exception.trace), 2 * Limits().rewrites)
        with self.assertRaisesRegex(Diagnostic, "expansion depth limit"):
            prepared("(defmacro m () `(progn (m))) (m)", limits=replace(Limits(), depth=8))

    def test_generated_siblings_share_one_root(self):
        source = "(defmacro leaf () `t)\n(defmacro pair () `(and (leaf) (leaf)))\n(assert (pair))"
        # Pair uses two more rewrites after producing six placements. The
        # template costs eight slots/shells and each leaf adds one placement
        # and copies the two enclosing trace frames.
        for field, exact, resource in (
                ("rewrites", 3, "rewrite"), ("evaluator_work", 20, "work"),
                ("value_nodes", 20, "value size")):
            with self.subTest(resource=resource):
                render_prepared(prepared(source, limits=replace(STATIC_LIMITS, **{field: exact})))
                with self.assertRaisesRegex(Diagnostic, f"local {resource} limit exceeded") as caught:
                    prepared(source, limits=replace(STATIC_LIMITS, **{field: exact - 1}))
                self.assertEqual((caught.exception.span.line, caught.exception.span.column), (3, 9))
                self.assertEqual(caught.exception.code, "expansion-budget")
                self.assertEqual(caught.exception.related[0][0].line, 2)

    def test_nested_helpers_share_one_root(self):
        source = """\
(defun inner (x) (list 'not x))
(defun outer (x) (inner x))
(defmacro m (x) (outer x))
(assert (m nil))
"""
        for field, exact, resource in (("evaluator_work", 17, "work"), ("value_nodes", 6, "value size")):
            with self.subTest(resource=resource):
                render_prepared(prepared(source, tier="programmable",
                                         limits=replace(STATIC_LIMITS, **{field: exact})))
                with self.assertRaisesRegex(Diagnostic, f"local {resource} limit exceeded") as caught:
                    prepared(source, tier="programmable",
                             limits=replace(STATIC_LIMITS, **{field: exact - 1}))
                self.assertEqual(caught.exception.span.line, 4)
        # Exercise the same budget during helper evaluation, not just emission.
        with self.assertRaisesRegex(Diagnostic, "local work limit exceeded") as caught:
            prepared(source, tier="programmable", limits=replace(STATIC_LIMITS, evaluator_work=11))
        self.assertEqual(caught.exception.related[0][0].line, 1)
        self.assertIn("(at source.lizp:1:", str(caught.exception))

    def test_kconfig_only_materializes_the_first_error_while_observing(self):
        forms = read("(assert kconfig.FIRST) (assert kconfig.SECOND)", "application.lizp")
        observed = []
        with patch("frontends.lizp.static_kconfig.Diagnostic", wraps=Diagnostic) as create:
            with self.assertRaisesRegex(Diagnostic, "configuration unavailable for FIRST") as caught:
                substitute_kconfig(forms, observe=observed.append)
        self.assertEqual(create.call_count, 1)
        self.assertEqual([reference.key for reference in observed], ["FIRST", "SECOND"])
        self.assertEqual(caught.exception.span.column, 9)

    def test_aggregate_only_grows_with_written_nodes(self):
        definitions = "(defmacro leaf () `(assert t))\n(defmacro group () `(progn (leaf) (leaf) (leaf)))\n"
        limits = replace(STATIC_LIMITS, rewrites=4)
        # Definitions cost 23 written nodes, each (group) costs two written
        # nodes and four rewrites. Adding two written nodes buys two rewrites.
        calls = "(group)\n" * 14
        with self.assertRaisesRegex(Diagnostic, "aggregate rewrite limit exceeded") as caught:
            prepared(definitions + calls, limits=limits)
        self.assertEqual(caught.exception.span.line, 16)
        render_prepared(prepared(definitions + "(progn)\n" + calls, limits=limits))
        # Extra source bytes alone do not buy anything.
        with self.assertRaisesRegex(Diagnostic, "aggregate rewrite limit exceeded"):
            prepared(definitions + "; padding\n" * 10 + calls, limits=limits)

    def test_aggregate_value_and_work_are_not_renewed_after_valid_roots(self):
        source = "(defmacro m () `t)\n(assert (m))\n(assert (m))"
        limits = replace(STATIC_LIMITS, rewrites=1, evaluator_work=2, value_nodes=1)
        with patch("frontends.lizp.static_expand._AGGREGATE_CAPS", _MacroBudget(2, 4, 2)):
            render_prepared(prepared(source, limits=limits))
        for caps, resource in ((_MacroBudget(1, 4, 2), "rewrite"),
                               (_MacroBudget(2, 3, 2), "work"),
                               (_MacroBudget(2, 4, 1), "value size")):
            errors = []
            with self.subTest(resource=resource), patch("frontends.lizp.static_expand._AGGREGATE_CAPS", caps):
                for _ in range(2):
                    with self.assertRaisesRegex(Diagnostic, f"aggregate {resource} limit exceeded") as caught:
                        prepared(source, limits=limits)
                    self.assertEqual((caught.exception.span.line, caught.exception.span.column), (3, 9))
                    errors.append((str(caught.exception), caught.exception.trace, caught.exception.related))
                self.assertEqual(errors[0], errors[1])

    def test_macro_free_diagnostic_precedence_stays_with_kconfig_and_backend(self):
        for tier in ("builtins", "templates", "programmable"):
            with self.subTest(tier=tier):
                for source, message in (
                    ("(invalid) (when nil kconfig.UNKNOWN)", "configuration unavailable for UNKNOWN"),
                    ("($deffeature s :include :extends kconfig.UNKNOWN)", "missing literal parent name"),
                ):
                    with self.assertRaisesRegex(Diagnostic, message) as caught:
                        render_prepared(prepared(source, tier=tier))
                    self.assertFalse(caught.exception.trace)
                render_prepared(prepared(" ".join(f"(deffeature s{i})" for i in range(129)), tier=tier))

    def test_intermediate_tree_does_not_spend_final_ast_nodes(self):
        source = ("(defmacro ignore (x) `t)\n"
                  "(defmacro make (x) `(ignore (and ,x ,x ,x ,x)))\n"
                  "(assert (make (and " + "t " * 12 + ")))")
        for tier in ("templates", "programmable"):
            with self.subTest(tier=tier):
                exact = replace(Limits(), ast_nodes=60)
                render_prepared(prepared(source, tier=tier, limits=exact))
                with self.assertRaisesRegex(Diagnostic, "AST node limit exceeded") as caught:
                    prepared(source, tier=tier, limits=replace(exact, ast_nodes=59))
                self.assertEqual(caught.exception.trace[0].line, 3)

    def test_expanded_final_ast_is_still_bounded(self):
        source = "(defmacro m () `(assert (and t t t t)))\n" + "(m)\n" * 3
        exact = replace(STATIC_LIMITS, ast_nodes=24)
        render_prepared(prepared(source, limits=exact))
        with self.assertRaisesRegex(Diagnostic, "AST node limit exceeded") as caught:
            prepared(source, limits=replace(exact, ast_nodes=23))
        self.assertEqual(caught.exception.span.line, 4)

    def test_repeated_generated_warnings_share_one_trace_presentation_cap(self):
        definition = "(defmacro m () `(dotimes (i 3) (u32 -1)))\n"
        for prefix in ("", "(deffeature s)\n(feature node :compatible s :enabled t)\n"):
            text = definition + prefix + "(m)\n"
            with self.subTest(prefix=prefix), patch("frontends.lizp.static_eval._MAX_WARNING_TRACE_FRAMES", 3):
                _, warnings = render_prepared(prepared(text))
                self.assertEqual([len(w.trace) for w in warnings], [2, 1, 0])
                for warning, omitted in zip(warnings, (0, 1, 2)):
                    self.assertIn("potentially lossy explicit cast", warning.message)
                    self.assertEqual(warning.span.line, text.count("\n"))
                    self.assertEqual(warning.related[0][0].line, 1)
                    if omitted:
                        self.assertIn(f"{omitted} expansion frames omitted", str(warning))
                with self.assertRaisesRegex(Diagnostic, "static assertion failed") as caught:
                    render_prepared(prepared(text + "(defmacro fail () `(assert nil))\n(fail)\n"))
                self.assertEqual(len(caught.exception.trace), 2)

    def test_forwarding_does_not_restore_omitted_warning_frames(self):
        source = """\
(defmacro m () `(dotimes (i 3) (u32 -1)))
(defmacro forward (x) `,x)
(forward (forward (m)))
"""
        with patch("frontends.lizp.static_eval._MAX_WARNING_TRACE_FRAMES", 3):
            _, warnings = render_prepared(prepared(source))
        self.assertEqual([len(w.trace) for w in warnings], [3, 0, 0])
        self.assertEqual([w.span.line for w in warnings], [3, 3, 3])

    def test_full_budget_error_trace_survives_warning_presentation_limit(self):
        source = "(defmacro m () `(dotimes (i 3) (u32 -1)))\n(m)"
        forms = prepared(source).forms
        for limits, resource in ((EvalLimits(storage=6), "storage"), (EvalLimits(work=18), "work")):
            with self.subTest(resource=resource), patch("frontends.lizp.static_eval._MAX_WARNING_TRACE_FRAMES", 3):
                with self.assertRaisesRegex(Diagnostic, f"evaluation {resource} limit exceeded") as caught:
                    evaluate_file(forms, limits=limits)
                self.assertEqual(len(caught.exception.trace), 2)

    def test_speculative_warning_does_not_spend_presentation_allowance(self):
        source = """\
(defmacro cast () `(i32 u32.max))
($deffeature s
  (defvar state 1)
  (defprop first i32 :default (+ (cast) state))
  (defprop second i32 :default (cast)))
"""
        with patch("frontends.lizp.static_eval._MAX_WARNING_TRACE_FRAMES", 2):
            _, (warning,) = render_prepared(prepared(source))
        self.assertEqual((len(warning.trace), warning.span.line), (2, 5))
        self.assertNotIn("omitted", warning.message)

    def test_malformed_node_options_do_not_expose_literal_slots_to_macros(self):
        definition = "(defmacro bad (v) `,v)\n"
        for text, message in (
            ("(feature-group a :enabled :label (bad))", "missing operand for node option :enabled"),
            ("(feature a :enabled :compatible (bad))", "missing operand for node option :enabled"),
            ("(feature-group a (progn) :label (bad))", "node options must precede the body"),
            ("(feature-group a (progn :label (bad)))", "node options must precede the body"),
            ("($deffeature s (defprop p u32 :default :required :max (bad)))",
             "missing operand for property option :default"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(Diagnostic, message) as caught:
                render_prepared(prepared(definition + text))
            self.assertFalse(caught.exception.trace)
        with self.assertRaisesRegex(Diagnostic, "configuration unavailable for Unknown"):
            prepared("(feature-group a :enabled :label kconfig.Unknown)", tier="builtins")


class StaticMacroInputsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.defs = self.put("defs.lizp", "")
        self.app = self.put("app.lizp", "")
        self.snapshot = self.root / "snapshot.json"

    def put(self, name, text):
        path = self.root / name
        path.write_text(text)
        return path

    def configuration(self, mixed):
        values = {"MiXeD": ("hex", mixed), "DELTA": ("int", -2), "OFF": ("bool", False),
                  "CODE": ("string", "(setf x 99)")}
        self.snapshot.write_text(json.dumps({"version": 1, "symbols": {
            key: {"type": kind, "state": "resolved", "value": value}
            for key, (kind, value) in values.items()}}))

    def test_kconfig_runs_after_expansion_and_keeps_typed_original_spans(self):
        self.defs.write_text("""\
(defmacro discard (data) `t)
(defmacro typed () `KCONFIG.MiXeD)
(defmacro read-input (input) `,input)
""")
        self.app.write_text("""\
(assert (discard kconfig.UNKNOWN))
(defconst mixed (typed))
(defconst signed (read-input kconfig.DELTA))
(assert (not (read-input kconfig.OFF)))
(assert (= (read-input kconfig.CODE) "(setf x 99)"))
""")
        options = dict(tier="templates", output_dir="not-created", directory=self.root, kconfig=self.snapshot)
        for value in (0, 0xffffffff):
            self.configuration(value)
            staged = compose([self.defs, self.app], tier="templates", kconfig=self.snapshot).prepare()
            self.assertEqual([ref.value.value for ref in staged.references], [value, -2, False, "(setf x 99)"])
            mixed, signed, *_ = staged.references
            self.assertIsInstance(mixed, KconfigLiteral)
            self.assertEqual(mixed.value.type.value, "type.u32")
            self.assertEqual(signed.value.type.value, "type.i32")
            self.assertEqual((mixed.span.source, mixed.span.line), (str(self.defs), 2))
            self.assertEqual((signed.span.source, signed.span.line), (str(self.app), 3))
            self.assertIsNone(signed.span.call_origin)
            report = inspect_static([self.defs, self.app], **options)
            self.assertEqual(report.issues, ())
            self.assertEqual([ref.key for ref in report.kconfig_references], ["MiXeD", "DELTA", "OFF", "CODE"])
            self.assertEqual(report.kconfig_references[0].origin.symbol.value.value, value)
        self.assertFalse((self.root / "not-created").exists())

    def test_composition_and_direct_errors_and_no_preflight_writes(self):
        self.configuration(17)
        for macro_body, error, token in (
            ("(if nil kconfig.Unknown t)", "unknown Kconfig symbol Unknown", "kconfig.Unknown"),
            ("(setf kconfig.OFF t)", "cannot assign to an immutable Kconfig input", "kconfig.OFF"),
            ("(dotimes (i kconfig.DELTA))", "bound must be a written integer literal", "kconfig.DELTA"),
            ("(format kconfig.CODE)", "format requires a written string literal", "kconfig.CODE"),
            ("(defprop)", "must be a direct schema member declaration", "defprop"),
        ):
            with self.subTest(body=macro_body):
                defs = f"(defmacro m () `{macro_body})\n"
                app = "(feature-group group (m))\n"
                self.defs.write_text(defs)
                self.app.write_text(app)
                options = dict(tier="templates", output_dir="not-created", directory=self.root, kconfig=self.snapshot)
                issue, = check_static([self.defs, self.app], **options)
                self.assertIn(error, issue.message)
                self.assertEqual((issue.location.file, issue.location.line, issue.location.column),
                                 (str(self.app), 1, 22))
                self.assertEqual([frame.file for frame in issue.trace], [str(self.app), str(self.defs)])
                generated, = [loc for loc, label in issue.related if label == "Generated syntax"]
                self.assertEqual(generated.file, str(self.defs))
                self.assertTrue(defs[generated.start:generated.end].startswith(token))
                self.assertEqual(inspect_static([self.defs, self.app], **options).issues, (issue,))
                single = self.put("combined.lizp", defs + app)
                args = [str(single), "--emit", "static", "--tier", "templates", "--out-dir",
                        str(self.root / "not-created"), "--kconfig", str(self.snapshot)]
                direct, = check(args, directory=self.root)
                self.assertEqual((direct.message, direct.location.line, direct.location.column),
                                 (issue.message, 2, 22))
                cli = subprocess.run([sys.executable, "-B", str(ROOT / "tools/lizpc"), *args],
                                     text=True, capture_output=True)
                self.assertEqual(cli.returncode, 1, cli.stderr)
                self.assertTrue(cli.stderr.startswith(f"{single}:2:22: {issue.message}"), cli.stderr)
                self.assertIn(f"expanded from {single}:1:1", cli.stderr)
                self.assertFalse((self.root / "not-created").exists())

    def test_editor_keeps_all_warning_locations_when_trace_frames_run_out(self):
        self.defs.write_text("(defmacro m () `(dotimes (i 3) (u32 -1)))\n")
        self.app.write_text("(m)\n")
        with patch("frontends.lizp.static_eval._MAX_WARNING_TRACE_FRAMES", 3):
            issues = check_static([self.defs, self.app], tier="templates", output_dir="out", directory=self.root)
        self.assertEqual([len(issue.trace) for issue in issues], [2, 1, 0])
        for issue in issues:
            self.assertEqual((issue.severity, issue.location.file, issue.location.line),
                             ("warning", str(self.app), 1))
            self.assertEqual([(site.file, label) for site, label in issue.related],
                             [(str(self.defs), "Generated syntax")])

    def test_no_hoisting_duplicates_and_shared_limits_across_fragments(self):
        self.defs.write_text("(defmacro value () `t)")
        self.app.write_text("(assert (value))")
        options = dict(tier="templates", output_dir="out", directory=self.root)
        self.assertEqual(check_static([self.defs, self.app], **options), ())
        issue, = check_static([self.app, self.defs], **options)
        self.assertIn("unsupported static form: value", issue.message)
        composition = compose([self.defs] + [self.app] * 2, tier="templates",
                              limits=replace(STATIC_LIMITS, evaluator_work=2))
        with patch("frontends.lizp.static_expand._AGGREGATE_CAPS", _MacroBudget(2, 4, 2)):
            composition.analyze()
        with patch("frontends.lizp.static_expand._AGGREGATE_CAPS", _MacroBudget(2, 3, 2)):
            with self.assertRaisesRegex(Diagnostic, "aggregate work limit exceeded") as caught:
                composition.analyze()
            self.assertEqual((caught.exception.span.source, caught.exception.span.fragment), (str(self.app), 3))
        issue, = check_static([self.defs, self.defs], **options)
        self.assertIn("duplicate macro value", issue.message)
        self.assertEqual(issue.related[0][0].file, str(self.defs))
        self.defs.write_text("(defmacro schema () `(deffeature same))")
        self.app.write_text("(schema)\n(schema)")
        issue, = check_static([self.defs, self.app], **options)
        self.assertIn("duplicate schema: same", issue.message)
        self.assertEqual(issue.location.line, 2)
        first, = [loc for loc, label in issue.related if label == "First declaration"]
        self.assertEqual((first.file, first.line), (str(self.app), 1))

    def test_helper_source_order_and_located_error_across_cli_and_editor(self):
        message = r"expected row\nnext\rvisible\ttext"
        self.defs.write_text(f'(defun check-row (x) (if (consp x) t (error x "{message}")))\n')
        macro = self.put("macro.lizp", "(defmacro row (x) (check-row x))\n")
        self.app.write_text("(assert (row (x)))\n")
        options = dict(tier="programmable", output_dir="not-created", directory=self.root)
        sources = [self.defs, macro, self.app]
        self.assertEqual(check_static(sources, **options), ())
        issue, = check_static([macro, self.defs, self.app], **options)
        self.assertIn("unsupported form", issue.message)
        self.assertEqual(issue.location.file, str(macro))

        self.app.write_text("(assert (row bad))\n")
        issue, = check_static(sources, **options)
        self.assertEqual(issue.code, "macro-error")
        self.assertEqual(issue.message, message)
        self.assertEqual((issue.location.file, issue.location.line, issue.location.column),
                         (str(self.app), 1, 14))
        self.assertEqual([frame.file for frame in issue.trace], [str(self.app), str(macro)])
        self.assertEqual(inspect_static(sources, **options).issues, (issue,))
        single = self.put("combined.lizp", "".join(source.read_text() for source in sources))
        args = [str(single), "--emit", "static", "--tier", "programmable", "--out-dir",
                str(self.root / "not-created")]
        direct, = check(args, directory=self.root)
        self.assertEqual((direct.code, direct.message, direct.location.line, direct.location.column),
                         (issue.code, issue.message, 3, 14))
        result = subprocess.run([sys.executable, "-B", str(ROOT / "tools/lizpc"), *args],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(result.stderr.startswith(f"{single}:3:14: macro-error: {message}\n"), result.stderr)
        self.assertFalse((self.root / "not-created").exists())

    def test_macro_fixture_output_matches_direct_for_both_tiers(self):
        fixture = ROOT / "spec/fixtures/lizp-prelude-macros.lizp"
        direct = ROOT / "spec/fixtures/lizp-prelude-direct.lizp"
        for log in (True, False):
            self.snapshot.write_text(json.dumps({"version": 1, "symbols": {
                "LOG": {"type": "bool", "state": "resolved", "value": log},
                "BOARD": {"type": "string", "state": "resolved", "value": "qemu_cortex_m3"},
            }}))
            build([direct], self.root / "direct", kconfig=self.snapshot)
            for tier in ("templates", "programmable"):
                with self.subTest(log=log, tier=tier):
                    target = self.root / tier
                    build([fixture], target, kconfig=self.snapshot, tier=tier)
                    self.assertEqual(fixture.read_bytes(), (target / "lizp_combined.lizp").read_bytes())
                    self.assertEqual((self.root / "direct/lizp_generated.h").read_bytes(),
                                     (target / "lizp_generated.h").read_bytes())
        prefix = "(defmacro m (v) `(assert ,v)) (m kconfig.OF"
        self.assertIsNone(completion_prefix(prefix, len(prefix)))

    def test_editor_facts_distinguish_generated_and_repeated_argument_placements(self):
        macro = "(defmacro keep (v) `(let ((x ,v)) x))"
        self.defs.write_text(macro)
        self.app.write_text("(defconst first (keep 3))")
        last = self.put("last.lizp", "(defconst last (keep 5))")
        options = dict(tier="templates", directory=self.root, output_dir="not-created")
        report = inspect_static([self.defs, self.app, last], **options)
        self.assertEqual(report.issues, ())
        reads = [ref for ref in report.references if ref.span.source == str(self.defs)
                 and ref.span.start == macro.rindex("x")]
        self.assertEqual([(r.value, r.span.trace[0].source) for r in reads],
                         [(3, str(self.app)), (5, str(last))])

        source = "(defvar x 0) (defmacro twice (a) `(progn ,a (setf x 1) ,a)) (twice x)"
        report = inspect_static([self.app], overrides={str(self.app): source}, **options)
        self.assertEqual(report.issues, ())
        reads = [ref for ref in report.references if ref.span.start == source.rindex("x")]
        self.assertEqual([ref.value for ref in reads], [0, 1])
        self.assertIsNot(reads[0].span, reads[1].span)
        self.assertEqual(reads[0].span, reads[1].span)

    def test_c_key_collisions_include_both_macro_calls(self):
        self.defs.write_text("(defmacro define (name) `(defconst ,name 1))")
        self.app.write_text("(define foo-bar)")
        other = self.put("other.lizp", "(define foo_bar)")
        issue, = check_static([self.defs, self.app, other], tier="templates",
                              directory=self.root, output_dir="not-created")
        self.assertIn("both normalize to foo_bar", issue.message)
        self.assertIn(f"first at {self.app}:1:1", issue.message)
        self.assertEqual(issue.location.file, str(other))
        locations = {label: location.file for location, label in issue.related}
        self.assertEqual(locations, {"First declaration": str(self.app),
                                     "First generated syntax": str(self.defs),
                                     "Generated syntax": str(self.defs)})


if __name__ == "__main__":
    unittest.main()
