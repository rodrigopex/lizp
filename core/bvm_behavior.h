#ifndef BVM_BEHAVIOR_H
#define BVM_BEHAVIOR_H

#include "bvm_package.h"

#ifdef BVM_TRUSTED_EMBEDDED
/* Internal layout for generated, firmware-linked definitions only. Each code
 * slice is the exact immutable byte sequence checked by the embedding build. */
struct bvm_linked_entry {
    uint32_t id;
    const uint8_t *code;
    uint16_t length;
    uint16_t stack_cells;
    uint8_t profile;
    uint8_t argc;
};

struct bvm_behavior_config {
    const struct bvm_linked_entry *entries;
    size_t entry_count;
    const struct bvm_native *natives;
    size_t native_count;
    uint32_t *stack;
    uint32_t *data;
    size_t data_cells;
};

struct bvm_behavior {
    const struct bvm_behavior_config *config;
    bool private_busy;
};
#else
/* Compiler-generated provisioning for a firmware-embedded package. */
struct bvm_behavior_config {
    const uint8_t *bytes;
    size_t size;
    struct bvm_package_authority authority;
    struct bvm_package_storage storage;
    uint8_t *scratch;
    size_t scratch_size;
};

/* A runnable instance of a compiled behavior. */
struct bvm_behavior {
    const struct bvm_behavior_config *config;
    /* Library-owned; zero-initialized by the generated definition. Do not copy. */
    struct bvm_verified_package private_view;
    struct bvm_package_instance private_instance;
    bool private_initialized;
};
#endif

/* Invoke default entry 0 with no arguments. Target-verified builds verify
 * and initialize the package on first use. Callers serialize access.
 * The supplied context must describe the actual caller, not the entry. */
enum bvm_status bvm_exec_inst(struct bvm_behavior *instance, enum bvm_call_context context);

/* Same lifecycle as bvm_exec_inst, but selects an entry with no arguments.
 * Use the selector from the generated behavior header. */
enum bvm_status bvm_exec_inst_entry(struct bvm_behavior *instance, enum bvm_call_context context,
                                    uint32_t entry_id);

#endif
