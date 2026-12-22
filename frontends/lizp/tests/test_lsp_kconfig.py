"""Static editor acceptance tests, including real stdio protocol requests."""

import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

from frontends.lizp.analysis import check_static, inspect_static
from frontends.lizp.lsp.context import Command, Contexts, StaticComposition, load
from frontends.lizp.lsp.tests.test_server import Client, uri
from frontends.lizp.static_diagnostics import bounded_text
from frontends.lizp.static_kconfig import completion_prefix


def record(kind, value):
    return {"type": kind, "state": "resolved", "value": value}


class StaticEditorTests(unittest.TestCase):
    def test_completion_uses_static_expression_positions(self):
        cases = {
            "(defvar n KCONFIG.Lo": True,
            "(let ((x kconfig.Lo": True,
            "(defprop p bool :default kconfig.Lo": True,
            "(feature f :enabled kconfig.Lo": True,
            "(feature f :property kconfig.Lo": True,
            "(format \"{}\" kconfig.Lo": True,
            "(assert t :message kconfig.Lo": True,
            "(defconst kconfig.Lo": False,
            "(deffeature kconfig.Lo": False,
            "(deffeature s :extends kconfig.Lo": False,
            "(feature f :compatible kconfig.Lo": False,
            "(feature f :label kconfig.Lo": False,
            "(defprop p kconfig.Lo": False,
            "(defvar v 1 :type kconfig.Lo": False,
            "(dotimes (i kconfig.Lo": False,
            "(let ((kconfig.Lo": False,
            "(setf kconfig.Lo": False,
            "(kconfig.Lo": False,
            "'(defvar n kconfig.Lo": False,
            "(format kconfig.Lo": False,
            '"kconfig.Lo': False,
            "; kconfig.Lo": False,
        }
        for prefix, expected in cases.items():
            with self.subTest(prefix=prefix):
                self.assertEqual(completion_prefix(prefix, len(prefix)),
                                 ("Lo", len(prefix)) if expected else None)

    def test_context_identity_and_nearest_ordinary_command(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            app = root / "app"
            source = app / "source.lizp"
            near, far = app / "build", root / "build"
            for build in (near, far):
                build.mkdir(parents=True)
                row = {"directory": str(build), "sources": [str(source)],
                       "out_dir": str(build / "out")}
                database = build / "lizp_commands.json"
                database.write_text(json.dumps({
                    "version": 1, "commands": [{"directory": str(build),
                                                "arguments": [], "inputs": [str(source)]}],
                    "static_compositions": [dict(row, kconfig=value)
                                            for value in (None, "", "relative", "/nul\0path", "/bad\udc80")]
                    + [row, dict(row, out_dir=str(build / "." / "out") + "/../out")]}))
                entries, problems = load(str(database))
                self.assertEqual([type(entry) for entry in entries], [Command, StaticComposition])
                self.assertEqual(len(problems), 6)
            contexts, _ = Contexts().commands_for(str(source))
            self.assertEqual([(type(item), item.directory) for item in contexts],
                             [(Command, str(near)), (StaticComposition, str(near)),
                              (StaticComposition, str(far))])
        self.assertEqual(bounded_text("dir\udc80", 32), r"dir\u{DC80}")

    def test_scalar_and_graph_declaration_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "test.lizp"
            text = """\
(defvar variable 1)
(setf variable 8)
(defconst captured variable)
(let ((local captured)) (dotimes (index 2) (assert (= local 8))))
"""
            for tail in ("", """
(deffeature service
  (defprop prop i32 :default 5)
  (defconst alias prop))
(feature first :compatible service)
(feature second :compatible service :prop 9)
"""):
                result = inspect_static([source], directory=root, output_dir="not-created",
                                        overrides={str(source): text + tail})
                self.assertEqual(result.issues, ())

                def declarations(name):
                    offset = (text + tail).index(name)
                    return [fact for fact in result.references if fact.span.start == offset]

                for name, values in (("variable", [1]), ("captured", [8]), ("local", [8]),
                                     ("index", [0, 1])):
                    self.assertEqual([fact.value for fact in declarations(name)], values)
                if tail:
                    for name in ("prop", "alias"):
                        facts = declarations(name) if name == "alias" else [
                            fact for fact in result.references
                            if fact.span.start == (text + tail).index("prop i32")]
                        self.assertEqual([fact.value for fact in facts], [5, 9])
                        self.assertNotEqual(facts[0].instance, facts[1].instance)

    def test_read_only_index_does_not_change_compiler_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "file.lizp"
            path.write_text("(defvar level 1) (setf level 8)\n"
                            "(assert (= level 9) :message (format \"{}\" (/ 1 0)))")
            kwargs = dict(directory=root, output_dir="not-created")
            expected = check_static([path], **kwargs)
            result = inspect_static([path], **kwargs)
            self.assertEqual(result.issues, expected)
            issue, = result.issues
            self.assertIn("static assertion failed", issue.message)
            self.assertIn("division by zero", issue.message)
            self.assertTrue(any(label == "Assertion message failed here" for _, label in issue.related))
            self.assertFalse((root / "not-created").exists())


@unittest.skipUnless(importlib.util.find_spec("pygls"), "pygls is not installed")
class LspKconfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.app = self.root / "app.lizp"
        self.app.write_text("(assert nil)")  # neither disk nor staged text should win
        self.client = Client()
        self.addCleanup(self.close_client)

    def close_client(self):
        self.client.close()
        self.assertEqual(self.client.process.returncode, 0)
        self.assertNotIn("Traceback", self.client.stderr)
        self.assertNotIn("must not be logged", self.client.stderr)

    def build(self, name, level, *, sources=None, kconfig=True):
        directory = self.root / f"build-{name}"
        directory.mkdir()
        out = directory / "generated"
        config = directory / "snapshot.json"
        database = directory / "lizp_commands.json"
        row = {"directory": str(directory), "out_dir": str(out),
               "sources": list(map(str, sources or (self.app,)))}
        if kconfig:
            row["kconfig"] = str(config)
            self.snapshot(config, level, extra={f"ONLY_{name.upper()}": record("int", level)})
        self.database(database, row)
        return config, database, row

    @staticmethod
    def database(path, row):
        path.write_text(json.dumps({"version": 1, "commands": [], "static_compositions": [row]}))

    @staticmethod
    def snapshot(path, level, *, extra=None):
        path.write_text(json.dumps({
            "version": 1, "configuration": {"board": "same-board"},
            "symbols": {"LOG_DEFAULT_LEVEL": record("int", level), "OFF": record("bool", False),
                        "ZERO": record("hex", 0), "EMPTY": record("string", ""),
                        "MASK": record("hex", 10), "MiXeD": record("string", "opaque <data>"),
                        "REDACTED": {"type": "string", "state": "unavailable", "reason": "redacted"},
                        "UNSUPPORTED": {"type": "tristate", "state": "unsupported"},
                        **(extra or {})}}))

    def request_at(self, method, path, text, match, *, after=False):
        before, mark, _ = text.partition(match)
        self.assertTrue(mark)
        if after:
            before += mark
        lines = before.split("\n")
        return self.client.request(f"textDocument/{method}", {
            "textDocument": {"uri": uri(path)},
            "position": {"line": len(lines) - 1, "character": len(lines[-1].encode("utf-16-le")) // 2},
        })

    def hover(self, path, text, match):
        reply = self.request_at("hover", path, text, match)
        self.assertIsNotNone(reply, match)
        self.assertEqual(reply["contents"]["kind"], "plaintext")
        return reply["contents"]["value"]

    def test_two_builds_refresh_atomic_replace_remove_and_restore_unsaved_override(self):
        initial = self.root / "initial.lizp"
        initial.write_text("(defvar level 99)")
        qemu, qdb, qrow = self.build("qemu", 3, sources=(initial, self.app))
        dk, _, drow = self.build("dk", 4, sources=(initial, self.app))
        initial_text = "(defvar level kconfig.LOG_DEFAULT_LEVEL)"
        app = '(defconst before level)\n(setf level 8)\n(defconst after\n  (let ((s "😀")) level))'
        self.client.open(initial, initial_text)
        self.client.open(self.app, app)

        def values(token_match, expected):
            sections = self.hover(self.app, app, token_match).split("\n\n")
            self.assertEqual(len(sections), len(expected))
            for section, (name, value) in zip(sections, expected.items()):
                self.assertIn(f"build-{name}/generated", section)
                self.assertIn("same-board", section)
                self.assertIn(f"level: type.i32 = {value}\n", section)

        values("level)", {"dk": 4, "qemu": 3})
        values("level))", {"dk": 8, "qemu": 8})
        reference = self.hover(initial, initial_text, "kconfig.LOG_DEFAULT_LEVEL")
        self.assertIn("kconfig.LOG_DEFAULT_LEVEL (CONFIG_LOG_DEFAULT_LEVEL): Kconfig int → type.i32", reference)

        replacement = qemu.with_suffix(".new")
        self.snapshot(replacement, 5)
        info = qemu.stat()
        os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
        replacement.replace(qemu)
        values("level)", {"dk": 4, "qemu": 5})
        self.assertEqual(info.st_mtime_ns, qemu.stat().st_mtime_ns)

        # Disappearance and reappearance must publish without a document request.
        saved = qemu.with_suffix(".saved")
        qemu.rename(saved)
        failure, = self.client.wait_diagnostics(uri(self.app),
                                                 lambda ds: any(d.get("code") == "kconfig-unavailable" for d in ds))
        self.assertIn(str(qemu), failure["message"])
        self.assertIn("build-qemu", failure["message"])
        values("level)", {"dk": 4})
        saved.rename(qemu)
        self.client.wait_diagnostics(uri(self.app), lambda ds: ds == [])
        values("level)", {"dk": 4, "qemu": 5})

        # A malformed record is isolated and clears the disappeared context.
        self.database(qdb, dict(qrow, kconfig="relative.json"))
        values("level)", {"dk": 4})
        self.client.notify("textDocument/didClose", {"textDocument": {"uri": uri(initial)}})
        values("level)", {"dk": 99})
        # Reopen and modify an override without a save; both are observed.
        self.client.open(initial, initial_text)
        values("level)", {"dk": 4})
        self.client.change(initial, "(defvar level (+ kconfig.LOG_DEFAULT_LEVEL 2))")
        values("level)", {"dk": 6})
        self.assertTrue(dk.is_file())
        for row in (qrow, drow):
            self.assertFalse(Path(row["out_dir"]).exists())

    def test_completion_union_exact_case_and_broken_snapshot(self):
        qemu, _, _ = self.build("qemu", 3)
        _, _, _ = self.build("dk", 4)
        app = '(defvar n (let ((s "😀")) KCONFIG.MiXeD))\n; kconfig.Z\n(defconst s "kconfig.O")'
        self.client.open(self.app, app)
        self.assertIn('resolved: "opaque <data>"', self.hover(self.app, app, "KCONFIG.MiXeD"))
        entries = self.request_at("completion", self.app, app, "KCONFIG.", after=True)
        self.assertEqual([entry["label"] for entry in entries],
                         ["EMPTY", "LOG_DEFAULT_LEVEL", "MASK", "MiXeD", "OFF", "ONLY_DK", "ONLY_QEMU", "ZERO"])
        self.assertIn("build-dk", entries[0]["detail"])
        self.assertIn("build-qemu", entries[0]["detail"])
        self.assertNotIn("build-qemu", entries[5]["detail"])
        items = self.request_at("completion", self.app, app, "KCONFIG.Mi", after=True)
        item, = items
        self.assertEqual(item["textEdit"]["newText"], "MiXeD")
        self.assertEqual(item["textEdit"]["range"]["end"]["character"],
                         len(app.split("MiXeD")[0].encode("utf-16-le")) // 2 + 5)
        for token in ("; kconfig.", '"kconfig.'):
            self.assertEqual(self.request_at("completion", self.app, app, token, after=True), [])
        self.client.change(self.app, "(defvar n kconfig.mi")
        self.assertEqual(self.request_at("completion", self.app, "(defvar n kconfig.mi", "kconfig.mi", after=True), [])
        self.client.change(self.app, app, version=3)
        qemu.write_text('{"secret": "must not be logged or diagnosed"')
        diagnostics = self.client.wait_diagnostics(uri(self.app), lambda ds: bool(ds))
        if not any(d.get("code") == "kconfig-unavailable" for d in diagnostics):
            diagnostics = self.client.wait_diagnostics(
                uri(self.app), lambda ds: any(d.get("code") == "kconfig-unavailable" for d in ds))
        self.assertNotIn("must not be logged", str(diagnostics))
        entries = self.request_at("completion", self.app, app, "KCONFIG.", after=True)
        self.assertNotIn("ONLY_QEMU", [entry["label"] for entry in entries])
        self.assertIn("configuration unavailable", self.hover(self.app, app, "KCONFIG.MiXeD"))

    def test_refresh_diagnostics_for_snapshot_and_closed_source_changes(self):
        fragment = self.root / "value.lizp"
        fragment.write_text("(defconst expected 3)")
        config, _, _ = self.build("dk", 3, sources=(fragment, self.app))
        app = "(assert (= kconfig.LOG_DEFAULT_LEVEL expected))"
        self.client.open(self.app, app)
        self.client.wait_diagnostics(uri(self.app), lambda ds: not ds)
        stamp = config.stat()
        self.snapshot(config, 4)
        os.utime(config, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.client.wait_diagnostics(uri(self.app), lambda ds: any(
            "static assertion failed" in d["message"] for d in ds))
        fragment.write_text("(defconst expected 4)")
        self.client.wait_diagnostics(uri(self.app), lambda ds: not ds)

        # A missing or invalid source must clear prior semantic values and
        # still allow snapshot completion while the fragment is being fixed.
        fragment.rename(fragment.with_suffix(".old"))
        self.client.wait_diagnostics(uri(fragment), lambda ds: any(
            d["severity"] == 1 and "value.lizp" in d["message"] for d in ds))
        entries = self.request_at("completion", self.app, app, "kconfig.LOG_", after=True)
        self.assertEqual([item["label"] for item in entries], ["LOG_DEFAULT_LEVEL"])
        self.client.open(fragment, "(defconst expected 4)")
        self.client.wait_diagnostics(uri(fragment), lambda ds: not ds)
        self.client.change(self.app, "(assert (= kconfig.LOG_DEFAULT_LEVEL")
        config.write_text("broken")
        diagnostics = self.client.wait_diagnostics(uri(self.app), lambda ds: (
            any(d.get("code") == "kconfig-unavailable" for d in ds)
            and any(d["source"] == "lizp" and "unclosed list" in d["message"] for d in ds)))
        self.assertFalse(any("static assertion failed" in d["message"] for d in diagnostics))

    def test_close_clears_overlay_but_republishes_missing_fragment(self):
        fragment = self.root / "missing.lizp"
        self.build("dk", 3, sources=(fragment, self.app))
        self.client.open(fragment, "(defconst configured 3)")
        app = "(assert (= kconfig.LOG_DEFAULT_LEVEL configured))"
        self.client.open(self.app, app)
        self.client.wait_diagnostics(uri(self.app), lambda ds: not ds)
        self.client.notify("textDocument/didClose", {"textDocument": {"uri": uri(fragment)}})
        self.client.wait_diagnostics(uri(fragment), lambda ds: any(
            "missing.lizp" in d["message"] and d["severity"] == 1 for d in ds))
        self.assertIsNone(self.request_at("hover", self.app, app, "configured"))

    def test_graph_values_repeated_fragments_and_lazy_message(self):
        part = self.root / "part.lizp"
        part.write_text("(setf level 100)")
        init = self.root / "init.lizp"
        init.write_text("(defvar level kconfig.LOG_DEFAULT_LEVEL)")
        part_text = "(setf level (+ 1 level))"
        self.build("dk", 3, sources=(init, part, part, self.app))
        app = """\
(deffeature service
  (defprop base i32 :required t)
  (defconst answer (+ base 1)))
(feature one :compatible service :label one :base level)
(feature two :compatible service :label two :base 9)
(defconst seen feat.one.answer)
(assert t :message (format "{}" (/ level 0)))
"""
        self.client.open(part, part_text)
        self.client.open(self.app, app)
        fragment = self.hover(part, part_text, "level))")
        self.assertIn("level: type.i32 = 3 (fragment #2)", fragment)
        self.assertIn("level: type.i32 = 4 (fragment #3)", fragment)
        member = self.hover(self.app, app, "feat.one.answer")
        self.assertIn("feat.one.answer: type.i32 = 6", member)
        prop = self.hover(self.app, app, "base 1")
        self.assertIn("base: type.i32 = 5 (instance at", prop)
        self.assertIn("base: type.i32 = 9 (instance at", prop)
        lazy = self.hover(self.app, app, "level 0")
        self.assertIn("level: type.i32 = not evaluated", lazy)
        self.assertNotIn("division by zero", str(self.client.diagnostics.get(uri(self.app))))

    def test_assertion_and_format_diagnostics_keep_related_original_locations(self):
        config, _, _ = self.build("dk", 3)
        app = """\
(deffeature service
  (defprop base i32 :required t)
  (assert (= kconfig.LOG_DEFAULT_LEVEL base) :message (format "{}" (/ 1 0))))
(feature test :compatible service :base 2)
"""
        self.client.open(self.app, app)
        failure, = self.client.wait_diagnostics(uri(self.app), lambda ds: bool(ds))
        self.assertIn("static assertion failed", failure["message"])
        self.assertIn("division by zero", failure["message"])
        self.assertEqual(failure["range"]["start"], {"line": 2, "character": 10})
        related = failure["relatedInformation"]
        self.assertEqual(sum(row["message"] == "Evaluated condition operand" for row in related), 2)
        self.assertTrue(any(row["message"] == "Feature instance"
                            and row["location"]["range"]["start"]["line"] == 3 for row in related))
        self.assertTrue(any(row["location"]["uri"] == uri(config) for row in related))
        self.assertTrue(any(row["message"] == "Assertion message failed here" for row in related))

        self.client.change(self.app, '(assert t :message (format "{:x}" kconfig.EMPTY))')
        failure, = self.client.wait_diagnostics(
            uri(self.app), lambda ds: any("format field" in d["message"] for d in ds))
        self.assertTrue(any(row["message"] == "Format template" for row in failure["relatedInformation"]))
        self.assertTrue(any(row["location"]["uri"] == uri(config) for row in failure["relatedInformation"]))

        for version, (name, state) in enumerate((
                ("REDACTED", "unavailable (redacted)"), ("UNSUPPORTED", "unsupported"),
                ("log_default_level", "unknown key")), 3):
            app = f"(assert t :message (format \"{{}}\" kconfig.{name}))"
            self.client.change(self.app, app, version)
            self.assertIn(state, self.hover(self.app, app, "kconfig."))

        app = '(assert nil :message (format "{:768}{}" kconfig.LOG_DEFAULT_LEVEL kconfig.MiXeD))'
        self.client.change(self.app, app, version=6)
        failure, = self.client.wait_diagnostics(uri(self.app), lambda ds: any(
            "format result exceeds" in d["message"] for d in ds))
        related = failure["relatedInformation"]
        self.assertTrue(any(row["message"] == "Format field argument"
                            and row["location"]["range"]["start"]["character"] == app.index("kconfig.MiXeD")
                            for row in related))
        self.assertTrue(any("CONFIG_MiXeD" in row["message"]
                            and row["location"]["uri"] == uri(config) for row in related))

        self.client.change(self.app, "(deffeature s (defprop p i32 :min kconfig.LOG_DEFAULT_LEVEL))\n"
                           "(feature x :compatible s :p 0)", version=7)
        failure, = self.client.wait_diagnostics(uri(self.app), lambda ds: any(
            "violates :min" in d["message"] for d in ds))
        self.assertTrue(any(row["message"] == "Property :min bound"
                            for row in failure["relatedInformation"]))
        self.assertTrue(any(row["location"]["uri"] == uri(config)
                            for row in failure["relatedInformation"]))

    def test_hover_groups_many_equivalent_loop_visits(self):
        self.build("dk", 3)
        app = "(defvar x 10) " + "(dotimes (i 16) " * 4 + "x))))"
        self.client.open(self.app, app)
        result = self.hover(self.app, app, "x))))")
        self.assertIn("x: type.i32 = 10", result)
        self.assertIn("65533 more", result)
        self.assertLess(len(result), 1024)

    def test_no_context_then_database_creation_and_removal(self):
        app = "(defvar n kconfig.LOG_DEFAULT_LEVEL)"
        self.client.open(self.app, app)
        self.client.wait_diagnostics(uri(self.app), lambda ds: any(
            d.get("code") == "kconfig-unavailable" for d in ds))
        _, database, row = self.build("dk", 3)
        self.client.wait_diagnostics(uri(self.app), lambda ds: not ds)
        self.assertIn("resolved: 3", self.hover(self.app, app, "kconfig."))
        database.rename(database.with_suffix(".old"))
        self.client.wait_diagnostics(uri(self.app), lambda ds: any(
            d.get("code") == "no-build-context" for d in ds))
        self.assertIsNone(self.request_at("hover", self.app, app, "kconfig."))
        self.assertFalse(Path(row["out_dir"]).exists())
