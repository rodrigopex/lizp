#!/usr/bin/env python3
"""Run the qemu_cortex_m3 image without Twister's Unix-socket harness."""

import argparse
import math
import os
import selectors
import subprocess
import sys
import time
from pathlib import Path


SUCCESS = b"BVM_SETUP_ZTEST_SUCCESS"
ZTEST_SUCCESS = b"PROJECT EXECUTION SUCCESSFUL"
FAILURE_MARKERS = (
    b"FAIL -",
    b"PROJECT EXECUTION FAILED",
    b"ZTEST_FAIL",
)


def run(qemu: Path, elf: Path, timeout: float) -> int:
    command = [
        str(qemu),
        "-cpu", "cortex-m3",
        "-machine", "lm3s6965evb",
        "-display", "none",
        "-monitor", "none",
        "-serial", "stdio",
        "-no-reboot",
        "-net", "none",
        "-kernel", str(elf),
    ]
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
    )
    assert process.stdout is not None
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    output = bytearray()
    deadline = time.monotonic() + timeout
    success_seen = False
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        for key, _ in selector.select(min(remaining, 0.25)):
            chunk = os.read(key.fd, 4096)
            if not chunk:
                selector.unregister(key.fileobj)
                continue
            output.extend(chunk)
            if SUCCESS in output and ZTEST_SUCCESS in output:
                success_seen = True
                break
            if any(marker in output for marker in FAILURE_MARKERS):
                break
        if success_seen or any(marker in output for marker in FAILURE_MARKERS):
            break
        if process.poll() is not None and not selector.get_map():
            break

    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    selector.close()
    if process.stdout is not None:
        process.stdout.close()
    sys.stdout.buffer.write(output)
    if output and not output.endswith(b"\n"):
        sys.stdout.buffer.write(b"\n")

    if time.monotonic() >= deadline and not success_seen:
        print(f"QEMU timed out after {timeout:g} seconds", file=sys.stderr)
        return 1
    if any(marker in output for marker in FAILURE_MARKERS):
        print("Zephyr/Ztest failure marker detected", file=sys.stderr)
        return 1
    if not success_seen:
        print("missing the BVM success marker or Ztest success summary", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True, help="qemu-system-arm executable")
    parser.add_argument("--elf", type=Path, required=True, help="built zephyr.elf")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0.0:
        parser.error("--timeout must be finite and positive")
    if not args.qemu.is_file():
        parser.error(f"QEMU executable not found: {args.qemu}")
    if not args.elf.is_file():
        parser.error(f"Zephyr ELF not found: {args.elf}")
    return run(args.qemu, args.elf, args.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
