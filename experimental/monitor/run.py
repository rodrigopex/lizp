"""Link the factory monitor first, then build its replacement from the exported contract."""
import argparse
from dataclasses import replace
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
UNIFIED = HERE.parent / "unified"
MEMORY = HERE.parent / "memory"
sys.path.insert(0, str(UNIFIED))
from experiment import discover, prepare, typed
from experimental.lockfile.ledger import Request, build


def setup(root):
    prepare(root, plans=True)
    for patch in (UNIFIED / "text.patch", HERE / "monitor.patch"):
        subprocess.run(["patch", "-f", "-p1", "-i", patch], cwd=root, check=True)
    subprocess.run(["patch", "-f", "-p1", "-i", MEMORY / "arena.patch"], cwd=root / "core", check=True)


def provision(root, out, api, machine):
    from policy import Contract, compile_policy, forms, GRANTS, PACKAGE_LIMIT, COPY_PLAN, SCOPED
    from text_plan import BUFFER_PLAN, CAPACITY, MAX_TOKENS, LITERAL, SIGNED, UNSIGNED

    match forms(machine):
        case (("vm", "monitor", ":implements", "monitoring", ":preload", "factory", ":fuel", int(fuel), *tail),) \
                if 1 <= fuel <= 65535:
            match tail:
                case []:
                    budget = 0
                case [":memory", int(n)] if 0 < n <= 0x7fffffff:
                    budget = n
                case _:
                    raise ValueError("expected optional positive :memory cap")
        case _:
            raise ValueError("invalid monitor provisioning")
    sample = dict(api["types"]["struct sensor_sample"][1:])
    fields = {"valid": "bool", "temperature": "i32", "calibration": "struct calibration"}
    if (any(sample.get(k) != v for k, v in fields.items()) or
            api["types"]["struct calibration"] != ["struct", ["offset", "i16"], ["scale", "u16"]]):
        raise ValueError("monitor grant requires the reviewed sample and copyable calibration")
    requests = [Request("traits", "monitoring", "const sample -> u32"),
                Request("types", "sensor-sample", "struct"), Request("types", "calibration", "i16,u16")]
    requests.extend(Request("sample", name, typ) for name, typ in fields.items())

    def emit(ids, sealed):
        base = Contract(ids["traits", "monitoring"], ids["types", "sensor-sample"],
                        *(ids["sample", key] for key in fields), ids["types", "calibration"], fuel, 65535, 65535)
        preload = compile_policy(base, (HERE / "factory.lizp").read_text())
        needs = preload.resources
        contract = replace(base, stack=needs.stack_cells, scratch=needs.scratch_bytes)
        if sealed or Contract.parse(contract.render()) != contract:
            raise ValueError("invalid generated contract")
        return contract, preload.encode()

    contract, preload = build(root / "lizp.lock", "auto", requests, emit)
    definitions = dict(LZ_MONITOR=1, LZ_SHARED=1, LZ_UNIFIED_POOL=1, LZ_TEXT=1, LZ_PLANS=1,
                       LZ_SCOPED=SCOPED, LZ_LOCALS=1, COPY_PLAN=COPY_PLAN, BUFFER_PLAN=BUFFER_PLAN,
                       LZ_CLONE_ID=2, LZ_BUFFER_ID=3, LZ_ENTER_ID=1, LZ_LEAVE_ID=4,
                       TEXT_CAPACITY=CAPACITY, TEXT_TOKENS=MAX_TOKENS, TEXT_LITERAL=LITERAL,
                       TEXT_UNSIGNED=UNSIGNED, TEXT_SIGNED=SIGNED, TRAIT_ID=contract.interface,
                       VALID_FIELD=contract.valid, TEMPERATURE_FIELD=contract.temperature,
                       CAL_FIELD=contract.calibration, CAL_TYPE=contract.config, SAMPLE_TYPE=contract.sample,
                       LZ_STACK_LIMIT=contract.stack, LZ_SCRATCH_LIMIT=contract.scratch,
                       MAX_PACKAGE=PACKAGE_LIMIT, FUEL_LIMIT=fuel, MEMORY_CAP=budget, BINDINGS=len(GRANTS))
    names = ("ADD", "FORMAT", "DISPLAY", "GT", "CALIBRATE", "ALARM")
    definitions.update({name + "_ID": op.id for name, op in zip(names, GRANTS)})
    (out / "profile.h").write_text('#include "sensor.h"\n' +
        "".join(f"#define {k} {v}u\n" for k, v in definitions.items()))
    (out / "factory.h").write_text("static const uint8_t factory_bytes[] = {" +
                                   ",".join(map(str, preload)) + "};\n")
    return contract, preload


