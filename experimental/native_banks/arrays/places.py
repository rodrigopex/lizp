"""Lower a small, closed array fixture language to existing scalar Lizp."""
from dataclasses import dataclass
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from frontends.lizp.reader import Diagnostic, Limits, ListNode, Literal, Symbol, read


@dataclass(frozen=True)
class Place:
    index: str
    getter: str
    setter: str | None

    def load(self):
        return f"({self.getter} {self.index})"

    def store(self, value, span):
        if self.setter is None:
            raise Diagnostic("read-only place", span)
        # The adapter returns the stored value; never re-evaluate the place.
        return f"({self.setter} {self.index} {value})"


def parts(node):
    if not isinstance(node, ListNode):
        raise Diagnostic("expected list", node.span)
    return node.items


def name(node):
    if not isinstance(node, Symbol):
        raise Diagnostic("expected symbol", node.span)
    return node.name


def vector_contract(node):
    match parts(node):
        case (Symbol("defextern"), Symbol(vector), declaration):
            match parts(declaration):
                case (Symbol("variable"), shape):
                    match parts(shape):
                        case (Symbol("array"), Symbol(element), ListNode((Literal(n),))):
                            if type(n) is int and 0 < n <= 65535:
                                return vector, (element, n)
    raise Diagnostic("expected a fixed nonempty vector", node.span)


class Lower:
    def __init__(self, vectors):
        self.vectors = vectors
        self.serial = 0
        self.remaining = Limits().ast_nodes

    def vector(self, node):
        if name(node) not in self.vectors:
            raise Diagnostic("unknown vector", node.span)
        return self.vectors[node.name]

    def element(self, node, env):
        match parts(node):
            case (Symbol("aref"), vector, index):
                element, length = self.vector(vector)
                value = self.expr(index, env)
                if value.lstrip("-").isdecimal() and not 0 <= int(value) < length:
                    raise Diagnostic("index outside vector", index.span)
                return element, value
        raise Diagnostic("expected (aref vector index)", node.span)

    def place(self, node, env):
        if isinstance(node, Symbol) and isinstance(env.get(node.name), Place):
            return env[node.name]
        element, index = self.element(node, env)
        if element != "u8":
            raise Diagnostic("whole C object is not a scalar place", node.span)
        return Place(index, "samples.read", "samples.write")

    def expr(self, node, env):
        self.remaining -= 1
        if self.remaining < 0:
            raise Diagnostic("fixture expansion limit exceeded", node.span)
        if isinstance(node, Literal) and type(node.value) is int:
            return str(node.value)
        if isinstance(node, Symbol):
            value = env.get(node.name)
            if value is None:
                raise Diagnostic("unbound name", node.span)
            return value.load() if isinstance(value, Place) else value

        def emit(child):
            return self.expr(child, env)

        def sequence(body, scope):
            return " ".join(self.expr(item, scope) for item in body)

        match parts(node):
            case (Symbol("aref"), *_):
                return self.place(node, env).load()
            case (Symbol("setf"), *pairs) if pairs and len(pairs) % 2 == 0:
                stores = []
                for target, value in zip(pairs[::2], pairs[1::2]):
                    place = self.place(target, env)
                    stores.append(place.store(emit(value), target.span))
                return stores[0] if len(stores) == 1 else f"(progn {' '.join(stores)})"
            case (Symbol("length" | "array-total-size"), vector):
                return str(self.vector(vector)[1])
            case (Symbol("array-dimension"), vector, Literal(axis)) if type(axis) is int and axis == 0:
                return str(self.vector(vector)[1])
            case (Symbol("array-rank"), vector):
                self.vector(vector)
                return "1"
            case (Symbol("array-in-bounds-p"), vector, index):
                length = self.vector(vector)[1]
                if isinstance(index, Literal) and type(index.value) is int:
                    return "t" if 0 <= index.value < length else "nil"
                return f"(< {emit(index)} (u32 {length}))"
            case (Symbol("dotimes"), ListNode((Symbol(var), bound)), *body) if body:
                count = emit(bound)
                if not count.isdecimal() or int(count) > Limits().dotimes:
                    raise Diagnostic("dotimes needs a small static bound", bound.span)
                # Substitute bounded indices as literals before scalar typing.
                # Ordinary lizpc dotimes binds an i32, but our array indices are u32.
                rows = (sequence(body, {**env, var: str(i)}) for i in range(int(count)))
                return f"(progn {' '.join(rows)} nil)"
            case (Symbol("with-slots"), bindings, obj, *body) if body:
                element, index = self.element(obj, env)
                if element != "channel":
                    raise Diagnostic("expected a channel element", obj.span)
                self.serial += 1
                local = f"selected-{self.serial}"
                slots = {
                    "duty": Place(local, "channel.read-duty", "channel.write-duty"),
                    "limit": Place(local, "channel.read-limit", None),
                }
                aliases = {}
                for binding in parts(bindings):
                    if isinstance(binding, Symbol):
                        alias = field = name(binding)
                    elif len(parts(binding)) == 2:
                        alias, field = map(name, binding.items)
                    else:
                        raise Diagnostic("expected (alias field)", binding.span)
                    if field not in slots or alias in aliases:
                        raise Diagnostic("unknown slot or duplicate alias", binding.span)
                    aliases[alias] = slots[field]
                return (f"(let (({local} (channel.check {index}))) "
                        f"{sequence(body, {**env, **aliases})})")
            case (Symbol("+"), left, right):
                a, b = emit(left), emit(right)
                if a.isdecimal() and b.isdecimal() and int(a) + int(b) <= 0xffffffff:
                    return str(int(a) + int(b))
                return f"(+ {a} {b})"
            case (Symbol(op), *args) if op in ("if", "probe.index", "probe.value"):
                return f"({op} {sequence(args, env)})"
        raise Diagnostic("unsupported array fixture form", node.span)


def workload():
    path = HERE / "workload.lizp"
    forms = read(path.read_text(), str(path), allow_strings=False)
    vectors = dict(vector_contract(f) for f in forms[:2])
    if {key: kind for key, (kind, _) in vectors.items()} != {"samples": "u8", "channels": "channel"}:
        raise ValueError("fixture requires samples and channels")
    programs = {}
    for form in forms[2:]:
        head, symbol, *body = parts(form)
        if name(head) != "behavior" or not name(symbol).isalpha() or symbol.name in programs:
            raise Diagnostic("invalid fixture behavior", form.span)
        lower = Lower(vectors)
        programs[symbol.name] = " ".join(lower.expr(n, {"input": "input"}) for n in body)
    return vectors, programs
