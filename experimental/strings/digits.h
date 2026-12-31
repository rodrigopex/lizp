#ifndef EXPERIMENT_DIGITS_H
#define EXPERIMENT_DIGITS_H

#include "bvm.h"

/* Write backwards into 11 bytes, enough for "-2147483648" without NUL.
 * The caller supplies base 10 or 16 and consumes [first, 11). */
static inline size_t format_digits(char digits[11], uint32_t bits, bool signed_value, uint32_t base)
{
    size_t first = 11;
    const bool negative = signed_value && bvm_cell_as_i32(bits) < 0;
    uint32_t n = negative ? 0u - bits : bits;
    do {
        digits[--first] = "0123456789abcdef"[n % base];
        n /= base;
    } while (n != 0u);
    if (negative) digits[--first] = '-';
    return first;
}
#endif
