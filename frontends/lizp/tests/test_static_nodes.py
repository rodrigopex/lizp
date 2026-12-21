import unittest

from frontends.lizp.reader import Diagnostic, ListNode, Symbol, read
from frontends.lizp.static_eval import EvalLimits, _Budget, evaluate_file
from frontends.lizp.static_nodes import NodeTree, index_node_syntax
from frontends.lizp.static_schema import DuplicateDeclaration, register_schemas, resolve_schemas


SOURCE = "nodes.lizp"


def index(source, *, budget=None):
    if budget is None:
        budget = _Budget(EvalLimits())
    forms = read(source, SOURCE)
    registry = register_schemas(
        (form for form in forms if isinstance(form, ListNode) and form.items
         and isinstance(form.items[0], Symbol) and form.items[0].name == "deffeature"),
        budget=budget,
    )
    schemas = resolve_schemas(registry, budget=budget)
    return forms, schemas, index_node_syntax(iter(forms), schemas, budget=budget), NodeTree(budget)


class NodeSyntaxTests(unittest.TestCase):
    def assert_error(self, source, message, highlight):
        with self.assertRaisesRegex(Diagnostic, message) as caught:
            index(source)
        error = caught.exception
        self.assertEqual(error.span.source, SOURCE)
        self.assertEqual(source[error.span.start:error.span.end], highlight)
        return error

    def test_order_independent_header_and_forward_inherited_members(self):
        forms, schemas, syntax, _ = index("""\
(Feature Output :Capacity (/ 1 0) :Enabled (not feat.other.flag)
  :Label Public :Compatible Net.Derived
  (defconst captured capacity)
  (feature-group Child))
(deffeature net.derived :extends net.base)
(deffeature net.base (defprop capacity u32 :required t)
  (defconst size capacity))
""")
        form = forms[0]
        decl = syntax.declaration(form)
        self.assertIs(decl.form, form)
        self.assertIs(decl.name, form.items[1])
        self.assertEqual(decl.name.name, "output")
        self.assertIs(decl.compatible, form.items[9])
        self.assertIs(decl.schema, schemas["net.derived"])
        self.assertIs(decl.label, form.items[7])
        self.assertEqual(decl.label.name, "public")
        self.assertIs(decl.enabled, form.items[5])
        assignment, = decl.assignments.values()
        self.assertEqual(list(decl.assignments), ["capacity"])
        self.assertIs(assignment.keyword, form.items[2])
        self.assertIs(assignment.operand, form.items[3])
        self.assertEqual(assignment.operand.span.line, 1)
        self.assertIs(decl.body[0], form.items[10])
        self.assertIs(decl.body[1], form.items[11])
        child = syntax.declaration(decl.body[1])
        self.assertEqual(child.name.name, "child")
        self.assertIsNone(child.compatible)
        self.assertIsNone(child.schema)
        self.assertIsNone(child.enabled)
        self.assertIsNone(child.label)
        self.assertEqual(child.assignments, {})
        self.assertIsNone(syntax.declaration(forms[1]))

    def test_contextual_control_bodies_and_binder_names(self):
        forms, _, syntax, _ = index("""\
(progn
  (let ((feature 42) (feature-group 24) (defconst 0))
    (when (= feature 42)
      (dotimes (feature-group 0)
        (if t (feature-group a) (feature-group b))))))
(feature-group c (let ((feature 0)) (definitely-scalar feature))
  (when t (feature-group child)))
""")
        progn, group = forms
        let = progn.items[1]
        when = let.items[2]
        loop = when.items[2]
        conditional = loop.items[2]
        for control in (progn, let, when, loop, conditional, group.items[3]):
            self.assertTrue(syntax.is_structural(control))
        for other in (let.items[1], let.items[1].items[0], let.items[1].items[1],
                      loop.items[1], group, group.items[2]):
            self.assertFalse(syntax.is_structural(other))
        self.assertIsNone(syntax.declaration(let.items[1].items[0]))
        self.assertIsNone(syntax.declaration(loop.items[1]))
        self.assertEqual(syntax.declaration(conditional.items[2]).name.name, "a")
        self.assertEqual(syntax.declaration(conditional.items[3]).name.name, "b")
        self.assertEqual(syntax.declaration(group.items[3].items[2]).name.name, "child")

    def test_invalid_headers_even_on_unselected_paths(self):
        schema = ("(deffeature sub :extends base)\n"
                  "(deffeature base (defprop n i32) (defconst public 0))\n")
        cases = (
            ("(feature)", "requires a name", "(feature)"),
            ("(feature ())", "literal unqualified node name", "()"),
            ("(feature-group feat)", "literal unqualified node name", "feat"),
            ("(feature-group a.b)", "literal unqualified node name", "a.b"),
            ("(feature-group :bad)", "literal unqualified node name", ":bad"),
            ("(feature a)", "requires a literal :compatible", "a"),
            ("(feature a :compatible)", "missing operand", ":compatible"),
            ("(feature a :compatible (if t sub base))", "literal simple or qualified schema name",
             "(if t sub base)"),
            ("(feature a :compatible bad..schema)", "literal simple or qualified schema name",
             "bad..schema"),
            ("(feature a :compatible missing)", "unknown compatible schema", "missing"),
            ("(feature a :compatible sub :label (progn a))", "literal unqualified label", "(progn a)"),
            ("(feature-group a :label nil)", "literal unqualified label", "nil"),
            ("(feature-group a :label :enabled t)", "missing operand", ":label"),
            ("(feature a :compatible sub :n :enabled t)", "missing operand", ":n"),
            ("(feature a :compatible sub :unknown 2)", "unknown property assignment", ":unknown"),
            ("(feature a :compatible sub :public 2)", "cannot assign to schema constant", ":public"),
            ("(feature a :compatible sub :status t)", "unsupported node option", ":status"),
            ("(feature a :compatible sub :extends a)", "only deffeature accepts", ":extends"),
            ("(feature-group a :extends sub)", "only deffeature accepts", ":extends"),
            ("(feature-group a :compatible sub)", "not allowed on a feature-group", ":compatible"),
            ("(feature-group a :n 2)", "not allowed on a feature-group", ":n"),
            ("(feature-group a (assert t) :enabled t)", "options must precede the body", ":enabled"),
            ("(feature a :compatible sub (assert t) :n 2)", "options must precede the body", ":n"),
        )
        for node, message, highlight in cases:
            with self.subTest(node=node):
                self.assert_error(schema + f"(when nil {node})", message, highlight)

    def test_duplicate_options_report_both_tokens(self):
        for key, value in ((":compatible", "demo"), (":label", "tag"),
                           (":enabled", "nil"), (":n", "0")):
            prefix = ":compatible demo " if key != ":compatible" else ""
            source = (f"(feature a {prefix}{key} {value} {key.upper()} {value})\n"
                      "(deffeature demo (defprop n i32))")
            with self.subTest(key=key):
                error = self.assert_error(source, "duplicate node option", key.upper())
                self.assertIsInstance(error, DuplicateDeclaration)
                self.assertEqual(source[error.first_span.start:error.first_span.end], key)

    def test_declarations_rejected_outside_eligible_body_slots(self):
        cases = (
            ("(when (progn (feature-group a) t) t)", "only allowed", "feature-group"),
            ("(let ((x (progn (feature-group a) 1))) x)", "only allowed", "feature-group"),
            ("(dotimes (i (progn (feature-group a) 0)) t)", "only allowed", "feature-group"),
            ("(and t (progn (feature-group a) t))", "only allowed", "feature-group"),
            ("(defconst x (if nil (feature-group a) 0))", "only allowed", "feature-group"),
            ("(feature-group a :enabled (progn (feature-group b) t))", "only allowed",
             "feature-group"),
            ("(deffeature s (defprop n i32))\n(feature a :compatible s :n (feature-group b))",
             "only allowed", "feature-group"),
            ("(feature-group a (if nil (defvar b 0) t))", "must be a direct", "defvar"),
            ("(dotimes (i 0) (defconst bad t))", "must be a direct", "defconst"),
            ("(feature-group a (defprop n i32))", "must be a direct schema member", "defprop"),
            ("(progn (deffeature a))", "must be a direct top-level", "deffeature"),
            ("(deffeature s (when nil (feature-group a)))", "not supported", "feature-group"),
            ("(feature-group a (when nil (behavior b)))", "not permitted", "behavior"),
        )
        for source, message, highlight in cases:
            with self.subTest(source=source):
                self.assert_error(source, message, highlight)

    def test_existing_file_evaluator_does_not_admit_unvalidated_nodes(self):
        for source, message in (
            ("(feature a :compatible missing)", "unknown compatible schema"),
            ("(when nil (feature-group a :enabled 1))", "type mismatch"),
        ):
            with self.subTest(source=source):
                with self.assertRaisesRegex(Diagnostic, message):
                    evaluate_file(read(source, SOURCE))


