#include "bvm_package_internal.h"
#include "bvm_lifetimes_internal.h"
#include "bvm_text_internal.h"

#include <string.h>

static bool has_branch(uint8_t op)
{
    return op == BVM_OP_JMP || op == BVM_OP_JZ;
}

static bool has_fallthrough(uint8_t op)
{
    return op != BVM_OP_JMP && op != BVM_OP_HALT;
}

static uint16_t selection_for(const struct bvm_verified_package *view, size_t ordinal)
{
    return bvm_place_selection(view->private_lifetime_config, view->private_lifetime_wire,
                               view->private_location_count, ordinal);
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
           bvm_place_repr(&view->private_locations[ordinal]) != BVM_LOCATION_OBJECT &&
           (view->private_locations[ordinal].private_rights & right) != 0u;
}

static bool object_places_overlap(const struct bvm_location_plan *a,
                                  const struct bvm_location_plan *b)
{
    if (a->private_object != b->private_object) {
        return false;
    }
    for (size_t i = 0; i < a->private_depth && i < b->private_depth; ++i) {
        if (a->private_path[i] != b->private_path[i]) {
            return false;
        }
    }
    return true;
}

static bool valid_object_call(const struct bvm_verified_package *view,
                              const uint8_t *row, uint16_t ordinal)
{
    const struct bvm_location_config *config = view->private_lifetime_config;
    const struct bvm_object_native *grant = bvm_find_object_native(
        config->lifetimes, view->private_bindings[ordinal]->id);
    if (grant == NULL || row == NULL) {
        return grant == NULL && row == NULL;
    }
    if (row[4] != grant->count) {
        return false;
    }
    const uint8_t *args = bvm_call_places(view->private_lifetime_wire, row);
    for (size_t i = 0; i < grant->count; ++i) {
        const uint8_t *arg = args + BVM_OBJECT_OPERAND * i;
        const size_t index = bvm_read_u16(arg);
        const uint8_t rights = grant->args[i].rights;
        if (index >= view->private_location_count || arg[2] != grant->args[i].position ||
            arg[3] != rights) {
            return false;
        }
        const struct bvm_location_plan *place = &view->private_locations[index];
        if (bvm_place_repr(place) != BVM_LOCATION_OBJECT ||
            bvm_object_place_type(config, place) != grant->args[i].type_id ||
            (place->private_rights & rights) != rights) {
            return false;
        }
        for (size_t j = 0; j < i; ++j) {
            if ((rights == BVM_LOCATION_RW || grant->args[j].rights == BVM_LOCATION_RW) &&
                object_places_overlap(place,
                    &view->private_locations[bvm_read_u16(args + BVM_OBJECT_OPERAND * j)])) {
                return false;
            }
        }
    }
    return true;
}

