"""Reviewed native struct declarations and their public, layout-free projection."""

from collections import deque
from dataclasses import dataclass
import re

from tools.bvm_package import ObjectParameter, READ, RW, Representation

from .macros import head
from .native_build import _C_KEYWORDS, _symbol, _uint, scalar_type
from .reader import Diagnostic, ListNode


_REPRS = {name.lower(): rep for name, rep in Representation.__members__.items()
          if rep is not Representation.OBJECT}
_RIGHTS = {"read": READ, "read-write": RW}
_C_TYPES = {
    Representation.BOOL: "bool", Representation.I32: "int32_t",
    Representation.U32: "uint32_t", Representation.U16: "uint16_t",
}


@dataclass(frozen=True)
class Member:
    id: int
    representation: Representation
    child: str | None
    rights: int
    c_member: str | None


@dataclass(frozen=True)
class NativeStructure:
    id: int
    members: dict[str, Member]
    c_struct: str | None


@dataclass(frozen=True)
class LoanParameter:
    type_name: str
    wire: ObjectParameter

    def annotation(self, *, authority=False):
        if authority:
            mode = "const" if self.wire.rights == READ else "mut"
            return f"({mode} {self.type_name} :id {self.wire.authority_id})"
        return f"(const {self.type_name})" if self.wire.rights == READ else self.type_name


@dataclass(frozen=True)
class LocationSchema:
    types: dict[str, NativeStructure]
    objects: tuple[LoanParameter, ...]

    def signature(self, scalars):
        ordered = list(scalars)
        for param in self.objects:
            ordered.insert(param.wire.position, param)
        return ordered


def _c_name(node, label):
    value = _symbol(node, label)
    name = node.spelling if node.spelling is not None else value
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", name, re.ASCII) or name in _C_KEYWORDS:
        raise Diagnostic(f"{label} must be a non-reserved C identifier", node.span)
    return name


def parse_schema(structures, args, *, public):
    """Parse only the v4 profile. Return the schema and the scalar projection."""
    from .trait_build import _name, _options

    if not isinstance(args, ListNode) or len(args.items) > 255:
        raise Diagnostic(":args requires a list with at most 255 parameters", args.span)
    declarations, type_ids, c_tags = {}, set(), set()
    for form in structures:
        if len(form.items) < 2:
            raise Diagnostic("native-struct requires a name", form.span)
        name = _name(form.items[1], "native struct name")
        if name in declarations or name in ("const", "mut", "field"):
            raise Diagnostic(f"duplicate or reserved native struct name: {name}", form.items[1].span)
        keys = {":id"} if public else {":id", ":c-struct"}
        opts, members = _options(form.items[2:], keys, keys, form)
        ident = _uint(opts[":id"], 0xFFFFFFFF, "type ID", 1)
        c_tag = None if public else _c_name(opts[":c-struct"], "struct tag")
        if ident in type_ids or (not public and c_tag in c_tags):
            raise Diagnostic("duplicate type ID or C struct tag", form.span)
        if not 1 <= len(members) <= 65535:
            raise Diagnostic("native-struct requires 1..65535 members", form.span)
        type_ids.add(ident)
        c_tags.add(c_tag)
        declarations[name] = (ident, c_tag, members, form.span)

    types = {}
    dependencies, parents = {}, {name: [] for name in declarations}
    for name, (ident, c_tag, rows, _) in declarations.items():
        members, ids, c_members, children = {}, set(), set(), set()
        for row in rows:
            if head(row) != "member" or len(row.items) < 2:
                raise Diagnostic("expected (member NAME :id ID :type TYPE :rights RIGHTS ...)", row.span)
            member_name = _name(row.items[1], "member name")
            keys = {":id", ":type", ":rights"}
            if not public:
                keys.add(":c-member")
            fields, extra = _options(row.items[2:], keys, keys, row)
            if extra:
                raise Diagnostic("member accepts only declared options", extra[0].span)
            member_id = _uint(fields[":id"], 0xFFFFFFFF, "member ID", 1)
            c_member = None if public else _c_name(fields[":c-member"], "C member name")
            if member_name in members or member_id in ids or (not public and c_member in c_members):
                raise Diagnostic("duplicate member name, ID or C member", row.span)
            type_name = _symbol(fields[":type"], "member representation or native structure")
            if type_name in _REPRS:
                representation, child = _REPRS[type_name], None
            elif type_name in declarations:
                representation, child = Representation.OBJECT, type_name
                children.add(child)
            else:
                raise Diagnostic(f"unknown member type: {type_name}", fields[":type"].span)
            rights = _RIGHTS.get(_symbol(fields[":rights"], "read or read-write"))
            if rights is None:
                raise Diagnostic("member :rights must be read or read-write", fields[":rights"].span)
            members[member_name] = Member(member_id, representation, child, rights, c_member)
            ids.add(member_id)
            c_members.add(c_member)
        types[name] = NativeStructure(ident, members, c_tag)
        dependencies[name] = len(children)
        for child in children:
            parents[child].append(name)
    leaves = deque(name for name, degree in dependencies.items() if not degree)
    while leaves:
        for parent in parents[leaves.popleft()]:
            dependencies[parent] -= 1
            if not dependencies[parent]:
                leaves.append(parent)
    if cycle := next((name for name, degree in dependencies.items() if degree), None):
        raise Diagnostic("native structures cannot contain a recursive member path",
                         declarations[cycle][3])

    roots, scalars, authorities = [], [], set()
    for position, node in enumerate(args.items):
        if not isinstance(node, ListNode):
            scalar_type(node)
            scalars.append(node)
            continue
        if (len(node.items) != 4 or head(node) not in ("const", "mut") or
                _symbol(node.items[2], ":id") != ":id"):
            raise Diagnostic("expected (const TYPE :id ID) or (mut TYPE :id ID)", node.span)
        name = _symbol(node.items[1], "native struct name")
        if name not in types:
            raise Diagnostic(f"unknown borrowed type: {name}", node.items[1].span)
        authority = _uint(node.items[3], 0xFFFFFFFF, "object authority ID", 1)
        if authority in authorities:
            raise Diagnostic("duplicate object authority ID", node.items[3].span)
        authorities.add(authority)
        rights = READ if head(node) == "const" else RW
        roots.append(LoanParameter(name, ObjectParameter(position, rights, authority, types[name].id)))
    if not roots:
        raise Diagnostic("native structures require at least one borrowed machine parameter", args.span)
    return LocationSchema(types, tuple(roots)), ListNode(tuple(scalars), args.span)


