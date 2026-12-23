from dataclasses import FrozenInstanceError
import unittest

from frontends.lizp.reader import Diagnostic, TOKEN_LENGTH_LIMIT
from frontends.lizp.tests.static_core import read_core as read
from frontends.lizp.scalar import Scalar
from frontends.lizp.static_eval import EvalLimits, _Budget, evaluate_file
from frontends.lizp.static_schema import (
    BindingDecl, DuplicateDeclaration, InheritanceConflict, InheritanceCycle, PropertyDecl,
    register_schemas, resolve_schemas,
)


SOURCE = "schemas.lizp"


def register(source, **limits):
    return register_schemas(read(source, SOURCE), budget=_Budget(EvalLimits(**limits)))


class StaticSchemaTests(unittest.TestCase):
    def assert_error(self, source, message, highlight, **limits):
        with self.assertRaises(Diagnostic) as caught:
            register(source, **limits)
        error = caught.exception
        self.assertIn(message, error.message)
        self.assertEqual(error.span.source, SOURCE)
        self.assertEqual(source[error.span.start:error.span.end], highlight)
        return error

    def test_ordered_schema_sites_members_and_original_syntax(self):
        syntax = read(
            "(defvar state 1)\n"
            "(setf state 2)\n"
            "(DefFeature Network.Child :INCLUDE Network.Base\n"
            "  (defvar Label (/ 1 0) :type I32)\n"
            "  (defprop Size U32 :MAX (u32 state) :DEFAULT feat.other.size :MIN 5)\n"
            "  (assert nil)\n"
            "  (defconst Snapshot (+ label size) :type U32)\n"
            "  (defprop Ready Bool :REQUIRED T)\n"
            "  (defprop Absent i32)\n"
            "  (defconst Inferred size))\n"
            "(setf state 4)\n"
            "(deffeature Network.Base (defprop Size U32))\n",
            SOURCE,
        )
        registry = register_schemas(iter(syntax), budget=_Budget(EvalLimits()))
        self.assertEqual(list(registry.schemas), ["network.child", "network.base"])
        self.assertTrue(all(a is b for a, b in zip(registry.forms, syntax, strict=True)))
        child, base = registry.schemas.values()
        self.assertEqual((child.capture_index, base.capture_index), (2, 4))
        self.assertIs(child.form, syntax[2])
        self.assertIs(child.name, syntax[2].items[1])
        self.assertIs(child.parent, syntax[2].items[3])
        self.assertEqual(child.parent.name, "network.base")
        self.assertIsNone(base.parent)
        self.assertEqual(list(child.members), ["label", "size", "snapshot", "ready", "absent", "inferred"])
        variable, size, assertion, constant, required, absent, inferred = (entry for entry, _ in child.body)
        self.assertIs(assertion, syntax[2].items[6])
        for (entry, depth), original in zip(child.body, syntax[2].items[4:]):
            self.assertEqual(depth, 2)
            if isinstance(entry, (BindingDecl, PropertyDecl)):
                self.assertIs(entry, child.members[entry.name])
                self.assertIs(entry.form, original)
        self.assertFalse(variable.public)
        self.assertIs(variable.type, Scalar.I32)
        self.assertIs(variable.initializer, variable.form.items[2])
        self.assertTrue(constant.public)
        self.assertIs(constant.type, Scalar.U32)
        self.assertIsNone(inferred.type)
        self.assertIs(size.type, Scalar.U32)
        self.assertEqual([option.keyword.name for option in size.options], [":max", ":default", ":min"])
        for index, option in enumerate(size.options):
            self.assertIs(option.keyword, size.form.items[3 + 2 * index])
            self.assertIs(option.operand, size.form.items[4 + 2 * index])
        self.assertIs(required.type, Scalar.BOOL)
        self.assertIs(required.options[0].operand.value, True)
        self.assertEqual(absent.options, ())

    def test_registration_does_not_resolve_or_check_expressions(self):
        result = register(
            "(deffeature first :include second\n"
            "  (defprop x bool :min 1 :max 0 :default unbound)\n"
            "  (defconst y (if nil missing (/ 1 0)))\n"
            "  (assert nil))\n"
            "(deffeature second :include first)\n"
            "(deffeature third :include missing)\n"
            "(deffeature self :include self)"
        )
        self.assertEqual([schema.parent.name for schema in result.schemas.values()],
                         ["second", "first", "missing", "self"])
        with self.assertRaisesRegex(InheritanceCycle, "first -> second -> first"):
            evaluate_file(result.forms)

    def test_immutability_order_and_isolation(self):
        source = "(defconst shared 1)\n(deffeature a.b (defconst shared 2))\n" \
                 "(deffeature a_b (defvar shared 3))"
        first, second = register(source), register(source)
        self.assertEqual(first, second)
        self.assertIsNot(first.schemas, second.schemas)
        public = first.schemas["a.b"]
        private = first.schemas["a_b"]
        self.assertTrue(public.members["shared"].public)
        self.assertFalse(private.members["shared"].public)
        for mapping in (first.schemas, public.members):
            with self.assertRaises(TypeError):
                mapping["changed"] = None
        with self.assertRaises(FrozenInstanceError):
            public.capture_index = 99
        with self.assertRaises(FrozenInstanceError):
            public.members["shared"].public = False
        self.assertEqual(tuple(register("(deffeature fresh)").schemas), ("fresh",))

    def test_names_and_schema_header(self):
        cases = (
            ("(deffeature)", "expected ($deffeature", "(deffeature)"),
            ("(deffeature :bad)", "literal simple or qualified schema name", ":bad"),
            ("(deffeature nil)", "literal simple or qualified schema name", "nil"),
            ("(deffeature 3)", "literal simple or qualified schema name", "3"),
            ("(deffeature (a))", "literal simple or qualified schema name", "(a)"),
            ("(deffeature part.)", "literal simple or qualified schema name", "part."),
            ("(deffeature part..end)", "literal simple or qualified schema name", "part..end"),
            ("(deffeature part.4)", "literal simple or qualified schema name", "part.4"),
            ("(deffeature Feat.part)", "literal simple or qualified schema name", "Feat.part"),
            ("(deffeature name :bad 1)", "unknown schema option: :bad", ":bad"),
            ("(deffeature name :include)", "missing literal parent name", ":include"),
            ("(deffeature name :include (if t a b))", "literal simple or qualified schema name", "(if t a b)"),
            ("(deffeature name :include base.nil)", "literal simple or qualified schema name", "base.nil"),
            ("(deffeature name (assert t) :include other)", "must immediately follow", ":include"),
        )
        for source, message, highlight in cases:
            with self.subTest(source=source):
                self.assert_error(source, message, highlight)
        longest = "a." + "b" * (TOKEN_LENGTH_LIMIT - 2)
        self.assertIn(longest, register(f"(deffeature {longest})").schemas)

    def test_local_declaration_and_option_syntax(self):
        cases = (
            ("(defprop x)", "expected (defprop", "(defprop x)"),
            ("(defprop x void)", "expected a static type", "void"),
            ("(defprop x (i32))", "expected a static type", "(i32)"),
            ("(defprop path.x i32)", "unqualified non-reserved binding name", "path.x"),
            ("(defprop feat i32)", "unqualified non-reserved binding name", "feat"),
            ("(defprop :x i32)", "unqualified non-reserved binding name", ":x"),
            ("(defprop x i32 :status t)", "unknown property option", ":status"),
            ("(defprop x i32 required t)", "expected a property option keyword", "required"),
            ("(defprop x i32 :max)", "missing operand", ":max"),
            ("(defprop x i32 :min :max 3)", "missing operand", ":min"),
            ("(defprop x i32 :required nil)", "takes literal t", "nil"),
            ("(defprop x i32 :required 1)", "takes literal t", "1"),
            ("(defprop x i32 :required (not nil))", "takes literal t", "(not nil)"),
            ("(defprop x i32 :required t :default 1)", "mutually exclusive", ":default"),
            ("(defprop x i32 :default 1 :required t)", "mutually exclusive", ":required"),
            ("(defconst x)", "expected (defconst", "(defconst x)"),
            ("(defvar x 0 :type)", "expected (defvar", "(defvar x 0 :type)"),
            ("(defconst x 0 :default i32)", "expected :type", ":default"),
            ("(defconst x 0 :type void)", "expected a static type", "void"),
            ("(defvar x.y 0)", "unqualified non-reserved binding name", "x.y"),
        )
        for form, message, highlight in cases:
            with self.subTest(form=form):
                self.assert_error(f"(deffeature schema {form})", message, highlight)
        for name in ("compatible", "label", "enabled", "status"):
            for member in (f"(defprop {name} bool)", f"(defconst {name} nil)"):
                with self.subTest(member=member):
                    self.assert_error(f"(deffeature x {member})", "reserved public member name", name)
            self.assertIn(name, register(f"(deffeature x (defvar {name} nil))").schemas["x"].members)

    def test_duplicate_diagnostics_keep_both_locations(self):
        first, = read("(deffeature Demo)", "first.lizp")
        second, = read("\n(deffeature DEMO)", "second.lizp")
        with self.assertRaises(DuplicateDeclaration) as caught:
            register_schemas((first, second), budget=_Budget(EvalLimits()))
        self.assertIs(caught.exception.first_span, first.items[1].span)
        self.assertIs(caught.exception.span, second.items[1].span)
        self.assertIn("first.lizp:1:13", str(caught.exception))
        self.assertIn("second.lizp:2:13", str(caught.exception))

        for first in ("(defprop Name i32)", "(defconst Name 1)", "(defvar Name 1)"):
            for second in ("(defprop NAME i32)", "(defconst NAME 1)", "(defvar NAME 1)"):
                with self.subTest(first=first, second=second):
                    source = f"(deffeature schema\n {first}\n {second})"
                    error = self.assert_error(source, "duplicate schema member: name", "NAME")
                    self.assertEqual((error.first_span.line, error.span.line), (2, 3))
                    self.assertEqual(source[error.first_span.start:error.first_span.end], "Name")
        for source, option in (
            ("(deffeature x :include y\n :INCLUDE z)", ":INCLUDE"),
            ("(deffeature x (defprop y i32 :min 1\n :MIN 2))", ":MIN"),
            ("(deffeature x (defconst y 1 :type i32\n :TYPE u32))", ":TYPE"),
            ("(deffeature x (defvar y 1 :type i32\n :TYPE u32))", ":TYPE"),
        ):
            error = self.assert_error(source, "duplicate", option)
            self.assertEqual((error.first_span.line, error.span.line), (1, 2))
            self.assertEqual(source[error.first_span.start:error.first_span.end], option.lower())

    def test_context_checks_reach_dormant_forms_but_not_contextual_names(self):
        cases = (
            ("(defprop bad i32)", "direct schema member", "defprop"),
            ("(when nil (deffeature bad))", "direct top-level", "deffeature"),
            ("(deffeature outer (deffeature inner))", "direct top-level", "deffeature"),
            ("(deffeature x (if nil (defprop bad i32)))", "direct schema member", "defprop"),
            ("(deffeature x (dotimes (i 0) (defvar bad 1)))", "direct top-level or schema member", "defvar"),
            ("(deffeature x (defprop p i32 :min (defconst y 1)))", "direct top-level or schema member", "defconst"),
            ("(deffeature x (defconst y (let ((feature (defprop bad i32))) 0)))", "direct schema member", "defprop"),
            ("(defconst x (if t 0 (defconst y 1)))", "direct top-level or schema member", "defconst"),
            ("(feature f :compatible s)", "not supported", "feature"),
            ("(deffeature x (feature-group group))", "not supported", "feature-group"),
            ("(when nil (feature f :compatible s))", "not supported", "feature"),
        )
        for source, message, highlight in cases:
            with self.subTest(source=source):
                error = self.assert_error(source, message, highlight)
                self.assertEqual(error.span.start, source.rindex(highlight))
        for name in ("behavior", "vm", "vm-trait", "defnative", "native", "import", "use", "defentry",
                     "defun", "defmacro"):
            with self.subTest(name=name):
                self.assert_error(f"(deffeature x (when nil ({name} x)))", "not permitted", name)

        result = register(
            "(deffeature setup (defvar deffeature 0) (defconst defprop 0)\n"
            " (let ((feature 0) (defconst 1) (behavior 3)) (+ feature defconst))\n"
            " (dotimes (deffeature 0) (assert t)))"
        )
        self.assertEqual(tuple(result.schemas["setup"].members), ("deffeature", "defprop"))

    def test_budgets_cover_whole_file_and_iterative_context_scan(self):
        self.assertEqual(register("", work=0, storage=0, depth=0).forms, ())
        source = "(deffeature a)\n(deffeature b)"
        self.assertEqual(tuple(register(source, work=8, storage=6, depth=2).schemas), ("a", "b"))
        self.assert_error(source, "work limit exceeded", "b", work=5)
        self.assert_error(source, "storage limit exceeded", "b", storage=5)
        self.assert_error(source, "depth limit exceeded", "deffeature", depth=1)
        self.assert_error("(deffeature a (defconst x (progn " + "1 " * 4096 + ")))",
                          "work limit exceeded", "1", work=20)
        deep = "(deffeature a (defconst x " + "(not " * 80 + "nil" + ")" * 82
        self.assert_error(deep, "depth limit exceeded", "not", depth=3)
        self.assertIn("a", register(deep).schemas)
        self.assert_error("(deffeature a (defprop p i32 :default 1))", "storage limit exceeded",
                          ":default", storage=6)

        budget = _Budget(EvalLimits(work=8))
        registry = register_schemas(read(source), budget=budget)
        with self.assertRaisesRegex(Diagnostic, "work limit exceeded"):
            budget.step(registry.forms[0].span)


