"""Check the effective compiler and linker settings of the Phase 0B sweep."""

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "controller"))
from timing import compiler_options


EXPECTED = {
    "o2": ("-O2", False, False),
    "os-local": ("-Os", False, True),
    "os-lto": ("-Os", True, True),
    "o2-lto": ("-O2", True, True),
}
BASE_SWEEP = ("o2", "os-local", "os-lto")
LEVELS = ("-O0", "-O1", "-O2", "-O3", "-Os", "-Oz", "-Og", "-Ofast", "-O")


def has_lto(flags: list[str]) -> bool:
    enabled = False
    for flag in flags:
        if flag == "-flto" or flag.startswith("-flto="):
            enabled = True
        elif flag == "-fno-lto":
            enabled = False
    return enabled


def audit(root: Path, configs: tuple[str, ...] = BASE_SWEEP) -> dict:
    result = {}
    for mode in configs:
        expected_level, expected_lto, expected_isr = EXPECTED[mode]
        result[mode] = {}
        for engine, source in (("verified", "bvm.c"), ("lua", "lvm.c")):
            build = root / mode / engine
            options = compiler_options(build)
            entries = json.loads((build / "compile_commands.json").read_text(encoding="utf-8"))
            commands = [row["command"] for row in entries if Path(row["file"]).name == source]
            if len(commands) != 1:
                raise ValueError(f"{build}: expected one compile command for {source}")
            compile_flags = shlex.split(commands[0])
            levels = [flag for flag in compile_flags if flag in LEVELS]
            compile_lto = has_lto(compile_flags)
            links = subprocess.check_output(
                ["ninja", "-C", str(build), "-t", "commands", "zephyr/zephyr.elf"], text=True)
            final = [line for line in links.splitlines() if " -o zephyr/zephyr.elf " in line]
            if len(final) != 1:
                raise ValueError(f"{build}: expected one final link command")
            link_lto = has_lto(shlex.split(final[0]))
            expected_options = {
                "SIZE_OPTIMIZATIONS": expected_level == "-Os",
                "SPEED_OPTIMIZATIONS": expected_level == "-O2",
                "LTO": expected_lto,
                "ISR_TABLES_LOCAL_DECLARATION": expected_isr,
            }
            if (levels[-1:] != [expected_level] or compile_lto != expected_lto
                    or link_lto != expected_lto or options != expected_options):
                raise ValueError(f"{build}: unexpected flags: "
                                 f"{levels}, compile LTO={compile_lto}, "
                                 f"link LTO={link_lto}, Kconfig={options}")
            result[mode][engine] = {
                "source": source, "optimization": levels[-1], "compile_lto": compile_lto,
                "link_lto": link_lto, "local_isr_table": expected_isr,
            }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sweep", type=Path)
    parser.add_argument("--config", choices=EXPECTED, action="append",
                        help="audit only the named configurations")
    args = parser.parse_args()
    print(json.dumps(audit(args.sweep, tuple(args.config or BASE_SWEEP)), indent=2))
