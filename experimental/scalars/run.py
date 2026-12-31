"""Measure dormant scalar grants separately from replacement package tests."""
import argparse
from pathlib import Path
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from frontends.lizp.trait_build import compile_trait_behavior, read_trait


# Last letter is the result; f is an experimental binary32 payload, NOT a
# new wire type. IDs stay fixed when selecting a subset.
NARROW = dict(low8="uu", limit8="uu", signed8="ii", slimit8="ii", check8="uu", store8="uu")
BIT = dict(band="uuu", bor="uuu", bxor="uuu", bnot="uu", ushift="uiu", sshift="iii")
SCALE = dict(fromu="uf", fmul32="fff", fadd32="fff")
FLOAT = dict(**SCALE, fsub32="fff", fdiv32="fff", feq32="ffb", flt32="ffb",
             fromi="if", finite32="fb", nan32="fb", inf32="fb", castu="fu", casti="fi")
ALL = NARROW | BIT | FLOAT
PROFILES = dict(base={}, narrow=NARROW, bit=BIT, scale=SCALE, float=FLOAT,
                checked=FLOAT, combined=ALL)
WIRE = dict(u="u32", i="i32", f="u32", b="bool")


def bits(x):
    return int.from_bytes(struct.pack("<f", x), "little")


def cases(ops, checked):
    # Body, input cell, expected result (None = native fault), expected field.
    yield "(+ (* input 10) 3)", 4, 43, 17
    if "low8" in ops:
        yield "(x.low8 input)", 300, 44, 17
        yield "(x.limit8 input)", 300, 255, 17
        yield "(x.as-unsigned (x.signed8 (x.as-signed input)))", 200, -56, 17
        yield "(x.as-unsigned (x.slimit8 (x.as-signed input)))", -129, -128, 17
        yield "(x.check8 input)", 256, None, 17
        yield "(x.store8 (+ input 1))", 254, 255, 255
        yield "(x.store8 (+ input 1))", 255, None, 17
        yield "(x.limit8 (+ input 1))", 0xffffffff, None, 17
    if "band" in ops:
        yield "(x.bor (x.band input 65280) (x.ushift 3 2))", 0xabcd, 0xab0c, 17
        yield "(x.bxor (x.bnot input) 255)", 0, 0xffffff00, 17
        yield "(x.ushift input 1)", 0x80000000, 0, 17
        yield "(x.ushift input -31)", 0x80000000, 1, 17
        yield "(x.as-unsigned (x.sshift (x.as-signed input) -1))", -3, -2, 17
        for count in (32, -32, -2147483648):
            yield "(x.ushift 1 (x.as-signed input))", count, None, 17
    if "fromu" in ops:
        yield f"(x.fmul32 (x.fromu input) {bits(0.000805664)})", 2048, 0x3fd33332, 17
        yield f"(x.fadd32 (x.fmul32 input {bits(1.25)}) {bits(0.5)})", bits(4), bits(5.5), 17
    if "castu" in ops:
        yield f"(x.fsub32 (x.fromi (x.as-signed input)) {bits(0.5)})", -3, bits(-3.5), 17
        yield "(if (x.feq32 input 0) 1 0)", bits(-0.0), 1, 17
        yield "(if (x.flt32 input 0) 1 0)", bits(-1), 1, 17
        yield "(if (x.finite32 input) 1 0)", 0x7f800000, 0, 17
        yield "(if (x.nan32 (x.fdiv32 input 0)) 1 0)", 0, None if checked else 1, 17
        yield "(if (x.inf32 (x.fdiv32 input 0)) 1 0)", bits(1), None if checked else 1, 17
        for x, expected in [(-0.5, 0), (-1, None), (2**32 - 256, 2**32 - 256),
                            (2**32, None), (float("nan"), None), (float("inf"), None)]:
            yield "(x.castu input)", bits(x), expected, 17
        for x, expected in [(-42.75, -42), (-2**31, -2**31), (-2**31 - 256, None),
                            (2**31, None), (float("-inf"), None), (float("nan"), None)]:
            yield "(x.as-unsigned (x.casti input))", bits(x), expected, 17


