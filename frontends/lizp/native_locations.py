"""Reviewed native struct declarations and their public, layout-free projection."""

from collections import deque
from dataclasses import dataclass
import re

from tools.bvm_package import ObjectParameter, READ, RW, Representation, WRITE

from .macros import head
from .native_build import _C_KEYWORDS, _symbol, _uint, scalar_type
from .reader import Diagnostic, ListNode


_REPRS = {name.lower(): rep for name, rep in Representation.__members__.items()
          if rep is not Representation.OBJECT}
_RIGHTS = {"read": READ, "read-write": RW, "write": WRITE}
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
    extent: int = 0


@dataclass(frozen=True)
class NativeStructure:
    id: int
    members: dict[str, Member]
    c_struct: str | None
    value: str | None = None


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
    lifetime: bool = False
    indexed: bool = False
    text: bool = False

    @property
    def package_version(self):
        return 6 if self.indexed else 5 if self.lifetime else 4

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


def parse_schema(structures, args, *, public, lifetime=False, indexed=False, text=False):
    """Parse native locations and return the scalar projection of the entry."""
    from .trait_build import _name, _options

    if not isinstance(args, ListNode) or len(args.items) > 255:
        raise Diagnostic(":args requires a list with at most 255 parameters", args.span)
    declarations, type_ids, c_tags = {}, set(), set()
    for form in structures:
        if len(form.items) < 2:
            raise Diagnostic("native-struct requires a name", form.span)
        name = _name(form.items[1], "native struct name")
        if name in declarations or name in ("const", "mut", "field") or (text and name == "string-buffer"):
            raise Diagnostic(f"duplicate or reserved native struct name: {name}", form.items[1].span)
        keys = {":id"} if public else {":id", ":c-struct"}
        opts, members = _options(form.items[2:], keys | ({":value"} if lifetime else set()), keys, form)
        ident = _uint(opts[":id"], 0xFFFFFFFF, "type ID", 1)
        c_tag = None if public else _c_name(opts[":c-struct"], "struct tag")
        mode = _symbol(opts[":value"], "zero or copy") if ":value" in opts else None
        if mode not in (None, "zero", "copy"):
            raise Diagnostic(":value requires zero or copy", opts[":value"].span)
        if ident in type_ids or (not public and c_tag in c_tags):
            raise Diagnostic("duplicate type ID or C struct tag", form.span)
        if not 1 <= len(members) <= 65535:
            raise Diagnostic("native-struct requires 1..65535 members", form.span)
        type_ids.add(ident)
        c_tags.add(c_tag)
        declarations[name] = (ident, c_tag, members, form.span, mode)

    types = {}
    dependencies, parents = {}, {name: [] for name in declarations}
    for name, (ident, c_tag, rows, _, mode) in declarations.items():
        members, ids, c_members, children = {}, set(), set(), set()
        for row in rows:
            if head(row) != "member" or len(row.items) < 2:
                raise Diagnostic("expected (member NAME :id ID :type TYPE :rights RIGHTS ...)", row.span)
            member_name = _name(row.items[1], "member name")
            keys = {":id", ":type", ":rights"}
            if not public:
                keys.add(":c-member")
            fields, extra = _options(row.items[2:], keys | ({":extent"} if indexed else set()), keys, row)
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
            if rights is None or (rights == WRITE and not indexed):
                choices = "read, write or read-write" if indexed else "read or read-write"
                raise Diagnostic(f"member :rights must be {choices}", fields[":rights"].span)
            extent = _uint(fields[":extent"], 65535, "array extent", 1) if ":extent" in fields else 0
            members[member_name] = Member(member_id, representation, child, rights, c_member, extent)
            ids.add(member_id)
            c_members.add(c_member)
        types[name] = NativeStructure(ident, members, c_tag, mode)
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
    if not roots and not lifetime:
        raise Diagnostic("native structures require at least one borrowed machine parameter", args.span)
    if not types and not text:
        raise Diagnostic("native lifetime profile requires a native-struct declaration", args.span)
    return LocationSchema(types, tuple(roots), lifetime, indexed, text), ListNode(tuple(scalars), args.span)


def public_structure_lines(schema):
    for name, typ in sorted(schema.types.items(), key=lambda pair: pair[1].id):
        value = f" :value {typ.value}" if typ.value else ""
        yield f"  (native-struct {name} :id {typ.id}{value}"
        for member_name, member in sorted(typ.members.items(), key=lambda pair: pair[1].id):
            target = member.child or member.representation.name.lower()
            rights = next(name for name, bits in _RIGHTS.items() if bits == member.rights)
            extent = f" :extent {member.extent}" if member.extent else ""
            yield f"    (member {member_name} :id {member.id} :type {target}{extent} :rights {rights})"
        yield "  )"


