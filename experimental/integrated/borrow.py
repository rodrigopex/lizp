"""Closed borrow trial. Lower object places, never pointer-valued expressions."""
from dataclasses import dataclass
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parent / "manifest")]
from contract import parse
from frontends.lizp.native_build import _unqualified, read_source, source_overrides
from frontends.lizp.reader import ListNode, Literal, Symbol, read


@dataclass(frozen=True)
class Borrow:
    position: int
    writable: bool

    def accessor(self, write=False):
        if write and not self.writable:
            raise ValueError(f"argument {self.position} is read-only")
        return f"arg{self.position}." + ("write-id" if write else "read-id")


def parameters(args):
    """The two object positions are fixed by the C fixture, not chosen by code."""
    if not isinstance(args, ListNode) or len(args.items) != 3:
        raise ValueError("expected two sensor samples and a u32")
    names, borrows = set(), []
    for i, item in enumerate(args.items):
        match item:
            case ListNode((Symbol(name), ListNode((Symbol("const"), Symbol("sensor-sample"))))) if i < 2:
                borrows.append(Borrow(i, False))
            case ListNode((Symbol(name), Symbol("sensor-sample"))) if i < 2:
                borrows.append(Borrow(i, True))
            case ListNode((Symbol(name), Symbol("u32"))) if i == 2:
                pass
            case _:
                raise ValueError("unsupported argument type")
        if _unqualified(name, "argument") in names:
            raise ValueError("duplicate argument")
        names.add(name)
    return borrows


def lower(form, trait, borrows):
    match form:
        case ListNode((Symbol("behavior"), Symbol(label), ListNode((Symbol(a), Symbol(b), Symbol(delta))),
                       Symbol(":requires"), Symbol(required), body)) if required == trait:
            pass
        case _:
            raise ValueError("wrong behavior arity or trait")
    for identifier in (label, a, b, delta):
        _unqualified(identifier, "identifier")
    if len({a, b, delta}) != 3:
        raise ValueError("duplicate parameter")

    def expression(node, env):
        def place(obj):
            if obj not in env:
                raise ValueError(f"not a sensor-sample: {obj}")
            return env[obj]

        match node:
            case Symbol(value) if value == delta:
                return "input"
            case Literal(value) if type(value) is int and 0 <= value <= 0xffffffff:
                return str(value)
            case ListNode((Symbol("let"), ListNode((ListNode((Symbol(alias), Symbol(obj))),)), inner)):
                if _unqualified(alias, "alias") in env or alias == delta:
                    raise ValueError("shadowing outside trial subset")
                return expression(inner, {**env, alias: place(obj)})
            case ListNode((Symbol("sensor-sample-id"), Symbol(obj))):
                return f"({place(obj).accessor()})"
            case ListNode((Symbol("setf"), ListNode((Symbol("sensor-sample-id"), Symbol(obj))), rhs)):
                return f"({place(obj).accessor(write=True)} {expression(rhs, env)})"
            case ListNode((Symbol("+"), left, right)):
                return f"(+ {expression(left, env)} {expression(right, env)})"
            case _:
                raise ValueError("expected scalar expression; objects cannot escape")

    code = expression(body, dict(zip((a, b), borrows, strict=True)))
    return f"(import std)\n(behavior {label} :requires {trait} :input input {code})\n"


def compile_behavior(manifest, source):
    text = read_source(manifest)
    match read(text, str(manifest), allow_strings=False):
        case [ListNode((Symbol("borrow-trial"), Literal(version), Symbol(":args"), args, scalar))] \
                if type(version) is int and version == 1:
            pass
        case _:
            raise ValueError("invalid borrow manifest")
    contract = parse(text[scalar.span.start:scalar.span.end], str(manifest))
    borrows = parameters(args)
    match read(read_source(source), str(source), allow_strings=False):
        case [form]:
            lowered = lower(form, contract.trait, borrows)
        case _:
            raise ValueError("expected one behavior")
    with source_overrides({"lowered.lizp": lowered}):
        compiled, _ = contract.compile("lowered.lizp")
    return compiled


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("source", type=Path)
    parser.add_argument("-o", type=Path, required=True)
    options = parser.parse_args()
    if options.o.resolve() in (options.source.resolve(), options.manifest.resolve()):
        parser.error("output must not replace an input")
    try:
        options.o.write_bytes(compile_behavior(options.manifest, options.source).data)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
