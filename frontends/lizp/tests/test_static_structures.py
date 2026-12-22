"""Structures stay inside the bounded static macro evaluator."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from frontends.lizp import static_prelude
from frontends.lizp.analysis import check_static
from frontends.lizp.reader import Diagnostic, Limits, read
from frontends.lizp.static_build import render_prepared
from frontends.lizp.static_expand import _MacroBudget
from frontends.lizp.static_kconfig import load_snapshot, prepare_static_forms
from frontends.lizp.static_prelude import PreludeOptions


def prepared(text, *, limits=Limits(), tier="programmable", prelude=PreludeOptions(False)):
    return prepare_static_forms(read(text, "app.lizp"), None, tier=tier, limits=limits, prelude=prelude)


class StaticStructureTests(unittest.TestCase):
    def test_macro_records_inherit_and_emit_only_syntax(self):
        program = """\
(defstruct declaration (name nil :type symbol :read-only t)
  (body nil :type list) (token (gensym) :type symbol))
(defstruct (property (:include declaration (name 'capacity))) (type 'u32 :type symbol))
(defstruct (row (:include property)) (nested (make-declaration)))
(defun lower (record)
  (cons 'defprop (cons (declaration-name record)
    (cons (property-type record) (row-body record)))))
(defmacro emit (&body options)
  (let ((record (make-row :BODY options)))
    (let ((copied (copy-declaration record)))
      (if (row-p copied)
          (if (eq (row-token copied) (declaration-token record))
              (if (declaration-p (row-nested copied))
                  (lower copied)
                  (error options "nested record was not retained"))
              (error options "copy changed token"))
          (error options "copy lost descendant type")))))
(defmacro predicates ()
  `(and ,(property-p (make-row)) ,(declaration-p (make-property))
        (not ,(row-p (make-property))) (not ,(row-p '(row)))
        ,(eq (declaration-name (make-declaration)) ())
        ,(eq (declaration-name (make-row :name :written)) :written)
        ,(eq (row-body (make-row)) nil)))
(assert (predicates))
(deffeature queue (emit :default 16))
(feature queue :compatible queue :label queue :enabled t)
"""
        direct = """\
(deffeature queue (defprop capacity u32 :default 16))
(feature queue :compatible queue :label queue :enabled t)
"""
        self.assertEqual(render_prepared(prepared(program)), render_prepared(prepared(direct)))

    def test_defaults_are_lazy_per_construction_and_lexical(self):
        render_prepared(prepared("""\
(defun first () 'earlier)
(defstruct parent (a (first) :type symbol) (b (gensym) :type symbol) (c missing :type list))
(defun later () 'override)
(defstruct (child (:include parent (b (later)))) (fresh (gensym) :type symbol))
(defmacro test ()
  (let ((missing t))
    (labels ((first () nil) (later () nil))
      (let ((x (make-child :c ())) (y (make-child :c nil)))
        `(and ,(eq (parent-a x) 'earlier) ,(eq (parent-b y) 'override)
              (not ,(eq (child-fresh x) (child-fresh y))))))))
(assert (test))
"""))
        for declaration, form, message in (
            ("(defstruct x (a later))", "(let ((later t)) (make-x))", "unbound variable"),
            ("(defstruct x (a (later))) (defun later () t)", "(make-x)", "unsupported form"),
            ("(defstruct x (a 'a) (b a))", "(make-x)", "unbound variable"),
        ):
            with self.subTest(declaration=declaration), self.assertRaisesRegex(Diagnostic, message):
                prepared(f"{declaration} (defmacro run () {form}) (run)")
        # A supplied value bypasses an invalid default; it does not validate
        # the unselected value, even though the slot declaration is checked.
        render_prepared(prepared("""\
(defstruct x (a 99 :type symbol))
(defmacro test () (x-a (make-x :a t)))
(assert (test))
"""))

    def test_argument_validation_and_evaluation_order(self):
        declaration = """\
