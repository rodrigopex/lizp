"""File scopes and explicitly supplied scalar bindings."""
from dataclasses import dataclass
from typing import Iterable

from . import facts as _facts
from .ir import Cell, Effects, Native, Profile, Scalar
from .macros import head
from .reader import Diagnostic, ListNode, Span, Symbol, SYMBOL, read


@dataclass(frozen=True)
class ConstantExport:
    name: str
    cell: Cell


@dataclass(frozen=True)
class EntryBinding:
    name: str | None
    id: int
    profile: Profile = Profile.THREAD


@dataclass(frozen=True)
class FixtureInterface:
    behavior: str
    id: int
    entries: tuple[EntryBinding, ...]
    sleep_native: Native | None = None


ARITHMETIC = {"+": "add", "-": "sub", "*": "mul", "/": "div"}
COMPARISONS = {"=": "eq", "/=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge"}
INTEGER_TYPES = frozenset((Scalar.I32, Scalar.U32))
INTRINSIC_PREFIX = "lizp.scalar."
TYPE_NAMES = {
    "bool": Scalar.BOOL, "i32": Scalar.I32, "u32": Scalar.U32, "void": None,
}
DEFERRED_TYPES = frozenset(("i8", "u8", "i16", "u16", "i64", "u64", "f32", "f64",
                            "array", "ref", "string"))
LIMITS = {
    f"{typ.value[5:]}.{limit}": ConstantExport(f"{typ.value}.{limit}", Cell(typ, value))
    for typ in (Scalar.I32, Scalar.U32)
    for limit, value in zip(("min", "max"), typ.bounds)
}
BUILTINS = frozenset(TYPE_NAMES) | DEFERRED_TYPES | LIMITS.keys() | {
    f"{typ}.{limit}" for typ in DEFERRED_TYPES - {"array", "ref", "string"}
    for limit in ("min", "max")
}
CORE = (frozenset(ARITHMETIC) | COMPARISONS.keys() |
        {"and", "or", "not", "if", "let", "progn", "setf", "behavior", "defentry",
         "defentry-default", "defvar", "defun", "defmacro", "on", "import", "use",
         "quote", "quasiquote", "unquote", "splice", "when", "dotimes",
         "defcomponent", "component", "defconst", "defenum", "deftype",
         "native", "defnative", "interface", "entry-abi"})
RESERVED_NAMES = CORE | BUILTINS | {"type"}


def _intrinsic_signature(operator: str, source: Scalar):
    if source not in INTEGER_TYPES:
        raise ValueError("integer intrinsic requires i32 or u32")
    name = INTRINSIC_PREFIX + source.value[5:] + "."
    if operator in ARITHMETIC:
        return name + ARITHMETIC[operator], (source, source), source
    if operator in COMPARISONS:
        return name + COMPARISONS[operator], (source, source), Scalar.BOOL
    if operator in ("i32", "u32") and TYPE_NAMES[operator] is not source:
        return name + "to-" + operator, (source,), TYPE_NAMES[operator]
    raise ValueError(f"unknown scalar intrinsic: {operator}")


def intrinsic_binding(operator: str, source: Scalar, id: int,
                      effects: Effects) -> Native:
    """Describe a host fixture wrapper for one checked scalar operation."""
    name, args, result = _intrinsic_signature(operator, source)
    return Native(name, id, args, result, effects)


_INTRINSICS = {
    name: (args, result)
    for source in INTEGER_TYPES
    for operator in (*ARITHMETIC, *COMPARISONS,
                     "u32" if source is Scalar.I32 else "i32")
    for name, args, result in (_intrinsic_signature(operator, source),)
}


@dataclass(frozen=True)
class FixtureExports:
    natives: tuple[Native, ...] = ()
    constants: tuple[ConstantExport, ...] = ()
    intrinsics: tuple[Native, ...] = ()
    intrinsic_libraries: tuple[tuple[str, str], ...] = ()