def public_structure_lines(schema):
    for name, typ in sorted(schema.types.items(), key=lambda pair: pair[1].id):
        yield f"  (native-struct {name} :id {typ.id}"
        for member_name, member in sorted(typ.members.items(), key=lambda pair: pair[1].id):
            target = member.child or member.representation.name.lower()
            rights = "read" if member.rights == READ else "read-write"
            yield f"    (member {member_name} :id {member.id} :type {target} :rights {rights})"
        yield "  )"


def location_c(schema, prefix, capacity):
    """Generate projections using address-of (no layout in the public contract)."""
    lines, types = [], []
    for _, typ in sorted(schema.types.items(), key=lambda pair: pair[1].id):
        table = f"{prefix}_members_{typ.id}"
        tag = f"struct {typ.c_struct}"
        lines.append(f'_Static_assert(sizeof({tag}) <= UINT16_MAX, "native object too large: {tag}");')
        members = []
        for _, member in sorted(typ.members.items(), key=lambda pair: pair[1].id):
            child = schema.types[member.child] if member.child is not None else None
            c_type = f"struct {child.c_struct}" if child else _C_TYPES[member.representation]
            ident = f"{table}_{member.id}"
            field = member.c_member
            label = f"{tag}.{field}"
            lines.extend((
                f"_Static_assert(_Generic(&((const {tag} *)0)->{field}, const {c_type} *: 1, default: 0),",
                f'               "native member type mismatch: {label}");',
                f"_Static_assert(_Alignof({tag}) >= _Alignof({c_type}) &&",
                f"               offsetof({tag}, {field}) % _Alignof({c_type}) == 0,",
                f'               "native member alignment mismatch: {label}");',
                f"static const void *{ident}_read(const void *p)",
                "{",
                f"    return &((const {tag} *)p)->{field};",
                "}",
            ))
            write = "NULL"
            if member.rights == RW:
                write = f"{ident}_write"
                lines.extend((
                    f"_Static_assert(_Generic(&(({tag} *)0)->{field}, {c_type} *: 1, default: 0),",
                    f'               "native member must be writable: {label}");',
                    f"static void *{write}(void *p)",
                    "{",
                    f"    return &(({tag} *)p)->{field};",
                    "}",
                ))
            child_id = child.id if child else 0
            members.append(f"    {{UINT32_C({member.id}), UINT32_C({child_id}), "
                           f"BVM_LOCATION_{member.representation.name}, {member.rights}, "
                           f"{ident}_read, {write}}},")
        lines.extend((f"static const struct bvm_location_member {table}[] = {{", *members, "};"))
        types.append(f"    {{UINT32_C({typ.id}), sizeof({tag}), {len(members)}, {table}}},")
    lines.extend((f"static const struct bvm_location_type {prefix}_types_of_objects[] = {{", *types, "};",
                  f"static const struct bvm_object_parameter {prefix}_object_parameters[] = {{"))
    for param in schema.objects:
        obj = param.wire
        lines.append(f"    {{UINT32_C({obj.authority_id}), UINT32_C({obj.type_id}), "
                     f"{obj.position}, {obj.rights}}},")
    lines.append("};")
    banks = [f"{prefix}_locations_{i}" if capacity else "NULL" for i in range(2)]
    if capacity:
        lines.extend(f"static struct bvm_location_plan {bank}[{capacity}];" for bank in banks)
    lines.extend((
        f"static const struct bvm_location_config {prefix}_locations = {{",
        f"    .types = {prefix}_types_of_objects, .type_count = {len(types)},",
        f"    .objects = {prefix}_object_parameters, .object_count = {len(schema.objects)},",
        f"    .banks = {{{', '.join(banks)}}}, .capacity = {capacity},",
        "};",
    ))
    return lines
