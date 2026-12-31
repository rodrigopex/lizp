"""Compile independently, compare the readers, and replay native text effects."""

import argparse
from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from frontends.lizp.machine_contract import read_contract
from samples.host.indexed_locations.run import indexed_policy, seal, u16, u32
from samples.host.machine_contract.run import _ARTIFACTS, _copy_compiler, compile_isolated
from samples.host.typed_machine.run import provisioning
from tools import bvm_package as p


SAMPLE = Path(__file__).resolve().parent


def policy_for(contract):
    base = indexed_policy(contract)
    capacity = contract.limits[":text-bytes"][0]
    scopes = contract.limits[":text-scopes"][0]
    natives = frozenset(row.native.id for row in contract.trait.manifest.natives if row.native.text_arg)
    return replace(base, lifetime=replace(base.lifetime, scope_capacity=base.lifetime.scope_capacity + scopes),
                   text=p.TextPolicy(capacity, scopes, natives))


def extension(buffers=(), sites=(), kind=1):
    rows, data = b"", b""
    for pc, mode, ref, content in sites:
        rows += u16(pc) + bytes((mode,)) + u16(ref) + u16(len(data)) + u16(len(content))
        data += content
    return (bytes((kind,)) + u16(len(buffers)) + u16(len(sites)) +
            b"".join(u16(offset) + u16(capacity) for offset, capacity in buffers) + rows + data)


def wire(code, *, stack=1, fuel=2, enters=(), ext=b"", native=None, length=None):
    """Independent v6 writer for the sample signature, without scalar places."""
    header = (b"BVMP\x06\0" + u16(1) + u16(1) + u16(int(native is not None)) +
              u16(len(code)) + u32(9607) + bytes(32))
    entry = u32(1) + u16(len(code)) + u16(stack) + u16(fuel) + b"\0\x01\x01\0\x02"
    # The display has no scalar arguments/results; sample.check takes one bool.
    imported = (u32(native) + (b"\0\x01\0\0" if native == 11 else bytes(3))) if native is not None else b""
    objects = b"\x01\0\x01" + u32(100) + u32(10)
    lifetime = u16(len(enters)) + bytes(6) + b"".join(b"\xff\xff" + u16(ref) for ref in enters)
    return seal(header + entry + bytes(5) + imported + objects + bytes(6) + lifetime +
                u32(len(ext) if length is None else length) + ext + code)


DONE = b"\x01\x02\x2a\0\0\0\x00"  # PUSH u32 42; HALT.
ENTER, ENTER2, LEAVE = b"\x08\0\0", b"\x08\x01\0", b"\x09"
NATIVE, FORMAT = b"\x07\0\0", b"\x07\xff\xff"
EMPTY, PRINT_U32 = b"\0\0\0", b"\x01\x02\0\0\0\0"


