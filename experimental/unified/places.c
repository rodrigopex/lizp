#include "bvm_package.h"
#include "sensor.h"
#include "catalog.h"
#include <stddef.h>
#include <string.h>

/* The firmware compiler, not the behavior compiler, supplies all offsets. */
static const struct member {
    uint8_t path[3]; /* member, optional nested type and member */
    size_t offset;
} members[] = {
    {{ID_FIELD, 0, 0}, offsetof(struct sensor_sample, id)},
    {{CAL_FIELD, CAL_TYPE, SCALE_FIELD}, offsetof(struct sensor_sample, calibration.scale)},
};

_Static_assert(_Generic(&((struct sensor_sample *)0)->id, uint16_t *: 1, default: 0), "id");
_Static_assert(_Generic(&((struct sensor_sample *)0)->calibration.scale,
                        uint16_t *: 1, default: 0), "scale");

#ifdef LZ_ARRAYS
_Static_assert(_Generic(&((struct sensor_sample *)0)->history,
                        uint16_t (*)[HISTORY_COUNT]: 1, default: 0), "history shape");

/* Shared by all three lowerings. Index first, then value; return the
 * selected/stored scalar in the first cell. Never derive an unchecked address. */
bool history_access(const struct place *p, const struct borrows *args, bool store, uint32_t *cells)
{
    const uint32_t index = cells[0];
    if (!args || p->member != HISTORY_MEMBER || p->argument > 1 || index >= HISTORY_COUNT)
        return false;
    if (store) {
        if (p->argument != 1 || !args->destination || !(p->rights & WRITE_FIELD) ||
            cells[1] > UINT16_MAX) return false;
        args->destination->history[index] = (uint16_t)cells[1];
        cells[0] = cells[1];
    } else {
        const struct sensor_sample *sample = p->argument ? args->destination : args->source;
        if (!sample || !(p->rights & READ_FIELD)) return false;
        cells[0] = sample->history[index];
    }
    return true;
}
#endif

bool resolve_places(struct bvm_verified_package *view)
{
    const uint8_t roots[] = {BVM_LITERAL_U32, SAMPLE_TYPE, READ_FIELD,
                             SAMPLE_TYPE, READ_FIELD | WRITE_FIELD};
    const uint8_t *row = view->private_slots;
    if (!view->private_slot_count || view->private_slot_count > 1 + PLACE_LIMIT ||
        memcmp(row, roots, sizeof(roots))) return false;
    unsigned locals = 0;
    uint8_t mode = row[6];
#ifdef LZ_STATE
    const bool state = (mode & STATE_FLAG) != 0;
    if (state) {
        mode = (uint8_t)(mode & ~STATE_FLAG);
        if (row[5] != CAL_TYPE || mode < LZ_SCOPED || mode > LZ_SCOPED + LZ_LOCALS ||
            view->private_slot_count < 2 ||
            row[(view->private_slot_count - 1u) * PLACE_WIDTH + 1] != STATE_ROOT) return false;
    }
#endif
#ifdef LZ_SCOPED
    if (row[5] == CAL_TYPE && mode > LZ_SCOPED && mode <= LZ_SCOPED + LZ_LOCALS)
        locals = mode - LZ_SCOPED;
#elif defined(LZ_LOCALS)
    locals = row[5] == CAL_TYPE && (mode == MAKE_CAL || mode == COPY_CAL);
#endif
#ifdef LZ_STATE
    if (!state && !locals && (row[5] || mode)) return false;
#else
    if (!locals && (row[5] || mode)) return false;
#endif
    for (size_t i = 1; i < view->private_slot_count; ++i) {
        row += PLACE_WIDTH;
#ifdef LZ_TEXT
        if (!row[1] && row[2] == TEMPERATURE_FIELD) {
            if (row[0] != BVM_LITERAL_I32 || row[3] || row[4] || row[5] != BVM_LITERAL_I32 ||
                row[6] != READ_FIELD ||
                (i > 1 && memcmp(row - PLACE_WIDTH + 1, row + 1, 4) >= 0)) return false;
            view->places[i - 1] = (struct place){0, TEMPERATURE_MEMBER, READ_FIELD};
            continue;
        }
#endif
#ifdef LZ_RECORDS
        if (row[1] >= 2 && row[2] == CHANNELS_FIELD) {
            if (row[1] > 1u + locals || row[3] != CHANNEL_TYPE ||
                (i > 1 && memcmp(row - PLACE_WIDTH + 1, row + 1, 4) >= 0)) return false;
            const bool flag = row[4] == ENABLED;
            if (row[0] != (flag ? BVM_LITERAL_BOOL : BVM_LITERAL_U32) ||
                row[5] != (flag ? BVM_LITERAL_BOOL : BVM_LITERAL_U16) ||
                (!flag && row[4] != DUTY && row[4] != LIMIT) ||
                !row[6] || row[6] > (row[4] == DUTY ? 3 : 1)) return false;
            const uint8_t member = flag ? RECORD_ENABLED : row[4] == DUTY ? RECORD_DUTY : RECORD_LIMIT;
            view->places[i - 1] = (struct place){row[1], member, row[6]};
            continue;
        }
#endif
#ifdef LZ_STATE
        if (row[1] == STATE_ROOT) {
            if (!state || i + 1 != view->private_slot_count || row[0] != BVM_LITERAL_U32 ||
                row[2] != SCALE_FIELD || row[5] != BVM_LITERAL_U16 || row[6] > 3) return false;
            view->places[i - 1] = (struct place){STATE_ROOT, 0, row[6]};
            continue;
        }
#endif
        /* Require sorted unique (argument, path) and no permission escalation. */
        if (row[0] != BVM_LITERAL_U32 || row[1] > 1u + locals || row[5] != BVM_LITERAL_U16 ||
            !row[6] || row[6] > (row[1] ? READ_FIELD | WRITE_FIELD : READ_FIELD) ||
            (i > 1 && memcmp(row - PLACE_WIDTH + 1, row + 1, 4) >= 0)) return false;
#ifdef LZ_STATE
        if (row[1] >= 2 && !row[2] && !row[3] && row[4] == 1) {
            view->places[i - 1] = (struct place){row[1], EVENT_MEMBER, row[6]};
            continue;
        }
#endif
#if defined(LZ_ARRAYS) && !defined(LZ_ARRAY_NATIVE)
        if (row[1] <= 1 && row[2] == HISTORY_FIELD && row[3] == HISTORY_COUNT && !row[4]) {
            view->places[i - 1] = (struct place){row[1], HISTORY_MEMBER, row[6]};
            continue;
        }
#endif
        size_t m = 0;
        while (m < sizeof(members) / sizeof(members[0]) && memcmp(row + 2, members[m].path, 3)) ++m;
        if (m == sizeof(members) / sizeof(members[0])) return false;
        if (row[1] >= 2 && row[2] != CAL_FIELD) return false;
        view->places[i - 1] = (struct place){row[1], (uint8_t)m, row[6]};
    }
    return true;
}

