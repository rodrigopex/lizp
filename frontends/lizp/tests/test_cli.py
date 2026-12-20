import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


class RawCompilerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "demo.lizp"
        self.output = self.root / "out"

    def run_lizpc(self, text, *options):
        self.source.write_text(text, encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-B", str(ROOT / "tools/lizpc"), str(self.source),
             *options, "--out-dir", str(self.output)],
            cwd=self.root, capture_output=True, text=True)

    def test_no_natives(self):
        result = self.run_lizpc("(behavior answer 42)", "--emit", "raw")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.output / "demo.bvm").read_bytes(),
                         bytes.fromhex("01 01 2a 00 00 00 00"))
        layout = (self.output / "demo_layout.h").read_text()
        self.assertIn("LIZP_RAW_STACK_CELLS = 1, LIZP_RAW_NATIVE_COUNT = 0", layout)
        self.assertIn("#define lizp_raw_natives NULL", layout)

    def test_table_order_matches_raw_instructions(self):
        result = self.run_lizpc("""
(native demo.unused () void unused)
(native demo.sink (i32) void Sink)
(native demo.source () i32 Source)
(import demo)
(behavior demo (demo.sink (demo.source)))
""", "--emit", "raw")
        self.assertEqual(result.returncode, 0, result.stderr)
        code = (self.output / "demo.bvm").read_bytes()
        self.assertEqual(code, bytes.fromhex("07 01 00 07 00 00 00"))
        include = (self.output / "demo.inc").read_text()
        self.assertEqual(bytes(int(cell, 16) for cell in re.findall(r"0x([0-9a-f]{2})", include)),
                         code)
        layout = (self.output / "demo_layout.h").read_text()
        self.assertIn("LIZP_RAW_NATIVE_COUNT = 2", layout)
        self.assertLess(layout.index(".call = &Sink, .args = 1, .results = 0"),
                        layout.index(".call = &Source, .args = 0, .results = 1"))
        self.assertNotIn("unused", layout)

    def test_invalid_raw_source_is_rejected_without_artifacts(self):
        cases = (
            ("(native a.one (void) i32 func)\n(behavior demo 42)", "native type"),
            ("(native a.one () void a.func)\n(behavior demo 42)", "C function name"),
            ("(native a.one () i32 func)\n(native a.one () i32 func)\n(behavior demo 42)",
             "duplicate native declaration"),
            ("(defnative a.one :args () :returns i32 :c-function func :id 1 "
             ":effects nonblocking :binding adapter)\n(behavior demo 42)",
             "instance or package output"),
            ("(behavior demo (defentry other () 42))", "other"),
            ("(behavior demo (defvar n 1 :type i32) n)", "does not support data slots"),
        )
        for source, diagnostic in cases:
            with self.subTest(source=source):
                result = self.run_lizpc(source, "--emit", "raw")
                self.assertEqual(result.returncode, 1)
                self.assertIn(diagnostic, result.stderr)
                self.assertFalse(self.output.exists())


class CliOutputModeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = ROOT / "tests/fixtures/native_setup/setup.lizp"
        self.declarations = "tests/fixtures/native_setup/sampling.h"

    def run_lizpc(self, name, *options, declarations=True):
        output = self.root / name
        declaration_options = (("--declarations", self.declarations)
                               if declarations else ())
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT / "tools/lizpc"), str(self.source),
             *options, *declaration_options,
             "--out-dir", str(output)],
            cwd=ROOT, capture_output=True, text=True)
        return result, output

    def artifacts(self, path):
        return {item.name: item.read_bytes() for item in path.iterdir()}

    def test_instance_is_default_and_matches_explicit_instance(self):
        common = ("--embedded-instance", "bvm_behavior_setup",
                  "--grant", "11", "--grant", "12", "--grant", "13", "--grant", "21")
        default, default_dir = self.run_lizpc("default", *common)
        explicit, explicit_dir = self.run_lizpc("explicit", "--emit", "instance", *common)
        self.assertEqual(default.returncode, 0, default.stderr)
        self.assertEqual(explicit.returncode, 0, explicit.stderr)
        self.assertEqual(self.artifacts(default_dir), self.artifacts(explicit_dir))

    def test_trim_is_opt_in_and_matches_trusted_embedding(self):
        self.source = self.root / "example.lizp"
        self.source.write_text(
            "(interface 5)\n(behavior example (defvar n 0) (setf n 2) n)\n",
            encoding="utf-8")
        common = ("--embedded-instance", "bvm_behavior_example")
        packages = []
        for name, options in (("default", ()), ("trim", ("--trim-discarded-reloads",)),
                              ("trusted", ("--trusted-embedded", "--trim-discarded-reloads"))):
            result, output = self.run_lizpc(name, *common, *options)
            self.assertEqual(result.returncode, 0, result.stderr)
            packages.append((output / "package.bvmp").read_bytes())
        original, trimmed, trusted = packages
        self.assertEqual(original[:6], b"BVMP\x01\x00")
        self.assertEqual(trimmed[:6], original[:6])
        self.assertEqual(len(trimmed), len(original) - 4)
        self.assertEqual(trimmed, trusted)

    def test_legacy_package_with_embedded_instance_matches_instance(self):
        grants = ("--grant", "11", "--grant", "12", "--grant", "13", "--grant", "21")
        instance, instance_dir = self.run_lizpc(
            "instance", "--embedded-instance", "bvm_behavior_setup", *grants)
        package, package_dir = self.run_lizpc(
            "package", "--emit", "package", "--embedded-instance",
            "bvm_behavior_setup", *grants)
        self.assertEqual(instance.returncode, 0, instance.stderr)
        self.assertEqual(package.returncode, 0, package.stderr)
        self.assertEqual(self.artifacts(instance_dir), self.artifacts(package_dir))

    def test_package_standalone_and_trusted_legacy_spelling(self):
        standalone, standalone_dir = self.run_lizpc(
            "standalone", "--emit", "package")
        trusted, trusted_dir = self.run_lizpc(
            "trusted", "--emit", "package", "--embedded-instance",
            "bvm_behavior_setup", "--trusted-embedded")
        self.assertEqual(standalone.returncode, 0, standalone.stderr)
        self.assertTrue((standalone_dir / "package.bvmp").exists())
        self.assertEqual(trusted.returncode, 0, trusted.stderr)
        self.assertTrue((trusted_dir / "bvm_behavior_setup.h").exists())

    def test_invalid_options_fail_without_output(self):
        cases = (
            ((), "instance output requires --embedded-instance", True),
            (("--embedded-instance", "bvm_behavior_setup"),
             "instance output requires --declarations", False),
            (("--emit", "instance"), "instance output requires --embedded-instance", True),
            (("--emit", "instance", "--embedded-instance", "bvm_behavior_setup"),
             "instance output requires --declarations", False),
            (("--emit", "package"), "--emit package requires --declarations", False),
            (("--emit", "raw", "--trim-discarded-reloads"),
             "--trim-discarded-reloads requires package or instance output without --trait", False),
            (("--emit", "package", "--trait", "example.lizp", "--trim-discarded-reloads"),
             "--trim-discarded-reloads requires package or instance output without --trait", False),
            (("--emit", "raw", "--embedded-instance", "bvm_behavior_setup"),
             "package build options are not supported with --emit raw", False),
            (("--emit", "raw"), "package build options are not supported with --emit raw", True),
        )
        for options, diagnostic, declarations in cases:
            with self.subTest(options=options, declarations=declarations):
                result, output = self.run_lizpc("invalid", *options, declarations=declarations)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(diagnostic, result.stderr)
                self.assertFalse(output.exists())
