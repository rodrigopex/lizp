"""Compile a v3 replacement after linking and exercise independent admission."""

import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from frontends.lizp.machine_contract import read_contract
from samples.host.machine_contract.run import _ARTIFACTS, _copy_compiler, compile_isolated
from tools import bvm_package as p


SAMPLE = Path(__file__).resolve().parent
ROOT = SAMPLE.parents[2]


def word(data, offset):
    return int.from_bytes(data[offset:offset + 2], "little")


def reseal_interface(data):
    """Construct a matching compatibility digest from the wire, not the emitter."""
    args_and_results = 63 + data[61] + data[62]
    imports = args_and_results + word(data, 8) * 5
    start_code = len(data) - word(data, 12)
    digest = hashlib.sha256(
        b"BVM-IFACE-v3\0" + data[5:6] + data[14:18] + data[6:8] +
        data[50:54] + data[60:args_and_results] + data[10:12] + data[imports:start_code]
    ).digest()
    return data[:18] + digest + data[50:]


def negatives(data, provision):
    def edit(offset, bits):
        return data[:offset] + bits + data[offset + len(bits):]

    code = len(data) - word(data, 12)
    slots = 63 + data[61] + data[62]
    first_import = slots + word(data, 8) * 5

    def body(code_bytes, stack, fuel):
        length = len(code_bytes).to_bytes(2, "little")
        return (edit(12, length)[:54] + length +
                stack.to_bytes(2, "little") + fuel.to_bytes(2, "little") +
                data[60:code] + code_bytes)

    def imports(numbers):
        rows = []
        for ident in numbers:
            native = provision.natives[ident]
            sig = native.signature
            rows.append(ident.to_bytes(4, "little") +
                        bytes((native.effects, len(sig.args), len(sig.results), *sig.args, *sig.results)))
        return reseal_interface(edit(10, len(rows).to_bytes(2, "little"))[:first_import] +
                                b"".join(rows) + data[code:])

    # Most mutations retain a correct digest: slot and code bytes aren't hashed.
    yield "legacy-v1", p.Outcome.VERSION, edit(4, b"\x01")
    yield "sleep-v2", p.Outcome.VERSION, edit(4, b"\x02")
    yield "wrong-id", p.Outcome.INTERFACE, reseal_interface(edit(50, b"\x02"))
    yield "wrong-signature", p.Outcome.INTERFACE, reseal_interface(edit(64, b"\x02"))
    yield "wrong-arity", p.Outcome.INTERFACE, reseal_interface(edit(61, b"\x04\x00"))
    yield "wrong-profile", p.Outcome.PROFILE, reseal_interface(edit(60, b"\x01"))
    yield "wrong-domain", p.Outcome.INTERFACE, edit(18, bytes((data[18] ^ 1,)))
    yield "prefix-wrong-type", p.Outcome.FORMAT, edit(slots + 5, b"\x02")
    yield "prefix-nonzero", p.Outcome.FORMAT, edit(slots + 6, b"\x01")
    yield "prefix-invalid-bool", p.Outcome.FORMAT, edit(slots + 1, b"\x02")
    yield "prefix-too-short", p.Outcome.FORMAT, (
        edit(8, b"\x02\x00")[:slots + 10] + data[first_import:])
    more_slots = provision.data_cells + 1 - word(data, 8)
    yield "data-capacity", p.Outcome.DATA_CAPACITY, (
        edit(8, (provision.data_cells + 1).to_bytes(2, "little"))[:first_import] +
        b"\x01\x00\x00\x00\x00" * more_slots + data[first_import:])
    yield "binding-capacity", p.Outcome.BINDING_CAPACITY, imports(
        sorted(provision.natives)[:provision.binding_slots + 1])
    # Bind lizp.scalar.i32.sub at ordinal zero in the inactive bank, then
    # reject because code still uses ordinal one. If the active bank were
    # overwritten, subtraction would change the next sensor.adjust result.
    yield "new-bindings-then-bad-code", p.Outcome.CODE, imports((0x53544402,))
    yield "stack-capacity", p.Outcome.STACK_CAPACITY, edit(
        56, (provision.stack_cells + 1).to_bytes(2, "little"))
    yield "fuel-capacity", p.Outcome.FUEL_CAPACITY, edit(
        58, (provision.entries[0].fuel_limit + 1).to_bytes(2, "little"))
    yield "scratch-capacity", p.Outcome.VERIFY_SCRATCH, body(
        b"\x02\x01\x00\x04" * 24 + b"\x02\x01\x00\x00", 1, 50)
    yield "stack-claim", p.Outcome.STACK_CLAIM, edit(56, b"\x03\x00")
    yield "fuel-claim", p.Outcome.FUEL_CLAIM, edit(58, b"\x01\x00")
    yield "result-type", p.Outcome.STACK_SHAPE, body(b"\x02\x02\x00\x00", 1, 2)
    yield "result-count", p.Outcome.STACK_SHAPE, body(b"\x00", 0, 1)
    yield "branch-join-type", p.Outcome.STACK_SHAPE, body(
        b"\x02\x00\x00\x06\x0c\x00\x02\x01\x00\x05\x0f\x00\x02\x02\x00\x00", 1, 5)
    yield "bad-branch", p.Outcome.CONTROL_FLOW, body(b"\x05\x01\x00\x00", 0, 2)
    yield "dead-code", p.Outcome.CONTROL_FLOW, body(b"\x05\x04\x00\x00\x00", 0, 2)
    yield "store-into-argument", p.Outcome.CODE, body(
        b"\x02\x00\x00\x06\x0c\x00\x02\x01\x00\x03\x01\x00\x02\x01\x00\x00", 1, 5)
    yield "load-outside-declared-slots", p.Outcome.CODE, body(
        b"\x02\x04\x00\x00", 1, 2)
    yield "native-argument-type", p.Outcome.STACK_SHAPE, body(
        b"\x02\x01\x00\x02\x01\x00\x07\x00\x00\x00", 2, 4)
    for cut in range(len(data)):
        yield f"truncated-{cut}", p.Outcome.FORMAT, data[:cut]


