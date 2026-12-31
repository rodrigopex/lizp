"""Build-only typed package trial. No release sources or installed tools are modified."""
import argparse
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def prepare(out, direct=False):
    for folder in ("tools", "spec", "core"):
        (out / folder).mkdir(parents=True, exist_ok=True)
    for path in (ROOT / "core").glob("bvm*.[ch]"):
        shutil.copyfile(path, out / "core" / path.name)
    for module in ("bvm_asm.py", "bvm_package.py"):
        shutil.copyfile(ROOT / "tools" / module, out / "tools" / module)
    shutil.copyfile(ROOT / "frontends/lizp/reader.py", out / "reader.py")
    shutil.copyfile(HERE / "compiler.py", out / "compiler.py")
    spec = json.loads((ROOT / "spec/isa-v0.json").read_text())
    spec["literal_types"].update(f32=3, u16=4)
    (out / "spec/isa-v0.json").write_text(json.dumps(spec))
    subprocess.run(["patch", "-f", "-p1", "-i", HERE / "trial.patch"], cwd=out, check=True)
    if direct:
        subprocess.run(["patch", "-f", "-p1", "-i", HERE / "slots.patch"], cwd=out, check=True)
    subprocess.run([sys.executable, "-B", "tools/bvm_asm.py", "generate-header"], cwd=out, check=True)
    sys.path[:0] = [str(out), str(ROOT)]


def toolchain(out, sdk, cpu):
    flags = ["-std=c11", "-Os", "-Wall", "-Wextra", "-Wconversion", "-Werror", "-I", out,
             "-I", out / "core", "-I", ROOT / "libraries/std", "-I", HERE.parent / "provisioning"]
    if not sdk:
        return "cc", flags + ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"], []
    flags += ["-DTARGET_ARM", "-mthumb", "-ffunction-sections", "-fdata-sections", "-fstack-usage",
              "-specs=picolibc.specs", "--crt0=semihost", "--oslib=semihost", "-T", "picolibc.ld",
              "-Wl,--gc-sections,--defsym=__flash=0,--defsym=__flash_size=4M,"
              "--defsym=__ram=0x20000000,--defsym=__ram_size=3M,--defsym=mailbox=0x20300000"]
    if cpu == "m3":
        flags += ["-mcpu=cortex-m3", "-mfloat-abi=soft"]
    else:
        flags += ["-mcpu=cortex-m4", "-mfpu=fpv4-sp-d16", "-mfloat-abi=hard", "-DENABLE_FPU"]
    runner = [sdk / "hosttools/usr/bin/qemu-system-arm", "-M",
              "mps2-an385" if cpu == "m3" else "mps2-an386", "-nographic", "-semihosting",
              "-device", "loader,file=mailbox.bin,addr=0x20300000,force-raw=on", "-kernel"]
    return sdk / "gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gcc", flags, runner


def main(sdk, direct):
    out = ROOT / "build/typed" / ("arm" if sdk else "host")
    if direct:
        out = out / "slots"
    prepare(out, direct)
    from fixtures import generate
    generate(out, include_alternative=not sdk)
    runners = {}
    for cpu in ("m3", "m4f") if sdk else ("host",):
        cc, flags, runner = toolchain(out, sdk, cpu)
        if direct:
            flags.append("-DDIRECT_SLOTS")
        target = out / cpu
        target.mkdir(exist_ok=True)
        core = [out / "core" / f"{n}.c" for n in
                ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
        # Don't count a different number of embedded rejection vectors as a
        # difference in implementation cost. Also execute the matched images.
        for variant in (("bench", "control") if sdk else ("bench",)):
            elf = target / variant
            extra = ["-DSIZE_CONTROL"] if variant == "control" else []
            subprocess.run([cc, *flags, *extra, HERE / "typed.c", HERE / "bench.c", *core, "-o", elf],
                           cwd=target, check=True)
            runners[f"{cpu}/{variant}"] = [*runner, elf]
            if sdk:
                size = subprocess.check_output([str(cc).removesuffix("gcc") + "size", "-A", elf], text=True)
                sections = {s[0]: int(s[1]) for s in map(str.split, size.splitlines())
                            if s and s[0].startswith(".")}
                print(cpu, variant, "flash", sum(sections[k] for k in (".init", ".text", ".rodata", ".data")),
                      "static RAM", sections[".data"] + sections[".bss"])

    # Compile after both ARM ELFs are linked, using only the standalone subset.
    consumer = out / "consumer"
    consumer.mkdir(exist_ok=True)
    for path in (out / "compiler.py", out / "reader.py", out / "calibration.manifest",
                 HERE / "alternative.lizp"):
        shutil.copyfile(path, consumer / path.name)
    for directory in ("tools", "spec"):
        shutil.copytree(out / directory, consumer / directory, dirs_exist_ok=True)
    subprocess.run([sys.executable, "-I", "-S", "-B", "compiler.py", "--manifest",
                    "calibration.manifest", "alternative.lizp", "-o", "replacement.bvm"],
                   cwd=consumer, env={}, check=True)
    data = (consumer / "replacement.bvm").read_bytes()
    if len(data) > 512:
        raise ValueError("replacement exceeds mailbox")
    (out / "mailbox.bin").write_bytes(struct.pack("<H", len(data)) + data)
    for cpu, command in runners.items():
        p = subprocess.run(command, cwd=out, text=True, capture_output=True, timeout=15)
        output = p.stdout + p.stderr
        if p.returncode or "PASS typed" not in output:
            raise RuntimeError(f"{cpu}: {output}")
        print(cpu, output.strip())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, help="Zephyr SDK 1.x; omit for sanitized host")
    parser.add_argument("--slots", action="store_true", help="use read-only argument slots instead of stack spills")
    args = parser.parse_args()
    main(args.sdk.resolve() if args.sdk else None, args.slots)
