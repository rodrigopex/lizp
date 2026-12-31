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
 * or the child struct), or points to the complete fixed array of that type.
 * A witness is present exactly when its right is granted. */
struct bvm_location_member {
    uint32_t id;
    uint32_t child_type_id; /* Nonzero only for OBJECT. */
    uint8_t representation;
    uint8_t rights; /* READ or RW; v6 also permits WRITE. */
    const void *(*read)(const void *parent);
    void *(*write)(void *parent);
    uint16_t extent; /* Zero for a non-array; v6 only otherwise. */
    uint16_t stride; /* sizeof(element) for an array, zero otherwise. */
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
    uint16_t private_object;
    uint8_t private_depth;
    uint8_t private_rights;
};

/* One independently declared, typed C object per register. The witnesses
 * perform typed assignment, not byte clearing/copy. They must not fail, retain
 * pointers, or call back into BVM. Register storage is private to the machine. */
struct bvm_owned_register {
    uint32_t type_id;
    uint16_t index; /* Within (type, persistent) starting at zero. */
    bool persistent;
    void *object;
    void (*zero)(void *object);
    void (*copy)(void *destination, const void *source); /* NULL denies copy. */
};

struct bvm_native_object_arg {
    uint32_t type_id;
    uint8_t rights; /* READ or RW. */
    uint8_t position; /* In the full native signature, strictly increasing. */
};

struct bvm_object_native {
    uint32_t native_id; /* The matching native has the scalar projection. */
    uint8_t count;
    const struct bvm_native_object_arg *args; /* In object argument order. */
};

struct bvm_lifetime_config {
    const struct bvm_owned_register *registers;
    uint16_t register_count;
    uint16_t *scopes; /* Private stack, one ENTER ordinal per live scope. */
    uint16_t scope_capacity;
    const struct bvm_object_native *natives; /* Increasing native IDs. */
    uint16_t native_count;
};

/* Package v6 opt-in, including when capacity is zero. Cells hold only checked
 * indices, never addresses. The caller provides private, disjoint backing. */
struct bvm_index_config {
    uint16_t *indices;
    uint16_t capacity;
};

/* Optional v6 ASCII extension. Private char storage is disjoint from every
 * other span; the sorted native IDs grant one synchronous text argument each. */
struct bvm_text_config {
    char *bytes;
    uint16_t capacity;
    uint16_t scope_capacity;
    const uint32_t *natives;
    uint16_t native_count;
};

struct bvm_location_config {
    const struct bvm_location_type *types; /* Strictly increasing IDs. */
    const struct bvm_object_parameter *objects; /* Increasing positions. */
    struct bvm_location_plan *banks[2];
    size_t capacity; /* Plan slots per bank, not the sum. */
    uint16_t type_count;
    uint8_t object_count; /* v4: at least one. Total scalar + object <= 255. */
    const struct bvm_lifetime_config *lifetimes; /* NULL for v4. */
    const struct bvm_index_config *indexed; /* NULL for v4/v5. */
    const struct bvm_text_config *text; /* NULL denies the ASCII extension. */
};

/* v5/v6 native frame only. Position is in the object projection (not scalar
 * stack order); type and requested mode must exactly match the grant. An
 * invalid access is sticky like a stack-frame error. The returned pointer is
 * valid only within this synchronous call and must not be retained. */
const void *bvm_native_read_object(struct bvm_native_stack *frame, uint8_t position,
                                   uint32_t type_id);
void *bvm_native_write_object(struct bvm_native_stack *frame, uint8_t position,
                               uint32_t type_id);

/* A NUL-terminated ASCII view valid only during this synchronous native call.
 * No mutation or retention. Calling without a text grant fails the frame. */
const char *bvm_native_read_text(struct bvm_native_stack *frame);

#endif