def location_c(schema, prefix, capacity, *, storage, registers=None, natives=(), selections=0, scope_slots=0,
               text_bytes=0, text_scopes=0):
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
            pointer = f"{c_type} (*)[{member.extent}]" if member.extent else f"{c_type} *"
            lines.extend((
                f"_Static_assert(_Generic(&((const {tag} *)0)->{field}, const {pointer}: 1, default: 0),",
                f'               "native member type mismatch: {label}");',
                f"_Static_assert(_Alignof({tag}) >= _Alignof({c_type}) &&",
                f"               offsetof({tag}, {field}) % _Alignof({c_type}) == 0,",
                f'               "native member alignment mismatch: {label}");',
            ))
            if member.extent:
                # An incomplete array is compatible with T (*)[N] for
                # _Generic. Taking sizeof also requires a complete member.
                lines.extend((
                    f"_Static_assert(sizeof((({tag} *)0)->{field}) / sizeof({c_type}) == {member.extent},",
                    f'               "native array extent mismatch: {label}");',
                ))
            read = "NULL"
            if member.rights & READ:
                read = f"{ident}_read"
                lines.extend((f"static const void *{read}(const void *p)",
                              "{", f"    return &((const {tag} *)p)->{field};", "}"))
            write = "NULL"
            if member.rights & WRITE:
                write = f"{ident}_write"
                lines.extend((
                    f"_Static_assert(_Generic(&(({tag} *)0)->{field}, {pointer}: 1, default: 0),",
                    f'               "native member must be writable: {label}");',
                    f"static void *{write}(void *p)",
                    "{",
                    f"    return &(({tag} *)p)->{field};",
                    "}",
                ))
            child_id = child.id if child else 0
            stride = f"sizeof({c_type})" if member.extent else "0"
            members.append(f"    {{UINT32_C({member.id}), UINT32_C({child_id}), "
                           f"BVM_LOCATION_{member.representation.name}, {member.rights}, "
                           f"{read}, {write}, {member.extent}, {stride}}},")
        lines.extend((f"static const struct bvm_location_member {table}[] = {{", *members, "};"))
        types.append(f"    {{UINT32_C({typ.id}), sizeof({tag}), {len(members)}, {table}}},")
    type_array = "NULL"
    if types:
        type_array = f"{prefix}_types_of_objects"
        lines.extend((f"static const struct bvm_location_type {type_array}[] = {{", *types, "};"))
    object_parameters = "NULL"
    if schema.objects:
        object_parameters = f"{prefix}_object_parameters"
        lines.append(f"static const struct bvm_object_parameter {object_parameters}[] = {{")
        for param in schema.objects:
            obj = param.wire
            lines.append(f"    {{UINT32_C({obj.authority_id}), UINT32_C({obj.type_id}), "
                         f"{obj.position}, {obj.rights}}},")
        lines.append("};")
    banks = [storage.array(lines, "struct bvm_location_plan", f"{prefix}_locations_{i}", capacity)
             for i in range(2)]
    lifetime_field = []
    if schema.lifetime:
        from .native_lifetimes import lifetime_c

        lines.extend(lifetime_c(schema, prefix, registers, natives, storage, scope_slots))
        lifetime_field = [f"    .lifetimes = &{prefix}_lifetimes,"]
    if schema.indexed:
        indices = storage.array(lines, "uint16_t", f"{prefix}_indices", selections)
        lines.extend((f"static const struct bvm_index_config {prefix}_indexed = {{",
                      f"    .indices = {indices}, .capacity = {selections},", "};"))
        lifetime_field.append(f"    .indexed = &{prefix}_indexed,")
    if schema.text:
        array = storage.array(lines, "char", f"{prefix}_text_bytes", text_bytes)
        ids = sorted(n.id for n in natives if n.text_arg)
        grants = "NULL"
        if ids:
            grants = f"{prefix}_text_natives"
            lines.append(f"static const uint32_t {grants}[] = {{")
            lines.extend(f"    UINT32_C({ident})," for ident in ids)
            lines.append("};")
        lines.extend((f"static const struct bvm_text_config {prefix}_text = {{",
                      f"    .bytes = {array}, .capacity = {text_bytes}, .scope_capacity = {text_scopes},",
                      f"    .natives = {grants}, .native_count = {len(ids)},", "};"))
        lifetime_field.append(f"    .text = &{prefix}_text,")
    lines.extend((
        f"static const struct bvm_location_config {prefix}_locations = {{",
        f"    .types = {type_array}, .type_count = {len(types)},",
        f"    .objects = {object_parameters}, .object_count = {len(schema.objects)},",
        f"    .banks = {{{', '.join(banks)}}}, .capacity = {capacity},",
        *lifetime_field,
        "};",
    ))
    return lines
