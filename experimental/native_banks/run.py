"""Compare four C layouts with the same lexical-object workload and stock BVM."""
from collections import Counter
from pathlib import Path
import argparse
import os
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from frontends.lizp.reader import ListNode, Symbol, read
from frontends.lizp.trait_build import build_trait


# Fixed identities for the three fixture types, independent of capacity.
TYPES = {"sample": 1, "calibration": 2, "packet": 3}
SMALL = ("sample", "calibration")
INDIVIDUAL = tuple((t,) for t in TYPES)
LAYOUTS = {
    "shared": (9301, (tuple(TYPES),)),
    "grouped": (9302, (SMALL, ("packet",))),
    "individual": (9303, INDIVIDUAL),
    "reserved": (9303, INDIVIDUAL),
}


def unpack(node):
    if isinstance(node, ListNode):
        return [unpack(item) for item in node.items]
    return node.name if isinstance(node, Symbol) else node.value


def declarations(forms):
    """Define the fixture C types from one source; no header discovery."""
    structs, fields = [], {}
    for _, name, spec in forms:
        if name not in TYPES or name in fields or spec[:3] != ["struct", ":c-name", f"struct {name}"]:
            raise ValueError(f"unexpected fixture type {name}")
        field, scalar = spec[3]
        if scalar != "u32" or not re.fullmatch("[a-z]+", field):
            raise ValueError("expected a single u32 scalar field")
        extra = ""
        if len(spec) > 4:
            if spec[4:] != [["bytes", ["array", 1020, "u8"]]]:
                raise ValueError("only the fixture packet payload is supported")
            extra = " uint8_t bytes[1020];"
        structs.append(f"struct {name} {{ uint32_t {field};{extra} }};")
        fields[name] = field
    if fields.keys() != TYPES.keys():
        raise ValueError("missing fixture type")
    return structs, fields


def provision(forms, layout, groups, sizes):
    """Apply optional per-machine counts after inferring the lexical minimum."""
    seen = set()
    for _, name, key, overrides in (f for f in forms if f[0] == "vm"):
        if name != layout:
            continue
        if key != ":registers" or groups != INDIVIDUAL:
            raise ValueError("only individual banks support explicit counts")
        for t, count in overrides:
            if t not in TYPES or t in seen or type(count) is not int or not 1 <= count <= 16:
                raise ValueError(f"invalid capacity for {t}")
            seen.add(t)
            i = groups.index((t,))
            if count < sizes[i]:
                raise ValueError(f"{t} requires {sizes[i]}, provisioned {count}")
            sizes[i] = count


def lower(body, groups, fields):
    """Only let, constructors, accessors, and scalar addition; no object escapes."""
    bank = {t: i for i, group in enumerate(groups) for t in group}
    peak = Counter()

    def expr(form, env, live):
        match form:
            case ["let", bindings, *rest] if rest:
                scoped, used, code = env.copy(), live.copy(), []
                for name, (ctor, arg) in bindings:
                    t = ctor.removeprefix("make-")
                    if ctor != f"make-{t}" or t not in fields or name in scoped:
                        raise ValueError(f"invalid object binding {name}")
                    if arg != "input" and not (type(arg) is int and 0 <= arg <= 0xffffffff):
                        raise ValueError("constructor requires input or a u32 literal")
                    b = bank[t]
                    slot = used[b]
                    scoped[name] = (t, slot)
                    used[b] += 1
                    peak[b] = max(peak[b], used[b])
                    if peak[b] > 16:
                        raise ValueError("fixture supports at most 16 slots per bank")
                    code.append(f"(reg.{t}{slot}-init {arg})")
                code.extend(expr(child, scoped, used) for child in rest)
                return "(progn " + " ".join(code) + ")"
            case ["+", a, b]:
                return f"(+ {expr(a, env, live)} {expr(b, env, live)})"
            case [getter, name] if name in env:
                t, slot = env[name]
                if getter == f"{t}-{fields[t]}":
                    return f"(reg.{t}{slot}-read)"
        raise ValueError(f"invalid field access or unsupported expression: {form}")

    code = [expr(form, {}, Counter()) for form in body]
    return " ".join(code), peak