def _identifier(name: str) -> bool:
    return (name == name.lower() and not name.startswith(("&", ":")) and
            "." not in name and SYMBOL.fullmatch(name) is not None)


def _path(name: str) -> bool:
    return all(_identifier(part) for part in name.split("."))


def valid_id(value: int, *, default: bool = False) -> bool:
    return type(value) is int and (0 if default else 1) <= value <= 0xFFFFFFFF


class Catalog:
    def __init__(self, fixtures: FixtureExports):
        self.exports: dict[str, Native | ConstantExport] = {}
        self.members: dict[str, list[Native | ConstantExport]] = {}
        self.namespaces = {"type"}
        self.intrinsics: dict[str, Native] = {}
        ids = set()
        for native in (*fixtures.natives, *fixtures.intrinsics):
            if (not valid_id(native.id) or native.id in ids or
                    not isinstance(native.effects, Effects) or len(native.args) > 255 or
                    any(not isinstance(arg, Scalar) for arg in native.args) or
                    (native.result is not None and not isinstance(native.result, Scalar))):
                raise ValueError(f"invalid or duplicate fixture native binding: {native.name}")
            ids.add(native.id)
        for native in fixtures.intrinsics:
            if (_INTRINSICS.get(native.name) != (native.args, native.result)
                    or native.name in self.intrinsics):
                raise ValueError(f"invalid or duplicate fixture intrinsic: {native.name}")
            self.intrinsics[native.name] = native
        for const in fixtures.constants:
            if (not isinstance(const.cell.type, Scalar) or
                    type(const.cell.value) is not int or not const.cell.type.fits(const.cell.value)):
                raise ValueError(f"invalid fixture constant: {const.name}")
        for export in (*fixtures.natives, *fixtures.constants):
            namespace, _, _ = export.name.rpartition(".")
            root = namespace.split(".")[0]
            if (not namespace or not _path(export.name) or root in
                    (RESERVED_NAMES | {"lizp"}) or export.name in self.exports):
                raise ValueError(f"invalid or duplicate fixture export: {export.name}")
            self.exports[export.name] = export
            self.members.setdefault(namespace, []).append(export)
            while namespace:
                self.namespaces.add(namespace)
                namespace = namespace.rpartition(".")[0]
        conflict = sorted(self.namespaces & self.exports.keys())
        if conflict:
            raise ValueError(f"fixture export conflicts with namespace: {conflict[0]}")
        self.intrinsic_libraries = dict(fixtures.intrinsic_libraries)
        self.namespaces.update(self.intrinsic_libraries.values())
        self.roots = {name.split(".")[0] for name in self.namespaces}
        recorder = _facts.active()
        if recorder is not None:
            recorder.namespaces |= self.namespaces
            for native in fixtures.natives:
                recorder.native(native)


def builtin(name: str) -> str | None:
    """Return the reserved unqualified key for either built-in spelling."""
    key = name.removeprefix("type.")
    return key if key in BUILTINS else None


def _under(name: str, namespaces: set[str]) -> bool:
    while name:
        if name in namespaces:
            return True
        name = name.rpartition(".")[0]
    return False


