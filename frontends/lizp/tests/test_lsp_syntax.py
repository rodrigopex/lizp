"""Language-server syntax features and build context lookup; no pygls needed."""

import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from frontends.lizp.lsp.context import Contexts, candidates, load
from frontends.lizp.lsp.syntax import Lines, folding_ranges, outline, semantic_tokens, tree
from frontends.lizp.tests import lizp_sources

ROOT = Path(__file__).resolve().parents[3]
CLIMATE = """(interface 2)
(entry-abi :default 0 () void thread)
(entry-abi low-power 1 () void thread)
(entry-abi normal-power 2 () void thread)
(native device.temperature () i32 device_temperature :id 4 :effects inline-safe :binding adapter)
(import device)
(behavior climate
  (defvar reduced-power nil :type bool)
  (defvar fan nil :type bool)
  (defvar restart-delay 0 :type u32)
  (defentry-default () :returns void (device.temperature))
  (defentry low-power () :returns void (setf reduced-power t))
  (defentry normal-power () :returns void (setf reduced-power nil)))
"""


def kinds(text):
    return [(text[start:end], kind) for start, end, kind in semantic_tokens(text)]


class LinesTest(unittest.TestCase):
    def test_lsp_line_endings_only(self):
        lines = Lines("a\nb\r\nc\rd\x0ce f")
        self.assertEqual(lines.starts, [0, 2, 5, 7])
        self.assertEqual(lines.line_col(9), (3, "d\x0c"))
        self.assertEqual(lines.line_col(5), (2, ""))

    def test_end_of_file_and_clamping(self):
        lines = Lines("ab\n")
        self.assertEqual(lines.line_col(3), (1, ""))
        self.assertEqual(lines.line_col(99), (1, ""))
        self.assertEqual(lines.line_col(-1), (0, ""))


class SyntaxTest(unittest.TestCase):
    def test_semantic_token_classes(self):
        text = ("; c\n(behavior b :requires t (defvar x 0 :type u32)"
                " (+ x #x1F) (dev.read &zbus.chan.a) 'q nil)")
        self.assertEqual(kinds(text), [
            ("; c", "comment"), ("behavior", "keyword"), (":requires", "property"),
            ("t", "keyword"), ("defvar", "keyword"), ("0", "number"), (":type", "property"),
            ("u32", "type"), ("+", "operator"), ("#x1F", "number"), ("dev.read", "function"),
            ("&zbus.chan.a", "variable"), ("'", "macro"), ("nil", "keyword")])

    def test_head_position_decides_calls(self):
        self.assertEqual(kinds("(step n) (f step)"), [("step", "function"), ("f", "function")])
        self.assertEqual(kinds("(i32.max u32.min)"), [("i32.max", "type"), ("u32.min", "type")])

    def test_incomplete_text(self):
        text = "(behavior b\n  (defentry e ()\n    (dev.read"
        self.assertEqual([kind for _, kind in kinds(text)],
                         ["keyword", "keyword", "function"])
        self.assertEqual(folding_ranges(text), [(0, 2), (1, 2)])
        self.assertFalse(tree(text)[0].closed)
        self.assertEqual(tree(")) (a)")[0].start, 3)

    def test_folding_ranges(self):
        self.assertEqual(folding_ranges("(a\n (b c)\n (d\n  e))"), [(0, 3), (2, 3)])

    def test_outline_of_multi_entry_behavior(self):
        symbols = outline(CLIMATE)
        names = [(symbol.kind, symbol.name) for symbol in symbols]
        self.assertIn(("native", "device.temperature"), names)
        self.assertEqual(names[1], ("entry", "default"))
        behavior = [symbol for symbol in symbols if symbol.kind == "behavior"][0]
        self.assertEqual(behavior.name, "climate")
        self.assertEqual([(child.kind, child.name) for child in behavior.children], [
            ("variable", "reduced-power"), ("variable", "fan"), ("variable", "restart-delay"),
            ("entry", "default"), ("entry", "low-power"), ("entry", "normal-power")])
        self.assertEqual(CLIMATE[behavior.name_start:behavior.name_end], "climate")

    def test_outline_of_trait(self):
        text = (ROOT / "samples/zephyr/msleep/sleepy.lizp").read_text(encoding="utf-8")
        trait, = outline(text)
        self.assertEqual((trait.kind, trait.name), ("trait", "sleepy"))
        self.assertEqual([child.name for child in trait.children], ["app.duration", "app.remaining"])

    def test_every_repository_source_is_handled(self):
        for path in lizp_sources():
            text = path.read_text(encoding="utf-8")
            semantic_tokens(text)
            folding_ranges(text)
            outline(text)


class ContextTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.app = self.root / "app"
        self.app.mkdir()
        self.source = self.app / "policy.lizp"
        self.source.write_text("(behavior b)", encoding="utf-8")

    def write(self, directory, commands, version=1):
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "lizp_commands.json"
        path.write_text(json.dumps({"version": version, "commands": commands}), encoding="utf-8")
        return path

    def entry(self, *inputs, argument="x"):
        return {"directory": str(self.root), "arguments": [argument],
                "inputs": [str(path) for path in inputs]}

    def test_finds_build_and_sysbuild_directories(self):
        plain = self.write(self.app / "build", [])
        sysbuild = self.write(self.root / "build-sys" / "app", [])
        found = candidates(str(self.source), roots=[str(self.root)])
        self.assertEqual(found, [str(plain), str(sysbuild)])

    def test_stops_at_workspace_root_and_prefers_configured(self):
        outside = self.write(self.root / "build", [])
        configured = self.write(self.root / "elsewhere", [])
        self.assertEqual(candidates(str(self.source), roots=[str(self.app)]), [])
        self.assertEqual(candidates(str(self.source), roots=[str(self.root)]), [str(outside)])
        self.assertEqual(candidates(str(self.source), roots=[str(self.app)],
                                    configured=[str(self.root / "elsewhere")]), [str(configured)])

    def test_commands_reading_the_file_from_the_nearest_match(self):
        other = self.app / "other.lizp"
        self.write(self.app / "build", [self.entry(other)])
        self.write(self.root / "build", [self.entry(self.source, argument="a"),
                                         self.entry(other, self.source, argument="b")])
        contexts = Contexts()
        commands, problems = contexts.commands_for(str(self.source), roots=[str(self.root)])
        self.assertEqual([command.arguments for command in commands], [("a",), ("b",)])
        self.assertEqual(problems, [])

    def test_reload_after_change_and_validation(self):
        path = self.write(self.app / "build", [self.entry(self.source)])
        contexts = Contexts()
        self.assertEqual(len(contexts.commands_for(str(self.source))[0]), 1)
        time.sleep(0.01)
        self.write(self.app / "build", [{"directory": "relative", "arguments": [], "inputs": []},
                                        self.entry(self.source), self.entry(self.source)])
        os.utime(path, ns=(time.time_ns(), time.time_ns() + 1_000_000))
        commands, problems = contexts.commands_for(str(self.source))
        self.assertEqual(len(commands), 2)
        self.assertEqual(len(problems), 1)
        self.assertIn("command 0 is malformed", problems[0])

    def test_rejects_other_versions_and_bad_json(self):
        path = self.write(self.app / "build", [self.entry(self.source)], version=2)
        self.assertEqual(load(str(path))[0], ())
        self.assertIn("unsupported version 2", load(str(path))[1][0])
        path.write_text("{", encoding="utf-8")
        self.assertIn("cannot read", load(str(path))[1][0])

    def test_matches_through_symlinks(self):
        link = self.root / "link"
        link.symlink_to(self.app)
        self.write(self.app / "build", [self.entry(link / "policy.lizp")])
        commands, _ = Contexts().commands_for(str(self.source))
        self.assertEqual(len(commands), 1)


if __name__ == "__main__":
    unittest.main()
