"""Host built-ins and the expression-position expansion walk."""

from syntax import Diagnostic

DOTIMES_LIMIT = 16
EXPANSION_BUDGET = 128
DECLARATIONS = {"quote", "let", "behavior", "defvar", "on", "setf"}
CORE_HEADS = DECLARATIONS | {"defmacro", "if", "progn"}


def name(node):
    return isinstance(node, str) and not node.startswith((":", "&"))


def head(node):
    if isinstance(node, list) and node and isinstance(node[0], str):
        return node[0]
    return None


def progn(body):
    return ["progn", *body]


def when(args):
    if not args:
        raise Diagnostic("when-arity: missing test")
    test, *body = args
    return ["if", test, progn(body), False]


def dotimes(args):
    if (not args or not isinstance(args[0], list) or len(args[0]) != 2
            or not name(args[0][0])):
        raise Diagnostic("dotimes-binding: expected (index bound)")
    (index, count), *body = args
    if type(count) is not int or not 0 <= count <= DOTIMES_LIMIT:
        raise Diagnostic("dotimes-bound: expected integer literal in 0..16")
    return progn([["let", [[index, i]], *body] for i in range(count)] + [False])


def machine(args):
    if len(args) < 3 or not name(args[0]):
        raise Diagnostic("machine-shape: expected name, initial state, and states")
    behavior, initial, *rows = args
    states = {}
    for row in rows:
        if (not isinstance(row, list) or not row
                or not isinstance(row[0], str) or not row[0].startswith(":")
                or row[0] in states):
            raise Diagnostic("machine-state: expected distinct keyword states")
        states[row[0]] = len(states)
    if not isinstance(initial, str) or initial not in states:
        raise Diagnostic("machine-initial: unknown initial state")
    events = {}
    for state, *transitions in rows:
        for transition in transitions:
            if (not isinstance(transition, list) or len(transition) < 2
                    or not name(transition[0])):
                raise Diagnostic("machine-shape: expected (event destination actions...)")
            event, destination, *actions = transition
            if not isinstance(destination, str) or destination not in states:
                raise Diagnostic("machine-destination: unknown destination")
            cases = events.setdefault(event, {})
            if state in cases:
                raise Diagnostic("machine-duplicate: duplicate state/event transition")
            cases[state] = progn([*actions, ["setf", "state", states[destination]]])
    entries = []
    for event, cases in events.items():
        tail = False
        for state, actions in reversed(list(cases.items())):
            tail = ["if", ["=", "state", states[state]], actions, tail]
        entries.append(["on", event, ["ev"], tail])
    return ["behavior", behavior, ["defvar", "state", "u32", states[initial]], *entries]


def bt(args):
    if len(args) != 1:
        raise Diagnostic("bt-node: expected one root")

    def lower(node):
        op = head(node)
        if op in ("condition", "action") and len(node) == 2:
            return ["if", node[1], True, False]
        if op in ("sequence", "selector"):
            result = op == "sequence"
            for child in reversed(node[1:]):
                test = lower(child)
                result = (["if", test, result, False] if op == "sequence"
                          else ["if", test, True, result])
            return result
        raise Diagnostic("bt-node: malformed Boolean tree node")

    return lower(args[0])


def expand(forms, define):
    macros = {"when": when, "dotimes": dotimes, "machine": machine, "bt": bt}
    budget = EXPANSION_BUDGET

    def walk(node):
        nonlocal budget
        op = head(node)
        while op in macros:
            if budget == 0:
                raise Diagnostic("expansion-budget: more than 128 rewrites")
            budget -= 1
            node = macros[op](node[1:])
            op = head(node)
        if not isinstance(node, list) or not node:
            return node
        if op == "quote":
            return node
        if op == "defmacro":
            raise Diagnostic("macro-definition: expected top-level declaration")
        if op == "let":
            if (len(node) < 2 or not isinstance(node[1], list)
                    or any(not isinstance(pair, list) or len(pair) != 2
                           for pair in node[1])):
                raise Diagnostic("binding-shape: expected (name expression) pairs")
            return [op, [[key, walk(value)] for key, value in node[1]], *map(walk, node[2:])]
        fixed = {"behavior": 2, "on": 3, "defvar": 3, "setf": 2}.get(op, 1)
        return [*node[:fixed], *map(walk, node[fixed:])]

    output = []
    for form in forms:
        if head(form) == "defmacro":
            if define is None:
                raise Diagnostic("macro-tier: defmacro requires templates or programmable")
            key, function = define(form)
            if key in macros or key in CORE_HEADS:
                raise Diagnostic("macro-definition: duplicate or reserved name")
            macros[key] = function
        else:
            output.append(walk(form))
    return output
