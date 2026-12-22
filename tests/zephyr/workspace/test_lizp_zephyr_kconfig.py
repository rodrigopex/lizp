#!/usr/bin/env python3
"""Focused tests for extraction from one resolved Zephyr Kconfiglib model."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
ZEPHYR = Path(os.environ["ZEPHYR_BASE"]).resolve()
sys.path.insert(0, str(ZEPHYR / "scripts" / "kconfig"))
sys.path.insert(0, str(ROOT / "tools"))

import kconfiglib
from lizp_zephyr_kconfig import (
    check_snapshot_target,
    finalize_staged_snapshot,
    snapshot_bytes,
    snapshot_data,
    stage_snapshot,
)


BOARD = "qemu_cortex_m3/ti_lm3s6965"
GENERATION = "1" * 32


class ResolvedModelTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="lizp-live-kconfig-")
        self.root = Path(self.temporary.name).resolve()
        self.build = self.root / "build"
        self.build.mkdir()
        self.config = self.build / ".config"
        self.config.write_text("", encoding="ascii")
        self.output = self.build / "lizp-static" / "lizp_kconfig.json"
        self.autoconf = self.build / "autoconf.h"
        self.autoconf.write_text("/* generated header */\n", encoding="ascii")

    def tearDown(self):
        self.temporary.cleanup()

    def make_model(self, root_text: str, included: dict[str, str] | None = None):
        (self.root / "Kconfig").write_text(root_text, encoding="utf-8")
        for name, contents in (included or {}).items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents, encoding="utf-8")
        with patch.dict(
            os.environ,
            srctree=str(self.root),
            KCONFIG_CONFIG=str(self.config),
        ):
            os.environ.pop("KCONFIG_FUNCTIONS", None)
            kconf = kconfiglib.Kconfig(
                str(self.root / "Kconfig"),
                warn_to_stderr=False,
                suppress_traceback=True,
            )
            kconf.load_config(str(self.config))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                kconf.write_config(str(self.config), save_old=False)
        return kconf

    def publish(
        self,
        kconf,
        *,
        redactions=None,
        config=None,
        autoconf=None,
        extra_protected=None,
        expected_board=BOARD,
        finalize=True,
        generation=GENERATION,
    ):
        target_config = self.config if config is None else Path(config)
        stage_dir = self.build / f".lizp-cp5-{generation}"
        protected = [
            target_config,
            Path(str(target_config) + ".old"),
            Path(str(target_config) + "-trace.json"),
            Path(str(target_config) + "-trace.pickle"),
            self.autoconf if autoconf is None else Path(autoconf),
            *(Path(kconf.srctree) / path for path in kconf.kconfig_filenames),
            *(extra_protected or []),
        ]
        check_snapshot_target(self.build, protected)
        stage_snapshot(
            kconf, board=BOARD, redactions=redactions or [],
            build=self.build, generation=generation,
        )
        if finalize:
            finalize_staged_snapshot(
                build=self.build, generation=generation, board=expected_board, protected_paths=protected
            )
        return stage_dir, protected

    def read_snapshot(self):
        return json.loads(self.output.read_bytes())

    def test_declared_types_resolved_values_and_states(self):
        kconf = self.make_model(
            """mainmenu "snapshot contract"
config MODULES
    bool
    option modules
    default y
config ACTIVE_BOOL
    bool "active bool"
    default y
config INACTIVE_BOOL
    bool
    default n
config ACTIVE_INT
    int "active int"
    default -17
config INACTIVE_INT
    int "inactive int" if n
config ACTIVE_HEX
    hex "active hex"
    default 0x2a
config ACTIVE_STRING
    string "active string"
    default "visible"
config EMPTY_STRING
    string "empty string"
    default ""
config FEATURE
    tristate "feature"
    default m
config OTHER
    default y
config CONFIG_PRIVATE
    bool
    default y
