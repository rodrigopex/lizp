"""One bounded format site or immutable display literal per fixture program."""
from reader import ListNode, Literal, Symbol
from tools import bvm_package as pkg

CAPACITY, MAX_TOKENS, BUFFER_PLAN = 64, 16, 5
LITERAL, UNSIGNED, SIGNED = 0, 1, 2
FORMAT = pkg.NativeContract(0x53544420, pkg.Effect.INLINE_SAFE,
                            pkg.Signature((pkg.Type.U32, pkg.Type.I32), (pkg.Type.BOOL,)))
DISPLAY = pkg.NativeContract(FORMAT.id + 1, pkg.Effect.INLINE_SAFE, pkg.Signature((), (pkg.Type.U32,)))
CONSTANT = pkg.NativeContract(FORMAT.id + 2, pkg.Effect.INLINE_SAFE, DISPLAY.signature)


def literal(value):
    if not value.isascii() or "\0" in value or len(value) > 127:
        raise ValueError("expected at most 127 non-NUL ASCII bytes")
    data = value.encode("ascii")
    return bytes((LITERAL, len(data))) + data + b"\0"


def section(capacity, tokens):
    payload = bytes((capacity, len(tokens))) + b"".join(tokens)
    if len(tokens) > MAX_TOKENS or len(payload) > 255:
        raise ValueError("text plan too large")
    return bytes((len(payload),)) + payload


def format_plan(value, capacity):
    """Compile directives once. No format language or variadic call on target."""
    tokens, text, types = [], [], []

    def flush():
        if text:
            tokens.append(literal("".join(text)))
            text.clear()

    chars = iter(value)
    for char in chars:
        if char not in "%~":
            text.append(char)
            continue
        op = next(chars, "")
        if op == char:
            text.append(char)
            continue
        if len(types) >= 2:
            raise ValueError("too many format directives")
        expected = (UNSIGNED, SIGNED)[len(types)]
        if char + op not in ("~a", "%u" if expected == UNSIGNED else "%d"):
            raise ValueError("expected ~a or matching %u/%d directive")
        flush()
        types.append(expected)
        tokens.append(bytes((expected,)))
    flush()
    if len(types) != 2:
        raise ValueError("expected an unsigned and a signed value")
    if sum(t[1] if t[0] == LITERAL else 1 for t in tokens) >= capacity:
        raise ValueError("output cannot fit including NUL")
    return section(capacity, tokens)


def lower(body, bindings, delta, expression, instructions):
    """Return section and lexical peak. Other bodies use the normal compiler."""
    match body:
        case ListNode((Symbol("display.text"), Literal(str(value)))):
            instructions.append(("NATIVE", CONSTANT))
            return section(0, [literal(value)]), 0
        case ListNode((Symbol("let"), ListNode((ListNode((Symbol(name), ListNode((
                Symbol("make-string-buffer"), Literal(size))))),)), ListNode((
                Symbol("if"), ListNode((Symbol("format"), Symbol(target), Literal(str(fmt)), a, b)),
                ListNode((Symbol("display.text"), Symbol(source))), Literal(fallback))))):
            if (name in bindings or name == delta or name != target or name != source or
                    type(size) is not int or not 1 <= size <= CAPACITY or
                    type(fallback) is not int or fallback != 0):
                raise ValueError("invalid buffer binding, capacity or fallback")
            plan = format_plan(fmt, size)
            match a, b:
                case (Symbol(arg), ListNode((Symbol("sensor-sample-temperature"), Symbol(src)))) \
                        if arg == delta and bindings.get(src) == (0, "sample"):
                    pass
                case (ListNode((Symbol("sensor-sample-id"), Symbol(src))),
                      ListNode((Symbol("sensor-sample-temperature"), Symbol(owner)))) \
                        if src == owner and bindings.get(src) == (0, "sample"):
                    pass
                case _:
                    raise ValueError("expected u32 input or sensor ID, then source temperature")
            instructions.append(("ENTER", BUFFER_PLAN))
            expression(a, bindings)
            expression(b, bindings)
            instructions.extend([("NATIVE", FORMAT), ("JZ", "truncated"), ("NATIVE", DISPLAY),
                                 ("JMP", "done"), ("truncated:", None), ("PUSH u32", 0),
                                 ("done:", None), ("LEAVE", None)])
            return plan, 1
    return b"\0", 0
