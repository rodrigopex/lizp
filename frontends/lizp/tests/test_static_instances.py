import unittest
from unittest.mock import patch

from frontends.lizp.reader import Diagnostic
from frontends.lizp.tests.static_core import read_core as read
from frontends.lizp.scalar import Cell, Scalar
from frontends.lizp.static_eval import EvalLimits, evaluate_constants, evaluate_file


SOURCE = "instances.lizp"
QUEUE = """\
(deffeature messaging.queue
  (defprop capacity u32 :required t :min 1)
  (defprop item-size u32 :required t :min 1)
  (defprop double-buffer bool :default nil)
  (defprop watermark u32)
  (defvar size (* capacity item-size) :type u32)
  (when double-buffer (setf size (* size 2)))
  (defconst storage-size size :type u32))
"""


def evaluate(source, **kwargs):
    return evaluate_file(iter(read(source, SOURCE)), **kwargs)


class InstanceTests(unittest.TestCase):
    def assert_diagnostic(self, source, message, at=None, *, occurrence=0, **kwargs):
        with self.assertRaisesRegex(Diagnostic, message) as caught:
            evaluate(source, **kwargs)
        span = caught.exception.span
        self.assertEqual(span.source, SOURCE)
        if at is not None:
            start = -1
            for _ in range(occurrence + 1):
                start = source.index(at, start + 1)
            self.assertEqual((span.start, span.end), (start, start + len(at)))
        return caught.exception

    def test_queue_host_results_are_typed_and_preserve_identity_and_presence(self):
        source = QUEUE + """\
(feature events :compatible messaging.queue :label events :enabled t
  :capacity 16 :item-size 32 :double-buffer t)
(feature commands :compatible messaging.queue :label commands :enabled t
  :capacity 8 :item-size 16)
(feature-group diagnostics
  (feature debug :compatible messaging.queue :label debug :enabled t
    :capacity 1 :item-size 4))
(feature spare :compatible messaging.queue :label spare :capacity 2
  (defconst slot-count capacity :type u32)
  (defconst present-nil nil)
  (feature-group child :enabled t))
(when nil (feature trace :compatible messaging.queue :label trace :enabled t))
(defconst application-memory
  (+ feat.events.storage-size feat.commands.storage-size) :type u32)
(assert (= application-memory 1152))
"""
        result = evaluate(source)
        self.assertEqual(result, evaluate(source))
        self.assertEqual([(x.name, x.cell) for x in result.exports],
                         [("application-memory", Cell(Scalar.U32, 1152))])
        events, commands, diagnostics, debug, spare, child = result.nodes
        self.assertEqual([(x.name.name, x.parent, x.own_enabled, x.enabled, x.complete)
                          for x in result.nodes],
                         [("events", None, True, True, True),
                          ("commands", None, True, True, True),
                          ("diagnostics", None, False, False, True),
                          ("debug", 2, True, False, True),
                          ("spare", None, False, False, False),
                          ("child", 4, True, False, True)])
        for node, size in ((events, 1024), (commands, 128), (debug, 4), (spare, None)):
            self.assertEqual(node.compatible.name, "messaging.queue")
            self.assertEqual(node.label.name, node.name.name)
            self.assertEqual(list(node.properties), ["capacity", "item-size", "double-buffer", "watermark"])
            self.assertEqual(node.properties["watermark"].type, Scalar.U32)
            self.assertIsNone(node.properties["watermark"].cell)
            self.assertEqual(node.constants["storage-size"].cell,
                             None if size is None else Cell(Scalar.U32, size))
            self.assertNotIn("size", node.constants)
        self.assertIsNone(spare.properties["item-size"].cell)
        self.assertEqual(spare.properties["double-buffer"].cell, Cell(Scalar.BOOL, 0))
        self.assertEqual(spare.constants["slot-count"].cell, Cell(Scalar.U32, 2))
        self.assertEqual(spare.constants["present-nil"].cell, Cell(Scalar.BOOL, 0))
        self.assertIsNone(diagnostics.label)
        self.assertEqual(child.constants, {})
        with self.assertRaises(TypeError):
            events.constants["invented"] = events.constants["storage-size"]

    def test_forward_schema_captures_and_source_order_inside_controls(self):
        result = evaluate("""\
(defvar stamp 1)
(feature a :compatible sample :input stamp
  (defconst site-stamp stamp)
  (defvar local output)
  (let ((feature-group local) (let (setf local (+ local 1))))
    (dotimes (when 3)
      (if (= when 1)
          (feature-group child :enabled (= feature-group 3)
            (defconst captured (+ local when))
            (defconst snapshot let)
            (let ((local 0)) (setf local 99)))
          (setf local (+ local 1)))))
  (defconst final local))
(setf stamp 2)
(deffeature sample
  (defprop input i32 :default stamp)
  (defvar state (+ stamp input))
  (defconst output state)
  (setf state 99))
(setf stamp 4)
(feature b :compatible sample (defconst site-stamp stamp))
(assert (= stamp 4))
""")
        a, child, b = result.nodes
        self.assertEqual(child.name.name, "child")
        self.assertEqual((child.parent, child.loop_indices, child.own_enabled, child.enabled),
                         (0, (1,), True, False))
        self.assertEqual({k: v.cell.value for k, v in a.constants.items()},
                         {"output": 3, "site-stamp": 1, "final": 6})
        self.assertEqual({k: v.cell.value for k, v in child.constants.items()},
                         {"captured": 6, "snapshot": 4})
        self.assertEqual({k: v.cell.value for k, v in b.constants.items()},
                         {"output": 4, "site-stamp": 4})

    def test_inheritance_uses_final_inputs_and_keeps_level_private_state_isolated(self):
        result = evaluate("""\
(defvar mark 2)
(deffeature leaf :include mid (defprop slots u32 :default 8 :min 3)
  (defvar private 7) (defconst tail (+ middle (u32 private))))
(setf mark 3)
(deffeature base (defprop slots u32 :default 16 :max 64)
  (defprop copy u32 :default slots)
  (defvar private slots)
  (setf private (+ private (u32 mark)))
  (defconst base-first private))
(setf mark 4)
(deffeature mid :include base (defprop slots u32 :max 32)
  (defprop dimension u32 :default (+ base-first (u32 mark)))
  (defconst middle (+ copy dimension)))
(setf mark 100)
(feature first :compatible leaf :enabled t)
(feature second :compatible mid :slots 2)
(feature third :compatible base)
""")
        a, b, c = result.nodes
        self.assertEqual([x.properties["slots"].cell.value for x in result.nodes], [8, 2, 16])
        self.assertEqual([x.constants["base-first"].cell.value for x in result.nodes], [11, 5, 19])
        self.assertEqual([x.constants["middle"].cell.value for x in (a, b)], [23, 11])
        self.assertEqual(a.constants["tail"].cell.value, 30)
        self.assertNotIn("dimension", c.properties)

    def test_each_instance_only_demands_its_own_surviving_default(self):
        definitions = """\
(deffeature base (defprop count i32 :default (/ 1 0) :max 5))
(deffeature first :include base (defprop count i32 :default 2))
(deffeature second :include base (defprop count i32 :max 4))
"""
        valid = definitions + """\
(feature one :compatible first)
(feature two :compatible second :count 4)
(feature three :compatible base :count 5)
"""
        self.assertEqual([n.properties["count"].cell.value for n in evaluate(valid).nodes], [2, 4, 5])
        self.assert_diagnostic(valid.replace(":count 4", ":count 5"), "violates :max")
        error = self.assert_diagnostic(valid.replace(":count 4", ""), "division by zero", "0")
        self.assertIn("feature two", error.message)
        self.assert_diagnostic(valid + "(deffeature unused :include base)", "division by zero")
        self.assert_diagnostic(valid + "(deffeature unused (defprop count i32 :default (/ 1 0)))",
                               "division by zero", "0", occurrence=1)
        self.assert_diagnostic(valid.replace("(/ 1 0)", "(if t 1 nil)"),
                               "type mismatch", "nil")

    def test_unused_descendant_validates_unchanged_inherited_default(self):
        source = """\
(deffeature base (defprop p i32 :default 1 :min 2))
(feature f :compatible base :p 4)
"""
        self.assertEqual(evaluate(source).nodes[0].properties["p"].cell.value, 4)
        for refinement in ("", "(defprop p i32)"):
            with self.subTest(refinement=refinement):
                self.assert_diagnostic(source + f"(deffeature spare :include base {refinement})",
                                       "default for property p violates :min",
                                       "2" if refinement else "1", occurrence=bool(refinement))
        self.assertEqual(evaluate(source + "(deffeature unused :include base "
                                         "(defprop p i32 :required t))").nodes[0]
                         .properties["p"].cell.value, 4)

    def test_selected_value_reads_and_versions_resolve_without_body_replay(self):
        source = """\
(deffeature schema
  (defvar version hint)
  (progn (setf version 4) (assert (= hint 4)))
  (defconst result (if t hint (i32 u32.max)))
  (defprop hint i32 :default version :min hint :max result)
  (defvar choice 0)
  (and t (progn (setf choice 1) t) (progn (setf choice 2) nil)
       (progn (setf choice hint) nil))
  (defprop picked i32 :default choice)
  (defvar selected 0)
  (or nil (progn (setf selected 3) t) (progn (setf selected resolved) nil))
  (defprop resolved i32 :default selected)
  (defvar count 0)
  (dotimes (i 3) (setf count (+ count i)))
  (defprop from-loop i32 :default count)
  (defconst once (i32 u32.max)))
(feature instance :compatible schema (defconst value result))
"""
        result = evaluate(source)
        node, = result.nodes
        self.assertEqual([x.cell.value for x in node.properties.values()], [4, 2, 3, 3])
        self.assertEqual(node.constants["value"].cell.value, 4)
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("lossy explicit cast", result.warnings[0].message)
        self.assert_diagnostic(source.replace("(progn (setf choice 2) nil)",
                                              "(progn (setf choice 2) t)")
                               .replace("(setf choice hint)", "(setf choice picked)"),
                               "local static value cycle: picked")

    def test_local_cycles_use_selected_reads_and_point_at_the_closing_use(self):
        source = """\
(deffeature demo
  (defprop a i32 :default (if skip 7 b))
  (defprop b i32 :default a)
  (defprop skip bool :default nil))
(feature x :compatible demo)
"""
        error = self.assert_diagnostic(source, "local static value cycle: a .* -> b .* -> a", "a",
                                       occurrence=4)
        self.assertIn("feature x", error.message)
        self.assertEqual(evaluate(source.replace(":compatible demo", ":compatible demo :skip t"))
                         .nodes[0].properties["b"].cell, Cell(Scalar.I32, 7))
        self.assertEqual(evaluate(source.replace(":compatible demo", ":compatible demo :a 9"))
                         .nodes[0].properties["b"].cell, Cell(Scalar.I32, 9))

    def test_local_cycle_names_writes_and_selected_versions(self):
        for write in ("(setf x p)", "(when (= p 0) (setf x 1))",
                      "(and (= p 0) (= (setf x 1) 1))"):
            with self.subTest(write=write):
                source = ("(deffeature s (defvar x 0)\n"
                          f"  {write}\n  (defprop p i32 :default x))\n(feature f :compatible s)")
                error = self.assert_diagnostic(source, r"local static value cycle: p .* -> x .* -> p",
                                               "p", occurrence=0)
                self.assertIn(f"x ({SOURCE}:2:3)", error.message)

    def test_schema_warnings_keep_cast_location_and_occurrence(self):
        source = """\
(deffeature s (defprop x i32) (defconst output (u32 x)))
(feature safe :compatible s :x 0)
(dotimes (i 1) (feature bad :compatible s :x -1))
(feature worse :compatible s :x -2)
"""
        bad, worse = evaluate(source).warnings
        self.assertEqual(bad.span, worse.span)
        self.assertEqual((bad.span.start, bad.span.end),
                         (source.index("(u32 x)"), source.index("(u32 x)") + len("(u32 x)")))
        self.assertIn(f"schema s, feature bad at {SOURCE}:3:", bad.message)
        self.assertIn("loop indices (0,)", bad.message)
        self.assertIn(f"schema s, feature worse at {SOURCE}:4:", worse.message)

    def test_effective_enablement_and_disabled_validation_matrix(self):
        defs = """\
(deffeature base (defprop missing i32 :required t)
  (defconst base-value (/ missing 1)) (assert (> missing 0)))
(deffeature child :include base (defprop n i32 :default 2 :min 1)
  (defconst schema-value (+ n base-value)))
"""
        variant = "(feature-group parent {group}(feature inside :compatible child {node}{body}))"
        for group in ("", ":enabled nil ", ":enabled t "):
            for node in ("", ":enabled nil ", ":enabled t "):
                enabled = group == node == ":enabled t "
                for complete in (False, True):
                    with self.subTest(group=group, node=node, complete=complete):
                        assignment = ":missing 3 " if complete else ""
                        source = defs + variant.format(group=group, node=node + assignment,
                                                       body="(defconst kept n) (feature-group child)")
                        if enabled and not complete:
                            self.assert_diagnostic(source, "missing required property: missing")
                            continue
                        _, inst, child = evaluate(source).nodes
                        self.assertEqual((inst.enabled, inst.complete), (enabled, complete))
                        self.assertFalse(child.enabled)
                        self.assertEqual(inst.constants["kept"].cell.value, 2)
                        self.assertEqual(inst.constants["base-value"].cell,
                                         Cell(Scalar.I32, 3) if complete else None)
                        self.assertEqual(inst.constants["schema-value"].cell,
                                         Cell(Scalar.I32, 5) if complete else None)
        for options, body, message in (
            (":enabled (= (/ 1 0) 0) ", "", "division by zero"),
            (":missing (/ 1 0) ", "", "division by zero"),
            (":missing 0 ", "", "static assertion failed"),
            (":n 0 ", "", "violates :min"),
            ("", "(defconst seen schema-value)", "unavailable schema constant: schema-value"),
            ("", "(defconst seen missing)", "absent property: missing"),
            ("", "(assert nil)", "static assertion failed"),
        ):
            with self.subTest(options=options, body=body):
                self.assert_diagnostic(defs + variant.format(group="", node=options, body=body), message)
        self.assert_diagnostic(defs.replace(":min 1", ":min missing") + "(feature x :compatible child)",
                               "absent property: missing")
        self.assert_diagnostic(defs.replace(":default 2", ":default base-value") +
                               "(feature x :compatible child)", "unavailable schema constant: base-value")

    def test_bound_refinements_use_own_lexical_sites_and_validate_absent_properties(self):
        source = """\
(deffeature base (defprop minimum i32 :default 3)
  (defprop available i32 :min minimum :max 8))
(deffeature refined :include base (defprop limit i32 :default 4)
  (defprop available i32 :min limit))
(feature x :compatible refined)
"""
        self.assertIsNone(evaluate(source).nodes[0].properties["available"].cell)
        self.assert_diagnostic(source.replace(":compatible refined", ":compatible refined :limit 2"),
                               "cannot weaken inherited :min", "limit", occurrence=1)
        self.assert_diagnostic(source.replace(":compatible refined", ":compatible refined :limit 9"),
                               "empty bounds", "limit", occurrence=1)
        self.assert_diagnostic(source.replace(":compatible refined", ":compatible refined :available 0"),
                               "violates :min", "0")

    def test_unselected_sites_check_names_types_purity_and_member_conflicts(self):
        defs = "(deffeature s (defprop p i32 :required t) (defvar private p) (defconst c private))\n"
        cases = (
            ("(feature x :compatible s :bad 1)", "unknown property"),
            ("(feature x :compatible s :p t)", "type mismatch"),
            ("(feature x :compatible s :p (if t 1 (setf x 2)))", "setf is not allowed in a pure"),
            ("(feature x :compatible s :enabled p)", "unknown static name: p"),
            ("(feature x :compatible s (defconst y private))", "unknown static name: private"),
            ("(feature x :compatible s (defconst p 0))", "duplicate static binding: p"),
            ("(feature x :compatible s (defvar c 0))", "duplicate static binding: c"),
            ("(feature x :compatible s (defconst private 0))", "duplicate node member: private"),
            ("(feature-group x (defconst status 1))", "reserved public member name"),
            ("(feature-group x (defvar own 1) (feature-group y (setf own 2)))",
             "read-only assignment target: own"),
            ("(feature-group x (assert (= feat.future 1)))", "unsupported static reference"),
            ("(feature-group x (defconst x (if t 1 feat.future.path.x)))", "unsupported static reference"),
            ("(when (progn (assert t) t) (feature-group x))", "assert is not allowed in a pure"),
            ("(if (if t t (setf g nil)) (feature-group x) (feature-group y))",
             "setf is not allowed in a pure"),
        )
        for form, message in cases:
            with self.subTest(form=form):
                self.assert_diagnostic(defs + "(dotimes (i 0) " + form + ")", message)
        self.assertEqual(evaluate(defs + "(when nil (feature x :compatible s :enabled t "
                                       ":p (/ 1 0) (assert nil)))").nodes, ())
        for text in ("(feature-group x)", "(defconst x (if t 1 (feature-group x)))"):
            with self.assertRaises(Diagnostic):
                evaluate_constants(read(text, SOURCE))

    def test_resource_limits_are_shared_and_local_demand_has_a_bounded_stack(self):
        source = """\
(deffeature s (defprop p i32 :default 1) (defconst c p))
(feature-group container
  (feature a :compatible s)
  (feature b :compatible s)
  (feature c :compatible s))
"""
        for kind in ("work", "storage"):
            with self.subTest(kind=kind):
                # Measure the boundary for the same schema with one vs three uses.
                low, high = 0, 1000
                smaller = source.replace("  (feature a :compatible s)\n  (feature b :compatible s)\n", "")
                while low < high:
                    middle = (low + high) // 2
                    try:
                        evaluate(smaller, limits=EvalLimits(**{kind: middle}))
                    except Diagnostic:
                        low = middle + 1
                    else:
                        high = middle
                self.assertEqual(len(evaluate(smaller, limits=EvalLimits(**{kind: low})).nodes), 2)
                self.assert_diagnostic(source, f"static evaluation {kind} limit exceeded",
                                       limits=EvalLimits(**{kind: low}))
        with patch("frontends.lizp.static_nodes._MAX_NODES", 2):
            self.assert_diagnostic(source, "existing node limit exceeded")
        chain = "(deffeature s (defprop p0 i32 :default 1)\n" + "\n".join(
            f"(defprop p{i} i32 :default p{i-1})" for i in reversed(range(1, 40)))
        self.assert_diagnostic(chain + ")\n(feature x :compatible s)",
                               "value demand depth limit exceeded", limits=EvalLimits(depth=16))

    def test_selected_duplicates_report_actual_loop_visits(self):
        self.assert_diagnostic("(dotimes (i 2) (feature-group one))",
                               r"duplicate sibling node name: one .*loop indices \(1,\).*first.*\(0,\)",
                               "one")
        self.assert_diagnostic("(feature-group a (feature-group b :label hit))\n"
                               "(feature-group c :label HIT)", "duplicate node label", "hit")
