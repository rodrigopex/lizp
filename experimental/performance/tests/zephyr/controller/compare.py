#!/usr/bin/env python3
"""Boot controller variants and check the same golden trace and build boundary."""

import argparse
import os
from pathlib import Path
import re
import selectors
import subprocess
import time


# (fan on, fault latched, report status or -1 if no report)
EXPECTED = [
    (0, 0, 0),   # Startup heartbeat.
    (0, 0, -1),  # Below the normal turn-on threshold.
    (1, 0, 1),   # At the normal turn-on threshold.
    (1, 0, -1),  # Hysteresis keeps the fan on.
    (0, 0, 0),   # At the normal turn-off threshold.
    (0, 0, 4),   # First blocked tick; entering low power does not reset the delay.
    (0, 0, -1),  # Second blocked tick, even at the low-power turn-on threshold.
    (0, 0, -1),  # Delay expired, but temperature is below the new threshold.
    (1, 0, 5),   # At the low-power turn-on threshold.
    (1, 0, -1),  # Low-power hysteresis keeps the fan on.
    (0, 1, 6),   # Sensor failure overrides the fan.
    (0, 1, -1),  # Acknowledgement while failed does not clear the latch.
    (0, 1, -1),  # Sensor recovery without acknowledgement does not clear it either.
    (1, 0, 5),   # Acknowledge after the lockout already elapsed during the fault.
    (0, 1, 6),   # A second fault forces the fan off and starts a fresh lockout.
    (0, 0, 4),   # Early acknowledgement clears fault but not the restart delay.
    (0, 0, -1),  # Still blocked for the second tick.
    (1, 0, 5),   # Restart on the first eligible tick.
    (1, 0, 5),   # Heartbeat reports unchanged status.
    (0, 0, 4),   # At the low-power turn-off threshold.
    (0, 0, 0),   # Returning to normal also preserves the restart delay.
    (0, 0, -1),  # Second blocked tick at the normal turn-on threshold.
    (1, 0, 1),   # Restart on expiry, at the same temperature.
    (0, 0, 0),   # Shut off again.
    (0, 0, -1),  # Let the delay expire before replaying the scenario.
    (0, 0, -1),
]
STACK = re.compile(r"STACK (first|steady) (\d+)/(\d+)")
TRACE = re.compile(r"TRACE (first|steady) (\d+) ([01]) ([01]) (-1|[0-7])")
QEMU_BOARDS = {
    "qemu_cortex_m3": ("-cpu", "cortex-m3", "-machine", "lm3s6965evb"),
    # Match the pinned Zephyr qemu_riscv32 board's default machine and CPU.
    "qemu_riscv32": ("-machine", "virt", "-bios", "none", "-m", "256", "-cpu",
                     "rv32i,i=on,m=on,a=on,f=on,d=on,c=on,zicsr=on,zifencei=on,zkr=on,pmp=on,u=on"),
}


def build_tool(build: Path, variable: str) -> str:
    cache = (build / "CMakeCache.txt").read_text(encoding="utf-8")
    tool = re.search(rf"^{variable}:FILEPATH=(.+)$", cache, re.MULTILINE)
    if tool is None:
        raise ValueError(f"{variable} not found in {build}/CMakeCache.txt")
    return tool.group(1)


def qemu_command(build: Path) -> list[str]:
    cache = (build / "CMakeCache.txt").read_text(encoding="utf-8")
    board = re.search(r"^BOARD:STRING=(.+)$", cache, re.MULTILINE)
    if board is None or board[1] not in QEMU_BOARDS:
        raise ValueError(f"{build}: expected one of the supported QEMU boards: {', '.join(QEMU_BOARDS)}")
    return [
        build_tool(build, "QEMU"), *QEMU_BOARDS[board[1]],
        "-display", "none", "-monitor", "none", "-serial", "stdio",
        "-no-reboot", "-net", "none", "-kernel", str(build / "zephyr/zephyr.elf"),
    ]


