#ifndef BVM_LOCATIONS_H
#define BVM_LOCATIONS_H

#include "bvm.h"

enum bvm_location_right {
    BVM_LOCATION_READ = 1,
    BVM_LOCATION_WRITE = 2,
    BVM_LOCATION_RW = 3
};

enum bvm_location_repr {
    BVM_LOCATION_OBJECT = 0,
    BVM_LOCATION_BOOL = 1,
    BVM_LOCATION_I32 = 2,
    BVM_LOCATION_U32 = 3,
    BVM_LOCATION_U16 = 4
};

enum { BVM_LOCATION_MAX_DEPTH = 4 };

/* Trusted C witnesses for direct, embedded struct members only. The projection
 * must return the address of the named member of the given live parent. No
 * allocation, retention, VM calls or other effects in a projection. The
 * result has the exact declared C type (bool, int32_t, uint32_t, uint16_t,
 * or the child struct). Only RW edges have a write witness. */
struct bvm_location_member {
    uint32_t id;
    uint32_t child_type_id; /* Nonzero only for OBJECT. */
    uint8_t representation;
    uint8_t rights; /* READ or RW. */
    const void *(*read)(const void *parent);
    void *(*write)(void *parent);
};

struct bvm_location_type {
    uint32_t id;
    uint16_t size; /* Exact sizeof the C struct, 1..65535. */
    uint16_t member_count;
    const struct bvm_location_member *members; /* Strictly increasing IDs. */
};

struct bvm_object_parameter {
    uint32_t authority_id;
    uint32_t type_id;
    uint8_t position; /* In the full scalar/object signature. */
    uint8_t rights; /* READ or RW. */
};

struct bvm_object_loan {
    uint32_t type_id;
    uint8_t rights; /* Must match the parameter exactly; selects union arm. */
    union {
        const void *read;
        void *write;
    } object;
};

/* Library-owned plan backing, writable only during verification. Contains
 * firmware witnesses, never caller object addresses. Do not copy or edit. */
struct bvm_location_plan {
    const struct bvm_location_member *private_path[BVM_LOCATION_MAX_DEPTH];
    uint8_t private_depth;
    uint8_t private_object;
    uint8_t private_rights;
};

struct bvm_location_config {
    const struct bvm_location_type *types; /* Strictly increasing IDs. */
    const struct bvm_object_parameter *objects; /* Increasing positions. */
    struct bvm_location_plan *banks[2];
    size_t capacity; /* Plan slots per bank, not the sum. */
    uint16_t type_count;
    uint8_t object_count; /* At least one. Total scalar + object <= 255. */
};

#endif
