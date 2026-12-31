"""Zephyr SDK-only Cortex-M3 discovery, binding generation and QEMU experiment."""
import argparse
import json
import os
from pathlib import Path
import resource
import shutil
import statistics
import subprocess
import sys
import time

from discover import HERE, ROOT, SDK, TARGET, extract
from generate import generate


def golden(humidity):
    api = json.loads((HERE / "expected.json").read_text())
    if not humidity:
        api["types"]["struct sensor_sample"].remove(["humidity", "f32"])
    return api


def configuration(enabled):
    return [f"-DWITH_HUMIDITY={enabled}", "-fshort-enums"]


def check_contract(api, expected):
    for group in expected:
        for key in sorted(set(api[group]) | set(expected[group])):
            if api[group].get(key) != expected[group].get(key):
                raise ValueError(f"contract mismatch: {group}.{key}: "
                                 f"{api[group].get(key)} != {expected[group].get(key)}")


def measure(sdk, backend, out, flags):
    # Fresh worker per tool: keep the compiler's child RSS separate from
    # Python parsing. Timings include process launch and intermediate I/O.
    times = []
    previous = None
    for _ in range(5):
        start = time.perf_counter()
        result = extract(sdk, backend, out, flags)
        times.append((time.perf_counter() - start) * 1000)
        if previous is not None and previous != result:
            raise ValueError("non-deterministic extraction")
        previous = result
    artifact = out / ("clang.json" if backend == "clang" else "dwarf.o")
    unit = 1024 if sys.platform == "darwin" else 1
    return result, {
        "median_ms": round(statistics.median(times), 2),
        "bytes": artifact.stat().st_size,
        "compiler_peak_KiB": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss // unit,
        "worker_peak_KiB": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // unit,
    }


def firmware(sdk, out, flags):
    sources = [out / name for name in ("sensor_bindings.c", "bvm_machine_monitor.c")]
    sources += [ROOT / "core" / f"{name}.c" for name in
                ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    includes = ["-I", out, "-I", ROOT / "core", "-I", ROOT / "libraries/std"]
    for cc in ([sdk.clang, "--target=arm-none-eabi"], [sdk.gcc]):
        subprocess.run([*cc, *TARGET, *flags, *includes, "-fsyntax-only", *sources[:2]], check=True)
    elf = out / "monitor.elf"
    subprocess.run([sdk.gcc, *TARGET, *flags, *includes, "-Os", "-Wall", "-Wextra",
                    "-ffunction-sections", "-fdata-sections", "-specs=picolibc.specs",
                    "--crt0=semihost", "--oslib=semihost", "-T", "picolibc.ld",
                    "-Wl,--defsym=__flash=0,--defsym=__flash_size=4M,"
                    "--defsym=__ram=0x20000000,--defsym=__ram_size=4M",
                    HERE / "main.c", *sources, "-o", elf], check=True)
    qemu = sdk.tool("hosttools/usr/bin/qemu-system-arm")
    output = subprocess.check_output([qemu, "-M", "mps2-an385", "-nographic",
                                      "-semihosting", "-kernel", elf],
                                     text=True, stderr=subprocess.STDOUT, timeout=15)
    print(output, end="")
    if "PASS: monitoring" not in output:
        raise RuntimeError("missing firmware success marker")


def run(sdk):
    root = ROOT / "build/native_discovery"
    root.mkdir(parents=True, exist_ok=True)
    print(f"Zephyr SDK {sdk.version}: {sdk.root} (Cortex-M3, Thumb)")
    for tool in (sdk.clang, sdk.gcc):
        print(tool, subprocess.check_output([tool, "--version"], text=True).splitlines()[0])
    for enabled in (1, 0):
        out = root / f"humidity-{enabled}"
        out.mkdir(exist_ok=True)
        shutil.copyfile(HERE / "sensor.h", out / "sensor.h")
        defaults = [f"-DWITH_HUMIDITY={enabled}"]
        flags = configuration(enabled)
        print(" ".join(flags))
        results = {}
        for backend in ("clang", "dwarf"):
            baseline = extract(sdk, backend, out, defaults, plain=True)
            _, abi = extract(sdk, backend, out, defaults)
            output = subprocess.check_output([sys.executable, "-B", __file__, "--sdk", sdk.root,
                                              "--measure", backend, str(enabled)])
            (api, layout), stats = json.loads(output)
            check_contract(api, golden(enabled))
            results[backend] = api, layout
            print(f"  {backend}: include-only={len(baseline)} selected={len(api['symbols'])}"
                  f" default={abi} measured={stats}")
        if results["clang"] != results["dwarf"]:
            raise ValueError(f"refusing generation: compiler disagreement: {results}")
        print("  matched layout:", results["clang"][1])
        generate(out, *results["clang"])
        firmware(sdk, out, flags)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=os.environ.get("ZEPHYR_SDK_INSTALL_DIR"))
    parser.add_argument("--measure", nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.sdk:
        parser.error("set ZEPHYR_SDK_INSTALL_DIR or pass --sdk; no host fallback")
    sdk = SDK(args.sdk)
    if args.measure:
        backend, enabled = args.measure
        if backend not in ("clang", "dwarf") or enabled not in ("0", "1"):
            parser.error("invalid measurement parameters")
        out = ROOT / "build/native_discovery" / f"humidity-{enabled}"
        print(json.dumps(measure(sdk, backend, out, configuration(enabled))))
    else:
        run(sdk)


if __name__ == "__main__":
    main()