"""
        )
        data = snapshot_data(kconf, BOARD, [])
        symbols = data["symbols"]
        self.assertEqual(data["configuration"]["board"], BOARD)
        self.assertEqual(symbols["ACTIVE_BOOL"], {"type": "bool", "state": "resolved", "value": True})
        self.assertEqual(symbols["INACTIVE_BOOL"], {"type": "bool", "state": "resolved", "value": False})
        self.assertEqual(symbols["ACTIVE_INT"], {"type": "int", "state": "resolved", "value": -17})
        self.assertEqual(symbols["ACTIVE_HEX"], {"type": "hex", "state": "resolved", "value": 42})
        self.assertEqual(
            symbols["INACTIVE_INT"], {"type": "int", "state": "unavailable", "reason": "inactive"}
        )
        self.assertEqual(
            symbols["ACTIVE_STRING"], {"type": "string", "state": "resolved", "value": "visible"}
        )
        self.assertEqual(symbols["EMPTY_STRING"], {"type": "string", "state": "resolved", "value": ""})
        self.assertEqual(symbols["FEATURE"], {"type": "tristate", "state": "unsupported"})
        self.assertEqual(symbols["OTHER"], {"type": "other", "state": "unsupported"})
        self.assertNotIn("CONFIG_PRIVATE", symbols)

    def test_redaction_preserves_declared_type_and_removes_value(self):
        kconf = self.make_model(
            """mainmenu "redaction"
config SECRET_TEXT
    string "secret"
    default "private-value"
"""
        )
        data = snapshot_data(kconf, BOARD, ["SECRET_TEXT"])
        self.assertEqual(
            data["symbols"]["SECRET_TEXT"],
            {"type": "string", "state": "unavailable", "reason": "redacted"},
        )
        self.assertNotIn("private-value", snapshot_bytes(data).decode("ascii"))

    def test_invalid_or_undefined_redaction_fails_closed(self):
        kconf = self.make_model(
            """mainmenu "redaction validation"
config PRESENT
    bool
    default y
"""
        )
        for selectors in ([""], ["bad-key"], ["MISSING"]):
            with self.subTest(selectors=selectors), self.assertRaises(ValueError):
                snapshot_data(kconf, BOARD, selectors)

    def test_numeric_values_outside_snapshot_range_are_unavailable(self):
        kconf = self.make_model(
            """mainmenu "numeric bounds"
config WIDE_INT
    int "wide integer"
    default 2147483648
config WIDE_HEX
    hex "wide hex"
    default 0x100000000
"""
        )
        symbols = snapshot_data(kconf, BOARD, [])["symbols"]
        self.assertEqual(
            symbols["WIDE_INT"], {"type": "int", "state": "unavailable", "reason": "out-of-range"}
        )
        self.assertEqual(
            symbols["WIDE_HEX"], {"type": "hex", "state": "unavailable", "reason": "out-of-range"}
        )

    def test_invalid_string_is_unavailable(self):
        kconf = self.make_model(
            f'''mainmenu "string bounds"
config TOO_LONG
    string "long"
    default "{'x' * 769}"
'''
        )
        self.assertEqual(
            snapshot_data(kconf, BOARD, [])["symbols"]["TOO_LONG"],
            {"type": "string", "state": "unavailable", "reason": "invalid-string"},
        )

    def test_canonical_bytes_and_private_atomic_publication(self):
        kconf = self.make_model(
            """mainmenu "publication"
config ENABLED
    bool
    default y
"""
        )
        self.publish(kconf)
        first = self.output.read_bytes()
        initial_stat = self.output.stat()
        self.publish(kconf)
        second_stat = self.output.stat()
        self.assertEqual(first, self.output.read_bytes())
        self.assertEqual(initial_stat.st_mtime_ns, second_stat.st_mtime_ns)
        self.assertEqual(second_stat.st_mode & 0o777, 0o600)
        self.assertFalse(list(self.output.parent.glob(f".{self.output.name}.*")))

    def test_output_aliasing_config_or_autoconf_is_rejected(self):
        kconf = self.make_model(
            """mainmenu "protected output"
config ENABLED
    bool
    default y