def vectors():
    fmt, cap, code, shape, life = p.Outcome.FORMAT, p.Outcome.CAPABILITY, p.Outcome.CODE, p.Outcome.STACK_SHAPE, p.Outcome.LIFETIME
    yield "old-empty-trailer", p.Outcome.ACCEPT, wire(DONE)
    yield "literal-empty", p.Outcome.ACCEPT, wire(
        NATIVE + DONE, fuel=3, native=12, ext=extension(sites=((0, 3, 0, b"\0"),)))
    yield "empty-format-one-byte", p.Outcome.ACCEPT, wire(
        ENTER + FORMAT + b"\x04" + LEAVE + DONE, fuel=6, enters=(0,),
        ext=extension(((0, 1),), ((3, 1, 0, EMPTY),)))
    yield "siblings-reuse-region", p.Outcome.ACCEPT, wire(
        ENTER + LEAVE + ENTER2 + LEAVE + DONE, fuel=6, enters=(0, 1), ext=extension(((0, 25), (0, 25))))
    yield "unknown-extension", fmt, wire(DONE, ext=extension(((0, 1),), kind=2))
    yield "extension-empty-kind", fmt, wire(DONE, ext=extension())
    yield "wrong-length", fmt, wire(DONE, length=65536)
    yield "unclaimed-byte", fmt, wire(DONE, ext=extension(((0, 1),)) + b"\0")
    yield "zero-buffer", fmt, wire(DONE, ext=extension(((0, 0),)))
    yield "range-overflow", p.Outcome.LOCATION_CAPACITY, wire(DONE, ext=extension(((65535, 1),)))
    yield "one-byte-above-ceiling", p.Outcome.LOCATION_CAPACITY, wire(DONE, ext=extension(((0, 26),)))
    yield "invalid-enter-ref", cap, wire(ENTER + LEAVE + DONE, fuel=4, enters=(1,), ext=extension(((0, 1),)))
    yield "native-omits-text", cap, wire(NATIVE + DONE, fuel=3, native=12)
    yield "format-omits-site", code, wire(FORMAT + b"\x04" + DONE, fuel=4)
    yield "binding-does-not-grant-text", cap, wire(
        b"\x02\0\0" + NATIVE + DONE, fuel=4, native=11, ext=extension(sites=((3, 3, 0, b"A\0"),)))
    yield "site-off-instruction", code, wire(
        NATIVE + DONE, fuel=3, native=12, ext=extension(sites=((1, 3, 0, b"A\0"),)))
    yield "site-on-noncall", cap, wire(DONE, ext=extension(sites=((0, 3, 0, b"A\0"),)))
    yield "duplicate-site", fmt, wire(DONE, ext=extension(sites=((0, 3, 0, b"A\0"), (0, 3, 0, b"B\0"))))
    for name, content in (("missing-nul", b"A"), ("embedded-nul", b"A\0B\0"), ("high-bit", b"\x80\0")):
        yield f"literal-{name}", fmt, wire(
            NATIVE + DONE, fuel=3, native=12, ext=extension(sites=((0, 3, 0, content),)))
    for name, data in (("type", b"\x01\0\0\0\0\0"), ("truncated", b"\0\x01\0"),
                       ("nul", b"\0\x01\0\0"), ("high-bit", b"\0\x01\0\x80"), ("extra", EMPTY + b"\x01")):
        yield f"format-{name}", fmt, wire(
            ENTER + FORMAT + b"\x04" + LEAVE + DONE, fuel=6, enters=(0,),
            ext=extension(((0, 1),), ((3, 1, 0, data),)))
    for name, prefix, expected in (("underflow", b"", shape), ("wrong-signedness", b"\x01\x01" + bytes(4), shape)):
        yield name, expected, wire(ENTER + prefix + FORMAT + b"\x04" + LEAVE + DONE,
                                   fuel=6 + bool(prefix), enters=(0,),
                                   ext=extension(((0, 1),), ((3 + len(prefix), 1, 0, PRINT_U32),)))
    yield "format-dead-buffer", life, wire(FORMAT + b"\x04" + DONE, fuel=4,
                                         ext=extension(((0, 1),), ((0, 1, 0, EMPTY),)))
    yield "native-expired-buffer", life, wire(
        ENTER + LEAVE + NATIVE + DONE, fuel=5, enters=(0,), native=12,
        ext=extension(((0, 1),), ((4, 2, 0, b""),)))
    yield "overlapping-nested-buffer", life, wire(
        ENTER + ENTER2 + LEAVE * 2 + DONE, fuel=6, enters=(0, 1), ext=extension(((0, 2), (1, 2))))
    yield "above-text-scope-ceiling", life, wire(
        ENTER + ENTER2 + b"\x08\x02\0" + LEAVE * 3 + DONE,
        fuel=8, enters=(0, 1, 2), ext=extension(((0, 1), (1, 1), (2, 1))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fixed", nargs=2, required=True, type=Path)
    parser.add_argument("--planned", nargs=2, required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=args.output.resolve()))
    print(f"ASCII replay artifacts: {run}", flush=True)
    compiler = run / "compiler"
    _copy_compiler(compiler)
    reference = run / "trait-reference"
    subprocess.run([sys.executable, "-B", "tools/lizpc", SAMPLE / "replacement.lizp", "--emit", "package",
                    "--trait", SAMPLE / "trait.lizp", "--out-dir", reference], check=True)
    for mode, (binary, exported) in (("fixed", args.fixed), ("planned", args.planned)):
        consumer = run / mode
        consumer.mkdir()
        shutil.copyfile(SAMPLE / "replacement.lizp", consumer / "replacement.lizp")
        shutil.copyfile(exported, consumer / "contract.lizp")
        independent = compile_isolated(compiler, consumer, "replacement.lizp", "contract.lizp", "out")
        for artifact in _ARTIFACTS:
            if (independent / artifact).read_bytes() != (reference / artifact).read_bytes():
                raise RuntimeError(f"{mode} contract and trait output differ: {artifact}")
        image = independent / "package.bvmp"
        contract = read_contract(exported)
        provision, policy = provisioning(contract), policy_for(contract)
        p.analyze_fixed(image.read_bytes(), provision, locations=policy)
        rejected = []
        for name, expected, candidate in vectors():
            try:
                p.analyze_fixed(candidate, provision, locations=policy)
                actual = p.Outcome.ACCEPT
            except p.AnalysisError as error:
                actual = error.outcome
            if actual != expected:
                raise RuntimeError(f"{mode} {name}: expected {expected.name}, got {actual.name}")
            path = consumer / f"{name}.bvmp"
            path.write_bytes(candidate)
            if expected == p.Outcome.ACCEPT:
                subprocess.run([binary.resolve(), "--admit", path], check=True)
            else:
                rejected += [str(expected + 1), path]  # C includes CONFIGURATION.
        subprocess.run([binary.resolve(), image, *rejected], check=True)
        print(f"{mode}: {len(rejected) // 2} rejections matched in C and Python")


if __name__ == "__main__":
    main()