class FileScope:
    def __init__(self, catalog: Catalog, directives: Iterable[ListNode]):
        self.catalog = catalog
        self.imports = {"type"}
        self.aliases: dict[str, str] = {}
        self.alias_spans: dict[str, Span] = {}
        self.exposed: dict[str, dict[str, Native | ConstantExport]] = {}
        uses = []
        for form in directives:
            args = form.items[1:]
            if head(form) == "use":
                if len(args) != 1:
                    raise Diagnostic("expected (use namespace)", form.span)
                uses.append(self._namespace(args[0]))
                continue
            if (len(args) not in (1, 3) or
                    (len(args) == 3 and not (isinstance(args[1], Symbol) and args[1].name == "as"))):
                raise Diagnostic("expected (import namespace [as alias])", form.span)
            ns = self._namespace(args[0])
            if ns.name not in catalog.namespaces:
                raise Diagnostic(f"unknown fixture namespace: {ns.name}", ns.span)
            self.imports.add(ns.name)
            if len(args) == 3:
                alias = self._namespace(args[2])
                if (not _identifier(alias.name) or ns.name == "type" or
                        alias.name in RESERVED_NAMES or
                        alias.name in catalog.roots or alias.name == "lizp" or
                        self.aliases.get(alias.name, ns.name) != ns.name):
                    raise Diagnostic(f"conflicting or reserved alias: {alias.name}", alias.span)
                self.aliases[alias.name] = ns.name
                self.alias_spans.setdefault(alias.name, alias.span)
        used = set()
        for use in uses:
            ns = self.canonical(use.name)
            if ns not in catalog.namespaces:
                raise Diagnostic(f"unknown fixture namespace: {ns}", use.span)
            if not _under(ns, self.imports):
                raise Diagnostic(f"namespace not imported: {ns}", use.span)
            if ns in used:
                continue
            used.add(ns)
            for export in catalog.members.get(ns, ()):
                short = export.name.rpartition(".")[2]
                if short in RESERVED_NAMES:
                    raise Diagnostic(f"exposure conflicts with reserved name: {export.name}", use.span)
                # A segment of a qualified name may tokenize differently when
                # exposed by itself; e.g. app.-1 is a symbol, but -1 is not.
                try:
                    token = read(short)
                except Diagnostic:
                    token = ()
                if len(token) != 1 or not isinstance(token[0], Symbol):
                    raise Diagnostic(f"cannot expose unspellable fixture name: {export.name}", use.span)
                self.exposed.setdefault(short, {})[export.name] = export

    def check_macro_names(self, definitions: Iterable[tuple[str, Span]]) -> None:
        for name, span in definitions:
            if name in self.exposed:
                names = ", ".join(sorted(self.exposed[name]))
                raise Diagnostic(f"macro {name} conflicts with exposed fixture export(s): {names}", span)

    @staticmethod
    def _namespace(node) -> Symbol:
        if not isinstance(node, Symbol) or not _path(node.name):
            raise Diagnostic("expected a namespace identifier", node.span)
        return node

    def canonical(self, name: str) -> str:
        root, dot, tail = name.partition(".")
        return self.aliases.get(root, root) + dot + tail

    def require_intrinsic(self, operator: str, source: Scalar, span: Span) -> Native:
        name, _, _ = _intrinsic_signature(operator, source)
        native = self.catalog.intrinsics.get(name)
        if native is None:
            raise Diagnostic(f"missing host fixture intrinsic binding: {name}", span)
        library = self.catalog.intrinsic_libraries.get(name)
        if library is not None and library not in self.imports:
            raise Diagnostic(f"operator {operator} requires (import {library})", span)
        return native

    def resolve(self, name: str, span: Span) -> Native | ConstantExport:
        if "." in name:
            name = self.canonical(name)
            ns = name.rpartition(".")[0]
            if ns == "type":
                raise Diagnostic(f"unknown built-in type export: {name}", span)
            if not _under(ns, self.imports):
                if _under(ns, self.catalog.namespaces):
                    raise Diagnostic(f"namespace not imported: {ns}", span)
                raise Diagnostic(f"unknown qualifier or unsupported structured field: {name}", span)
            if name in self.catalog.exports:
                return self.catalog.exports[name]
            raise Diagnostic(f"unknown fixture export: {name}", span)
        matches = self.exposed.get(name, {})
        if len(matches) == 1:
            return next(iter(matches.values()))
        if matches:
            raise Diagnostic(f"ambiguous name {name}: {', '.join(sorted(matches))}", span)
        raise Diagnostic(f"unknown or unexposed name: {name}", span)
