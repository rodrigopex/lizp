"""Parser checks and a pair of already-built Zephyr firmware images."""
import json
import os
from pathlib import Path
import select
import subprocess
import time
import unittest

from imports import HERE, ROOT, parse
from build_interface import require_match
from discover import SDK
from frontends.lizp.reader import Diagnostic


class ImportTests(unittest.TestCase):
    def test_local_first_and_exact_c_spelling(self):
        items = parse('(import "sensor.h" (:struct (reading SensorSample)) '
                      '(:variable current_sample) (:function (sensor.read Sensor_Read)))')
        self.assertEqual(items["struct SensorSample"].local, "reading")
        self.assertEqual(items["current_sample"].local, "current_sample")
        self.assertEqual(items["Sensor_Read"].local, "sensor.read")

    def test_explicit_groups(self):
        items = parse('(import "sensor.h" (:function (function sensor_read) reset) '
                      '(:constant (limit MAX_TEMP)))')
        self.assertEqual(items["sensor_read"].local, "function")
        self.assertEqual(items["reset"].kind, "function")
        self.assertEqual(items["MAX_TEMP"].kind, "constant")
        for group in ("sensor_read", "(function sensor_read)", "(read sensor_read)",
                      "(:function)", "(:unknown x)"):
            with self.subTest(group=group), self.assertRaisesRegex(Diagnostic, "nonempty"):
                parse(f'(import "sensor.h" {group})')

    def test_invalid_imports(self):
        for text in ('(from "sensor.h" (import (function sensor_read)))',
                     '(import "sensor.h")',
                     '(import "../not.h" (:struct device))',
                     '(import "sensor.h" (:variable (x a) (X b)))',
                     '(import "sensor.h" (:function (x a) (y a)))',
                     '(import "sensor.h" (:function (x c-function)))',
                     '(import "sensor.h" (:struct (x a b)))'):
            with self.subTest(text=text), self.assertRaises(Diagnostic):
                parse(text)

    def test_layout_disagreement(self):
        with self.assertRaisesRegex(ValueError, "layout mismatch"):
            require_match(({}, {"size": 20}), ({}, {"size": 24}))


def boot(qemu, elf):
    """Zephyr idles after main; terminate QEMU once the serial verdict arrives."""
    command = [qemu, "-cpu", "cortex-m3", "-machine", "lm3s6965evb", "-nographic", "-kernel", elf]
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as proc:
        output = bytearray()
        end = time.monotonic() + 10
        try:
            while select.select([proc.stdout], [], [], max(0, end - time.monotonic()))[0]:
                chunk = os.read(proc.stdout.fileno(), 4096)
                if not chunk:
                    break
                output.extend(chunk)
                if b"FAIL:" in output or b"\nPASS:" in output and output.endswith(b"\n"):
                    break
                if len(output) > 65536 or time.monotonic() >= end:
                    break
        finally:
            proc.terminate()
        return output.decode(errors="replace").replace("\r", "")


class BoardTests(unittest.TestCase):
    def test_configured_images(self):
        sdk = SDK(os.environ["ZEPHYR_SDK_INSTALL_DIR"])
        qemu = sdk.tool("hosttools/usr/bin/qemu-system-arm")
        items = parse((HERE / "imports.lizp").read_text())
        catalogs = []
        sizes = []
        for enabled, name in enumerate(("discovery-zephyr", "discovery-named")):
            build = ROOT / "build" / name
            gen = build / "interface"
            manifest = json.loads((gen / "board.manifest.json").read_text())
            self.assertEqual(manifest["aliases"], {k: i.local for k, i in items.items()})
            self.assertEqual({g["name"] for g in manifest["grants"]},
                             {"device.ready", "gpio.ready", "bus.size", "board.baud"})
            self.assertNotIn("active-low", (gen / "trait.lizp").read_text())
            self.assertIn("(constant pin-spec", (gen / "board.lizp").read_text())
            self.assertEqual(manifest["layout"]["name_enabled"], enabled)
            self.assertEqual(manifest["catalog"]["constants"]["GPIO_ACTIVE_LOW"], 1)
            self.assertEqual(manifest["catalog"]["constants"]["BOARD_BAUD"], 115200)
            catalogs.append(manifest["catalog"])
            sizes.append(manifest["layout"]["channel_size"])
            output = boot(qemu, build / "zephyr/zephyr.elf")
            print(output, end="")
            self.assertIn("baud=115200 result=4\nbaud=115201 result=0\n"
                          f"PASS: discovery channel={sizes[-1]}\n", output)
        self.assertEqual(*catalogs)
        self.assertEqual(sizes[1] - sizes[0], 4)


if __name__ == "__main__":
    unittest.main()
