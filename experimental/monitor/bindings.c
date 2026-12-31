#include "bvm_package_internal.h"
#include <string.h>

/* The manifest fixes three logical locations. The counter initializer is
 * package data, not a reference to caller storage. Validate before commit. */
bool resolve_places(struct bvm_verified_package *view)
{
    static const uint8_t expected[][PLACE_WIDTH] = {
        {BVM_LITERAL_U32, SAMPLE_TYPE, READ_FIELD, CAL_FIELD, READ_FIELD, CAL_TYPE, LZ_SCOPED | 2},
        {BVM_LITERAL_BOOL, 0, VALID_FIELD, 0, 0, BVM_LITERAL_BOOL, READ_FIELD},
        {BVM_LITERAL_I32, 0, TEMPERATURE_FIELD, 0, 0, BVM_LITERAL_I32, READ_FIELD},
    };
    if (view->private_slot_count != 4 || memcmp(view->private_slots, expected, sizeof(expected)) ||
        !text_section(view)[0] || !text_section(view)[1]) return false;
    const uint8_t *count = view->private_slots + sizeof(expected);
    if (count[0] != BVM_LITERAL_U32 || count[1] != 4 || count[6] != (READ_FIELD | WRITE_FIELD))
        return false;
    view->places[0] = (struct place){0, VALID_FIELD, READ_FIELD};
    view->places[1] = (struct place){0, TEMPERATURE_FIELD, READ_FIELD};
    view->places[2] = (struct place){4, 0, count[6]};
    return true;
}

bool read_place(const struct place *p, const struct borrows *args, uint32_t *cell)
{
    if (!args->source || !args->counter || !(p->rights & READ_FIELD)) return false;
    if (p->argument == 4) *cell = *args->counter;
    else if (p->member == VALID_FIELD) *cell = args->source->valid;
    else if (p->member == TEMPERATURE_FIELD) *cell = (uint32_t)args->source->temperature;
    else return false;
    return true;
}

bool write_place(const struct place *p, const struct borrows *args, uint32_t cell)
{
    if (p->argument != 4 || !args->counter || !(p->rights & WRITE_FIELD)) return false;
    *args->counter = cell;
    return true;
}