def resolve(source, **limits):
    budget = _Budget(EvalLimits(**limits))
    return resolve_schemas(register_schemas(read(source, SOURCE), budget=budget), budget=budget)


class StaticInheritanceTests(unittest.TestCase):
    def assert_error(self, source, message, highlight, **limits):
        with self.assertRaises(Diagnostic) as caught:
            resolve(source, **limits)
        error = caught.exception
        self.assertIn(message, error.message)
        self.assertEqual(error.span.source, SOURCE)
        self.assertEqual(source[error.span.start:error.span.end], highlight)
        return error

    def test_reverse_chain_order_and_declaring_scopes(self):
        forms = read(
            "(defvar stamp 0)\n"
            "(deffeature tip :include middle\n"
            " (defprop extra bool) (defprop count u32 :default stamp :max 24)\n"
            " (defvar scratch 3) (defconst tip-size (+ size extra)))\n"
            "(setf stamp 1)\n"
            "(deffeature middle :include base\n"
            " (defprop count u32 :min stamp :max 32) (assert nil))\n"
            "(setf stamp 2)\n"
            "(deffeature base\n"
            " (defvar scratch 7) (defconst size (+ scratch count))\n"
            " (defprop count u32 :default scratch :min 0 :max 64) (defprop spare i32))\n"
            "(deffeature sibling :include base (defprop other i32))",
            SOURCE,
        )
        budget = _Budget(EvalLimits())
        registry = register_schemas(forms, budget=budget)
        resolved = resolve_schemas(registry, budget=budget)
        self.assertEqual(list(registry.schemas), ["tip", "middle", "base", "sibling"])
        self.assertEqual(list(resolved), ["base", "middle", "tip", "sibling"])
        base, middle, tip, sibling = resolved.values()
        for schema in resolved.values():
            declaration = schema.declaration
            self.assertIs(declaration, registry.schemas[declaration.name.name])
            self.assertIs(declaration.form, forms[declaration.capture_index])
        self.assertEqual([s.declaration.capture_index for s in (base, middle, tip)], [5, 3, 1])
        self.assertEqual([s.depth for s in (base, middle, tip, sibling)], [1, 2, 3, 2])
        self.assertIsNone(base.parent)
        self.assertIs(middle.parent, base)
        self.assertIs(tip.parent, middle)
        self.assertIs(sibling.parent, base)
        self.assertEqual(list(tip.members), ["size", "count", "spare", "extra", "tip-size"])
        self.assertEqual(list(sibling.members), ["size", "count", "spare", "other"])
        self.assertEqual(list(base.members), ["size", "count", "spare"])
        self.assertIs(tip.members["spare"], base.members["spare"])
        self.assertIs(tip.members["size"], base.members["size"])
        self.assertIs(tip.members["size"].scope, base.declaration)
        self.assertIs(tip.members["size"].declaration, base.declaration.body[1][0])
        self.assertIsNot(base.declaration.members["scratch"], tip.declaration.members["scratch"])
        self.assertNotIn("scratch", middle.declaration.members)
        self.assertIs(middle.declaration.body[1][0], forms[3].items[5])

        first, second, last = (s.members["count"] for s in (base, middle, tip))
        self.assertIsNone(first.previous)
        self.assertIs(second.previous, first)
        self.assertIs(last.previous, second)
        self.assertIs(sibling.members["count"], first)
        self.assertIs(last.scope, tip.declaration)
        self.assertIs(last.declaration, tip.declaration.body[1][0])
        self.assertIs(last.origin, first.declaration)
        self.assertIs(last.origin, base.declaration.members["count"])
        self.assertIs(second.default, first.default)
        self.assertIs(last.minimum, second.minimum)
        for attribute, schema, option_index in (
            (first.default, base, 0), (first.minimum, base, 1), (first.maximum, base, 2),
            (second.minimum, middle, 0), (second.maximum, middle, 1),
            (last.default, tip, 0), (last.maximum, tip, 1),
        ):
            with self.subTest(attribute=attribute.option.keyword.name, schema=schema.declaration.name.name):
                self.assertIs(attribute.scope, schema.declaration)
                option = schema.declaration.members["count"].options[option_index]
                self.assertIs(attribute.option, option)
                self.assertIs(attribute.option.operand.span, option.operand.span)
        for mapping in (resolved, tip.members):
            with self.assertRaises(TypeError):
                mapping["changed"] = None
        with self.assertRaises(FrozenInstanceError):
            last.previous = None
        with self.assertRaises(FrozenInstanceError):
            tip.parent = None

    def test_required_removes_default_and_omission_keeps_required(self):
        resolved = resolve(
            "(deffeature original (defprop p i32 :default 5) (defprop q bool))\n"
            "(deffeature mandatory :include original (defprop p i32 :required t))\n"
            "(deffeature still :include mandatory (defprop p i32 :min 3))\n"
            "(deffeature optional :include original (defprop p i32 :default 2))"
        )
        original, mandatory, still, optional = [s.members["p"] for s in resolved.values()]
        self.assertIsNone(mandatory.default)
        self.assertIsNone(still.default)
        self.assertIs(still.required, mandatory.required)
        self.assertIs(still.required.scope, resolved["mandatory"].declaration)
        self.assertIs(still.required.option.operand.value, True)
        self.assertIs(still.previous.previous, original)
        self.assertIsNone(optional.required)
        self.assertEqual(optional.default.option.operand.value, 2)
        for schema in resolved.values():
            prop = schema.members["q"]
            self.assertIsNone(prop.default)
            self.assertIsNone(prop.required)

    def test_refinement_preserves_unchecked_expressions(self):
        resolved = resolve(
            "(deffeature root (defprop p bool :min 4 :max 1 :default unknown))\n"
            "(deffeature child :include root\n"
            " (defprop p bool :min 0 :max (/ 1 0) :default (+ t feat.missing.value))\n"
            " (defconst k (/ 1 0)) (assert nil))"
        )
        prop = resolved["child"].members["p"]
        self.assertEqual(prop.minimum.option.operand.value, 0)
        self.assertEqual(prop.previous.minimum.option.operand.value, 4)
        self.assertEqual(prop.previous.maximum.option.operand.value, 1)
        self.assertEqual(prop.previous.default.option.operand.name, "unknown")

    def test_member_conflicts_locate_both_declarations(self):
        cases = (
            ("(defprop Name u32)", "(defprop NAME i32)", "change type", "i32", "u32"),
            ("(defprop Name u32)", "(defconst NAME 1)", "change kind", "NAME", "Name"),
            ("(defconst Name 1)", "(defprop NAME u32)", "change kind", "NAME", "Name"),
            ("(defconst Name 1)", "(defconst NAME 2)", "override inherited constant", "NAME", "Name"),
            ("(defprop Name u32)", "(defvar NAME 2)", "conflicts with inherited public", "NAME", "Name"),
            ("(defconst Name 1)", "(defvar NAME 2)", "conflicts with inherited public", "NAME", "Name"),
            ("(defvar Name 1)", "(defprop NAME u32)", "conflicts with inherited private", "NAME", "Name"),
            ("(defvar Name 1)", "(defconst NAME 2)", "conflicts with inherited private", "NAME", "Name"),
            ("(defprop Name u32 :required t)", "(defprop NAME u32 :default 2)",
             "cannot default required property", ":default", ":required"),
        )
        for base, derived, message, highlight, origin in cases:
            with self.subTest(base=base, derived=derived):
                source = (f"(deffeature child :include middle {derived})\n"
                          f"(deffeature root {base})\n(deffeature middle :include root)")
                error = self.assert_error(source, message, highlight)
                self.assertIsInstance(error, InheritanceConflict)
                self.assertEqual((error.span.line, error.inherited_span.line), (1, 2))
                self.assertEqual(source[error.inherited_span.start:error.inherited_span.end], origin)
                self.assertIn(f"{SOURCE}:2:{error.inherited_span.column}", str(error))
        error = self.assert_error(
            "(deffeature base (defprop p i32))\n"
            "(deffeature child :include base (defprop p i32) (defprop P i32))",
            "duplicate schema member", "P",
        )
        self.assertIsInstance(error, DuplicateDeclaration)
        self.assertEqual(error.first_span.line, 2)

    def test_cycle_reports_only_the_cycle_and_highlights_the_closing_edge(self):
        budget = _Budget(EvalLimits())
        forms = (*read("(deffeature tip :include Upper)\n(deffeature Second :include upper)", "a.lizp"),
                 *read("(deffeature Upper :include SECOND)", "b.lizp"))
        registry = register_schemas(forms, budget=budget)
        with self.assertRaises(InheritanceCycle) as caught:
            resolve_schemas(registry, budget=budget)
        error = caught.exception
        self.assertIs(error.span, forms[1].items[3].span)
        self.assertEqual(error.chain, (forms[2].items[1], forms[1].items[1]))
        self.assertIn("upper -> second -> upper", str(error))
        self.assertIn("upper at b.lizp:1:13, second at a.lizp:2:13", str(error))
        error = self.assert_error("(deffeature self :include SELF)", "self -> self", "SELF")
        self.assertEqual(tuple(site.name for site in error.chain), ("self",))

    def test_first_diagnostic_follows_source_order_and_completes_parents_first(self):
        error = self.assert_error(
            "(deffeature child :include parent)\n(deffeature unrelated :include EARLIER)\n"
            "(deffeature parent :include MISSING)\n(deffeature cycle :include cycle)",
            "unknown parent schema: missing", "MISSING",
        )
        self.assertEqual(error.span.line, 3)
        error = self.assert_error(
            "(deffeature child :include parent (defconst p 1))\n"
            "(deffeature base (defprop p u32))\n"
            "(deffeature parent :include base (defprop p i32) (defconst p2 0))\n"
            "(deffeature later :include missing)",
            "change type", "i32",
        )
        self.assertEqual(error.span.line, 3)
        self.assert_error(
            "(deffeature base (defprop a i32) (defprop b i32))\n"
            "(deffeature child :include base (defconst B 0) (defconst A 0))",
            "change kind of inherited member: b", "B",
        )

    def test_depth_limit_is_independent_of_completed_parent_cache(self):
        forward = ["(deffeature s0)"] + [f"(deffeature s{i} :include s{i-1})" for i in range(1, 129)]
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                at_limit = forward[:128]
                if reverse:
                    at_limit.reverse()
                resolved = resolve("\n".join(at_limit))
                self.assertEqual(resolved["s127"].depth, 128)
                beyond = forward[::-1] if reverse else forward
                self.assert_error("\n".join(beyond), "inheritance depth limit exceeded",
                                  "s0" if reverse else "s127")
        self.assert_error(
            "(deffeature root)\n(deffeature end :include mid)\n(deffeature mid :include root)",
            "inheritance depth limit exceeded", "root", depth=2,
        )

    def test_resolution_uses_registration_budget_and_leaves_no_partial_state(self):
        self.assertEqual(dict(resolve("", work=0, storage=0, depth=0)), {})
        source = "(deffeature a)\n(deffeature b)"
        self.assert_error(source, "work limit exceeded", "a", work=8)
        self.assert_error(source, "storage limit exceeded", "a", storage=6)

        budget = _Budget(EvalLimits())
        registry = register_schemas(read("(deffeature a)\n(deffeature b :include a)", SOURCE), budget=budget)
        budget.reserve(registry.schemas["a"].name.span, budget.storage - 4)
        with self.assertRaisesRegex(Diagnostic, "storage limit exceeded"):
            resolve_schemas(registry, budget=budget)
        self.assertEqual(list(registry.schemas), ["a", "b"])
        self.assertEqual(list(resolve("(deffeature b)")), ["b"])
        self.assertEqual(list(resolve(source)), ["a", "b"])

    def test_fanout_shares_unchanged_indexes_and_charges_changed_copies(self):
        base = "(deffeature base " + " ".join(f"(defprop p{i} i32)" for i in range(64)) + ")"
        sources = (
            base + "\n" + "\n".join(f"(deffeature c{i} :include base)" for i in range(64)),
            base + "\n" + "\n".join(f"(deffeature c{i} :include base (defprop q i32))" for i in range(64)),
        )
        for adds_member, source in enumerate(sources):
            with self.subTest(adds_member=bool(adds_member)):
                forms = read(source, SOURCE)
                caps = EvalLimits()
                budget = _Budget(caps)
                register_schemas(forms, budget=budget)
                limits = dict(work=caps.work - budget.work + 1800,
                              storage=caps.storage - budget.storage + 1800)
                if not adds_member:
                    resolved = resolve(source, **limits)
                    for name, schema in resolved.items():
                        if name != "base":
                            self.assertIs(schema.members, resolved["base"].members)
                else:
                    self.assert_error(source, "work limit exceeded", "q", work=limits["work"])
                    self.assert_error(source, "storage limit exceeded", "q", storage=limits["storage"])
                    resolved = resolve(source)
                    self.assertEqual(list(resolved["c63"].members)[-1], "q")
                    self.assertNotIn("q", resolved["base"].members)


if __name__ == "__main__":
    unittest.main()
