#include "bvm_package_internal.h"

#include <string.h>

static bool has_branch(uint8_t op)
{
    return op == BVM_OP_JMP || op == BVM_OP_JZ;
}

static bool has_fallthrough(uint8_t op)
{
    return op != BVM_OP_JMP && op != BVM_OP_HALT;
}

static bool slot_permitted(const struct bvm_verified_package *view, size_t slot,
                           size_t read_only, bool store)
{
    if (slot < view->private_slot_count) {
        return !store || slot >= read_only;
    }
    const size_t ordinal = slot - view->private_slot_count;
    const uint8_t right = store ? BVM_LOCATION_WRITE : BVM_LOCATION_READ;
    return ordinal < view->private_location_count &&
           (view->private_locations[ordinal].private_rights & right) != 0u;
}

static enum bvm_package_admission decode_all(const struct bvm_verified_package *view,
                                              size_t scratch_size)
{
    bool scratch_fits = true;
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    for (size_t i = 0; i < view->private_entry_count; ++i) {
        const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
        const size_t read_only = bvm_package_is_typed(view) ? entry.signature.argc : 0u;
        uint16_t count = 0u;
        for (size_t pc = 0; pc < entry.length; ++count) {
            const uint8_t op = entry.code[pc];
            const size_t width = bvm_instruction_width(op);
            if (width == 0u || width > entry.length - pc) {
                return BVM_PACKAGE_CODE;
            }
            const uint8_t *operand = entry.code + pc + 1u;
            if ((op == BVM_OP_PUSH && !bvm_cell_valid(operand[0], bvm_read_u32(operand + 1))) ||
                ((op == BVM_OP_LOAD || op == BVM_OP_STORE) &&
                 !slot_permitted(view, bvm_read_u16(operand), read_only, op == BVM_OP_STORE)) ||
                (op == BVM_OP_NATIVE && bvm_read_u16(operand) >= view->private_import_count)) {
                return BVM_PACKAGE_CODE;
            }
            pc += width;
        }
        if (!bvm_package_workspace_fits(scratch_size, entry.length, count, entry.stack)) {
            scratch_fits = false;
        }
    }
    return scratch_fits ? BVM_PACKAGE_ACCEPT : BVM_PACKAGE_VERIFY_SCRATCH;
}

static void store_u16(uint8_t *p, uint16_t value)
{
    p[0] = (uint8_t)value;
    p[1] = (uint8_t)(value >> 8);
}

/* Decode has proved the widths and workspace quota for this immutable slice.
 * Each map cell is byte-encoded: scratch does not require alignment. */
static uint16_t map_instructions(const struct bvm_package_entry *entry, uint8_t *map)
{
    memset(map, 0xff, (size_t)entry->length * 2u);
    uint16_t count = 0u;
    for (size_t pc = 0; pc < entry->length; pc += bvm_instruction_width(entry->code[pc])) {
        store_u16(map + 2u * pc, count++);
    }
    return count;
}

static bool valid_edges(const struct bvm_verified_package *view, uint8_t *map)
{
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    for (size_t i = 0; i < view->private_entry_count; ++i) {
        const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
        (void)map_instructions(&entry, map);
        for (size_t pc = 0; pc < entry.length;) {
            const uint8_t op = entry.code[pc];
            const size_t next = pc + bvm_instruction_width(op);
            if (has_fallthrough(op) && next == entry.length) {
                return false;
            }
            if (has_branch(op)) {
                const size_t target = bvm_read_u16(entry.code + pc + 1u);
                if (target < next || target >= entry.length ||
                    bvm_read_u16(map + 2u * target) == UINT16_MAX) {
                    return false;
                }
            }
            pc = next;
        }
    }
    return true;
}

static bool all_reachable(const struct bvm_verified_package *view, uint8_t *reachable)
{
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    for (size_t i = 0; i < view->private_entry_count; ++i) {
        const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
        memset(reachable, 0, entry.length);
        reachable[0] = 1u;
        for (size_t pc = 0; pc < entry.length;) {
            if (reachable[pc] == 0u) {
                return false;
            }
            const uint8_t op = entry.code[pc];
            const size_t next = pc + bvm_instruction_width(op);
            if (has_fallthrough(op)) {
                reachable[next] = 1u;
            }
            if (has_branch(op)) {
                reachable[bvm_read_u16(entry.code + pc + 1u)] = 1u;
            }
            pc = next;
        }
    }
    return true;
}

