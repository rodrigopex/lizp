import contextlib
import errno
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from frontends.lizp.analysis import check
from frontends.lizp.cli import main
from frontends.lizp.reader import Diagnostic
from frontends.lizp.static_build import analyze_static, write_static_header


ROOT = Path(__file__).resolve().parents[3]
SOURCE = """\
(defconst enabled t :type bool)
(defconst disabled nil :type bool)
(defconst zero 0 :type i32)
(defconst minimum -2147483648 :type i32)
(defconst maximum u32.max :type u32)
(defconst application-memory (+ 100 52) :type u32)
"""


class StaticBuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "config.lizp"
        self.output = self.root / "out"

    def run_cli(self, source=SOURCE, *options, add_source=True):
        if add_source:
            self.source.write_text(source, encoding="utf-8")
        args = ([str(self.source)] if add_source else [str(self.root / "absent.lizp")])
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                return main([*args, "--emit", "static", *options, "--out-dir", str(self.output)])
            except SystemExit as exc:
                return exc.code

    def test_cross_feature_graph_cli_and_unsaved_editor_parity(self):
        source = """\
(defconst bytes (+ feat.left.capacity feat.right.capacity))
(feature left :compatible buffer :label left :capacity feat.right.capacity)
(deffeature buffer (defprop capacity u32 :default 32))
(feature right :compatible buffer :label right)
"""
        bad = source.replace("feat.right.capacity)", "feat.missing.capacity)", 1)
        self.source.write_text(bad, encoding="utf-8")
        args = [str(self.source), "--emit", "static", "--out-dir", str(self.output)]
        command = [sys.executable, "-B", str(ROOT / "tools" / "lizpc"), *args]
        self.assertEqual(check(args, directory=self.root, overrides={self.source.name: source}), ())
        self.assertFalse(self.output.exists())
        issues = check(args, directory=self.root)
        self.assertEqual(len(issues), 1)
        self.assertIn("missing node label: missing", issues[0].message)
        failing = subprocess.run(command, cwd=self.root, capture_output=True, text=True)
        self.assertNotEqual(failing.returncode, 0)
        self.assertIn(issues[0].message, failing.stderr)
        self.assertFalse(self.output.exists())

        self.source.write_text(source, encoding="utf-8")
        subprocess.run(command, cwd=self.root, capture_output=True, text=True, check=True)
        header, = self.output.iterdir()
        self.assertEqual(header.name, "lizp_generated.h")
        content = header.read_text(encoding="ascii")
        self.assertIn("#define LZ_STATIC_GLOBAL_VALUE_bytes 64UL", content)
        self.assertIn("#define LZ_FEAT_PATH(...)", content)
        self.assertIn("LZ_STATIC_PROP_VALUE_", content)
        issues_unsaved = check(args, directory=self.root, overrides={self.source.name: bad})
        self.assertEqual(issues_unsaved, issues)
        self.assertEqual(header.read_text(encoding="ascii"), content)

    def test_pending_boolean_mismatch_cannot_replace_header(self):
        source = """\
(defvar n feat.source.value)
(defvar a nil)
(setf a (if t (setf n (i32 2)) nil))
(defconst result a)
(feature-group source :label source (defconst value 1))
"""
        self.source.write_text(source.replace("(if t", "(if nil"), encoding="utf-8")
        args = [str(self.source), "--emit", "static", "--out-dir", str(self.output)]
        command = [sys.executable, "-B", str(ROOT / "tools" / "lizpc"), *args]
        subprocess.run(command, cwd=self.root, capture_output=True, text=True, check=True)
        header = self.output / "lizp_generated.h"
        valid = header.read_bytes()
        self.assertIn(b"#define LZ_STATIC_GLOBAL_VALUE_result 0", valid)
        editor_issues = check(args, directory=self.root, overrides={self.source.name: source})
        self.assertEqual(len(editor_issues), 1)
        self.assertIn("type mismatch: expected type.bool, got type.i32", editor_issues[0].message)
        self.source.write_text(source, encoding="utf-8")
        failed = subprocess.run(command, cwd=self.root, capture_output=True, text=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(editor_issues[0].message, failed.stderr)
        self.assertEqual(header.read_bytes(), valid)

    def test_emits_deterministic_macro_only_header_and_compiles_strict_c11(self):
        self.assertEqual(self.run_cli(), 0)
        header = (self.output / "lizp_generated.h").read_bytes()
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual((self.output / "lizp_generated.h").read_bytes(), header)
        text = header.decode("ascii")
        for forbidden in ("static const", "typedef", "BVM_", "CONFIG_", "zephyr"):
            self.assertNotIn(forbidden, text)

        compiler = self.require_cc()
        c_source = self.root / "check.c"
        c_source.write_text(
            '#include "lizp_generated.h"\n'
            "#define APP application_memory\n"
            "#define UNKNOWN absent_key\n"
            "#if !LZ_CONST_EXISTS(APP) || LZ_CONST(APP) != 152UL\n#error alias failed\n#endif\n"
            "#if LZ_CONST_EXISTS(UNKNOWN)\n#error unknown key is present\n#endif\n"
            "#if !LZ_CONST_EXISTS(disabled) || LZ_CONST(disabled) != 0\n#error nil key failed\n#endif\n"
            '_Static_assert(LZ_CONST_EXISTS(enabled), "enabled present");\n'
            '_Static_assert(LZ_CONST(enabled) == 1, "true value");\n'
            '_Static_assert(_Generic(LZ_CONST(enabled), int: 1, default: 0), "true type");\n'
            '_Static_assert(LZ_CONST_EXISTS(disabled), "nil is present");\n'
            '_Static_assert(LZ_CONST(disabled) == 0, "nil value");\n'
            '_Static_assert(_Generic(LZ_CONST(disabled), int: 1, default: 0), "nil type");\n'
            '_Static_assert(LZ_CONST_EXISTS(zero), "zero is present");\n'
            '_Static_assert(LZ_CONST(zero) == 0, "zero value");\n'
            '_Static_assert(LZ_CONST(minimum) == (-2147483648LL), "i32 minimum");\n'
            '_Static_assert(_Generic(LZ_CONST(minimum), long long: 1, default: 0), "i32 type");\n'
            '_Static_assert(LZ_CONST(maximum) == 4294967295UL, "u32 maximum");\n'
            '_Static_assert(_Generic(LZ_CONST(maximum), unsigned long: 1, default: 0), "u32 type");\n'
            '_Static_assert(LZ_CONST(APP) == 152UL, "expanded alias");\n'
            '_Static_assert(LZ_CONST_EXISTS(APP), "exists alias");\n'
            '_Static_assert(_Generic(LZ_CONST_EXISTS(UNKNOWN), int: 1, default: 0), "missing type");\n'
            '_Static_assert(!LZ_CONST_EXISTS(UNKNOWN), "unknown alias");\n'
            "int main(void) { return LZ_CONST(application_memory) != 152UL; }\n",
            encoding="ascii",
        )
        executable = self.root / "check"
        subprocess.run(
            [compiler, "-std=c11", "-pedantic-errors", "-Wall", "-Wextra", "-Werror",
             "-Wundef", "-I", str(self.output), str(c_source), "-o", str(executable)],
            check=True, capture_output=True, text=True,
        )
        subprocess.run([str(executable)], check=True, capture_output=True, text=True)

    def test_missing_constant_has_no_numeric_value_fallback(self):
        self.assertEqual(self.run_cli("(defconst present 1)"), 0)
        compiler = self.require_cc()
        c_source = self.root / "missing.c"
        c_source.write_text(
            '#include "lizp_generated.h"\n'
            "#if LZ_CONST_EXISTS(missing)\n#error unexpected key\n#endif\n"
            "int main(void) { return LZ_CONST(missing); }\n",
            encoding="ascii",
        )
        result = subprocess.run(
            [compiler, "-std=c11", "-pedantic-errors", "-Werror", "-Wundef", "-fsyntax-only",
             "-I", str(self.output), str(c_source)], capture_output=True, text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("LZ_STATIC_GLOBAL_VALUE_missing", result.stderr)

    def test_rejects_incompatible_options_before_reading_source(self):
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                result = main([
                    str(self.root / "absent.lizp"), "--emit", "static",
                    "--declarations", "unused.h", "--out-dir", str(self.output),
                ])
            except SystemExit as exc:
                result = exc.code
        self.assertEqual(result, 2)
        self.assertFalse(self.output.exists())

    def test_collision_and_source_errors_preserve_existing_header(self):
        self.assertEqual(self.run_cli("(defconst prior 9)"), 0)
        old = (self.output / "lizp_generated.h").read_bytes()
        for invalid in (
            "(defconst application-memory 1)\n(defconst application_memory 2)",
            "(defconst value (/ 1 0))",
            "(behavior runtime)",
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.run_cli(invalid), 1)
                self.assertEqual((self.output / "lizp_generated.h").read_bytes(), old)

    def test_normalization_collision_reports_scope_and_both_declarations(self):
        source = "(defconst application-memory 1)\n(defconst application_memory 2)"
        self.source.write_text(source, encoding="utf-8")
        with self.assertRaises(Diagnostic) as caught:
            analyze_static(self.source, self.output)
        error = caught.exception
        self.assertEqual(error.span.line, 2)
        self.assertIn("global constant scope", error.message)
        self.assertIn("application-memory and application_memory", error.message)
        self.assertIn(f"first at {self.source}:1:1", error.message)
        self.assertIn(f"{self.source}:2:1", str(error))

    def test_schemas_and_assertions_do_not_change_header_api(self):
        self.assertEqual(self.run_cli("(defconst board_demo 7 :type u32)"), 0)
        header = self.output / "lizp_generated.h"
        baseline = header.read_bytes()
        self.assertEqual(self.run_cli(
            "(deffeature board.demo :extends board.base (defprop sample u32 :min 3))\n"
            "(defconst board_demo 7 :type u32)\n"
            "(deffeature board.base (defprop sample u32 :default board_demo :max 9)\n"
            "  (defconst private-to-header sample) (assert nil))\n"
            "(assert (= board_demo 7))"
        ), 0)
        self.assertNotEqual(header.read_bytes(), baseline)
        self.assertIn(b"LZ_STATIC_COMPAT_COUNT_board_demo 0UL", header.read_bytes())
        baseline = header.read_bytes()

        for source in (
            "(deffeature board.demo)\n(deffeature board_demo)",
            "(deffeature board.+demo)",
            "(deffeature board.demo (defprop sample u32 :min 3 :default 0))",
            "(defconst new 9)\n(assert nil)",
        ):
            with self.subTest(source=source):
                self.assertEqual(self.run_cli(source), 1)
                self.assertEqual(header.read_bytes(), baseline)
                self.assertEqual(list(self.output.iterdir()), [header])

    def test_editor_static_templates_and_assertions_use_unsaved_text(self):
        source = self.root / "config.lizp"
        source.write_text("(assert nil)", encoding="utf-8")
        args = [source.name, "--emit", "static", "--out-dir", "not-created"]
        valid = "(deffeature parent (defprop sample i32 :default 3))\n(assert t)\n"
        issues = check(args, directory=self.root, overrides={source.name: valid})
        self.assertEqual(issues, ())
        cases = (
            ("(deffeature child :extends parent (defprop sample i32 :min 4))",
             "default for property sample violates :min", 60),
            ("(assert nil)", "static assertion failed", 1),
            ("(deffeature un.used)\n(deffeature un_used)",
             "un.used and un_used both normalize to un_used", 13),
            ("(deffeature bad.+name)",
             "schema name cannot be represented as a C key in declared schema scope: bad.+name",
             13),
        )
        for fragment, message, column in cases:
            with self.subTest(fragment=fragment):
                issues = check(args, directory=self.root, overrides={source.name: valid + fragment})
                self.assertEqual(len(issues), 1)
                issue = issues[0]
                self.assertEqual(issue.severity, "error")
                self.assertIn(message, issue.message)
                self.assertEqual(issue.location.file, str(source))
                self.assertEqual(issue.location.line, 3 + fragment.count("\n"))
                self.assertEqual(issue.location.column, column)
        self.assertFalse((self.root / "not-created").exists())
        self.assertEqual(source.read_text(encoding="utf-8"), "(assert nil)")

    def test_cli_and_editor_validate_instances_before_exposing_outputs(self):
        schema = "(deffeature board (defprop capacity i32 :required t :min 2))\n"
        global_const = "(defconst global-value 7)\n"
        valid = global_const + """\
(feature board :compatible board :enabled t :capacity 3
  (defconst node-only capacity)
  (feature-group child (assert (= node-only 3))))
""" + schema
        invalid = valid.replace(":capacity 3", ":capacity 1")
        self.assertEqual(self.run_cli(invalid), 1)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.run_cli(global_const), 0)
        header = self.output / "lizp_generated.h"
        baseline = header.read_bytes()
        self.assertEqual(self.run_cli(valid), 0)
        self.assertNotEqual(header.read_bytes(), baseline)
        baseline = header.read_bytes()
        self.assertEqual(self.run_cli(invalid), 1)
        self.assertEqual(header.read_bytes(), baseline)
        self.assertEqual(list(self.output.iterdir()), [header])
        args = [self.source.name, "--emit", "static", "--out-dir", "not-created"]
        self.assertEqual(check(args, directory=self.root, overrides={self.source.name: valid}), ())
        issues = check(args, directory=self.root)
        self.assertEqual(len(issues), 1)
        self.assertIn("value for property capacity violates :min", issues[0].message)
        self.assertEqual((issues[0].location.line, issues[0].location.column),
                         (2, invalid.splitlines()[1].index(" 1") + 2))
        self.assertFalse((self.root / "not-created").exists())
        self.assertEqual(self.source.read_text(encoding="utf-8"), invalid)

    def test_source_is_not_replaced_when_it_is_the_generated_header_path(self):
        self.output.mkdir()
        source = self.output / "lizp_generated.h"
        source.write_text("(defconst source 1)\n", encoding="utf-8")
        original = source.read_bytes()
        equivalent = self.output / ".." / self.output.name / "lizp_generated.h"
        with self.assertRaises(Diagnostic) as caught:
            analyze_static(equivalent, self.output / ".")
        self.assertIn("would replace its source file", caught.exception.message)
        self.assertEqual(source.read_bytes(), original)

    def test_source_alias_with_case_change_is_not_replaced_on_case_insensitive_fs(self):
        self.output.mkdir()
        source = self.output / "LIZP_GENERATED.H"
        source.write_text("(defconst source 1)\n", encoding="utf-8")
        destination = self.output / "lizp_generated.h"
        try:
            same_file = source.samefile(destination)
        except OSError:
            same_file = False
        if not same_file:
            self.skipTest("filesystem is case-sensitive")

        original = source.read_bytes()
        with self.assertRaises(Diagnostic) as caught:
            analyze_static(source, self.output)
        self.assertIn("would replace its source file", caught.exception.message)
        self.assertEqual(source.read_bytes(), original)

    def test_output_directory_with_symlink_and_parent_component_is_atomic(self):
        source = self.root / "input.lizp"
        source.write_text("(defconst answer 42)\n", encoding="utf-8")
        target = self.root / "actual" / "sub"
        target.mkdir(parents=True)
        link = self.root / "link"
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"directory symlinks are unavailable: {exc}")
        output_arg = link / ".." / "out"
        with contextlib.redirect_stderr(io.StringIO()):
            result = main([str(source), "--emit", "static", "--out-dir", str(output_arg)])
        self.assertEqual(result, 0)
        generated = self.root / "actual" / "out" / "lizp_generated.h"
        self.assertTrue(generated.is_file())
        self.assertIn(b"#define LZ_STATIC_GLOBAL_VALUE_answer (42LL)", generated.read_bytes())

    def test_identity_check_io_error_fails_before_source_read(self):
        source = self.root / "input.lizp"
        source.write_text("(defconst answer 42)\n", encoding="utf-8")
        self.output.mkdir()
        destination = self.output / "lizp_generated.h"
        destination.write_text("existing output\n", encoding="ascii")
        failure = OSError(errno.EIO, "injected identity failure")
        with patch("frontends.lizp.static_build.Path.samefile", side_effect=failure):
            with patch("frontends.lizp.static_build.read_source") as read_source:
                with contextlib.redirect_stderr(io.StringIO()):
                    try:
                        result = main([
                            str(source), "--emit", "static", "--out-dir", str(self.output),
                        ])
                    except SystemExit as exc:
                        result = exc.code
                self.assertEqual(result, 1)
                read_source.assert_not_called()
        with patch("frontends.lizp.static_build.Path.samefile", side_effect=failure):
            with patch("frontends.lizp.static_build.read_source") as read_source:
                issues = check(
                    ["input.lizp", "--emit", "static", "--out-dir", "out"],
                    directory=self.root,
                    overrides={"input.lizp": "(defconst answer 42)"},
                )
                self.assertEqual(issues[0].severity, "error")
                read_source.assert_not_called()
        self.assertEqual(destination.read_text(encoding="ascii"), "existing output\n")

    def test_readlink_io_error_fails_before_atomic_replacement(self):
        target = self.root / "actual" / "sub"
        target.mkdir(parents=True)
        link = self.root / "link"
        link.symlink_to(target, target_is_directory=True)
        source = self.root / "out" / "lizp_generated.h"
        source.parent.mkdir()
        source.write_text("(defconst source 7)\n", encoding="utf-8")
        original = source.read_bytes()
        failure = OSError(errno.EIO, "injected readlink failure")

        with patch("os.readlink", side_effect=failure) as readlink:
            with patch("frontends.lizp.static_build.os.replace") as replace:
                with contextlib.redirect_stderr(io.StringIO()):
                    try:
                        result = main([
                            str(source), "--emit", "static",
                            "--out-dir", str(link / ".." / "out"),
                        ])
                    except SystemExit as exc:
                        result = exc.code
        self.assertEqual(result, 1)
        self.assertTrue(readlink.called)
        replace.assert_not_called()
        self.assertEqual(source.read_bytes(), original)

    def test_missing_directory_before_parent_is_rejected_without_source_loss(self):
        source = self.root / "lizp_generated.h"
        source.write_text("(defconst source 7)\n", encoding="utf-8")
        original = source.read_bytes()
        output_dir = self.root / "missing" / ".."

        with patch("frontends.lizp.static_build.read_source") as read_source:
            with patch("frontends.lizp.static_build.os.replace") as replace:
                with contextlib.redirect_stderr(io.StringIO()):
                    try:
                        result = main([
                            str(source), "--emit", "static", "--out-dir", str(output_dir),
                        ])
                    except SystemExit as exc:
                        result = exc.code
            read_source.assert_not_called()
        self.assertEqual(result, 1)
        replace.assert_not_called()
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse((self.root / "missing").exists())

        issues = check(
            ["lizp_generated.h", "--emit", "static", "--out-dir", "missing/.."],
            directory=self.root,
            overrides={"lizp_generated.h": "(defconst source 7)"},
        )
        self.assertEqual(issues[0].severity, "error")
        self.assertIn("cannot contain '..' after a nonexistent", issues[0].message)
        self.assertFalse((self.root / "missing").exists())

    def test_symlink_loop_identity_errors_return_cli_and_editor_diagnostics(self):
        source_loop = self.root / "source-loop.lizp"
        output_loop = self.root / "output-loop"
        original_stat = Path.stat

        def fail_source_loop(path, *args, **kwargs):
            if path == source_loop:
                raise OSError(errno.ELOOP, "injected symlink loop")
            return original_stat(path, *args, **kwargs)

        with patch("pathlib.Path.stat", fail_source_loop):
            with contextlib.redirect_stderr(io.StringIO()):
                try:
                    result = main([
                        str(source_loop), "--emit", "static", "--out-dir", str(self.output),
                    ])
                except SystemExit as exc:
                    result = exc.code
        self.assertEqual(result, 1)

        def fail_output_loop(path, *args, **kwargs):
            if str(path).startswith(str(output_loop)):
                raise OSError(errno.ELOOP, "injected symlink loop")
            return original_stat(path, *args, **kwargs)

        with patch("pathlib.Path.stat", fail_output_loop):
            issues = check(
                ["input.lizp", "--emit", "static", "--out-dir", str(output_loop)],
                directory=self.root,
                overrides={"input.lizp": "(defconst answer 42)"},
            )
        self.assertEqual(issues[0].severity, "error")
        self.assertIn("cannot inspect static output path", issues[0].message)

        with patch("pathlib.Path.resolve", side_effect=RuntimeError("injected symlink loop")):
            with self.assertRaises(Diagnostic) as caught:
                write_static_header(self.output, (("lizp_generated.h", "", "ascii"),), self.source)
        self.assertIn("cannot resolve static output directory", caught.exception.message)

    def test_editor_analysis_uses_unsaved_source_without_writing(self):
        issues = check(
            ["absent.lizp", "--emit", "static", "--out-dir", "not-created"],
            directory=self.root,
            overrides={"absent.lizp": "(defconst unsaved 3)"},
        )
        self.assertEqual(issues, ())
        self.assertFalse((self.root / "not-created").exists())
        bad = check(
            ["absent.lizp", "--emit", "static", "--out-dir", "not-created"],
            directory=self.root,
            overrides={"absent.lizp": "(defconst broken (/ 1 0))"},
        )
        self.assertEqual(bad[0].severity, "error")
        self.assertFalse((self.root / "not-created").exists())
        generated_source = self.root / "lizp_generated.h"
        generated_source.write_text("(defconst source 1)", encoding="utf-8")
        conflict = check(
            ["lizp_generated.h", "--emit", "static", "--out-dir", "."],
            directory=self.root,
            overrides={"lizp_generated.h": "(defconst source 1)"},
        )
        self.assertEqual(conflict[0].severity, "error")
        self.assertIn("would replace its source file", conflict[0].message)
        self.assertEqual(generated_source.read_text(encoding="utf-8"), "(defconst source 1)")

    def test_static_requires_only_explicit_source_and_output_directory(self):
        self.assertEqual(self.run_cli("(defconst x t)", "--grant", "1"), 2)
        self.assertFalse(self.output.exists())

    def require_cc(self):
        compiler = shutil.which("cc")
        if compiler is None:
            self.skipTest("cc is unavailable")
        return compiler


if __name__ == "__main__":
    unittest.main()
