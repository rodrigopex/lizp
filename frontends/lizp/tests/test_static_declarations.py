"""Static declaration sequences and contextual schema inclusion."""

import json
from pathlib import Path
import tempfile
import unittest

from frontends.lizp.reader import Diagnostic
from frontends.lizp.tests.static_core import read_core as read
from frontends.lizp.static_compose import compose
from frontends.lizp.static_eval import EvalLimits, evaluate_file
from frontends.lizp.static_kconfig import substitute_kconfig
from frontends.lizp.static_schema import DuplicateDeclaration


FIXTURES = Path(__file__).resolve().parents[3] / "spec" / "fixtures"


class DeclarationTests(unittest.TestCase):
    def test_grouped_and_direct_headers_match_cp0_for_both_log_states(self):
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "snapshot.json"
            for log in (False, True):
                with self.subTest(log=log):
                    snapshot.write_text(json.dumps({"version": 1, "symbols": {
                        "BOARD": {"type": "string", "state": "resolved", "value": "qemu_cortex_m3"},
                        "LOG": {"type": "bool", "state": "resolved", "value": log},
                    }}))
                    direct = compose([FIXTURES / "lizp-prelude-direct.lizp"], kconfig=snapshot)
                    grouped = compose([FIXTURES / "lizp-prelude-grouped.lizp"], kconfig=snapshot)
                    self.assertEqual(grouped.analyze(), direct.analyze())

    def test_capture_order_forward_include_and_node_ancestry(self):
        source = """\
(progn
  (defvar n 1)
  (feature-group parent :enabled t
    (progn
      (defvar local (+ n 10))
      (progn)
      (setf local (+ local 1))
      (feature item :compatible child :enabled t :label item :include local
        (progn (defconst value (progn 0 (+ include local))))))
    (if nil (progn (feature-group absent))))
  (deffeature child :INCLUDE base
    (progn (defconst fixed n)))
  (setf n 5)
  (progn (deffeature base
    (progn (defprop include i32 :default 0)
           (defvar captured n)
           (setf captured (+ captured 1))
           (defconst total (+ include captured)))))
  (assert (= feat.item.value 24))
  (assert (= feat.item.fixed 1))
  (assert (= feat.item.total 18)))
"""
        result = evaluate_file(read(source))
        self.assertEqual([node.name.name for node in result.nodes], ["parent", "item"])
        self.assertEqual([node.parent for node in result.nodes], [None, 0])
        self.assertEqual(result.nodes[1].compatible.name, "child")
        self.assertEqual(result.nodes[1].properties["include"].cell.value, 12)
        scalar = evaluate_file(read("(progn (defvar n 1) (setf n (+ n 1)) (progn (defconst x n)))"))
        self.assertEqual(scalar.exports[0].cell.value, 2)

    def test_duplicate_inclusion_reports_written_keyword_spans(self):
        for first, second in ((":include", ":INCLUDE"), (":INCLUDE", ":include")):
            with self.subTest(first=first, second=second):
                text = f"(deffeature base)\n(progn (deffeature child {first} base\n {second} kconfig.NotRead))"
                forms = substitute_kconfig(read(text)).forms
                with self.assertRaisesRegex(DuplicateDeclaration, "duplicate schema inclusion option") as caught:
                    evaluate_file(forms)
                error = caught.exception
                self.assertEqual(text[error.span.start:error.span.end], second)
                self.assertEqual(text[error.first_span.start:error.first_span.end], first)

    def test_header_without_a_parent_does_not_read_kconfig(self):
        for first, second in ((":include", ":extends"), (":include", ":include")):
            with self.subTest(first=first, second=second):
                text = f"(progn (deffeature s {first} {second} kconfig.NotRead))"
                prepared = substitute_kconfig(read(text))
                self.assertEqual(prepared.references, ())
                with self.assertRaisesRegex(Diagnostic, f"missing literal parent name after {first}") as caught:
                    evaluate_file(prepared.forms)
                span = caught.exception.span
                self.assertEqual(text[span.start:span.end], first)

    def test_cycle_and_duplicate_keep_cross_file_spans(self):
        first = "(progn (deffeature Name :include other))"
        cycle = "(progn\n (deffeature other :include NAME))"
        duplicate = "(progn\n (progn (deffeature NAME :include other)))"
        with self.assertRaisesRegex(Diagnostic, "name -> other -> name") as caught:
            evaluate_file((*read(first, "first.lizp"), *read(cycle, "second.lizp")))
        span = caught.exception.span
        self.assertEqual((span.source, span.line, cycle[span.start:span.end]), ("second.lizp", 2, "NAME"))
        with self.assertRaises(DuplicateDeclaration) as caught:
            evaluate_file((*read(first, "first.lizp"), *read(duplicate, "second.lizp")))
        error = caught.exception
        self.assertEqual((error.first_span.source, error.first_span.line), ("first.lizp", 1))
        self.assertEqual((error.span.source, error.span.line), ("second.lizp", 2))

    def test_controls_and_operands_are_not_declaration_sequences(self):
        for text, message, spot in (
            ("(if t 1 (progn (deffeature hidden)))", "unsupported static form", "deffeature"),
            ("(deffeature s (when nil (progn (defprop p u32))))", "direct schema member", "defprop"),
            ("(feature-group g (let ((n 1)) (progn (defconst hidden n))))", "must be a direct", "defconst"),
            ("(dotimes (i 0) (progn (defvar hidden i)))", "unsupported static form", "defvar"),
            ("(defconst x (progn (defvar hidden 1) 2))", "unsupported static form", "defvar"),
            ("(deffeature s (progn :include base))", "immediately follow", ":include"),
            ("(deffeature s :include)", "missing literal parent name", ":include"),
            ("(deffeature s :include (base))", "literal simple or qualified schema name", "(base)"),
            ("(feature-group g (progn :include 1))", "options must precede the body", ":include"),
            ("(deffeature s (defprop label i32))", "reserved public member", "label"),
        ):
            with self.subTest(text=text):
                with self.assertRaisesRegex(Diagnostic, message) as caught:
                    evaluate_file(read(text))
                span = caught.exception.span
                self.assertEqual(text[span.start:span.end], spot)
        with self.assertRaisesRegex(Diagnostic, "configuration unavailable for UNKNOWN"):
            substitute_kconfig(read("(progn (if nil (progn kconfig.UNKNOWN) 1))"))

    def test_retired_keyword_is_an_ordinary_property_name(self):
        result = evaluate_file(read(
            "(deffeature schema (defprop extends i32))\n"
            "(feature node :compatible schema :extends 4)"
        ))
        self.assertEqual(result.nodes[0].properties["extends"].cell.value, 4)

    def test_group_traversal_is_bounded_even_if_nothing_survives(self):
        evaluate_file(read("(progn (progn (progn)))"), limits=EvalLimits(depth=3))
        with self.assertRaisesRegex(Diagnostic, "depth limit"):
            evaluate_file(read("(progn (progn (progn)))"), limits=EvalLimits(depth=2))
        with self.assertRaisesRegex(Diagnostic, "work limit"):
            evaluate_file(read("(progn (progn) (progn) (progn))"), limits=EvalLimits(work=7))

    def test_written_depth_survives_splicing(self):
        for text, depth, highlighted in (
            ("(progn (not t))", 2, "t"),
            ("(progn (defconst n (not t)))", 3, "t"),
            ("(deffeature s (progn (assert t)))", 3, "assert"),
            ("(feature-group g (progn (assert t)))", 3, "assert"),
            ("(progn (deffeature s (progn (assert t))))", 4, "assert"),
            ("(progn (feature-group g (progn (assert t))))", 4, "assert"),
        ):
            with self.subTest(text=text):
                with self.assertRaisesRegex(Diagnostic, "depth limit") as caught:
                    evaluate_file(read(text), limits=EvalLimits(depth=depth))
                span = caught.exception.span
                self.assertEqual(text[span.start:span.end], highlighted)
                evaluate_file(read(text), limits=EvalLimits(depth=depth + 1))
        evaluate_file(read("(progn " * 128 + ")" * 128))
        with self.assertRaisesRegex(Diagnostic, "depth limit"):
            evaluate_file(read("(progn " + "(not " * 127 + "t" + ")" * 128))

    def test_node_body_depth_includes_enclosing_controls(self):
        for control in ("when t", "let ()", "dotimes (i 0)"):
            for body, depth in (("(assert t)", 4), ("(progn (assert t))", 5)):
                text = f"({control} (feature-group g {body}))"
                with self.subTest(text=text):
                    with self.assertRaisesRegex(Diagnostic, "depth limit") as caught:
                        evaluate_file(read(text), limits=EvalLimits(depth=depth))
                    span = caught.exception.span
                    self.assertEqual(text[span.start:span.end], "t")
                    evaluate_file(read(text), limits=EvalLimits(depth=depth + 1))
        deep = "(when t " * 63 + "(feature-group g (assert t))" + ")" * 63
        with self.assertRaisesRegex(Diagnostic, "depth limit"):
            evaluate_file(read(deep))

    def test_empty_groups_keep_graph_and_node_depth_boundaries(self):
        for text, depth, highlighted in (
            ("(when t (when t (feature-group g (progn))))", 5, "(progn)"),
            ("(when t (when t (feature-group g (progn (progn)))))", 6, "(progn)"),
            ("(progn (progn)) (feature-group g)", 2, "progn"),
            ("(feature-group g) (progn (progn))", 2, "progn"),
        ):
            with self.subTest(text=text):
                with self.assertRaisesRegex(Diagnostic, "depth limit") as caught:
                    evaluate_file(read(text), limits=EvalLimits(depth=depth))
                span = caught.exception.span
                self.assertEqual(text[span.start:span.end], highlighted)
                evaluate_file(read(text), limits=EvalLimits(depth=depth + 1))

        for controls in (62, 63):
            text = "(when t " * controls + "(feature-group g (progn (progn)))" + ")" * controls
            if controls == 62:
                evaluate_file(read(text))
            else:
                with self.assertRaisesRegex(Diagnostic, "1:529: static expression depth limit"):
                    evaluate_file(read(text))
        for groups in (127, 128):
            text = "(progn " * groups + ")" * groups
            evaluate_file(read(text))  # scalar route does not check the list head
            text += "(feature-group g)"
            if groups == 127:
                evaluate_file(read(text))
            else:
                with self.assertRaisesRegex(Diagnostic, "1:891: static expression depth limit"):
                    evaluate_file(read(text))
