"""Acceptance checks for prelude distribution, permissions and replay."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from frontends.lizp import static_prelude
from frontends.lizp.analysis import check, check_static
from frontends.lizp.lsp.context import load
from frontends.lizp.macros import MACRO_TIERS
from frontends.lizp.reader import Diagnostic, Limits, read
from frontends.lizp.static_build import render_prepared
from frontends.lizp.static_kconfig import prepare_static_forms
from frontends.lizp.static_prelude import PreludeOptions


ROOT = Path(__file__).resolve().parents[3]
GROUP = "(deffeature test (defproperties (x u32 :default 4)))"


class StaticPreludeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="lizp prelude ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def prepare(self, source, **kwargs):
        return prepare_static_forms(read(source, "app.lizp"), None, **kwargs)

    def test_available_on_every_tier_and_mode_preserves_permissions(self):
        source = self.root / "app.lizp"
        out = self.root / "output"
        revision = static_prelude.read_prelude().revision
        # A plausible working-directory override isn't read.
        (self.root / "stdlib").mkdir()
        (self.root / "stdlib" / "prelude.lizp").write_text("(assert nil)")
        for tier in MACRO_TIERS:
            for enabled in (True, False):
                with self.subTest(tier=tier, enabled=enabled):
                    mode = ["--prelude-revision", revision] if enabled else ["--no-prelude"]
                    args = [str(source), "--emit", "static", "--out-dir", str(out), "--tier", tier, *mode]
                    source.write_text(GROUP)
                    command = subprocess.run([sys.executable, "-B", str(ROOT / "tools/lizpc"), *args],
                                             cwd=self.root, capture_output=True, text=True)
                    self.assertEqual(command.returncode, int(not enabled), command.stderr)
                    issues = check(args, directory=self.root)
                    composed = check_static([source], directory=self.root, output_dir=out, tier=tier,
                                            prelude=PreludeOptions(enabled, revision if enabled else None))
                    self.assertEqual(issues, composed)
                    self.assertEqual(bool(issues), not enabled)
                    opts = PreludeOptions(enabled)
                    for definition, allowed in (
                            ("(defmacro user () `t)", tier != "builtins"),
                            ("(defmacro user () (if t t nil))", tier == "programmable"),
                            ("(defmacro defproperties () `t)", False),
                            ("(defmacro cons () `t)", False),
                            ("(defun helper () t)", tier == "programmable"),
                            ("(defstruct record x)", tier == "programmable")):
                        if allowed:
                            render_prepared(self.prepare(definition, tier=tier, prelude=opts))
                        else:
                            with self.assertRaises(Diagnostic):
                                render_prepared(self.prepare(definition, tier=tier, prelude=opts))

    def test_group_order_invalid_rows_and_application_budgets(self):
        direct = "(deffeature s (defprop a u32 :default 1) (defprop b u32 :default 2) (defprop c u32 :default 3))"
        grouped = """(deffeature s
            (defproperties)
            (defproperties (a u32 :default 1))
            (defprop b u32 :default 2)
            (defproperties (c u32 :default 3)))"""
        instance = "\n(feature x :compatible s :label s :enabled t)"
        self.assertEqual(render_prepared(self.prepare(direct + instance)),
                         render_prepared(self.prepare(grouped + instance)))
        for row in ("atom", "()", "(x)", "(x u32 :default)"):
            with self.subTest(row=row), self.assertRaises(Diagnostic) as error:
                render_prepared(self.prepare(f"(deffeature s\n  (defproperties {row}))"))
            self.assertEqual(error.exception.span.source, "app.lizp")
            self.assertEqual(error.exception.span.line, 2)
            self.assertTrue(error.exception.trace)

        def sized(count):
            return ("(deffeature s (defproperties "
                    + " ".join(f"(p{i} u32 :default 1)" for i in range(count)) + "))")

        render_prepared(self.prepare(sized(19)))
        with self.assertRaisesRegex(Diagnostic, "recursion limit exceeded"):
            self.prepare(sized(20))
        for limit, pattern in (
                ({"rewrites": 0}, "local rewrite limit exceeded"),
                ({"evaluator_work": 1}, "work limit exceeded"),
                ({"value_nodes": 1}, "value size limit exceeded")):
            with self.subTest(limit=limit), self.assertRaisesRegex(Diagnostic, pattern):
                self.prepare(grouped, limits=replace(Limits(), **limit))
        # Bootstrap syntax is not charged against custom application bounds.
        self.prepare("(assert t)", limits=replace(Limits(), ast_nodes=3, depth=2))

    def test_literal_bootstrap_and_generated_definition_use_caller_tier(self):
        file = self.root / "prelude.lizp"
        definition = "(defmacro defproperties () '(defmacro made () (cons 'x nil)))"
        with patch.object(static_prelude, "PRELUDE_FILES", (self.root,)):
            with patch.object(static_prelude.os, "close", wraps=os.close) as close:
                for _ in range(5):
                    with self.assertRaisesRegex(Diagnostic, "static prelude must be a regular file"):
                        self.prepare("(assert t)")
                self.assertEqual(close.call_count, 10)  # core file and rejected directory
        self.prepare("(assert t)")

        with patch.object(static_prelude, "PRELUDE_FILES", (file,)):
            with self.assertRaisesRegex(Diagnostic, "cannot read compiler-owned static prelude"):
                self.prepare("(assert t)")
            self.prepare("(assert t)", prelude=PreludeOptions(False))
            for content, diagnostic in (
                    (b"\xff", "not valid UTF-8"),
                    (b" " * 8193, "source size limit exceeded"),
                    (b"", "missing its defproperties definition"),
                    (b"(defmacro defproperties (", "unclosed"),
                    (b"(defmacro defproperties ())", "expected \\(defmacro"),
                    (b"(defmacro helper () t)", "only a literal"),
                    (b"(progn (defmacro defproperties () t))", "only a literal"),
                    ((definition + "\n" + definition).encode(), "duplicate macro defproperties")):
                with self.subTest(diagnostic=diagnostic):
                    file.write_bytes(content)
                    with self.assertRaisesRegex(Diagnostic, diagnostic):
                        self.prepare("(assert t)")
            file.write_text(definition)
            with self.assertRaisesRegex(Diagnostic, "defmacro requires templates or programmable"):
                self.prepare("(defproperties)")
            with self.assertRaisesRegex(Diagnostic, "expected one quasiquoted template"):
                self.prepare("(defproperties)", tier="templates")
            with self.assertRaisesRegex(Diagnostic, "expected top-level declaration"):
                self.prepare("(deffeature s (defproperties))", tier="programmable")
            # Permission belongs to the definition; only its caller installs output.
            self.prepare("(defproperties)", tier="programmable")
            with self.assertRaisesRegex(Diagnostic, "revision mismatch; regenerate"):
                self.prepare("(assert t)", prelude=PreludeOptions(revision="0" * 64))

    def test_private_helpers_keep_separate_definition_environments(self):
        file = self.root / "prelude.lizp"
        file.write_text("""\
