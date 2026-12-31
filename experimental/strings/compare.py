"""Run both formatter backends against the stock BVM on host or SDK QEMU."""
import argparse
import os
from pathlib import Path
import statistics
import subprocess

from lower import HERE, ROOT, generate


def build(out, plan, sdk, sanitize):
    generate(out, plan)
    flags = ["-std=c11", "-Os", "-Wall", "-Wextra", "-Wpedantic", "-Wconversion", "-Werror",
             f"-DPLAN={int(plan)}", "-I", ROOT / "core", "-I", out]
    compiler = os.environ.get("CC", "cc")
    link = []
    if sdk:
        compiler = sdk / "gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gcc"
        flags += ["-DCORTEX_M3", "-mcpu=cortex-m3", "-mthumb", "-ffunction-sections",
                  "-fdata-sections", "-fstack-usage", "-specs=picolibc.specs"]
        link = ["--crt0=semihost", "--oslib=semihost", "-T", "picolibc.ld",
                "-Wl,--defsym=__flash=0,--defsym=__flash_size=4M,"
                "--defsym=__ram=0x20000000,--defsym=__ram_size=4M"]
    if sanitize:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
    core = [ROOT / "core" / f"{name}.c" for name in
            ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    binary = out / "bench"
    subprocess.run([compiler, *flags, HERE / "bench.c", HERE / "format.c", *core,
                    *link, "-o", binary], cwd=out, check=True)
    return binary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--sdk", type=Path, help="Zephyr SDK 1.x for bare-metal Cortex-M3")
    target.add_argument("--sanitize", action="store_true")
    args = parser.parse_args()
    sdk = args.sdk.resolve() if args.sdk else None
    root = ROOT / "build" / ("strings-arm" if sdk else "strings-san" if args.sanitize else "strings")
    bins = [build(root / name, plan, sdk, args.sanitize)
            for name, plan in (("append", False), ("plan", True))]
    runs = {binary: [] for binary in bins}
    for trial in range(1 if sdk or args.sanitize else 11):
        for binary in bins[::(-1 if trial % 2 else 1)]:
            command = [binary]
            if sdk:
                command = [sdk / "hosttools/usr/bin/qemu-system-arm", "-M", "mps2-an385",
                           "-nographic", "-semihosting", "-kernel", binary]
            output = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, timeout=15)
            if output.returncode or "PASS " not in output.stdout:
                raise RuntimeError(f"{binary}: {output.stdout}")
            if not trial:
                print(output.stdout.splitlines()[0])
            if not sdk and not args.sanitize:
                runs[binary].append(float(output.stdout.splitlines()[-1]))
    if sdk:
        subprocess.run([sdk / "gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-size", *bins], check=True)
    elif not args.sanitize:
        for binary, values in runs.items():
            print(binary.parent.name, f"ns/run: {statistics.median(values)} [{min(values)},{max(values)}]")


if __name__ == "__main__":
    main()
