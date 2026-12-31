"""Expression subset for the BVMT trial. Run the staged copy, not production lizpc."""
import argparse
from dataclasses import dataclass
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reader import ListNode, Literal, Symbol, read
from tools import bvm_asm as isa, bvm_package as pkg

T = pkg.Type
DIRECT = pkg.MAGIC == b"BVMA"
MANIFEST_VERSION = 2 if DIRECT else 1
if {t.name.lower(): t.value for t in T} != isa.TYPES:
    raise ValueError("typed analyzer and ISA disagree")


def scalar(node):
    if isinstance(node, Symbol) and node.name in isa.TYPES:
        return T(isa.TYPES[node.name])
    raise ValueError("unsupported scalar")


def signature(args, result):
    return pkg.Signature(tuple(map(scalar, args)),
                         () if isinstance(result, Symbol) and result.name == "void" else (scalar(result),))


@dataclass(frozen=True)
class Interface:
    trait: str
    limits: pkg.Provisioning
    operations: dict

    @property
    def entry(self):
        return self.limits.entries[0]


def contract(text):
    match read(text, "typed.manifest", allow_strings=False):
        case [ListNode((Symbol("typed-manifest"), Literal(version), Symbol(trait), Literal(identity),
                        ListNode(args), result, ListNode((Symbol("limits"), *bounds)), *ops))] \
                if type(version) is int and version == MANIFEST_VERSION:
            pass
        case _:
            raise ValueError("unsupported typed manifest")
    if len(bounds) != 6 or not all(isinstance(b, Literal) and type(b.value) is int and
                                   0 < b.value <= 65535 for b in bounds):
        raise ValueError("expected six positive machine limits")
    size, stack, data, bindings, scratch, fuel = [b.value for b in bounds]
    entry = pkg.EntryContract(1, pkg.Profile.THREAD, signature(args, result), fuel)
    registry, operations = {}, {}
    for op in ops:
        match op:
            case ListNode((Symbol(label), Literal(number), ListNode(params), ret, Symbol("nonblocking"))):
                sig = signature(params, ret)
            case _:
                raise ValueError("invalid operation")
        key = label, sig.args
        if number in registry or key in operations:
            raise ValueError("duplicate typed operation")
        registry[number] = operations[key] = pkg.NativeContract(number, pkg.Effect.NONBLOCKING, sig)
    limits = pkg.Provisioning(identity, (entry,), registry, frozenset(registry),
                              size, stack, data, bindings, scratch)
    pkg.interface_fingerprint(identity, (entry,), tuple(registry.values()))
    return Interface(trait, limits, operations)


def emit(interface, imports, code, resources):
    entry = interface.entry
    sig = entry.signature
    # Same slot records for both conventions, filled by STORE or by the caller.
    slots = b"".join(bytes([t]) + bytes(4) for t in sig.args)
    digest = pkg.interface_fingerprint(interface.limits.interface_id, (entry,), imports)
    header = struct.pack("<4sBBHHHHI", pkg.MAGIC, 1, 0, 1, len(sig.args), len(imports),
                         len(code), interface.limits.interface_id)
    body = struct.pack("<IHHHB", entry.id, len(code), resources.stack_cells, resources.fuel,
                       entry.profile) + pkg._signature_bytes(sig)
    rows = b"".join(struct.pack("<IB", n.id, n.effects) + pkg._signature_bytes(n.signature)
                    for n in imports)
    return header + digest + body + slots + rows + code


def compile_body(interface, text):
    sig = interface.entry.signature
    match read(text, "behavior.lizp", allow_strings=False):
        case [ListNode((Symbol("behavior"), Symbol(label), ListNode(params),
                        Symbol(":requires"), Symbol(required), body))] if required == interface.trait:
            pass
        case _:
            raise ValueError("expected one behavior requiring the supplied trait")
    if len(params) != len(sig.args):
        raise ValueError(f"wrong arity: {required} requires {len(sig.args)} arguments")
    names = []
    for param, expected in zip(params, sig.args, strict=True):
        match param:
            case ListNode((Symbol(local), annotation)):
                actual = scalar(annotation)
            case _:
                raise ValueError(f"expected (name {expected.name.lower()}) for argument {len(names) + 1}")
        if local in names:
            raise ValueError(f"duplicate parameter: {local}")
        if actual != expected:
            raise ValueError(f"{local}: {required} requires {expected.name.lower()}, got {actual.name.lower()}")
        names.append(local)
    statements = [] if DIRECT else [f"STORE {i}" for i in reversed(range(len(params)))]
    used = {}

    def expression(node):
        match node:
            case Symbol(name) if name in names:
                index = names.index(name)
                statements.append(f"LOAD {index}")
                return sig.args[index]
            case ListNode((Symbol("f32"), Literal(value))) if type(value) is int and 0 <= value <= 65535:
                # The trial parser accepts explicit integer-derived binary32 literals.
                statements.append(struct.pack("<BBf", isa.BY_NAME["PUSH"].code, T.F32, value))
                return T.F32
            case ListNode((Symbol(op), *args)):
                kinds = tuple(expression(arg) for arg in args)
                native = interface.operations.get((op, kinds))
                if native is None:
                    raise ValueError(f"no granted overload for {op} with {kinds}")
                used[native.id] = native
                statements.append(native.id)
                return native.signature.results[0] if native.signature.results else None
            case _:
                raise ValueError("expected parameter or typed operation")

    result = expression(body)
    if sig.results != (() if result is None else (result,)):
        raise ValueError("wrong result type")
    ids = sorted(used)
    imports = tuple(used[n] for n in ids)
    statements.append("HALT")
    code = bytearray()
    for s in statements:
        if isinstance(s, int):
            s = f"NATIVE {ids.index(s)}"
        code.extend(s if isinstance(s, bytes) else isa.assemble(s))
    resources = pkg.analyze_code_resources(bytes(code), sig.args, imports, 1, pkg.Profile.THREAD, sig)
    image = emit(interface, imports, bytes(code), resources)
    pkg.analyze(image, interface.limits)
    return label, image, resources


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--manifest", required=True, type=Path)
    cli.add_argument("source", type=Path)
    cli.add_argument("-o", type=Path, required=True)
    options = cli.parse_args()
    if options.o.resolve() in (options.manifest.resolve(), options.source.resolve()):
        cli.error("output must not replace an input")
    try:
        name, image, report = compile_body(contract(options.manifest.read_text()), options.source.read_text())
    except (ValueError, OSError) as exc:
        cli.error(str(exc))
    options.o.write_bytes(image)
    print(name, len(image), report)
