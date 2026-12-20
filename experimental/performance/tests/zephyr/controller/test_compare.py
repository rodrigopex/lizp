import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from compare import check_symbols, qemu_command


class SamplingSymbolsTests(unittest.TestCase):
    def test_lto_still_requires_verified_storage_and_package_code(self):
        markers = ("bvm_manifest_entries", "package", "scratch", "verified",
                   "bvm_package_next_entry.lto_priv.0", "bvm_sha256_update")
        with patch("compare.build_tool", return_value="nm"), patch("compare.subprocess.check_output") as nm:
            def check():
                check_symbols(Path("sampling"), bvm=True, verified=True, standalone=True, lto=True)

            nm.return_value = "\n".join(markers)
            check()
            for missing in markers:
                nm.return_value = "\n".join(symbol for symbol in markers if symbol != missing)
                with self.subTest(missing=missing), self.assertRaises(ValueError):
                    check()


class QemuCommandTests(unittest.TestCase):
    def test_machine_matches_the_built_board(self):
        with TemporaryDirectory() as temporary:
            build = Path(temporary)
            cache = build / "CMakeCache.txt"
            for board, tool, machine in (
                ("qemu_cortex_m3", "qemu-system-arm", "lm3s6965evb"),
                ("qemu_riscv32", "qemu-system-riscv32", "virt"),
            ):
                with self.subTest(board=board):
                    cache.write_text(f"BOARD:STRING={board}\nQEMU:FILEPATH=/sdk/bin/{tool}\n",
                                     encoding="utf-8")
                    command = qemu_command(build)
                    self.assertEqual(command[0], f"/sdk/bin/{tool}")
                    self.assertEqual(command[command.index("-machine") + 1], machine)
                    self.assertEqual(command[-2:], ["-kernel", str(build / "zephyr/zephyr.elf")])

    def test_unknown_board_is_rejected(self):
        with TemporaryDirectory() as temporary:
            build = Path(temporary)
            (build / "CMakeCache.txt").write_text("BOARD:STRING=nrf52833dk\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "supported QEMU boards"):
                qemu_command(build)


if __name__ == "__main__":
    unittest.main()
