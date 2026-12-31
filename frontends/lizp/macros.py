"""Scope-aware bounded macro expansion; no host-language execution."""
from .reader import (
    Diagnostic,
    Fresh,
    HOST_RECURSION_DEPTH_LIMIT,
    Limits,
    ListNode,
    Literal,
    Span,
    STATIC_STRINGS_ONLY,
    Symbol,
    TOKEN_LENGTH_LIMIT,
    merge_traces,
    node_height,
    node_size,
    node_string_span,
)
from .static_diagnostics import bounded_text, duplicate_definition
from .static_structures import Operation, Record, Structure, operations, parse_structure
from dataclasses import replace
from itertools import chain, islice
from typing import NamedTuple


MACRO_TIERS = ("builtins", "templates", "programmable")
_EVALUATOR_OPERATORS = frozenset({
    "if", "quote", "quasiquote", "let", "labels", "list", "cons", "car", "cdr",
    "null", "gensym", "+", "-", "=", "<", ">",
})
STATIC_SYNTAX_OPERATORS = frozenset({"symbolp", "keywordp", "consp", "eq", "error", "mapcar"})
_DEFINITION_RESERVED = frozenset({
    "quote", "quasiquote", "let", "behavior", "defvar", "defentry", "defentry-default",
    "defun", "on", "setf", "if", "progn", "defmacro", "when", "dotimes",
    "import", "use", "nil",
})


class _Helper(NamedTuple):
    params: tuple[str, ...]
    body: ListNode | Literal | Symbol | Fresh
    span: Span
    order: int


class _Functions(NamedTuple):
    locals: dict
    bindings: dict[str, _Helper | Operation]
    visible_through: int  # Inclusive prefix of an append-only definition table.


class _Definition(NamedTuple):
    required: tuple[str, ...]
    rest: str | None
    body: ListNode | Literal | Symbol | Fresh
    span: Span
    template: bool
    functions: _Functions


def sym(node, value=None):
    return isinstance(node, Symbol) and (value is None or node.name == value)


def head(node):
    return node.items[0].name if isinstance(node, ListNode) and node.items and sym(node.items[0]) else None

def binder(node):
    return isinstance(node,Fresh) or (sym(node) and not node.name.startswith(("&",":")))

def check_binders(node, span, typed=False):
    if not isinstance(node,ListNode):
        raise Diagnostic("binding-shape: expected identifier list",span)
    names=set()
    for item in node.items:
        if typed and isinstance(item, ListNode) and len(item.items) == 2:
            item = item.items[0]
        if not binder(item):
            raise Diagnostic("binding-name: expected ordinary identifier",getattr(item,"span",span))
        identity=item.name if isinstance(item,Symbol) else item.identity
        if identity in names:
            raise Diagnostic("binding-name: duplicate identifier",getattr(item,"span",span))
        names.add(identity)


def lit(value, span):
    return Literal(value, span)

class _Splice:
    def __init__(self, items):
        self.items = items


class _NodeAllowance:
    """Mutable remaining output nodes for one compositional source tree."""
    def __init__(self, limit):
        self.remaining = limit

    def take(self, count, span):
        if count < 0 or count > self.remaining:
            raise Diagnostic("AST node limit exceeded", span)
        self.remaining -= count


