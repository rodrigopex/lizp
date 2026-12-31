#ifndef BVM_TEXT_INTERNAL_H
#define BVM_TEXT_INTERNAL_H

#include "bvm_lifetimes_internal.h"

enum { BVM_TEXT_HEADER = 5, BVM_TEXT_BUFFER = 4, BVM_TEXT_SITE = 9,
       BVM_TEXT_FORMAT = 1, BVM_TEXT_VIEW = 2, BVM_TEXT_LITERAL = 3 };

/* Only for framed v6 packages. Older profiles never have a text config. */
static inline const uint8_t *bvm_text_wire(const struct bvm_location_config *config,
                                          const uint8_t *lifetime)
{
    if (config == NULL || config->text == NULL) {
        return NULL;
    }
    const uint8_t *end = bvm_lifetime_end(lifetime);
    return bvm_read_u32(end) == 0u ? NULL : end + 4u;
}

static inline const uint8_t *bvm_text_buffer(const uint8_t *wire, size_t ordinal)
{
    return wire + BVM_TEXT_HEADER + ordinal * BVM_TEXT_BUFFER;
}

static inline const uint8_t *bvm_text_sites(const uint8_t *wire)
{
    return bvm_text_buffer(wire, bvm_read_u16(wire + 1));
}

static inline const uint8_t *bvm_text_data(const uint8_t *wire, const uint8_t *site)
{
    return bvm_text_sites(wire) + (size_t)bvm_read_u16(wire + 3) * BVM_TEXT_SITE +
           bvm_read_u16(site + 5);
}

static inline const uint8_t *bvm_find_text_site(const uint8_t *wire, size_t pc)
{
    if (wire == NULL) {
        return NULL;
    }
    const size_t count = bvm_read_u16(wire + 3);
    const uint8_t *rows = bvm_text_sites(wire);
    size_t lo = 0u, hi = count;
    while (lo < hi) {
        const size_t mid = lo + (hi - lo) / 2u;
        if (bvm_read_u16(rows + mid * BVM_TEXT_SITE) < pc) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    const uint8_t *row = rows + lo * BVM_TEXT_SITE;
    return lo < count && bvm_read_u16(row) == pc ? row : NULL;
}

static inline bool bvm_text_granted(const struct bvm_text_config *text, uint32_t id)
{
    if (text == NULL) {
        return false;
    }
    size_t lo = 0u, hi = text->native_count;
    while (lo < hi) {
        const size_t mid = lo + (hi - lo) / 2u;
        if (text->natives[mid] < id) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    return lo < text->native_count && text->natives[lo] == id;
}

#endif