def read_console(build: Path) -> list[str]:
    with subprocess.Popen(qemu_command(build), stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        assert proc.stdout is not None
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            output = bytearray()
            deadline = time.monotonic() + 20
            try:
                while time.monotonic() < deadline:
                    if not selector.select(max(0, deadline - time.monotonic())):
                        break
                    chunk = os.read(proc.stdout.fileno(), 4096)
                    if not chunk:
                        break
                    output.extend(chunk)
                    if any(marker in output for marker in
                           (b"CONTROLLER DONE", b"CONTROLLER FAILED", b"ZEPHYR FATAL")):
                        break
            finally:
                if proc.poll() is None:
                    proc.kill()
    lines = output.decode(errors="replace").splitlines()
    if ("CONTROLLER DONE" not in lines or "CONTROLLER FAILED" in lines
            or b"ZEPHYR FATAL" in output):
        raise ValueError(f"{build}: incomplete or failed run:\n" + "\n".join(lines))
    return lines


def check(build: Path) -> dict[str, tuple[int, int]]:
    return check_trace(read_console(build), str(build))


def check_trace(lines: list[str], source: str) -> dict[str, tuple[int, int]]:
    check_golden(lines, source)
    return check_stacks(lines, source)


def check_stacks(lines: list[str], source: str) -> dict[str, tuple[int, int]]:
    stacks: dict[str, tuple[int, int]] = {}
    for line in lines:
        if match := STACK.fullmatch(line):
            label, used, capacity = match.groups()
            if label in stacks or not 0 < int(used) < int(capacity):
                raise ValueError(f"{source}: invalid stack report: {line}")
            stacks[label] = (int(used), int(capacity))
    if stacks.keys() != {"first", "steady"}:
        raise ValueError(f"{source}: missing stack report: {stacks}")
    return stacks


def check_golden(lines: list[str], source: str) -> None:
    traces: dict[str, list[tuple[int, ...]]] = {"first": [], "steady": []}
    for line in lines:
        if match := TRACE.fullmatch(line):
            label, *fields = match.groups()
            traces[label].append(tuple(map(int, fields)))

    expected = [(tick, *row) for tick, row in enumerate(EXPECTED)]
    for label, trace in traces.items():
        if trace != expected:
            raise ValueError(f"{source}: {label} trace mismatch:\n"
                             f"expected {expected}\nactual   {trace}")


def check_packages(verified: Path, trusted: Path,
                   behaviors: tuple[str, ...] = ("climate", "fault", "report")) -> None:
    for behavior in behaviors:
        path = Path("generated", behavior, "package.bvmp")
        if (verified / path).read_bytes() != (trusted / path).read_bytes():
            raise ValueError(f"{behavior}: compiler artifacts differ between BVM variants")


def check_symbols(build: Path, *, bvm: bool, verified: bool, lua: bool = False,
                  lto: bool = False, standalone: bool = False) -> None:
    symbols = subprocess.check_output([
        build_tool(build, "CMAKE_NM"), "--defined-only", str(build / "zephyr/zephyr.elf"),
    ], text=True)
    # LTO can inline the public calls entirely. Keep checking the runtime,
    # but use its firmware instance and verifier backing when that happens.
    vm_marker = (r"\b(?:bvm_exec_inst(?:_entry)?|bvm_manifest_config)\b" if lto
                 else r"\bbvm_exec_inst(?:_entry)?\b")
    if standalone:
        vm_marker = r"\bbvm_manifest_entries\b" if lto else r"\bbvm_exec_entry\b"
    if (re.search(vm_marker, symbols) is not None) != bvm:
        raise ValueError(f"{build}: unexpected presence or absence of the BVM executor")
    if verified:
        if not lto:
            expected = ("bvm_package_verify", "bvm_sha256_init")
        elif standalone:
            # The sampling harness owns its own verifier backing rather than
            # using an embedded instance. GCC inlines bvm_exec_entry here.
            expected = ("package", "scratch", "verified", "bvm_package_next_entry")
        else:
            expected = ("bvm_manifest_package", "bvm_manifest_scratch")
        for symbol in expected:
            if not re.search(rf"\b{symbol}\b", symbols):
                raise ValueError(f"{build}: missing {symbol}")
        if lto and not re.search(r"\bbvm_sha256_update\b|\bbvm_sha256\.c\.[0-9a-f]+\b", symbols):
            raise ValueError(f"{build}: missing SHA-256 symbol or GCC LTO source marker")
    elif re.search(r"\bbvm_(?:package_\w+|sha256_\w+|exec_raw)\b", symbols):
        raise ValueError(f"{build}: unexpected package, SHA or raw execution symbol")
    lua_marker, lua_call = ("luaV_execute", "luaD_pcall") if lto else ("lua_newstate", "lua_pcallk")
    if (re.search(rf"\b{lua_marker}\b", symbols) is not None) != lua:
        raise ValueError(f"{build}: unexpected presence or absence of the Lua runtime")
    if lua and (not re.search(rf"\b{lua_call}\b", symbols) or
                re.search(r"\b(?:luaX_lex|luaL_openlibs)\b", symbols)):
        raise ValueError(f"{build}: expected precompiled Lua without standard libraries")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("c_build", type=Path)
    parser.add_argument("bvm_build", type=Path)
    parser.add_argument("--trusted-build", type=Path)
    parser.add_argument("--lua-build", type=Path)
    args = parser.parse_args()
    builds = [("C", args.c_build), ("target verified", args.bvm_build)]
    if args.trusted_build is not None:
        check_packages(args.bvm_build, args.trusted_build)
        builds.append(("trusted embedded", args.trusted_build))
    if args.lua_build is not None:
        builds.append(("Lua", args.lua_build))
    for name, build in builds:
        stacks = check(build)
        check_symbols(build, bvm=name in ("target verified", "trusted embedded"),
                      verified=name == "target verified", lua=name == "Lua")
        print(f"{name}: both traces match; " + ", ".join(
            f"{label} stack {used}/{capacity} B" for label, (used, capacity) in stacks.items()))


if __name__ == "__main__":
    main()
