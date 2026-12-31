"""Native lifetime contract projections and typed firmware backing."""

from tools.bvm_package import ObjectOperand, READ, RW

from .macros import head
from .native_build import _symbol, _uint
from .options import OWNED_LIMIT
from .reader import Diagnostic, ListNode


def native_args(spelling, node, schema):
    """Return scalar syntax and the independently authorized object projection."""
    if not isinstance(node, ListNode) or len(node.items) > 255:
        raise Diagnostic(":args requires a list of at most 255 parameter types", node.span)
    scalars, objects = [], []
    for i, arg in enumerate(node.items):
        if not isinstance(arg, ListNode):
            scalars.append(arg)
            continue
        if spelling.startswith("lizp.scalar."):
            raise Diagnostic("scalar intrinsics cannot take native object arguments", arg.span)
        if len(arg.items) != 2 or head(arg) not in ("const", "mut"):
            raise Diagnostic("expected (const TYPE) or (mut TYPE) native argument", arg.span)
        typ = schema.types.get(_symbol(arg.items[1], "native struct name"))
        if typ is None:
            raise Diagnostic("unknown object argument type", arg.items[1].span)
        objects.append(ObjectOperand(i, typ.id, READ if head(arg) == "const" else RW))
    return ListNode(tuple(scalars), node.span), tuple(objects)


def parse_registers(node, schema):
    if node is None:
        return {}
    if schema is None or not schema.lifetime or not isinstance(node, ListNode):
        raise Diagnostic(f"{OWNED_LIMIT} requires a package v5 list of (TYPE LOCAL PERSISTENT)", node.span)
    registers = {}
    for row in node.items:
        if not isinstance(row, ListNode) or len(row.items) != 3:
            raise Diagnostic("expected (TYPE LOCAL PERSISTENT) register count", row.span)
        name = _symbol(row.items[0], "native struct name")
        typ = schema.types.get(name)
        if typ is None or typ.value is None or typ.id in registers:
            raise Diagnostic("register type must have a unique reviewed :value declaration", row.span)
        local = _uint(row.items[1], 65535, "local count", 0)
        persistent = _uint(row.items[2], 65535, "persistent count", 0)
        registers[typ.id] = (local, persistent)
    if sum(map(sum, registers.values())) + len(schema.objects) > 65535:
        raise Diagnostic("owned registers plus borrowed roots must fit 65535", node.span)
    return registers


def require_registers(compiled, registers, schema, span):
    by_id = {typ.id: name for name, typ in schema.types.items()}
    for ident, local, persistent in compiled.report.owned_registers:
        capacity = registers.get(ident, (0, 0))
        if local > capacity[0] or persistent > capacity[1]:
            raise Diagnostic(f"{OWNED_LIMIT} for {by_id[ident]} requires "
                             f"{local} local and {persistent} persistent registers", span)


def scope_capacity(registers, selections=0, span=None, *, text_scopes=0):
    count = selections + text_scopes + sum(local for local, _ in registers.values())
    if count > 65535:
        raise Diagnostic("local registers plus selection slots and text scopes must fit 65535 scopes", span)
    return count


def lifetime_c(schema, prefix, registers, natives, storage, scopes):
    lines, reg_rows, native_rows = [], [], []
    types = {t.id: t for t in schema.types.values()}
    for ident, (local, persistent) in sorted(registers.items()):
        if not local and not persistent:
            continue
        typ = types[ident]
        name = f"{prefix}_reg_{ident}"
        tag = f"struct {typ.c_struct}"
        lines.extend((f"static void {name}_zero(void *p)", "{",
                      f"    *({tag} *)p = ({tag}){{0}};", "}"))
        op = "NULL"
        if typ.value == "copy":
            op = f"{name}_copy"
            lines.extend((f"static void {op}(void *d, const void *s)", "{",
                          f"    *({tag} *)d = *(const {tag} *)s;", "}"))
        for kind, count in ((False, local), (True, persistent)):
            if not count:
                continue
            array = f"{name}_{'persistent' if kind else 'local'}"
            array = storage.array(lines, tag, array, count)
            for i in range(count):
                reg_rows.append(f"    {{UINT32_C({ident}), {i}, {str(kind).lower()}, "
                                f"&{array}[{i}], {name}_zero, {op}}},")
    for native in sorted(natives, key=lambda n: n.id):
        if not native.object_args:
            continue
        name = f"{prefix}_native_objects_{native.id}"
        lines.append(f"static const struct bvm_native_object_arg {name}[] = {{")
        lines.extend(f"    {{UINT32_C({a.type_id}), {a.rights}, {a.position}}}," for a in native.object_args)
        lines.append("};")
        native_rows.append(f"    {{UINT32_C({native.id}), {len(native.object_args)}, {name}}},")
    register_array = scope_array = native_array = "NULL"
    if reg_rows:
        register_array = f"{prefix}_registers"
        lines.extend((f"static const struct bvm_owned_register {register_array}[] = {{", *reg_rows, "};"))
    if scopes:
        scope_array = storage.array(lines, "uint16_t", f"{prefix}_scopes", scopes)
    if native_rows:
        native_array = f"{prefix}_object_natives"
        lines.extend((f"static const struct bvm_object_native {native_array}[] = {{", *native_rows, "};"))
    lines.extend((
        f"static const struct bvm_lifetime_config {prefix}_lifetimes = {{",
        f"    .registers = {register_array}, .register_count = {len(reg_rows)},",
        f"    .scopes = {scope_array}, .scope_capacity = {scopes},",
        f"    .natives = {native_array}, .native_count = {len(native_rows)},",
        "};",
    ))
    return lines