static bool valid_profiles(const struct bvm_verified_package *view, bool thread_only,
                            const struct bvm_msleep_config *msleep)
{
    const struct bvm_native_authority *const *bindings = view->private_bindings;
    for (size_t i = 0; i < view->private_import_count; ++i) {
        if (bindings[i]->effects == BVM_NATIVE_MAY_BLOCK &&
            (msleep == NULL || bindings[i]->id != msleep->sleep_native_id)) {
            return false;
        }
    }
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    for (size_t i = 0; i < view->private_entry_count; ++i) {
        const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
        if (msleep != NULL && (entry.id != 1u || entry.profile != BVM_PROFILE_THREAD)) {
            return false;
        }
        if (entry.profile == BVM_PROFILE_INLINE) {
            if (thread_only) {
                return false;
            }
            for (size_t pc = 0; pc < entry.length; pc += bvm_instruction_width(entry.code[pc])) {
                if (entry.code[pc] == BVM_OP_NATIVE &&
                    bindings[bvm_read_u16(entry.code + pc + 1u)]->effects != BVM_NATIVE_INLINE_SAFE) {
                    return false;
                }
            }
        }
    }
    if (msleep != NULL) {
        /* Count all decoded calls, including mutually exclusive arms.
         * Forward reachability has succeeded. No additional scratch is used. */
        uint32_t count = 0u;
        cursor = bvm_package_entries(view);
        const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
        for (size_t pc = 0; pc < entry.length; pc += bvm_instruction_width(entry.code[pc])) {
            if (entry.code[pc] == BVM_OP_NATIVE &&
                bindings[bvm_read_u16(entry.code + pc + 1u)]->id == msleep->sleep_native_id) {
                if (count == UINT32_MAX) {
                    return false;
                }
                ++count;
            }
        }
        if (count > msleep->max_invocation_ms / msleep->max_call_ms) {
            return false;
        }
    }
    return true;
}

struct flow_workspace {
    uint8_t *map;   /* Two bytes per code byte. */
    uint8_t *state; /* Four bytes per instruction: depth, then path count. */
    uint8_t *types; /* ceiling bytes per instruction. */
    uint8_t *top;   /* One mutable copy of the current type vector. */
    size_t ceiling;
};

static bool propagate(const struct flow_workspace *work, size_t target, size_t depth,
                      uint16_t path)
{
    const size_t ordinal = bvm_read_u16(work->map + 2u * target);
    uint8_t *row = work->state + 4u * ordinal;
    const uint16_t prior_depth = bvm_read_u16(row);
    if (prior_depth == UINT16_MAX) {
        store_u16(row, (uint16_t)depth);
        store_u16(row + 2, path);
        if (depth != 0u) {
            memcpy(work->types + work->ceiling * ordinal, work->top, depth);
        }
        return true;
    }
    if (prior_depth != depth ||
        (depth != 0u && memcmp(work->types + work->ceiling * ordinal, work->top, depth) != 0)) {
        return false;
    }
    if (path > bvm_read_u16(row + 2)) {
        store_u16(row + 2, path);
    }
    return true;
}

static enum bvm_package_admission transfer(const struct bvm_verified_package *view,
                                             const uint8_t *insn, const struct flow_workspace *work,
                                             size_t *depth)
{
    uint8_t pushed_type;
    switch (insn[0]) {
    case BVM_OP_PUSH:
    case BVM_OP_LOAD:
        if (*depth == work->ceiling) {
            return BVM_PACKAGE_STACK_CLAIM;
        }
        pushed_type = insn[0] == BVM_OP_PUSH ? insn[1] :
                      bvm_package_slot_type(view, bvm_read_u16(insn + 1));
        work->top[(*depth)++] = pushed_type;
        break;
    case BVM_OP_STORE:
    case BVM_OP_JZ:
    case BVM_OP_DROP: {
        const uint8_t popped_type = insn[0] == (uint8_t)BVM_OP_STORE ?
            bvm_package_slot_type(view, bvm_read_u16(insn + 1)) :
            (uint8_t)BVM_LITERAL_BOOL;
        if (*depth == 0u || (insn[0] != BVM_OP_DROP && work->top[*depth - 1u] != popped_type)) {
            return BVM_PACKAGE_STACK_SHAPE;
        }
        --*depth;
        break;
    }
    case BVM_OP_NATIVE: {
        const size_t ordinal = bvm_read_u16(insn + 1);
        const struct bvm_signature sig = view->private_bindings[ordinal]->signature;
        if (*depth < sig.argc) {
            return BVM_PACKAGE_STACK_SHAPE;
        }
        const size_t base = *depth - sig.argc;
        if (sig.argc != 0u && memcmp(work->top + base, sig.types, sig.argc) != 0) {
            return BVM_PACKAGE_STACK_SHAPE;
        }
        if (sig.resultc > work->ceiling - base) {
            return BVM_PACKAGE_STACK_CLAIM;
        }
        if (sig.resultc != 0u) {
            memcpy(work->top + base, sig.types + sig.argc, sig.resultc);
        }
        *depth = base + sig.resultc;
        break;
    }
    case BVM_OP_JMP:
        break;
    default:
        /* HALT is handled by the caller; any other opcode failed decode. */
        return BVM_PACKAGE_CODE;
    }
    return BVM_PACKAGE_ACCEPT;
}