def provisioning(contract):
    def wire(types):
        return tuple(p.Type[typ.name] for typ in types)

    manifest = contract.trait.manifest
    entry, = manifest.entries
    limits = contract.limits
    natives = {}
    for row in manifest.natives:
        n = row.native
        natives[n.id] = p.NativeContract(
            n.id, p.Effect[n.effects.name], p.Signature(wire(n.args), wire((n.result,) if n.result else ())))
    return p.Provisioning(
        manifest.interface_id,
        (p.EntryContract(entry.id, p.Profile.THREAD, p.Signature(wire(entry.args), wire(entry.results)),
                         limits[":fuel"][0]),),
        natives, frozenset(natives),
        *(limits[key][0] for key in (":package-bytes", ":stack-cells", ":data-cells",
                                     ":binding-slots", ":scratch-bytes")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("contract", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    if not binary.is_file():
        parser.error("link bvm_typed_machine_sample before compiling its replacement")
    args.output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=args.output.resolve()))
    print(f"Typed machine artifacts: {run}", flush=True)
    compiler, consumer = run / "compiler", run / "consumer"
    _copy_compiler(compiler)
    consumer.mkdir()
    contract, source = "machine-contract.lizp", "replacement.lizp"
    shutil.copyfile(args.contract, consumer / contract)
    shutil.copyfile(SAMPLE / source, consumer / source)
    replacement = compile_isolated(compiler, consumer, source, contract, "replacement")
    reference = run / "trait-reference"
    subprocess.run([sys.executable, "-B", str(ROOT / "tools/lizpc"), str(SAMPLE / source),
                    "--emit", "package", "--trait", str(SAMPLE / "trait.lizp"),
                    "--out-dir", str(reference)], check=True)
    for artifact in _ARTIFACTS:
        if (replacement / artifact).read_bytes() != (reference / artifact).read_bytes():
            raise RuntimeError(f"machine contract and trait outputs differ: {artifact}")

    provision = provisioning(read_contract(consumer / contract))
    image = replacement / "package.bvmp"
    data = image.read_bytes()
    report = p.analyze_fixed(data, provision, typed=True)
    if report.entries[0].stack_cells >= len(provision.entries[0].signature.args):
        raise RuntimeError("the sample must demonstrate fewer operand cells than arguments")
    if reseal_interface(data) != data:
        raise RuntimeError("v3 wire fingerprint differs from independent encoding")

    wrong_grant = (consumer / contract).read_bytes().replace(
        b"(native sensor.adjust :id 17 ", b"(native sensor.adjust :id 18 ", 1)
    (consumer / "wrong-grant.lizp").write_bytes(wrong_grant)
    wrong = compile_isolated(compiler, consumer, source, "wrong-grant.lizp", "wrong-grant")
    candidates = [("ungranted-native", p.Outcome.INTERFACE, (wrong / "package.bvmp").read_bytes()),
                  *negatives(data, provision)]
    reject = run / "reject"
    reject.mkdir()
    paths, expected = [], []
    for name, outcome, payload in candidates:
        path = reject / (name + ".bvmp")
        path.write_bytes(payload)
        try:
            p.analyze_fixed(payload, provision, typed=True)
        except p.AnalysisError as exc:
            if exc.outcome != outcome:
                raise RuntimeError(f"{name}: host expected {outcome.name}, got {exc.outcome.name}") from exc
        else:
            raise RuntimeError(f"{name}: host accepted an invalid package")
        paths.append(str(path))
        expected.append(f"rejection: {outcome + 1}")  # C includes CONFIGURATION at ordinal 1.

    result = subprocess.run([str(binary), str(image), *paths], check=True, text=True,
                            stdout=subprocess.PIPE)
    lines = result.stdout.splitlines()
    if lines != ["factory: -4", *expected, "replacement: 96"]:
        for (name, _, _), wanted, seen in zip(candidates, expected, lines[1:-1]):
            if wanted != seen:
                raise RuntimeError(f"{name}: target expected {wanted}, got {seen}")
        raise RuntimeError("unexpected runtime or admission output")
    print(f"{lines[0]}; {lines[-1]}; {len(candidates)} matching rejections with state retained")


if __name__ == "__main__":
    main()
