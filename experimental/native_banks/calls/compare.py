"""Compile the same object calls for specialized, shared and indexed adapters."""
import argparse
import os
import statistics
import subprocess

from lower import HERE, ROOT, policies
from frontends.lizp.trait_build import compile_trait_behavior, read_trait


def generate(out, slots, length, indexed):
    # The firmware does NOT grant the extra slot used by the rejection fixture.
    imports = [
        (1, "reg.sample", "u32 u32", "void", "init_sample"),
        (2, "reg.config", "u32", "void", "init_config"),
        (3, "reg.check", "u32", "u32", "check_index"),
        (4, "probe.index", "u32", "u32", "probe_index"),
        (5, "call.vector", "u32 u32", "i32", "vector_call"),
    ]
    if indexed:
        imports.append((6, "call.bank", "u32 u32", "i32", "bank_call"))
    imports.extend((100 + i, f"call.slot{i}", "u32", "i32", f"call_slot{i}")
                   for i in range(slots if indexed else 0, slots + 1))
    trait = out / "trait.lizp"
    rows = [f"  (defnative {name} :id {identity} :args ({args}) :returns {result}"
            f" :effects nonblocking :binding frame :c-function {symbol})"
            for identity, name, args, result, symbol in imports]
    trait.write_text("(vm-trait calls :id 9601 :input u32 :result u32 :libraries (std)\n"
                     + "\n".join(rows) + ")\n")
    contract = read_trait(trait)
    programs = dict(policies(slots, length, indexed))
    # Bypass source checks to exercise the target guards.
    invoke = "(call.bank 0 1)" if indexed else "(call.slot0 1)"
    programs.update(stale=f"(reg.config 3) {invoke}",
                    unconfigured=f"(reg.sample 0 1) {invoke}",
                    missing=f"(call.slot{slots} 1)")
    if indexed:
        programs["outside"] = f"(reg.config 1) (call.bank {slots} 1)"
    header = [f"#define SLOT_COUNT {slots}", f"#define LENGTH {length}",
              "#define EACH_SLOT(X) " + " ".join(f"X({i})" for i in range(slots))]
    reports = {}
    for name, body in programs.items():
        policy = out / f"{name}.lizp"
        # Preserve negative application statuses as i32 until the final comparison.
        policy.write_text(f"(import std)\n(behavior {name} :requires calls :input input\n"
                          f"  (if (= (progn {body}) 0) 1 0))\n")
        compiled, _ = compile_trait_behavior(policy, contract)
        (out / f"{name}.bin").write_bytes(compiled.data)
        if name not in ("stale", "unconfigured", "outside", "missing"):
            reports[name] = compiled.report
        header.append(f"static const uint8_t pkg_{name}[] = {{" +
                      ", ".join(map(str, compiled.data)) + "};")
    # Provision for the maximum of the actual behaviors, not a sum over calls.
    for key in ("binding_slots", "data_cells", "stack_cells", "package_bytes",
                "verifier_scratch_bytes"):
        header.append(f"#define {key.upper()} {max(getattr(r, key) for r in reports.values())}")
    header.append(f"#define FUEL {max(r.entries[0].fuel for r in reports.values())}")
    (out / "fixture.h").write_text("\n".join(header) + "\n")
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sanitize", action="store_true")
    parser.add_argument("--stack-usage", action="store_true",
                        help="also generate compiler stack-usage estimates for bench.c")
    args = parser.parse_args()
    root = ROOT / "build" / ("calls-san" if args.sanitize else "calls")
    flags = ["-std=c11", "-Os", "-Wall", "-Wextra", "-Wpedantic", "-Wconversion", "-Werror"]
    if args.sanitize:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
    cc = os.environ.get("CC", "cc")
    core = [ROOT / "core" / f"{name}.c" for name in
            ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    bins = []
    for slots, length in ((2, 4), (16, 4), (16, 256)):
        for mode in ("specialized", "records", "indexed"):
            out = root / f"{mode}-{slots}-{length}"
            out.mkdir(parents=True, exist_ok=True)
            reports = generate(out, slots, length, mode == "indexed")
            print(out.name, "package bytes/imports:", *(f"{name}={r.package_bytes}/{r.binding_slots}"
                  for name, r in reports.items() if name in ("pair", "same", "distinct", "select")))
            binary = out / "bench"
            compile_flags = [cc, *flags, "-I", ROOT / "core", "-I", ROOT / "libraries/std",
                             "-I", out, f"-D{mode.upper()}=1"]
            if args.stack_usage:
                subprocess.run([*compile_flags, "-fstack-usage", "-c", HERE / "bench.c",
                                "-o", out / "bench.o"], check=True)
            subprocess.run([*compile_flags, HERE / "bench.c", *core, "-o", binary], check=True)
            bins.append(binary)
    # Interleave identical code paths across modes. No time spent loading
    # a package is included in the per-invocation timings.
    runs = {b: [] for b in bins}
    for i in range(1 if args.sanitize else 11):
        for binary in bins[i % len(bins):] + bins[:i % len(bins)]:
            memory, times = subprocess.check_output([binary], text=True).splitlines()
            if i == 0:
                print(binary.parent.name, memory)
            runs[binary].append(list(map(float, times.split())))
    if not args.sanitize:
        for binary, rows in runs.items():
            print(binary.parent.name, "ns/run median [min,max]:",
                  *(f"{name}={statistics.median(v)} [{min(v)},{max(v)}]"
                    for name, v in zip(("pair", "select", "distinct"), zip(*rows), strict=True)))


if __name__ == "__main__":
    main()