class Expander:
    def __init__(self, tier="builtins", limits=Limits(), *, reserved=(),
                 allow_qualified_macros=True, static_syntax=False, allow_strings=False):
        if tier not in MACRO_TIERS:
            raise ValueError("unknown macro tier")
        self.tier, self.limits = tier, limits
        self.max_depth=min(limits.depth,HOST_RECURSION_DEPTH_LIMIT)
        self.max_evaluator_recursion=min(limits.evaluator_recursion,HOST_RECURSION_DEPTH_LIMIT)
        self.rewrites = self.nodes = self.work = self.value_nodes = 0
        self.macros = {}
        self._bindings: dict[str, _Helper | Operation] = {}
        self._structures: dict[str, Structure] = {}
        self.trace = ()
        self.reserved = frozenset(reserved) | (STATIC_SYNTAX_OPERATORS if static_syntax else frozenset())
        self.allow_qualified_macros = allow_qualified_macros
        self.static_syntax = static_syntax
        self.allow_strings = allow_strings

    def macro_definitions(self):
        return ((name, definition.span) for name, definition in self.macros.items())

    def expand(self, forms, *, opaque_top_level=()):
        """Keep selected original forms in order and bounded, without rewriting them."""
        out = []
        for form in forms:
            # Callers can supply reader syntax directly. Reject before a
            # macro can discard an argument or leave an unused body hidden.
            string_span = node_string_span(form)
            if string_span is not None and not self.allow_strings:
                raise Diagnostic(STATIC_STRINGS_ONLY, string_span)
            if string_span is not None:
                pending = [form]
                while pending:
                    node = pending.pop()
                    if node_string_span(node) is None:
                        continue
                    if isinstance(node, ListNode):
                        pending.extend(reversed(node.items))
                    elif not node.value.isascii() or "\0" in node.value:
                        raise Diagnostic("runtime text must be ASCII without NUL", node.span)
            op = head(form)
            if op == "defmacro":
                if self.tier == "builtins": raise Diagnostic("macro-tier: defmacro requires templates or programmable", form.span)
                self._define(form)
            else:
                allowance = _NodeAllowance(self.limits.ast_nodes - self.nodes)
                allowance_start = allowance.remaining
                if op in opaque_top_level:
                    if node_height(form) - 1 > self.max_depth:
                        raise Diagnostic("expansion depth limit exceeded", form.span)
                    allowance.take(node_size(form), form.span)
                    expanded = form
                else:
                    expanded = self._walk(form, 0, "expression", allowance)
                self.nodes += allowance_start - allowance.remaining
                out.append(expanded)
        return tuple(out)

    def _seq(self, items, span, node_limit=None):
        children=[]
        nodes=1
        node_limit=self.limits.ast_nodes if node_limit is None else node_limit
        for child in items:
            if node_height(child)>self.max_depth:
                raise Diagnostic("expansion depth limit exceeded",getattr(child,"span",span),self.trace)
            nodes += node_size(child)
            if nodes > node_limit:
                raise Diagnostic("AST node limit exceeded",getattr(child,"span",span),self.trace)
            children.append(child)
        return ListNode(tuple(children),span)

    def _define(self, form, *, related_duplicate=False):
        x = form.items
        if len(x) != 4 or not sym(x[1]) or x[1].name.startswith(("&",":")) or not isinstance(x[2], ListNode):
            raise Diagnostic("macro-definition: expected (defmacro name (params...) body)", form.span)
        name, params, body = x[1].name, x[2].items, x[3]
        if not self.allow_qualified_macros and "." in name:
            raise Diagnostic("macro-definition: qualified macro names are not supported", x[1].span)
        required, rest = [], None
        for i, p in enumerate(params):
            if sym(p) and p.name in ("&body","&rest"):
                if i != len(params)-2: raise Diagnostic("macro-definition: &body must precede final parameter", p.span)
                rest = params[-1].name if sym(params[-1]) else None
                if rest is None or rest.startswith(("&",":")): raise Diagnostic("macro-definition: invalid rest parameter",params[-1].span)
                break
            if not sym(p) or p.name.startswith(("&",":")): raise Diagnostic("macro-definition: invalid parameter", p.span)
            required.append(p.name)
        allp = required + ([rest] if rest else [])
        if len(set(allp)) != len(allp): raise Diagnostic("macro-definition: duplicate parameter", form.span)
        self._check_definition_name(x[1], "macro", related_duplicate)
        if self.tier == "templates":
            if head(body) != "quasiquote" or len(body.items) != 2: raise Diagnostic("computed-template: expected one quasiquoted template", body.span)
            self._validate_template(body.items[1],set(allp),False)
        scope = _Functions({}, self._bindings, len(self._bindings))
        self.macros[name] = _Definition(tuple(required), rest, body, form.span,
                                        self.tier == "templates", scope)

    def _define_helper(self, form, *, prelude_exports=()):
        x = form.items
        if len(x) != 4 or not sym(x[1]) or x[1].name.startswith(("&", ":")) or not isinstance(x[2], ListNode):
            raise Diagnostic("helper-definition: expected (defun name (params...) body)", form.span)
        name = x[1].name
        if "." in name:
            raise Diagnostic("helper-definition: qualified helper names are not supported", x[1].span)
        required = set()
        for param in x[2].items:
            if not sym(param) or param.name.startswith(("&", ":")):
                raise Diagnostic("helper-definition: expected required positional parameter", param.span)
            if param.name in required:
                raise Diagnostic("helper-definition: duplicate parameter", param.span)
            required.add(param.name)
        self._check_definition_name(x[1], "helper", related_duplicate=True)
        if name in prelude_exports:
            raise Diagnostic("helper-definition: reserved name", x[1].span)
        self._bindings[name] = _Helper(tuple(p.name for p in x[2].items), x[3],
                                       form.span, len(self._bindings) + 1)

    def _define_structure(self, form):
        prefix = len(self._bindings)
        structure = parse_structure(form, self._structures, prefix, self._reserve_work)
        name = structure.name
        self._check_definition_name(Symbol(name, structure.span), "structure", True)
        family = {}
        for key, operation in operations(structure, prefix + 1):
            if len(key) > TOKEN_LENGTH_LIMIT:
                raise Diagnostic("structure-definition: generated operation exceeds token length limit",
                                 structure.span)
            if key == name or key in family:
                first = structure.span if key == name else family[key].span
                label = "First generated name"
                inherited = operation.inherited_slot
                if inherited is not None:
                    # The inclusion introduced the collision here, but the
                    # slot spelling comes from an earlier declaration.
                    first, label = inherited.span, "Inherited slot declaration"
                raise duplicate_definition(f"structure-definition: duplicate generated operation {key}",
                                           operation.span, first, label)
            self._check_definition_name(Symbol(key, operation.span), "structure", True)
            family[key] = operation
        # All names in the family become visible together, after validation.
        self._structures[name] = structure
        self._bindings.update(family)

    def _check_definition_name(self, symbol, kind, related_duplicate):
        name = symbol.name
        duplicate = self.macros.get(name) or self._bindings.get(name) or self._structures.get(name)
        if duplicate is not None and related_duplicate:
            if name in self.macros:
                first_kind = "macro"
            elif isinstance(duplicate, Structure):
                first_kind = "structure"
            elif isinstance(duplicate, Operation):
                first_kind = "structure operation"
            else:
                first_kind = "helper"
            raise duplicate_definition(f"{kind}-definition: duplicate {first_kind} {name}",
                                       symbol.span, duplicate.span, f"First {first_kind} definition")
        if duplicate is not None or name in self.reserved or name in _DEFINITION_RESERVED:
            raise Diagnostic(f"{kind}-definition: duplicate or reserved name", symbol.span)

    def _validate_template(self,node,params,in_list):
        if not isinstance(node,ListNode):
            return
        op=head(node)
        if op=="quote":
            return
        if op=="quasiquote":
            raise Diagnostic("nested-quasiquote: not supported",node.span)
        if op in ("unquote","splice"):
            if len(node.items)!=2 or (op=="splice" and not in_list):
                raise Diagnostic("template-splice: invalid splice position",node.span)
            operand=node.items[1]
            if not sym(operand) or operand.name not in params:
                raise Diagnostic("template-unbound: unquotes must name parameters",operand.span)
            return
        for child in node.items:
            self._validate_template(child,params,True)

    def _walk(self, n, depth, context, allowance):
        previous = self.trace
        try:
            result=self._walk_inner(n,depth,context,allowance)
            if depth + node_height(result) - 1 > self.max_depth:
                raise Diagnostic("expansion depth limit exceeded",getattr(result,"span",None),self.trace)
            # Record provenance per placement. Copying a Fresh occurrence
            # preserves its separate binding identity.
            if not self.trace:
                return result
            span = result.span.in_expansion(self.trace)
            return result if span is result.span else replace(result, span=span)
        except Diagnostic as exc:
            traced = exc.in_expansion(self.trace)
            if traced is exc:
                raise
            raise traced from exc
        finally:
            self.trace = previous

    def _walk_inner(self, n, depth, context, allowance):
        if depth > self.max_depth: raise Diagnostic("expansion depth limit exceeded", getattr(n, "span", None), self.trace)
        if not isinstance(n, ListNode) or not n.items:
            allowance.take(node_size(n),getattr(n,"span",None))
            return n
        op = head(n)
        while op in ("when", "dotimes") or op in self.macros:
            if self.rewrites >= self.limits.rewrites: raise Diagnostic("expansion-budget: rewrite limit exceeded", n.span, self.trace)
            self.rewrites += 1
            call_span=n.span
            macro_info=self.macros.get(op)
            frame=(call_span,*((macro_info.span,) if macro_info else ()))
            self.trace=(*merge_traces(self.trace, call_span.trace),*frame)
            n = self._builtin(n,allowance) if op in ("when", "dotimes") else self._invoke(op, n.items,call_span,allowance)
            if depth + node_height(n) - 1 > self.max_depth:
                raise Diagnostic("expansion depth limit exceeded",n.span,self.trace)
            if node_size(n)>allowance.remaining:
                raise Diagnostic("AST node limit exceeded",n.span,self.trace)
            op = head(n)
            if not isinstance(n,ListNode):
                allowance.take(node_size(n),n.span)
                return n
        if op == "quote":
            allowance.take(node_size(n),n.span)
            return n
        if op == "defmacro": raise Diagnostic("macro-definition: expected top-level declaration", n.span)
        items = n.items
        allowance.take(1,n.span)
        if op == "with-slots" and op in self.reserved and len(items) >= 3:
            # v6 slot names and renames are binding metadata, not macro calls.
            for fixed in items[:2]:
                allowance.take(node_size(fixed), fixed.span)
            return self._seq(chain(items[:2],
                                   (self._walk(value, depth+1, "expression", allowance)
                                    for value in items[2:])), n.span)
        if op == "let" and len(items) >= 2 and isinstance(items[1], ListNode):
            bindings = items[1]
            allowance.take(node_size(items[0]),items[0].span)
            allowance.take(1,bindings.span)
            for binding in bindings.items:
                if isinstance(binding,ListNode) and len(binding.items)==2:
                    check_binders(ListNode((binding.items[0],),binding.span),binding.span)
                    allowance.take(1,binding.span)
                    allowance.take(node_size(binding.items[0]),binding.items[0].span)
                else:
                    allowance.take(node_size(binding),getattr(binding,"span",n.span))
            def walk_bindings():
                for binding in bindings.items:
                    if isinstance(binding,ListNode) and len(binding.items)==2:
                        yield self._seq((binding.items[0],self._walk(binding.items[1],depth+3,"expression",allowance)),binding.span)
                    else:
                        yield binding
            return self._seq(chain(islice(items,0,1),(self._seq(walk_bindings(),bindings.span),),
                                   (self._walk(value,depth+1,"expression",allowance) for value in islice(items,2,None))),n.span)
        if op == "defvar":
            # Lizp order: (defvar name initializer :type type)
            if len(items)>1:
                self._check_decl_name(items[1])
            for fixed in islice(items,0,2):
                allowance.take(node_size(fixed),fixed.span)
            for fixed in islice(items,3,None):
                allowance.take(node_size(fixed),fixed.span)
            return self._seq(chain(islice(items,0,2),
                                   (self._walk(items[2],depth+1,"expression",allowance),) if len(items)>2 else (),
                                   islice(items,3,None)),n.span)
        if op == "on" and len(items) >= 3:
            check_binders(items[2],items[2].span)
            for fixed in islice(items,0,3):
                allowance.take(node_size(fixed),fixed.span)
            return self._seq(chain(islice(items,0,3),(self._walk(v,depth+1,"expression",allowance) for v in islice(items,3,None))),n.span)
        if op in ("defentry","defentry-default","defun") and len(items)>=(2 if op=="defentry-default" else 3):
            if op in ("defentry","defun"):
                self._check_decl_name(items[1])
                parameter_index=2
                start=3
            else:
                parameter_index=1
                start=2
            check_binders(items[parameter_index],items[parameter_index].span,typed=True)
            if len(items) > start and sym(items[start], ":returns"):
                start = min(start + 2, len(items))
            for fixed in islice(items,0,start):
                allowance.take(node_size(fixed),fixed.span)
            return self._seq(chain(islice(items,0,start),(self._walk(v,depth+1,"expression",allowance) for v in islice(items,start,None))),n.span)
        if op == "setf" and len(items)==3:
            allowance.take(node_size(items[0]),items[0].span)
            target = items[1]
            if "aref" in self.reserved and head(target) in ("field", "aref"):
                target = self._walk(target, depth+1, "expression", allowance)
            else:
                allowance.take(node_size(target), target.span)
            return self._seq((items[0],target,self._walk(items[2],depth+1,"expression",allowance)),n.span)
        fixed = {"behavior":2}.get(op,1)
        if op=="behavior" and len(items)>1:
            self._check_decl_name(items[1])
        for value in islice(items,0,fixed):
            allowance.take(node_size(value),value.span)
        return self._seq(chain(islice(items,0,fixed),(self._walk(v,depth+1,"expression",allowance) for v in islice(items,fixed,None))),n.span)

    @staticmethod
    def _check_decl_name(value):
        if not sym(value) or value.name.startswith(("&",":")):
            raise Diagnostic("declaration-name: expected ordinary identifier",getattr(value,"span",None))

    def _builtin(self, n, allowance):
        a, sp = n.items, n.span
        if head(n) == "when":
            if len(a)<2: raise Diagnostic("when-arity: missing test", sp)
            fixed=5+node_size(a[1])
            self._reserve_nodes(fixed,sp,allowance)
            body_nodes=self._sum_nodes(islice(a,2,None),allowance.remaining-fixed,sp)
            body=islice(a,2,None)
            self._reserve_nodes(fixed+body_nodes,sp,allowance)
            body=islice(a,2,None)
            return self._seq((Symbol("if", sp), a[1], self._seq(chain((Symbol("progn",sp),),body),sp), lit(False,sp)),sp)
        if head(n) == "dotimes":
            if len(a)<2 or not isinstance(a[1],ListNode) or len(a[1].items)!=2 or not isinstance(a[1].items[1],Literal) or type(a[1].items[1].value) is not int:
                raise Diagnostic("dotimes-bound: expected (identifier integer-literal)",sp)
            var,count=a[1].items
            if not binder(var): raise Diagnostic("binding-name: expected ordinary identifier",var.span)
            if not 0 <= count.value <= self.limits.dotimes: raise Diagnostic(f"dotimes-bound: expected integer literal in 0..{self.limits.dotimes}",count.span)
            self._reserve_nodes(3+count.value*6,n.span,allowance)
            if count.value:
                max_body=(allowance.remaining-3)//count.value-6
                body_nodes=self._sum_nodes(islice(a,2,None),max_body,n.span)
            else:
                body_nodes=0
            total=3+count.value*(6+body_nodes)
            self._reserve_nodes(total,n.span,allowance)
            def rows():
                for index in range(count.value):
                    binding=self._seq((var,lit(index,count.span)),sp)
                    bindings=self._seq((binding,),sp)
                    yield self._seq(chain((Symbol("let",sp),bindings),islice(a,2,None)),sp)
            return self._seq(chain((Symbol("progn",sp),),rows(),(lit(False,sp),)),sp)
        raise Diagnostic(f"unsupported built-in macro {head(n)}", sp)

    def _invoke(self, name, form_items, call_span, allowance, *, attribute=True):
        required, rest, body, definition, template, functions = self.macros[name]
        arg_count=len(form_items)-1
        try:
            if arg_count<len(required) or (rest is None and arg_count!=len(required)):
                raise Diagnostic(f"macro-arity: {name}",call_span)
            if self.static_syntax:
                self._reserve_work(arg_count,call_span)
            env=dict(zip(required,islice(form_items,1,1+len(required))))
            if rest:
                rest_args=islice(form_items,1+len(required),None)
                # Account before constructing the rest syntax list.
                slots=arg_count-len(required) if self.static_syntax else sum(map(node_size,rest_args))
                self._reserve_values(1+slots,call_span)
                rest_args=islice(form_items,1+len(required),None)
                env[rest]=self._seq(rest_args,body.span,node_limit=self._value_tree_limit())
            if template:
                if head(body) != "quasiquote": raise Diagnostic("computed-template: expected quasiquote",body.span)
                ast_cap=min(allowance.remaining,self.limits.ast_nodes-self.nodes)
                quote_allowance=_NodeAllowance(ast_cap)
                result = self._quote(body.items[1],env,depth=0,placement=quote_allowance)
            else:
                result = self._eval(body,env,0,functions)
            self._reject_record_syntax(result,body.span)
            return self._attribute_generated(result, definition, call_span) if attribute else result
        except Diagnostic as exc:
            traced = exc.in_expansion(self.trace, fallback=body.span)
            if traced is exc:
                raise
            raise traced from exc

    @staticmethod
    def _attribute_generated(result, definition, call_span):
        """Mark template-created syntax, without relocating retained arguments.

        Keep physical template spans and expansion traces for existing errors.
        Emitted-call diagnostics can select the invocation of generated syntax
        independently. An iterative traversal adds no Python recursion depth.
        """
        origin = call_span.call_origin or call_span
        mapped, pending = {}, [(result, False)]
        while pending:
            node, visited = pending.pop()
            if not visited and isinstance(node, ListNode):
                pending.append((node, True))
                pending.extend((child, False) for child in reversed(node.items))
                continue
            span = node.span
            if (span.source == definition.source and
                    definition.start <= span.start and span.end <= definition.end):
                span = replace(span, call_origin=origin)
            if isinstance(node, ListNode):
                items = tuple(mapped[id(child)] for child in node.items)
                mapped[id(node)] = replace(node, items=items, span=span)
            else:
                mapped[id(node)] = node if span is node.span else replace(node, span=span)
        return mapped[id(result)]

    def _quote(self, n, env, in_list=False, depth=0, evaluator=None, placement=None):
        op=head(n) if isinstance(n,ListNode) else None
        if placement is not None:
            if op=="quote":
                placement.take(node_size(n),n.span)
            elif op=="unquote":
                if placement.remaining==0:
                    raise Diagnostic("AST node limit exceeded",n.span)
            elif op!="splice":
                # A splice can contribute zero nodes. Charge its elements
                # after resolving the operand, even when remaining is zero.
                placement.take(node_size(n) if not isinstance(n,ListNode) else 1,
                               getattr(n,"span",None))
        self._reserve_work(1,getattr(n,"span",None))
        if depth > self.max_depth: raise Diagnostic("quasiquote depth limit exceeded",getattr(n,"span",None))
        if isinstance(n,ListNode):
            if op=="quote":
                if not self.static_syntax:
                    self._reserve_values(node_size(n),n.span)
                return n
            if op=="quasiquote": raise Diagnostic("nested-quasiquote: not supported",n.span)
            if op in ("unquote","splice"):
                if len(n.items)!=2 or (op=="splice" and not in_list): raise Diagnostic("splice-position: invalid quasiquote escape",n.span)
                target=n.items[1]
                if evaluator is not None:
                    value=evaluator(target,depth+1)
                else:
                    if not sym(target) or target.name not in env: raise Diagnostic("template-unbound: expected macro parameter",target.span)
                    value=env[target.name]
                self._reject_record_syntax(value, target.span)
                if op=="splice":
                    if evaluator is not None and (value is False or (isinstance(value,Literal) and value.value is False)):
                        return _Splice(())
                    if not isinstance(value,(tuple,list,ListNode)):
                        code="splice-value" if evaluator is not None else "template-splice"
                        raise Diagnostic(f"{code}: expected syntax list",target.span)
                    if isinstance(value,ListNode): value=value.items
                    if placement is not None or not self.static_syntax:
                        for child in value:
                            if placement is not None:
                                placement.take(node_size(child),getattr(child,"span",target.span))
                            if not self.static_syntax:
                                self._reserve_values(node_size(child),getattr(child,"span",target.span))
                    return _Splice(value)
                if placement is not None:
                    placement.take(node_size(value),target.span)
                if not self.static_syntax or isinstance(value, Fresh):
                    self._reserve_values(node_size(value),target.span)
                if isinstance(value, Fresh):
                    return replace(value, span=self._fresh_insertion_span(n.span, value.span))
                return value
            out=[]
            self._reserve_values(1,n.span)
            for c in n.items:
                v=self._quote(c,env,True,depth+1,evaluator,placement)
                if isinstance(v,_Splice):
                    if self.static_syntax:
                        self._reserve_values(len(v.items),c.span)
                    out.extend(v.items)
                else:
                    if self.static_syntax:
                        self._reserve_values(1,c.span)
                    out.append(v)
            cap=self.limits.ast_nodes if placement is not None else self._value_tree_limit()
            return self._seq(out,n.span,node_limit=cap)
        if not self.static_syntax:
            self._reserve_values(1,getattr(n,"span",None))
        return n

    def _eval(self,n,env,depth,functions):
        self._reserve_work(1,n.span)
        if depth>self.max_evaluator_recursion: raise Diagnostic("macro-eval: recursion limit exceeded",getattr(n,"span",None))
        if sym(n):
            if n.name.startswith(":") or n.name.startswith("&"): return n
            if n.name not in env: raise Diagnostic("macro-eval: unbound variable",n.span)
            return env[n.name]
        if not isinstance(n,ListNode): return n
        if not n.items: return n
        if self.static_syntax:
            # Charge scanning/copying operand slots even for special forms
            # that will not evaluate all those operands.
            self._reserve_work(len(n.items)-1,n.span)
        op=head(n); args=n.items[1:]
        if op=="quote" and len(args)==1:
            if not self.static_syntax:
                self._reserve_values(node_size(args[0]),args[0].span)
            return args[0]
        if op=="quasiquote" and len(args)==1:
            evaluator=lambda x,quote_depth:self._eval(x,env,quote_depth,functions)
            return self._quote(args[0],env,depth=depth+1,evaluator=evaluator)
        if op=="if" and len(args)==3:
            test=self._eval(args[0],env,depth+1,functions)
            false=(isinstance(test,Literal) and test.value is False) or (isinstance(test,ListNode) and not test.items)
            return self._eval(args[2] if false else args[1],env,depth+1,functions)
        if op=="gensym" and not args:
            self._reserve_values(1,n.span)
            return Fresh(n.span)
        if op=="let" and len(args)==2 and isinstance(args[0],ListNode):
            if self.static_syntax:
                self._reserve_work(len(env)+len(args[0].items),n.span)
            additions={}
            for row in args[0].items:
                if not isinstance(row,ListNode) or len(row.items)!=2 or not sym(row.items[0]) or row.items[0].name.startswith(("&",":")) or row.items[0].name in additions:
                    raise Diagnostic("macro-eval: invalid local declaration",row.span)
                additions[row.items[0].name]=self._eval(row.items[1],env,depth+1,functions)
            return self._eval(args[1],env|additions,depth+1,functions)
        if op=="labels" and len(args)==2 and isinstance(args[0],ListNode):
            if self.static_syntax:
                self._reserve_work(len(functions.locals)+len(args[0].items),n.span)
            local_functions=functions.locals.copy()
            scope=functions._replace(locals=local_functions)
            local_names=set()
            reserved=_EVALUATOR_OPERATORS | STATIC_SYNTAX_OPERATORS if self.static_syntax else _EVALUATOR_OPERATORS
            for row in args[0].items:
                if not isinstance(row,ListNode) or len(row.items)!=3 or not sym(row.items[0]) or not isinstance(row.items[1],ListNode):
                    raise Diagnostic("macro-eval: invalid local function declaration",row.span)
                key=row.items[0].name; params=row.items[1].items
                if self.static_syntax:
                    self._reserve_work(len(params)+len(env),row.span)
                if (key.startswith(("&",":")) or key in reserved or key in local_names
                        or any(not sym(p) or p.name.startswith(("&",":")) for p in params)
                        or len({p.name for p in params})!=len(params)):
                    raise Diagnostic("macro-eval: invalid function parameters",row.span)
                local_names.add(key)
                local_functions[key]=(tuple(p.name for p in params),row.items[2],env.copy(),scope)
            if len(local_names)!=len(args[0].items): raise Diagnostic("macro-eval: duplicate local function",args[0].span)
            return self._eval(args[1],env,depth+1,scope)
        if op=="list":
            return self._eval_list(args,env,depth,functions,n.span)
        if op in ("cons","car","cdr","null"):
            vals=[self._eval(x,env,depth+1,functions) for x in args]
            for value, arg in zip(vals, args):
                self._reject_record_syntax(value, arg.span)
            if op=="cons" and len(vals)==2 and (isinstance(vals[1],ListNode) or self._nil(vals[1])):
                tail=vals[1].items if isinstance(vals[1],ListNode) else ()
                units=2+len(tail) if self.static_syntax else 1+sum(map(node_size,tail))+node_size(vals[0])
                self._reserve_values(units,n.span)
                return self._seq((vals[0],*tail),n.span,node_limit=self._value_tree_limit())
            if op in ("car","cdr","null") and len(vals)==1 and (isinstance(vals[0],ListNode) or self._nil(vals[0])):
                items=vals[0].items if isinstance(vals[0],ListNode) else ()
                if op=="car":
                    if self.static_syntax and items:
                        return items[0]
                    self._reserve_values(1 if not items else node_size(items[0]),n.span)
                    value=items[0] if items else lit(False,n.span)
                    return value
                if op=="cdr":
                    units=(len(items) if self.static_syntax
                           else vals[0].nodes-node_size(items[0])) if items else 1
                    self._reserve_values(units,n.span)
                    rest=items[1:]
                    return self._seq(rest,n.span,node_limit=self._value_tree_limit())
                self._reserve_values(1,n.span)
                return lit(not items,n.span)
            raise Diagnostic("macro-eval: list operation expects syntax list",n.span)
        if op in ("+","-","=","<",">") and len(args)==2:
            x,y=(self._eval(v,env,depth+1,functions) for v in args)
            if not isinstance(x,Literal) or not isinstance(y,Literal) or type(x.value) is not int or type(y.value) is not int:
                raise Diagnostic("macro-eval: expected integers",n.span)
            if max(abs(x.value).bit_length(),abs(y.value).bit_length())>self.limits.integer_bits: raise Diagnostic("macro-eval: integer value limit exceeded",n.span)
            try: value={"+":lambda:x.value+y.value,"-":lambda:x.value-y.value,"=":lambda:x.value==y.value,"<":lambda:x.value<y.value,">":lambda:x.value>y.value}[op]()
            except KeyError: raise Diagnostic("macro-eval: unsupported operator",n.span)
            if type(value) is int and value.bit_length()>self.limits.integer_bits: raise Diagnostic("macro-eval: integer value limit exceeded",n.span)
            self._reserve_values(1,n.span)
            return lit(value,n.span)
        if self.static_syntax and op in STATIC_SYNTAX_OPERATORS:
            return self._eval_static_syntax(n,op,args,env,depth,functions)
        local=functions.locals.get(op)
        if local is not None:
            params,body,closed_env,closed_functions=local
            if len(args)!=len(params): raise Diagnostic("macro-eval: local call arity",n.span)
            if self.static_syntax:
                self._reserve_work(len(closed_env),n.span)
            additions={p:self._eval(v,env,depth+1,functions) for p,v in zip(params,args)}
            return self._eval(body,closed_env|additions,depth+1,closed_functions)
        binding=functions.bindings.get(op)
        if binding is not None and binding.order <= functions.visible_through:
            if isinstance(binding, Operation):
                return self._eval_structure(binding,n.span,args,env,depth,functions)
            if len(args)!=len(binding.params):
                raise Diagnostic(f"macro-eval: helper call arity: {op}",n.span)
            additions={p:self._eval(v,env,depth+1,functions) for p,v in zip(binding.params,args)}
            return self._run_helper(binding,additions,depth,functions)
        raise Diagnostic("macro-eval: unsupported form",n.span)

    def _run_helper(self, binding, arguments, depth, functions):
        # A top-level helper sees its own table prefix, not the caller's
        # lexical variables or local functions.
        scope=_Functions({},functions.bindings,binding.order)
        return self._eval(binding.body,arguments,depth+1,scope)

    def _eval_structure(self, operation, span, args, env, depth, functions):
        owner = operation.owner
        if operation.kind == "make":
            return self._construct(owner, span, args, env, depth, functions)
        if len(args) != 1:
            raise Diagnostic("macro-eval: structure operation expects one operand", span)
        value = self._eval(args[0], env, depth + 1, functions)
        concrete = value.type if isinstance(value, Record) else None
        while concrete is not None and concrete is not owner:
            self._reserve_work(1, span)
            concrete = concrete.parent
        if operation.kind == "predicate":
            self._reserve_values(1, span)
            return lit(concrete is not None, span)
        if concrete is None:
            raise Diagnostic(f"macro-eval: expected {owner.name} structure", args[0].span)
        if operation.kind == "copy":
            self._reserve_values(1 + len(value.values), span)
            # The payload is immutable; a copy preserves all descendant slots.
            return Record(value.type, value.values, span)
        return value.values[operation.index]

    def _construct(self, owner, span, args, env, depth, functions):
        if len(args) % 2:
            raise Diagnostic("macro-eval: constructor expects keyword/value pairs", span)
        self._reserve_work(len(owner.slots) + len(args) // 2, span)
        slots = {f":{slot.name}": index for index, slot in enumerate(owner.slots)}
        supplied = {}
        for i in range(0, len(args), 2):
            key = args[i]
            if not sym(key) or not key.name.startswith(":"):
                raise Diagnostic("macro-eval: constructor expects a literal keyword", key.span)
            if key.name not in slots:
                raise Diagnostic(f"macro-eval: unknown constructor key {key.name}", key.span)
            index = slots[key.name]
            if index in supplied:
                raise Diagnostic(f"macro-eval: duplicate constructor key {key.name}", key.span)
            supplied[index] = args[i + 1]
        self._reserve_values(1 + len(owner.slots), span)
        values = [None] * len(owner.slots)
        for index, expression in supplied.items():
            value = self._eval(expression, env, depth + 1, functions)
            self._check_slot_type(owner.slots[index], value, expression.span)
            values[index] = value
        for index, slot in enumerate(owner.slots):
            if index not in supplied:
                scope = _Functions({}, functions.bindings, slot.visible_through)
                value = self._eval(slot.initform, {}, depth + 1, scope)
                self._check_slot_type(slot, value, slot.initform.span)
                values[index] = value
        return Record(owner, tuple(values), span)

    def _check_slot_type(self, slot, value, span):
        if (slot.type == "symbol" and self._symbol_key(value) is None
                or slot.type == "list" and not (isinstance(value, ListNode) or self._nil(value))):
            raise Diagnostic(f"macro-eval: slot {slot.name} expects {slot.type}", span)

    def _eval_static_syntax(self,n,op,args,env,depth,functions):
        arity=2 if op in ("eq","error","mapcar") else 1
        if len(args)!=arity:
            raise Diagnostic(f"macro-eval: {op} expects {arity} operand(s)",n.span)
        if op=="error":
            message=args[1]
            if not isinstance(message,Literal) or type(message.value) is not str:
                raise Diagnostic("macro-eval: error expects a literal message",message.span)
            offending=self._eval(args[0],env,depth+1,functions)
            self._reject_record_syntax(offending,args[0].span)
            raise Diagnostic(bounded_text(message.value,1024),offending.span,self.trace,code="macro-error")
        value=self._eval(args[0],env,depth+1,functions)
        if op=="mapcar":
            helper=functions.bindings.get(value.name) if sym(value) else None
            if (not isinstance(helper,_Helper) or len(helper.params)!=1
                    or helper.order>functions.visible_through):
                raise Diagnostic("macro-eval: mapcar expects a visible unary defun",args[0].span)
            source=self._eval(args[1],env,depth+1,functions)
            if not (isinstance(source,ListNode) or self._nil(source)):
                raise Diagnostic("macro-eval: mapcar expects a syntax list",source.span)
            items=source.items if isinstance(source,ListNode) else ()
            self._reserve_work(len(items),n.span)
            self._reserve_values(1+len(items),n.span)
            def mapped():
                for item in items:
                    result=self._run_helper(helper,{helper.params[0]:item},depth,functions)
                    self._reject_record_syntax(result,item.span)
                    yield result
            return self._seq(mapped(),n.span,node_limit=self._value_tree_limit())
        if op=="eq":
            other=self._eval(args[1],env,depth+1,functions)
            left,right=self._symbol_key(value),self._symbol_key(other)
            if left is None or right is None:
                raise Diagnostic("macro-eval: eq expects symbols",(value if left is None else other).span)
            result=left==right
        elif op=="symbolp":
            result=self._symbol_key(value) is not None
        elif op=="keywordp":
            result=sym(value) and value.name.startswith(":")
        else:  # consp
            result=isinstance(value,ListNode) and bool(value.items)
        self._reserve_values(1,n.span)
        return lit(result,n.span)

    @staticmethod
    def _symbol_key(value):
        if isinstance(value,Symbol):
            return value.name
        if isinstance(value,Fresh):
            return value.identity
        if isinstance(value,Literal) and type(value.value) is bool:
            return value.value
        if isinstance(value,ListNode) and not value.items:
            return False  # () is the same symbol as nil.
        return None

    def _nil(self,value):
        return isinstance(value,Literal) and value.value is False

    def _eval_list(self,args,env,depth,functions,span):
        values=[]
        self._reserve_values(1,span)
        for arg in args:
            value=self._eval(arg,env,depth+1,functions)
            self._reject_record_syntax(value,arg.span)
            self._reserve_values(1 if self.static_syntax else node_size(value),span)
            values.append(value)
        return self._seq(values,span,node_limit=self._value_tree_limit())

    def _value_tree_limit(self):
        # Static allocation units count list slots, not shared subtrees.
        # Keep a separate logical tree bound before syntax is materialized.
        return self.limits.ast_nodes if self.static_syntax else self.limits.value_nodes

    def _fresh_insertion_span(self, span, value_span):
        return span.in_expansion(merge_traces(self.trace, value_span.trace))

    @staticmethod
    def _reject_record_syntax(value, span):
        if isinstance(value, Record):
            raise Diagnostic("macro-eval: structure value cannot be used as syntax", span)

    def _reserve_work(self,count,span):
        self.work+=count
        if self.work>self.limits.evaluator_work:
            raise Diagnostic("macro-eval: work limit exceeded",span)

    def _reserve_values(self,count,span):
        if count>self.limits.value_nodes or self.value_nodes+count>self.limits.value_nodes:
            raise Diagnostic("macro-eval: value size limit exceeded",span)
        self.value_nodes+=count

    def _reserve_nodes(self,count,span,allowance):
        if count>self.limits.ast_nodes or count>allowance.remaining:
            raise Diagnostic("AST node limit exceeded",span)

    def _sum_nodes(self, children, maximum, span):
        total=0
        for child in children:
            total+=node_size(child)
            if total>maximum:
                raise Diagnostic("AST node limit exceeded",getattr(child,"span",span),self.trace)
        return total
