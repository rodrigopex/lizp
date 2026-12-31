"""Compare identical application sources with stock and macro provisioning."""
import argparse
import os
from pathlib import Path
import statistics
import subprocess
import time

from provision import HERE, ROOT, generate


def compare(sdk):
    base = ROOT / "build/provision" / ("arm" if sdk else "host")
    cc = os.environ.get("CC", "cc")
    flags = ["-std=c11", "-Os", "-Wall", "-Wextra", "-Wpedantic", "-Werror",
             "-I", HERE, "-I", HERE.parent / "native_discovery",
             "-I", ROOT / "core", "-I", ROOT / "libraries/std"]
    link, runner = [], []
    if sdk:
        prefix = str(sdk / "gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-")
        cc = prefix + "gcc"
        flags += ["-mcpu=cortex-m3", "-mthumb", "-ffunction-sections",
                  "-fdata-sections", "-fstack-usage", "-specs=picolibc.specs"]
        link = ["--crt0=semihost", "--oslib=semihost", "-T", "picolibc.ld",
                "-Wl,--gc-sections,--defsym=__flash=0,--defsym=__flash_size=4M,"
                "--defsym=__ram=0x20000000,--defsym=__ram_size=4M"]
        runner = [sdk / "hosttools/usr/bin/qemu-system-arm", "-M", "mps2-an385",
                  "-nographic", "-semihosting", "-kernel"]
    else:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
    base.mkdir(parents=True, exist_ok=True)
    core = [ROOT / "core" / f"{n}.c" for n in
            ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    subprocess.run([cc, *flags, "-c", *core], cwd=base, check=True)
    objects = [base / f"{s.stem}.o" for s in core]
    builds = {}
    times = {"stock": [], "macros": []}
    for name in times:
        out = base / name
        machines = generate(out, baseline=name == "stock")
        generated = [out / f"lz_{n}.h" for n in ("properties", "payload")]
        sources = [HERE / f"{n}.c" for n in ("instances", "main", "peer")]
        cmd = [cc, *flags, "-I", out]
        if name == "stock":
            cmd.append("-DBASELINE")
            for machine in machines:
                sources.append(out / f"bvm_machine_{machine}.c")
                generated.extend([sources[-1], sources[-1].with_suffix(".h")])
        else:
            generated.append(out / "lz_tables.h")
        expanded = sum(len(subprocess.check_output([*cmd, "-E", "-P", s])) for s in sources)
        print(name, "generated files", len(generated), "bytes", sum(f.stat().st_size for f in generated),
              "preprocessed bytes", expanded)
        builds[name] = (out, [*cmd, *sources, *objects, *link, "-o", out / "bench"])
    for trial in range(5 if sdk else 1):
        for name in list(builds)[::1 if trial % 2 == 0 else -1]:
            out, command = builds[name]
            start = time.perf_counter()
            subprocess.run(command, cwd=out, check=True)
            times[name].append((time.perf_counter() - start) * 1000)
    for name, (out, _) in builds.items():
        elf = out / "bench"
        result = subprocess.run([*runner, elf], capture_output=True, text=True, timeout=15)
        output = result.stdout + result.stderr
        if result.returncode or "PASS: provisioning calls=8" not in output:
            raise RuntimeError(output)
        print(name, output.strip())
        if sdk:
            print("compile+link median ms", round(statistics.median(times[name]), 1))
            size = subprocess.check_output([prefix + "size", "-A", elf], text=True)
            sections = {s[0]: int(s[1]) for s in map(str.split, size.splitlines())
                        if s and s[0].startswith(".")}
            print("flash", sum(sections[k] for k in (".init", ".text", ".rodata", ".data")),
                  "static RAM", sections[".data"] + sections[".bss"])
            symbols = subprocess.check_output([prefix + "nm", "-S", elf], text=True)
            tables = [s for s in symbols.splitlines() if "bvm_manifest_natives" in s or "lz_table_" in s]
            print("authority tables", len(tables), "bytes", sum(int(s.split()[1], 16) for s in tables))
    for artifact in ("lz_payload.h", "lz_properties.h"):
        if (base / "stock" / artifact).read_bytes() != (base / "macros" / artifact).read_bytes():
            raise ValueError(f"mismatched {artifact}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, help="Zephyr SDK 1.x; omit for sanitized host")
    args = parser.parse_args()
    compare(args.sdk.resolve() if args.sdk else None)
