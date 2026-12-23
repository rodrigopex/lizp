"""Primitive schema registration, refinement, and source provenance."""

from dataclasses import replace
import unittest

from frontends.lizp.reader import Diagnostic, Limits, read
from frontends.lizp.static_build import render_prepared
from frontends.lizp.static_eval import EvalLimits, _Budget, evaluate_file
from frontends.lizp.static_expand import STATIC_LIMITS
from frontends.lizp.static_kconfig import completion_prefix, prepare_static_forms
from frontends.lizp.static_prelude import PreludeOptions
from frontends.lizp.static_schema import (
    DuplicateDeclaration, InheritanceConflict, register_schemas, resolve_schemas,
)


PRIMITIVE = PreludeOptions(enabled=False)


class StaticPrimitiveTests(unittest.TestCase):
    def prepare(self, text, *, tier="builtins", limits=Limits()):
        return prepare_static_forms(read(text, "app.lizp", limits), None,
                                    prelude=PRIMITIVE, tier=tier, limits=limits)

    def check_error(self, text, message, highlight, **kwargs):
        with self.assertRaisesRegex(Diagnostic, message) as caught:
            render_prepared(self.prepare(text, **kwargs))
        span = caught.exception.span
        self.assertEqual((span.source, text[span.start:span.end]), ("app.lizp", highlight))
        return caught.exception

    def test_refinements_keep_origin_order_and_explicit_provenance(self):
        # Forward include, transitive inheritance, both spellings and mixed schemas.
        source = """\
(progn ($deffeature child :include middle
  (progn ($refineprop size u32 :default 12 :min 6))
  (defconst total (+ size other))))
(deffeature middle :include base (defprop size u32 :min 4))
($deffeature base (defprop size u32 :default 8) (defprop other u32 :default 7))
"""
        forms = self.prepare(source).forms
        budget = _Budget(EvalLimits())
        schemas = resolve_schemas(register_schemas(forms, budget=budget), budget=budget)
        child, middle, base = (schemas[name].members["size"] for name in ("child", "middle", "base"))
        self.assertEqual(list(schemas["child"].members), ["size", "other", "total"])
        self.assertIs(child.previous, middle)
        self.assertIs(middle.previous, base)
        self.assertIs(child.origin, base.declaration)
        self.assertTrue(child.declaration.explicit_refinement)
        self.assertFalse(middle.declaration.explicit_refinement)
        self.assertFalse(base.declaration.explicit_refinement)
        self.assertEqual(child.declaration.form.span.line, 2)
        self.assertEqual([name.name for name in evaluate_file(forms).schema_names],
                         ["child", "middle", "base"])
        result = evaluate_file(self.prepare(source + """
(feature live :compatible child :label live)
(assert (= feat.live.total 19))
(assert (= feat.live.size 12))
""").forms)
        self.assertEqual(result.nodes[0].properties["size"].cell.value, 12)

    def test_core_schema_macro_matches_primitive_at_scale(self):
        def outputs(source):
            forms = prepare_static_forms(read(source, "scale.lizp"), None, prelude=PRIMITIVE)
            return render_prepared(forms)

        cases = [
            "".join(f"(deffeature s{i})\n" for i in range(12_000)),
            "(deffeature wide " + " ".join(
                f"(defprop p{i} u32 :default {i})" for i in range(8_000)) + ")\n"
            "(feature item :compatible wide :enabled t)",
        ]
        for source in cases:
            with self.subTest(size=len(source)):
                self.assertEqual(outputs(source), outputs(source.replace("(deffeature ", "($deffeature ")))

        base = "(deffeature base " + " ".join(f"(defprop p{i} u32 :default {i})" for i in range(2_000)) + ")"
        rows = [f"p{i} u32 :default {i + 1}" for i in range(2_000)]
        grouped = "\n(deffeature child :include (base " + " ".join(f"({row})" for row in rows) + "))"
        direct = "\n($deffeature child :include base " + " ".join(f"($refineprop {row})" for row in rows) + ")"
        feature = "\n(feature item :compatible child :enabled t)"
        self.assertEqual(outputs(base + grouped + feature), outputs(base + direct + feature))

    def test_nested_macro_calls_in_a_wide_written_schema(self):
        props = " ".join(f"(defprop p{i} u32 :default {i})" for i in range(200))
        calls = " ".join(f"(property p{i} {i})" for i in range(200))
        source = "(defmacro property (name value) `(defprop ,name u32 :default ,value))\n"
        feature = "\n(feature item :compatible child :enabled t)"
        self.assertEqual(
            render_prepared(self.prepare(source + f"(deffeature child {calls})" + feature,
                                         tier="templates", limits=STATIC_LIMITS)),
            render_prepared(self.prepare(f"($deffeature child {props})" + feature, limits=STATIC_LIMITS)))
        rows = [[f"(g{i}-p{j} u32 :default {j})" for j in range(19)] for i in range(120)]
        groups = " ".join("(defproperties " + " ".join(group) + ")" for group in rows)
        direct = " ".join("(defprop " + row[1:] for group in rows for row in group)
        self.assertEqual(
            render_prepared(prepare_static_forms(read(f"(deffeature child {groups})" + feature), None)),
            render_prepared(self.prepare(f"($deffeature child {direct})" + feature, limits=STATIC_LIMITS)))

    def test_public_schema_diagnostics_hide_internal_lowering(self):
        for text, message, highlight in (
            ("(deffeature)", r"expected \(deffeature name", "(deffeature)"),
            ("(when t (deffeature s))", "unsupported static form: deffeature", "deffeature"),
            ("(deffeature a (deffeature b))", "deffeature must be a direct top-level", "deffeature"),
            ("(deffeature s (defprop r u8))", "type", "u8"),
        ):
            with self.subTest(text=text):
                error = self.check_error(text, message, highlight)
                self.assertFalse(error.trace)
                self.assertFalse(error.related)

    def test_grouped_refinements_preserve_literal_and_expression_sites(self):
        for prefix, expected in (
            ("(deffeature child :include (kconfig.Key", None),
            ("(deffeature child :include (base (kconfig.Key", None),
            ("(deffeature child :include (base (p kconfig.Key", None),
            ("(deffeature child :include (base (p u32 :default kconfig.Key", "Key"),
            ("($deffeature child :include (base (p u32 :default kconfig.Key", None),
        ):
            with self.subTest(prefix=prefix):
                self.assertEqual(completion_prefix(prefix, len(prefix)),
                                 (expected, len(prefix)) if expected else None)

        source = "(deffeature base (defprop x u32))\n"
        self.check_error(source + "(deffeature child :include (base (x u32) (typo u32)))",
                         "cannot refine unknown inherited property", "typo")
        self.check_error(source + "(deffeature child :include (base (x u32) bad))",
                         "expected \\(property-name type", "bad")
        self.check_error(source + "(deffeature child :include (base (x u32) (missing-type)))",
                         r"expected \(property-name type", "missing-type")

    def test_explicit_refinement_cannot_introduce_a_property(self):
        for source in (
            "($deffeature child ($refineprop typo u32))",
            "($deffeature child :include base ($refineprop typo u32)) (deffeature base)",
            "($deffeature child :include base ($refineprop typo u32)) "
            "(deffeature base (defprop type u32)) (feature disabled :compatible child :enabled nil)",
        ):
            with self.subTest(source=source):
                self.check_error(source, "cannot refine unknown inherited property: typo", "typo")
        for binding, message in (("(defconst x 1)", "cannot change kind"),
                                 ("(defvar x 1)", "conflicts with inherited private variable")):
            with self.subTest(binding=binding):
                err = self.check_error(f"(deffeature base {binding})\n"
                                       "($deffeature child :include base ($refineprop x i32))",
                                       message, "x")
                self.assertIsInstance(err, InheritanceConflict)
                self.assertEqual(err.inherited_span.line, 1)

    def test_inherited_errors_share_sites_with_direct_form(self):
        for base, refinement, message, highlight in (
            ("i32", "u32", "cannot change type", "u32"),
            ("u32 :min 5", "u32 :min 3", "cannot weaken inherited :min", "3"),
            ("u32 :max 5", "u32 :max 8", "cannot weaken inherited :max", "8"),
            ("u32 :required t", "u32 :default 6", "cannot default required", ":default"),
        ):
            findings = []
            for schema, op in (("deffeature", "defprop"), ("$deffeature", "$refineprop")):
                with self.subTest(op=op, refinement=refinement):
                    err = self.check_error(f"(deffeature base (defprop size {base}))\n"
                                           f"({schema} child :include base\n  ({op} size {refinement}))",
                                           message, highlight)
                    self.assertIsInstance(err, InheritanceConflict)
                    self.assertEqual((err.span.line, err.inherited_span.line), (3, 1))
                    findings.append((err.message, err.inherited_span))
            self.assertEqual(*findings)

    def test_duplicate_refinement_spellings_share_a_member_slot(self):
        for first, second in (("$refineprop", "$refineprop"), ("defprop", "$refineprop"),
                              ("$refineprop", "defprop")):
            with self.subTest(first=first, second=second):
                err = self.check_error(
                    "(deffeature base (defprop size u32))\n($deffeature child :include base\n"
                    f" ({first} size u32)\n (progn ({second} SIZE u32)))",
                    "duplicate schema member: size", "SIZE")
                self.assertIsInstance(err, DuplicateDeclaration)
                self.assertEqual((err.span.line, err.first_span.line), (4, 3))

    def test_bad_declarations_preserve_literal_slots_and_placement(self):
        self.assertEqual(self.prepare("($deffeature kconfig.Literal)").references, ())
        for source, message, highlight in (
            ("($deffeature)", r"expected \(\$deffeature name", "($deffeature)"),
            ("($deffeature s :include kconfig.Literal)", "unknown parent schema: kconfig.literal",
             "kconfig.Literal"),
            ("($deffeature s :include :include kconfig.Literal)", "missing literal parent", ":include"),
            ("($deffeature s :extends kconfig.Literal)", "unknown schema option: :extends; use :include", ":extends"),
            ("(deffeature s :extends kconfig.Literal)", "unknown schema option: :extends; use :include", ":extends"),
            ("(deffeature s :EXTENDS base (assert kconfig.Unread))",
             "unknown schema option: :extends", ":EXTENDS"),
            ("(deffeature s :include base :extends kconfig.Literal)", "unknown schema option: :extends; use :include",
             ":extends"),
            ("($deffeature s :include base :include kconfig.Literal)", "duplicate schema inclusion",
             ":include"),
            ("(deffeature s :include (base (x u32)))", "unknown parent schema: base", "base"),
            ("($deffeature s :include (base (x u32)))", "literal simple or qualified schema name",
             "(base (x u32))"),
            ("($deffeature s ($refineprop x))", r"expected \(\$refineprop name type", "x"),
            ("($deffeature s ($refineprop kconfig.Literal bool))", "binding name", "kconfig.Literal"),
            ("($deffeature s ($refineprop x kconfig.Literal))", "type", "kconfig.Literal"),
            ("($deffeature s ($refineprop x bool :required kconfig.Literal))",
             ":required takes literal t", "kconfig.Literal"),
            ("($deffeature s ($refineprop x bool :default kconfig.Read))",
             "configuration unavailable for Read", "kconfig.Read"),
            ("($refineprop x u32)", "unsupported static form", "$refineprop"),
            ("(feature-group n ($refineprop x u32))", "direct schema member", "$refineprop"),
            ("($deffeature s (when nil ($refineprop x u32)))", "direct schema member", "$refineprop"),
            ("(feature-group n (if t ($deffeature s)))", "direct top-level declaration", "$deffeature"),
            ("($deffeature outer ($deffeature inner))", "direct top-level declaration", "$deffeature"),
            ("($deffeature a :include b) ($deffeature b :include a)", "inheritance cycle", "a"),
        ):
            with self.subTest(source=source):
                self.check_error(source, message, highlight)

    def test_option_in_missing_name_slot_does_not_start_body(self):
        for op, option in (("$deffeature", ":include"), ("deffeature", ":include"),
                           ("deffeature", ":extends")):
            with self.subTest(op=op, option=option):
                self.check_error(f"({op} {option} kconfig.NoSuchParent)",
                                 "expected a literal simple or qualified schema name", option)
                self.check_error('(defmacro trap () (error nil "called trap"))\n'
                                 f"({op} {option} (trap))",
                                 "expected a literal simple or qualified schema name", option,
                                 tier="programmable")

    def test_operators_are_reserved_in_all_definition_families(self):
        for op in ("$deffeature", "$refineprop"):
            for form in (f"(defmacro {op} () `t)", f"(defun {op} () t)", f"(defstruct {op} p)"):
                with self.subTest(form=form):
                    self.check_error(form, "reserved", op, tier="programmable")

    def test_macro_output_rechecks_semantics_and_retains_argument_spans(self):
        source = """\
(defmacro schema (name property)
  `($deffeature ,name :include base ($refineprop ,property bool :default t)))
(deffeature base (defprop flag bool))
(schema derived typo)
"""
        self.check_error(source, "unknown inherited property", "typo", tier="templates")
        generated = source.replace(",property", "invented")
        err = self.check_error(generated, "unknown inherited property", "(schema derived typo)", tier="templates")
        self.assertEqual(err.related[0][1], "Generated syntax")
        self.assertEqual(err.related[0][0].line, 2)

    def test_schema_count_does_not_spend_user_rewrites_and_still_has_bounds(self):
        for count in (127, 128, 129):
            for op in ("deffeature", "$deffeature"):
                with self.subTest(count=count, op=op):
                    source = "".join(f"({op} s{i})\n" for i in range(count))
                    limits = replace(Limits(), rewrites=int(op == "deffeature"), ast_nodes=3 * count)
                    prepared = self.prepare(source, limits=limits)
                    self.assertEqual(len(evaluate_file(prepared.forms).schema_names), count)
                    with self.assertRaisesRegex(Diagnostic, "AST node limit exceeded"):
                        self.prepare(source, limits=replace(limits, ast_nodes=limits.ast_nodes - 1))
        self.check_error("(defmacro schema () `($deffeature s))\n(schema)",
                         "rewrite limit exceeded", "(schema)", tier="templates",
                         limits=replace(Limits(), rewrites=0))
        self.check_error("(deffeature s)", "local rewrite limit exceeded", "(deffeature s)",
                         limits=replace(Limits(), rewrites=0))
