"""Source-ordered macro expansion for static syntax, without behavior rewrites."""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import islice

from .macros import Expander, _NodeAllowance, head, sym
from .reader import Diagnostic, Limits, ListNode, Span, merge_traces, node_height, node_size, read
from .scalar import LIMIT_VALUES
from .static_diagnostics import location
from .static_prelude import BOOTSTRAP_LIMITS, CORE_EXPORTS, PRELUDE_EXPORTS, PreludeOptions, read_prelude
from .static_syntax import STATIC_OPERATORS, Site, _Syntax, keyword, map_operands


_RESERVED = STATIC_OPERATORS | LIMIT_VALUES.keys() | {
    "feat", "string", "bool", "defstruct", "unquote", "splice",
    "vm", "vm-trait", "native", "defnative", "interface", "entry-abi",
    "labels", "list", "cons", "car", "cdr", "null", "gensym",
}

STATIC_LIMITS = Limits(evaluator_work=64_000, value_nodes=64_000)


@dataclass
class _MacroBudget:
    rewrites: int
    work: int
    values: int

    @classmethod
    def local(cls, limits: Limits, written_nodes: int):
        # Keep the base guardrail for small calls. Grant the same per-node
        # headroom as the aggregate budget to larger original calls.
        return cls.aggregate(limits, max(0, written_nodes - _LOCAL_BASE_NODES))

    @classmethod
    def aggregate(cls, limits: Limits, written_nodes: int):
        return cls(
            min(_AGGREGATE_CAPS.rewrites, limits.rewrites + written_nodes),
            min(_AGGREGATE_CAPS.work, limits.evaluator_work + 32 * written_nodes),
            min(_AGGREGATE_CAPS.values, limits.value_nodes + 32 * written_nodes),
        )


_AGGREGATE_CAPS = _MacroBudget(32_000, 2_000_000, 2_000_000)
_LOCAL_BASE_NODES = 256
_RESOURCE_NAMES = {"rewrites": "rewrite", "work": "work", "values": "value size"}
_DISTRIBUTED_MACROS = CORE_EXPORTS | PRELUDE_EXPORTS


def _load_prelude(options: PreludeOptions):
    source = read_prelude(options.enabled)
    if options.revision is not None and source.revision != options.revision:
        raise Diagnostic("static prelude revision mismatch; regenerate the build record")
    exports = _DISTRIBUTED_MACROS if options.enabled else CORE_EXPORTS
    bootstrap = Expander("programmable", BOOTSTRAP_LIMITS, reserved=_RESERVED - exports,
                         allow_qualified_macros=False, static_syntax=True)
    remaining = BOOTSTRAP_LIMITS.ast_nodes
    for path, text in source.sources():
        for form in read(text, str(path), replace(BOOTSTRAP_LIMITS, ast_nodes=remaining)):
            remaining -= node_size(form)
            op = head(form)
            if op == "defun":
                bootstrap._define_helper(form, prelude_exports=_DISTRIBUTED_MACROS)
            elif op == "defstruct":
                bootstrap._define_structure(form)
            elif (op == "defmacro" and len(form.items) >= 2 and sym(form.items[1])
                  and form.items[1].name in exports):
                bootstrap._define(form, related_duplicate=True)
            else:
                raise Diagnostic("static prelude accepts only a literal exported macro, defun or defstruct",
                                 form.span)
    if missing := exports - bootstrap.macros.keys():
        name = min(missing)
        raise Diagnostic(f"static prelude is missing its {name} definition",
                         Span(str(source.contents[-1][0]), 0, 0, 1, 1))
    return bootstrap.macros, frozenset(str(path) for path, _ in source.contents)