def generate(out, layout, forms):
    interface, groups = LAYOUTS[layout]
    structs, fields = declarations([f for f in forms if f[0] == "defctype"])
    sizes = Counter()
    catalog = Counter()
    programs = {}
    for kind, name, *body in forms:
        if kind in ("defctype", "vm"):
            continue
        if kind not in ("behavior", "replacement") or not re.fullmatch("[a-z]+", name):
            raise ValueError("invalid fixture program")
        code, peak = lower(body, groups, fields)
        programs[name] = code
        catalog |= peak
        if kind == "behavior":
            sizes |= peak  # Maximum, not sum, across mutually exclusive behaviors.
    provision(forms, layout, groups, sizes)
    catalog |= sizes

    # The package compiler can name future slots. Firmware only grants the
    # actual slots it has storage for. Never derive grants from a replacement.
    grants, natives, arrays = [], [], []
    base = 0
    for b, group in enumerate(groups):
        members = " ".join(f"struct {t} {t};" for t in group)
        if len(group) == 1:
            arrays.append(f"struct {group[0]} bank{b}[{sizes[b]}];")
        else:
            arrays.append(f"union {{ {members} }} bank{b}[{sizes[b]}];")
        for t in group:
            for i in range(catalog[b]):
                identity = TYPES[t] * 100 + 2 * i
                for op, args, result, number in (("init", "u32", "void", identity),
                                                 ("read", "", "u32", identity + 1)):
                    natives.append(f"  (defnative reg.{t}{i}-{op} :id {number} :args ({args}) "
                                   f":returns {result} :effects nonblocking :binding frame "
                                   f":c-function {op}_{t}{i})")
                if i < sizes[b]:
                    path = f"bank{b}[{i}]" + (f".{t}" if len(group) > 1 else "")
                    grants.append((identity, f"X({identity}, {t}, {i}, {path}, {fields[t]}, "
                                            f"{base + i}, {TYPES[t]})"))
        base += sizes[b]

    out.mkdir(parents=True, exist_ok=True)
    trait = out / "trait.lizp"
    trait.write_text(f"(vm-trait banks :id {interface} :input u32 :result u32 :libraries (std)\n"
                     + "\n".join(natives) + ")\n")
    # Deliberately bypass the object lowering to test a read before init.
    programs["stale"] = "(reg.sample0-read)"
    programs["wrong"] = "(reg.sample0-init input) (reg.calibration0-read)"
    for name, code in programs.items():
        policy = out / f"{name}.lizp"
        policy.write_text(f"(import std)\n(behavior {name} :requires banks :input input\n  {code})\n")
        build_trait(policy, out / name, trait_path=trait)
    lines = [*structs, "struct storage {", *("    " + a for a in arrays), "};",
             f"#define INTERFACE_ID {interface}", f"#define SLOT_COUNT {base}",
             "#define SLOTS(X) " + " \\\n    ".join(row for _, row in sorted(grants))]
    for name in programs:
        lines.extend([f"static const uint8_t {name}[] = {{", f'#include "{name}/package.inc"', "};"])
    (out / "layout.h").write_text("\n".join(lines) + "\n")
    return {"+".join(group): sizes[i] for i, group in enumerate(groups)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sanitize", action="store_true")
    args = parser.parse_args()
    path = HERE / "workload.lizp"
    forms = [unpack(f) for f in read(path.read_text(), str(path))]
    flags = ["-std=c11", "-Os", "-Wall", "-Wextra", "-Wpedantic", "-Wconversion", "-Werror"]
    if args.sanitize:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
    core = [ROOT / "core" / f"{stem}.c" for stem in
            ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    root = ROOT / "build" / ("banks-san" if args.sanitize else "banks")
    for layout in LAYOUTS:
        out = root / layout
        sizes = generate(out, layout, forms)
        print(layout, sizes, flush=True)
        binary = out / "bench"
        subprocess.run([os.environ.get("CC", "cc"), *flags, "-I", ROOT / "core",
                        "-I", ROOT / "libraries/std", "-I", out, HERE / "bench.c",
                        *core, "-o", binary], check=True)
        subprocess.run([binary, "reject" if layout == "individual" else "accept"], check=True)
    for name in ("measure", "tune", "transmit", "reuse", "three", "four"):
        package = Path(name) / "package.bvmp"
        if (root / "individual" / package).read_bytes() != (root / "reserved" / package).read_bytes():
            raise RuntimeError(f"changing the reserve changed the {name} package")


if __name__ == "__main__":
    main()