static enum bvm_package_admission decode_all(const struct bvm_verified_package *view,
                                              struct bvm_vm_verify_space *space)
{
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    for (size_t i = 0; i < view->private_entry_count; ++i) {
        const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
        const size_t read_only = bvm_package_is_typed(view) ? entry.signature.argc : 0u;
        const uint8_t *wire = view->private_lifetime_wire;
        const uint8_t *call = wire == NULL ? NULL : bvm_call_records(wire);
        size_t calls_left = wire == NULL ? 0u : bvm_read_u16(wire + 4);
        const uint8_t *text = bvm_text_wire(view->private_lifetime_config, wire);
        const uint8_t *site = text == NULL ? NULL : bvm_text_sites(text);
        size_t sites_left = text == NULL ? 0u : bvm_read_u16(text + 3);
        bool call_mismatch = false;
        uint16_t count = 0u;
        for (size_t pc = 0; pc < entry.length; ++count) {
            const uint8_t op = entry.code[pc];
            const size_t width = bvm_package_instruction_width(view, op);
            if (width == 0u || width > entry.length - pc) {
                return BVM_PACKAGE_CODE;
            }
            const uint8_t *operand = entry.code + pc + 1u;
            const bool has_site = sites_left != 0u && bvm_read_u16(site) == pc;
            const bool format = op == BVM_OP_NATIVE && has_site && site[2] == BVM_TEXT_FORMAT &&
                                bvm_read_u16(operand) == UINT16_MAX;
            if ((op == BVM_OP_PUSH && !bvm_cell_valid(operand[0], bvm_read_u32(operand + 1))) ||
                ((op == BVM_OP_LOAD || op == BVM_OP_STORE) &&
                 !slot_permitted(view, bvm_read_u16(operand), read_only, op == BVM_OP_STORE)) ||
                (op == BVM_OP_NATIVE && !format && bvm_read_u16(operand) >= view->private_import_count) ||
                (op == BVM_OP_ENTER && bvm_read_u16(operand) >= bvm_read_u16(wire))) {
                return BVM_PACKAGE_CODE;
            }
            if (wire != NULL) {
                const bool has_call = calls_left != 0u && bvm_read_u16(call) == pc;
                if (!call_mismatch) {
                    call_mismatch = (has_call && (op != BVM_OP_NATIVE || format)) ||
                                    (has_site && op != BVM_OP_NATIVE);
                    if (op == BVM_OP_NATIVE && !format) {
                        const uint16_t ordinal = bvm_read_u16(operand);
                        const bool grant = bvm_text_granted(view->private_lifetime_config->text,
                                                            view->private_bindings[ordinal]->id);
                        call_mismatch = (has_site && site[2] == BVM_TEXT_FORMAT) ||
                                        has_site != grant ||
                                        !valid_object_call(view, has_call ? call : NULL, ordinal);
                    }
                }
                if (has_call) {
                    --calls_left;
                    call += BVM_OBJECT_CALL_RECORD;
                }
                /* A misplaced row must not mask a later valid call plan. */
                if (calls_left != 0u && bvm_read_u16(call) < pc + width) {
                    return BVM_PACKAGE_CODE;
                }
            }
            if (has_site) {
                --sites_left;
                site += BVM_TEXT_SITE;
            }
            if (sites_left != 0u && bvm_read_u16(site) < pc + width) {
                return BVM_PACKAGE_CODE;
            }
            pc += width;
        }
        if (calls_left != 0u || sites_left != 0u) {
            return BVM_PACKAGE_CODE;
        }
        if (call_mismatch) {
            return BVM_PACKAGE_CAPABILITY;
        }
        const uint_least64_t needed = bvm_package_workspace_bytes(entry.length, count, entry.stack);
        if (needed > space->scratch_needed) {
            space->scratch_needed = needed;
        }
    }
    return space->scratch_needed <= space->scratch_size ? BVM_PACKAGE_ACCEPT : BVM_PACKAGE_VERIFY_SCRATCH;
}

/* Idle uint32_t cells may back scratch. Use character access to their bytes. */
static uint16_t read_scratch_u16(const unsigned char *p)
{
    return (uint16_t)((uint16_t)p[0] | (uint16_t)((uint16_t)p[1] << 8));
}

static void store_u16(unsigned char *p, uint16_t value)
{
    p[0] = (uint8_t)value;
    p[1] = (uint8_t)(value >> 8);
}

/* Decode has proved the widths and workspace quota for this immutable slice.
 * Each map cell is byte-encoded: scratch does not require alignment. */
static uint16_t map_instructions(const struct bvm_verified_package *view,
                                 const struct bvm_package_entry *entry, unsigned char *map)
{
    memset(map, 0xff, (size_t)entry->length * 2u);
    uint16_t count = 0u;
    for (size_t pc = 0; pc < entry->length;
         pc += bvm_package_instruction_width(view, entry->code[pc])) {
        store_u16(map + 2u * pc, count++);
    }
    return count;
}

