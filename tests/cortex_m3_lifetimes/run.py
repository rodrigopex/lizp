"""Build and execute matched production core images on Cortex-M3 QEMU."""

import argparse
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SAMPLES = {1: ("machine_contract", "monitor"), 3: ("typed_machine", "typed_monitor"),
           4: ("native_locations", "native_sample"), 5: ("native_lifetimes", "owned_sample"),
           6: ("indexed_locations", "indexed_sample")}


def run(root, dest, profile, prefix, *, planned=False, cpu="cortex-m3", link_only=False, layout=0,
        ascii_text=False, monitoring=False, flat=False):
    if monitoring:
        sample = machine = "monitoring"
        planned = True
    else:
        sample, machine = ("ascii_text", "ascii_sample") if ascii_text else SAMPLES[profile]
    source = root / "samples" / "host" / sample
    dest.mkdir(parents=True)
    declaration = source / ("fixed.lizp" if ascii_text else "machine.lizp")
    if planned and not monitoring:
        declaration = source / "planned.lizp" if profile == 6 else HERE / "memory.lizp"
    initial = source / ("factory.lizp" if monitoring else "initial.lizp")
    update = source / ("update.lizp" if monitoring else "replacement.lizp")
    command = [sys.executable, "-B", str(root / "tools/lizpc"), str(declaration)]
    subprocess.run(command + ["--emit", "vm-access", "--out-dir", str(dest)], check=True)
    memory = ["--known-behavior-source", str(update)] if planned else []
    subprocess.run(command + ["--emit", "vm", "--out-dir", str(dest), "--declarations", "board_api.h",
                              "--trait", str(source / "trait.lizp"),
                              "--behavior-source", str(initial),
                              "--export-machine-contract"] + memory, check=True)
    if profile in (5, 6):
        subprocess.run([sys.executable, "-B", str(root / "tools/lizpc"), str(update),
                        "--emit", "package", "--machine-contract", str(dest / "machine-contract.lizp"),
                        "--out-dir", str(dest / "replacement")], check=True)
        if not monitoring:
            data = (dest / "replacement/package.inc").read_text()
            (dest / "package.inc.h").write_text(f"static const uint8_t replacement[] = {{{data}}};\n")
    gcc = f"{prefix}gcc"
    common = [gcc, "-std=c11", f"-mcpu={cpu}", "-mthumb", "-Os", "-ffunction-sections",
              "-fdata-sections", "-fstack-usage", "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
              f"-DPROFILE={profile}", "-I", str(root / "core"), "-I", str(root / "libraries/std"),
              "-I", str(source), "-I", str(dest)]
    if monitoring:
        common.extend(["-DMONITORING=1", f"-DMONITOR_LAYOUT_B={layout}"])
    elif profile == 6:
        common.append(f"-DBOARD_LAYOUT_B={layout}")
    if flat:
        common.append("-DBVM_FLAT_ADDRESS_SPACE=1")
    if ascii_text:
        common.append("-DASCII_TEXT=1")
    if planned:
        common.append("-DPLANNED=1")
    sources = [HERE / "probe.c", dest / f"bvm_machine_{machine}.c",
               *(root / "core" / f"{name}.c" for name in
                 ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm"))]
    objects = []
    for source in sources:
        obj = dest / source.with_suffix(".o").name
        subprocess.run(common + ["-c", str(source), "-o", str(obj)], check=True)
        objects.append(str(obj))
    elf = dest / "probe.elf"
    subprocess.run([gcc, f"-mcpu={cpu}", "-mthumb", "-nostartfiles", "-T", str(HERE / "probe.ld"),
                    "-Wl,--gc-sections", f"-Wl,-Map,{dest / 'probe.map'}", *objects, "-o", str(elf)], check=True)
    size = subprocess.check_output([f"{prefix}size", str(elf)], text=True)
    if link_only:
        (dest / "result.txt").write_text(size)
        print(size, end="")
        return
    qemu = subprocess.run(["qemu-system-arm", "-M", "mps2-an385", "-display", "none",
                           "-serial", "none", "-monitor", "none",
                           "-semihosting-config", "enable=on,target=native", "-kernel", str(elf)],
                          timeout=30, check=True, capture_output=True, text=True)
    (dest / "result.txt").write_text(size + qemu.stdout + qemu.stderr)
    print(size + qemu.stdout + qemu.stderr, end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="extracted baseline source, or - to skip baseline in --monitoring")
    parser.add_argument("output", type=Path)
    parser.add_argument("--prefix", required=True, help="SDK executable prefix, including trailing hyphen")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--memory", action="store_true",
                        help="compare matched fixed v5 before/after, then run planned v5")
    mode.add_argument("--indexed", action="store_true",
                      help="compare matched v5 before/after, then run fixed and planned v6")
    mode.add_argument("--ascii", action="store_true",
                      help="compare matched indexed v6, then run fixed and planned ASCII v6")
    mode.add_argument("--monitoring", action="store_true",
                      help="compare monitoring before/after and exercise both layouts and flat addresses")
    args = parser.parse_args()
    output = args.output.resolve()
    if args.monitoring:
        if args.baseline != Path("-"):
            run(args.baseline.resolve(), output / "base-monitor", 6, args.prefix, monitoring=True)
        for layout in (0, 1):
            for flat in (False, True):
                dest = output / f"monitor-{layout}-{'flat' if flat else 'portable'}"
                run(ROOT, dest, 6, args.prefix, monitoring=True, layout=layout, flat=flat)
                reference = output / "monitor-0-portable/replacement/package.bvmp"
                if (dest / "replacement/package.bvmp").read_bytes() != reference.read_bytes():
                    raise RuntimeError("monitoring updates differ across builds")
        return
    if args.ascii:
        run(args.baseline.resolve(), output / "base-indexed", 6, args.prefix)
        run(ROOT, output / "updated-indexed", 6, args.prefix)
        run(ROOT, output / "fixed-ascii", 6, args.prefix, ascii_text=True)
        run(ROOT, output / "planned-ascii", 6, args.prefix, ascii_text=True, planned=True)
        return
    for profile in ((5,) if args.memory or args.indexed else (1, 3, 4, 5)):
        if profile != 5 or args.memory or args.indexed:
            run(args.baseline.resolve(), output / f"base-v{profile}", profile, args.prefix)
        run(ROOT, output / f"updated-v{profile}", profile, args.prefix)
    if args.memory:
        run(ROOT, output / "planned-v5", 5, args.prefix, planned=True)
        # Cortex-M0 does not provide the SDK's atomic test-and-set used on M3.
        # Legacy fixed machines must still link without an atomic adapter.
        run(ROOT, output / "fixed-v1-cortex-m0", 1, args.prefix, cpu="cortex-m0", link_only=True)
    if args.indexed:
        run(ROOT, output / "fixed-v6", 6, args.prefix)
        run(ROOT, output / "fixed-v6-layout-b", 6, args.prefix, layout=1)
        run(ROOT, output / "planned-v6", 6, args.prefix, planned=True)


if __name__ == "__main__":
    main()
