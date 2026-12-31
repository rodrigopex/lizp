"""Check independent replacement, two layouts and host/target admission parity."""

import argparse
from dataclasses import replace
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from frontends.lizp.machine_contract import read_contract
from samples.host.machine_contract.run import _ARTIFACTS, _copy_compiler, compile_isolated
from samples.host.native_locations.run import boundaries, location_policy
from samples.host.typed_machine.run import provisioning
from tools import bvm_package as p


SAMPLE = Path(__file__).resolve().parent


def u16(n):
    return n.to_bytes(2, "little")


def u32(n):
    return n.to_bytes(4, "little")


def seal(data):
    end_types, imports, _, code = boundaries(data)
    digest = hashlib.sha256(
        b"BVM-IFACE-v6\0" + data[5:6] + data[14:18] + data[6:8] +
        data[50:54] + data[60:end_types] + data[10:12] + data[imports:code]).digest()
    return data[:18] + digest + data[50:]


def row(root, selector, path, *, extent, step=1, representation=0, rights=0, origin=0):
    return selector, (u32(root) + bytes((representation, rights, len(path), origin)) + u16(0) +
            bytes((step,)) + u16(extent) +
            b"".join(u32(member) + u32(child) for member, child in path))


def wire(code, *, stack, fuel, places=(), enters=(), call=None, extension=bytes(4)):
    """Build small independent v6 vectors with the public sample signature."""
    header = (b"BVMP\x06\0" + u16(1) + u16(4) + u16(int(call is not None)) +
              u16(len(code)) + u32(9606) + bytes(32))
    entry = u32(1) + u16(len(code)) + u16(stack) + u16(fuel) + b"\0\x04\x01\x02\x02\x02\0\x02"
    slots = (b"\x02" + bytes(4)) * 3 + bytes(5)
    imported = u32(19) + b"\0\x01\x01\x02\x02" if call is not None else b""
    objects = b"\x02\x00\x01" + u32(100) + u32(10) + b"\x01\x03" + u32(200) + u32(10)
    life = u16(len(enters)) + bytes(2) + (b"\x01\0\x02\0" if call is not None else bytes(4))
    life += b"".join(u16(dest) + u16(src) for dest, src in enters)
    if call is not None:
        pc, source, dest = call
        life += u16(pc) + b"\0\0\x02" + u16(source) + b"\0\x01" + u16(dest) + b"\x02\x03"
    table = b"".join(record for _, record in places)
    selections = b"".join(u16(selector) for selector, _ in places)
    return seal(header + entry + slots + imported + objects +
                u16(len(places)) + u32(len(table)) + table + selections + life + extension + code)


