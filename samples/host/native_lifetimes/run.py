"""Compile the replacement without firmware inputs and cross-check admission."""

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
from samples.host.typed_machine.run import provisioning, word
from tools import bvm_package as p


SAMPLE = Path(__file__).resolve().parent


def little(n, width=2):
    return n.to_bytes(width, "little")


def reseal(data):
    end_types, imports, _, code = boundaries(data)
    digest = hashlib.sha256(
        b"BVM-IFACE-v5\0" + data[5:6] + data[14:18] + data[6:8] +
        data[50:54] + data[60:end_types] + data[10:12] + data[imports:code]).digest()
    return data[:18] + digest + data[50:]


def partitions(data):
    _, _, section, code = boundaries(data)
    pos = section + 1 + 10 * data[section]
    count = word(data, pos)
    pos += 2
    places = []
    for _ in range(count):
        places.append(pos)
        pos += 10 + 8 * data[pos + 6]
    return places, pos, code


def negatives(data):
    places, wire, code = partitions(data)
    enters = wire + 8
    defaults = enters + 4 * word(data, wire)
    calls = defaults + 6 * word(data, wire + 2)
    operands = calls + 5 * word(data, wire + 4)
    count = word(data, 8)

    def edit(offset, bits, *, metadata=False):
        output = data[:offset] + bits + data[offset + len(bits):]
        return reseal(output) if metadata else output

    for version in (1, 2, 3, 4):
        yield f"wrong-profile-v{version}", p.Outcome.VERSION, edit(4, bytes((version,)))
    yield "count-exceeds-section", p.Outcome.FORMAT, edit(wire, little(65535))
    yield "unclaimed-call-operand", p.Outcome.FORMAT, edit(calls + 2, little(1))
    yield "wrong-mode", p.Outcome.CAPABILITY, edit(operands + 3, b"\x02", metadata=True)
    yield "wrong-full-position", p.Outcome.CAPABILITY, edit(operands + 2, b"\x01", metadata=True)
    alias = word(data, enters + 2)
    scalar_field = word(data, defaults)
    yield "nonscalar-access", p.Outcome.CODE, edit(code + 1, little(count + alias))
    yield "scalar-copy-source", p.Outcome.CAPABILITY, edit(enters + 2, little(scalar_field), metadata=True)
    yield "borrowed-enter-target", p.Outcome.CAPABILITY, edit(enters, little(alias), metadata=True)
    yield "copy-to-noncopy-type", p.Outcome.CAPABILITY, edit(enters + 10, little(alias), metadata=True)
    yield "overflow-install-default", p.Outcome.CAPABILITY, edit(defaults + 2, little(65536, 4), metadata=True)
    yield "new-default-late-fuel-failure", p.Outcome.FUEL_CLAIM, (
        lambda image: image[:58] + little(word(image, 58) - 1) + image[60:])(
        edit(defaults + 2, little(999, 4), metadata=True))
    root = word(data, enters + 4 * (word(data, wire) - 1))
    yield "unknown-owned-register", p.Outcome.CAPABILITY, edit(places[root] + 8, little(9), metadata=True)


