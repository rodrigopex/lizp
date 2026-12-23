"""Static editor acceptance tests, including real stdio protocol requests."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from frontends.lizp.analysis import check_static, inspect_static
from frontends.lizp.lsp.context import Command, Contexts, StaticComposition, load
from frontends.lizp.lsp.syntax import schema_include_completion
from frontends.lizp.lsp.tests.test_server import Client, uri
from frontends.lizp.static_diagnostics import bounded_text
from frontends.lizp.static_kconfig import completion_prefix
from frontends.lizp.static_prelude import read_prelude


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
            "(progn (deffeature s :include kconfig.Lo": False,
            "(deffeature s :include base :extends kconfig.Lo": False,
            "(deffeature s :include :extends kconfig.Lo": False,
            "(deffeature s :extends :include kconfig.Lo": False,
            "(deffeature s :include :include kconfig.Lo": False,
            "(progn (deffeature s (progn (defprop p bool :default kconfig.Lo": True,
            "($deffeature kconfig.Lo": False,
            "($deffeature :include kconfig.Lo": False,
            "(deffeature :extends kconfig.Lo": False,
            "($deffeature s :include kconfig.Lo": False,
            "($deffeature s :include base :include kconfig.Lo": False,
            "($deffeature s :include :include kconfig.Lo": False,
            "($deffeature s :include (base ($refineprop p bool :default kconfig.Lo": False,
            "($deffeature s :include base ($refineprop kconfig.Lo": False,
            "($deffeature s :include base ($refineprop p kconfig.Lo": False,
            "($deffeature s :include base ($refineprop p bool :required kconfig.Lo": False,
            "($deffeature s :include base ($refineprop p bool :default :required :max kconfig.Lo": False,
            "($deffeature s :include base (progn ($refineprop p bool :default kconfig.Lo": True,
            "(feature f :compatible s :include kconfig.Lo": True,
            "(feature f :compatible kconfig.Lo": False,
            "(feature f :label kconfig.Lo": False,
            "(feature f :enabled :compatible kconfig.Lo": False,
            "(feature-group f :enabled :label kconfig.Lo": False,
            "(feature-group f (progn) :label kconfig.Lo": False,
            "(defprop p bool :default :required :max kconfig.Lo": False,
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

    def test_schema_header_completion_positions(self):
        for before, after, expected in (
            ("(deffeature demo ", ")", ""),
            ("(PrOgN (deffeature demo :INC", "LUDE base))", ":INCLUDE"),
            ("(deffeature demo :", ")", ":"),
            ("(deffeature demo :incl", "uded base)", None),
            ("(deffeature demo ", ":extends base)", None),
            ("(deffeature demo :extends ", "base)", None),
            ("(deffeature demo :include ", "base)", None),
            ("(deffeature demo (progn) :inc", ")", None),
            ("(progn ($deffeature demo :INC", "LUDE base))", ":INCLUDE"),
            ("($deffeature demo :include ", "base)", None),
            ("(feature demo :compatible base :inc", ")", None),
            ("(when nil (progn (deffeature demo :inc", ")))", None),
            ("(defconst x '(deffeature demo :inc", "))", None),
            ("(deffeature demo ; :inc", ")", None),
        ):
            with self.subTest(before=before, after=after):
                offset = len(before)
                text = before + after
                result = schema_include_completion(text, offset)
                self.assertEqual(None if result is None else text[slice(*result)], expected)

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
                    + [dict(row, tier=value) for value in (None, "", "template", ["templates"])]
                    + [row, dict(row, out_dir=str(build / "." / "out") + "/../out")]}))
                entries, problems = load(str(database))
                self.assertEqual([type(entry) for entry in entries], [Command, StaticComposition])
                self.assertEqual(len(problems), 10)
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

    def test_expansion_error_preserves_written_kconfig_hover(self):
        earlier = self.root / "earlier.lizp"
        earlier.write_text("(defconst a kconfig.LOG_DEFAULT_LEVEL)")
        _, database, row = self.build("diagnostics", 3, sources=(earlier, self.app))
        self.database(database, dict(row, prelude=True, prelude_revision=read_prelude().revision))
        text = """\
