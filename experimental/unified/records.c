#include "bvm_package_internal.h"
#include <string.h>

_Static_assert(_Generic(&((struct sensor_sample *)0)->channels,
                        struct channel (*)[CHANNEL_COUNT]: 1, default: 0), "channel array");
_Static_assert(CHANNEL_COUNT <= UINT8_MAX && LZ_LOCALS == 2, "record trial bounds");

bool bind_record(struct borrows *args, uint8_t plan, uint32_t index)
{
    if (!record_plan(plan) || index >= CHANNEL_COUNT || args->depth >= LZ_LOCALS ||
        !args->source || !args->destination) return false;
    args->selected[args->depth++] = (struct selection){plan, (uint8_t)index};
    return true;
}

struct channel *writable_channel(const struct borrows *args, unsigned lane)
{
    if (lane >= args->depth || !args->destination) return NULL;
    const struct selection selected = args->selected[lane];
    if (selected.plan != DEST_PLAN || selected.index >= CHANNEL_COUNT) return NULL;
    return &args->destination->channels[selected.index];
}

bool read_record(const struct place *p, const struct borrows *args, uint32_t *cell)
{
    const unsigned lane = p->argument - 2u;
    if (lane >= args->depth || !(p->rights & READ_FIELD)) return false;
    const struct selection selected = args->selected[lane];
    if (selected.index >= CHANNEL_COUNT) return false;
    const struct channel *channel = selected.plan == SOURCE_PLAN && args->source
        ? &args->source->channels[selected.index] : writable_channel(args, lane);
    if (!channel) return false;
    switch (p->member) {
    case RECORD_DUTY: *cell = channel->duty; break;
    case RECORD_LIMIT: *cell = channel->limit; break;
    case RECORD_ENABLED: *cell = channel->enabled; break;
    default: return false;
    }
    return true;
}

bool write_record(const struct place *p, const struct borrows *args, uint32_t cell)
{
    struct channel *channel = writable_channel(args, p->argument - 2u);
    if (!channel || p->member != RECORD_DUTY || !(p->rights & WRITE_FIELD) ||
        cell > UINT16_MAX) return false;
    channel->duty = (uint16_t)cell;
    return true;
}

/* Reuse the ordinary verifier's two bytes per code byte. Each live lane
 * records its ENTER operand position, not a pointer or a runtime index.
 * Distinct selections cannot merge, even with the same type and rights. */
static bool merge(uint8_t *target, const uint8_t sites[2])
{
    if (target[0] != UINT8_MAX) return !memcmp(target, sites, 2);
    memcpy(target, sites, 2);
    return true;
}

bool verify_scopes(const struct bvm_verified_package *view, uint8_t *scratch)
{
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
    const uint8_t *code = entry.code;
    if (entry.length > UINT8_MAX) return false;
    memset(scratch, UINT8_MAX, 2u * entry.length);
    scratch[0] = scratch[1] = 0;
    unsigned peak = 0;
    for (size_t pc = 0; pc < entry.length;) {
        uint8_t sites[] = {scratch[2 * pc], scratch[2 * pc + 1]};
        if (sites[0] == UINT8_MAX) return false;
        const unsigned depth = sites[1] ? 2u : sites[0] ? 1u : 0u;
        const uint8_t op = code[pc];
        const size_t next = pc + bvm_instruction_width(op);
        if (op == BVM_OP_ENTER) {
            const uint8_t plan = code[pc + 1];
            if (depth == LZ_LOCALS || (!record_plan(plan) && !plan_id(plan))) return false;
            sites[depth] = (uint8_t)(pc + 1);
            if (depth + 1 > peak) peak = depth + 1;
        } else if (op == BVM_OP_LEAVE) {
            if (!depth) return false;
            sites[depth - 1] = 0;
        } else if (op == BVM_OP_NATIVE) {
            const uint32_t id = view->private_bindings[bvm_read_u16(code + pc + 1)]->id;
            if (id == APPLY_ID && (!depth || code[sites[depth - 1]] != DEST_PLAN)) return false;
            if (id == LZ_PUBLISH_ID && (!depth || record_plan(code[sites[depth - 1]]))) return false;
        } else if (op == BVM_OP_LOAD || op == BVM_OP_STORE) {
            const unsigned slot = bvm_read_u16(code + pc + 1);
            if (slot && view->places[slot - 1].argument >= 2) {
                const struct place *p = &view->places[slot - 1];
                const unsigned lane = p->argument - 2u;
                if (lane >= depth) return false;
                const uint8_t plan = code[sites[lane]];
                if (record_plan(plan) != (p->member >= RECORD_DUTY) ||
                    (plan == SOURCE_PLAN && op == BVM_OP_STORE)) return false;
            }
        } else if (op == BVM_OP_HALT && depth) return false;
        if ((op == BVM_OP_JZ || op == BVM_OP_JMP) &&
            !merge(scratch + 2u * bvm_read_u16(code + pc + 1), sites)) return false;
        if (op != BVM_OP_HALT && op != BVM_OP_JMP && !merge(scratch + 2 * next, sites)) return false;
        pc = next;
    }
    return view->private_slots[6] == (peak ? LZ_SCOPED + peak : 0);
}
