import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from frontends.lizp.analysis import check, check_static
from frontends.lizp.reader import Diagnostic, Literal, Symbol, read
from frontends.lizp.scalar import Cell, Scalar
from frontends.lizp.static_build import analyze_static, write_static_header
from frontends.lizp.static_compose import COMBINED, HEADER, build, compose, configure_output_dir
from frontends.lizp.static_eval import evaluate_file
from frontends.lizp.tests.static_core import read_core
from frontends.lizp.static_kconfig import (
    MAX_BYTES, MAX_SYMBOLS, KconfigLiteral, load_snapshot, substitute_kconfig,
)
from frontends.lizp.static_values import STRING, StringValue


ROOT = Path(__file__).resolve().parents[3]


def resolved(kind, value):
    return {"type": kind, "state": "resolved", "value": value}


def unavailable(kind, reason):
    return {"type": kind, "state": "unavailable", "reason": reason}


FIXTURE = {
    "DELTA": resolved("int", -2),
    "LOG": resolved("bool", False),
    "MODULE": {"type": "tristate", "state": "unsupported"},
    "SERIAL": resolved("bool", True),
    "SIGNING_KEY": unavailable("string", "redacted"),
    "SPEED": unavailable("int", "inactive"),
    "MASK": resolved("hex", 4294967295),
    "TITLE": resolved("string", '(setf delta 999) "\\\\{}[,] éλ😀'),
    "EMPTY": resolved("string", ""),
    "64BIT": resolved("bool", False),
    "MiXeD": resolved("int", 21),
    "MIXED": resolved("hex", 42),
}


class _Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.snapshot = self.root / "resolved image.json"
        self.source = self.root / "config.lizp"
        self.out = self.root / "generated"
        self.write_snapshot(FIXTURE)

    def write_snapshot(self, symbols, *, board="host/fixture"):
        data = {"version": 1, "symbols": symbols}
        if board is not None:
            data["configuration"] = {"board": board}
        self.snapshot.write_text(json.dumps(data, ensure_ascii=True), encoding="utf-8")

    def input_args(self, source=None, out=None, *, emit="static"):
        return [source or self.source.name, "--emit", emit, "--out-dir", out or self.out.name,
                "--kconfig", self.snapshot.name]

    def run_lizpc(self, args):
        return subprocess.run([sys.executable, "-B", str(ROOT / "tools/lizpc"), *args],
                              cwd=self.root, capture_output=True, text=True, timeout=10)