def _mark_output(result: _Syntax, call: ListNode, trace: tuple[Span, ...], merge_trace, *,
                 core_syntax: bool = False) -> _Syntax:
    """Retain argument locations; mark newly emitted nodes for use-site diagnostics."""
    arguments = set()
    pending = list(islice(call.items, 1, None))
    while pending:
        node = pending.pop()
        if id(node) not in arguments:
            arguments.add(id(node))
            if isinstance(node, ListNode):
                pending.extend(node.items)

    mapped = []
    traces = {id(trace): trace}
    pending = [(result, False)]
    while pending:
        node, ready = pending.pop()
        if isinstance(node, ListNode) and not ready:
            pending.append((node, True))
            pending.extend((child, False) for child in reversed(node.items))
            continue
        # Many placements share the same lineage. Merge once per lineage,
        # not once per placement (a generated definition can carry an older
        # root's trace into this expansion).
        span = node.span
        key = id(span.trace)
        if key not in traces:
            traces[key] = merge_trace(trace, span.trace, span)
        origin = span.call_origin if id(node) in arguments else call.span.call_origin or call.span
        # Each placement gets its own span object even when all physical
        # coordinates and trace frames match (e.g. two uses of an argument).
        span = replace(span, trace=traces[key], call_origin=origin)
        if isinstance(node, ListNode):
            count = len(node.items)
            children = tuple(mapped[-count:]) if count else ()
            if count:
                del mapped[-count:]
            # Placement is distinct even if two children share an evaluator
            # value. Fresh identifiers still share their binding identity.
            mapped.append(ListNode(children, span))
        else:
            mapped.append(replace(node, span=span))
    output = mapped[0]
    if core_syntax and isinstance(output, ListNode) and output.items and sym(output.items[0]):
        # Transparent language syntax keeps the written declaration and
        # keyword locations even though semantic validation sees a primitive.
        written = call.items[0]
        head = replace(output.items[0], span=replace(written.span, trace=trace), spelling=written.name)
        return ListNode((head, *islice(output.items, 1, None)), replace(call.span, trace=trace))
    return output


def at_macro_use(error: Diagnostic, *, preserve_trace: bool = False) -> Diagnostic:
    """Report generated-syntax errors at the invocation, with the original span."""
    span = error.span
    if span is None or span.call_origin is None:
        return error
    origin = replace(span.call_origin, kconfig=span.kconfig,
                     trace=error.trace if preserve_trace else span.call_origin.trace)
    return Diagnostic(error.message, origin, error.trace, code=error.code,
                      related=((span, "Generated syntax"), *error.related))


