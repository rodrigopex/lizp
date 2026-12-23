import unittest

from frontends.lizp.reader import Diagnostic
from frontends.lizp.tests.static_core import read_core as read
from frontends.lizp.scalar import Cell, Scalar
from frontends.lizp.static_eval import EvalLimits, evaluate_file


SOURCE = "dependencies.lizp"


def evaluate(source, **options):
    return evaluate_file(read(source, SOURCE), **options)


def exports(result):
    return {item.name: item.cell for item in result.exports}


class StaticDependencyTests(unittest.TestCase):
    def error(self, source, message, closing=None, **options):
        with self.assertRaisesRegex(Diagnostic, message) as caught:
            evaluate(source, **options)
        span = caught.exception.span
        self.assertEqual(span.source, SOURCE)
        if closing is not None:
            self.assertEqual(source[span.start:span.end], closing)
        return caught.exception

    def test_inherited_inputs_use_final_values_in_all_levels(self):
        source = """\
(deffeature small :include medium (defprop capacity u32 :default 8))
(deffeature medium :include base
  (defprop capacity u32 :max 32)
  (defconst bytes (* slots 4)))
(deffeature base
  (defprop capacity u32 :default 16 :max 64)
  (defconst slots capacity))
(feature queue :compatible small :label q :enabled t)
(assert (= feat.q.bytes 32))
"""
        node, = evaluate(source).nodes
        self.assertEqual(node.compatible.name, "small")
        self.assertEqual(node.constants["slots"].cell, Cell(Scalar.U32, 8))
        self.assertEqual(node.constants["bytes"].cell, Cell(Scalar.U32, 32))
        self.error(source.replace(":enabled t", ":capacity 33 :enabled t").replace("bytes 32", "bytes 132"),
                   "violates :max", "33")

    def test_forward_assignment_and_template_capture_at_different_sites(self):
        source = """\
(defvar stamp 1)
(feature a :compatible demo :label a :value feat.b.size
  (defconst captured stamp)
  (defconst seen size))
(setf stamp 2)
(deffeature demo
  (defprop value i32 :default 0)
  (defvar n (+ stamp value))
  (setf n (+ n 1))
  (defconst size n))
(setf stamp 4)
(feature b :compatible demo :label b)
"""
        result = evaluate(source)
        self.assertEqual(result, evaluate(source))
        a, b = result.nodes
        self.assertEqual(a.properties["value"].cell, Cell(Scalar.I32, 3))
        self.assertEqual({name: member.cell.value for name, member in a.constants.items()},
                         {"size": 6, "captured": 1, "seen": 6})
        self.assertEqual(b.constants["size"].cell, Cell(Scalar.I32, 3))
        self.assertFalse(a.enabled or b.enabled)

    def test_incomplete_feature_keeps_properties_and_instance_constants(self):
        source = """\
(deffeature queue
  (defprop count i32 :required t :min 1)
  (defprop stride i32 :default 2)
  (assert (> count 0))
  (defconst size (* count stride)))
(feature-group parked
  (feature spare :compatible queue :label spare :enabled t
    (defconst saved-stride stride)
    (feature-group child :label child :enabled t)))
(feature full :compatible queue :label full :count 3)
(defconst total (+ feat.spare.saved-stride feat.full.size))
"""
        result = evaluate(source)
        self.assertEqual(exports(result)["total"], Cell(Scalar.I32, 8))
        parked, spare, child, full = result.nodes
        self.assertFalse(any(node.enabled for node in result.nodes))
        self.assertEqual((spare.parent, child.parent), (0, 1))
        self.assertFalse(spare.complete)
        self.assertIsNone(spare.properties["count"].cell)
        self.assertIsNone(spare.constants["size"].cell)
        self.assertEqual(full.constants["size"].cell, Cell(Scalar.I32, 6))
        self.error(source + "(defconst bad feat.spare.count)", "absent property", "feat.spare.count")
        self.error(source + "(defconst bad feat.spare.size)", "unavailable schema constant",
                   "feat.spare.size")
        self.error(source.replace("(feature-group parked", "(feature-group parked :enabled t"),
                   "missing required property: count")
        self.error(source.replace(":label spare", ":label spare :count (/ 1 0)"), "division by zero", "0")

    def test_selected_edges_distinguish_cycle_missing_label_and_dormant_reference(self):
        source = """\
(feature-group a :label a :enabled nil
  (defconst n (if nil feat.b.n 7)))
(feature-group b :label b
  (defconst n feat.a.n))
"""
        self.assertEqual([n.constants["n"].cell.value for n in evaluate(source).nodes], [7, 7])
        cycle = self.error(source.replace("(if nil", "(if t"),
                           r"static value cycle: feat\.a\.n .* -> feat\.b\.n .* -> feat\.a\.n",
                           "feat.a.n")
        self.assertIn(f"{SOURCE}:2:", cycle.message)
        self.error("(when nil " + source[:source.index("(feature-group b")] + ")" +
                   source[source.index("(feature-group b"):], "missing node label: a", "feat.a.n")
        self.assertEqual(exports(evaluate("(defconst n (if t 1 feat.missing.n))"))["n"],
                         Cell(Scalar.I32, 1))

    def test_cycles_through_version_selectors_locate_the_shared_test_read(self):
        for update in ("(when feat.g.v (setf n 1))", "(if feat.g.v (setf n 1) (setf n 2))",
                       "(and feat.g.v (= (setf n 1) 1))"):
            self.error("(defvar n 0)\n" + update +
                       "\n(feature-group g :label g (defconst v (= n 0)))",
                       r"static value cycle: feat\.g\.v .* -> n .* -> feat\.g\.v", "feat.g.v")

    def test_guarded_nonwrites_carry_control_even_under_disabled_ancestor(self):
        source = """\
(defvar gate t)
(when feat.future.flag (setf gate nil))
(feature-group parent :enabled nil (feature-group child :enabled gate))
(feature-group future :label future (defconst flag nil))
"""
        error = self.error(source, r"forbidden dotted dependency in :enabled: gate .*feat\.future\.flag",
                           "gate")
        self.assertIn("feature-group child", error.message)
        existence = source.replace("(feature-group parent :enabled nil (feature-group child :enabled gate))",
                                   "(when gate (feature-group child))")
        self.error(existence, "forbidden dotted dependency in structural guard", "gate")
        for case in (source, existence):
            fixed = case.replace("\n(feature-group parent", "\n(setf gate t)\n(feature-group parent")
            fixed = fixed.replace("\n(when gate", "\n(setf gate t)\n(when gate")
            evaluate(fixed)
            self.error(fixed.replace(":label future", ":label different"), "missing node label: future")
        self.error(source[:source.index("(feature-group parent")] +
                   "(when gate (feature-group future :label future (defconst flag nil)))",
                   "forbidden dotted dependency in structural guard", "gate")

    def test_typed_overwrite_is_not_a_value_dependency_on_the_old_version(self):
        source = """\
(defvar n feat.src.v)
(setf n (+ 2147483647 1))
(feature-group child :enabled (> n 0))
(feature-group src :label src (defconst v 0 :type u32))
"""
        self.assertTrue(evaluate(source).nodes[0].enabled)
        self.error(source.replace(":type u32", ":type i32"), "checked arithmetic overflow for type.i32",
                   "(+ 2147483647 1)")
        self.assertEqual(evaluate(source.replace("v 0", "v n")).nodes[1].constants["v"].cell,
                         Cell(Scalar.U32, 2147483648))
        self.error(source.replace("(+ 2147483647 1)", "4294967296"), "literal out of range")

    def test_joint_operand_types_do_not_disguise_value_cycles_or_anchor_order(self):
        source = """\
(defvar n feat.g.n)
(setf n 1)
(feature-group child :enabled (> n 0))
(feature-group g :label g (defconst n (+ OPERANDS)))
(feature-group h :label h (defconst u 1 :type u32))
"""
        for operands in ("n feat.h.u", "feat.h.u n"):
            result = evaluate(source.replace("OPERANDS", operands))
            self.assertTrue(result.nodes[0].enabled)
            self.assertEqual(result.nodes[1].constants["n"].cell, Cell(Scalar.U32, 2))
        for operands in ("feat.g.n 1", "1 feat.g.n"):
            self.error(f"(feature-group g :label g (defconst n (+ {operands})))",
                       r"static value cycle: feat\.g\.n", "feat.g.n")
        for operands in ("n 1", "1 n"):
            self.error(source.replace("OPERANDS", operands), "cannot establish fixed type")

    def test_conditional_type_waits_for_its_active_test(self):
        source = """\
(defvar n feat.g.x)
(setf n 1)
(feature-group g :label g
  (defconst u 7 :type u32)
  (defconst v 8 :type u32)
  (defconst x EXPR))
"""
        for test in ("(> n 0)", "(< 0 n)"):
            for other in ("feat.g.v", "feat.dormant.v"):
                selected = f"(if {test} feat.g.u {other})"
                for expr, expected in ((selected, 7), (f"(+ n {selected})", 8), (f"(+ {selected} n)", 8)):
                    with self.subTest(expr=expr):
                        result = evaluate(source.replace("EXPR", expr))
                        self.assertEqual(result.nodes[0].constants["x"].cell, Cell(Scalar.U32, expected))

    def test_type_only_root_may_use_an_unvisited_members_type(self):
        source = """\
(defconst first feat.g.final)
(feature-group g :label g
  (defvar n feat.b.origin)
  (setf n 1)
  (defconst final n))
(feature-group b :label b (defconst origin (if (> 1 0) (u32 0) feat.dormant.x)))
"""
        self.assertEqual(exports(evaluate(source))["first"], Cell(Scalar.U32, 1))

    def test_type_only_selection_checks_its_test_and_preserves_actual_value_cycles(self):
        source = """\
(defconst first feat.g.final)
(feature-group g :label g
  (defvar n (if (< OPERAND feat.b.u) feat.missing.x feat.b.u))
  (setf n 1)
  (defconst final n))
(feature-group b :label b (defconst u 1 :type u32))
"""
        for operand, message in (("(- 0 1)", "checked arithmetic overflow for type.u32"),
                                 ("-1", "integer literal out of range for type.u32")):
            self.error(source.replace("OPERAND", operand), message, operand)
        loop = """\
(defconst first feat.g.final)
(feature-group g :label g
  (defvar n (if feat.g.loop feat.g.u feat.g.u))
  (setf n 1)
  (defconst final n)
  (defconst u 2)
  (defconst loop feat.g.loop :type bool))
"""
        self.error(loop, r"static value cycle: feat\.g\.loop .* -> feat\.g\.loop", "feat.g.loop")

    def test_pending_assignment_results_must_match_their_selected_use(self):
        prefix = "(defvar n feat.src.v)\n(defvar b nil)\n(defvar a 0 :type u32)\n"
        suffix = "\n(feature-group src :label src (defconst v 1 :type i32))"
        for use in ("(when (setf n 2) nil)", "(not (setf n 1))", "(and t (setf n 1))",
                    "(or nil (setf n 1))", "(setf b (if t (setf n 2) nil))",
                    "(setf b (if (not nil) (setf n 2) nil))",
                    "(setf a (if t (setf n feat.src.v) u32.min))"):
            with self.subTest(use=use):
                self.error(prefix + use + suffix, "type mismatch")
        for use in ("(when nil (not (setf n 2)))", "(and nil (setf n 1))",
                    "(or t (setf n 1))", "(setf b (if nil (setf n 2) nil))"):
            with self.subTest(use=use):
                evaluate(prefix + use + suffix)

    def test_forward_bounds_defaults_and_assertion_capture_source_versions(self):
        source = """\
(defvar mark 1)
(assert (= mark feat.end.one))
(deffeature base
  (defprop limit i32 :min (+ mark feat.end.one) :max feat.start.limit
    :default (+ feat.end.one 2))
  (defprop skipped i32 :default feat.missing.value))
(setf mark 4)
(deffeature derived :include base
  (defprop limit i32 :max feat.end.three)
  (defprop skipped i32 :default 8)
  (assert (= limit 3)))
(feature start :compatible derived :label start)
(feature-group end :label END (defconst one 1) (defconst three 3))
"""
        start, _ = evaluate(source).nodes
        self.assertEqual([member.cell.value for member in start.properties.values()], [3, 8])
        self.error(source.replace("three 3", "three 4"), "cannot weaken inherited :max")
        self.error(source.replace("mark 1", "mark 0"), "static assertion failed")
        self.error(source.replace("skipped i32 :default 8", "skipped i32"), "missing node label: missing")

    def test_selected_types_context_and_unused_templates(self):
        target = "(feature-group g :label g (defconst u 9 :type u32) (defconst flag nil))"
        source = """\
(deffeature t0 (defprop a bool :default (> 0 feat.uninstantiated.x))
  (defprop b bool :default (or t feat.uninstantiated.x))
  (defconst never-evaluated feat.uninstantiated.x))
(defconst sum (+ 2147483648 (if t feat.g.u feat.unselected.x)))
(defconst flex (+ (if t 2147483648 feat.unselected.x) 1) :type u32)
(defconst done (or t feat.g.u))
"""
        result = evaluate(source + target)
        self.assertEqual(exports(result),
                         {"sum": Cell(Scalar.U32, 2147483657), "flex": Cell(Scalar.U32, 2147483649),
                          "done": Cell(Scalar.BOOL, 1)})
        self.error(source.replace("(or t feat.g.u)", "(or nil feat.g.u)") + target,
                   "type mismatch", "feat.g.u")
        self.error("(defconst n (/ feat.g.flag feat.g.flag))" + target, "type mismatch", "feat.g.flag")
        self.error("(defconst n (if nil (+ feat.g.u 1) nil))" + target, "type mismatch", "nil")
        self.error("(defconst n (if t feat.g.flag 1))" + target, "type mismatch")
        self.error(source + target + "(feature instantiated :compatible t0)", "missing node label")

    def test_contextual_type_does_not_run_a_later_operands_values_early(self):
        for operands in ("1 (if feat.g.n feat.y.a feat.z.b)",
                         "(if feat.g.n feat.y.a feat.z.b) 1"):
            self.error(f"(feature-group g :label g (defconst n 1)) (defconst x (+ {operands}))",
                       "type mismatch: expected type.bool", "feat.g.n")
        self.error("(defconst x (+ (/ 1 0) feat.missing.x))", "division by zero", "0")
        prefix = "(defvar n feat.g.x) (setf n 1) (feature-group g :label g "
        right = "(progn (/ 1 0) feat.missing.v)"
        for operands in (f"n {right}", f"{right} n"):
            self.error(prefix + f"(defconst x (+ {operands})))", "division by zero", "0")
        right = "(if feat.g.y feat.g.u feat.g.v)"
        for operands in (f"n {right}", f"{right} n"):
            self.error(prefix + f"(defconst x (+ {operands}))"
                       "(defconst u 8) (defconst v 7) (defconst y (= feat.g.x 1)))",
                       r"static value cycle: feat\.g\.x .* -> feat\.g\.y .* -> feat\.g\.x", "feat.g.x")

    def test_pending_range_checks_finish_before_control_and_later_roots(self):
        target = " (feature-group g :label g (defconst u 1 :type u32))"
        for operand, message in (("(- 0 1)", "checked arithmetic overflow for type.u32"),
                                 ("-1", "integer literal out of range for type.u32")):
            for pair in (f"{operand} feat.g.u", f"feat.g.u {operand}"):
                self.error(f"(defconst x (if (< {pair}) feat.missing.v 0))" + target,
                           message, operand)
                self.error(f"(defconst x (+ {pair})) (/ 1 0)" + target, message, operand)
        source = """\
(defconst first feat.g.final)
(feature-group g :label g
  (defvar n feat.b.origin)
  (setf n WRITE)
  (defconst final RESULT))
(feature-group b :label b (defconst origin INITIAL))
"""
        self.error(source.replace("WRITE", "2").replace("RESULT", "(if n feat.missing.x 0)")
                   .replace("INITIAL", "1 :type i32"), "expected type.bool", "n")
        self.error(source.replace("WRITE", "nil").replace("RESULT", "(/ n n)").replace("INITIAL", "nil"),
                   "expected type.i32/type.u32", "n")
        self.error(source.replace("WRITE", "nil").replace("RESULT", "(+ n (/ 1 0))")
                   .replace("INITIAL", "nil"), "expected type.i32/type.u32", "n")
        self.error(source.replace("WRITE", "-1").replace("RESULT", "(+ n (/ 1 0))")
                   .replace("INITIAL", "1 :type u32"), "integer literal out of range", "-1")
        flag = " (feature-group g :label g (defconst flag nil))"
        self.error("(defconst x (+ feat.g.flag (/ 1 0)))" + flag, "expected type.i32/type.u32",
                   "feat.g.flag")
        self.error("(defconst x (+ (/ 1 0) feat.g.flag))" + flag, "division by zero", "0")

    def test_contextual_type_lookup_neither_evaluates_templates_nor_relabels_unavailable_members(self):
        for operands in ("(+ 1 1) c", "c (+ 1 1)", "2147483648 c", "c 2147483648"):
            source = f"""\
(deffeature s (defprop required i32 :required t)
  (defconst c feat.missing.x)
  (defprop q bool :default (> {operands})))
"""
            evaluate(source)
            self.error(source + "(feature g :compatible s :label g)",
                       "unavailable schema constant", "c")
        source = """\
(deffeature s (defprop required i32 :required t) (defconst c feat.missing.x))
(feature g :compatible s :label g)
"""
        for operands in ("1 feat.g.c", "feat.g.c 1"):
            self.error(source + f"(defconst n (+ {operands}))", "unavailable schema constant", "feat.g.c")
        self.error(source + "(defconst n (+ (/ 1 0) feat.g.c))", "division by zero", "0")
        self.error(source.replace(":label g)", ":label g (defconst n (+ (/ 1 0) c)))"),
                   "division by zero", "0")
        for literal in ("4294967296", "-2147483649"):
            self.error(f"(when nil (+ {literal} feat.missing.v))", "integer literal out of range", literal)
        for literal in ("4294967295", "-2147483648"):
            evaluate(f"(when nil (+ {literal} feat.missing.v))")
        evaluate("(when nil (u32 4294967296))")
        for pair, culprit in (("(-1 2147483648)", "2147483648"), ("(2147483648 -1)", "-1")):
            nested = "(+ " + pair[1:]
            for operands in (f"{nested} feat.missing.x", f"feat.missing.x {nested}"):
                self.error(f"(when nil (+ {operands}))", "no common type", culprit)
        for peer in ("4294967295", "u32.max"):
            self.error(f"(defvar n feat.g.x) (when nil (+ (setf n -1) {peer})) "
                       "(feature-group g :label g (defconst x 1))", "no common type")
        self.error("(deffeature s (defprop q bool :default (> (/ 1 0) feat.missing.x)))",
                   "division by zero", "0")
        evaluate("(deffeature s (defprop q bool :default (> feat.missing.x (/ 1 0))))")

    def test_private_unknown_and_unlabeled_names_are_distinct(self):
        prefix = """\
(deffeature s (defvar secret 1))
(feature hidden :compatible s)
(feature shared :compatible s :label public (defvar secret2 0))
"""
        for path, reason in (("feat.hidden.secret", "missing node label: hidden"),
                             ("feat.public.secret", "private member"),
                             ("feat.public.secret2", "private member"),
                             ("feat.public.unknown", "unknown public member"),
                             ("feat.public.path.secret", "unsupported static reference"),
                             ("other.public.secret", "unsupported static reference")):
            with self.subTest(path=path):
                self.error(prefix + f"(defconst bad {path})", reason, path)

    def test_mixed_controls_and_child_captures(self):
        source = """\
(defvar n feat.source.seed)
(let ((before n) (after (setf n (+ n 1))))
  (assert (= before 10))
  (assert (= after 11))
  (or feat.source.stop (progn (setf n (+ n 2)) t)
      (progn (setf n feat.missing.edge) nil)))
(if (= (setf n (+ n 1)) 14) (setf n (+ n 1)) (setf n 0))
(defconst final n)
(feature-group source :label source
  (defconst stop nil)
  (defconst seed 10)
  (defvar private n)
  (dotimes (i 3)
    (if (= i 1)
        (feature-group only :label only (defconst saved (+ i private)))
        (setf private (+ private i))))
  (defconst last private))
(defconst child feat.only.saved)
"""
        result = evaluate(source)
        self.assertEqual(exports(result), {"final": Cell(Scalar.I32, 15), "child": Cell(Scalar.I32, 16)})
        self.assertEqual(result.nodes[1].loop_indices, (1,))
        self.assertEqual(result.nodes[0].constants["last"].cell, Cell(Scalar.I32, 17))

    def test_restricted_alias_walks_selected_discarded_and_short_circuit_edges(self):
        source = """\
(defvar gate t)
(and feat.src.flag (progn (setf gate nil) t))
(feature-group src :label src (defconst flag nil))
(feature-group child :enabled gate)
"""
        self.error(source, r"forbidden dotted dependency in :enabled: gate .*feat\.src\.flag", "gate")
        fixed = source.replace("(and feat.src.flag", "(and nil feat.src.flag")
        self.assertTrue(evaluate(fixed).nodes[-1].enabled)
        self.error(source.replace("(defvar gate t)", "(defvar gate (progn feat.src.flag t))"),
                   "forbidden dotted dependency", "gate")
        self.error("""\
(deffeature demo (defprop flag bool :default feat.src.flag) (defconst gate flag))
(feature-group src :label src (defconst flag nil))
(feature n :compatible demo (when gate (feature-group child)))
""", r"forbidden dotted dependency in structural guard: gate .*flag .*feat\.src\.flag", "gate")
        self.error("""\
(let ((alias feat.missing.v))
  (let ((via alias)) (feature-group child :enabled via)))
""", r":enabled: via .* -> alias .* -> feat\.missing\.v", "via")

    def test_checked_warnings_are_once_even_after_restricted_use(self):
        source = """\
(defvar n feat.src.v)
(setf n (u32 -1))
(feature-group child :enabled (> n 0))
(feature-group src :label src (defconst v n :type u32))
(defconst copy feat.src.v)
"""
        result = evaluate(source)
        self.assertTrue(result.nodes[0].enabled)
        self.assertEqual(exports(result)["copy"], Cell(Scalar.U32, 4294967295))
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("lossy explicit cast", result.warnings[0].message)

    def test_long_forward_chain_and_explicit_invocation_limits(self):
        def chain(count):
            return "\n".join(f"(feature-group n{i} :label n{i} (defconst v feat.n{i+1}.v))"
                             for i in range(count)) + (
                                 f"\n(feature-group n{count} :label n{count} (defconst v 9))")

        source = chain(175)
        self.assertEqual(evaluate(source).nodes[0].constants["v"].cell, Cell(Scalar.I32, 9))
        self.error(chain(550), "value demand depth limit exceeded")
        self.error(source, "value demand depth limit exceeded", limits=EvalLimits(demand_depth=80))
        self.error(source, "static evaluation storage limit exceeded", limits=EvalLimits(storage=1000))
        self.error(source, "static evaluation work limit exceeded", limits=EvalLimits(work=1000))
        self.error("(defconst x0 1 :type u32) (defconst z feat.g.x) "
                   "(feature-group g :label g (defconst x 0))",
                   "static evaluation work limit exceeded", limits=EvalLimits(work=6))
        self.error("(defconst x 1 :type u32) feat.g.v 0 0 0 0",
                   "static evaluation work limit exceeded", limits=EvalLimits(work=5))
        prefix = "".join(f"(defconst a{i} 1 :type u32)" for i in range(7))
        self.error(prefix + "(deffeature s (defconst a feat.missing.f))",
                   "static evaluation work limit exceeded", limits=EvalLimits(work=47))
        self.error("(if nil (let ((a feat.g.x)) 0) 0)", "expression depth limit exceeded",
                   limits=EvalLimits(depth=4))

    def test_pending_checks_share_diamonds_while_a_type_test_is_active(self):
        source = """\
(defvar n feat.g.v)
(setf n 1)
(feature-group g :label g (defconst x0 n)
"""
        source += "".join(f"  (defconst x{i} (progn x{i-1} x{i-1}))\n" for i in range(1, 25))
        source += "  (defconst v (if (= x24 1) feat.g.u feat.missing.x)) (defconst u 7 :type u32))"
        result = evaluate(source, limits=EvalLimits(work=3_000))
        self.assertEqual(result.nodes[0].constants["v"].cell, Cell(Scalar.U32, 7))

    def test_template_budget_diagnostic_identifies_the_instance(self):
        source = "(deffeature s (dotimes (i 16) (dotimes (j 16) (dotimes (k 16) (+ 1 1)))))\n"
        source += "".join(f"(feature f{i} :compatible s)\n" for i in range(4))
        self.error(source, r"static evaluation storage limit exceeded \(schema s, feature f3 at")

    def test_binding_rows_named_like_nodes_keep_scalar_only_limits(self):
        for name in ("feature", "feature-group"):
            result = evaluate(f"(defconst value (let (({name} 7)) {name}))",
                              limits=EvalLimits(work=20, storage=8))
            self.assertEqual(exports(result)["value"], Cell(Scalar.I32, 7))
            evaluate(f"(dotimes ({name} 1) (assert (= {name} 0)))", limits=EvalLimits(work=25))
