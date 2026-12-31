"""Compile a monitoring update after both firmware layouts have linked."""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from samples.host.machine_contract.run import _copy_compiler, compile_isolated


SAMPLE = Path(__file__).resolve().parent
CONTRACT = "machine-contract.lizp"
UPDATE = "update.lizp"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="parent directory for retained artifacts")
    parser.add_argument("contract", type=Path, help="export for both linked monitoring executables")
    parser.add_argument("binaries", type=Path, nargs=2)
    args = parser.parse_args()
    if not all(binary.is_file() for binary in args.binaries):
        parser.error("link both monitoring executables before compiling the update")

    args.output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=args.output.resolve()))
    print(f"Monitoring artifacts: {run}", flush=True)
    compiler = run / "compiler"
    _copy_compiler(compiler)
    consumer = run / "consumer"
    consumer.mkdir()
    shutil.copyfile(args.contract, consumer / CONTRACT)
    shutil.copyfile(SAMPLE / UPDATE, consumer / UPDATE)
    update = compile_isolated(compiler, consumer, UPDATE, CONTRACT, "update")

    # Simulate a stale contract without corrupting the wire framing or
    # exceeding any limit: this native ID is unknown to the linked firmware.
    contract = (consumer / CONTRACT).read_bytes()
    alarm_grant = b"(native alarm.activate :id 11 "
    if contract.count(alarm_grant) != 1:
        raise RuntimeError("expected one public alarm grant with ID 11")
    (consumer / "stale-contract.lizp").write_bytes(contract.replace(
        alarm_grant, b"(native alarm.activate :id 19 "))
    rejected = compile_isolated(compiler, consumer, UPDATE, "stale-contract.lizp", "rejected")
    if (update / "resources.json").read_bytes() != (rejected / "resources.json").read_bytes():
        raise RuntimeError("stale and current packages must have identical resource requirements")

    # No larger buffer may be introduced without a new machine capacity.
    source = (consumer / UPDATE).read_text(encoding="ascii")
    old_buffer = "(make-string-buffer 16)"
    if source.count(old_buffer) != 1:
        raise RuntimeError("expected one 16-byte text buffer")
    (consumer / "too-wide.lizp").write_text(source.replace(old_buffer, "(make-string-buffer 17)"),
                                           encoding="ascii")
    too_wide = subprocess.run([sys.executable, "-I", "-S", "-B", str(compiler / "tools/lizpc"),
                               "too-wide.lizp", "--emit", "package", "--machine-contract", CONTRACT,
                               "--out-dir", "too-wide"],
                              cwd=consumer, capture_output=True, text=True)
    (run / "too-wide.log").write_text(too_wide.stderr, encoding="utf-8")
    if too_wide.returncode != 1 or ":text-bytes" not in too_wide.stderr:
        raise RuntimeError(f"expected a text capacity diagnostic: {too_wide.stderr}")
    if (consumer / "too-wide/package.bvmp").exists():
        raise RuntimeError("compiler published a package beyond the text capacity")

    # Start one increment below saturation without changing either policy's
    # control flow or reaching into the running VM's private state.
    packages = [update, rejected]
    boundary = run / "boundary"
    boundary.mkdir()
    shutil.copyfile(args.contract, boundary / CONTRACT)
    for policy, initial in (("factory", 0), ("update", 10)):
        body = (SAMPLE / f"{policy}.lizp").read_text(encoding="ascii")
        declaration = f"(defvar alarms (u32 {initial}))"
        if body.count(declaration) != 1:
            raise RuntimeError(f"expected one alarm counter in {policy}")
        name = f"{policy}-max"
        (boundary / f"{name}.lizp").write_text(
            body.replace(declaration, "(defvar alarms (u32 4294967294))"), encoding="ascii")
        packages.append(compile_isolated(compiler, boundary, f"{name}.lizp", CONTRACT, name))

    for layout, binary in enumerate(args.binaries):
        command = [str(binary.resolve()), *(str(package / "package.bvmp") for package in packages)]
        result = subprocess.run(command, capture_output=True, text=True)
        print(f"Layout {layout}:\n{result.stdout}", end="", flush=True)
        (run / f"layout-{layout}.log").write_text(result.stdout + result.stderr, encoding="utf-8")
        if result.returncode:
            raise RuntimeError(f"{binary} exited {result.returncode}: {result.stderr}")


if __name__ == "__main__":
    main()