def vectors(replacement):
    for version in range(1, 6):
        yield f"v{version}", p.Outcome.VERSION, replacement[:4] + bytes((version,)) + replacement[5:]
    yield "stale-digest", p.Outcome.INTERFACE, replacement[:18] + bytes(32) + replacement[50:]
    for name, extension in (("missing", b""), ("truncated", u16(0)), ("bad-count", u32(5)),
                            ("unknown", u32(3) + b"\xff\0\0"), ("trailing", bytes(5))):
        yield f"extension-{name}", p.Outcome.FORMAT, wire(b"\x02\0\0\0", stack=1, fuel=2, extension=extension)

    src = row(100, 1, ((3, 20),), extent=3)
    src_field = row(100, 1, ((3, 20), (1, 0)), extent=3, representation=4, rights=p.READ)
    spare = row(100, 1, ((4, 20),), extent=3)
    dest = row(200, 2, ((3, 20),), extent=3, rights=p.RW)
    done = b"\x02\0\0\0"  # LOAD argument 0; HALT.
    load, load_bool = b"\x02\0\0", b"\x02\x03\0"
    enter, enter2, leave = b"\x08\0\0", b"\x08\x01\0", b"\x09"
    selected = ((0, 65535),)
    for name, invalid, outcome in (
            ("missing-selection", row(100, 0, ((3, 20),), extent=3), p.Outcome.FORMAT),
            ("missing-extent", row(100, 1, ((3, 20),), extent=0), p.Outcome.FORMAT),
            ("bad-step", row(100, 1, ((3, 20),), extent=3, step=2), p.Outcome.FORMAT),
            ("wrong-extent", row(100, 1, ((3, 20),), extent=4), p.Outcome.CAPABILITY),
            ("unprovisioned-selection", row(100, 3, ((3, 20),), extent=3), p.Outcome.LOCATION_CAPACITY),
            ("const-write", row(100, 1, ((3, 20),), extent=3, rights=p.WRITE), p.Outcome.CAPABILITY),
            ("command-read", row(200, 1, ((2, 0),), extent=4, representation=4, rights=p.READ),
             p.Outcome.CAPABILITY),
            ("unselected-array", row(100, 0, ((3, 20),), extent=0, step=0, rights=p.READ),
             p.Outcome.CAPABILITY)):
        yield name, outcome, wire(done, stack=1, fuel=2, places=(invalid,))
    yield "duplicate-place", p.Outcome.FORMAT, wire(done, stack=1, fuel=2, places=(src, src))
    framed = wire(done, stack=1, fuel=2, places=(src,))
    size = boundaries(framed)[2] + 1 + 2 * 10 + 2
    for name, claim in (("short", len(src[1]) - 1), ("long", len(src[1]) + 1), ("huge", 0xFFFFFFFF)):
        yield f"place-table-{name}", p.Outcome.FORMAT, seal(framed[:size] + u32(claim) + framed[size + 4:])
    yield "selection-from-descendant", p.Outcome.CAPABILITY, wire(
        done, stack=1, fuel=2, places=(src_field,), enters=selected)
    yield "selection-with-copy-source", p.Outcome.CAPABILITY, wire(
        done, stack=1, fuel=2, places=(src,), enters=((0, 0),))
    yield "non-u32-selection", p.Outcome.STACK_SHAPE, wire(
        load_bool + enter + leave + done, stack=1, fuel=5, places=(src,), enters=selected)
    yield "selection-underflow", p.Outcome.STACK_SHAPE, wire(
        enter + leave + done, stack=1, fuel=4, places=(src,), enters=selected)
    yield "same-live-lane", p.Outcome.LIFETIME, wire(
        load + enter + load + enter2 + leave + leave + done, stack=1, fuel=8,
        places=(src, spare), enters=(*selected, (1, 65535)))
    yield "different-array-same-lane", p.Outcome.LIFETIME, wire(
        load + enter + b"\x02\x04\0" + leave + b"\0", stack=1, fuel=5,
        places=(src_field, spare), enters=((1, 65535),))
    yield "use-after-leave", p.Outcome.LIFETIME, wire(
        load + enter + leave + b"\x02\x05\0\0", stack=1, fuel=5, places=(src, src_field), enters=selected)
    yield "use-before-enter", p.Outcome.LIFETIME, wire(
        b"\x02\x05\0\x04" + load + enter + leave + done, stack=1, fuel=7,
        places=(src, src_field), enters=selected)
    yield "halt-with-selection", p.Outcome.LIFETIME, wire(
        load + enter + done, stack=1, fuel=4, places=(src,), enters=selected)
    join = load_bool + b"\x06\x0f\0" + load + enter + b"\x05\x15\0" + load + enter
    yield "equal-lane-different-sites", p.Outcome.LIFETIME, wire(
        join + leave + done, stack=1, fuel=8, places=(src,), enters=selected)

    calls = load + enter + load + enter2 + load + b"\x07\0\0" + leave + leave + b"\0"
    const_arg = row(100, 1, ((3, 20),), extent=3, rights=p.READ)
    yield "call-after-selection", p.Outcome.LIFETIME, wire(
        load + enter + leave + load + enter2 + load + b"\x07\0\0" + leave + b"\0",
        stack=1, fuel=9, places=(const_arg, dest), enters=(*selected, (1, 65535)), call=(16, 0, 1))
    possible_alias = row(200, 1, ((3, 20),), extent=3, rights=p.READ)
    yield "native-writable-possible-alias", p.Outcome.CAPABILITY, wire(
        calls, stack=1, fuel=9, places=(possible_alias, dest), enters=(*selected, (1, 65535)), call=(15, 0, 1))