"""
        )
        with self.assertRaises(ValueError):
            self.publish(kconf, config=self.output)
        with self.assertRaises(ValueError):
            self.publish(kconf, autoconf=self.output)

    def test_output_aliasing_a_parsed_kconfig_source_is_rejected(self):
        self.output.parent.mkdir(parents=True, exist_ok=True)
        original_source = 'config SOURCE_ONLY\n    bool\n    default y\n'
        self.output.write_text(original_source, encoding="utf-8")
        kconf = self.make_model(
            'mainmenu "output source alias"\nsource "build/lizp-static/lizp_kconfig.json"\n'
        )
        with self.assertRaises(ValueError):
            self.publish(kconf)
        self.assertEqual(self.output.read_text(encoding="utf-8"), original_source)

    def test_output_aliasing_an_additional_frontend_input_is_rejected(self):
        kconf = self.make_model(
            """mainmenu "frontend input alias"
config SOURCE_ONLY
    bool
    default y
"""
        )
        fragment = self.root / "extra.conf"
        fragment.write_text("CONFIG_SOURCE_ONLY=y\n", encoding="ascii")
        self.output.parent.mkdir(parents=True, exist_ok=True)
        old_snapshot = b'{"version":1}\n'
        self.output.write_bytes(old_snapshot)
        fragment_link = self.root / "output-fragment-link.conf"
        fragment_link.symlink_to(self.output)
        with self.assertRaises(ValueError):
            self.publish(kconf, extra_protected=[fragment_link])
        self.assertEqual(self.output.read_bytes(), old_snapshot)

    def test_no_public_marker_is_read_or_written(self):
        kconf = self.make_model(
            """mainmenu "public snapshot"
config VALUE
    bool "Value"
    default y
"""
        )
        self.output.parent.mkdir(parents=True, exist_ok=True)
        marker = Path(str(self.output) + ".generation")
        marker.mkdir()
        self.publish(kconf)
        self.assertTrue(marker.is_dir())
        self.assertEqual(self.read_snapshot()["symbols"]["VALUE"]["value"], True)

    def test_finalizer_rejects_other_board_before_replacing_existing_snapshot(self):
        kconf = self.make_model(
            """mainmenu "board identity"
config VALUE
    bool "Value"
    default y
"""
        )
        self.output.parent.mkdir(parents=True, exist_ok=True)
        old_snapshot = b'{"old":true}\n'
        self.output.write_bytes(old_snapshot)
        self.output.chmod(0o600)
        with self.assertRaises(ValueError):
            self.publish(kconf, expected_board="qemu_cortex_m3/unexpected")
        self.assertEqual(self.output.read_bytes(), old_snapshot)

    def test_finalizer_rejects_unexpected_revision_before_replacing_existing_snapshot(self):
        kconf = self.make_model(
            """mainmenu "board revision identity"
config VALUE
    bool "Value"
    default y
"""
        )
        self.output.parent.mkdir(parents=True, exist_ok=True)
        old_snapshot = b'{"old":true}\n'
        self.output.write_bytes(old_snapshot)
        self.output.chmod(0o600)
        with self.assertRaises(ValueError):
            self.publish(kconf, expected_board="qemu_cortex_m3@other/ti_lm3s6965")
        self.assertEqual(self.output.read_bytes(), old_snapshot)

    def test_atomic_replace_failure_preserves_previous_snapshot(self):
        kconf = self.make_model(
            """mainmenu "failed publication"
config VALUE
    bool "Value"
    default y
"""
        )
        self.output.parent.mkdir(parents=True, exist_ok=True)
        old_snapshot = b'{"previous":true}\n'
        self.output.write_bytes(old_snapshot)
        self.output.chmod(0o600)
        stage_dir, protected = self.publish(kconf, finalize=False)
        with patch("lizp_zephyr_kconfig.os.replace", side_effect=PermissionError) as replace:
            with self.assertRaises(PermissionError):
                finalize_staged_snapshot(
                    build=self.build, generation=GENERATION, board=BOARD, protected_paths=protected
                )
        replace.assert_called_once_with(stage_dir / "snapshot.json", self.output)
        self.assertEqual(self.output.read_bytes(), old_snapshot)

    def test_cleanup_failure_does_not_fail_committed_publication(self):
        kconf = self.make_model(
            """mainmenu "cleanup after commit"
config VALUE
    bool "Value"
    default y