def generate(out, profile):
    ops = PROFILES[profile]
    rows = []
    bridges = dict(as_signed="ui", as_unsigned="iu")
    for number, (name, sig) in enumerate((bridges | ALL).items(), 1):
        if name in ops or name in bridges:
            args = " ".join(WIRE[c] for c in sig[:-1])
            rows.append(f"(defnative x.{name.replace('_', '-')} :id {number} :args ({args}) :returns {WIRE[sig[-1]]}"
                        f" :effects nonblocking :binding frame :c-function {name})")
    trait = out / "trait.lizp"
    trait.write_text("(vm-trait scalar :id 9100 :input u32 :result u32 :libraries (std)\n"
                     + "\n".join(rows) + ")\n")
    contract = read_trait(trait)
    header = [f"#define EXTRA_COUNT {len(rows)}", "static const struct bvm_native_authority natives[] = {"]
    for row in sorted(contract.manifest.natives, key=lambda r: r.native.id):
        n = row.native
        types = ", ".join("BVM_LITERAL_" + t.name for t in (*n.args, n.result))
        user = "&humidity" if row.symbol == "store8" else "NULL"
        header.append(f"  {{{n.id}, BVM_NATIVE_{n.effects.name}, "
                      f"{{{len(n.args)}, 1, (const uint8_t[]){{{types}}}}}, {row.symbol}, {user}}},")
    header.append("};")
    tests = ["static const struct test tests[] = {"]
    reports = []
    for i, (body, x, expected, field) in enumerate(cases(ops, profile == "checked")):
        if i == 1:
            header.append("#if TEST_REPLACEMENTS")
            tests.append("#if TEST_REPLACEMENTS")
        source = out / f"case{i}.lizp"
        source.write_text(f"(import std)\n(behavior trial :requires scalar :input input {body})\n")
        pkg, _ = compile_trait_behavior(source, contract)
        r = pkg.report
        e = r.entries[0]
        reports.append(f"{i}: package={len(pkg.data)} code={e.code_bytes} fuel={e.fuel} "
                       f"stack={r.stack_cells} data={r.data_cells} bindings={r.binding_slots} "
                       f"scratch={r.verifier_scratch_bytes} {body}")
        header.append(f"static const uint8_t p{i}[] = {{" + ",".join(map(str, pkg.data)) + "};")
        status = "BVM_ERR_NATIVE_FAULT" if expected is None else "BVM_OK"
        tests.append(f"  {{{{p{i}, sizeof(p{i})}}, {x & 0xffffffff}u, "
                     f"{(expected or 0) & 0xffffffff}u, {status}, {field}}},")
    if ops:
        header.append("#endif")
        tests.append("#endif")
    (out / "fixture.h").write_text("\n".join(header + tests + ["};"]) + "\n")
    (out / "report.txt").write_text("\n".join(reports) + "\n")


def run(sdk, cpu):
    root = ROOT / "build/scalars" / cpu
    root.mkdir(parents=True, exist_ok=True)
    flags = ["-std=c11", "-Os", "-Wall", "-Wextra", "-Wconversion", "-Werror",
             "-I", ROOT / "core", "-I", ROOT / "libraries/std"]
    link = []
    runner = []
    cc = "cc"
    if sdk:
        prefix = str(sdk / "gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-")
        cc = prefix + "gcc"
        flags += ["-mthumb", "-ffunction-sections", "-fdata-sections", "-fstack-usage",
                  "-specs=picolibc.specs"]
        if cpu == "m3":
            flags += ["-mcpu=cortex-m3", "-mfloat-abi=soft"]
        else:
            flags += ["-mcpu=cortex-m4", "-mfpu=fpv4-sp-d16", "-mfloat-abi=hard", "-DENABLE_FPU"]
        link = ["--crt0=semihost", "--oslib=semihost", "-T", "picolibc.ld",
                "-Wl,--gc-sections,--defsym=__flash=0,--defsym=__flash_size=4M,"
                "--defsym=__ram=0x20000000,--defsym=__ram_size=4M"]
        runner = [sdk / "hosttools/usr/bin/qemu-system-arm", "-M",
                  "mps2-an385" if cpu == "m3" else "mps2-an386", "-nographic",
                  "-semihosting", "-kernel"]
    else:
        flags += ["-fsanitize=address,undefined,float-cast-overflow", "-fno-sanitize-recover=all"]
    core = [ROOT / "core" / f"{name}.c" for name in
            ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    subprocess.run([cc, *flags, "-c", *core], cwd=root, check=True)
    objects = [root / p.with_suffix(".o").name for p in core]
    for profile in PROFILES if sdk else ("combined", "checked"):
        out = root / profile
        out.mkdir(exist_ok=True)
        generate(out, profile)
        for test in ([0, 1] if sdk else [1]):
            elf = out / ("test" if test else "grant")
            # Each profile intentionally leaves unselected inline wrappers unused.
            subprocess.run([cc, *flags, "-Wno-unused-function", "-I", out, f"-DTEST_REPLACEMENTS={test}",
                            f"-DFINITE_ONLY={int(profile == 'checked')}", HERE / "bench.c",
                            *objects, *link, "-o", elf], cwd=out, check=True)
            p = subprocess.run([*runner, elf], text=True, capture_output=True, timeout=15)
            output = (p.stdout + p.stderr).strip()
            if p.returncode or "PASS " not in output:
                raise RuntimeError(f"{elf}: {output}")
            if sdk and not test:
                size = subprocess.check_output([prefix + "size", "-A", elf], text=True)
                (out / "sections.txt").write_text(size)
                sections = {s[0]: int(s[1]) for s in map(str.split, size.splitlines())
                            if s and s[0].startswith(".")}
                flash = sum(sections[k] for k in (".init", ".text", ".rodata", ".data"))
                ram = sections[".data"] + sections[".bss"]
                if profile == "base":
                    baseline = flash
                asm = subprocess.check_output([prefix + "objdump", "-d", elf], text=True)
                (out / "grant.asm").write_text(asm)
                print(cpu, profile, f"flash={flash} delta={flash-baseline} ram={ram}", output)
            else:
                print(cpu, profile, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, help="Zephyr SDK 1.x; omit for sanitized host tests")
    sdk = parser.parse_args().sdk
    for cpu in ("m3", "m4f") if sdk else ("host",):
        run(sdk.resolve() if sdk else None, cpu)
