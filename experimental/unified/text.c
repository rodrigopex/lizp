#include "text.h"
#include "bvm_package_internal.h"
#include "../strings/ascii.h"
#include "../strings/digits.h"
#include <string.h>

_Static_assert(_Generic(&((struct sensor_sample *)0)->temperature, int32_t *: 1, default: 0),
               "temperature must be signed i32");
_Static_assert(TEXT_CAPACITY <= UINT8_MAX, "one-byte capacity");

const uint8_t *text_section(const struct bvm_verified_package *view)
{
    return view->private_slots + view->private_slot_count * PLACE_WIDTH;
}

/* Framing already proved the entire length-prefixed section is present. */
bool validate_text(const uint8_t *section)
{
    if (!section[0]) return true;
    if (section[0] < 2 || section[1] > TEXT_CAPACITY || section[2] > TEXT_TOKENS) return false;
    const uint8_t *p = section + 3, *end = section + 1 + section[0];
    unsigned args = 0;
    size_t minimum = 0;
    for (unsigned i = 0; i < section[2]; ++i) {
        if (p == end) return false;
        const uint8_t op = *p++;
        if (op == TEXT_LITERAL) {
            if (p == end) return false;
            const size_t n = *p++;
            if (n > 127 || n >= (size_t)(end - p) || p[n] || !ascii_payload(p, n)) return false;
            minimum += n;
            p += n + 1;
        } else {
            if (args >= 2 || op != (args ? TEXT_SIGNED : TEXT_UNSIGNED)) return false;
            ++args;
            ++minimum;
        }
    }
    if (p != end) return false;
    return section[1] ? args == 2 && minimum < section[1] : !args && section[2] == 1;
}

/* One buffer and one plan per image. Use the ordinary verifier's scratch
 * after it proved forward edges, scalar types, instruction sizes and fuel. */
enum readiness { OUTSIDE, CALIBRATION, EMPTY, ATTEMPTED };

static bool join(uint8_t *target, uint8_t state)
{
    if (*target != UINT8_MAX && *target != state) return false;
    *target = state;
    return true;
}

bool verify_text(const struct bvm_verified_package *view, uint8_t *scratch)
{
    const bool buffer = text_section(view)[1] != 0;
#ifdef LZ_MONITOR
    const uint8_t parent = CALIBRATION;
    if (!buffer || view->private_slots[6] != (LZ_SCOPED | 2)) return false;
#else
    const uint8_t parent = OUTSIDE;
    if (view->private_slots[6] != (buffer ? LZ_SCOPED + 1 : 0)) return false;
#endif
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
    const uint8_t *code = entry.code;
    memset(scratch, UINT8_MAX, entry.length);
    scratch[0] = OUTSIDE;
    for (size_t pc = 0; pc < entry.length;) {
        const uint8_t op = code[pc];
        const size_t next = pc + bvm_instruction_width(op);
        uint8_t state = scratch[pc];
        if (op == BVM_OP_ENTER) {
            const uint8_t plan = code[pc + 1];
            if (buffer && state == parent && plan == BUFFER_PLAN) state = EMPTY;
#ifdef LZ_MONITOR
            else if (state == OUTSIDE && plan == COPY_PLAN) state = CALIBRATION;
#endif
            else return false;
        } else if (op == BVM_OP_LEAVE) {
            if (state == OUTSIDE) return false;
            state = state == CALIBRATION ? OUTSIDE : parent;
        } else if (op == BVM_OP_NATIVE) {
            const uint32_t id = view->private_bindings[bvm_read_u16(code + pc + 1)]->id;
            if (id == FORMAT_ID && state == EMPTY) {
                state = ATTEMPTED;
            } else {
                bool allowed = id == DISPLAY_ID && state == ATTEMPTED;
#ifdef LZ_MONITOR
                allowed |= id == ADD_ID || id == GT_ID ||
                           ((id == CALIBRATE_ID || id == ALARM_ID) && state == CALIBRATION);
#else
                allowed |= id == CONSTANT_ID && !buffer;
#endif
                if (!allowed) return false;
            }
        } else if (op == BVM_OP_LOAD || op == BVM_OP_STORE) {
            const unsigned slot = bvm_read_u16(code + pc + 1);
#ifdef LZ_MONITOR
            /* Slot zero is the private scalar ABI shim, not a Lizp input. */
            if (!slot) return false;
#else
            if (slot && view->places[slot - 1].argument >= 2) return false;
#endif
        } else if (op == BVM_OP_HALT && state != OUTSIDE) return false;
        if ((op == BVM_OP_JZ || op == BVM_OP_JMP) &&
            !join(scratch + bvm_read_u16(code + pc + 1), state)) return false;
        if (op != BVM_OP_HALT && op != BVM_OP_JMP && !join(scratch + next, state)) return false;
        pc = next;
    }
    return true;
}

int text_format(struct bvm_native_stack *frame, void *user)
{
    struct bvm_package_instance *instance = user;
    struct text_buffer *buffer = &instance->args.text;
    const uint8_t *section = text_section(instance->private_view);
    uint32_t first, second;
    if (!buffer->live || buffer->used || buffer->complete ||
        !bvm_native_pop(frame, &second) || !bvm_native_pop(frame, &first)) return -1;
    const uint8_t *p = section + 3;
    for (unsigned i = 0; i < section[2]; ++i) {
        const uint8_t op = *p++;
        char digits[11];
        const void *data;
        size_t n;
        if (op == TEXT_LITERAL) {
            n = *p++;
            data = p;
            p += n + 1;
        } else {
            const bool sign = op == TEXT_SIGNED;
            const size_t start = format_digits(digits, sign ? second : first, sign, 10);
            data = digits + start;
            n = sizeof(digits) - start;
        }
        if (buffer->used + n >= section[1]) {
            /* Never expose a partial message. */
            *buffer = (struct text_buffer){.live = true};
            return bvm_native_push(frame, 0) ? 1 : -1;
        }
        memcpy(buffer->data + buffer->used, data, n);
        buffer->used = (uint8_t)(buffer->used + n);
    }
    buffer->data[buffer->used] = '\0';
    buffer->complete = true;
    return bvm_native_push(frame, 1) ? 1 : -1;
}

int text_display(struct bvm_native_stack *frame, void *user)
{
    const struct bvm_package_instance *instance = user;
    const struct text_buffer *buffer = &instance->args.text;
    if (!buffer->live || !buffer->complete || buffer->used >= sizeof(buffer->data) ||
        buffer->data[buffer->used]) return -1;
    display_text(buffer->data, buffer->used);
    return bvm_native_push(frame, 1) ? 1 : -1;
}

int literal_display(struct bvm_native_stack *frame, void *user)
{
    const struct bvm_package_instance *instance = user;
    const uint8_t *section = text_section(instance->private_view);
    display_text((const char *)section + 5, section[4]);
    return bvm_native_push(frame, 1) ? 1 : -1;
}