class _StaticExpansion(Expander):
    def __init__(self, tier: str, limits: Limits, written_nodes: int, prelude: PreludeOptions):
        super().__init__(tier, limits, reserved=_RESERVED | _DISTRIBUTED_MACROS,
                         allow_qualified_macros=False, static_syntax=True)
        self.macros, self.prelude_sources = _load_prelude(prelude)
        self.output = _NodeAllowance(limits.ast_nodes)
        self.aggregate = _MacroBudget.aggregate(limits, written_nodes)
        self.local = None
        self.root_span = None

    def _charge(self, resource: str, count: int, span: Span) -> None:
        for scope, budget in (("local", self.local), ("aggregate", self.aggregate)):
            if budget is not None and count > getattr(budget, resource):
                origin = self.root_span or span.call_origin or span
                related = ((span, "Limit reached here"),) if span != origin else ()
                detail = f" (at {location(span)})" if related else ""
                raise Diagnostic(f"static macro {scope} {_RESOURCE_NAMES[resource]} limit exceeded{detail}",
                                 origin, code="expansion-budget", related=related)
        if self.local is not None:
            setattr(self.local, resource, getattr(self.local, resource) - count)
        setattr(self.aggregate, resource, getattr(self.aggregate, resource) - count)

    def _reserve_work(self, count, span):
        self._charge("work", count, span)

    def _reserve_values(self, count, span):
        self._charge("values", count, span)

    def _merge_trace(self, enclosing, attached, span):
        if enclosing is attached or not attached:
            return enclosing
        self._reserve_work(min(len(enclosing), len(attached)), span)

        def reserve_join(count):
            self._reserve_work(count, span)
            self._reserve_values(count, span)

        return merge_traces(enclosing, attached, before_join=reserve_join)

    def _fresh_insertion_span(self, span, value_span):
        trace = self._merge_trace(self.trace, value_span.trace, span)
        return replace(span, trace=self._merge_trace(trace, span.trace, span))

    def walk(self, node: _Syntax, site: Site, depth: int) -> _Syntax | None:
        previous = self.trace
        outermost = self.local is None and head(node) in self.macros
        if outermost:
            self.local = _MacroBudget.local(self.limits, node_size(node))
            self.root_span = node.span
        try:
            return self._static_walk(node, site, depth)
        except Diagnostic as error:
            traced = error.in_expansion(self.trace)
            if traced is error:
                raise
            raise traced from error
        finally:
            self.trace = previous
            if outermost:
                self.local = self.root_span = None

    def _static_walk(self, node: _Syntax, site: Site, depth: int) -> _Syntax | None:
        op = head(node)
        rewritten = False
        while op in self.macros:
            self._charge("rewrites", 1, node.span)
            prior_trace = self._merge_trace(self.trace, node.span.trace, node.span)
            core_syntax = op in CORE_EXPORTS
            # The two new frames are fixed metadata per dispatch. Copying
            # an existing trace is additional work and storage.
            self._reserve_work(len(prior_trace), node.span)
            self._reserve_values(len(prior_trace), node.span)
            self.trace = prior_trace if core_syntax else (*prior_trace, node.span, self.macros[op].span)
            try:
                # A rewrite can be discarded. Bound its individual tree
                # independently of how much final output has been retained.
                result = self._invoke(op, node.items, node.span,
                                      _NodeAllowance(self.limits.ast_nodes), attribute=False)
            except Diagnostic as error:
                if op not in _DISTRIBUTED_MACROS or error.code == "expansion-budget":
                    raise
                if (error.code == "macro-error" and error.span is not None
                        and error.span.source not in self.prelude_sources):
                    # A located error on application syntax keeps that precise
                    # span. Evaluator-created values can instead point into the
                    # prelude, e.g. a rest list or the result of cdr.
                    raise
                # Evaluator errors in distributed code must be visible on the
                # application invocation, with the actual failing syntax related.
                origin = node.span.call_origin or node.span
                if core_syntax:
                    raise Diagnostic(error.message, origin, error.trace, code=error.code,
                                     related=error.related) from error
                related = ((error.span, "Prelude expansion failed here"),) if error.span else ()
                raise Diagnostic(error.message, origin, error.trace, code=error.code,
                                 related=(*related, *error.related)) from error
            if depth + node_height(result) - 1 > self.max_depth:
                raise Diagnostic("expansion depth limit exceeded", node.span)
            size = node_size(result)
            if size > self.limits.ast_nodes:
                raise Diagnostic("AST node limit exceeded", node.span)
            # The provenance pass visits arguments and allocates one new
            # syntax/span placement per result node, even for shared payloads.
            self._reserve_work(node_size(node) - 2 + size, node.span)
            self._reserve_values(size, node.span)
            if core_syntax and isinstance(result, ListNode):
                self._reserve_work(len(result.items), node.span)
                self._reserve_values(len(result.items) + 2, node.span)
            node = _mark_output(result, node, self.trace, self._merge_trace, core_syntax=core_syntax)
            op = head(node)
            rewritten = True

        if op in ("defmacro", "defun", "defstruct"):
            if site is not Site.TOP:
                kind = {"defmacro": "macro", "defun": "helper", "defstruct": "structure"}[op]
                raise Diagnostic(f"{kind}-definition: expected top-level declaration", node.items[0].span)
            if op == "defmacro":
                if self.tier == "builtins":
                    raise Diagnostic("macro-tier: defmacro requires templates or programmable", node.items[0].span)
                self._define(node, related_duplicate=True)
            else:
                if self.tier != "programmable":
                    raise Diagnostic(f"macro-tier: {op} requires programmable", node.items[0].span)
                if op == "defun":
                    self._define_helper(node)
                else:
                    self._define_structure(node)
            return None

        if rewritten and site in (Site.SCHEMA, Site.NODE) and keyword(node):
            raise Diagnostic("a macro in a declaration body cannot supply a header option", node.span)

        if op == "progn" and site is Site.TOP:
            # Keep the group, including empty groups. The backend accounts
            # for its original depth, head and work before splicing it.
            self.output.take(2, node.span)
            children = [node.items[0]]
            changed = False
            for child in islice(node.items, 1, None):
                expanded = self.walk(child, site, depth + 1)
                changed |= expanded is not child
                if expanded is not None:
                    children.append(expanded)
            return ListNode(tuple(children), node.span) if changed else node

        if op not in STATIC_OPERATORS:
            self.output.take(node_size(node), node.span)
            return node

        def visit(child: _Syntax, child_site: Site, levels: int) -> _Syntax:
            expanded = self.walk(child, child_site, depth + levels)
            assert expanded is not None  # only the top-level sequence removes definitions
            return expanded

        return map_operands(node, site, visit, stop_at_bad_options=True,
                            fixed_nodes=lambda count: self.output.take(count, node.span))


def expand_static(forms: Iterable[_Syntax], tier: str, limits: Limits,
                  prelude: PreludeOptions = PreludeOptions(), *,
                  on_source_error: Callable[[Sequence[_Syntax]], None] | None = None) -> Iterable[_Syntax]:
    """Use fresh counters and bindings for one input or ordered composition."""
    written, count = [], 0
    for form in forms:
        count += node_size(form)
        if count > limits.ast_nodes:
            raise Diagnostic("reader AST node limit exceeded", form.span)
        written.append(form)
    expansion = _StaticExpansion(tier, limits, count, prelude)
    for form in written:
        try:
            expanded = expansion.walk(form, Site.TOP, 0)
        except Diagnostic:
            # Recovery may use the prelude's written syntax only once
            # bootstrap (including pinned revision checks) has succeeded.
            if on_source_error is not None:
                on_source_error(written)
            raise
        if expanded is not None:
            yield expanded
