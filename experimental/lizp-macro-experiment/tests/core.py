"""Shared restricted-core validator and host-only evaluator."""

from dataclasses import dataclass, field
import json
import operator
import re


class InvalidCore(ValueError):
    pass


@dataclass(frozen=True)
class Fresh:
    index: int


SYMBOL = re.compile(r":?[A-Za-z_&$+*/<>=!?-][A-Za-z0-9_.$+*/<>=!?&-]*\Z")
ARITHMETIC = {"+": operator.add, "-": operator.sub, "*": operator.mul,
              "=": operator.eq, ">": operator.gt, "<": operator.lt}
TREE_CALLS = ("path-clear", "move-forward", "avoid-obstacle")
EVENT_FIELDS = {"sensor-chan": {"temperature": int}}
ARITIES = {**dict.fromkeys(ARITHMETIC, 2),
           **dict.fromkeys((*TREE_CALLS, "sensor.start", "sensor.stop"), 0),
           "record": 1, "probe": 1, "sampling.set-period": 1, "zbus.publish": 3}


def require(test, message):
    if not test:
        raise InvalidCore(message)


def decode(text):
    seen = set()

    def node(value):
        if type(value) in (bool, int):
            return value
        if isinstance(value, str) and SYMBOL.fullmatch(value) and value == value.lower():
            require(value not in ("t", "nil"), "Boolean encoded as symbol")
            return value
        if isinstance(value, list):
            return [node(child) for child in value]
        if isinstance(value, dict) and value.keys() == {"fresh"}:
            i = value["fresh"]
            require(type(i) is int and (i in seen or i == len(seen)),
                    "noncanonical fresh identifier")
            seen.add(i)
            return Fresh(i)
        raise InvalidCore("invalid wire node")

    forms = node(json.loads(text))
    require(isinstance(forms, list), "wire root must be a program list")
    return forms


def user_name(value):
    return isinstance(value, str) and not value.startswith((":", "&"))


def binding(value):
    return user_name(value) or isinstance(value, Fresh)


def u32(value):
    return type(value) is int and 0 <= value < 2**32


def validate(forms):
    """Check form shape, lexical scope, known native calls, and selected signatures."""
    def expression(node, scope, events):
        if type(node) in (bool, int):
            return
        if isinstance(node, str) and node.startswith(":"):
            return
        if not isinstance(node, list):
            if node in scope:
                return
            if isinstance(node, str):
                root, _, field = node.partition(".")
                if root in events and field in events[root]:
                    return
            raise InvalidCore(f"unbound reference: {node}")

        require(node and isinstance(node[0], str), "expected a core expression head")
        op, *args = node
        if op == "quote":
            require(len(args) == 1, "invalid quote")
            return
        if op == "let":
            require(args and isinstance(args[0], list), "invalid let bindings")
            names = set()
            for pair in args[0]:
                require(isinstance(pair, list) and len(pair) == 2 and binding(pair[0]),
                        "invalid let binding")
                name, value = pair
                require(name not in names, "duplicate let binding")
                names.add(name)
                expression(value, scope, events)
            visible_events = {key: fields for key, fields in events.items() if key not in names}
            for body in args[1:]:
                expression(body, scope | names, visible_events)
            return
        if op == "setf":
            require(len(args) == 2 and binding(args[0]) and args[0] in scope, "invalid setf")
            expression(args[1], scope, events)
            return
        if op == "if":
            require(len(args) == 3, "invalid if")
        elif op != "progn":
            require(op in ARITIES, f"unsupported core form: {op}")
            require(len(args) == ARITIES[op], f"invalid arity: {op}")
        if op == "zbus.publish":
            require(args[:2] == ["fan-chan", ":enabled"], "unknown publication signature")
            args = args[2:]
        for arg in args:
            expression(arg, scope, events)

    behaviors = set()
    for form in forms:
        if not isinstance(form, list) or not form or form[0] != "behavior":
            expression(form, set(), {})
            continue
        require(len(form) >= 2 and user_name(form[1]), "invalid behavior name")
        require(form[1] not in behaviors, "duplicate behavior name")
        behaviors.add(form[1])
        state, entries = set(), set()
        for declaration in form[2:]:
            require(isinstance(declaration, list) and declaration, "invalid declaration")
            if declaration[0] == "defvar":
                require(len(declaration) == 4 and binding(declaration[1])
                        and declaration[2] == "u32" and u32(declaration[3]),
                        "invalid u32 declaration")
                require(declaration[1] not in state, "duplicate state name")
                state.add(declaration[1])
            else:
                require(declaration[0] == "on" and len(declaration) >= 3
                        and user_name(declaration[1]) and isinstance(declaration[2], list)
                        and len(declaration[2]) == 1 and user_name(declaration[2][0]),
                        "invalid entry declaration")
                require(declaration[1] not in entries, "duplicate entry source")
                entries.add(declaration[1])
        for declaration in form[2:]:
            if declaration[0] == "on":
                _, source, (event,), *body = declaration
                for expr in body:
                    expression(expr, state | {event}, {event: EVENT_FIELDS.get(source, {})})


