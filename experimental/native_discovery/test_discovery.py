"""Run with ZEPHYR_SDK_INSTALL_DIR set; never substitute a host compiler."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from discover import HERE, SDK, SYMBOLS, TARGET, extract
from generate import generate
from run import check_contract, configuration, golden


class DiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sdk = SDK(os.environ["ZEPHYR_SDK_INSTALL_DIR"])
        cls.source = (HERE / "sensor.h").read_text()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.header = self.out / "sensor.h"
        self.header.write_text(self.source)

    def test_no_host_fallback(self):
        with self.assertRaisesRegex(ValueError, "not a Zephyr SDK"):
            SDK(self.out)
        (self.out / "cmake").mkdir()
        (self.out / "cmake/Zephyr-sdkConfig.cmake").touch()
        (self.out / "sdk_version").write_text("1.0.1")
        clang = self.out / "llvm/bin/clang"
        clang.parent.mkdir(parents=True)
        clang.symlink_to(self.sdk.clang)
        with self.assertRaisesRegex(ValueError, "outside SDK"):
            SDK(self.out)

    def test_artifact_parity_and_grants(self):
        for enabled in (0, 1):
            flags = configuration(enabled)
            artifacts = []
            for backend in ("clang", "dwarf"):
                api, layout = extract(self.sdk, backend, self.out, flags)
                self.assertEqual(api, golden(enabled))
                self.assertEqual(set(api["symbols"]), set(SYMBOLS))
                generate(self.out, api, layout)
                artifacts.append({name: (self.out / name).read_bytes() for name in
                                  ("sensor.manifest.json", "sensor.lizp", "sensor_bindings.h",
                                   "sensor_bindings.c", "trait.lizp", "bvm_machine_monitor.c")})
            self.assertEqual(*artifacts)
            grants = json.loads(artifacts[0]["sensor.manifest.json"])["grants"]
            self.assertEqual([b["name"] for b in grants], [
                "sensor.read", "sample.valid", "sample.temperature", "sensor.limit", "alarm.activate"])
            self.assertNotIn(b"sensor_reset", artifacts[0]["sensor.lizp"])

    def test_changed_contract(self):
        for before, after in (
            ("int32_t temperature;", "int16_t temperature;"),
            ("int32_t temperature;", "int32_t temperature; uint8_t extra;"),
            ("    bool valid;", ""),
            ("uint32_t raw);", "uint16_t raw);"),
            ("const struct calibration *config", "struct calibration *config"),
            ("(2 * 4)", "(2 * 5)"),
        ):
            self.header.write_text(self.source.replace(before, after))
            for backend in ("clang", "dwarf"):
                with self.subTest(change=after, backend=backend):
                    api, _ = extract(self.sdk, backend, self.out, configuration(1))
                    with self.assertRaisesRegex(ValueError, "contract mismatch"):
                        check_contract(api, golden(1))

    def test_unsupported_bit_field(self):
        self.header.write_text(self.source.replace("bool valid;", "bool valid : 1;"))
        for backend in ("clang", "dwarf"):
            with self.assertRaisesRegex(ValueError, "unsupported"):
                extract(self.sdk, backend, self.out, configuration(1))

    def test_stale_enum_abi_rejected(self):
        api, layout = extract(self.sdk, "clang", self.out, configuration(1))
        generate(self.out, api, layout)
        result = subprocess.run([self.sdk.gcc, *TARGET, "-DWITH_HUMIDITY=1", "-fno-short-enums",
                                 "-fsyntax-only", self.out / "sensor_bindings.c"],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("enum size", result.stderr)

    def test_stale_binding_rejected_by_target_compiler(self):
        flags = configuration(1)
        generate(self.out, *extract(self.sdk, "clang", self.out, flags))
        self.header.write_text(self.source.replace("uint16_t scale;", "int16_t scale;"))
        result = subprocess.run([self.sdk.gcc, *TARGET, *flags, "-fsyntax-only",
                                 self.out / "sensor_bindings.c"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("scale", result.stderr)


if __name__ == "__main__":
    unittest.main()
