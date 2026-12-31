"""Target-C layout for planned machines; the host never guesses ABI sizes."""

from dataclasses import dataclass


@dataclass(frozen=True)
class MemoryPlan:
    cap: int | None
    minimum_cells: int
    workloads: tuple[tuple[str, dict[str, int]], ...]
    runtime_limits: dict[str, int]


class PrivateArrays:
    """Keep declarations and pointers to the same real, typed arrays."""

    def __init__(self, prefix, planned):
        self.object = f"{prefix}_backing"
        self.planned = planned
        self.fields = []

    def array(self, lines, c_type, name, count):
        if not count:
            return "NULL"
        if self.planned:
            self.fields.append(f"    {c_type} {name}[{count}];")
            return f"{self.object}.fixed.{name}"
        lines.append(f"static {c_type} {name}[{count}];")
        return name


def memory_c(prefix, arrays, minimum_cells, shared_minimum, cap, *, compact=False):
    """Return the generated declarations, header API and VM alignment specifier."""
    upper = prefix.upper()
    backing, fixed = arrays.object, f"{prefix}_fixed"
    lines = []
    fixed_field = []
    if arrays.fields:
        lines.extend((f"struct {fixed} {{", *arrays.fields, "};"))
        fixed_field = [f"    struct {fixed} fixed;"]

    shared = f"{upper}_SHARED_SCRATCH_BYTES"
    header = [f"#define {shared} UINT32_C({shared_minimum})"]
    if cap is not None:
        budget = f"{upper}_PRIVATE_CAP_BYTES"
        header.append(f"#define {budget} UINT32_C({cap})")
        lines.append(f'_Static_assert({budget} <= SIZE_MAX, "VM :memory does not fit target size_t");')
    if cap is not None and not compact:
        # Match the real backing's prefix, alignment and tail padding. Count
        # VM metadata rounded to the backing's alignment, plus sizeof(backing).
        probe, alignment = f"{prefix}_layout", f"{upper}_ALIGN"
        room, cells = f"{upper}_ROOM", f"{upper}_CELLS"
        vm_bytes = f"{upper}_VM_BYTES"
        offset = f"offsetof(struct {probe}, cells)"
        lines.extend((
            f"struct {probe} {{", *fixed_field, "    uint32_t cells[1];", "};",
            f"#define {alignment} _Alignof(struct {probe})",
            f"#define {vm_bytes} (sizeof(struct bvm_vm) + "
            f"(({alignment} - sizeof(struct bvm_vm) % {alignment}) % {alignment}))",
            f"#define {room} ({budget} >= {vm_bytes} ? "
            f"({budget} - {vm_bytes}) / {alignment} * {alignment} : 0u)",
            f"#define {cells} ({room} > {offset} ? ({room} - {offset}) / sizeof(uint32_t) : 0u)",
            f'_Static_assert({cells} >= {minimum_cells}u, "VM :memory cannot fit private storage");',
        ))
        # On failure the diagnostic above is more useful than an invalid array.
        array_length = f"{cells} != 0u ? {cells} : 1u"
    else:
        cells = array_length = str(minimum_cells)
        vm_bytes = "sizeof(struct bvm_vm)"

    has_cells = (cap is not None and not compact) or minimum_cells != 0
    alignment_specifier = ""
    total = vm_bytes
    if has_cells or fixed_field:
        lines.extend((f"struct {backing} {{", *fixed_field))
        if has_cells:
            lines.append(f"    uint32_t cells[{array_length}];")
        lines.extend(("};", f"static struct {backing} {backing};"))
        align = f"_Alignof(struct {backing})"
        if cap is None or compact:
            vm_bytes = f"({vm_bytes} + ({align} - {vm_bytes} % {align}) % {align})"
        total = f"{vm_bytes} + sizeof({backing})"
        alignment_specifier = f"_Alignas(struct bvm_vm) _Alignas(struct {backing}) "
    if cap is not None:
        lines.append(f'_Static_assert({total} <= {budget}, "VM backing exceeds :memory");')
    lines.append(f'_Static_assert({shared} <= SIZE_MAX, "VM scratch does not fit target size_t");')

    arena = (f"BVM_VM_ARENA_INITIALIZER({backing}.cells, {shared})" if has_cells else
             f"{{.shared_minimum = {shared}}}")
    lines.append(f"static const struct bvm_vm_arena {prefix}_arena = {arena};")
    for suffix, expression in (("private_bytes", total), ("arena_cells", cells)):
        decl = f"size_t {prefix}_{suffix}(void)"
        header.append(f"{decl};")
        lines.extend((decl, "{", f"    return {expression};", "}"))
    return lines, "\n".join(header), alignment_specifier