def indexed_policy(contract):
    selections = contract.limits[":selection-slots"][0]
    life = p.LifetimePolicy(contract.registers, frozenset(
        t.id for t in contract.trait.locations.types.values() if t.value == "copy"), {
        n.native.id: n.native.object_args for n in contract.trait.manifest.natives if n.native.object_args},
        selections + sum(local for local, _ in contract.registers.values()))
    return replace(location_policy(contract), lifetime=life, selection_capacity=selections)


def storage_probe():
    # Own a typed copy of the source. Keep the copied array selection live
    # underneath a separate selection of a caller array.
    src = row(100, 0, (), step=0, extent=0, rights=p.READ)
    dest = row(200, 2, ((1, 0),), extent=4, representation=4, rights=p.WRITE)
    local = row(10, 0, (), step=0, extent=0, rights=p.WRITE, origin=p.LOCAL)
    copied = row(10, 1, ((1, 0),), extent=4, representation=4, rights=p.READ, origin=p.LOCAL)
    code = b"\x08\0\0\x02\0\0\x08\x01\0\x02\x01\0\x08\x02\0\x02\x02\0\x03\x05\0\x02\x07\0\x09\x09\x09\0"
    return wire(code, stack=1, fuel=12, places=(src, dest, local, copied),
                enters=((2, 0), (3, 65535), (1, 65535)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fixed", nargs=3, type=Path, required=True, metavar=("A", "B", "CONTRACT"))
    parser.add_argument("--planned", nargs=2, type=Path, metavar=("BINARY", "CONTRACT"))
    parser.add_argument("--witness", type=Path, metavar="BINARY")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=args.output.resolve()))
    print(f"Indexed-location replay artifacts: {run}", flush=True)
    a, b, fixed = args.fixed
    compiler = run / "compiler"
    _copy_compiler(compiler)
    reference = run / "trait-reference"
    subprocess.run([sys.executable, "-B", "tools/lizpc", str(SAMPLE / "replacement.lizp"),
                    "--emit", "package", "--trait", str(SAMPLE / "trait.lizp"), "--out-dir", reference],
                   check=True)

    def compile_replacement(contract, mode):
        consumer = run / mode
        consumer.mkdir()
        shutil.copyfile(SAMPLE / "replacement.lizp", consumer / "replacement.lizp")
        shutil.copyfile(contract, consumer / "contract.lizp")
        independent = compile_isolated(compiler, consumer, "replacement.lizp", "contract.lizp", "out")
        for artifact in _ARTIFACTS:
            if (independent / artifact).read_bytes() != (reference / artifact).read_bytes():
                raise RuntimeError(f"{mode} contract and trait output differ: {artifact}")
        return independent / "package.bvmp"

    image = compile_replacement(fixed, "fixed")
    data = image.read_bytes()
    contract = read_contract(fixed)
    provision, policy = provisioning(contract), indexed_policy(contract)
    p.analyze_fixed(data, provision, locations=policy)
    rejected = []
    for name, expected, candidate in vectors(data):
        try:
            p.analyze_fixed(candidate, provision, locations=policy)
        except p.AnalysisError as error:
            if error.outcome != expected:
                raise RuntimeError(f"{name}: expected {expected.name}, got {error.outcome.name}: {error}") from error
        else:
            raise RuntimeError(f"{name}: accepted by host")
        path = run / f"{name}.bvmp"
        path.write_bytes(candidate)
        rejected += [str(expected + 1), path]  # C includes CONFIGURATION after ACCEPT.
    outputs = [subprocess.check_output([binary.resolve(), image, *rejected], text=True) for binary in (a, b)]
    if outputs[0] == outputs[1]:
        raise RuntimeError("expected the C layout witnesses to differ")
    print("".join(outputs), end="")
    print(f"{len(rejected) // 2} rejections matched in Python and both C layouts")
    if args.planned:
        binary, contract_file = args.planned
        image = compile_replacement(contract_file, "planned")
        contract = read_contract(contract_file)
        p.analyze_fixed(image.read_bytes(), provisioning(contract), locations=indexed_policy(contract))
        subprocess.run([binary.resolve(), image], check=True)
    if args.witness:
        image = run / "storage.bvmp"
        image.write_bytes(storage_probe())
        subprocess.run([args.witness.resolve(), image], check=True)


if __name__ == "__main__":
    main()