(defstruct parent (a (error 'a "parent a")) (b (error 'b "parent b")))
(defstruct (child (:include parent (a (error 'a "override a"))))
  (c (error 'c "local c")))
"""
        for args, message in (
            ("", "override a"),
            (":a t", "parent b"),
            (":b t :a t", "local c"),
            (':c (error t "first supplied") :b (error t "second supplied")', "first supplied"),
            (':a (error t "eager") :unknown nil', "unknown constructor key"),
            (':a (error t "eager") :A nil', "duplicate constructor key"),
            (':a (error t "eager")', "eager"),
            (':a (error t "eager") :b', "keyword/value pairs"),
            ("':a t", "literal keyword"),
        ):
            with self.subTest(args=args), self.assertRaisesRegex(Diagnostic, message):
                prepared(f"{declaration} (defmacro m () (make-child {args})) (m)")

    def test_definition_shape_and_namespace(self):
        for text, message in (
            ("(defstruct)", "expected .*defstruct"),
            ("(defstruct :name)", "unqualified identifier"),
            ("(defstruct foo.bar)", "unqualified identifier"),
            ("(defstruct (x) a)", "expected .*include"),
            ("(defstruct (x (:conc-name y)))", "expected one :include"),
            ("(defstruct (x (:include later))) (defstruct later)", "unknown included structure"),
            ("(defstruct x (a nil :type u32))", "expected slot type"),
            ("(defstruct x (a nil :type))", "missing operand"),
            ("(defstruct x (a nil :read-only (quote t)))", "literal t or nil"),
            ("(defstruct x (a nil :read-only nil :READ-ONLY t))", "duplicate slot option"),
            ("(defstruct x (a nil :unknown t))", "unsupported slot option"),
            ("(defstruct x ())", "expected slot name"),
            ("(defstruct x a A)", "duplicate slot"),
            ("(defstruct x a) (defstruct (y (:include x)) a)", "duplicate slot"),
            ("(defstruct x a) (defstruct (y (:include x (b nil))))", "unknown inherited slot"),
            ("(defstruct x a) (defstruct (y (:include x (a nil) (A t))))", "duplicate override"),
            ("(defstruct x a) (defstruct (y (:include x (a nil :type symbol))))", "inherited-slot initform"),
            ("(defstruct x) (defstruct X)", "duplicate structure x"),
            ("(defstruct x p)", "duplicate generated operation x-p"),
            ("(defstruct x a) (defstruct (y (:include x)) p)", "duplicate generated operation y-p"),
            ("(defstruct x p-q) (defstruct x-p q)", "duplicate structure operation"),
            ("(defun make-x () t) (defstruct x)", "duplicate helper make-x"),
            ("(defstruct x) (defmacro copy-x () t)", "duplicate structure operation copy-x"),
            ("(defmacro x () t) (defstruct x)", "duplicate macro x"),
            ("(defstruct cons)", "reserved name"),
            ("(defstruct defproperties)", "reserved name"),
            ("(defstruct " + "a" * 252 + ")", "generated operation exceeds token length"),
            ("(defmacro m () `(defstruct ,(gensym))) (m)", "unqualified identifier"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(Diagnostic, message):
                prepared(text)
        prepared("(defstruct " + "a" * 251 + ")")
        with self.assertRaisesRegex(Diagnostic, "duplicate structure operation") as problem:
            prepared("(defstruct x)\n(defun x-p () t)")
        self.assertEqual(problem.exception.span.line, 2)
        self.assertEqual(problem.exception.related[0][0].line, 1)

    def test_non_top_level_definitions_and_operations_outside_macros(self):
        for form in ("(when nil (defstruct x))", "(dotimes (i 0) (defstruct x))",
                     "(deffeature s (defstruct x))", "(feature-group g (defstruct x))",
                     "(defconst a (defstruct x))",
                     "(defmacro m () `(defstruct x)) (assert (m))"):
            with self.subTest(form=form), self.assertRaisesRegex(Diagnostic, "expected top-level"):
                prepared(form)
        generated = "(defmacro m () `(progn (defstruct x))) (m)"
        prepared(generated)
        with self.assertRaisesRegex(Diagnostic, "defstruct requires programmable"):
            prepared(generated, tier="templates")
        for form in ("(defconst a (make-x))", "(defvar a (x-a nil))",
                     "(deffeature s (defprop p bool :default (x-p nil)))",
                     "(when (x-p nil) (assert t))", "(assert (x-p nil))"):
            with self.subTest(form=form), self.assertRaisesRegex(Diagnostic, "unsupported static form"):
                render_prepared(prepared("(defstruct x a) " + form))

    def test_type_receiver_mutation_and_escape_failures(self):
        for body, message in (
            ("(x-name (make-x))", "slot name expects symbol"),
            ("(make-x :name 0)", "slot name expects symbol"),
            ("(make-x :name (make-y))", "slot name expects symbol"),
            ("(make-x :name t :body t)", "slot body expects list"),
            ("(make-x :name t :body (make-y))", "slot body expects list"),
            ("(x-name (make-y))", "expected x structure"),
            ("(copy-x '(x))", "expected x structure"),
            ('(x-p t (error t "eager"))', "expects one operand"),
            ("(setf (x-name (copy-x (make-x :name nil))) t)", "unsupported form"),
            ("(setf (y-slot (make-y)) t)", "unsupported form"),
            ("(make-y)", "cannot be used as syntax"),
            ("(list (make-y))", "cannot be used as syntax"),
            ("(cons (make-y) nil)", "cannot be used as syntax"),
            ("(cons 'a (make-y))", "cannot be used as syntax"),
            ("(car (make-y))", "cannot be used as syntax"),
            ("`(assert ,(make-y))", "cannot be used as syntax"),
            ("`(progn ,@(make-y))", "cannot be used as syntax"),
            ('(error (make-y) "expected syntax")', "cannot be used as syntax"),
        ):
            with self.subTest(body=body), self.assertRaisesRegex(Diagnostic, message):
                prepared("(defstruct x (name 1 :type symbol :read-only t) (body nil :type list)) "
                         f"(defstruct y (slot nil :read-only nil)) (defmacro m () {body}) (m)")

    def test_value_work_and_recursion_boundaries(self):
        source = "(defstruct x a) (defmacro m () (x-p (copy-x (make-x)))) (assert (m))"
        # Record + one slot for both construction and copy, one result for
        # x-p, and one emitted syntax placement.
        render_prepared(prepared(source, limits=replace(Limits(), value_nodes=6)))
        with self.assertRaisesRegex(Diagnostic, "value size limit exceeded"):
            prepared(source, limits=replace(Limits(), value_nodes=5))
        # Declaration syntax (3) and family (4) only spend aggregate work.
        source = "(defstruct x) (defmacro m () (x-p (make-x))) (assert (m))"
        limits = replace(Limits(), evaluator_work=4, value_nodes=3)
        with patch("frontends.lizp.static_expand._AGGREGATE_CAPS", _MacroBudget(128, 11, 10_000)):
            render_prepared(prepared(source, limits=limits))
        with patch("frontends.lizp.static_expand._AGGREGATE_CAPS", _MacroBudget(128, 10, 10_000)):
            with self.assertRaisesRegex(Diagnostic, "aggregate work limit exceeded"):
                prepared(source, limits=limits)
        render_prepared(prepared(source + " (assert (m))", limits=limits))
        with self.assertRaisesRegex(Diagnostic, "recursion limit exceeded"):
            prepared("(defun recurse () (recurse)) (defstruct x (a (recurse))) "
                     "(defmacro m () (x-p (make-x))) (m)",
                     limits=replace(Limits(), evaluator_recursion=3))
        # Descendant layout work counts inherited slots and generated accessors.
        declaration = "(defstruct p a b c) (defstruct (d (:include p)))"
        with patch("frontends.lizp.static_expand._AGGREGATE_CAPS", _MacroBudget(128, 33, 10_000)):
            prepared(declaration)
        with patch("frontends.lizp.static_expand._AGGREGATE_CAPS", _MacroBudget(128, 32, 10_000)):
            with self.assertRaisesRegex(Diagnostic, "aggregate work limit exceeded"):
                prepared(declaration)

    def test_prelude_privacy_and_independent_analyses(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "prelude.lizp"
            file.write_text("""\
(defstruct private-row (syntax nil :type list))
(defun lower (row) (cons 'defprop (private-row-syntax row)))
(defmacro defproperties (row) (lower (copy-private-row (make-private-row :syntax row))))
""")
            with patch.object(static_prelude, "PRELUDE_FILES", (file,)):
                options = PreludeOptions()
                source = "(deffeature s (defproperties (p bool :default t)))"
                expected = render_prepared(prepared("(deffeature s (defprop p bool :default t))"))
                for tier in ("builtins", "templates", "programmable"):
                    self.assertEqual(render_prepared(prepared(source, prelude=options, tier=tier)), expected)
                shadow = "(defstruct private-row another) (defmacro local () (private-row-another (make-private-row :another t))) (assert (local))"
                self.assertEqual(render_prepared(prepared(shadow + source, prelude=options)), expected)
                with self.assertRaisesRegex(Diagnostic, "unsupported form"):
                    prepared("(defmacro leak () (make-private-row)) (leak)", prelude=options)
                with self.assertRaisesRegex(Diagnostic, "work limit exceeded"):
                    prepared(source, prelude=options, limits=replace(Limits(), evaluator_work=2), tier="builtins")
                file.write_text("(defstruct (broken (:include later))) (defmacro defproperties () t)")
                with self.assertRaisesRegex(Diagnostic, "unknown included structure"):
                    prepared("(assert t)", prelude=options, tier="builtins")
            # In either source order, each analysis gets its own type identity/table.
            defs, use = Path(directory) / "defs.lizp", Path(directory) / "use.lizp"
            use.write_text("(defmacro m () (x-a (make-x)))\n(assert (m))")
            options = dict(directory=directory, output_dir="not-created", tier="programmable")
            for value in ("t", "nil", "t"):
                defs.write_text(f"(defstruct x (a {value}))")
                issues = check_static([defs, use], **options)
                self.assertEqual(bool(issues), value == "nil")
                if issues:
                    self.assertIn("assertion failed", issues[0].message)
            issue, = check_static([use, defs], **options)
            self.assertIn("unsupported form", issue.message)
            self.assertEqual(Path(issue.location.file).resolve(), use.resolve())
            self.assertFalse((Path(directory) / "not-created").exists())

    def test_copied_syntax_keeps_kconfig_spelling_and_uses_current_snapshot(self):
        source = """\
(defstruct row (syntax nil :type symbol))
(defmacro emit (value)
  (let ((row (copy-row (make-row :syntax value))))
    `(defprop diagnostics bool :default ,(row-syntax row))))
(deffeature queue (emit kconfig.LOG))
(feature queue :compatible queue :label queue :enabled t)
"""
        forms = read(source, "app.lizp")
        with tempfile.TemporaryDirectory() as directory:
            snapshot_path = Path(directory) / "snapshot.json"
            for enabled in (True, False, True):
                snapshot_path.write_text(json.dumps({"version": 1, "symbols": {
                    "LOG": {"type": "bool", "state": "resolved", "value": enabled},
                }}))
                actual = prepare_static_forms(forms, load_snapshot(snapshot_path), tier="programmable")
                value = "t" if enabled else "nil"
                expected = prepared(f"(deffeature queue (defprop diagnostics bool :default {value})) "
                                    "(feature queue :compatible queue :label queue :enabled t)")
                self.assertEqual(render_prepared(actual), render_prepared(expected))
