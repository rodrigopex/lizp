#!/usr/bin/env python3
"""Exercise QEMU pipe handling without requiring an emulator."""

from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile
import time
import unittest


RUNNER = pathlib.Path(__file__).with_name("run_qemu.py")
SUCCESS = b"LIZP_STATIC_SAMPLE_SUCCESS"


class QemuCaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.elf = self.root / "sample.elf"
        self.elf.write_bytes(b"test ELF placeholder")
        self.qemu = self.root / "qemu-system-arm"

    def run_child(self, script: str, timeout: float = 1.0):
        self.qemu.write_text(
            "#!/usr/bin/env python3\n" + script, encoding="utf-8"
        )
        self.qemu.chmod(0o755)
        start = time.monotonic()
        result = subprocess.run(
            [sys.executable, "-B", str(RUNNER), "--elf", str(self.elf),
             "--qemu", str(self.qemu), "--timeout", str(timeout)],
            text=True, capture_output=True, check=False, timeout=3,
        )
        return result, time.monotonic() - start

    def test_multiple_lines_in_one_write_keep_success_marker(self):
        result, _ = self.run_child(
            "import os\n"
            "os.write(1, b'boot line\\nLIZP_STATIC_SAMPLE_SUCCESS\\n')\n"
            "import time; time.sleep(5)\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("boot line", result.stdout)
        self.assertIn(SUCCESS.decode(), result.stdout)

    def test_split_marker_is_accumulated(self):
        result, _ = self.run_child(
            "import os, time\n"
            "os.write(1, b'LIZP_STATIC_')\n"
            "time.sleep(0.05)\n"
            "os.write(1, b'SAMPLE_SUCCESS\\n')\n"
            "time.sleep(5)\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(SUCCESS.decode(), result.stdout)

    def test_partial_line_does_not_block_past_deadline(self):
        result, elapsed = self.run_child(
            "import os, time\n"
            "os.write(1, b'partial line without newline')\n"
            "time.sleep(5)\n",
            timeout=0.2,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertLess(elapsed, 1.5)
        self.assertIn("partial line", result.stdout)

    def test_premature_eof_and_no_output_are_reported(self):
        eof_result, _ = self.run_child("pass\n", timeout=0.5)
        self.assertNotEqual(eof_result.returncode, 0)
        self.assertIn("did not report", eof_result.stderr)
        silent_result, elapsed = self.run_child(
            "import time; time.sleep(5)\n", timeout=0.2
        )
        self.assertNotEqual(silent_result.returncode, 0)
        self.assertLess(elapsed, 1.5)
        self.assertIn("did not report", silent_result.stderr)


if __name__ == "__main__":
    unittest.main()