static bool valid_edges(const struct bvm_verified_package *view, unsigned char *map)
{
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    for (size_t i = 0; i < view->private_entry_count; ++i) {
        const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
        (void)map_instructions(view, &entry, map);
        for (size_t pc = 0; pc < entry.length;) {
            const uint8_t op = entry.code[pc];
            const size_t next = pc + bvm_package_instruction_width(view, op);
            if (has_fallthrough(op) && next == entry.length) {
                return false;
            }
            if (has_branch(op)) {
                const size_t target = bvm_read_u16(entry.code + pc + 1u);
                if (target < next || target >= entry.length ||
                    read_scratch_u16(map + 2u * target) == UINT16_MAX) {
                    return false;
                }
            }
            pc = next;
        }
    }
    return true;
}

static bool all_reachable(const struct bvm_verified_package *view, unsigned char *reachable)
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
            const size_t next = pc + bvm_package_instruction_width(view, op);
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
    unsigned char *map;   /* Two bytes per code byte. */
    unsigned char *state; /* Four bytes per instruction: depth, then path count. */
    unsigned char *types; /* ceiling bytes per instruction. */
    unsigned char *top;   /* One mutable copy of the current type vector. */
    size_t ceiling;
};

static bool propagate(const struct flow_workspace *work, size_t target, size_t depth,
                      uint16_t path)
{
    const size_t ordinal = read_scratch_u16(work->map + 2u * target);
    unsigned char *row = work->state + 4u * ordinal;
    const uint16_t prior_depth = read_scratch_u16(row);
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
    if (path > read_scratch_u16(row + 2)) {
        store_u16(row + 2, path);
    }
    return true;
}

static enum bvm_package_admission transfer(const struct bvm_verified_package *view,
                                             const uint8_t *insn, const struct flow_workspace *work,
                                             size_t *depth, const uint8_t *text, size_t pc)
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
        static const uint8_t bool_type = BVM_LITERAL_BOOL;
        const uint8_t *plan = ordinal == UINT16_MAX ?
                              bvm_text_data(text, bvm_find_text_site(text, pc)) : NULL;
        const struct bvm_signature sig = plan != NULL ?
            (struct bvm_signature){plan[0], 1u, plan + 1u} :
            view->private_bindings[ordinal]->signature;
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
            memcpy(work->top + base, plan != NULL ? &bool_type : sig.types + sig.argc, sig.resultc);
        }
        *depth = base + sig.resultc;
        break;
    }
    case BVM_OP_JMP:
    case BVM_OP_LEAVE:
        break;
    case BVM_OP_ENTER: {
        const uint8_t *plan = bvm_enter_record(view->private_lifetime_wire, bvm_read_u16(insn + 1));
        if (bvm_read_u16(plan) != UINT16_MAX && selection_for(view, bvm_read_u16(plan)) != 0u) {
            if (*depth == 0u || work->top[*depth - 1u] != BVM_LITERAL_U32) {
                return BVM_PACKAGE_STACK_SHAPE;
            }
            --*depth;
        }
        break;
    }
    default:
        /* HALT is handled by the caller; any other opcode failed decode. */
        return BVM_PACKAGE_CODE;
    }
    return BVM_PACKAGE_ACCEPT;
}

