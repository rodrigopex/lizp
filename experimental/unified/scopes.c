#include "bvm_package_internal.h"
#include <string.h>

#ifdef LZ_PLANS
/* Manifest indices select immutable firmware operations, never C addresses. */
uint32_t plan_id(uint8_t index)
{
    static const uint32_t plans[] = {
#ifndef LZ_MONITOR
        [MAKE_PLAN] = LZ_ENTER_ID,
#endif
        [COPY_PLAN] = LZ_CLONE_ID,
#ifdef LZ_TEXT
        [BUFFER_PLAN] = LZ_BUFFER_ID,
#endif
#ifdef LZ_STATE
        [ALARM_PLAN] = LZ_EVENT_ID,
#endif
    };
    return index < sizeof(plans) / sizeof(plans[0]) ? plans[index] : 0;
}
#endif

bool scope_step(struct borrows *args, uint32_t id)
{
    if (!args->local) return false;
    if (id == LZ_LEAVE_ID) {
        if (!args->depth) return false;
#ifdef LZ_TEXT
        if (args->text.live) {
            args->text = (struct text_buffer){0};
            --args->depth;
            return true;
        }
#endif
#ifdef LZ_RECORDS
        if (args->selected[args->depth - 1u].plan) {
            args->selected[--args->depth] = (struct selection){0};
            return true;
        }
#endif
#ifdef LZ_STATE
        if (args->depth == args->event_depth) {
            *args->event = (struct alarm){0};
            args->event_depth = 0;
            --args->depth;
            return true;
        }
#endif
        args->local[--args->depth] = (struct calibration){0};
        return true;
    }
#ifdef LZ_TEXT
    if (id == LZ_BUFFER_ID) {
#ifdef LZ_MONITOR
        if (args->depth != 1 || args->text.live) return false;
#else
        if (args->depth) return false;
#endif
        args->text = (struct text_buffer){.live = true};
        ++args->depth;
        return true;
    }
#endif
#ifdef LZ_STATE
    if (id == LZ_EVENT_ID) {
        if (!args->event || args->event_depth || args->depth >= LZ_LOCALS) return false;
        *args->event = (struct alarm){0};
        args->event_depth = ++args->depth;
        return true;
    }
#endif
    if (args->depth >= LZ_LOCALS ||
        (id != LZ_ENTER_ID && (id != LZ_CLONE_ID || !args->source))) return false;
    struct calibration *value = &args->local[args->depth++];
    *value = (struct calibration){0};
    if (id == LZ_CLONE_ID) *value = args->source->calibration;
    return true;
}

#ifdef LZ_MONITOR
bool verify_scopes(const struct bvm_verified_package *view, uint8_t *scratch)
{
    return verify_text(view, scratch);
}
#elif !defined(LZ_RECORDS)
/* The normal verifier already proved instruction boundaries, reachability,
 * forward-only edges, operand bounds and at least 2 * length scratch bytes.
 * The low nibble holds depth. For mixed scopes the high nibble identifies
 * the sole alarm's position (zero if absent); other lanes are calibrations. */
static bool merge(uint8_t *at, uint8_t state)
{
    if (*at != UINT8_MAX && *at != state) return false;
    *at = state;
    return true;
}

bool verify_scopes(const struct bvm_verified_package *view, uint8_t *scratch)
{
#ifdef LZ_TEXT
    if (text_section(view)[0]) return verify_text(view, scratch);
#endif
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
    const uint8_t *code = entry.code;
    memset(scratch, UINT8_MAX, entry.length);
    scratch[0] = 0;
    uint8_t peak = 0;
    for (size_t pc = 0; pc < entry.length;) {
#ifdef LZ_STATE
        uint8_t depth = scratch[pc] & 15u;
        uint8_t event = scratch[pc] >> 4;
#else
        uint8_t depth = scratch[pc];
        const uint8_t event = 0;
#endif
        const uint8_t op = code[pc];
        const size_t next = pc + bvm_instruction_width(op);
        uint32_t id = 0;
        if (op == BVM_OP_NATIVE)
            id = view->private_bindings[bvm_read_u16(code + pc + 1)]->id;
#ifdef LZ_PLANS
        else if (op == BVM_OP_ENTER) {
            id = plan_id(code[pc + 1]);
            if (!id) return false;
        } else if (op == BVM_OP_LEAVE) id = LZ_LEAVE_ID;
#elif defined(LZ_DIRECT)
        else
            id = scope_id(op);
#endif
        if (id) {
#ifdef LZ_TEXT
            if (id == LZ_BUFFER_ID || id == FORMAT_ID || id == DISPLAY_ID || id == CONSTANT_ID)
                return false;
#endif
            if (id == LZ_ENTER_ID || id == LZ_CLONE_ID) {
                if (depth >= LZ_LOCALS) return false;
                if (++depth > peak) peak = depth;
#ifdef LZ_STATE
            } else if (id == LZ_EVENT_ID) {
                if (event || depth >= LZ_LOCALS) return false;
                event = ++depth;
                if (depth > peak) peak = depth;
#endif
            } else if (id == LZ_LEAVE_ID) {
                if (!depth) return false;
#ifdef LZ_STATE
                if (depth == event) event = 0;
#endif
                --depth;
            } else if (id == LZ_PUBLISH_ID && (!depth || event == depth)) {
                return false;
            }
        } else if (op == BVM_OP_LOAD || op == BVM_OP_STORE) {
            const unsigned slot = bvm_read_u16(code + pc + 1);
            if (slot) {
                const struct place *place = &view->places[slot - 1];
                const unsigned root = place->argument;
#ifdef LZ_STATE
                if (root != STATE_ROOT && root >= 2 &&
                    (root >= 2u + depth || (place->member == EVENT_MEMBER) != (root - 1 == event)))
                    return false;
#else
                if (root >= 2u + depth) return false;
#endif
            }
        } else if (op == BVM_OP_HALT && depth) {
            return false;
        }
        const uint8_t state = (uint8_t)(depth | (event << 4));
        if ((op == BVM_OP_JZ || op == BVM_OP_JMP) &&
            !merge(&scratch[bvm_read_u16(code + pc + 1)], state)) return false;
        if (op != BVM_OP_HALT && op != BVM_OP_JMP && !merge(&scratch[next], state)) return false;
        pc = next;
    }
    unsigned expected = peak ? LZ_SCOPED + peak : 0;
#ifdef LZ_STATE
    if (view->private_slots[6] & STATE_FLAG) expected |= LZ_SCOPED | STATE_FLAG;
#endif
    return view->private_slots[6] == expected;
}
#endif