"""
        )
        stage_dir, protected = self.publish(kconf, finalize=False)
        with patch.object(Path, "rmdir", side_effect=OSError) as rmdir:
            finalize_staged_snapshot(
                build=self.build, generation=GENERATION, board=BOARD, protected_paths=protected
            )
        rmdir.assert_called_once_with()
        self.assertTrue(stage_dir.is_dir())
        self.assertEqual(self.read_snapshot()["symbols"]["VALUE"]["value"], True)
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_unexpected_stage_file_fails_before_final_destination_changes(self):
        kconf = self.make_model(
            """mainmenu "unexpected stage file"
config VALUE
    bool "Value"
    default y
"""
        )
        self.output.parent.mkdir(parents=True, exist_ok=True)
        old_snapshot = b'{"previous":true}\n'
        self.output.write_bytes(old_snapshot)
        self.output.chmod(0o600)
        stage_dir, protected = self.publish(kconf, finalize=False)
        (stage_dir / "unexpected").write_text("unexpected", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "unexpected contents"):
            finalize_staged_snapshot(
                build=self.build, generation=GENERATION, board=BOARD, protected_paths=protected
            )
        self.assertEqual(self.output.read_bytes(), old_snapshot)

    def test_modified_pending_snapshot_cannot_be_published(self):
        kconf = self.make_model('mainmenu "pending snapshot"\n')
        stage, protected = self.publish(kconf, finalize=False)
        with (stage / "snapshot.json").open("ab") as stream:
            stream.write(b" ")
        with self.assertRaisesRegex(ValueError, "changed since extraction"):
            finalize_staged_snapshot(
                build=self.build, generation=GENERATION, board=BOARD, protected_paths=protected
            )
        self.assertFalse(self.output.exists())

    def test_dangling_output_symlink_is_rejected(self):
        kconf = self.make_model(
            """mainmenu "symlink"
config ENABLED
    bool
    default y
"""
        )
        self.output.parent.mkdir(parents=True, exist_ok=True)
        outside = self.root / "outside.json"
        self.output.symlink_to(outside)
        with self.assertRaises(ValueError):
            self.publish(kconf)
        self.assertFalse(outside.exists())

    def test_output_hard_link_to_config_is_rejected(self):
        kconf = self.make_model(
            """mainmenu "hard link"
config ENABLED
    bool
    default y
"""
        )
        self.output.parent.mkdir(parents=True, exist_ok=True)
        os.link(self.config, self.output)
        with self.assertRaises(ValueError):
            self.publish(kconf)
        self.assertEqual(self.config.read_bytes(), self.output.read_bytes())

    def test_source_replacement_cannot_change_the_live_model_snapshot(self):
        included = """config COUNT
    int "count"
    default 10
config BEFORE
    bool
    default n
"""
        kconf = self.make_model(
            'mainmenu "source replacement"\nsource "included.kconfig"\n',
            {"included.kconfig": included},
        )
        replacement = self.root / "replacement.kconfig"
        replacement.write_text(
            """config COUNT
    hex "count"
    default 10
config AFTER
    bool
    default n
""",
            encoding="utf-8",
        )
        old_stat = (self.root / "included.kconfig").stat()
        os.utime(replacement, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns))
        os.replace(replacement, self.root / "included.kconfig")

        self.publish(kconf)
        symbols = self.read_snapshot()["symbols"]
        self.assertEqual(symbols["COUNT"], {"type": "int", "state": "resolved", "value": 10})
        self.assertIn("BEFORE", symbols)
        self.assertNotIn("AFTER", symbols)

    def test_added_logical_source_alias_cannot_change_live_model(self):
        kconf = self.make_model(
            'mainmenu "source alias"\nsource "One"\nosource "Two"\n',
            {
                "One": """config FILE_$(substring,$(filename),-3)
    bool
    default n
"""
            },
        )
        (self.root / "Two").symlink_to("One")
        self.publish(kconf)
        symbols = self.read_snapshot()["symbols"]
        self.assertIn("FILE_One", symbols)
        self.assertNotIn("FILE_Two", symbols)

    def test_original_hidden_tristate_and_dependent_boolean_are_preserved(self):
        config = """mainmenu "tristate source"
