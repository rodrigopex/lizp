"""Compare fixed, phase-shared and cross-machine layouts with the same v1 packages."""
import argparse
from pathlib import Path
import shutil
import subprocess

from plan import HERE, ROOT, generate
from experimental.typed.run import toolchain


def run(sdk):
    root = ROOT / "build/memory" / ("arm" if sdk else "host")
    root.mkdir(parents=True, exist_ok=True)
    generate(root)
    results = {}
    for layout in ("fixed", "pooled", "shared"):
        out = root / layout
        out.mkdir(exist_ok=True)
        core = out / "core"
        shutil.copytree(ROOT / "core", core, dirs_exist_ok=True)
        if layout != "fixed":
            subprocess.run(["patch", "-p1", "-f", "-i", HERE / "arena.patch"], cwd=core, check=True)
        sources = [core / f"{n}.c" for n in
                   ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
        cc, flags, runner = toolchain(out, sdk, "m3")
        flags += ["-I", HERE, "-I", root]
        if layout == "pooled":
            flags.append("-DPOOLED")
        if layout == "shared":
            flags.append("-DLZ_SHARED")
            if not sdk:
                flags.append("-pthread")
        if sdk:
            # This harness uses immutable embedded packages, not the typed mailbox.
            start = runner.index("-device")
            del runner[start:start + 2]
        binary = out / "bench"
        bench = "shared.c" if layout == "shared" else "bench.c"
        subprocess.run([cc, *flags, HERE / bench, *sources, "-o", binary], cwd=out, check=True)
        p = subprocess.run([*runner, binary], capture_output=True, text=True, timeout=15)
        output = p.stdout + p.stderr
        print(layout, output, sep="\n", end="")
        if p.returncode or "PASS memory" not in output:
            raise RuntimeError(f"{layout}: trial failed")
        results[layout] = output
        if sdk:
            size = subprocess.check_output([str(cc).removesuffix("gcc") + "size", "-A", binary], text=True)
            sections = {s[0]: int(s[1]) for s in map(str.split, size.splitlines())
                        if s and s[0].startswith(".")}
            print("flash", sum(sections[k] for k in (".init", ".text", ".rodata", ".data")),
                  "static RAM", sections[".data"] + sections[".bss"])
    (root / "measurements.txt").write_text("".join(f"{k}\n{v}" for k, v in results.items()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, help="Zephyr SDK 1.x; otherwise sanitized host")
    args = parser.parse_args()
    run(args.sdk.resolve() if args.sdk else None)