(defmacro forbidden () 1)
(defconst missing kconfig.UNKNOWN)
(deffeature s
  (defprop active bool :default kconfig.OFF)
  (defproperties (level u32 :default kconfig.MASK)))
"""
        self.client.open(earlier, earlier.read_text())
        self.client.open(self.app, text)
        issues = self.client.wait_diagnostics(
            uri(self.app), lambda ds: any("macro-tier" in d["message"] for d in ds))
        error, = issues
        self.assertIn("macro-tier", error["message"])
        self.assertIn("resolved: 3", self.hover(earlier, earlier.read_text(),
                                                "kconfig.LOG_DEFAULT_LEVEL"))
        self.assertIn("resolved: nil", self.hover(self.app, text, "kconfig.OFF"))
        self.assertIn("resolved: 10", self.hover(self.app, text, "kconfig.MASK"))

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

    def test_grouped_include_completion_and_diagnostics(self):
        schema = self.root / "schema.lizp"
        schema.write_text("(progn (deffeature base (progn (defprop include bool))))")
        self.build("dk", 3, sources=(self.app, schema))
        app = """\
(progn
  (deffeature child :include base)
  (feature node :compatible child :label n :include kconfig.OFF
    (progn (defconst copied include)))
  (assert (not feat.n.copied)))