@dataclass
class Cell:
    value: object
    persistent: bool = False

    def set(self, value):
        require(not self.persistent or u32(value), "persistent write is not u32")
        self.value = value
        return value


@dataclass
class Behavior:
    state: dict = field(default_factory=dict)
    entries: dict = field(default_factory=dict)


class Host:
    def __init__(self, answers=None):
        self.answers = {} if answers is None else answers
        self.trace = []
        self.probes = []
        self.tree_calls = []
        self.publications = []
        self.configuration = []
        self.behaviors = {}

    def sequence(self, forms, env):
        result = False
        for form in forms:
            result = self.evaluate(form, env)
        return result

    def evaluate(self, value, env):
        if not isinstance(value, list):
            if not binding(value):
                return value
            if value in env:
                return env[value].value
            binder, _, member = value.partition(".")
            return env[binder].value[member]

        op, *args = value
        if op == "quote":
            return args[0]
        if op == "if":
            condition, yes, no = args
            return self.evaluate(no if self.evaluate(condition, env) is False else yes, env)
        if op == "progn":
            return self.sequence(args, env)
        if op == "let":
            bindings, *body = args
            additions = {name: Cell(self.evaluate(expr, env)) for name, expr in bindings}
            return self.sequence(body, env | additions)
        if op == "setf":
            return env[args[0]].set(self.evaluate(args[1], env))
        if op == "zbus.publish":
            channel, field, expr = args
            enabled = self.evaluate(expr, env)
            require(type(enabled) is bool, "publication value is not Boolean")
            self.publications.append((channel, field, enabled))
            return False

        values = [self.evaluate(arg, env) for arg in args]
        if op in ARITHMETIC:
            require(all(type(x) is int for x in values), f"{op} expects integers")
            return ARITHMETIC[op](*values)
        if op == "record":
            self.trace.append(values[0])
            return values[0]
        if op == "probe":
            self.probes.append(values[0])
            return values[0]
        if op in TREE_CALLS:
            self.tree_calls.append(op)
            return self.answers[op]
        if op == "sampling.set-period":
            require(u32(values[0]), "sample period is not u32")
            self.configuration.append((op, values[0]))
            return False
        self.trace.append(op)  # sensor.start / sensor.stop
        return False

    def run(self, forms):
        validate(forms)
        values = []
        for form in forms:
            if isinstance(form, list) and form[0] == "behavior":
                _, name, *declarations = form
                instance = self.behaviors[name] = Behavior()
                for declaration in declarations:
                    if declaration[0] == "defvar":
                        _, state, _, initial = declaration
                        instance.state[state] = Cell(initial, persistent=True)
                    else:
                        _, source, (event,), *body = declaration
                        instance.entries[source] = (event, body)
            else:
                values.append(self.evaluate(form, {}))
        return values


class MockZbus:
    def __init__(self, host):
        self.host = host
        self.bindings = {}

    def bind(self, channel, instance, source):
        require(source in instance.entries, "unknown entry to bind")
        self.bindings[channel] = (instance, source)

    def dispatch(self, channel, event):
        if channel not in self.bindings:
            return False
        instance, source = self.bindings[channel]
        fields = EVENT_FIELDS.get(source, {})
        require(event.keys() == fields.keys()
                and all(type(event[key]) is kind for key, kind in fields.items()),
                "event violates modeled schema")
        binder, body = instance.entries[source]
        return self.host.sequence(body, instance.state | {binder: Cell(event)})