class NodeTreeTests(unittest.TestCase):
    def test_paths_and_preorder_are_independent_of_global_registration_order(self):
        forms, _, syntax, tree = index("""\
(feature-group A :label alias :enabled nil
  (feature item :compatible q :enabled t (feature-group deep))
  (when t (feature-group second)))
(feature-group B (feature-group item :label other))
(deffeature q (defprop required i32 :required t))
""")
        a_decl, b_decl = map(syntax.declaration, forms[:2])
        item_decl = syntax.declaration(a_decl.body[0])
        a, b = tree.add(a_decl), tree.add(b_decl)
        item = tree.add(item_decl, parent=a)
        second = tree.add(syntax.declaration(a_decl.body[1].items[2]), parent=a)
        b_item = tree.add(syntax.declaration(b_decl.body[0]), parent=b)
        deep = tree.add(syntax.declaration(item_decl.body[0]), parent=item)
        self.assertEqual(list(tree.children()), [a, b])
        self.assertEqual(list(tree.children(a)), [item, second])
        self.assertEqual(list(tree.preorder()), [a, item, deep, second, b, b_item])
        span = forms[0].span
        for path, expected in ((("a",), a), (("a", "item"), item), (("a", "item", "deep"), deep),
                               (("b", "item"), b_item), (("a", "second"), second),
                               (("a", "other"), None), (("alias",), None), ((), None)):
            self.assertIs(tree.by_path(iter(path), span), expected)
        self.assertIs(tree.by_label("alias", span), a)
        self.assertIs(tree.by_label("other", span), b_item)
        self.assertIsNone(tree.by_label("a", span))
        self.assertIsNone(tree.by_label("item", span))
        self.assertIs(deep.parent, item)

    def test_only_registered_branch_claims_an_identity_and_loops_do_not_deduplicate(self):
        forms, _, syntax, tree = index("""\
(if nil (feature-group Same :label Declared) (feature-group same :label declared))
(dotimes (i 4) (feature-group repeated))
""")
        no, yes = map(syntax.declaration, forms[0].items[2:])
        self.assertIsNot(no, yes)
        self.assertEqual(no.name.name, yes.name.name)
        self.assertEqual(list(tree.preorder()), [])
        selected = tree.add(yes)
        self.assertIs(tree.by_label("declared", forms[0].span), selected)
        self.assertEqual(list(tree.preorder()), [selected])

        loop_body = syntax.declaration(forms[1].items[2])
        with self.assertRaisesRegex(ValueError, "parent is not an occurrence"):
            NodeTree(_Budget(EvalLimits())).add(loop_body, parent=selected)
        first = tree.add(loop_body, loop_indices=(1,))
        with self.assertRaisesRegex(DuplicateDeclaration, r"loop indices \(3,\); first loop indices \(1,\)"):
            tree.add(loop_body, loop_indices=(3,))
        self.assertEqual(list(tree.preorder()), [selected, first])

    def test_names_shared_across_kinds_but_labels_are_global_and_explicit(self):
        forms, _, syntax, tree = index("""\
(feature-group name :label first)
(feature Name :compatible s :label unused)
(feature-group parent (feature-group different :label First))
(feature-group other :label name)
(deffeature s)
""")
        first, conflicting, parent, other = map(syntax.declaration, forms[:4])
        tree.add(first)
        ancestor = tree.add(parent)
        with self.assertRaisesRegex(DuplicateDeclaration, "duplicate sibling node name") as caught:
            tree.add(conflicting)
        self.assertEqual(caught.exception.span, conflicting.name.span)
        self.assertEqual(caught.exception.first_span, first.name.span)
        self.assertIsNone(tree.by_label("unused", first.name.span))
        child = syntax.declaration(parent.body[0])
        with self.assertRaisesRegex(DuplicateDeclaration, "duplicate node label") as caught:
            tree.add(child, parent=ancestor)
        self.assertEqual(caught.exception.span, child.label.span)
        self.assertEqual(caught.exception.first_span, first.label.span)
        self.assertEqual(list(tree.children(ancestor)), [])
        selected = tree.add(other)
        self.assertIs(tree.by_label("name", first.name.span), selected)

    def test_existing_node_cap_is_global_and_checked_before_index_growth(self):
        forms, _, syntax, tree = index(
            "(feature-group root " + " ".join(f"(feature-group n{i})" for i in range(4094))
            + ")\n(feature last :compatible s)\n(feature-group extra :label extra)\n(deffeature s)"
        )
        root, last, extra = map(syntax.declaration, forms[:3])
        selected = tree.add(root)
        for child in root.body:
            tree.add(syntax.declaration(child), parent=selected)
        tree.add(last)
        with self.assertRaisesRegex(Diagnostic, "existing node limit exceeded") as caught:
            tree.add(extra)
        self.assertEqual(caught.exception.span, extra.name.span)
        self.assertIsNone(tree.by_label("extra", extra.name.span))
        self.assertIsNone(tree.by_path(("extra",), extra.name.span))
        self.assertEqual(sum(1 for _ in tree.preorder()), 4096)

    def test_all_passes_charge_shared_work_storage_and_depth(self):
        source = "(deffeature s (defprop n i32))\n(feature a :compatible s :n 1 :label public)"
        budget = _Budget(EvalLimits())
        forms, _, syntax, tree = index(source, budget=budget)
        decl = syntax.declaration(forms[1])
        for name, error in (("work", "work limit"), ("storage", "storage limit")):
            with self.subTest(name=name):
                original = getattr(budget, name)
                setattr(budget, name, 0)
                with self.assertRaisesRegex(Diagnostic, error) as caught:
                    tree.add(decl)
                self.assertEqual(caught.exception.span, decl.name.span)
                setattr(budget, name, original)
                self.assertEqual(list(tree.preorder()), [])
                self.assertIsNone(tree.by_label("public", decl.name.span))
        tree.add(decl)

        for limits, message in (
            (EvalLimits(work=1), "work limit"),
            (EvalLimits(storage=1), "storage limit"),
            (EvalLimits(depth=2), "expression depth limit"),
        ):
            with self.subTest(limits=limits):
                with self.assertRaisesRegex(Diagnostic, message):
                    index("(when nil (feature-group a :enabled nil))", budget=_Budget(limits))

        # Exercise the hierarchy depth independently of the written syntax depth.
        group_forms, _, group_syntax, limited = index(
            "(feature-group g)", budget=_Budget(EvalLimits(depth=2)))
        group = group_syntax.declaration(group_forms[0])
        root = limited.add(group)
        child = limited.add(group, parent=root)
        with self.assertRaisesRegex(Diagnostic, "node depth limit"):
            limited.add(group, parent=child)
        self.assertEqual(list(limited.preorder()), [root, child])


if __name__ == "__main__":
    unittest.main()