"""
        self.client.open(self.app, app)
        self.assertIn("resolved: nil", self.hover(self.app, app, "kconfig.OFF"))
        item, = self.request_at("completion", self.app, app, ":inc", after=True)
        self.assertEqual(item["label"], ":include")
        self.assertEqual(item["textEdit"]["range"],
                         {"start": {"line": 1, "character": 20}, "end": {"line": 1, "character": 28}})
        self.assertEqual(self.request_at("completion", self.app, app, ":include kconfig", after=True), [])
        broken = app.replace(":include base", ":include base :include base")
        self.client.change(self.app, broken)
        error, = self.client.wait_diagnostics(
            uri(self.app), lambda ds: any("duplicate schema inclusion option" in d["message"] for d in ds))
        self.assertEqual(error["range"]["start"], {"line": 1, "character": 34})
        grouped = app.replace(":include base", ":include (base (include bool :default kconfig.OFF))")
        grouped = grouped.replace(":include kconfig.OFF", ":include nil")
        self.client.change(self.app, grouped)
        self.client.wait_diagnostics(uri(self.app), lambda ds: not ds)
        self.assertIn("resolved: nil", self.hover(self.app, grouped, "kconfig.OFF"))
        self.assertIn("OFF", [item["label"] for item in self.request_at(
            "completion", self.app, grouped, "kconfig.O", after=True)])

    def test_primitive_refinement_completion_and_cross_file_diagnostics(self):
        base = self.root / "schema.lizp"
        definition = "(deffeature kconfig.OFF (defprop level i32 :default 2 :min 1))"
        base.write_text(definition)
        snapshot, database, row = self.build("dk", 3, sources=(self.app, base))
        self.database(database, dict(row, prelude=False))
        app = "($deffeature child :include kconfig.OFF\n  ($refineprop level i32 :default kconfig.LOG_DEFAULT_LEVEL))"
        self.client.open(self.app, app)
        self.assertIn("resolved: 3", self.hover(self.app, app, "kconfig.LOG_DEFAULT_LEVEL"))
        self.assertIsNone(self.request_at("hover", self.app, app, "kconfig.OFF"))
        self.assertEqual(self.request_at("completion", self.app, app, "kconfig.O", after=True), [])
        item, = self.request_at("completion", self.app, app, ":inc", after=True)
        self.assertEqual(item["label"], ":include")
        unfinished = app.split("DEFAULT_LEVEL")[0]
        self.client.change(self.app, unfinished)
        item, = self.request_at("completion", self.app, unfinished, "kconfig.LOG_", after=True)
        self.assertEqual(item["label"], "LOG_DEFAULT_LEVEL")

        bad = app.replace("i32 :default kconfig.LOG_DEFAULT_LEVEL", "bool :default nil")
        self.client.change(self.app, bad)
        error, = self.client.wait_diagnostics(
            uri(self.app), lambda ds: any("cannot change type" in d["message"] for d in ds))
        self.assertEqual(error["range"]["start"], {"line": 1, "character": bad.splitlines()[1].index("bool")})
        related, = error["relatedInformation"]
        self.assertEqual(related["location"]["uri"], uri(base))
        self.assertEqual(related["location"]["range"]["start"],
                         {"line": 0, "character": definition.index("i32")})

        single = self.root / "combined.lizp"
        single.write_text(bad + "\n" + definition)
        compiler = Path(__file__).resolve().parents[3] / "tools/lizpc"
        cli = subprocess.run([sys.executable, "-B", str(compiler), str(single), "--emit", "static",
                              "--no-prelude", "--kconfig", str(snapshot), "--out-dir", row["out_dir"]],
                             capture_output=True, text=True)
        self.assertEqual(cli.returncode, 1, cli.stderr)
        self.assertIn(f"{single}:2:{bad.splitlines()[1].index('bool') + 1}: cannot change type", cli.stderr)
        self.assertIn(f"inherited declaration at {single}:3:{definition.index('i32') + 1}", cli.stderr)

        missing_name = "($deffeature :include kconfig.LOG_DEFAULT_LEVEL)"
        self.client.change(self.app, missing_name)
        error, = self.client.wait_diagnostics(
            uri(self.app), lambda ds: any("expected a literal simple or qualified schema name" in d["message"] for d in ds))
        self.assertEqual(error["range"]["start"], {"line": 0, "character": missing_name.index(":include")})
        self.assertIsNone(self.request_at("hover", self.app, missing_name, "kconfig.LOG_DEFAULT_LEVEL"))
        self.assertFalse(Path(row["out_dir"]).exists())

    def test_recorded_static_macro_tier_locations_and_incomplete_calls(self):
        defs = self.root / "macros.lizp"
        defs.write_text("(defmacro condition (value) `(if nil kconfig.Unknown ,value))\n")
        _, database, row = self.build("dk", 3, sources=(defs, self.app))
        self.database(database, dict(row, tier="templates"))
        app = "(assert (condition kconfig.OFF))"
        self.client.open(self.app, app)
        self.client.open(defs, defs.read_text())
        error, = self.client.wait_diagnostics(
            uri(self.app), lambda ds: any("unknown Kconfig symbol Unknown" in d["message"] for d in ds))
        self.assertEqual(error["range"], {
            "start": {"line": 0, "character": 8}, "end": {"line": 0, "character": 31},
        })
        self.assertTrue(any(r["message"] == "Generated syntax" and r["location"]["uri"] == uri(defs)
                            for r in error["relatedInformation"]))

        self.client.change(defs, "(defmacro condition (value) `(not ,value))")
        self.client.wait_diagnostics(uri(self.app), lambda ds: not ds)
        self.assertIn("resolved: nil", self.hover(self.app, app, "kconfig.OFF"))
        unfinished = "(assert (condition kconfig.O"
        self.client.change(self.app, unfinished)
        self.assertEqual(self.request_at("completion", self.app, unfinished, "kconfig.O", after=True), [])
        self.client.change(self.app, app)

        # Context refresh must honor a changed tier on the same configuration.
        self.database(database, row)
        self.client.wait_diagnostics(uri(defs), lambda ds: any(
            "defmacro requires templates or programmable" in d["message"] for d in ds))
        self.database(database, dict(row, tier="programmable"))
        self.client.wait_diagnostics(uri(defs), lambda ds: not ds)
        self.assertIn("resolved: nil", self.hover(self.app, app, "kconfig.OFF"))
        self.assertFalse(Path(row["out_dir"]).exists())

    def test_macro_budget_location_matches_cli_and_composition(self):
        defs = self.root / "defs.lizp"
        # An outer root emits siblings; each leaf is valid independently,
        # but their combined rewrites exceed the default local quota.
        definition = "(defmacro leaf () `t)\n(defmacro group () `(and " + "(leaf) " * 128 + "))\n"
        defs.write_text(definition)
        app = "(assert (group))\n"
        self.app.write_text(app)
        _, database, row = self.build("dk", 3, sources=(defs, self.app), kconfig=False)
        self.database(database, dict(row, tier="templates", prelude=False))
        self.client.open(self.app, app)
        message = "static macro local rewrite limit exceeded"
        error, = self.client.wait_diagnostics(uri(self.app), lambda ds: any(
            message in d["message"] for d in ds))
        self.assertEqual(error["range"], {
            "start": {"line": 0, "character": 8}, "end": {"line": 0, "character": 15},
        })
        self.assertTrue(any(r["message"] == "Limit reached here" and r["location"]["uri"] == uri(defs)
                            for r in error["relatedInformation"]))

        single = self.root / "combined.lizp"
        single.write_text(definition + app)
        tools = Path(__file__).resolve().parents[3] / "tools"
        options = ["--tier", "templates", "--no-prelude", "--out-dir", row["out_dir"]]
        for command, source, line in (
                ([tools / "lizpc", single, "--emit", "static"], single, 3),
                ([tools / "lizp_static_build.py", defs, self.app], self.app, 1)):
            with self.subTest(command=command[0]):
                cli = subprocess.run([sys.executable, "-B", *command, *options], capture_output=True, text=True)
                self.assertEqual(cli.returncode, 1, cli.stderr)
                self.assertIn(f"{source}:{line}:9: expansion-budget: {message}", cli.stderr)
                self.assertFalse((Path(row["out_dir"]) / "lizp_generated.h").exists())

        definition = """\