static enum bvm_package_admission verify_shapes(const struct bvm_verified_package *view,
                                                  const struct bvm_package_entry *entry,
                                                  unsigned char *scratch)
{
    const size_t argc = bvm_package_is_typed(view) ? 0u : entry->signature.argc;
    const size_t resultc = entry->signature.resultc;
    if (argc > entry->stack) {
        return BVM_PACKAGE_STACK_CLAIM;
    }

    const size_t count = map_instructions(view, entry, scratch);
    const uint8_t *text = bvm_text_wire(view->private_lifetime_config, view->private_lifetime_wire);
    /* These products and the summed offsets fit by the portable quota check. */
    unsigned char *state = scratch + 2u * (size_t)entry->length;
    unsigned char *types = state + 4u * count;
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
    const unsigned char *row = state;
    for (size_t pc = 0, ordinal = 0; pc < entry->length; ++ordinal, row += 4) {
        /* Structural validation and forward order ensure an incoming row.
         * A path count excludes this instruction, so it is at most I - 1. */
        size_t depth = read_scratch_u16(row);
        const uint16_t path = (uint16_t)(read_scratch_u16(row + 2) + 1u);
        if (depth != 0u) {
            memcpy(work.top, types + work.ceiling * ordinal, depth);
        }
        const uint8_t *insn = entry->code + pc;
        const uint8_t op = insn[0];
        const size_t next = pc + bvm_package_instruction_width(view, op);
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
            const enum bvm_package_admission status = transfer(view, insn, &work, &depth, text, pc);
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

/* Forward-only flow means an ENTER site has exactly one verified parent.
 * Keep the incoming site + 1 per instruction start; zero is the empty stack.
 * Parent links live at the first operand byte of ENTER, which cannot be an
 * edge target after structural verification. This reuses the 2*L map. */
static bool propagate_origin(unsigned char *origins, size_t target, uint16_t top)
{
    unsigned char *p = origins + 2u * target;
    const uint16_t prior = read_scratch_u16(p);
    if (prior == UINT16_MAX) {
        store_u16(p, top);
        return true;
    }
    return prior == top;
}

static const struct bvm_location_plan *active_place(
    const struct bvm_verified_package *view, const uint8_t *code, const unsigned char *origins,
    uint16_t top, const struct bvm_location_plan *place, uint16_t selection)
{
    const uint8_t *wire = view->private_lifetime_wire;
    for (; top != 0u; top = read_scratch_u16(origins + 2u * top)) {
        const uint8_t *enter = bvm_enter_record(wire, bvm_read_u16(code + top));
        const size_t dest = bvm_read_u16(enter);
        if (dest == UINT16_MAX) {
            continue;
        }
        const struct bvm_location_plan *active = &view->private_locations[dest];
        if (selection_for(view, dest) == selection &&
            (selection != 0u || active->private_object == place->private_object)) {
            return active;
        }
    }
    return NULL;
}

static bool live_root(const struct bvm_verified_package *view, const uint8_t *code,
                      const unsigned char *origins, uint16_t top,
                      const struct bvm_location_plan *place)
{
    const struct bvm_owned_register *reg = bvm_place_register(view->private_lifetime_config, place);
    return reg == NULL || reg->persistent || active_place(view, code, origins, top, place, 0u) != NULL;
}

static bool live_place(const struct bvm_verified_package *view, const uint8_t *code,
                       const unsigned char *origins, uint16_t top, size_t place_index)
{
    const struct bvm_location_plan *place = &view->private_locations[place_index];
    const uint16_t selection = selection_for(view, place_index);
    if (selection == 0u) {
        return live_root(view, code, origins, top, place);
    }
    const struct bvm_location_plan *active = active_place(view, code, origins, top, place, selection);
    return active != NULL && bvm_same_array(active, place);
}

static bool check_text_scope(const uint8_t *wire, const uint8_t *text, const uint8_t *code,
                             const unsigned char *origins, uint16_t top, size_t ref,
                             bool entering, size_t ceiling)
{
    const uint8_t *buffer = bvm_text_buffer(text, ref);
    const size_t start = bvm_read_u16(buffer), end = start + bvm_read_u16(buffer + 2);
    size_t depth = 0u;
    for (; top != 0u; top = read_scratch_u16(origins + 2u * top)) {
        const uint8_t *plan = bvm_enter_record(wire, bvm_read_u16(code + top));
        if (bvm_read_u16(plan) != UINT16_MAX) {
            continue;
        }
        const size_t active = bvm_read_u16(plan + 2);
        if (!entering && active == ref) {
            return true;
        }
        const uint8_t *other = bvm_text_buffer(text, active);
        const size_t offset = bvm_read_u16(other);
        if (entering && start < offset + bvm_read_u16(other + 2) && offset < end) {
            return false;
        }
        ++depth;
    }
    return entering && depth < ceiling;
}

static bool verify_lifetimes(const struct bvm_verified_package *view,
                             const struct bvm_package_entry *entry, unsigned char *origins)
{
    const uint8_t *wire = view->private_lifetime_wire;
    const uint8_t *text = bvm_text_wire(view->private_lifetime_config, wire);
    const uint8_t *code = entry->code;
    const size_t capacity = view->private_lifetime_config->lifetimes->scope_capacity;
    memset(origins, 0xff, 2u * (size_t)entry->length);
    store_u16(origins, 0u);
    for (size_t pc = 0; pc < entry->length;) {
        uint16_t top = read_scratch_u16(origins + 2u * pc);
        const uint8_t op = code[pc];
        const size_t next = pc + bvm_package_instruction_width(view, op);
        if (op == BVM_OP_ENTER) {
            const uint8_t *plan = bvm_enter_record(wire, bvm_read_u16(code + pc + 1u));
            const size_t source = bvm_read_u16(plan + 2u);
            const size_t destination = bvm_read_u16(plan);
            if (destination == UINT16_MAX) {
                if (!check_text_scope(wire, text, code, origins, top, source, true,
                                      view->private_lifetime_config->text->scope_capacity)) {
                    return false;
                }
            } else {
                const struct bvm_location_plan *dest = &view->private_locations[destination];
                const uint16_t selection = selection_for(view, destination);
                const bool bad_dest = selection == 0u ?
                    live_root(view, code, origins, top, dest) :
                    !live_root(view, code, origins, top, dest) ||
                    active_place(view, code, origins, top, dest, selection) != NULL;
                if (bad_dest ||
                    (source != UINT16_MAX && !live_place(view, code, origins, top, source))) {
                    return false;
                }
            }
            size_t depth = 0u;
            for (uint16_t origin = top; origin != 0u; origin = read_scratch_u16(origins + 2u * origin)) {
                ++depth;
            }
            if (depth == capacity) {
                return false;
            }
            store_u16(origins + 2u * (pc + 1u), top);
            top = (uint16_t)(pc + 1u);
        } else if (op == BVM_OP_LEAVE) {
            if (top == 0u) {
                return false;
            }
            top = read_scratch_u16(origins + 2u * top);
        } else if (op == BVM_OP_HALT) {
            if (top != 0u) {
                return false;
            }
        } else if (op == BVM_OP_LOAD || op == BVM_OP_STORE) {
            const size_t slot = bvm_read_u16(code + pc + 1u);
            if (slot >= view->private_slot_count &&
                !live_place(view, code, origins, top, slot - view->private_slot_count)) {
                return false;
            }
        } else if (op == BVM_OP_NATIVE) {
            const uint8_t *site = bvm_find_text_site(text, pc);
            if (site != NULL && site[2] != BVM_TEXT_LITERAL &&
                !check_text_scope(wire, text, code, origins, top, bvm_read_u16(site + 3), false, 0u)) {
                return false;
            }
            const uint8_t *call = bvm_find_object_call(wire, pc);
            if (call != NULL) {
                const uint8_t *args = bvm_call_places(wire, call);
                for (size_t i = 0; i < call[4]; ++i) {
                    if (!live_place(view, code, origins, top, bvm_read_u16(args + BVM_OBJECT_OPERAND * i))) {
                        return false;
                    }
                }
            }
        }
        if ((has_fallthrough(op) && !propagate_origin(origins, next, top)) ||
            (has_branch(op) && !propagate_origin(origins, bvm_read_u16(code + pc + 1u), top))) {
            return false;
        }
        pc = next;
    }
    return true;
}

enum bvm_package_admission bvm_package_verify_code(const struct bvm_verified_package *view,
                                                    struct bvm_vm_verify_space *space,
                                                    bool thread_only,
                                                    const struct bvm_msleep_config *msleep)
{
    const enum bvm_package_admission decode_status = decode_all(view, space);
    if (decode_status != BVM_PACKAGE_ACCEPT) {
        return decode_status;
    }
    unsigned char *scratch = space->scratch;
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
        if (view->private_lifetime_config != NULL && !verify_lifetimes(view, &entry, scratch)) {
            return BVM_PACKAGE_LIFETIME;
        }
    }
    return BVM_PACKAGE_ACCEPT;
}
