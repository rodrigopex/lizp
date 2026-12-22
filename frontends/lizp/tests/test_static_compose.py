import importlib.util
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

from frontends.lizp.analysis import check, check_static
from frontends.lizp.lsp.context import Command, Contexts, StaticComposition, load
from frontends.lizp.reader import Diagnostic, Limits
from frontends.lizp.static_compose import COMBINED, HEADER, build, compose
from frontends.lizp.static_prelude import read_prelude


ROOT = Path(__file__).resolve().parents[3]
START = "(defvar count 1)\r\n; comment with λ and no final newline"
ADD = "(setf count (+ count 2))"
EXPORT = "(defconst result count)\r\n"


class CompositionTests(unittest.TestCase):
    def setUp(self):
        with_root = tempfile.TemporaryDirectory(prefix="lizp compose ")
        self.addCleanup(with_root.cleanup)
        self.root = Path(with_root.name).resolve()
        self.start = self.put("start.lizp", START)
        self.add = self.put("add one.lizp", ADD)
        self.export = self.put("export.lizp", EXPORT)
        self.sources = [self.start, self.add, self.add, self.export]
        self.out = self.root / "generated files"

    def put(self, name, text):
        source = self.root / name
        source.write_bytes(text.encode("utf-8"))
        return source

    def check_fragments(self, overrides=None):
        return check_static([path.name for path in self.sources], directory=self.root,
                            output_dir=self.out.name, overrides=overrides)

    def assert_result(self, value, c_type):
        # Verify the composed header through its public API, not private token names.
        with self.subTest(c_result=value):
            compiler = shutil.which("cc")
            if compiler is None:
                self.skipTest("cc is unavailable")
            source = f"""\
#include "lizp_generated.h"
_Static_assert(LZ_CONST_EXISTS(result), "missing result");
_Static_assert(LZ_CONST(result) == {value}, "wrong result");
_Static_assert(_Generic(LZ_CONST(result), {c_type}: 1, default: 0), "wrong type");
"""
            subprocess.run([compiler, "-std=c11", "-pedantic-errors", "-fsyntax-only",
                            "-I", str(self.out), "-x", "c", "-"],
                           input=source, text=True, check=True)

    def test_stages_exact_text_and_replays_as_ordinary_cli_input(self):
        combined = "\n".join((START, ADD, ADD, EXPORT))
        staged = compose(self.sources)
        self.assertEqual(staged.text, combined)
        self.assertEqual(
            [(part.source, combined[part.start:part.end],
              part.forms[0].span.source, part.forms[0].span.start) for part in staged.origins],
            [(str(path), text, str(path), 0)
             for path, text in zip(self.sources, (START, ADD, ADD, EXPORT))])
        self.assertEqual(self.check_fragments(), ())
        self.assertFalse(self.out.exists())

        self.assertEqual(build(self.sources, self.out), ())
        self.assertEqual((self.out / COMBINED).read_bytes(), combined.encode("utf-8"))
        header = (self.out / HEADER).read_bytes()
        self.assert_result(5, "long long")
        replay = self.root / "replay"
        subprocess.run([sys.executable, "-B", str(ROOT / "tools/lizpc"), str(self.out / COMBINED),
                        "--emit", "static", "--out-dir", str(replay)], check=True)
        self.assertEqual(header, (replay / HEADER).read_bytes())
        self.assertEqual(build(self.sources, self.out), ())
        self.assertEqual((self.out / COMBINED).read_bytes(), combined.encode("utf-8"))
        self.assertEqual((self.out / HEADER).read_bytes(), header)
        self.assertEqual(sorted(path.name for path in self.out.iterdir()), [COMBINED, HEADER])

    def test_reader_does_not_join_incomplete_forms_or_prefixes(self):
        start = "; λ\r\n"
        for left, right, message in (("(+ 1", "2)", "unclosed list"),
                                     ("'", "count", "missing prefix operand")):
            with self.subTest(left=left):
                self.put(self.add.name, start + left)
                self.put(self.export.name, right)
                issue, = self.check_fragments()
                self.assertIn(message, issue.message)
                self.assertEqual((issue.location.file, issue.location.line, issue.location.column,
                                  issue.location.start), (str(self.add), 2, 1, len(start)))
                with self.assertRaisesRegex(Diagnostic, message):
                    build(self.sources, self.out)
                self.assertFalse(self.out.exists())

    def test_invalid_utf8_is_located_in_its_own_fragment(self):
        self.add.write_bytes("; λ\r\n;".encode("utf-8") + b"\xFF")
        issue, = self.check_fragments()
        self.assertIn("valid UTF-8", issue.message)
        self.assertEqual((issue.location.file, issue.location.line, issue.location.column,
                          issue.location.start), (str(self.add), 2, 2, len("; λ\r\n;")))

    def test_semantic_failure_publishes_only_combined_with_original_related_locations(self):
        self.put(self.add.name, "(defconst test-key 1)")
        self.put(self.export.name, "; λ\r\n(defconst test_key 3)")
        self.sources = [self.start, self.add, self.export]
        issue, = self.check_fragments()
        self.assertIn(f"first at {self.add}:1:1", issue.message)
        self.assertEqual((issue.location.file, issue.location.line, issue.location.column),
                         (str(self.export), 2, 1))
        with self.assertRaisesRegex(Diagnostic, "C normalization"):
            build(self.sources, self.out)
        self.assertTrue((self.out / COMBINED).is_file())
        self.assertFalse((self.out / HEADER).exists())
        replay, = check([str(self.out / COMBINED), "--emit", "static", "--out-dir", "replay"],
                        directory=self.root)
        self.assertEqual(replay.location.file, str(self.out / COMBINED))
        self.assertIn("C normalization", replay.message)

    def test_unsaved_override_applies_to_every_occurrence_and_writes_nothing(self):
        build(self.sources, self.out)
        snapshots = {path: (path.read_bytes(), path.stat().st_mtime_ns)
                     for path in (*self.sources, self.out / COMBINED, self.out / HEADER)}
        self.assertEqual(self.check_fragments({
            self.add.name: "(setf count (+ count 3))",
            self.export.name: "(assert (= count 7))",
        }), ())
        issue, = self.check_fragments({self.add.name: "\r\n(assert nil)"})
        self.assertIn("assertion failed", issue.message)
        self.assertEqual((issue.location.file, issue.location.start, issue.location.end),
                         (str(self.add), 10, 13))
        for path, snapshot in snapshots.items():
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), snapshot)
        missing = self.root / "new.lizp"
        self.assertEqual(check_static([missing], directory=self.root, output_dir="new-output",
                                      overrides={missing.name: "(defconst n 0)"}), ())
        self.assertFalse(missing.exists())
        self.assertFalse((self.root / "new-output").exists())

    def test_shared_static_analysis_resolves_features_and_attributes_all_fragments(self):
        self.put(self.start.name, "(defconst result feat.unit.size)")
        self.put(self.add.name, "(feature unit :compatible buffer :label unit :capacity 3)")
        self.put(self.export.name,
                 "(deffeature buffer (defprop capacity u32 :min 2) (defconst size (* capacity 4)))")
        self.sources = [self.start, self.add, self.export]
        build(self.sources, self.out)
        self.assert_result(12, "unsigned long")
        issue, = self.check_fragments({self.add.name: self.add.read_text().replace(" 3", " 1")})
        self.assertIn(f"bound at {self.export}:1:", issue.message)
        self.assertEqual(issue.location.file, str(self.add))

    def test_malformed_metadata_does_not_disable_ordinary_records(self):
        database = self.root / "lizp_commands.json"
        ordinary = {"directory": str(self.root), "arguments": [self.start.name],
                    "inputs": [str(self.start)]}
        valid = {"directory": str(self.root), "out_dir": str(self.out),
                 "sources": list(map(str, self.sources))}
        for bad in ({}, [dict(valid, sources=[]), dict(valid, sources=["relative.lizp"])],
                    [dict(valid, sources=["/bad\0file"]), dict(valid, sources=["/bad\ud800file"])]):
            with self.subTest(bad=bad):
                database.write_text(json.dumps({
                    "version": 1, "commands": [ordinary], "static_compositions": bad,
                }), encoding="utf-8")
                commands, problems = load(str(database))
                self.assertEqual(len(commands), 1)
                self.assertIsInstance(commands[0], Command)
                self.assertTrue(problems)

    def test_aggregate_utf8_bytes_and_separators_share_one_budget(self):
        source = self.put("size.lizp", ";λ")  # 3 bytes, 2 code points
        exact = replace(Limits(), source_bytes=7)
        self.assertEqual(compose([source, source], limits=exact).text, ";λ\n;λ")
        with self.assertRaisesRegex(Diagnostic, "source size limit") as caught:
            compose([source, source], limits=replace(exact, source_bytes=6))
        self.assertEqual(caught.exception.span.source, str(source))
        empty = self.put("empty.lizp", "")
        self.assertEqual(compose([source], limits=replace(exact, source_bytes=3)).text, ";λ")
        with self.assertRaisesRegex(Diagnostic, "source size limit"):
            compose([source, empty], limits=replace(exact, source_bytes=3))

    def test_aggregate_ast_nodes_charge_prefix_expansion(self):
        source = self.put("prefix.lizp", "'x")  # list, inserted quote symbol, operand
        other = self.put("three.lizp", "(a b)")
        exact = replace(Limits(), ast_nodes=6)
        self.assertEqual(len(compose([source, other], limits=exact).origins), 2)
        with self.assertRaisesRegex(Diagnostic, "AST node limit") as caught:
            compose([source, other], limits=replace(exact, ast_nodes=5))
        self.assertEqual((caught.exception.span.source, caught.exception.span.column), (str(other), 4))

    def test_rejects_hardlinks_to_any_input_and_between_outputs(self):
        self.out.mkdir()
        for name, source in ((COMBINED, self.add), (HEADER, self.export)):
            with self.subTest(name=name):
                alias = self.out / name
                os.link(source, alias)
                try:
                    with self.assertRaisesRegex(Diagnostic, "would replace its source file"):
                        build(self.sources, self.out)
                    self.assertTrue(alias.samefile(source))
                    self.assertEqual(alias.read_bytes(), source.read_bytes())
                finally:
                    alias.unlink()
        combined = self.out / COMBINED
        combined.write_bytes(b"prior")
        os.link(combined, self.out / HEADER)
        with self.assertRaisesRegex(Diagnostic, "outputs alias"):
            build(self.sources, self.out)
        self.assertEqual(combined.read_bytes(), b"prior")

    def test_header_publication_failure_preserves_last_header_and_cleans_temporary(self):
        build(self.sources, self.out)
        old_header = (self.out / HEADER).read_bytes()
        self.put(self.add.name, "(setf count (+ count 7))")
        real_replace = os.replace

        def fail_header(source, destination):
            if destination.name == HEADER:
                raise OSError("injected header replacement failure")
            return real_replace(source, destination)

        with patch("frontends.lizp.static_build.os.replace", side_effect=fail_header):
            with self.assertRaisesRegex(OSError, "injected header replacement failure"):
                build(self.sources, self.out)
        self.assertIn(b"(+ count 7)", (self.out / COMBINED).read_bytes())
        self.assertEqual((self.out / HEADER).read_bytes(), old_header)
        self.assertEqual(sorted(path.name for path in self.out.iterdir()), [COMBINED, HEADER])


