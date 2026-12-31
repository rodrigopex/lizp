#ifndef ARRAY_OPS_H
#define ARRAY_OPS_H

#include "bvm_package.h"

/* Trusted descriptors are built from whole C arrays, including arrays of
 * records. Only unsigned char members are supported in this experiment. */
struct vector {
    const unsigned char *base;
    unsigned char *writable;
    size_t count;
    size_t stride;
    size_t offset;
};

static inline bool get_byte(const struct vector *v, uint32_t index, uint32_t *out)
{
    if (index >= v->count) return false;
    *out = v->base[index * v->stride + v->offset];
    return true;
}

static inline bool put_byte(const struct vector *v, uint32_t index, uint32_t value)
{
    if (!v->writable || index >= v->count || value > UINT8_MAX) return false;
    v->writable[index * v->stride + v->offset] = (unsigned char)value;
    return true;
}

int array_read(struct bvm_native_stack *frame, void *user);
int array_write(struct bvm_native_stack *frame, void *user);

#endif
