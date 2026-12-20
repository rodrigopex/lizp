"""Bounded feature set for evaluating source-defined programmable macros."""

from operator import add, eq, gt, lt, sub

from builtins_tier import head, name
from syntax import Diagnostic
from templates import quotation, signature


class Fresh:
    """Compare by object identity, never by spelling."""


def normalize_fresh(forms):
    names = {}

    def encode(node):
        if isinstance(node, Fresh):
            return {"fresh": names.setdefault(node, len(names))}
        if isinstance(node, list):
            return [encode(child) for child in node]
        return node

    return encode(forms)


def as_list(value):
    if value is False:
        return []
    if isinstance(value, list):
        return value
    raise Diagnostic("macro-eval: expected a list")


def arithmetic(operation):
    def apply(x, y):
        if type(x) is not int or type(y) is not int:
            raise Diagnostic("macro-eval: expected integers")
        return operation(x, y)
    return apply


PRIMITIVES = {key: arithmetic(op) for key, op in
              {"+": add, "-": sub, "=": eq, ">": gt, "<": lt}.items()}
PRIMITIVES.update({
    "list": lambda *args: list(args),
    "cons": lambda first, rest: [first, *as_list(rest)],
    "car": lambda value: next(iter(as_list(value)), False),
    "cdr": lambda value: as_list(value)[1:],
    "null": lambda value: not as_list(value),
    "gensym": Fresh,
})


def local_names(items):
    if (not isinstance(items, list) or not all(map(name, items))
            or len(set(items)) != len(items)):
        raise Diagnostic("macro-eval: expected distinct local names")


def local_rows(rows, width):
    if not isinstance(rows, list) or any(not isinstance(row, list) or len(row) != width
                                         for row in rows):
        raise Diagnostic("macro-eval: invalid local declaration")
    local_names([row[0] for row in rows])
    return rows


def evaluate(node, env, functions):
    def run(expr):
        return evaluate(expr, env, functions)

    if isinstance(node, str) and not node.startswith(":"):
        if node not in env:
            raise Diagnostic("macro-eval: unbound variable")
        return env[node]
    if not isinstance(node, list):
        return node
    if not node:
        return []
    op = head(node)
    if op == "if" and len(node) == 4:
        test = run(node[1])
        return run(node[3] if test is False or test == [] else node[2])
    if op == "quote" and len(node) == 2:
        return node[1]
    if op == "quasiquote" and len(node) == 2:
        def substitute(operand, splice):
            value = run(operand)
            if splice and value is False:
                return []
            if splice and not isinstance(value, list):
                raise Diagnostic("splice-value: expected a list")
            return value
        return quotation(node[1], substitute)
    if op == "let" and len(node) == 3:
        additions = {key: run(value) for key, value in local_rows(node[1], 2)}
        return evaluate(node[2], env | additions, functions)
    if op == "labels" and len(node) == 3:
        local = functions.copy()

        def closure(params, body):
            def call(*args):
                if len(params) != len(args):
                    raise Diagnostic("macro-eval: local call arity")
                return evaluate(body, env | dict(zip(params, args)), local)
            return call

        for key, params, body in local_rows(node[1], 3):
            local_names(params)
            local[key] = closure(params, body)
        return evaluate(node[2], env, local)
    function = functions.get(op)
    if function is None:
        raise Diagnostic("macro-eval: unsupported operator")
    try:
        return function(*map(run, node[1:]))
    except TypeError as exc:
        raise Diagnostic("macro-eval: invalid arguments") from exc


def programmable(form):
    key, _, body, bind = signature(form)

    def invoke(args):
        try:
            return evaluate(body, bind(args), PRIMITIVES)
        except (ValueError, RecursionError) as exc:
            if isinstance(exc, Diagnostic):
                raise
            raise Diagnostic("macro-eval: invalid form or recursion limit") from exc

    return key, invoke