class SnapshotTests(_Fixture):
    def test_types_and_integer_endpoints(self):
        symbols = {
            **FIXTURE,
            "LOW": resolved("int", -2147483648), "HIGH": resolved("int", 2147483647),
            "ZERO": resolved("hex", 0), "OTHER": {"type": "other", "state": "unsupported"},
            "RANGE": unavailable("hex", "out-of-range"), "BAD_TEXT": unavailable("string", "invalid-string"),
            "A" * 248: resolved("string", "é" * 384),
        }
        self.write_snapshot(symbols, board="😀" * 64)
        model = load_snapshot(self.snapshot)
        self.assertEqual(model.path, self.snapshot)
        self.assertEqual(model.board, "😀" * 64)
        for key, cell in {
            "LOG": Cell(Scalar.BOOL, 0), "SERIAL": Cell(Scalar.BOOL, 1),
            "LOW": Cell(Scalar.I32, -2147483648), "HIGH": Cell(Scalar.I32, 2147483647),
            "ZERO": Cell(Scalar.U32, 0), "MASK": Cell(Scalar.U32, 4294967295),
            "EMPTY": StringValue(""), "TITLE": StringValue(FIXTURE["TITLE"]["value"]),
            "A" * 248: StringValue("é" * 384),
        }.items():
            self.assertEqual(model.symbols[key].value, cell)
            self.assertIs(model.symbols[key].mapped_type, cell.type)
        self.assertNotIn("MISSING", model.symbols)
        self.assertEqual(model.symbols["RANGE"].reason, "out-of-range")
        self.assertIsNone(model.symbols["RANGE"].value)
        self.assertIs(model.symbols["BAD_TEXT"].mapped_type, STRING)
        self.assertIsNone(model.symbols["OTHER"].mapped_type)
        self.assertNotIn(FIXTURE["TITLE"]["value"], repr(model))
        with self.assertRaises(TypeError):
            model.symbols["LOG"] = None

    def test_strict_wire_syntax(self):
        cases = (
            (b'\xef\xbb\xbf{"version":1,"symbols":{}}', "BOM"),
            (b'{"version":1,"symbols":{},"configuration":{"board":"\xff"}}', "invalid UTF-8"),
            (b'{"version":1,"version":1,"symbols":{}}', "duplicate"),
            (b'{"version":1,"symbols":{"SERIAL":{},"\\u0053ERIAL":{}}}',
             "symbols: duplicate JSON object key SERIAL"),
            (b'{"version":1,"symbols":{"PRIVATE_MARKER!":{},"PRIVATE_MARKER!":{}}}',
             "symbols: duplicate JSON object key at member 2"),
            (b'{"version":1,"symbols":{"X":{"type":"bool","type":"bool","state":"resolved"}}}',
             "symbol X: duplicate JSON object key type"),
            (b'{"version":1,"symbols":{"X":{"PRIVATE_MARKER!":0,"PRIVATE_MARKER!":1}}}',
             "symbol X: duplicate JSON object key"),
            (b'{"version":1,"symbols":{},"configuration":{"board":"A","board":"B"}}', "duplicate"),
            (b'{"version":1,"symbols":[]} ', "arrays"),
            (b'{"version":1,"symbols":{"X":{"value":{}}}}', "depth"),
            (b'{"version":1,"symbols":{}} {"private":"PRIVATE_MARKER"}', "line 1, column"),
            (b'{\n"version":1,"symbols":{"X":NaN}}', "non-integer"),
            (b'{"version":1,"symbols":{"USB":{"type":"int","state":"resolved","value":1.0}}}',
             r"symbol USB\.value: non-integer JSON number"),
            (b'{"version":1,"symbols":{"X":1e0}}', "non-integer"),
            (b'{"version":1,"symbols":{"USB":{"type":"int","state":"resolved","value":999999999999}}}',
             r"symbol USB\.value: JSON integer exceeds 11 characters"),
            (b'{"version":1,"symbols":{ /* PRIVATE_MARKER */ }}', "invalid JSON"),
            (b'{"version":true,"symbols":{}}', "version"),
            (b'{"version":2,"symbols":{}}', "version"),
            (b'{"version":1,"symbols":{},"private":"PRIVATE_MARKER"}', "optional configuration"),
            (b'{"version":1,"symbols":{},"configuration":{"board":"\\ud800"}}', "board string"),
            (b'{"version":1,"symbols":{},"configuration":{"board":"\\u0000"}}', "board string"),
            (b'{"version":1,"symbols":{},"configuration":{"board":""}}', "board string"),
        )
        for data, message in cases:
            with self.subTest(data=data):
                self.snapshot.write_bytes(data)
                with self.assertRaisesRegex(Diagnostic, message) as failure:
                    load_snapshot(self.snapshot)
                self.assertIn(str(self.snapshot), str(failure.exception))
                self.assertNotIn("PRIVATE_MARKER", str(failure.exception))

    def test_malformed_records_reject_entire_snapshot(self):
        cases = (
            ("CONFIG_LOG", resolved("bool", False)), ("X.Y", resolved("bool", False)),
            ("", resolved("bool", False)), ("a" * 249, resolved("bool", False)),
            ("λ", resolved("bool", False)), ("\0", resolved("bool", False)),
            ("X", resolved("bool", 1)), ("X", resolved("bool", None)),
            ("X", resolved("int", True)), ("X", resolved("int", -2147483649)),
            ("X", resolved("int", 2147483648)), ("X", resolved("hex", -1)),
            ("X", resolved("hex", 4294967296)), ("X", resolved("hex", "0xff")),
            ("X", resolved("string", "\udfff")), ("X", resolved("string", "\0")),
            ("X", resolved("string", "é" * 385)), ("X", resolved("tristate", True)),
            ("X", resolved("PRIVATE_MARKER", 1)), ("X", resolved({}, 1)),
            ("X", unavailable("bool", "inactive")), ("X", unavailable("string", "out-of-range")),
            ("X", unavailable("int", "invalid-string")), ("X", unavailable("tristate", "redacted")),
            ("X", unavailable("bool", "PRIVATE_MARKER")), ("X", unavailable("hex", {})),
            ("X", {**unavailable("string", "redacted"), "value": "PRIVATE_MARKER"}),
            ("X", {"type": "other", "state": "unsupported", "value": "PRIVATE_MARKER"}),
            ("X", {"type": "bool", "state": "unsupported"}),
        )
        self.source.write_text("(defconst a kconfig.LOG)", encoding="utf-8")
        for key, row in cases:
            with self.subTest(key=key, row=row):
                self.write_snapshot({**FIXTURE, key: row})
                with self.assertRaises(Diagnostic) as failure:
                    analyze_static(self.source, self.out, kconfig=self.snapshot)
                self.assertIn(str(self.snapshot), str(failure.exception))
                self.assertNotIn("PRIVATE_MARKER", str(failure.exception))
                self.assertFalse(self.out.exists())

    def test_file_limits_and_special_files(self):
        source = b'{"version":1,"symbols":{}}'
        self.snapshot.write_bytes(source + b" " * (MAX_BYTES - len(source)))
        self.assertEqual(len(load_snapshot(self.snapshot).symbols), 0)
        with self.snapshot.open("ab") as stream:
            stream.write(b"\n")
        with self.assertRaisesRegex(Diagnostic, "8388608"):
            load_snapshot(self.snapshot)
        with self.assertRaisesRegex(Diagnostic, "regular"):
            load_snapshot(self.root)
        with self.assertRaisesRegex(Diagnostic, "regular"):
            load_snapshot(self.root / "missing.json")
        if hasattr(os, "mkfifo"):
            fifo = self.root / "fifo"
            os.mkfifo(fifo)
            self.source.write_text("", encoding="utf-8")
            result = self.run_lizpc([*self.input_args()[:-1], fifo.name])
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("regular", result.stderr)

    def test_symbol_limit_before_decoding(self):
        rows = {str(i): resolved("bool", False) for i in range(MAX_SYMBOLS)}
        self.write_snapshot(rows, board=None)
        self.assertEqual(len(load_snapshot(self.snapshot).symbols), MAX_SYMBOLS)
        rows["EXTRA"] = resolved("bool", False)
        self.write_snapshot(rows, board=None)
        with patch("frontends.lizp.static_kconfig.json.loads", side_effect=AssertionError("decoded")):
            with self.assertRaisesRegex(Diagnostic, "32768"):
                load_snapshot(self.snapshot)


