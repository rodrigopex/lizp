"""Build and execute matched production core images on Cortex-M3 QEMU."""

import argparse
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SAMPLES = {1: ("machine_contract", "monitor"), 3: ("typed_machine", "typed_monitor"),
           4: ("native_locations", "native_sample"), 5: ("native_lifetimes", "owned_sample")}


def run(root, dest, profile, prefix):
    sample, machine = SAMPLES[profile]
    source = root / "samples" / "host" / sample
    dest.mkdir(parents=True)
    command = [sys.executable, "-B", str(root / "tools/lizpc"), str(source / "machine.lizp")]
    subprocess.run(command + ["--emit", "vm-access", "--out-dir", str(dest)], check=True)
    subprocess.run(command + ["--emit", "vm", "--out-dir", str(dest), "--declarations", "board_api.h",
                              "--trait", str(source / "trait.lizp"),
                              "--behavior-source", str(source / "initial.lizp"),
                              "--export-machine-contract"], check=True)
    if profile == 5:
        subprocess.run([sys.executable, "-B", str(root / "tools/lizpc"), str(source / "replacement.lizp"),
                        "--emit", "package", "--machine-contract", str(dest / "machine-contract.lizp"),
                        "--out-dir", str(dest / "replacement")], check=True)
        data = (dest / "replacement/package.inc").read_text()
        (dest / "package.inc.h").write_text(f"static const uint8_t replacement[] = {{{data}}};\n")
    gcc = f"{prefix}gcc"
    common = [gcc, "-std=c11", "-mcpu=cortex-m3", "-mthumb", "-Os", "-ffunction-sections",
              "-fdata-sections", "-fstack-usage", "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
              f"-DPROFILE={profile}", "-I", str(root / "core"), "-I", str(root / "libraries/std"),
              "-I", str(source), "-I", str(dest)]
    sources = [HERE / "probe.c", dest / f"bvm_machine_{machine}.c",
               *(root / "core" / f"{name}.c" for name in
                 ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm"))]
    objects = []
    for source in sources:
        obj = dest / source.with_suffix(".o").name
        subprocess.run(common + ["-c", str(source), "-o", str(obj)], check=True)
        objects.append(str(obj))
    elf = dest / "probe.elf"
    subprocess.run([gcc, "-mcpu=cortex-m3", "-mthumb", "-nostartfiles", "-T", str(HERE / "probe.ld"),
                    "-Wl,--gc-sections", f"-Wl,-Map,{dest / 'probe.map'}", *objects, "-o", str(elf)], check=True)
    size = subprocess.check_output([f"{prefix}size", str(elf)], text=True)
    qemu = subprocess.run(["qemu-system-arm", "-M", "mps2-an385", "-display", "none",
                           "-serial", "none", "-monitor", "none",
                           "-semihosting-config", "enable=on,target=native", "-kernel", str(elf)],
                          timeout=30, check=True, capture_output=True, text=True)
    (dest / "result.txt").write_text(size + qemu.stdout + qemu.stderr)
    print(size + qemu.stdout + qemu.stderr, end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="extracted checkpoint #3 source")
    parser.add_argument("output", type=Path)
    parser.add_argument("--prefix", required=True, help="SDK executable prefix, including trailing hyphen")
    args = parser.parse_args()
    for profile in (1, 3, 4, 5):
        if profile != 5:
            run(args.baseline.resolve(), args.output.resolve() / f"base-v{profile}", profile, args.prefix)
        run(ROOT, args.output.resolve() / f"updated-v{profile}", profile, args.prefix)


if __name__ == "__main__":
    main()