def link(root, out, sdk, cpu, flags):
    cc, options, runner = typed.toolchain(root, sdk, cpu)
    dest = out / cpu
    dest.mkdir()
    elf = dest / "monitor"
    sources = [root / "core" / f"{name}.c" for name in
               ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    subprocess.run([cc, *options, *flags, "-I", out, "-I", UNIFIED, "-I", MEMORY,
                    "-include", out / "profile.h", HERE / "monitor.c", HERE / "bindings.c",
                    UNIFIED / "scopes.c", UNIFIED / "text.c", *sources, "-o", elf], cwd=dest, check=True)
    if sdk:
        size = subprocess.check_output([str(cc).removesuffix("gcc") + "size", "-A", elf], text=True)
        sections = {row[0]: int(row[1]) for row in map(str.split, size.splitlines())
                    if row and row[0].startswith(".")}
        print(out.name, cpu, "flash", sum(sections[k] for k in (".init", ".text", ".rodata", ".data")),
              "static RAM", sections[".data"] + sections[".bss"])
    return [*runner, elf]


def deliver(root, contract):
    from policy import compile_policy, isa, CALIBRATE, GRANTS, COPY_PLAN
    consumer = root / "consumer"
    consumer.mkdir()
    for folder in ("tools", "spec"):
        shutil.copytree(root / folder, consumer / folder)
    for path in (root / "reader.py", UNIFIED / "compile_places.py", UNIFIED / "text_plan.py",
                 HERE / "policy.py", HERE / "update.lizp", root / "monitor.manifest"):
        shutil.copyfile(path, consumer / path.name)
    subprocess.run([sys.executable, "-I", "-S", "-B", "policy.py", "--manifest", "monitor.manifest",
                    "update.lizp", "-o", "update.bvm"], cwd=consumer, env={}, check=True)
    update = compile_policy(contract, (HERE / "update.lizp").read_text())
    if update.encode() != (consumer / "update.bvm").read_bytes():
        raise ValueError("isolated compiler disagrees")
    # Keep signatures and scalar stack effects valid while moving calibration
    # outside its scope. The target, not the source parser, must catch this.
    enter = isa.assemble(f"ENTER {COPY_PLAN}")
    call = isa.assemble(f"NATIVE {GRANTS.index(CALIBRATE)}")
    early = update.code.replace(enter + call, call + enter)
    late = replace(update, resources=replace(update.resources, fuel=update.resources.fuel + 1))
    invalid = replace(update, text=update.text.replace(b"Early", b"\x80arly"))
    images = [invalid, replace(update, code=early), late, update]
    data = b"".join(struct.pack("<H", len(p.encode())) + p.encode() for p in images)
    if len(data) > 2048:
        raise ValueError("mailbox overflow")
    mailbox = data.ljust(2048, b"\0")
    (root / "mailbox.bin").write_bytes(mailbox)
    print("update", len(update.encode()), update.resources)
    return mailbox


def main(sdk):
    base = ROOT / "build/monitor"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=base))
    print(root, flush=True)
    setup(root)
    runners = {}
    for revised, label in enumerate(("original", "revised")):
        out = root / label
        out.mkdir()
        api, flags = discover(out, sdk, revised)
        profile = provision(root, out, api, (HERE / "machine.lizp").read_text())
        if not revised:
            original = profile
            contract, preload = profile
            (root / "monitor.manifest").write_text(contract.render())
            (root / "factory.bvm").write_bytes(preload)
            print("factory", len(preload), contract)
        elif profile != original:
            raise ValueError("layout changed the manifest or factory behavior")
        for cpu in (("m3", "m4f") if sdk else ("host",)):
            runners[cpu, label] = link(root, out, sdk, cpu, flags)
    mailbox = deliver(root, contract)
    for (cpu, label), command in runners.items():
        p = subprocess.run(command, cwd=root, capture_output=True, input=None if sdk else mailbox, timeout=15)
        output = (p.stdout + p.stderr).decode(errors="replace")
        if p.returncode or "PASS monitor" not in output:
            raise RuntimeError(f"{cpu} {label}: {output}")
        print(cpu, label, output.strip())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path)
    args = parser.parse_args()
    main(args.sdk.resolve() if args.sdk else None)
