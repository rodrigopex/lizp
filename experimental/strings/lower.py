"""Closed formatting fixture lowered to ordinary scalar Lizp and a literal pool."""
from dataclasses import dataclass
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from frontends.lizp.reader import Diagnostic, ListNode, Literal, Symbol, read
from frontends.lizp.trait_build import compile_trait_behavior, read_trait


# One byte per formatting operation: literal ordinals, then typed operations.
LABEL, SIGNED, UNSIGNED, HEX = range(8, 12)
MAX_OPS = 16
OPERATIONS = {LABEL: "label", SIGNED: "signed", UNSIGNED: "unsigned", HEX: "hex"}


@dataclass(frozen=True)
class Format:
    literals: tuple[bytes, ...]
    operations: tuple[int, ...]

    def envelope(self, plan, capacity):
        tokens = bytes(self.operations) if plan else b""
        header = b"ST1" + bytes([int(plan), capacity, len(self.literals), len(tokens)])
        return header + b"".join(bytes([len(s)]) + s + b"\0" for s in self.literals) + tokens

    def lower(self, plan):
        if plan:
            return "(fmt.execute input)"
        calls = ["(fmt.begin)"]
        for op in self.operations:
            if op < LABEL:
                calls.append(f"(fmt.text {op})")
            elif op == LABEL:
                calls.append("(fmt.label)")
            else:
                calls.append(f"(fmt.{OPERATIONS[op]} input)")
        return "(and " + " ".join(calls) + ")"


def parse_format(fmt, args, capacity):
    if not isinstance(fmt, Literal) or not isinstance(fmt.value, str):
        raise Diagnostic("expected literal format string", fmt.span)
    literals, ops = [], []
    minimum = 0

    def text(value):
        nonlocal minimum
        if not value:
            return
        if not value.isascii():
            raise Diagnostic("expected ASCII text", fmt.span)
        data = value.encode("ascii")
        if b"\0" in data:
            raise Diagnostic("embedded NUL", fmt.span)
        minimum += len(data)
        if data not in literals:
            literals.append(data)
        ops.append(literals.index(data))

    pos = used = 0
    while pos < len(fmt.value):
        end = fmt.value.find("%", pos)
        if end < 0:
            text(fmt.value[pos:])
            break
        text(fmt.value[pos:end])
        directive = fmt.value[end + 1:end + 2]
        pos = end + 2
        if directive == "%":
            text("%")
            continue
        if directive not in ("s", "u", "d", "x"):
            raise Diagnostic(f"unsupported format directive %{directive}", fmt.span)
        if used == len(args):
            raise Diagnostic("missing format argument", fmt.span)
        arg = args[used]
        used += 1
        match directive, arg:
            case "s", Literal(str(value)):
                text(value)
            case "s", Symbol("label"):
                ops.append(LABEL)
            case "d", ListNode((Symbol("i32"), Symbol("input"))):
                # The fixture only allows this exact explicit signed interpretation.
                minimum += 1
                ops.append(SIGNED)
            case ("u" | "x"), Symbol("input"):
                minimum += 1
                ops.append(UNSIGNED if directive == "u" else HEX)
            case ("d" | "u" | "x"), Literal(value) if type(value) is int:
                low, high = (-(1 << 31), 1 << 31) if directive == "d" else (0, 1 << 32)
                if not low <= value < high:
                    raise Diagnostic("integer outside format range", arg.span)
                text(format(value, "x" if directive == "x" else "d"))
            case _:
                raise Diagnostic(f"incompatible argument for %{directive}", arg.span)
    if used != len(args):
        raise Diagnostic("extra format argument", args[used].span)
    if minimum >= capacity:
        raise Diagnostic(f"output needs at least {minimum + 1} bytes including NUL, "
                         f"capacity is {capacity}", fmt.span)
    if len(literals) > LABEL or len(ops) > MAX_OPS:
        raise Diagnostic("format exceeds literal or operation budget", fmt.span)
    return Format(tuple(literals), tuple(ops))


