"""Definition signatures, template validation, and quasiquotation."""

from builtins_tier import head, name
from syntax import Diagnostic

MACRO_PREFIXES = {"`": "quasiquote", ",": "unquote", ",@": "splice"}


def signature(form):
    if len(form) != 4 or not name(form[1]) or not isinstance(form[2], list):
        raise Diagnostic("macro-definition: expected (defmacro name (params...) body)")
    _, key, params, body = form
    required = params
    rest = None
    if "&body" in params:
        marker = params.index("&body")
        if marker != len(params) - 2:
            raise Diagnostic("macro-definition: &body must precede the final parameter")
        required, rest = params[:marker], params[-1]
    all_params = params if rest is None else [*required, rest]
    if not all(map(name, all_params)) or len(set(all_params)) != len(all_params):
        raise Diagnostic("macro-definition: expected distinct parameter names")

    def bind(args):
        if len(args) < len(required) or (rest is None and len(args) != len(required)):
            raise Diagnostic(f"macro-arity: {key}")
        bindings = dict(zip(required, args))
        if rest is not None:
            bindings[rest] = args[len(required):]
        return bindings

    return key, set(all_params), body, bind


def quotation(node, visit, *, position=False):
    """Call visit for an unquote operand; return a splice only to a list parent."""
    op = head(node)
    if op == "quasiquote":
        raise Diagnostic("nested-quasiquote: not supported")
    if op in ("unquote", "splice"):
        if len(node) != 2 or (op == "splice" and not position):
            raise Diagnostic("splice-position: invalid quasiquote escape position")
        return visit(node[1], op == "splice")
    if isinstance(node, list):
        result = []
        for child in node:
            value = quotation(child, visit, position=True)
            if head(child) == "splice":
                result.extend(value)
            else:
                result.append(value)
        return result
    return node


def template(form):
    key, params, body, bind = signature(form)
    if head(body) != "quasiquote" or len(body) != 2:
        raise Diagnostic("computed-template: expected one quasiquoted template")

    def check(operand, splice):
        if not name(operand):
            raise Diagnostic("computed-template: unquotes must name parameters")
        if operand not in params:
            raise Diagnostic("template-unbound: unknown parameter")
        return [] if splice else None

    quotation(body[1], check)

    def invoke(args):
        bindings = bind(args)

        def substitute(operand, splice):
            value = bindings[operand]
            if splice and not isinstance(value, list):
                raise Diagnostic("splice-value: expected a list")
            return value

        return quotation(body[1], substitute)

    return key, invoke