(defun churn (xs n)
  (if (= n 0) t (let ((y (cons 't xs))) (churn (cdr y) (- n 1)))))
""" + "(defmacro group () (churn '(" + "t " * 2200 + ") 20))\n"
        app = "(assert (group))\n"
        self.database(database, dict(row, tier="programmable", prelude=False))
        defs.write_text(definition)
        self.app.write_text(app)
        self.client.change(self.app, app)
        message = "static macro local value size limit exceeded"
        error, = self.client.wait_diagnostics(uri(self.app), lambda ds: any(
            message in d["message"] for d in ds))
        related, = (item for item in error["relatedInformation"] if item["message"] == "Limit reached here")
        start = {"line": 1, "character": 47}
        self.assertEqual(related["location"]["range"]["start"], start)
        self.assertEqual(related["location"]["uri"], uri(defs))
        single.write_text(definition + app)
        options = ["--tier", "programmable", "--no-prelude", "--out-dir", row["out_dir"]]
        for command, source, call_line, failing_source in (
                ([tools / "lizpc", single, "--emit", "static"], single, 4, single),
                ([tools / "lizp_static_build.py", defs, self.app], self.app, 1, defs)):
            with self.subTest(command=command[0]):
                cli = subprocess.run([sys.executable, "-B", *command, *options], capture_output=True, text=True)
                self.assertEqual(cli.returncode, 1, cli.stderr)
                self.assertIn(f"{source}:{call_line}:9: expansion-budget: {message} (at {failing_source}:2:48)",
                              cli.stderr)
                self.assertFalse((Path(row["out_dir"]) / "lizp_generated.h").exists())

    def test_recorded_helper_tier_and_located_error(self):
        defs = self.root / "defs.lizp"
        message = r"expected row\nnext\rvisible\ttext"
        defs.write_text(f'(defun check-row (x) (if (consp x) t (error x "{message}")))\n'
                        '(defmacro row (x) (check-row x))\n')
        _, database, row = self.build("dk", 3, sources=(defs, self.app), kconfig=False)
        self.database(database, dict(row, tier="programmable", prelude=False))
        self.client.open(defs, defs.read_text())
        self.client.open(self.app, "(assert (row bad))")
        error, = self.client.wait_diagnostics(
            uri(self.app), lambda ds: any(d.get("code") == "macro-error" for d in ds))
        self.assertEqual(error["message"].partition("\nBuild: ")[0], message)
        self.assertEqual(error["range"], {
            "start": {"line": 0, "character": 13}, "end": {"line": 0, "character": 16},
        })
        self.client.change(self.app, "(assert (row (valid)))")
        self.client.wait_diagnostics(uri(self.app), lambda ds: not ds)
        self.database(database, dict(row, tier="templates", prelude=False))
        self.client.wait_diagnostics(uri(defs), lambda ds: any(
            "defun requires programmable" in d["message"] for d in ds))
        self.assertFalse(Path(row["out_dir"]).exists())

    def test_recorded_structure_tier_and_syntax_location(self):
        defs = self.root / "record.lizp"
        defs.write_text("(defstruct row (syntax nil :type symbol))\n"
                        "(defmacro check-row (syntax)\n"
                        "  (let ((row (copy-row (make-row :syntax syntax))))\n"
                        '    (if (eq (row-syntax row) t) t (error (row-syntax row) "expected t"))))\n')
        _, database, row = self.build("dk", 3, sources=(defs, self.app), kconfig=False)
        self.database(database, dict(row, tier="programmable", prelude=False))
        source = "(assert (check-row bad))"
        self.app.write_text(source)
        self.client.open(defs)
        self.client.open(self.app, source)
        error, = self.client.wait_diagnostics(
            uri(self.app), lambda ds: any(d.get("code") == "macro-error" for d in ds))
        start = source.index("bad")
        self.assertEqual(error["range"], {
            "start": {"line": 0, "character": start}, "end": {"line": 0, "character": start + 3},
        })
        single = self.root / "combined.lizp"
        single.write_text(defs.read_text() + source)
        cli = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve().parents[3] / "tools/lizpc"),
                              str(single), "--emit", "static", "--tier", "programmable", "--no-prelude",
                              "--out-dir", row["out_dir"]], capture_output=True, text=True)
        self.assertEqual(cli.returncode, 1, cli.stderr)
        self.assertTrue(cli.stderr.startswith(f"{single}:5:{start + 1}: macro-error: expected t\n"),
                        cli.stderr)
        self.client.change(self.app, "(assert (check-row t))")
        self.client.wait_diagnostics(uri(self.app), lambda ds: not ds)
        self.database(database, dict(row, tier="templates", prelude=False))
        self.client.wait_diagnostics(uri(defs), lambda ds: any(
            "defstruct requires programmable" in d["message"] for d in ds))
        self.assertFalse(Path(row["out_dir"]).exists())

    def test_structure_duplicates_report_both_locations_in_cli_and_lsp(self):
        defs = self.root / "base.lizp"
        definitions = "(defstruct base\n  old\n  make\n  copy)\n"
        defs.write_text(definitions)
        _, database, row = self.build("dk", 3, sources=(defs, self.app), kconfig=False)
        self.database(database, dict(row, tier="programmable", prelude=False))
        self.client.open(defs)
        single = self.root / "combined.lizp"
        compiler = Path(__file__).resolve().parents[3] / "tools/lizpc"
        for version, (source, message, primary, first_file, first, label) in enumerate((
            ("(defstruct row\n  p)", "duplicate generated operation row-p",
             (1, 2), self.app, (0, 11), "First generated name"),
            ("(defstruct (child (:include base\n  (old nil)\n  (OLD t))))", "duplicate override old",
             (2, 3), self.app, (1, 3), "First slot override"),
            ("(defstruct (child (:include base))\n  old)", "duplicate slot old",
             (1, 2), defs, (1, 2), "First slot definition"),
            ("(defun base-old () t)", "duplicate structure operation base-old",
             (0, 7), defs, (1, 2), "First structure operation definition"),
            ("(defstruct (make (:include base)))", "duplicate generated operation make-make",
             (0, 12), defs, (2, 2), "Inherited slot declaration"),
            ("(defstruct (copy (:include base)))", "duplicate generated operation copy-copy",
             (0, 12), defs, (3, 2), "Inherited slot declaration"),
        ), 1):
            with self.subTest(message=message):
                if version == 1:
                    self.client.open(self.app, source)
                else:
                    self.client.change(self.app, source, version=version)
                error, = self.client.wait_diagnostics(
                    uri(self.app), lambda ds: any(message in item["message"] for item in ds))
                self.assertEqual(error["range"]["start"], {
                    "line": primary[0], "character": primary[1],
                })
                related, = error["relatedInformation"]
                self.assertEqual(related["message"], label)
                self.assertEqual(related["location"]["uri"], uri(first_file))
                self.assertEqual(related["location"]["range"]["start"], {
                    "line": first[0], "character": first[1],
                })
                single.write_text(definitions + source)
                cli = subprocess.run([sys.executable, "-B", str(compiler), str(single),
                                      "--emit", "static", "--tier", "programmable", "--no-prelude",
                                      "--out-dir", row["out_dir"]], capture_output=True, text=True)
                self.assertEqual(cli.returncode, 1, cli.stderr)
                app_line = len(definitions.splitlines()) + 1
                self.assertTrue(cli.stderr.startswith(
                    f"{single}:{primary[0] + app_line}:{primary[1] + 1}: "), cli.stderr)
                first_line = first[0] + (app_line if first_file == self.app else 1)
                self.assertIn(f"{message} (first at {single}:{first_line}:{first[1] + 1})", cli.stderr)
        self.assertFalse(Path(row["out_dir"]).exists())

    def test_prelude_helper_error_on_synthetic_list_targets_calling_fragment(self):
        self.close_client()
        root = Path(__file__).resolve().parents[3]
        dist = self.root / "compiler"
        for folder in ("frontends", "tools", "spec"):
            shutil.copytree(root / folder, dist / folder, ignore=shutil.ignore_patterns("__pycache__"))
        prelude = dist / "frontends/lizp/stdlib/prelude.lizp"
        prelude.write_text('(defun reject (x) (error x "bad rows"))\n'
                           '(defmacro defproperties (&rest rows) (reject rows))')
        self.client = Client(server=dist / "tools/lizp-lsp")
        other = self.root / "other.lizp"
        other.write_text("(assert t)")
        _, database, row = self.build("dk", 3, sources=(other, self.app), kconfig=False)
        manifest = subprocess.check_output(
            [sys.executable, "-B", "-m", "frontends.lizp.static_prelude"], cwd=dist, text=True)
        revision = json.loads(manifest)["revision"]
        self.database(database, dict(row, prelude=True, prelude_revision=revision))
        app = "(deffeature s\n  (defproperties))"
        self.app.write_text(app)
        cli = subprocess.run([sys.executable, "-B", str(dist / "tools/lizpc"), str(self.app),
                              "--emit", "static", "--out-dir", row["out_dir"],
                              "--prelude-revision", revision], capture_output=True, text=True)
        self.assertEqual(cli.returncode, 1, cli.stderr)
        self.assertTrue(cli.stderr.startswith(f"{self.app}:2:3: macro-error: bad rows\n"), cli.stderr)
        self.client.open(other)
        self.client.open(self.app, app)
        error, = self.client.wait_diagnostics(
            uri(self.app), lambda ds: any(d.get("code") == "macro-error" for d in ds))
        self.assertEqual(error["range"]["start"], {"line": 1, "character": 2})
        self.assertTrue(any(r["message"] == "Prelude expansion failed here"
                            and r["location"]["uri"] == uri(prelude)
                            for r in error["relatedInformation"]))
        self.assertFalse(self.client.diagnostics.get(uri(other)))

    def test_prelude_record_revision_and_snapshot_refresh_without_restart(self):
        self.close_client()
        root = Path(__file__).resolve().parents[3]
        dist = self.root / "compiler"
        for folder in ("frontends", "tools", "spec"):
            shutil.copytree(root / folder, dist / folder, ignore=shutil.ignore_patterns("__pycache__"))
        self.client = Client(server=dist / "tools/lizp-lsp")
        prelude = dist / "frontends/lizp/stdlib/prelude.lizp"
        app = ("(deffeature port (defproperties (level i32 :default kconfig.LOG_DEFAULT_LEVEL)))\n"
               "(feature p :compatible port :label p :enabled t)\n"
               "(assert (> feat.p.level 0))")
        self.client.open(self.app, app)
        diagnoses = self.client.wait_diagnostics(uri(self.app), lambda ds: any(
            d.get("code") == "kconfig-unavailable" for d in ds))
        unavailable, = [d for d in diagnoses if d.get("code") == "kconfig-unavailable"]
        self.assertEqual(unavailable["range"]["start"],
                         {"line": 0, "character": app.index("kconfig.LOG_DEFAULT_LEVEL")})
        config, database, row = self.build("qemu", 3)
        active = dict(row, tier="builtins", prelude=True, prelude_revision=read_prelude().revision)
        self.database(database, active)
        self.assertIn("resolved: 3", self.hover(self.app, app, "kconfig.LOG_DEFAULT_LEVEL"))

        # Change the compiler input, not the app or record; a pinned record
        # must stop analyzing until a configure publishes the new identity.
        data = prelude.read_bytes()
        previous = prelude.stat()
        prelude.write_bytes(data.replace(b"'defprop", b"'unbound"))
        os.utime(prelude, ns=(previous.st_atime_ns, previous.st_mtime_ns))
        self.client.wait_diagnostics(uri(self.app), lambda ds: any(
            "prelude revision mismatch" in d["message"] for d in ds))
        self.assertIsNone(self.request_at("hover", self.app, app, "kconfig.LOG_DEFAULT_LEVEL"))
        prelude.write_bytes(data)
        self.client.wait_diagnostics(uri(self.app), lambda ds: not ds)
        self.snapshot(config, 7)
        self.assertIn("resolved: 7", self.hover(self.app, app, "kconfig.LOG_DEFAULT_LEVEL"))

        unfinished = "(deffeature port (defproperties (level i32 :default kconfig.LOG"
        for tier in ("builtins", "templates", "programmable"):
            with self.subTest(tier=tier):
                self.database(database, dict(active, tier=tier))
                self.client.change(self.app, unfinished)
                items = self.request_at("completion", self.app, unfinished, "kconfig.LOG", after=True)
                self.assertEqual([item["label"] for item in items], ["LOG_DEFAULT_LEVEL"])
                self.database(database, dict(row, tier=tier, prelude=False))
                self.assertEqual(self.request_at("completion", self.app, unfinished,
                                                 "kconfig.LOG", after=True), [])
                self.client.change(self.app, app)
                self.client.wait_diagnostics(uri(self.app), lambda ds: any(
                    "defproperties" in d["message"] for d in ds))
                self.database(database, dict(active, tier=tier))
                self.client.wait_diagnostics(uri(self.app), lambda ds: not ds)
        self.assertFalse(Path(row["out_dir"]).exists())

    def test_hover_keeps_distinct_values_at_reused_macro_syntax(self):
        defs = self.root / "macros.lizp"
        macro = "(defmacro keep (v) `(let ((x ,v)) x))"
        defs.write_text(macro)
        _, database, row = self.build("dk", 3, sources=(defs, self.app))
        self.database(database, dict(row, tier="templates"))
        app = "(defconst first (keep 3))\n(defconst last (keep 5))"
        self.client.open(self.app, app)
        self.client.open(defs, macro)
        text = self.hover(defs, macro, "x))")
        self.assertIn("x: type.i32 = 3", text)
        self.assertIn("x: type.i32 = 5", text)
        self.assertIn(f"expansion at {self.app}:1:17, fragment #2", text)
        self.assertIn(f"expansion at {self.app}:2:16, fragment #2", text)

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
        for value in (5, 9):
            self.assertIn(f"base: type.i32 = {value} (instance at", prop)
        self.assertNotIn("expansion at", prop)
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
