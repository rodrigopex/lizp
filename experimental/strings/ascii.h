#ifndef EXPERIMENT_ASCII_H
#define EXPERIMENT_ASCII_H

#include <stdbool.h>
#include <stddef.h>

/* The caller checks the extent and the trailing NUL separately. */
static inline bool ascii_payload(const void *data, size_t size)
{
    const unsigned char *bytes = data;
    for (size_t i = 0; i < size; ++i)
        if (!bytes[i] || bytes[i] > 127) return false;
    return true;
}

#endif
