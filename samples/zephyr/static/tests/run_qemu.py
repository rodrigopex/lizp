#!/usr/bin/env python3
"""Run the sample ELF under QEMU and stop after its explicit success marker."""

from __future__ import annotations

import argparse
import os
import pathlib
import selectors
import subprocess
import sys
import time


SUCCESS = "LIZP_STATIC_SAMPLE_SUCCESS"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--elf", type=pathlib.Path, required=True)
    parser.add_argument("--qemu", default="qemu-system-arm")
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args()
    elf = args.elf.resolve()
    if not elf.is_file():
        parser.error(f"ELF does not exist: {elf}")
    command = [
        args.qemu, "-machine", "lm3s6965evb", "-nographic",
        "-monitor", "none", "-serial", "stdio", "-semihosting",
        "-kernel", str(elf),
    ]
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    if process.stdout is None:
        raise RuntimeError("failed to capture QEMU output")
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    output = bytearray()
    deadline = time.monotonic() + args.timeout
    found = False
    try:
        while time.monotonic() < deadline:
            for key, _ in selector.select(timeout=0.1):
                chunk = os.read(key.fileobj.fileno(), 4096)
                if chunk:
                    output.extend(chunk)
                    if SUCCESS.encode("ascii") in output:
                        found = True
                        break
                else:
                    selector.unregister(key.fileobj)
                    if not selector.get_map():
                        break
            if found or process.poll() is not None:
                break
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        selector.close()
        remaining, _ = process.communicate(timeout=2)
        output.extend(remaining)
        found = found or SUCCESS.encode("ascii") in output

    text = output.decode("utf-8", errors="replace")
    sys.stdout.write(text)
    if not found:
        print(f"QEMU did not report {SUCCESS} within {args.timeout:g} seconds",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
