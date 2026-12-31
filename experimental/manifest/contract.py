"""Portable manifest trial: one scalar VM, exact std catalog, read-only scalar fields."""
from dataclasses import dataclass
import re

from frontends.lizp.native_build import read_source, source_overrides
from frontends.lizp.native_libraries import LIBRARIES
from frontends.lizp.options import VM_LIMITS
from frontends.lizp.reader import ListNode, Literal, Symbol, read
from frontends.lizp.trait_build import compile_trait_behavior, read_trait
from frontends.lizp.vm_build import _requirements


def name(value):
    if not re.fullmatch(r"[a-z][a-z0-9_.-]*", value):
        raise ValueError(f"invalid identifier: {value}")
    return value


def identity(value):
    if type(value) is not int or not 1 <= value <= 0xffffffff:
        raise ValueError("expected positive u32 identity")
    return value


@dataclass(frozen=True)
class Operation:
    name: str
    id: int
    args: tuple[str, ...]
    result: str
    effects: str

    @classmethod
    def from_native(cls, n):
        return cls(n.name, n.id, tuple(t.name.lower() for t in n.args),
                   n.result.name.lower() if n.result else "void",
                   n.effects.name.lower().replace("_", "-"))

    def signature(self):
        return (f"{self.name} :id {self.id} :args ({' '.join(self.args)}) "
                f":returns {self.result} :effects {self.effects}")


STD = tuple(Operation.from_native(row.native) for row in LIBRARIES["std"])


def operation(node):
    match node:
        case ListNode((Symbol("function"), Symbol(label), Symbol(":id"), Literal(number),
                       Symbol(":args"), ListNode(args), Symbol(":returns"), Symbol(result),
                       Symbol(":effects"), Symbol(effects))):
            if not all(isinstance(arg, Symbol) for arg in args):
                raise ValueError("invalid argument type")
            return Operation(name(label), identity(number), tuple(name(a.name) for a in args),
                             name(result), name(effects))
    raise ValueError("malformed function")


@dataclass(frozen=True)
class ReadField:
    owner: str
    type_id: int
    member: str
    field_id: int
    scalar: str
    getter: str


@dataclass(frozen=True)
class Contract:
    trait: str
    interface_id: int
    machine: str
    limits: dict[str, int]
    field: ReadField
    functions: tuple[Operation, ...]
    std: tuple[Operation, ...]
    version: int = 1
    package_version: int = 1
    input: str = "u32"
    result: str = "u32"
    profile: str = "thread"

    def render(self):
        f = self.field
        lines = [f"(firmware-manifest :version {self.version} :package-version {self.package_version}",
                 f"  (trait {self.trait} :id {self.interface_id} :input {self.input}"
                 f" :result {self.result} :profile {self.profile}",
                 f"    (type {f.owner} :id {f.type_id}",
                 f"      (field {f.member} :id {f.field_id} :type {f.scalar} :read {f.getter}))"]
        lines.extend(f"    (function {op.signature()})" for op in self.functions)
        lines.append("    (library std")
        lines.extend(f"      (function {op.signature()})" for op in self.std)
        lines[-1] += "))"
        lines.append(f"  (vm {self.machine} :implements {self.trait}")
        lines.extend(f"    {key} {self.limits[key]}" for key in VM_LIMITS)
        return "\n".join(lines) + "))\n"

    def compiler_trait(self):
        # Reuse the production trait validator, not a second signature resolver.
        # Placeholder symbols are never linked or emitted in the manifest.
        rows = [f"(vm-trait {self.trait} :id {self.interface_id} :input u32 :result u32 :libraries (std)"]
        rows.extend(f"  (defnative {op.signature()} :binding frame :c-function portable_{op.id})"
                    for op in self.functions)
        virtual = "manifest-trait.lizp"
        with source_overrides({virtual: "\n".join(rows) + ")\n"}):
            return read_trait(virtual)

    def compile(self, source):
        package, warnings = compile_trait_behavior(source, self.compiler_trait())
        for key, need in _requirements(package).items():
            if need > self.limits[key]:
                raise ValueError(f"{self.machine} {key}: needs {need}, has {self.limits[key]}")
        return package, warnings


def parse(text, source="firmware.manifest"):
    match read(text, source, allow_strings=False):
        case [ListNode((Symbol("firmware-manifest"), Symbol(":version"), Literal(v),
                       Symbol(":package-version"), Literal(p),
                       ListNode((Symbol("trait"), Symbol(trait), Symbol(":id"), Literal(number),
                                 Symbol(":input"), Symbol("u32"), Symbol(":result"), Symbol("u32"),
                                 Symbol(":profile"), Symbol("thread"), field, *ops,
                                 ListNode((Symbol("library"), Symbol("std"), *library)))),
                       ListNode((Symbol("vm"), Symbol(vm), Symbol(":implements"),
                                 Symbol(implements), *bounds))))] \
                if type(v) is int and type(p) is int and v == p == 1 and implements == trait:
            pass
        case _:
            raise ValueError("unsupported manifest version, package, trait or machine")
    match field:
        case ListNode((Symbol("type"), Symbol(owner), Symbol(":id"), Literal(tid),
                       ListNode((Symbol("field"), Symbol(member), Symbol(":id"), Literal(fid),
                                 Symbol(":type"), Symbol(scalar), Symbol(":read"), Symbol(getter))))):
            access = ReadField(name(owner), identity(tid), name(member), identity(fid),
                               name(scalar), name(getter))
        case _:
            raise ValueError("expected a read-only field")
    if len(bounds) != 2 * len(VM_LIMITS):
        raise ValueError("incomplete VM limits")
    limits = {}
    for key, value in zip(bounds[::2], bounds[1::2]):
        if not isinstance(key, Symbol) or key.name not in VM_LIMITS or key.name in limits:
            raise ValueError("unknown or duplicate VM limit")
        maximum, minimum = VM_LIMITS[key.name]
        if not isinstance(value, Literal) or type(value.value) is not int or not minimum <= value.value <= maximum:
            raise ValueError(f"invalid {key.name}")
        limits[key.name] = value.value
    functions = tuple(map(operation, ops))
    if not any(op.name == getter and not op.args and op.result == scalar and scalar != "void"
               for op in functions):
        raise ValueError("field requires a matching getter")
    if tuple(map(operation, library)) != STD:
        raise ValueError("std descriptor mismatch")
    contract = Contract(name(trait), identity(number), name(vm), limits, access, functions, STD)
    contract.compiler_trait()
    return contract


def load(path):
    return parse(read_source(path), str(path))