def workload():
    path = HERE / "workload.lizp"
    machine, *programs = read(path.read_text(), str(path))
    match machine:
        case ListNode((Symbol("vm"), Symbol("panel"), Symbol(":registers"),
                       ListNode((ListNode((ListNode((Symbol("string-buffer"), Literal(cap))),
                                           Literal(1))),)))) if type(cap) is int and 1 <= cap <= 255:
            capacity = cap
        case _:
            raise Diagnostic("expected one fixed string-buffer register", machine.span)
    formats = {}
    for program in programs:
        match program:
            case ListNode((Symbol("behavior"), Symbol(name), ListNode((Symbol("input"),)),
                           ListNode((Symbol("let"), bindings, body)))):
                pass
            case _:
                raise Diagnostic("expected fixture behavior", program.span)
        match bindings:
            case ListNode((ListNode((Symbol(dest), ListNode((Symbol("make-string-buffer"),
                                                            Literal(size))))),)) if size == capacity:
                pass
            case _:
                raise Diagnostic("buffer must match provisioning", bindings.span)
        match body:
            case ListNode((Symbol("if"), ListNode((Symbol("format"), Symbol(target), fmt, *args)),
                           ListNode((Symbol("display.text"), Symbol(source))), Literal(0))) \
                    if dest == source == target and name.isalpha() and name not in formats:
                formats[name] = parse_format(fmt, args, capacity)
            case _:
                raise Diagnostic("expected guarded display of formatted buffer", body.span)
    return capacity, formats


def generate(out, plan):
    capacity, formats = workload()
    out.mkdir(parents=True, exist_ok=True)
    interface = 9902 if plan else 9901
    bindings = [("display.text", "", "u32", "display")]
    if plan:
        bindings.append(("fmt.execute", "u32", "bool", "execute"))
    else:
        bindings.extend([("fmt.begin", "", "bool", "begin"),
                         ("fmt.text", "u32", "bool", "text")])
        bindings.extend((f"fmt.{name}", "" if op == LABEL else "u32", "bool", name)
                        for op, name in OPERATIONS.items())
    trait = out / "trait.lizp"
    rows = [f"  (defnative {name} :id {i} :args ({arg}) :returns {result}"
            f" :binding frame :effects nonblocking :c-function fmt_{symbol})"
            for i, (name, arg, result, symbol) in enumerate(bindings, 1)]
    trait.write_text(f"(vm-trait panel :id {interface} :input u32 :result u32\n"
                     + "\n".join(rows) + ")\n")
    contract = read_trait(trait)
    header = [f"#define BUFFER_BYTES {capacity}", f"#define INTERFACE_ID {interface}",
              f"#define MAX_LITERALS {LABEL}", f"#define MAX_OPS {MAX_OPS}",
              "enum token { " + ", ".join(f"OP_{name.upper()} = {op}"
                                           for op, name in OPERATIONS.items()) + " };"]
    reports = []
    for name, fmt in formats.items():
        policy = out / f"{name}.lizp"
        policy.write_text(f"(behavior {name} :requires panel :input input\n"
                          f"  (if {fmt.lower(plan)} (display.text) 0))\n")
        compiled, _ = compile_trait_behavior(policy, contract)
        envelope = fmt.envelope(plan, capacity)
        image = envelope + compiled.data
        (out / f"{name}.bin").write_bytes(image)
        header.append(f"static const uint8_t pkg_{name}[] = {{" + ", ".join(map(str, image)) + "};")
        r = compiled.report
        reports.append(r)
        print(f"{out.name}/{name}: {len(image)} B ({len(envelope)} text header+pool+plan), "
              f"fuel={r.entries[0].fuel}, scratch={r.verifier_scratch_bytes}")
    for key in ("binding_slots", "stack_cells", "data_cells", "verifier_scratch_bytes"):
        header.append(f"#define {key.upper()} {max(getattr(r, key) for r in reports)}")
    header.append(f"#define FUEL {max(r.entries[0].fuel for r in reports)}")
    (out / "fixture.h").write_text("\n".join(header) + "\n")