@unittest.skipUnless(shutil.which("cmake") and shutil.which("cc"), "CMake and a C compiler required")
class CMakeCompositionTests(unittest.TestCase):
    def exercise_build(self, generator):
        with tempfile.TemporaryDirectory(prefix="lizp cmake ") as temp:
            root = Path(temp).resolve()
            work = root / "build"
            out = work / "generated files"
            sources = ["start.lizp", "add one.lizp", "add one.lizp", "export.lizp"]
            for name, text in zip(sources, (START, ADD, ADD, EXPORT)):
                (root / name).write_bytes(text.encode("utf-8"))
            (root / "mul.lizp").write_text("(setf count (* count 10))", encoding="utf-8")
            (root / "ordinary.lizp").write_text("(defconst ordinary 1)", encoding="utf-8")
            work.mkdir()
            (work / "add one.lizp").write_text("(setf count 99)", encoding="utf-8")
            (root / "main.c").write_text(
                '#include <stdio.h>\n#include "lizp_generated.h"\n'
                'int main(void) { printf("%lld\\n", LZ_CONST(result)); return 0; }\n', encoding="ascii")
            (root / "CMakeLists.txt").write_text(f"""\
cmake_minimum_required(VERSION 3.20)
project(standalone C)
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)
include("{ROOT.as_posix()}/cmake/bvm_lizp_static.cmake")
set(APP standalone CACHE STRING "")
set(APP_OUT "generated files" CACHE STRING "")
option(USE_STATIC "Build the standalone app" ON)
if(USE_STATIC)
    add_executable(${{APP}} main.c)
    set(sources "${{ORDER}}" CACHE STRING "" FORCE)
    set(previous "cache-value" CACHE STRING "" FORCE)
    set(items "cache-value" CACHE STRING "" FORCE)
    bvm_lizp_static(${{APP}} OUT_DIR "${{APP_OUT}}" SOURCES "${{sources}}")
endif()
bvm_lizpc(OUTPUT "${{CMAKE_CURRENT_BINARY_DIR}}/ordinary/lizp_generated.h"
          ARGS "{root.as_posix()}/ordinary.lizp" --emit static
               --out-dir "${{CMAKE_CURRENT_BINARY_DIR}}/ordinary"
          INPUTS ordinary.lizp)
add_custom_target(ordinary ALL DEPENDS "${{CMAKE_CURRENT_BINARY_DIR}}/ordinary/lizp_generated.h")
""", encoding="utf-8")

            def run(*args, ok=True):
                process = subprocess.run(args, cwd=root, capture_output=True, text=True)
                self.assertEqual(process.returncode == 0, ok, process.stdout + process.stderr)
                return process.stdout + process.stderr

            def configure(order, *settings):
                run("cmake", "-G", generator, "-S", str(root), "-B", str(work),
                    "-DCMAKE_BUILD_TYPE=Release", "-Darg_KCONFIG:STRING=unused.json",
                    "-DORDER=" + ";".join(order), *settings)

            def make(ok=True):
                return run("cmake", "--build", str(work), "--parallel", "4", ok=ok)

            configure(sources)
            database = work / "lizp_commands.json"
            recorded = json.loads(database.read_text(encoding="utf-8"))
            contexts, problems = load(str(database))
            self.assertEqual(problems, ())
            ordinary, composition = contexts
            self.assertIsInstance(ordinary, Command)
            self.assertEqual(set(recorded["commands"][0]), {"directory", "arguments", "inputs"})
            self.assertEqual(ordinary.arguments[-4:], ("--prelude-revision", read_prelude().revision,
                                                      "--tier", "builtins"))
            self.assertIsInstance(composition, StaticComposition)
            self.assertEqual(composition.sources, tuple(str(root / path) for path in sources))
            self.assertEqual(contexts[1].inputs, tuple(dict.fromkeys(composition.sources)))
            self.assertEqual(Contexts().commands_for(str(root / sources[1]), configured=[work]),
                             ([composition], []))
            self.assertEqual(Contexts().commands_for(str(root / "ordinary.lizp"), configured=[work]),
                             ([ordinary], []))
            make()
            self.assertEqual(run(str(work / "standalone")).strip(), "5")
            staged = out / COMBINED
            header = out / HEADER
            self.assertEqual(staged.read_bytes(), "\n".join((START, ADD, ADD, EXPORT)).encode("utf-8"))
            unchanged = (staged.stat().st_mtime_ns, header.stat().st_mtime_ns)
            configure(sources)
            make()
            self.assertEqual((staged.stat().st_mtime_ns, header.stat().st_mtime_ns), unchanged)

            (root / sources[1]).write_text("(setf count (+ count 3))", encoding="utf-8")
            make()
            self.assertEqual(run(str(work / "standalone")).strip(), "7")
            for order, expected in (
                (["start.lizp", "mul.lizp", "add one.lizp", "export.lizp"], "13"),
                (["start.lizp", "add one.lizp", "mul.lizp", "export.lizp"], "40"),
                (["start.lizp", "add one.lizp", "mul.lizp", "add one.lizp", "export.lizp"], "43"),
            ):
                configure(order)
                make()
                self.assertEqual(run(str(work / "standalone")).strip(), expected)

            prior_header = header.read_bytes()
            (root / "export.lizp").write_text("(assert nil)", encoding="utf-8")
            for _ in range(2):
                self.assertIn(f"{root / 'export.lizp'}:1:9", make(ok=False))
                self.assertTrue(staged.read_bytes().endswith(b"(assert nil)"))
                self.assertEqual(header.read_bytes(), prior_header)
            prior_stage = staged.read_bytes()
            (root / "export.lizp").write_text("(defconst result", encoding="utf-8")
            self.assertIn("unclosed list", make(ok=False))
            self.assertEqual(staged.read_bytes(), prior_stage)
            self.assertEqual(header.read_bytes(), prior_header)

            (root / "export.lizp").write_text(EXPORT, encoding="utf-8")
            make()
            self.assertEqual(run(str(work / "standalone")).strip(), "43")
            for missing in (staged, header):
                missing.unlink()
                make()
                self.assertTrue(missing.is_file())
                self.assertEqual(run(str(work / "standalone")).strip(), "43")

            # A second target temporarily taking over the same physical
            # directory must not leave an old stamp valid on switching back.
            configure(sources, "-DAPP=peer")
            make()
            self.assertEqual(run(str(work / "peer")).strip(), "7")
            configure(order, "-DAPP=standalone")
            make()
            self.assertEqual(run(str(work / "standalone")).strip(), "43")
            if (work / "GENERATED FILES").is_dir():
                configure(sources, "-DAPP_OUT=GENERATED FILES")
                make()
                self.assertEqual(run(str(work / "standalone")).strip(), "7")
                configure(order, "-DAPP_OUT=generated files")
                make()
                self.assertEqual(run(str(work / "standalone")).strip(), "43")
            configure(order, "-DUSE_STATIC=OFF")
            make()
            self.assertNotIn("static_compositions", json.loads(database.read_text(encoding="utf-8")))
            self.assertEqual(load(str(database)), ((ordinary,), ()))

    @unittest.skipUnless(shutil.which("make"), "Make required")
    def test_configure_rejects_aliases_before_registering_outputs_and_genex(self):
        with tempfile.TemporaryDirectory(prefix="lizp cmake ") as temp:
            root = Path(temp).resolve()
            (root / "main.c").write_text("int main(void) { return 0; }\n", encoding="ascii")
            (root / "a.lizp").write_text("(defconst a 1)", encoding="ascii")
            (root / "safe" / "sub").mkdir(parents=True)
            combined = root / "safe" / COMBINED
            combined.write_text("(defconst original 1)", encoding="ascii")
            (root / COMBINED).write_text("(defconst unrelated 2)", encoding="ascii")
            (root / "link").symlink_to(root / "safe" / "sub", target_is_directory=True)
            (root / "alias").symlink_to(root / "safe", target_is_directory=True)
            for index, (calls, message) in enumerate((
                ('bvm_lizp_static(app OUT_DIR "${CMAKE_CURRENT_SOURCE_DIR}/safe" '
                 'SOURCES safe/lizp_combined.lizp)', "would replace its source file"),
                ('bvm_lizp_static(app OUT_DIR "${CMAKE_CURRENT_SOURCE_DIR}/safe" '
                 'SOURCES link/../lizp_combined.lizp)', "would replace its source file"),
                ('bvm_lizp_static(app OUT_DIR gen SOURCES link/../lizp_combined.lizp)',
                 "across a symlink"),
                ('bvm_lizp_static(app OUT_DIR "${CMAKE_CURRENT_SOURCE_DIR}/safe" SOURCES a.lizp)\n'
                 'bvm_lizp_static(peer OUT_DIR "${CMAKE_CURRENT_SOURCE_DIR}/alias" SOURCES a.lizp)',
                 "already belongs to another configuration"),
                ('bvm_lizp_static(app OUT_DIR generated SOURCES a.lizp)\n'
                 'bvm_lizp_static(peer OUT_DIR GENERATED SOURCES a.lizp)',
                 "already belongs to another configuration"),
                ('bvm_lizp_static(app OUT_DIR "Café" SOURCES a.lizp)\n'
                 'bvm_lizp_static(peer OUT_DIR "Cafe\u0301" SOURCES a.lizp)',
                 "already belongs to another configuration"),
                ('bvm_lizp_static(app OUT_DIR "${CMAKE_CURRENT_SOURCE_DIR}/safe" SOURCES a.lizp)\n'
                 'bvm_lizp_static(peer OUT_DIR generated SOURCES safe/lizp_combined.lizp)',
                 "would replace its source file"),
                ('bvm_lizp_static(app OUT_DIR generated SOURCES safe/lizp_combined.lizp)\n'
                 'bvm_lizp_static(peer OUT_DIR "${CMAKE_CURRENT_SOURCE_DIR}/safe" SOURCES a.lizp)',
                 "would replace an earlier composition's source file"),
                ('bvm_lizp_static(app OUT_DIR gen SOURCES "$<$<CONFIG:Release>:a.lizp>")',
                 "concrete SOURCES and OUT_DIR"),
            )):
                with self.subTest(calls=calls):
                    (root / "CMakeLists.txt").write_text(f"""\
cmake_minimum_required(VERSION 3.20)
project(standalone C)
include("{ROOT.as_posix()}/cmake/bvm_lizp_static.cmake")
add_executable(app main.c)
add_executable(peer main.c)
{calls}
""", encoding="utf-8")
                    work = root / f"build{index}"
                    result = subprocess.run(
                        ["cmake", "-G", "Unix Makefiles", "-S", str(root), "-B", str(work)],
                        capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn(message, " ".join(result.stderr.split()))
                    self.assertFalse((work / "CMakeFiles/app_lizp_static.dir/cmake_clean.cmake").exists())
                    self.assertEqual(combined.read_text(encoding="ascii"), "(defconst original 1)")

    @unittest.skipUnless(shutil.which("make"), "Make required")
    def test_unix_makefiles(self):
        self.exercise_build("Unix Makefiles")

    @unittest.skipUnless(shutil.which("ninja"), "Ninja required")
    def test_ninja(self):
        self.exercise_build("Ninja")

    def test_standalone_snapshot_input_and_record(self):
        with tempfile.TemporaryDirectory(prefix="lizp cmake snapshot ") as temp:
            root = Path(temp).resolve()
            work = root / "build"
            sub = root / "sub"
            sub.mkdir()
            (root / "CMakeLists.txt").write_text(f"""\
cmake_minimum_required(VERSION 3.20)
project(standalone C)
include("{ROOT.as_posix()}/cmake/bvm_lizp_static.cmake")
add_subdirectory(sub)
""")
            (sub / "main.c").write_text('#include "lizp_generated.h"\n'
                                       'int main(void) { return LZ_CONST(level); }\n')
            (sub / "app.lizp").write_text(
                "(defmacro input-value () `kconfig.TEST_LEVEL)\n(defconst level (input-value))\n")
            (sub / "CMakeLists.txt").write_text("""\
add_executable(app main.c)
bvm_lizp_static(app OUT_DIR generated SOURCES app.lizp KCONFIG "snapshot data-NOTFOUND" TIER templates)
""")
            context = work / "sub" / "snapshot data-NOTFOUND"
            context.parent.mkdir(parents=True)

            def run(*args, status=0):
                result = subprocess.run(args, capture_output=True, text=True)
                self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                return result.stdout + result.stderr

            for level in (3, 7):
                context.write_text(json.dumps({
                    "version": 1,
                    "symbols": {"TEST_LEVEL": {"type": "int", "state": "resolved", "value": level}},
                }))
                if level == 3:
                    run("cmake", "-S", str(root), "-B", str(work))
                    database = json.loads((work / "lizp_commands.json").read_text())
                    self.assertEqual(database["static_compositions"], [{
                        "directory": str(work / "sub"),
                        "sources": [str(sub / "app.lizp")],
                        "out_dir": str(work / "sub/generated"),
                        "kconfig": str(context),
                        "tier": "templates",
                        "prelude": True,
                        "prelude_revision": read_prelude().revision,
                    }])
                run("cmake", "--build", str(work))
                run(str(work / "sub/app"), status=level)

            for args, error in (
                ('OUT_DIR generated SOURCES app.lizp KCONFIG generated/lizp_generated.h',
                 "would replace its Kconfig snapshot"),
                ('OUT_DIR generated SOURCES app.lizp KCONFIG a KCONFIG b',
                 "KCONFIG requires exactly one concrete snapshot path"),
                ('OUT_DIR generated SOURCES app.lizp KCONFIG "$<TARGET_FILE:app>"',
                 "KCONFIG requires exactly one concrete snapshot path"),
                ('OUT_DIR generated SOURCES app.lizp KCONFIG "list;not a path"',
                 "KCONFIG requires exactly one concrete snapshot path"),
                ('OUT_DIR generated SOURCES app.lizp TIER templates TIER programmable',
                 "TIER requires builtins, templates or programmable"),
                ('OUT_DIR generated SOURCES app.lizp TIER "$<CONFIG>"',
                 "TIER requires builtins, templates or programmable"),
            ):
                with self.subTest(args=args):
                    (sub / "CMakeLists.txt").write_text(
                        f"add_executable(app main.c)\nbvm_lizp_static(app {args})\n")
                    log = run("cmake", "-S", str(root), "-B", str(work), status=1)
                    self.assertIn(error, " ".join(log.split()))


@unittest.skipUnless(importlib.util.find_spec("pygls"), "pygls is not installed")
class LspCompositionTests(unittest.TestCase):
    def test_stdio_checks_repeated_unsaved_fragment_and_reloads_order(self):
        from frontends.lizp.lsp.tests.test_server import Client, uri

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            start, inc, verify = (root / name for name in ("start.lizp", "inc.cfg", "verify.lizp"))
            start.write_text("(defvar n 1)", encoding="utf-8")
            inc.write_text("(setf n (+ n 1))", encoding="utf-8")
            verify.write_bytes("; 🌍\r\n(assert (= n 3))".encode("utf-8"))
            out = root / "were-not-written"
            database = root / "build" / "lizp_commands.json"
            database.parent.mkdir()

            def record(sources, output_dir=out):
                database.write_text(json.dumps({"version": 1, "commands": [], "static_compositions": [
                    {"sources": list(map(str, sources)), "directory": str(root), "out_dir": str(output_dir)},
                ]}), encoding="utf-8")

            def has_error(diagnostics):
                return any("assertion failed" in item["message"] for item in diagnostics)

            record([start, inc, inc, verify])
            client = Client()
            try:
                client.open(inc, "(setf n (+ n 2))")
                error, = client.wait_diagnostics(uri(verify), has_error)
                self.assertEqual(error["range"], {"start": {"line": 1, "character": 8},
                                                  "end": {"line": 1, "character": 15}})
                client.change(inc, inc.read_text(encoding="utf-8"))
                client.save(inc)
                client.wait_diagnostics(uri(verify), lambda diagnostics: not diagnostics)
                record([start, inc, verify])
                client.save(inc)
                client.wait_diagnostics(uri(verify), has_error)
                record([start, inc, inc, verify], root / "new-out-dir")
                client.open(start)
                client.wait_diagnostics(uri(verify), lambda diagnostics: not diagnostics)
                self.assertFalse(out.exists())
                self.assertFalse((root / "new-out-dir").exists())
            finally:
                client.close()
            self.assertNotIn("Traceback", client.stderr)

    def test_zero_offset_diagnostic_needs_no_disk_read_and_closed_reads_are_bounded(self):
        from frontends.lizp.analysis import Issue, Location
        from frontends.lizp.lsp.server import LizpServer

        server = LizpServer()
        with tempfile.TemporaryDirectory() as temp, patch.object(server, "open_documents", return_value={}):
            oversized = Path(temp) / "large.lizp"
            oversized.write_text(" " * (Limits().source_bytes + 4096), encoding="ascii")
            self.assertEqual(len(server.text_of(str(oversized))), Limits().source_bytes)
            with patch.object(server, "text_of", side_effect=AssertionError("unneeded read")):
                _, error = server.diagnostic(
                    Issue("error", "reader source size limit exceeded",
                          location=Location(str(oversized), 0, 0, 1, 1)),
                    str(oversized), "lizpc")
            self.assertEqual(error.range.start.character, 0)


if __name__ == "__main__":
    unittest.main()
