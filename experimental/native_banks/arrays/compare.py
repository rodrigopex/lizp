"""Compile once, then specialize only the checked byte-array calls in a copy."""
import argparse
import os
import shutil
import statistics
import subprocess

from places import HERE, ROOT, workload
from frontends.lizp.trait_build import compile_trait_behavior, read_trait
from tools.bvm_asm import BY_CODE, BY_NAME


def specialize(package):
    """Fixture v1, one u32 -> u32 body. Preserve import and stack contracts."""
    def u16(pos):
        return int.from_bytes(package[pos:pos+2], "little")

    assert package[:6] == b"BVMP\x01\x00" and u16(6) == 1 and package[61:63] == b"\x01\x01"
    pos = 65 + u16(8) * 5  # header, body descriptor + signature, slots
    ids = []
    for _ in range(u16(10)):
        ids.append(int.from_bytes(package[pos:pos+4], "little"))
        pos += 7 + package[pos+5] + package[pos+6]
    assert pos == len(package) - u16(12)
    image = bytearray(package)
    image[:4] = b"BVMA"  # never confuse this copy with the release format
    while pos < len(package):
        op = BY_CODE[package[pos]]
        if op == BY_NAME["NATIVE"]:
            identity = ids[u16(pos + 1)]
            if identity in (1, 3, 5):
                image[pos] = 8  # ALOAD: index -> byte
            elif identity in (2, 4):
                image[pos] = 9  # ASTORE: index, value -> value
        pos += op.width
    return image


def build(out, images, indexed, sanitize):
    core = out / "core"
    shutil.copytree(ROOT / "core", core, dirs_exist_ok=True)
    if indexed:
        subprocess.run(["patch", "-f", "-p1", "-i", HERE / "indexed.patch"], cwd=core, check=True)
    header = []
    for name, image in images.items():
        data = specialize(image) if indexed else image
        (out / f"{name}.bin").write_bytes(data)
        header.append(f"static const uint8_t {name}[] = {{" + ", ".join(map(str, data)) + "};")
    (out / "images.h").write_text("\n".join(header) + "\n")
    flags = ["-std=c11", "-Os", "-Wall", "-Wextra", "-Wpedantic", "-Wconversion", "-Werror"]
    if sanitize:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
    sources = [core / f"{name}.c" for name in
               ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    binary = out / "compare"
    subprocess.run([os.environ.get("CC", "cc"), *flags, f"-DINDEXED={int(indexed)}",
                    "-I", core, "-I", out, "-I", out.parent, "-I", HERE,
                    "-I", ROOT / "libraries/std", HERE / "bench.c", *sources,
                    "-o", binary], check=True)
    return binary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sanitize", action="store_true")
    args = parser.parse_args()
    root = ROOT / "build" / ("arrays-san" if args.sanitize else "arrays")
    root.mkdir(parents=True, exist_ok=True)
    vectors, programs = workload()
    (root / "shape.h").write_text(
        f"#define SAMPLE_COUNT {vectors['samples'][1]}\n"
        f"#define CHANNEL_COUNT {vectors['channels'][1]}\n")
    trait = read_trait(HERE / "trait.lizp")
    images = {}
    for name, body in programs.items():
        policy = root / f"{name}.lizp"
        policy.write_text(f"(import std)\n(behavior {name} :requires arrays :input input\n  {body})\n")
        compiled, _ = compile_trait_behavior(policy, trait)
        images[name] = compiled.data
        r = compiled.report
        print(f"{name}: {r.package_bytes} B, fuel={r.entries[0].fuel}, "
              f"stack={r.stack_cells}, data={r.data_cells}, scratch={r.verifier_scratch_bytes} B")
    bins = [build(root / name, images, mode, args.sanitize)
            for name, mode in (("native", False), ("indexed", True))]
    results = {binary: [] for binary in bins}
    for trial in range(1 if args.sanitize else 11):
        for binary in bins[::(-1 if trial % 2 else 1)]:
            results[binary].append(list(map(float, subprocess.check_output([binary]).split())))
    for binary, runs in results.items():
        print(binary.parent.name, "ns: median [min,max]")
        for label, values in zip(("fetch", "put", "adjust", "copy", "scalar"),
                                 zip(*runs), strict=True):
            print(f"  {label}: {statistics.median(values)} [{min(values)},{max(values)}]")


if __name__ == "__main__":
    main()