config MODULES
    bool "modules"
    option modules
    default y
config FEATURE
    tristate "feature" if m
    default y
config RESULT
    bool
    default y if FEATURE = y
"""
        (self.root / "Kconfig").write_text(config, encoding="utf-8")
        with patch.dict(
            os.environ,
            srctree=str(self.root),
            KCONFIG_CONFIG=str(self.config),
        ):
            os.environ.pop("KCONFIG_FUNCTIONS", None)
            original = kconfiglib.Kconfig(str(self.root / "Kconfig"), warn_to_stderr=False)
            initial = self.root / "empty.conf"
            initial.write_text("", encoding="ascii")
            original.load_config(str(initial))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                original.write_config(str(self.config), save_old=False)
        self.assertEqual(original.syms["FEATURE"].str_value, "y")
        self.assertEqual(original.syms["RESULT"].str_value, "y")
        self.publish(original)
        symbols = self.read_snapshot()["symbols"]
        self.assertEqual(symbols["FEATURE"], {"type": "tristate", "state": "unsupported"})
        self.assertEqual(symbols["RESULT"], {"type": "bool", "state": "resolved", "value": True})


class ConfigureTests(unittest.TestCase):
    """Optional end-to-end regressions using Zephyr's real configure transaction."""

    build_root: Path | None = None

    def setUp(self):
        if self.build_root is None:
            self.skipTest("pass --build-dir to run the real Zephyr configure checks")
        self.image = self.build_root / self._testMethodName
        self.config = self.image / "zephyr/.config"
        self.checksum = self.image / "zephyr/.cmake.dotconfig.checksum"
        self.output = self.image / "lizp-static/lizp_kconfig.json"
        self.invocation = 0

    def configure(self, *options, env=None, error=None):
        self.invocation += 1
        log = self.build_root / f"{self._testMethodName}-{self.invocation}.log"
        command = [
            "west", "build", "--cmake", "--cmake-only", "-b", "qemu_cortex_m3",
            "-d", str(self.image), str(ROOT / "tests/zephyr/lizp_kconfig_snapshot"),
            "--", f"-DUSER_CACHE_DIR={self.build_root / 'cache'}", *options,
        ]
        environ = dict(os.environ, LIZP_KCONFIG_REDACT="")
        environ.update(env or {})
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run(
                command, cwd=ZEPHYR.parent, env=environ, stdout=stream,
                stderr=subprocess.STDOUT, timeout=120,
            )
        self.assertEqual(result.returncode, 0 if error is None else 1, f"see {log}")
        text = log.read_text(encoding="utf-8")
        if error is not None:
            self.assertTrue(error in text, f"diagnostic missing: see {log}")
        return text

    def test_invalid_redaction_does_not_poison_disabled_retry(self):
        disabled = "-DCONFIG_LIZP_STATIC=n"
        self.configure(disabled)
        original_config, original_checksum = self.config.read_bytes(), self.checksum.read_bytes()
        self.configure(
            "-DCONFIG_LIZP_STATIC=y", error="redaction selector does not name an exact defined v1 key",
            env={"LIZP_KCONFIG_REDACT": "CP5_UNDEFINED"},
        )
        self.assertTrue(self.config.read_bytes() == original_config, "Zephyr .config changed")
        self.assertEqual(self.checksum.read_bytes(), original_checksum)
        self.assertNotIn("Merged configuration", self.configure(disabled))
        self.assertIn(b"# CONFIG_LIZP_STATIC is not set", self.config.read_bytes())
        self.assertFalse(self.output.parent.exists())
        self.assertFalse(list(self.image.glob(".lizp-cp5-*")))

    def test_invalid_redaction_does_not_poison_enabled_retry(self):
        original_arg = "-DCONFIG_MAIN_STACK_SIZE=1152"
        self.configure(original_arg)
        original_config, original_checksum = self.config.read_bytes(), self.checksum.read_bytes()
        mtime = self.output.stat().st_mtime_ns
        self.configure(
            "-DCONFIG_MAIN_STACK_SIZE=1280", error="redaction selector does not name an exact defined v1 key",
            env={"LIZP_KCONFIG_REDACT": "CP5_UNDEFINED"},
        )
        self.assertTrue(self.config.read_bytes() == original_config, "Zephyr .config changed")
        self.assertEqual(self.checksum.read_bytes(), original_checksum)
        self.assertNotIn("Merged configuration", self.configure(original_arg))
        symbols = json.loads(self.output.read_bytes())["symbols"]
        self.assertEqual(symbols["MAIN_STACK_SIZE"], {"type": "int", "state": "resolved", "value": 1152})
        self.assertEqual(self.output.stat().st_mtime_ns, mtime)

    def test_fresh_checksum_alias_is_not_written(self):
        self.checksum.parent.mkdir(parents=True)
        self.output.parent.mkdir()
        self.checksum.symlink_to(self.output)
        self.configure(error="snapshot would not be safe to publish")
        self.assertTrue(self.checksum.is_symlink())
        self.assertFalse(self.output.exists())
        self.assertFalse(self.config.exists())

    def test_existing_checksum_alias_is_not_replaced(self):
        self.configure()
        original = self.output.read_bytes()
        self.checksum.rename(self.checksum.with_suffix(".saved"))
        os.link(self.output, self.checksum)
        self.configure(error="snapshot would not be safe to publish")
        self.assertTrue(self.checksum.samefile(self.output))
        self.assertTrue(self.output.read_bytes() == original, "published snapshot changed")

    def test_late_checksum_alias_is_not_replaced(self):
        self.configure()
        original = self.output.read_bytes()
        self.configure(
            env={"LIZP_CP5_TEST_LATE_CHECKSUM_ALIAS": "1"},
            error="could not be safely published from this configure",
        )
        self.assertTrue(self.checksum.is_symlink() and self.checksum.samefile(self.output))
        self.assertTrue(self.output.read_bytes() == original, "published snapshot changed")

    def test_caller_pythonpath_in_disabled_and_enabled_configure(self):
        # A semicolon is legal within a POSIX path, and the separator on
        # Windows. Preserve the environment exactly in either case.
        caller = {"PYTHONPATH": "missing;path", "PYTHONDONTWRITEBYTECODE": "1"}
        self.configure("-DCONFIG_LIZP_STATIC=n", env=caller)
        self.assertFalse(self.output.parent.exists())
        self.assertFalse(list(self.image.glob(".lizp-cp5-*")))
        self.configure("-DCONFIG_LIZP_STATIC=y", env=caller)
        self.assertTrue(self.output.is_file())
        commands = subprocess.check_output(
            ["ninja", "-C", str(self.image), "-t", "commands", "menuconfig"], text=True, timeout=10
        )
        self.assertTrue("menuconfig.py" in commands, "did not inspect the menuconfig command")
        for marker in ("missing;path", "KCONFIG_FUNCTIONS=lizp_zephyr_kconfig_functions", "LIZP_CP5_GENERATION="):
            self.assertFalse(marker in commands, "bridge environment leaked into the menuconfig command")

    def test_single_keyword_redactions_from_environment_and_cmake(self):
        for variable in ("LIZP_KCONFIG_REDACT", "LIZP_CP5_TEST_CMAKE_REDACT"):
            for selector in ("OFF", "APPEND", "APPEND_STRING", "CACHE", "PARENT_SCOPE", "PROPERTY"):
                with self.subTest(variable=variable, selector=selector):
                    self.configure(env={variable: selector})
                    symbols = json.loads(self.output.read_bytes())["symbols"]
                    redacted = {key for key, record in symbols.items() if record.get("reason") == "redacted"}
                    self.assertEqual(redacted, {selector})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--build-dir", type=Path)
    options, remaining = parser.parse_known_args()
    suites = ["ResolvedModelTests"]
    if options.build_dir is not None:
        ConfigureTests.build_root = options.build_dir.resolve()
        ConfigureTests.build_root.mkdir(parents=True)  # Require a fresh output directory.
        ConfigureTests.build_root.chmod(0o700)
        suites.append("ConfigureTests")
    unittest.main(argv=[sys.argv[0], *remaining], defaultTest=suites)