static enum bvm_package_admission verify_shapes(const struct bvm_verified_package *view,
                                                  const struct bvm_package_entry *entry, uint8_t *scratch)
{
    const size_t argc = bvm_package_is_typed(view) ? 0u : entry->signature.argc;
    const size_t resultc = entry->signature.resultc;
    if (argc > entry->stack) {
        return BVM_PACKAGE_STACK_CLAIM;
    }

    const size_t count = map_instructions(entry, scratch);
    /* These products and the summed offsets fit by the portable quota check. */
    uint8_t *state = scratch + 2u * (size_t)entry->length;
    uint8_t *types = state + 4u * count;
    const struct flow_workspace work = {
        .map = scratch,
        .state = state,
        .types = types,
        .top = types + count * entry->stack,
        .ceiling = entry->stack,
    };
    memset(state, 0xff, 4u * count);
    if (argc != 0u) {
        memcpy(work.top, entry->signature.types, argc);
    }
    (void)propagate(&work, 0u, argc, 0u);

    size_t peak = argc;
    uint16_t longest = 0u;
    const uint8_t *row = state;
    for (size_t pc = 0, ordinal = 0; pc < entry->length; ++ordinal, row += 4) {
        /* Structural validation and forward order ensure an incoming row.
         * A path count excludes this instruction, so it is at most I - 1. */
        size_t depth = bvm_read_u16(row);
        const uint16_t path = (uint16_t)(bvm_read_u16(row + 2) + 1u);
        if (depth != 0u) {
            memcpy(work.top, types + work.ceiling * ordinal, depth);
        }
        const uint8_t *insn = entry->code + pc;
        const uint8_t op = insn[0];
        const size_t next = pc + bvm_instruction_width(op);
        if (op == BVM_OP_HALT) {
            if (depth != resultc ||
                (depth != 0u &&
                 memcmp(work.top, entry->signature.types + entry->signature.argc, depth) != 0)) {
                return BVM_PACKAGE_STACK_SHAPE;
            }
            if (path > longest) {
                longest = path;
            }
        } else {
            const enum bvm_package_admission status = transfer(view, insn, &work, &depth);
            if (status != BVM_PACKAGE_ACCEPT) {
                return status;
            }
            if (depth > peak) {
                peak = depth;
            }
            if (has_fallthrough(op) && !propagate(&work, next, depth, path)) {
                return BVM_PACKAGE_STACK_SHAPE;
            }
            if (has_branch(op)) {
                const size_t target = bvm_read_u16(insn + 1);
                if ((op != BVM_OP_JZ || target != next) &&
                    !propagate(&work, target, depth, path)) {
                    return BVM_PACKAGE_STACK_SHAPE;
                }
            }
        }
        pc = next;
    }
    if (peak != entry->stack) {
        return BVM_PACKAGE_STACK_CLAIM;
    }
    return longest == entry->fuel ? BVM_PACKAGE_ACCEPT : BVM_PACKAGE_FUEL_CLAIM;
}

enum bvm_package_admission bvm_package_verify_code(const struct bvm_verified_package *view,
                                                    uint8_t *scratch, size_t scratch_size,
                                                    bool thread_only,
                                                    const struct bvm_msleep_config *msleep)
{
    const enum bvm_package_admission decode_status = decode_all(view, scratch_size);
    if (decode_status != BVM_PACKAGE_ACCEPT) {
        return decode_status;
    }
    if (!valid_edges(view, scratch) || !all_reachable(view, scratch)) {
        return BVM_PACKAGE_CONTROL_FLOW;
    }
    if (!valid_profiles(view, thread_only, msleep)) {
        return BVM_PACKAGE_PROFILE;
    }
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    for (size_t i = 0; i < view->private_entry_count; ++i) {
        const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
        const enum bvm_package_admission status = verify_shapes(view, &entry, scratch);
        if (status != BVM_PACKAGE_ACCEPT) {
            return status;
        }
    }
    return BVM_PACKAGE_ACCEPT;
}