def p5_body(code, *, stack, fuel, enters=(), places=(), imports=(), calls=()):
    """Small wire fixture builder independent of Lizp and the package encoder."""
    def b32(n):
        return little(n, 4)

    # Match the sample's bool/u32 scalar prefix and const sample loan.
    slot = b"\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00"
    entry = b32(1) + little(len(code)) + little(stack) + little(fuel) + b"\x00\x02\x01\x02\x00\x02"
    imports_data = b"".join(b32(native) + bytes((0, len(args), 1, *args, p.Type.U32))
                            for native, args in imports)
    obj = b"\x01\x00\x01" + b32(100) + b32(10)
    place = bytearray()
    for origin, type_id, index, repr_, rights, path in places:
        place.extend(b32(type_id) + bytes((repr_, rights, len(path), origin)) + little(index))
        for member, child in path:
            place.extend(b32(member) + b32(child))
    header = (b"BVMP\x05\x00\x01\x00\x02\x00" + little(len(imports)) +
              little(len(code)) + b32(9501) + bytes(32))
    rows, operands = b"", b""
    for pc, args in calls:
        rows += little(pc) + little(len(operands) // 4) + bytes((len(args),))
        operands += b"".join(little(index) + bytes((position, rights)) for index, position, rights in args)
    life = little(len(enters)) + little(0) + little(len(calls)) + little(len(operands) // 4)
    life += b"".join(little(dest) + little(src) for dest, src in enters) + rows + operands
    return reseal(header + entry + slot + imports_data + obj + little(len(places)) + bytes(place) + life + code)


def origin_cases():
    local = (p.LOCAL, 20, 0, 0, p.RW, ())
    local_field = (p.LOCAL, 20, 0, 4, p.READ, ((1, 0),))
    alias = (p.BORROWED, 100, 0, 0, p.READ, ((1, 20),))
    enter = b"\x08\x00\x00"
    leave, halt, push = b"\x09", b"\x00", b"\x01\x02\x00\x00\x00\x00"
    load_local = b"\x02\x03\x00"
    zero = ((0, 65535),)
    yield "invalid-enter", p.Outcome.CODE, p5_body(enter + push + halt, stack=1, fuel=3)
    yield "read-only-enter-target", p.Outcome.CAPABILITY, p5_body(
        enter + leave + push + halt, stack=1, fuel=4, enters=zero,
        places=((p.LOCAL, 20, 0, 0, p.READ, ()),))
    yield "leave-without-enter", p.Outcome.LIFETIME, p5_body(leave + push + halt, stack=1, fuel=3)
    yield "halt-live", p.Outcome.LIFETIME, p5_body(enter + push + halt, stack=1, fuel=3,
                                                  enters=zero, places=(local,))
    yield "enter-live-register", p.Outcome.LIFETIME, p5_body(enter + enter + leave + leave + push + halt,
                                                             stack=1, fuel=6, enters=zero, places=(local,))
    yield "copy-before-enter", p.Outcome.LIFETIME, p5_body(enter + leave + push + halt,
                                                           stack=1, fuel=4, enters=((0, 0),), places=(local,))
    yield "load-before-enter", p.Outcome.LIFETIME, p5_body(load_local + enter + leave + halt,
                                                          stack=1, fuel=4, enters=zero,
                                                          places=(local, local_field))
    yield "load-after-leave", p.Outcome.LIFETIME, p5_body(enter + leave + load_local + halt,
                                                         stack=1, fuel=4, enters=zero, places=(local, local_field))
    yield "call-after-leave", p.Outcome.LIFETIME, p5_body(
        enter + leave + b"\x07\x00\x00" + halt, stack=1, fuel=4, enters=zero,
        places=(local,), imports=((18, ()),), calls=((4, ((0, 0, p.READ),)),))
    yield "native-missing-object-plan", p.Outcome.CAPABILITY, p5_body(
        b"\x07\x00\x00" + halt, stack=1, fuel=2, places=(alias,), imports=((18, ()),))
    # A stray record preceding a valid call row must not mask that row as
    # a missing native grant. Interior PCs are different from non-call PCs.
    test = b"\x02\x00\x00\x04\x07\x00\x00" + halt
    object_args = ((0, 0, p.READ),)
    for pc in (1, 5, len(test)):
        yield f"object-plan-not-at-instruction-{pc}", p.Outcome.CODE, p5_body(
            test, stack=1, fuel=4, places=(alias,), imports=((18, ()),),
            calls=tuple(sorted(((pc, object_args), (4, object_args)))))
    yield "object-plan-at-noncall", p.Outcome.CAPABILITY, p5_body(
        test, stack=1, fuel=4, places=(alias,), imports=((18, ()),),
        calls=((3, object_args), (4, object_args)))
    yield "overlapping-object-arguments", p.Outcome.CAPABILITY, p5_body(
        enter + push + b"\x07\x00\x00" + leave + halt, stack=1, fuel=5, enters=zero,
        places=(local,), imports=((17, (p.Type.U32,)),), calls=((9, ((0, 0, p.RW), (0, 2, p.READ))),))
    # Both arms reserve exactly the same register/type/plan. Distinct ENTER
    # origins must not merge, even though the scalar shapes are identical.
    load_test = b"\x02\x01\x00"
    join = (load_test + b"\x06\x0c\x00" + enter + b"\x05\x0f\x00" + enter + leave + push + halt)
    yield "same-register-distinct-enter-join", p.Outcome.LIFETIME, p5_body(
        join, stack=1, fuel=7, enters=zero, places=(local,))
    unequal = load_test + b"\x06\x09\x00" + enter + leave + push + halt
    yield "different-depth-join", p.Outcome.LIFETIME, p5_body(
        unequal, stack=1, fuel=6, enters=zero, places=(local,))
    scalar_join = enter + load_test + b"\x06\x12\x00" + push + b"\x05\x18\x00"
    scalar_join += b"\x01\x01\x00\x00\x00\x00" + leave + halt
    yield "same-origins-different-scalar-types", p.Outcome.STACK_SHAPE, p5_body(
        scalar_join, stack=1, fuel=7, enters=zero, places=(local,))
    # Distinct ENTER sites at PCs 6 and 262 share their low byte. One arm
    # contains 250 bytes of stack-balanced work (34*7 + 3*4).
    padding = (push + b"\x04") * 34 + (b"\x02\x00\x00\x04") * 3
    late = load_test + b"\x06" + little(262) + enter + padding
    late += b"\x05" + little(265) + enter + leave + push + halt
    yield "wide-enter-site-join", p.Outcome.LIFETIME, p5_body(
        late, stack=1, fuel=81, enters=zero, places=(local,))


def witness_image():
    """No loan, scalar stack, input or result; two nested local registers."""
    code = b"\x08\x00\x00\x08\x01\x00\x07\x00\x00\x09\x09\x00"
    header = b"BVMP\x05\x00\x01\x00\x00\x00\x01\x00" + little(len(code)) + little(9502, 4)
    entry = little(1, 4) + little(len(code)) + little(0) + little(6) + b"\0\0\0"
    imported = little(7, 4) + b"\0\0\0"
    places = b"".join(little(1, 4) + bytes((repr_, rights, depth, origin)) + little(index) +
                      (little(1, 4) + little(0, 4) if depth else b"")
                      for origin, index, repr_, rights, depth in (
                          (1, 0, 0, 2, 0), (1, 1, 0, 3, 0), (2, 0, 0, 1, 0), (2, 0, 4, 2, 1)))
    plans = (little(2) + little(1) + b"\0\0\0\0" + little(0) + little(65535) +
             little(1) + little(2) + little(3) + little(123, 4))
    return reseal(header + bytes(32) + entry + imported + b"\0" + little(4) + places + plans + code)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("contract", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=args.output.resolve()))
    print(f"Native lifetime sample artifacts: {run}", flush=True)
    compiler, consumer = run / "compiler", run / "consumer"
    _copy_compiler(compiler)
    consumer.mkdir()
    shutil.copyfile(args.contract, consumer / "machine-contract.lizp")
    shutil.copyfile(SAMPLE / "replacement.lizp", consumer / "replacement.lizp")
    independent = compile_isolated(compiler, consumer, "replacement.lizp", "machine-contract.lizp", "out")
    reference = run / "trait-reference"
    subprocess.run([sys.executable, "-B", "tools/lizpc", str(SAMPLE / "replacement.lizp"), "--emit",
                    "package", "--trait", str(SAMPLE / "trait.lizp"), "--out-dir", str(reference)],
                   check=True)
    for artifact in _ARTIFACTS:
        if (independent / artifact).read_bytes() != (reference / artifact).read_bytes():
            raise RuntimeError(f"machine contract and trait output differ: {artifact}")
    contract = read_contract(args.contract)
    provision = provisioning(contract)
    policy = replace(location_policy(contract), lifetime=p.LifetimePolicy(
        contract.registers, frozenset(t.id for t in contract.trait.locations.types.values() if t.value == "copy"),
        {n.native.id: n.native.object_args for n in contract.trait.manifest.natives if n.native.object_args},
        sum(local for local, _ in contract.registers.values())))
    image = independent / "package.bvmp"
    data = image.read_bytes()
    p.analyze_fixed(data, provision, locations=policy)
    probe, late_probe = run / "witness.bvmp", run / "witness-late.bvmp"
    witness = witness_image()
    probe.write_bytes(witness)
    late_probe.write_bytes(witness[:58] + little(5) + witness[60:])
    command = [args.binary.resolve(), image, probe, late_probe]
    for name, expected, candidate in (*negatives(data), *origin_cases()):
        try:
            p.analyze_fixed(candidate, provision, locations=policy)
        except p.AnalysisError as error:
            if error.outcome != expected:
                raise RuntimeError(f"{name}: expected {expected.name}, got {error.outcome.name}: {error}") from error
        else:
            raise RuntimeError(f"{name}: accepted by host")
        path = run / f"{name}.bvmp"
        path.write_bytes(candidate)
        command.extend((str(expected + 1), path))  # C adds a configuration outcome after ACCEPT.
    subprocess.run(command, check=True)


if __name__ == "__main__":
    main()
