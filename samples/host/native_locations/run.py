"""Compile one independent v4 replacement, replay it on both C layouts."""

import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

from frontends.lizp.machine_contract import read_contract
from samples.host.machine_contract.run import _copy_compiler, compile_isolated
from samples.host.typed_machine.run import provisioning, word
from tools import bvm_package as p


SAMPLE = Path(__file__).resolve().parent


def boundaries(data):
    end_types = 63 + data[61] + data[62]
    imports = end_types + word(data, 8) * 5
    locations = imports
    for _ in range(word(data, 10)):
        locations += 7 + data[locations + 5] + data[locations + 6]
    code = len(data) - word(data, 12)
    return end_types, imports, locations, code


def reseal(data):
    """Recompute the documented fingerprint without the compiler encoder."""
    end_types, imports, _, code = boundaries(data)
    digest = hashlib.sha256(
        b"BVM-IFACE-v4\0" + data[5:6] + data[14:18] + data[6:8] +
        data[50:54] + data[60:end_types] + data[10:12] + data[imports:code]
    ).digest()
    return data[:18] + digest + data[50:]


def little(n, width=4):
    return n.to_bytes(width, "little")


def negatives(data, policy):
    def edit(offset, bits):
        return data[:offset] + bits + data[offset + len(bits):]

    slots, _, section, code = boundaries(data)
    places = section + 1 + 10 * data[section]
    place_count = word(data, places)
    rows, pos = [], places + 2
    for _ in range(place_count):
        end = pos + 7 + 8 * data[pos + 6]
        rows.append((pos, data[pos:end]))
        pos = end

    def update_rows(records):
        return reseal(data[:places] + little(len(records), 2) + b"".join(records) + data[code:])

    def row_for(root, *members):
        for ordinal, (offset, row) in enumerate(rows):
            if (row[:4] == little(root) and
                    tuple(row[i:i + 4] for i in range(7, len(row), 8)) ==
                    tuple(little(n) for n in members)):
                return ordinal, offset, row
        raise RuntimeError("expected sample location was not emitted")

    src, src_offset, src_row = row_for(100, 1, 1)
    dst, dst_offset, _ = row_for(200, 1, 1)
    _, ref_offset, _ = row_for(200, 2, 1)
    _, mirror_offset, _ = row_for(300, 1)
    real_rows = [r for _, r in rows]

    for version in (1, 2, 3):
        yield f"old-version-{version}", p.Outcome.VERSION, edit(4, bytes((version,)))
    yield "digest", p.Outcome.INTERFACE, edit(18, bytes((data[18] ^ 1,)))
    yield "object-count-zero", p.Outcome.FORMAT, edit(section, b"\0")
    yield "object-write-only", p.Outcome.FORMAT, edit(section + 2, b"\x02")
    yield "object-wrong-mode", p.Outcome.INTERFACE, reseal(edit(section + 2, b"\x03"))
    yield "object-wrong-type", p.Outcome.INTERFACE, reseal(edit(section + 7, little(20)))
    yield "object-duplicate-authority", p.Outcome.INTERFACE, reseal(edit(section + 13, little(100)))
    yield "object-duplicate-position", p.Outcome.FORMAT, edit(section + 11, b"\0")
    yield "object-moved-position", p.Outcome.INTERFACE, reseal(edit(section + 11, b"\x01"))
    yield "bad-argument-slot", p.Outcome.FORMAT, edit(slots, b"\x01")
    yield "location-zero-depth", p.Outcome.FORMAT, edit(src_offset + 6, b"\0")
    yield "location-depth-limit", p.Outcome.FORMAT, edit(src_offset + 6, b"\x05")
    yield "duplicate-location", p.Outcome.FORMAT, update_rows([src_row, *real_rows])
    yield "location-rights-bits", p.Outcome.FORMAT, edit(src_offset + 5, b"\x81")
    yield "location-zero-member", p.Outcome.FORMAT, edit(src_offset + 7, little(0))
    yield "location-leaf-child", p.Outcome.FORMAT, edit(src_offset + 19, little(20))
    yield "location-no-child", p.Outcome.FORMAT, edit(src_offset + 11, little(0))
    yield "location-repr-out-of-range", p.Outcome.FORMAT, edit(src_offset + 4, b"\x05")
    yield "location-repr-mismatch", p.Outcome.CAPABILITY, reseal(edit(src_offset + 4, b"\x03"))
    yield "location-child-mismatch", p.Outcome.CAPABILITY, reseal(edit(src_offset + 11, little(10)))
    yield "location-unknown-member", p.Outcome.CAPABILITY, reseal(edit(mirror_offset + 7, little(99)))
    yield "location-root-mismatch", p.Outcome.CAPABILITY, reseal(edit(src_offset, little(99)))
    yield "const-root-escalation", p.Outcome.CAPABILITY, reseal(edit(src_offset + 5, b"\x03"))
    yield "nested-edge-escalation", p.Outcome.CAPABILITY, reseal(edit(ref_offset + 5, b"\x03"))
    yield "place-capacity", p.Outcome.LOCATION_CAPACITY, update_rows(
        [*real_rows, *(little(400 + i) + src_row[4:] for i in range(policy.capacity - place_count + 1))])
    yield "trailing-location-byte", p.Outcome.FORMAT, data[:code] + b"\0" + data[code:]

    slot_count = word(data, 8)
    length = {0: 1, 1: 6, 2: 3, 3: 3, 4: 1, 5: 3, 6: 3, 7: 3}
    pc = code
    while pc < len(data):
        if data[pc] == 3 and word(data, pc + 1) == slot_count + dst:
            break
        pc += length[data[pc]]
    else:
        raise RuntimeError("expected destination store")
    yield "store-to-read-place", p.Outcome.CODE, edit(pc + 1, little(slot_count + src, 2))
    yield "store-to-scalar-argument", p.Outcome.CODE, edit(pc + 1, little(0, 2))
    yield "load-from-write-place", p.Outcome.CODE, reseal(edit(dst_offset + 5, b"\x02"))
    # Admit a different valid plan into the inactive bank before failing code.
    # If this overwrites the active bank, the next invocation reads another member.
    changed = update_rows([*real_rows[1:2], src_row[:7] + little(2) + src_row[11:], *real_rows[2:]])
    yield "bind-new-plan-then-bad-code", p.Outcome.CODE, changed[:pc] + b"\xff" + changed[pc + 1:]
    for cut in range(len(data)):
        yield f"truncated-{cut}", p.Outcome.FORMAT, data[:cut]