class SubstitutionTests(_Fixture):
    def prepare(self, text, *, with_snapshot=True):
        snapshot = load_snapshot(self.snapshot) if with_snapshot else None
        return substitute_kconfig(read_core(text, "fixture.lizp"), snapshot)

    def test_names_properties_bindings_and_structural_selection(self):
        source = """\
; kconfig.UNLISTED is not read
(defconst literal "kconfig.UNLISTED")
(defvar delta 0)
(setf delta KcOnFiG.DELTA)
(assert (= delta -2))
(assert (not kconfig.LOG))
(defconst delta-copy delta)
(defconst options (let ((mask KCONFIG.MASK)) (+ mask 0)))
(defconst spell (+ kconfig.MiXeD 0))
(defconst zero (i32 kconfig.64BIT))
"""
        # bool is never converted to an integer by importing a literal.
        with self.assertRaisesRegex(Diagnostic, "got type.bool"):
            evaluate_file(self.prepare(source).forms)
        source = source.replace("(i32 kconfig.64BIT)", "kconfig.MIXED") + """\
(deffeature KCONFIG.Device
  (defprop limit u32 :default kconfig.MASK :min kconfig.MIXED :max kconfig.MASK)
  (defprop title string :default kconfig.TITLE)
  (defprop empty string :required t)
  (defconst observed (if kconfig.LOG "unexpected" title)))
(deffeature kconfig.Child :include Kconfig.Device)
(when kconfig.SERIAL
  (feature service :compatible KCONFIG.Child :label service :enabled kconfig.SERIAL
    :empty kconfig.EMPTY
    (assert (= observed kconfig.TITLE))))
"""
        result = evaluate_file(self.prepare(source).forms)
        self.assertEqual({item.name: item.cell for item in result.exports}, {
            "literal": StringValue("kconfig.UNLISTED"), "delta-copy": Cell(Scalar.I32, -2),
            "options": Cell(Scalar.U32, 4294967295), "spell": Cell(Scalar.I32, 21),
            "zero": Cell(Scalar.U32, 42),
        })
        node, = result.nodes
        self.assertTrue(node.enabled)
        self.assertEqual(node.compatible.name, "kconfig.child")
        self.assertEqual(node.properties["empty"].cell, StringValue(""))
        self.assertEqual(node.constants["observed"].cell, StringValue(FIXTURE["TITLE"]["value"]))
        self.write_snapshot({**FIXTURE, "SERIAL": resolved("bool", False)})
        self.assertEqual(evaluate_file(self.prepare(source).forms).nodes, ())

    def test_formatted_assertion_keeps_kconfig_types_and_provenance(self):
        source = ('(assert (= kconfig.MIXED 0) '
                  ':message (format "required mask {:#x}" kconfig.MIXED))')
        with self.assertRaises(Diagnostic) as failure:
            evaluate_file(self.prepare(source).forms)
        diagnostic = str(failure.exception)
        self.assertIn("42 (type.u32); Kconfig CONFIG_MIXED", diagnostic)
        self.assertIn("message: required mask 0x2a", diagnostic)

        # Message values are lazy, but symbol resolution precedes evaluation.
        with self.assertRaisesRegex(Diagnostic, "unknown Kconfig symbol MISSING"):
            self.prepare('(assert t :message (format "{}" kconfig.MISSING))')

    def test_literal_name_positions_need_no_snapshot(self):
        source = """\
(deffeature kconfig.Device (defprop n i32 :default 1))
(deffeature kconfig.Child :include kconfig.DEVICE)
(feature service :compatible kconfig.Child :enabled t)
"""
        prepared = self.prepare(source, with_snapshot=False)
        self.assertEqual(prepared.references, ())
        self.assertEqual(evaluate_file(prepared.forms).nodes[0].compatible.name, "kconfig.child")

    def test_position_errors_do_not_look_up_snapshot(self):
        cases = (
            ("(Kconfig.FOO 1)", "operator"),
            ("(setf Kconfig.FOO 1)", "immutable"),
            ("(dotimes (i Kconfig.FOO) (assert t))", "written integer literal"),
            ("(format Kconfig.FOO 1)", "written string literal template"),
            ("(let ((Kconfig.FOO 1)) (assert t))", "unqualified"),
            ("(defconst Kconfig.FOO 1)", "unqualified"),
            ("(defconst x 1 :type Kconfig.FOO)", "static type"),
            ("(deffeature one (defprop y bool :required Kconfig.FOO))", "literal t"),
            ("(feature-group g :label Kconfig.FOO)", "literal unqualified label"),
        )
        for text, message in cases:
            for present in (False, True):
                with self.subTest(text=text, snapshot=present):
                    with self.assertRaisesRegex(Diagnostic, message) as failure:
                        evaluate_file(self.prepare(text, with_snapshot=present).forms)
                    span = failure.exception.span
                    self.assertEqual(text[span.start:span.end], "Kconfig.FOO")

    def test_reference_diagnostics_in_unselected_and_unused_paths(self):
        cases = (
            ("(if nil kconfig.UNLISTED t)", "unknown Kconfig symbol UNLISTED"),
            ("(or t kconfig.log)", "unknown Kconfig symbol log"),
            ("(dotimes (i 0) (assert kconfig.SIGNING_KEY))", "unavailable \\(redacted\\)"),
            ("(deffeature unused (defprop speed i32 :default kconfig.SPEED))", "unavailable \\(inactive\\)"),
            ("(when nil (feature-group x :enabled kconfig.MODULE))", "unsupported type"),
            ("(assert t :message kconfig.UNLISTED)", "unknown Kconfig symbol UNLISTED"),
            ("(format \"{}\" kconfig.UNLISTED)", "unknown Kconfig symbol UNLISTED"),
            ("kconfig.CONFIG_LOG", "omit the CONFIG_ prefix"),
            ("kconfig.LOG.extra", "invalid Kconfig reference key"),
            ("kconfig.", "invalid Kconfig reference key"),
        )
        for text, message in cases:
            with self.subTest(text=text):
                with self.assertRaisesRegex(Diagnostic, message) as failure:
                    self.prepare(text)
                span = failure.exception.span
                self.assertEqual(span.source, "fixture.lizp")
                self.assertTrue(text[span.start:span.end].startswith("kconfig."))
                if "unavailable" in message or "unsupported" in message:
                    self.assertIsNotNone(span.kconfig)
        with self.assertRaisesRegex(Diagnostic, "configuration unavailable"):
            self.prepare("kconfig.LOG", with_snapshot=False)

    def test_typed_origin_and_spans_are_preserved(self):
        text = '; éλ\r\n(defconst x kConFig.DELTA :type u32)'
        raw = read(text, "original")
        prepared = substitute_kconfig(raw, load_snapshot(self.snapshot))
        original = raw[0].items[2]
        ref, = prepared.references
        self.assertIsInstance(original, Symbol)
        self.assertEqual(original.spelling, "kConFig.DELTA")
        self.assertIsInstance(ref, KconfigLiteral)
        self.assertTrue(isinstance(ref, Literal))
        self.assertEqual(ref.span, original.span)
        self.assertEqual(text[ref.span.start:ref.span.end], "kConFig.DELTA")
        self.assertEqual((ref.span.line, ref.span.column), (2, 13))
        origin = ref.span.kconfig
        self.assertEqual((origin.path, origin.key, origin.board, origin.symbol.declared_type),
                         (self.snapshot, "DELTA", "host/fixture", "int"))
        with self.assertRaisesRegex(Diagnostic, "expected type.u32, got type.i32.*CONFIG_DELTA") as failure:
            evaluate_file(prepared.forms)
        self.assertIs(failure.exception.span, ref.span)

        message = self.prepare('(assert t :message (format "{}" kconfig.TITLE))')
        self.assertIs(type(message.forms[0].items[3].items[1]), Literal)
        self.assertIsInstance(message.forms[0].items[3].items[2], KconfigLiteral)


