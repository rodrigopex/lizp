#include "format.h"
#include "ascii.h"
#include "digits.h"

#include <string.h>

bool install(struct bvm_vm *vm, struct panel *panel, const uint8_t *bytes, size_t size)
{
    if (!bytes || size < 7 || size > 512 || memcmp(bytes, "ST1", 3) != 0 ||
        bytes[3] != PLAN || bytes[4] != BUFFER_BYTES || bytes[5] > MAX_LITERALS ||
        bytes[6] > MAX_OPS || (!PLAN && bytes[6] != 0)) {
        return false;
    }
    struct pool next = {.image = bytes, .count = bytes[5]};
    size_t pos = 7;
    for (size_t i = 0; i < next.count; ++i) {
        if (pos >= size) return false;
        next.literals[i] = (uint16_t)pos;
        const size_t length = bytes[pos++];
        if (length >= BUFFER_BYTES || length >= size - pos ||
            bytes[pos + length] != 0 || !ascii_payload(bytes + pos, length)) return false;
        pos += length + 1;
    }
#if PLAN
    next.length = bytes[6];
    if (next.length > size - pos) return false;
    next.operations = bytes + pos;
    for (size_t i = 0; i < next.length; ++i) {
        const uint8_t op = bytes[pos++];
        if (op >= next.count && (op < OP_LABEL || op > OP_HEX)) return false;
    }
#endif
    const struct bvm_behavior_image image = {bytes + pos, size - pos};
    if (bvm_vm_load(vm, &image).status != BVM_OK) return false;
    panel->pool = next;
    return true;
}

static void begin(struct panel *p)
{
    p->used = 0;
    p->message[0] = '\0';
    p->complete = true;
}

/* Keep the longest prefix that fits. A truncation stays sticky until begin.
 * Neither backend interprets an untrusted printf format at runtime. */
static void append(struct panel *p, const void *source, size_t length)
{
    const size_t room = sizeof(p->message) - 1u - p->used;
    if (length > room) {
        p->complete = false;
        length = room;
    }
    memcpy(p->message + p->used, source, length);
    p->used = (uint8_t)(p->used + length);
    p->message[p->used] = '\0';
}

static void literal(struct panel *p, uint32_t id)
{
    const uint8_t *record = p->pool.image + p->pool.literals[id];
    append(p, record + 1, record[0]);
}

static bool label(struct panel *p)
{
    if (!p->label) return false;
    const char *s = p->label->bytes;
    const char *end = memchr(s, 0, sizeof(p->label->bytes));
    if (!end || !ascii_payload(s, (size_t)(end - s))) return false;
    append(p, s, (size_t)(end - s));
    return true;
}

static void number(struct panel *p, uint32_t bits, enum token op)
{
    char digits[11]; /* "-2147483648", without terminator */
    const size_t first = format_digits(digits, bits, op == OP_SIGNED, op == OP_HEX ? 16u : 10u);
    append(p, digits + first, sizeof(digits) - first);
}

static int result(struct bvm_native_stack *frame, const struct panel *p)
{
    return bvm_native_push(frame, p->complete ? 1u : 0u) ? 1 : -1;
}

/* Synchronous mock display: no retention, never publish a partial message. */
int fmt_display(struct bvm_native_stack *frame, void *user)
{
    struct panel *p = user;
    if (!p->complete || p->message[p->used] != '\0') return -1;
    p->displayed = true;
    return bvm_native_push(frame, 1u) ? 1 : -1;
}

#if PLAN
int fmt_execute(struct bvm_native_stack *frame, void *user)
{
    struct panel *p = user;
    uint32_t input;
    if (!bvm_native_pop(frame, &input)) return -1;
    begin(p);
    for (size_t i = 0; i < p->pool.length && p->complete; ++i) {
        const uint8_t op = p->pool.operations[i];
        if (op < OP_LABEL) literal(p, op); /* checked at admission */
        else if (op == OP_LABEL) {
            if (!label(p)) return -1;
        } else {
            number(p, input, (enum token)op);
        }
    }
    return result(frame, p);
}
#else
int fmt_begin(struct bvm_native_stack *frame, void *user)
{
    begin(user);
    return result(frame, user);
}

int fmt_text(struct bvm_native_stack *frame, void *user)
{
    struct panel *p = user;
    uint32_t id;
    if (!bvm_native_pop(frame, &id) || id >= p->pool.count) return -1;
    literal(p, id);
    return result(frame, p);
}

int fmt_label(struct bvm_native_stack *frame, void *user)
{
    return label(user) ? result(frame, user) : -1;
}

#define FORMAT_NUMBER(name, op)                                           \
    int fmt_##name(struct bvm_native_stack *frame, void *user)             \
    {                                                                     \
        uint32_t bits;                                                    \
        if (!bvm_native_pop(frame, &bits)) return -1;                      \
        number(user, bits, op);                                           \
        return result(frame, user);                                       \
    }
FORMAT_NUMBER(signed, OP_SIGNED)
FORMAT_NUMBER(unsigned, OP_UNSIGNED)
FORMAT_NUMBER(hex, OP_HEX)
#endif