def location_policy(contract):
    schema = contract.trait.locations
    assert schema is not None
    return p.LocationPolicy(
        tuple(obj.wire for obj in schema.objects),
        {typ.id: {member.id: p.MemberGrant(
            member.rights, member.representation, schema.types[member.child].id if member.child else 0,
            member.extent)
            for member in typ.members.values()} for typ in schema.types.values()},
        contract.limits[":location-slots"][0])


def arity_boundary(output):
    """Frame the same scalar body with 255 and 256 total arguments."""
    argc, interface_id = 254, 9402
    entry = little(1) + little(1, 2) + little(0, 2) + little(1, 2) + bytes((0, argc, 0))
    header = b"BVMP\x04\x00" + little(1, 2) + little(argc, 2) + b"\0\0\x01\0" + little(interface_id)
    prefix = header + bytes(32) + entry + bytes((p.Type.U32,)) * argc + b"\x02\0\0\0\0" * argc
    one = b"\0\x01" + little(100) + little(20)
    two = b"\x01\x01" + little(101) + little(20)
    provision = p.Provisioning(
        interface_id, (p.EntryContract(1, p.Profile.THREAD, p.Signature((p.Type.U32,) * argc), 1),),
        {}, frozenset(), 2048, 0, argc, 0, 6)
    policy = p.LocationPolicy((p.ObjectParameter(0, p.READ, 100, 20),),
                              {20: {1: p.MemberGrant(p.READ, p.Representation.U16)}}, 0)
    valid, excess = (reseal(prefix + records + b"\0\0\0") for records in (b"\x01" + one, b"\x02" + one + two))
    p.analyze_fixed(valid, provision, locations=policy)
    try:
        p.analyze_fixed(excess, provision, locations=policy)
    except p.AnalysisError as exc:
        if exc.outcome != p.Outcome.FORMAT:
            raise RuntimeError("256 arguments must report FORMAT") from exc
    else:
        raise RuntimeError("256 arguments were accepted")
    paths = []
    for count, data in ((255, valid), (256, excess)):
        path = output / f"arity-{count}.bvmp"
        path.write_bytes(data)
        paths.append(path)
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout_a", type=Path)
    parser.add_argument("layout_b", type=Path)
    parser.add_argument("contract", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    binaries = [args.layout_a.resolve(), args.layout_b.resolve()]
    if not all(binary.is_file() for binary in binaries):
        parser.error("link both C layouts before compiling the replacement")
    args.output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=args.output.resolve()))
    print(f"Native location artifacts: {run}", flush=True)
    compiler, consumer = run / "compiler", run / "consumer"
    _copy_compiler(compiler)
    consumer.mkdir()
    contract, source = "machine-contract.lizp", "replacement.lizp"
    shutil.copyfile(args.contract, consumer / contract)
    shutil.copyfile(SAMPLE / source, consumer / source)
    replacement = compile_isolated(compiler, consumer, source, contract, "replacement")
    trusted = read_contract(consumer / contract)
    provision, policy = provisioning(trusted), location_policy(trusted)
    image = replacement / "package.bvmp"
    data = image.read_bytes()
    p.analyze_fixed(data, provision, locations=policy)
    if reseal(data) != data:
        raise RuntimeError("v4 fingerprint differs from independent encoding")

    reject = run / "reject"
    reject.mkdir()
    paths, expected = [], []
    for name, outcome, payload in negatives(data, policy):
        path = reject / (name + ".bvmp")
        path.write_bytes(payload)
        try:
            p.analyze_fixed(payload, provision, locations=policy)
        except p.AnalysisError as exc:
            if exc.outcome != outcome:
                raise RuntimeError(f"{name}: host expected {outcome.name}, got {exc.outcome.name}") from exc
        else:
            raise RuntimeError(f"{name}: host accepted an invalid package")
        paths.append(str(path))
        expected.append(f"rejection: {outcome + 1}")  # C has CONFIGURATION at ordinal 1.

    boundary_paths = arity_boundary(run)
    layouts = []
    for binary in binaries:
        subprocess.run([str(binary), "--arity", *boundary_paths], check=True)
        result = subprocess.run([str(binary), str(image), *paths], check=True, text=True,
                                stdout=subprocess.PIPE)
        layout, factory, updated, *rejected = result.stdout.splitlines()
        (run / f"{binary.name}.log").write_text(result.stdout, encoding="ascii")
        if (factory, updated) != ("factory: 27", "replacement: 32") or rejected != expected:
            for path, wanted, seen in zip(paths, expected, rejected):
                if wanted != seen:
                    raise RuntimeError(f"{binary.name} {path}: target expected {wanted}, got {seen}")
            raise RuntimeError(f"unexpected runtime or admission output from {binary.name}")
        layouts.append(tuple(int(part) for part in layout.removeprefix("layout: ").split()))
    if any(a == b for a, b in zip(*layouts)) or len(layouts[0]) != 2 or len(layouts[1]) != 2:
        raise RuntimeError("sample must move both the root and leaf offsets across builds")
    print(f"One {len(data)}-byte replacement on layouts {layouts}; "
          f"{len(expected)} matching rejections per layout with state retained")


if __name__ == "__main__":
    main()
