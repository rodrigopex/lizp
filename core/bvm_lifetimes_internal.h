#ifndef BVM_LIFETIMES_INTERNAL_H
#define BVM_LIFETIMES_INTERNAL_H

#include "bvm_internal.h"

enum { BVM_LIFETIME_HEADER = 8, BVM_ENTER_RECORD = 4,
       BVM_DEFAULT_RECORD = 6, BVM_OBJECT_CALL_RECORD = 5, BVM_OBJECT_OPERAND = 4 };

static inline const uint8_t *bvm_enter_record(const uint8_t *wire, size_t index)
{
    return wire + BVM_LIFETIME_HEADER + index * BVM_ENTER_RECORD;
}

static inline const uint8_t *bvm_default_records(const uint8_t *wire)
{
    return bvm_enter_record(wire, bvm_read_u16(wire));
}

static inline const uint8_t *bvm_call_records(const uint8_t *wire)
{
    return bvm_default_records(wire) + (size_t)bvm_read_u16(wire + 2) * BVM_DEFAULT_RECORD;
}

static inline const uint8_t *bvm_call_places(const uint8_t *wire, const uint8_t *row)
{
    return bvm_call_records(wire) + (size_t)bvm_read_u16(wire + 4) * BVM_OBJECT_CALL_RECORD +
           BVM_OBJECT_OPERAND * (size_t)bvm_read_u16(row + 2);
}

static inline const uint8_t *bvm_lifetime_end(const uint8_t *wire)
{
    return bvm_call_records(wire) + (size_t)bvm_read_u16(wire + 4) * BVM_OBJECT_CALL_RECORD +
           (size_t)bvm_read_u16(wire + 6) * BVM_OBJECT_OPERAND;
}

static inline const uint8_t *bvm_find_object_call(const uint8_t *wire, size_t pc)
{
    const uint8_t *rows = bvm_call_records(wire);
    const size_t count = bvm_read_u16(wire + 4);
    size_t lo = 0u, hi = count;
    while (lo < hi) {
        const size_t mid = lo + (hi - lo) / 2u;
        if (bvm_read_u16(rows + mid * BVM_OBJECT_CALL_RECORD) < pc) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    const uint8_t *row = rows + lo * BVM_OBJECT_CALL_RECORD;
    return lo < count && bvm_read_u16(row) == pc ? row : NULL;
}

static inline const struct bvm_object_native *bvm_find_object_native(
    const struct bvm_lifetime_config *life, uint32_t id)
{
    size_t lo = 0u, hi = life->native_count;
    while (lo < hi) {
        const size_t mid = lo + (hi - lo) / 2u;
        if (life->natives[mid].native_id < id) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    return lo < life->native_count && life->natives[lo].native_id == id ?
           &life->natives[lo] : NULL;
}

static inline uint8_t bvm_place_repr(const struct bvm_location_plan *place)
{
    return place->private_depth == 0u ? BVM_LOCATION_OBJECT :
           place->private_path[place->private_depth - 1u]->representation;
}

/* v6 keeps ordinal-to-cell mapping in the immutable wire, not in either
 * resolved bank. The dense table immediately precedes the lifetime header. */
static inline uint16_t bvm_place_selection(const struct bvm_location_config *config,
                                            const uint8_t *wire, size_t places, size_t place)
{
    return config->indexed == NULL ? 0u : bvm_read_u16(wire - 2u * (places - place));
}

/* Selection must name this exact array, not just a lane or element type. */
static inline bool bvm_same_array(const struct bvm_location_plan *binding,
                                  const struct bvm_location_plan *place)
{
    if (binding->private_object != place->private_object ||
        binding->private_depth > place->private_depth) {
        return false;
    }
    for (size_t i = 0; i < binding->private_depth; ++i) {
        if (binding->private_path[i] != place->private_path[i]) {
            return false;
        }
    }
    return true;
}

/* Returns NULL for a borrowed root. The place is already resolved. */
static inline const struct bvm_owned_register *bvm_place_register(
    const struct bvm_location_config *config, const struct bvm_location_plan *place)
{
    return place->private_object < config->object_count ? NULL :
           &config->lifetimes->registers[place->private_object - config->object_count];
}

static inline uint32_t bvm_object_place_type(const struct bvm_location_config *config,
                                              const struct bvm_location_plan *place)
{
    if (place->private_depth != 0u) {
        return place->private_path[place->private_depth - 1u]->child_type_id;
    }
    const struct bvm_owned_register *reg = bvm_place_register(config, place);
    return reg == NULL ? config->objects[place->private_object].type_id : reg->type_id;
}

static inline bool bvm_place_value_fits(uint8_t representation, uint32_t cell)
{
    return (representation != BVM_LOCATION_U16 || cell <= UINT16_MAX) &&
           (representation != BVM_LOCATION_BOOL || cell <= 1u);
}

#endif