class BuildTests(_Fixture):
    def test_cli_options_and_invalid_snapshot_do_not_replace_header(self):
        self.source.write_text("(defconst present kconfig.LOG)", encoding="utf-8")
        args = self.input_args()
        result = self.run_lizpc(args)
        self.assertEqual(result.returncode, 0, result.stderr)
        header = self.out / HEADER
        original = header.read_bytes(), header.stat().st_mtime_ns
        for emit in ("raw", "vm", "vm-access", "package", "instance"):
            result = self.run_lizpc(self.input_args(emit=emit))
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("--kconfig requires --emit static", result.stderr)
        result = self.run_lizpc([*args, "--kconfig", self.snapshot.name])
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("only once", result.stderr)
        result = self.run_lizpc(args[:-2])
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("configuration unavailable", result.stderr)
        self.snapshot.write_text("{}", encoding="utf-8")
        for invalid in (self.snapshot.name, "missing.json"):
            result = self.run_lizpc([*args[:-1], invalid])
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(invalid, result.stderr)
            self.assertEqual((header.read_bytes(), header.stat().st_mtime_ns), original)

    def test_cli_c11_output_replay_and_read_only_checks(self):
        self.source.write_text("(defvar sum 0)\r\n; written kconfig.UNLISTED", encoding="utf-8", newline="")
        fragment = self.root / "fragment.lizp"
        fragment.write_text("(setf sum (+ sum KCONFIG.MiXeD))", encoding="utf-8")
        export = self.root / "export.lizp"
        export.write_text("(defconst result sum) (defconst mask kconfig.MASK) (defconst text kconfig.TITLE)",
                          encoding="utf-8")
        sources = [self.source, fragment, fragment, export]
        prepared = compose(sources, kconfig=self.snapshot).prepare()
        first, second, *rest = prepared.references
        self.assertEqual(first.span, second.span)
        self.assertIsNot(first, second)
        self.assertEqual([item.span.kconfig.key for item in rest], ["MASK", "TITLE"])
        self.assertEqual(check_static(sources, directory=self.root, output_dir=self.out.name,
                                      kconfig=self.snapshot.name), ())
        self.assertFalse(self.out.exists())
        command = [sys.executable, "-B", str(ROOT / "tools/lizp_static_build.py"),
                   "--out-dir", self.out.name, "--kconfig", self.snapshot.name,
                   *[source.name for source in sources]]
        result = subprocess.run(command, cwd=self.root, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.out / COMBINED).read_bytes(), b"\n".join(p.read_bytes() for p in sources))
        replay_args = self.input_args(str(self.out / COMBINED), "replay")
        result = self.run_lizpc(replay_args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.out / HEADER).read_bytes(), (self.root / "replay" / HEADER).read_bytes())
        issue, = check_static(
            sources, directory=self.root, output_dir="not-created", kconfig=self.snapshot.name,
            overrides={fragment.name: "; λ\r\n(setf sum kconfig.MASK)"})
        self.assertIn("expected type.i32, got type.u32", issue.message)
        self.assertEqual((issue.location.file, issue.location.line, issue.location.column),
                         (str(fragment), 2, 11))
        self.assertEqual(check(self.input_args(), directory=self.root,
                               overrides={self.source.name: "(defconst answer kconfig.MiXeD)"}), ())
        self.assertFalse((self.root / "not-created").exists())

        compiler = shutil.which("cc")
        self.assertIsNotNone(compiler, "C11 compiler required for static backend tests")
        c_source = """\
#include "lizp_generated.h"
_Static_assert(_Generic(LZ_CONST(result), long long: 1, default: 0), "i32");
_Static_assert(LZ_CONST(result) == 42, "two reads");
_Static_assert(_Generic(LZ_CONST(mask), unsigned long: 1, default: 0), "u32");
_Static_assert(LZ_CONST(mask) == 4294967295UL, "hex endpoint");
_Static_assert(!LZ_CONST_EXISTS(title), "not an automatic export");
static const char text[] = LZ_CONST(text);
_Static_assert(sizeof(text) == %d, "valid C11 UTF-8 byte literal");
""" % (len(FIXTURE["TITLE"]["value"].encode("utf-8")) + 1)
        subprocess.run([compiler, "-std=c11", "-pedantic-errors", "-fsyntax-only",
                        "-I", str(self.out), "-x", "c", "-"],
                       input=c_source, text=True, check=True)

    def test_path_aliases_and_write_recheck(self):
        self.source.write_text("(defconst present kconfig.LOG)", encoding="utf-8")
        original = self.snapshot.read_bytes()
        self.out.mkdir()
        output = self.out / HEADER
        staged = self.out / COMBINED
        outputs, _ = analyze_static(self.source, self.out, kconfig=self.snapshot)
        # Create aliases after analysis: publication independently guards both
        # direct and composition paths.
        os.link(self.snapshot, output)
        with self.assertRaisesRegex(Diagnostic, "would replace its Kconfig snapshot"):
            write_static_header(self.out, outputs, self.source, kconfig=self.snapshot)
        with self.assertRaisesRegex(Diagnostic, "would replace its Kconfig snapshot"):
            analyze_static(self.source, self.out, kconfig=self.snapshot)
        self.assertEqual(output.read_bytes(), original)
        separate = self.root / "another"
        separate.mkdir()
        (separate / COMBINED).symlink_to(self.snapshot)
        with self.assertRaisesRegex(Diagnostic, "would replace its Kconfig snapshot"):
            build([self.source], separate, kconfig=self.snapshot)
        self.assertEqual(self.snapshot.read_bytes(), original)
        self.assertFalse(staged.exists())
        self.assertFalse((separate / HEADER).exists())
        missing = self.root / "uncreated"
        with self.assertRaisesRegex(Diagnostic, "would replace its Kconfig snapshot"):
            build([self.source], missing, kconfig=missing / COMBINED)
        self.assertFalse(missing.exists())

    def test_configure_protects_planned_cross_composition_inputs(self):
        earlier = self.root / "earlier"
        with self.assertRaisesRegex(Diagnostic, "earlier static output.*Kconfig snapshot"):
            configure_output_dir([self.source], self.out, [earlier], [], kconfig=earlier / HEADER)
        with self.assertRaisesRegex(Diagnostic, "earlier composition's Kconfig snapshot"):
            configure_output_dir([self.source], self.out, [earlier], [], used_kconfigs=[self.out / COMBINED])
        self.assertFalse(self.out.exists())
        self.assertFalse(earlier.exists())