(defun parse-slot (slot)
  (if (consp slot) (cons 'defprop slot) (error slot "expected property row")))
(defmacro defproperties (slot) (parse-slot slot))
""")
        with patch.object(static_prelude, "PRELUDE_FILES", (file,)):
            direct = "(deffeature s (defprop x u32 :default 4))"
            call = "(deffeature s (defproperties (x u32 :default 4)))"
            expected = render_prepared(self.prepare(direct))
            for tier in MACRO_TIERS:
                self.assertEqual(render_prepared(self.prepare(call, tier=tier)), expected)
            shadow = """\
(defun parse-slot (slot) nil)
(defmacro app-helper (slot) (parse-slot slot))
(assert (not (app-helper t)))
"""
            self.assertEqual(render_prepared(self.prepare(shadow + call, tier="programmable")), expected)
            for source in ("(defmacro leak (x) (parse-slot x)) (leak t)",
                           "(defun leak (x) (parse-slot x)) (defmacro m (x) (leak x)) (m t)"):
                with self.assertRaisesRegex(Diagnostic, "unsupported form"):
                    self.prepare(source, tier="programmable")
            bad_call = "(deffeature s (defproperties bad))"
            with self.assertRaisesRegex(Diagnostic, "expected property row") as problem:
                self.prepare(bad_call)
            self.assertEqual(problem.exception.span.start, bad_call.index("bad"))
            self.assertEqual([span.source for span in problem.exception.trace],
                             ["app.lizp", str(static_prelude.CORE_MACRO_FILE), "app.lizp", str(file)])

    def test_prelude_errors_on_synthetic_and_derived_lists_point_at_invocation(self):
        file = self.root / "prelude.lizp"
        cases = (("&rest rows", "rows", "(defproperties)"),
                 ("row", "(cdr row)", "(defproperties (x u32))"))
        with patch.object(static_prelude, "PRELUDE_FILES", (file,)):
            for params, value, call in cases:
                with self.subTest(call=call):
                    file.write_text('(defun reject (x) (error x "bad rows"))\n'
                                    f'(defmacro defproperties ({params}) (reject {value}))')
                    source = f"(deffeature s\n  {call})"
                    with self.assertRaisesRegex(Diagnostic, "bad rows") as problem:
                        self.prepare(source)
                    error = problem.exception
                    self.assertEqual(error.code, "macro-error")
                    self.assertEqual((error.span.source, error.span.line, error.span.column),
                                     ("app.lizp", 2, 3))
                    self.assertEqual([span.source for span in error.trace],
                                     ["app.lizp", str(static_prelude.CORE_MACRO_FILE), "app.lizp", str(file)])
                    related, = error.related
                    self.assertEqual(related[0].source, str(file))
                    self.assertEqual(related[1], "Prelude expansion failed here")

    def test_bootstrap_checks_helpers_without_evaluating_bodies(self):
        file = self.root / "prelude.lizp"
        with patch.object(static_prelude, "PRELUDE_FILES", (file,)):
            for source, diagnostic in (
                    ("(defun f (&rest args) t)", "required positional"),
                    ("(defun f (x X) t)", "duplicate parameter"),
                    ("(defun defproperties () t)", "reserved name"),
                    ("(defun f () t)\n(defun F () t)", "duplicate helper f"),
                    ("(defun eq () t)", "reserved name")):
                with self.subTest(source=source), self.assertRaisesRegex(Diagnostic, diagnostic):
                    file.write_text(source + "\n(defmacro defproperties () t)")
                    self.prepare("(assert t)")
            file.write_text("(defmacro defproperties () (f))\n(defun f () t)")
            self.prepare("(assert t)")
            with self.assertRaisesRegex(Diagnostic, "unsupported form"):
                self.prepare("(assert (defproperties))")
            file.write_text("(defmacro defproperties () '(defun f () t))")
            for tier in ("builtins", "templates"):
                with self.assertRaisesRegex(Diagnostic, "defun requires programmable"):
                    self.prepare("(defproperties)", tier=tier)
            self.prepare("(defproperties)", tier="programmable")

    def test_command_records_cannot_select_prelude_paths(self):
        db = self.root / "lizp_commands.json"
        row = {"directory": str(self.root), "sources": [str(self.root / "app.lizp")],
               "out_dir": str(self.root / "out")}
        for extra in ({"prelude": "/tmp/prelude.lizp"}, {"prelude": True},
                      {"prelude": True, "prelude_revision": str(self.root / "prelude.lizp")},
                      {"prelude": False, "prelude_revision": "0" * 64}):
            db.write_text(json.dumps({"version": 1, "commands": [],
                                      "static_compositions": [dict(row, **extra)]}))
            commands, errors = load(str(db))
            self.assertFalse(commands)
            self.assertEqual(len(errors), 1)

    @unittest.skipUnless(shutil.which("cmake"), "CMake is unavailable")
    def test_incremental_record_and_replay_from_a_copied_distribution(self):
        # Edit a test distribution, never the source checkout running CTest.
        dist = self.root / "compiler"
        for folder in ("cmake", "frontends", "tools", "spec"):
            shutil.copytree(ROOT / folder, dist / folder, ignore=shutil.ignore_patterns("__pycache__"))
        app = self.root / "application"
        app.mkdir()
        source = app / "app.lizp"
        source.write_text(GROUP + "\n(feature node :label n :compatible test :enabled t)")
        (app / "main.c").write_text('#include "lizp_generated.h"\nint main(void) { return 0; }\n')
        (app / "CMakeLists.txt").write_text(f"""\
cmake_minimum_required(VERSION 3.21)
project(prelude_replay C)
include("{dist.as_posix()}/cmake/bvm_lizp_static.cmake")
add_executable(TIER main.c)
bvm_lizp_static(TIER OUT_DIR generated SOURCES app.lizp)
add_executable(primitive main.c)
bvm_lizp_static(primitive OUT_DIR primitive-generated SOURCES primitive.lizp NO_PRELUDE TIER templates)
bvm_lizpc(OUTPUT direct/lizp_generated.h INPUTS app.lizp
          ARGS --emit static --out-dir direct -- "{source.as_posix()}")
add_custom_target(direct ALL DEPENDS direct/lizp_generated.h)
""")
        (app / "primitive.lizp").write_text(
            "(deffeature schema (defprop n i32 :default 4))\n"
            "(feature instance :compatible schema :enabled t)\n")
        build = self.root / "build"
        database = build / "lizp_commands.json"
        prelude = dist / "frontends/lizp/stdlib/prelude.lizp"
        generator = ["-G", "Ninja"] if shutil.which("ninja") else []

        def command(*args, status=0):
            result = subprocess.run(args, cwd=app, capture_output=True, text=True)
            self.assertEqual(result.returncode, status, result.stdout + result.stderr)
            return result.stdout + result.stderr

        command("cmake", *generator, "-S", str(app), "-B", str(build),
                "-D_bvm_static_TIER=programmable", "-D_bvm_static_NO_PRELUDE=ON")
        command("cmake", "--build", str(build))
        records = json.loads(database.read_bytes())
        first, primitive = records["static_compositions"]
        self.assertEqual(first["tier"], "builtins")
        self.assertTrue(first["prelude"])
        self.assertFalse(primitive["prelude"])
        self.assertNotIn("prelude_revision", primitive)
        self.assertEqual(primitive["tier"], "templates")
        staged = build / "generated/lizp_combined.lizp"
        header = build / "generated/lizp_generated.h"
        self.assertEqual(staged.read_text(), source.read_text())
        original_header = header.read_bytes()
        revision = first["prelude_revision"]
        direct, = records["commands"]
        self.assertEqual(direct["arguments"][-6:],
                         ["--prelude-revision", revision, "--tier", "builtins", "--", str(source)])
        self.assertEqual((build / "direct/lizp_generated.h").read_bytes(), original_header)
        old_time = database.stat().st_mtime_ns
        command("cmake", "--build", str(build))
        self.assertEqual(database.stat().st_mtime_ns, old_time)
        prelude.write_text(prelude.read_text().replace(
            "(cons 'progn (expand properties))",
            "(cons 'progn (cons '(defprop extra bool :default t) (expand properties)))"))
        replay = [sys.executable, "-B", str(dist / "tools/lizpc"), str(staged), "--emit", "static",
                  "--out-dir", str(build / "replay"), "--tier", first["tier"], "--prelude-revision"]
        self.assertIn("revision mismatch", command(*replay, revision, status=1))
        command("cmake", "--build", str(build))
        updated = json.loads(database.read_bytes())["static_compositions"][0]
        self.assertNotEqual(updated["prelude_revision"], revision)
        command(*replay, updated["prelude_revision"])
        self.assertNotEqual(header.read_bytes(), original_header)
        self.assertEqual((build / "replay/lizp_generated.h").read_bytes(), header.read_bytes())
        self.assertEqual((build / "direct/lizp_generated.h").read_bytes(), header.read_bytes())
        self.assertEqual(staged.read_text(), source.read_text())

        # Timestamp-preserving distributions still need an explicit configure,
        # even though pinned CLI replay detects the edited bytes immediately.
        before_refresh = header.read_bytes()
        previous = prelude.stat()
        prelude.write_text(prelude.read_text().replace("defprop extra", "defprop other"))
        os.utime(prelude, ns=(previous.st_atime_ns, previous.st_mtime_ns))
        self.assertIn("revision mismatch", command(*replay, updated["prelude_revision"], status=1))
        command("cmake", "-S", str(app), "-B", str(build))
        command("cmake", "--build", str(build))
        refreshed = json.loads(database.read_bytes())["static_compositions"][0]
        self.assertNotEqual(refreshed["prelude_revision"], updated["prelude_revision"])
        command(*replay, refreshed["prelude_revision"])
        self.assertNotEqual(header.read_bytes(), before_refresh)
        self.assertEqual((build / "replay/lizp_generated.h").read_bytes(), header.read_bytes())
        artifacts = (database, staged, header, build / "direct/lizp_generated.h")
        times = tuple(path.stat().st_mtime_ns for path in artifacts)
        command("cmake", "--build", str(build))
        self.assertEqual(tuple(path.stat().st_mtime_ns for path in artifacts), times)

        core = prelude.with_name("schema.lizp")
        core_only_header = build / "primitive-generated/lizp_generated.h"
        previous_header = core_only_header.read_bytes()
        core.write_text(core.read_text().replace(
            "`($deffeature ,name ,@body)",
            "`($deffeature ,name (defprop from-core bool :default t) ,@body)"))
        self.assertIn("revision mismatch", command(*replay, refreshed["prelude_revision"], status=1))
        command("cmake", "--build", str(build))
        self.assertNotEqual(core_only_header.read_bytes(), previous_header)
        self.assertIn(b"_from_core 1\n", core_only_header.read_bytes())
