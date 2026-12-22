"""Exercise the production module on pinned Zephyr; retain private build output."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[3]
KCONFIG = """\
mainmenu "Lizp static module test"
config CP6_LEVEL
    int "Value for the static header"
    default 1
source "Kconfig.zephyr"
"""
CMAKE = """\
cmake_minimum_required(VERSION 3.28)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(lizp_static_module_test)
target_sources(app PRIVATE main.c)
"""
MAIN = """\
#ifdef CONFIG_LIZP_STATIC
#include "lizp_generated.h"
_Static_assert(LZ_CONST(level) == CONFIG_CP6_LEVEL, "wrong Kconfig context");
#ifdef CP6_EXPECTED_RESULT
_Static_assert(LZ_CONST(result) == CP6_EXPECTED_RESULT, "wrong source order");
#endif
#else
#if __has_include("lizp_generated.h")
#error "Disabled module added a header include directory"
#endif
#endif
int main(void) { return 0; }
"""
ENTRY = "(defconst level kconfig.CP6_LEVEL)\n"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ProductionModuleTests(unittest.TestCase):
    build_root: Path | None = None

    def setUp(self):
        if self.build_root is None:
            self.skipTest("pass --build-dir to exercise the pinned Zephyr workspace")
        self.zephyr = Path(os.environ["ZEPHYR_BASE"]).resolve(strict=True)
        self.root = self.build_root / self._testMethodName
        self.root.mkdir()
        self.log_index = 0

    def app(self, name, *, level, cmake="", entry=ENTRY):
        directory = self.root / name
        directory.mkdir()
        files = {
            "CMakeLists.txt": CMAKE + cmake,
            "main.c": MAIN,
            "Kconfig": KCONFIG,
            "prj.conf": f"CONFIG_LIZP_STATIC=y\nCONFIG_CP6_LEVEL={level}\n",
            "unregistered.lizp": "(this-must-not-be-read\n",
        }
        if entry is not None:
            files["app.lizp"] = entry
        for file, text in files.items():
            (directory / file).write_text(text, encoding="utf-8")
        return directory

    def run_logged(self, command, *, error=None, env=None):
        self.log_index += 1
        log = self.root / f"{self.log_index:02}.log"
        environment = dict(os.environ, LIZP_KCONFIG_REDACT="")
        environment.update(env or {})
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run(command, cwd=self.zephyr.parent, env=environment,
                                    stdout=stream, stderr=subprocess.STDOUT, timeout=180)
        self.assertEqual(result.returncode == 0, error is None, f"see {log}")
        text = log.read_text(encoding="utf-8")
        if error is not None:
            self.assertIn(error, " ".join(text.split()), f"see {log}")
        return text

    def west(self, app, image, *, board="qemu_cortex_m3", configure=False,
             only_configure=False, error=None, env=None):
        command = ["west", "build", "-b", board, "-d", str(image), str(app)]
        # west can see a CMake cache from a failed fresh configure even when
        # CMake never generated the Ninja build system.
        configure = configure or only_configure or not (image / "build.ninja").is_file()
        if configure:
            command += ["--cmake"]
        if only_configure:
            command += ["--cmake-only"]
        if configure:
            command += ["--", f"-DZEPHYR_EXTRA_MODULES={ROOT}",
                        f"-DUSER_CACHE_DIR={self.build_root / 'cache'}"]
        return self.run_logged(command, error=error, env=env)

    def record(self, image, *sources):
        database = json.loads((image / "lizp_commands.json").read_text(encoding="utf-8"))
        out = image / "lizp-static"
        revision = database["static_compositions"][0]["prelude_revision"]
        self.assertRegex(revision, r"\A[0-9a-f]{64}\Z")
        self.assertEqual(database, {
            "version": 1,
            "commands": [],
            "static_compositions": [{
                "directory": str(image),
                "sources": list(map(str, sources)),
                "out_dir": str(out),
                "kconfig": str(out / "lizp_kconfig.json"),
                "tier": "builtins",
                "prelude": True,
                "prelude_revision": revision,
            }],
        })
        return out

    def check_replay(self, out, name):
        replay = self.root / name
        record, = json.loads((out.parent / "lizp_commands.json").read_bytes())["static_compositions"]
        self.run_logged([sys.executable, "-B", str(ROOT / "tools/lizpc"),
                         str(out / "lizp_combined.lizp"), "--emit", "static",
                         "--kconfig", str(out / "lizp_kconfig.json"),
                         "--tier", record["tier"], "--prelude-revision", record["prelude_revision"],
                         "--out-dir", str(replay)])
        self.assertEqual((out / "lizp_generated.h").read_bytes(),
                         (replay / "lizp_generated.h").read_bytes())

    def test_default_incremental_recovery_and_disable(self):
        app = self.app("app", level=3, cmake=(
            'set(entry "cache-entry" CACHE STRING "")\n'
            'set(sources "cache-sources" CACHE STRING "")\n'
            'set(entries "cache-entries" CACHE STRING "")\n'
            'set(compositions "cache-compositions" CACHE STRING "")\n'))
        image = self.root / "qemu"
        self.west(app, image, only_configure=True)
        out = self.record(image, app / "app.lizp")
        snapshot = out / "lizp_kconfig.json"
        header = out / "lizp_generated.h"
        combined = out / "lizp_combined.lizp"
        database = image / "lizp_commands.json"
        self.assertTrue(snapshot.is_file())
        self.assertFalse(header.exists())
        self.west(app, image)
        self.assertEqual(combined.read_text(encoding="utf-8"), ENTRY)
        self.check_replay(out, "replay")
        objects = (snapshot, header, combined, database)
        times = lambda: tuple(path.stat().st_mtime_ns for path in objects)
        initial = times()
        log = self.west(app, image)
        self.assertIn("no work to do", log)
        self.west(app, image, configure=True)
        self.assertEqual(times(), initial)

        (app / "prj.conf").write_text("CONFIG_LIZP_STATIC=y\nCONFIG_CP6_LEVEL=7\n")
        self.west(app, image)
        self.assertNotEqual(times()[:2], initial[:2])
        changed = times()
        (app / "app.lizp").write_text(ENTRY + "(defconst source-change 42)\n")
        log = self.west(app, image)
        self.assertNotIn("Parsing ", log)
        self.assertEqual(times()[0], changed[0])
        self.assertNotEqual(times()[1], changed[1])
        self.check_replay(out, "replay-after-edits")
        for path in (combined, header, snapshot, database):
            before = digest(path)
            path.rename(self.root / f"saved-{path.name}")
            self.west(app, image)
            self.assertEqual(digest(path), before)

        # A source diagnostic must prevent C compilation despite the old header.
        (app / "app.lizp").write_text(ENTRY + "(assert nil)\n")
        log = self.west(app, image, error=f"{app / 'app.lizp'}:2:")
        self.assertNotIn("Building C object CMakeFiles/app.dir", log)
        (app / "prj.conf").write_text("CONFIG_LIZP_STATIC=n\n")
        self.west(app, image)
        self.assertFalse(database.exists())
        self.assertNotIn("app_lizp_static", (image / "build.ninja").read_text())

    def test_alt_entry_order_and_distinct_contexts(self):
        app = self.app("app", level=2, entry="(unused invalid default\n",
                       cmake="add_subdirectory(parts)\n"
                             "function(register_extra)\n"
                             "  cmake_language(DEFER CALL lizp_static_sources add.lizp)\n"
                             "endfunction()\n"
                             "cmake_language(DEFER CALL register_extra)\n"
                             "target_compile_definitions(app PRIVATE CP6_EXPECTED_RESULT=${expected})\n")
        parts = app / "parts"
        parts.mkdir()
        (parts / "CMakeLists.txt").write_text(
            "lizp_static_sources(base.lizp ../add.lizp)\n"
            "lizp_static_sources(scale.lizp)\nlizp_static_entry(alt-NOTFOUND)\n"
            "set(expected 32 PARENT_SCOPE)\n")
        base = "(defvar size 1)\n(deffeature test.base (defprop capacity i32 :required t))\n"
        add = "(setf size (+ size 2))\n"
        scale = "(setf size (* size 10))\n(deffeature test.scaled :include test.base)\n"
        alt = (ENTRY + "(feature queue :compatible test.scaled :capacity size)\n"
               "(defconst result size)\n")
        (parts / "base.lizp").write_text(base)
        (parts / "scale.lizp").write_text(scale)
        (parts / "alt-NOTFOUND").write_text(alt)
        (app / "add.lizp").write_text(add)
        qemu = self.root / "qemu"
        dk = self.root / "dk"
        self.west(app, qemu)
        out = self.record(qemu, parts / "base.lizp", parts / "../add.lizp", parts / "scale.lizp",
                          app / "add.lizp", parts / "alt-NOTFOUND")
        self.assertEqual((out / "lizp_combined.lizp").read_text(), "\n".join((base, add, scale, add, alt)))
        self.check_replay(out, "replay-qemu")
        qemu_snapshot = out / "lizp_kconfig.json"
        qemu_digest = digest(qemu_snapshot)
        (app / "prj.conf").write_text("CONFIG_LIZP_STATIC=y\nCONFIG_CP6_LEVEL=4\n")
        self.west(app, dk, board="nrf52833dk/nrf52833")
        dk_out = self.record(dk, parts / "base.lizp", parts / "../add.lizp", parts / "scale.lizp",
                             app / "add.lizp", parts / "alt-NOTFOUND")
        self.assertEqual(digest(qemu_snapshot), qemu_digest)
        self.assertNotEqual(digest(dk_out / "lizp_kconfig.json"), qemu_digest)
        self.check_replay(dk_out, "replay-dk")
        (parts / "CMakeLists.txt").write_text(
            "lizp_static_sources(base.lizp scale.lizp ../add.lizp)\n"
            "lizp_static_entry(alt-NOTFOUND)\nset(expected 14 PARENT_SCOPE)\n")
        self.west(app, dk, board="nrf52833dk/nrf52833")
        self.assertEqual((dk_out / "lizp_combined.lizp").read_text(),
                         "\n".join((base, scale, add, add, alt)))
        self.assertEqual(digest(qemu_snapshot), qemu_digest)

    def test_configure_failures_withdraw_record_without_replacing_snapshot(self):
        app = self.app("app", level=3)
        image = self.root / "qemu"
        self.west(app, image, only_configure=True)
        snapshot = image / "lizp-static/lizp_kconfig.json"
        database = image / "lizp_commands.json"
        stamp = snapshot.stat().st_mtime_ns
        initial = digest(snapshot)
        os.link(app / "app.lizp", app / "same-entry.lizp")
        os.link(snapshot, app / "snapshot-alias.lizp")
        os.mkfifo(app / "fifo.lizp")
        helper = ROOT / "cmake/bvm_lizp_static.cmake"
        ordinary_args = "ARGS app.lizp --emit static --out-dir ordinary"
        # Even a writer queued before module discovery must not reopen the
        # database if late application preflight fails.
        early_include = CMAKE.replace("find_package(Zephyr", f'include("{helper}")\nfind_package(Zephyr')
        (app / "CMakeLists.txt").write_text(
            early_include + 'add_library(peer STATIC EXCLUDE_FROM_ALL main.c)\n'
            'bvm_lizp_static(peer OUT_DIR explicit SOURCES app.lizp)\n'
            'set(MISSING_OVERRIDE MISSING_OVERRIDE-NOTFOUND)\n'
            'lizp_static_entry("${MISSING_OVERRIDE}")\n')
        self.west(app, image, only_configure=True, error="cannot read Lizp source")
        self.assertFalse(database.exists())
        for calls, error in (
            ('lizp_static_entry(missing.lizp)', "cannot read Lizp source"),
            ('lizp_static_sources()', "requires one or more source files"),
            ('lizp_static_sources("")', "concrete, nonempty source path"),
            ('lizp_static_sources("$<TARGET_FILE:app>")', "concrete, nonempty source path"),
            ('lizp_static_sources(fifo.lizp)', "expected a readable regular Lizp source"),
            ('lizp_static_sources(same-entry.lizp)', "also a registered fragment"),
            ('lizp_static_entry(app.lizp)\nlizp_static_entry(app.lizp)', "may be called once"),
            ('lizp_static_sources(snapshot-alias.lizp)', "Kconfig snapshot would replace"),
            ('bvm_lizp_static(app OUT_DIR explicit SOURCES app.lizp)', "cannot be combined"),
            ('add_library(peer STATIC EXCLUDE_FROM_ALL main.c)\n'
             'bvm_lizp_static(peer OUT_DIR elsewhere SOURCES snapshot-alias.lizp)',
             "Kconfig snapshot would replace"),
            (f'bvm_lizpc(OUTPUT ordinary/lizp_generated.h {ordinary_args} INPUTS snapshot-alias.lizp)',
             "aliases an ordinary Lizp command path"),
            (f'bvm_lizpc(OUTPUT lizp-static/lizp_kconfig.json {ordinary_args} INPUTS app.lizp)',
             "aliases an ordinary Lizp command path"),
            (f'bvm_lizpc(OUTPUT ordinary/lizp_generated.h {ordinary_args} INPUTS app.lizp '
             'BYPRODUCTS lizp-static/lizp_combined.lizp)', "aliases an ordinary Lizp command path"),
            (f'bvm_lizpc(OUTPUT ordinary/lizp_generated.h {ordinary_args} INPUTS app.lizp '
             'DEPENDS snapshot-alias.lizp)', "aliases an ordinary Lizp command path"),
        ):
            with self.subTest(calls=calls):
                (app / "CMakeLists.txt").write_text(CMAKE + calls + "\n")
                self.west(app, image, only_configure=True, error=error)
                self.assertFalse(database.exists())
                self.assertEqual(snapshot.stat().st_mtime_ns, stamp)
                self.assertEqual(digest(snapshot), initial)
        (app / "CMakeLists.txt").write_text(CMAKE)
        self.west(app, image, only_configure=True)
        self.assertTrue(database.exists())
        self.west(app, image, only_configure=True, env={"LIZP_KCONFIG_REDACT": "MISSPELLED_CP6_KEY"},
                  error="redaction selector does not name an exact defined v1 key")
        self.assertFalse(database.exists())
        self.assertEqual(snapshot.stat().st_mtime_ns, stamp)
        self.west(app, image, only_configure=True)
        (app / "Kconfig").write_text("not a Kconfig declaration\n")
        self.west(app, image, only_configure=True, error="command failed with return code")
        self.assertFalse(database.exists())
        self.assertEqual(snapshot.stat().st_mtime_ns, stamp)

    def test_ordinary_path_alias_after_cmake_lexical_normalization(self):
        app = self.app("app", level=3)
        image = self.root / "qemu"
        (image / "lizp-static").mkdir(parents=True)
        (image / "other/sub").mkdir(parents=True)
        (image / "lizp-static/linkdir").symlink_to("../other/sub", target_is_directory=True)
        destination = image / "lizp-static/linkdir/../lizp_kconfig.json"
        self.assertEqual(destination.resolve(), image / "other/lizp_kconfig.json")
        for args in (
            f'OUTPUT "{destination}"',
            f'OUTPUT ordinary/lizp_generated.h BYPRODUCTS "{destination}"',
            f'OUTPUT ordinary/lizp_generated.h DEPENDS "{destination}"',
        ):
            with self.subTest(args=args):
                (app / "CMakeLists.txt").write_text(
                    CMAKE + f"bvm_lizpc({args} INPUTS app.lizp "
                    "ARGS app.lizp --emit static --out-dir ordinary)\n")
                self.west(app, image, only_configure=True, error="aliases an ordinary Lizp command path")
                self.assertFalse((image / "lizp-static/lizp_kconfig.json").exists())
                self.assertFalse((image / "lizp_commands.json").exists())

    def test_fresh_missing_default_and_disabled(self):
        app = self.app("app", level=3, entry=None)
        image = self.root / "qemu"
        self.west(app, image, only_configure=True, error="cannot read Lizp source")
        self.assertFalse((image / "lizp_commands.json").exists())
        self.assertFalse((image / "lizp-static/lizp_kconfig.json").exists())
        # Merely having app.lizp must not opt in.
        (app / "app.lizp").write_text("(unused invalid default\n")
        (app / "prj.conf").write_text("")
        self.west(app, image)
        self.assertFalse((image / "lizp-static").exists())
        self.assertFalse((image / "lizp_commands.json").exists())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--build-dir", type=Path, required=True)
    options, remaining = parser.parse_known_args()
    ProductionModuleTests.build_root = options.build_dir.resolve()
    ProductionModuleTests.build_root.mkdir(mode=0o700, parents=True)
    unittest.main(argv=[sys.argv[0], *remaining])
