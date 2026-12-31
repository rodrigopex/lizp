#ifndef EXPERIMENT_SLOTS_H
#define EXPERIMENT_SLOTS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Firmware-owned, fixed for the life of this machine. Each bank member
 * in this experiment is a complete, single-field u32 object. */
enum field_kind { REGISTER, LIMIT, ALARM, DUTY };
struct field {
    uint8_t id;
    enum field_kind kind;
    union {
        uint32_t *word;
        const uint32_t *limit;
        bool *alarm;
        uint8_t *duty;
    } address;
    uint8_t *initialized;
};

enum { MAX_FIELDS = 8 };
struct slot_plan {
    const struct field *catalog;
    uint16_t locals;
    uint8_t index[MAX_FIELDS];
};

/* The normal interpreter already checks slot < verified slot count.
 * Admission proves that every slot past locals has a valid index. */
static inline bool load_field(const struct slot_plan *plan, size_t slot, uint32_t *value)
{
    const struct field *f = &plan->catalog[plan->index[slot - plan->locals]];
    switch (f->kind) {
    case REGISTER:
        if (!*f->initialized) return false;
        *value = *f->address.word;
        break;
    case LIMIT: *value = *f->address.limit; break;
    case ALARM: *value = *f->address.alarm; break;
    case DUTY: *value = *f->address.duty; break;
    default: return false;
    }
    return true;
}

static inline bool store_field(const struct slot_plan *plan, size_t slot, uint32_t value)
{
    const struct field *f = &plan->catalog[plan->index[slot - plan->locals]];
    switch (f->kind) {
    case REGISTER:
        *f->address.word = value;
        *f->initialized = 1;
        return true;
    case ALARM:
        if (value > 1u) return false;
        *f->address.alarm = value != 0;
        return true;
    case DUTY:
        if (value > UINT8_MAX) return false;
        *f->address.duty = (uint8_t)value;
        return true;
    default: return false;
    }
}

#endif