#ifdef LZ_LOCALS
static uint16_t *owned_field(const struct place *p, const struct borrows *args)
{
#ifdef LZ_STATE
    if (p->argument == STATE_ROOT)
        return args->persistent ? &args->persistent->scale : NULL;
#endif
    if (!args->local) return NULL;
#ifdef LZ_SCOPED
    if (p->argument - 2 >= args->depth) return NULL;
#endif
#ifdef LZ_RECORDS
    if (args->selected[p->argument - 2].plan) return NULL;
#endif
#ifdef LZ_STATE
    if (args->event_depth == p->argument - 1)
        return p->member == EVENT_MEMBER && args->event ? &args->event->code : NULL;
    if (p->member == EVENT_MEMBER) return NULL;
#endif
    return &args->local[p->argument - 2].scale;
}
#endif

bool read_place(const struct place *p, const struct borrows *args, uint32_t *cell)
{
#ifdef LZ_TEXT
    if (p->member == TEMPERATURE_MEMBER) {
        if (!args->source) return false;
        *cell = (uint32_t)args->source->temperature;
        return true;
    }
#endif
#ifdef LZ_RECORDS
    if (p->member >= RECORD_DUTY) return read_record(p, args, cell);
#endif
#ifdef LZ_LOCALS
    if (p->argument >= 2) {
        const uint16_t *value = owned_field(p, args);
        if (!value || !(p->rights & READ_FIELD)) return false;
        *cell = *value;
        return true;
    }
#endif
    const struct sensor_sample *sample = p->argument == 0 ? args->source : args->destination;
    if (!sample || !(p->rights & READ_FIELD)) return false;
    uint16_t value;
    memcpy(&value, (const unsigned char *)sample + members[p->member].offset, sizeof(value));
    *cell = value;
    return true;
}

bool write_place(const struct place *p, const struct borrows *args, uint32_t cell)
{
    if (!(p->rights & WRITE_FIELD) || cell > UINT16_MAX) return false;
#ifdef LZ_RECORDS
    if (p->member >= RECORD_DUTY) return write_record(p, args, cell);
#endif
#ifdef LZ_LOCALS
    if (p->argument >= 2) {
        uint16_t *value = owned_field(p, args);
        if (!value) return false;
        *value = (uint16_t)cell;
        return true;
    }
#endif
    if (!args->destination || p->argument != 1) return false;
    const uint16_t value = (uint16_t)cell;
    memcpy((unsigned char *)args->destination + members[p->member].offset, &value, sizeof(value));
    return true;
}
