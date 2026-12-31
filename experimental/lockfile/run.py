"""Compare scratch, build-local dev and tracked sensor packages on Cortex-M3."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

from ledger import ROOT, Request, build
from frontends.lizp.reader import ListNode, Literal, Symbol, read
from frontends.lizp.trait_build import compile_trait_behavior, read_trait
from frontends.lizp.vm_build import build_access, build_vm

HERE = Path(__file__).resolve().parent
DISCOVERY = HERE.parent / "native_discovery"
sys.path.insert(0, str(DISCOVERY))
from discover import SDK, TARGET, extract


# Fixed reviewed C adapters for the two discovered functions. The first binds
# the sample pointer in firmware; behavior packages never supply addresses.
ADAPTERS = {
    "sensor_read": (["function", [["*", "struct sensor_sample"], "u32"], "i32"],
                    "u32", "i32", "fetch_temperature"),
    "alarm_activate": (["function", ["i32"], "void"], "i32", "void", "activate"),
}


def shape_text(shape):
    if isinstance(shape, list):
        return "(" + " ".join(map(shape_text, shape)) + ")"
    return str(shape).replace(" ", ":")


def declarations(out, api, source):
    text = source.read_text()
    match read(text, str(source)):
        case [ListNode((Symbol("import"), Literal("sensor.h"),
                        ListNode((Symbol(":function"), *functions)))), *rest] if rest:
            (out / "policy.lizp").write_text(text[rest[0].span.start:])
        case _:
            raise ValueError("expected fixture sensor.h imports and policy")
    fields = dict(api["types"]["struct sensor_sample"][1:])
    if fields.get("valid") != "bool":
        raise ValueError("sample.valid requires bool")
    requests = [Request("traits", "monitoring", "u32 -> u32"),
                Request("monitoring/types", "sample", "struct"),
                Request("monitoring/ops", "sample.valid", "sample.valid read bool nonblocking")]
    for name, shape in fields.items():
        requests.append(Request("monitoring/sample", name, shape_text(shape)))
    bindings = [("sample.valid", "", "bool", "sample_valid")]
    for fn in functions:
        match fn:
            case ListNode((Symbol(name), Symbol(symbol), *options,
                           Symbol(":effects"), Symbol("nonblocking"))) if symbol in ADAPTERS:
                pass
            case _:
                raise ValueError("expected an approved nonblocking function")
        match options:
            case []:
                previous = None
            case [Symbol(":renamed-from"), Symbol(previous)]:
                pass
            case _:
                raise ValueError("only :renamed-from is supported")
        signature, args, result, adapter = ADAPTERS[symbol]
        if api["symbols"][symbol] != signature:
            raise ValueError(f"adapter mismatch: {symbol}")
        requests.append(Request("monitoring/ops", name, f"{args} -> {result} nonblocking", previous))
        bindings.append((name, args, result, adapter))
    return requests, bindings


def replay(sdk, out, flags, candidate, status, reason, expected):
    (out / "replay.h").write_text(
        f"#define EXPECTED_STATUS BVM_{status}\n#define EXPECTED_REASON BVM_PACKAGE_{reason}\n"
        f"#define EXPECTED_VALID {expected}u\n"
        "static const uint8_t candidate[] = {" + ",".join(map(str, candidate)) + "};\n")
    elf = out / "monitor.elf"
    core = [ROOT / "core" / f"{n}.c" for n in
            ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    subprocess.run([sdk.gcc, *TARGET, *flags, "-Os", "-Wall", "-Wextra", "-I", HERE,
                    "-I", out, "-I", ROOT / "core", "-I", ROOT / "libraries/std",
                    "-ffunction-sections", "-fdata-sections", "-specs=picolibc.specs",
                    "--crt0=semihost", "--oslib=semihost", "-T", "picolibc.ld",
                    "-Wl,--gc-sections,--defsym=__flash=0,--defsym=__flash_size=4M,"
                    "--defsym=__ram=0x20000000,--defsym=__ram_size=4M",
                    HERE / "firmware.c", HERE / "adapters.c", out / "bvm_machine_monitor.c",
                    *core, "-o", elf], check=True)
    output = subprocess.check_output([sdk.tool("hosttools/usr/bin/qemu-system-arm"),
                                      "-M", "mps2-an385", "-nographic", "-semihosting",
                                      "-kernel", elf], stderr=subprocess.STDOUT, timeout=15)
    if b"PASS" not in output:
        raise RuntimeError(output)


def provision(sdk, root, out, mode, source, humidity, finish, *, build_dir=None, shorter=False):
    """Discover and generate the sensor machine before committing the ledger."""
    out.mkdir()
    header = (DISCOVERY / "sensor.h").read_text()
    if shorter:
        header = header.replace("#define SENSOR_COUNT (2 * 4)", "#define SENSOR_COUNT 4")
    (out / "sensor.h").write_text(header)
    flags = [f"-DWITH_HUMIDITY={int(humidity)}", "-fshort-enums"]
    api, _ = extract(sdk, "clang", out, flags)
    requests, bindings = declarations(out, api, HERE / source)

    def generate(ids, sealed):
        # Disjoint experiment namespaces, even if a scratch package leaks.
        interface = ids["traits", "monitoring"] | (0x80000000 if sealed else 0)
        trait = out / "trait.lizp"
        rows = [f"(vm-trait monitoring :id {interface} :input u32 :result u32 :libraries (std)"]
        for name, args, result, symbol in bindings:
            number = ids["monitoring/ops", name]
            rows.append(f"  (defnative {name} :id {number} :args ({args}) :returns {result}"
                        f" :effects nonblocking :binding adapter :c-function {symbol})")
        trait.write_text("\n".join(rows) + ")\n")
        machine = out / "machine.lizp"
        machine.write_text("(vm monitor :implements monitoring :preload monitor"
                           + (" :sealed t" if sealed else "") + ")\n")
        policy = out / "policy.lizp"
        build_vm(machine, out, declarations="adapters.h", trait_path=trait, behavior_source=policy)
        build_access([machine], out)
        return finish(ids, sealed, flags, bindings)

    return build(root / "lizp.lock", mode, requests, generate, build_dir=build_dir)


def trial(sdk, root, label, mode, source, humidity, candidate=None, *, reject=False,
          build_dir=None, hot=False, shorter=False):
    out = root / label

    def finish(ids, sealed, flags, bindings):
        trait = out / "trait.lizp"
        contract = read_trait(trait)
        interface = contract.manifest.interface_id
        image = compile_trait_behavior(out / "policy.lizp", contract)[0].data
        if sealed:
            status, reason = "ERR_SEALED", "ACCEPT"
        elif reject:
            status, reason = "ERR_ADMISSION", "INTERFACE"
        else:
            status, reason = "OK", "ACCEPT"
        replacement = candidate or image
        if hot and candidate is None:
            replacement = compile_trait_behavior(HERE / "hot.lizp", contract)[0].data
        expected = 0 if hot and not reject else 1
        replay(sdk, out, flags, replacement, status, reason, expected)
        print(f"{label}: interface={interface}, replacement={status}, "
              f"ops={[(name, ids['monitoring/ops', name]) for name, *_ in bindings]}")
        return replacement if hot and candidate is None else image

    return provision(sdk, root, out, mode, source, humidity, finish,
                     build_dir=build_dir, shorter=shorter)


def dev_trials(sdk, root):
    dev = root / "build"
    original = "original.lizp"
    expanded = "expanded.lizp"
    hot = trial(sdk, root, "dev-hot", "dev", original, False, build_dir=dev, hot=True)
    trial(sdk, root, "dev-incremental", "dev", expanded, True, hot, build_dir=dev, hot=True)
    if (root / "lizp.lock").exists():
        raise AssertionError("development must not publish IDs")
    trial(sdk, root, "dev-independent", "dev", original, False, hot,
          build_dir=root / "other-build", reject=True)
    changed = trial(sdk, root, "dev-breaking", "dev", expanded, True, hot,
                    build_dir=dev, shorter=True, reject=True)
    trial(sdk, root, "dev-rebuilt", "dev", expanded, True, changed,
          build_dir=dev, shorter=True)
    # Discard only this run's generated session, keeping the evidence.
    dev.rename(root / "prior-build")
    trial(sdk, root, "dev-clean", "dev", expanded, True, changed,
          build_dir=dev, shorter=True, reject=True)
    return hot


def main(sdk):
    base = ROOT / "build/lockfile"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=base))
    print(root)
    lock = root / "lizp.lock"
    hot = dev_trials(sdk, root)
    scratch = trial(sdk, root, "prototype", "scratch", "original.lizp", False)
    if lock.exists():
        raise AssertionError("scratch wrote a lock")
    original = trial(sdk, root, "tracked", "auto", "original.lizp", False, scratch, reject=True)
    trial(sdk, root, "tracked-vs-dev", "auto", "original.lizp", False, hot, reject=True)
    expanded = trial(sdk, root, "renamed", "auto", "expanded.lizp", True, original)
    snapshot = lock.read_bytes()
    trial(sdk, root, "dev-vs-tracked", "dev", "original.lizp", False, original,
          build_dir=root / "other-build", reject=True)
    trial(sdk, root, "disposable", "scratch", "expanded.lizp", True, original)
    frozen = trial(sdk, root, "release", "frozen", "expanded.lizp", False, original)
    if original != expanded or original != frozen or lock.read_bytes() != snapshot:
        raise AssertionError("rename, scratch or board change broke tracked compatibility")
    print(f"PASS: identical {len(original)}-byte tracked packages")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, required=True)
    main(SDK(parser.parse_args().sdk))
