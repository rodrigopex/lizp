#ifndef BVM_PACKAGE_INTERNAL_H
#define BVM_PACKAGE_INTERNAL_H

#include "bvm_internal.h"

/* Run a prepared instance; used by bvm_exec_inst and conformance tests.
 * NULL id selects exactly ID 0. Argument cells must be live through the copy
 * and disjoint from writable VM storage. Callers serialize invocations and
 * result reads; the busy guard only rejects reentrancy. */
enum bvm_status bvm_exec_entry(struct bvm_package_instance *instance,
                               const uint32_t *id, enum bvm_call_context context,
                               const uint32_t *args, size_t argc);

/* Fixed-machine path: verified single thread body, one u32 already staged
 * on its operand stack. Preflight failures preserve results and input.
 * Caller serializes operations and consumes staged input on execution. */
enum bvm_status bvm_exec_machine(struct bvm_package_instance *instance,
                                 enum bvm_call_context context);

/* Only for a verified typed-machine view after the wrapper has checked readiness,
 * context and the entire call frame. No argument cells enter the stack. */
enum bvm_status bvm_exec_typed_machine(struct bvm_package_instance *instance,
                                       const uint32_t *args, uint32_t *result,
                                       const struct bvm_object_loan *objects);

enum {
    BVM_PACKAGE_TYPED_VERSION = 3,
    BVM_PACKAGE_LOCATIONS_VERSION = 4,
    BVM_PACKAGE_LIFETIME_VERSION = 5,
    BVM_PACKAGE_INDEXED_VERSION = 6,
    BVM_PACKAGE_MACHINE_ENTRY_ID = 1,
    BVM_PACKAGE_HEADER_SIZE = 50,
    BVM_PACKAGE_ENTRY_PREFIX = 13,
    BVM_PACKAGE_SLOT_SIZE = 5,
    BVM_PACKAGE_IMPORT_PREFIX = 7,
};

struct bvm_package_entry {
    const uint8_t *code;
    uint32_t id;
    uint16_t length;
    uint16_t stack;
    uint16_t fuel;
    uint8_t profile;
    struct bvm_signature signature;
};

struct bvm_entry_cursor {
    const uint8_t *record;
    const uint8_t *code;
};

/* Only use with a verified view. */
bool bvm_package_find_entry(const struct bvm_verified_package *view, uint32_t id,
                            struct bvm_package_entry *out);

/* Non-failing commit after successful admission and any caller checks.
 * Requires an idle (or new) instance and a verified view for its buffers. */
void bvm_package_activate_verified(struct bvm_package_instance *instance,
                                   const struct bvm_verified_package *view);

/* Host fixed-machine policy: authority supplies the exact exposed native set,
 * no entries or grants. Require one body matching the provisioned signature;
 * its wire ID is not part of the machine contract. fuel_ceiling is nonzero.
 * The authority record itself is not retained. Its native descriptors and
 * everything they reference must stay live through the last use of the view.
 * Other verification span/lifetime rules still apply. */
bool bvm_package_machine_authority_valid(const struct bvm_package_authority *authority);
/* Portable structural checks only; never dereferences a descriptor's user.
 * The trusted platform additionally establishes reviewed function identity. */
bool bvm_package_msleep_valid(const struct bvm_package_authority *authority,
                              const struct bvm_msleep_config *msleep);
/* Opted-in fixed u32 -> u32 THREAD machine. V2 additionally requires ID 1.
 * V1 keeps its original digest/profile rules even when msleep is configured.
 * Config is immutable, live and disjoint from mutable verification backing.
 * NULL preserves the original v1-only verifier. */
enum bvm_package_admission bvm_package_verify_machine_msleep(
    struct bvm_verified_package *out, const uint8_t *bytes, size_t size,
    const struct bvm_package_authority *authority,
    const struct bvm_package_storage *storage, uint8_t *scratch, size_t scratch_size,
    uint16_t fuel_ceiling, struct bvm_signature signature,
    const struct bvm_msleep_config *msleep);
enum bvm_package_admission bvm_package_verify_machine(
    struct bvm_verified_package *out, const uint8_t *bytes, size_t size,
    const struct bvm_package_authority *authority,
    const struct bvm_package_storage *storage, uint8_t *scratch, size_t scratch_size,
    uint16_t fuel_ceiling, struct bvm_signature signature);

bool bvm_package_typed_signature_valid(struct bvm_signature signature);
const struct bvm_location_type *bvm_location_find_type(const struct bvm_location_config *config,
                                                       uint32_t id);

/* VM-only admission: scratch may borrow idle cells, never active state.
 * The verifier does not access the candidate execution spans before activation. */
struct bvm_vm_verify_space {
    unsigned char *scratch;
    size_t scratch_size;
    uint_least64_t scratch_needed;
    uint32_t *cells;
    size_t cell_count;
    bool pooled;
};

enum bvm_package_admission bvm_package_verify_vm(
    struct bvm_verified_package *out, const uint8_t *bytes, size_t size,
    const struct bvm_package_authority *authority, const struct bvm_package_storage *storage,
    uint16_t fuel_ceiling, struct bvm_signature signature, const struct bvm_msleep_config *msleep,
    uint8_t version, const struct bvm_location_config *locations, unsigned int bank,
    struct bvm_vm_verify_space *space);

static inline size_t bvm_signature_size(struct bvm_signature sig)
{
    return (size_t)sig.argc + sig.resultc;
}

static inline bool bvm_package_is_typed(const struct bvm_verified_package *view)
{
    return view->private_bytes[4] == BVM_PACKAGE_TYPED_VERSION ||
           view->private_bytes[4] >= BVM_PACKAGE_LOCATIONS_VERSION;
}

static inline size_t bvm_package_instruction_width(const struct bvm_verified_package *view,
                                                    uint8_t op)
{
    return bvm_verified_width(view->private_lifetime_config != NULL, op);
}

static inline uint8_t bvm_package_slot_type(const struct bvm_verified_package *view, size_t slot)
{
    if (slot < view->private_slot_count) {
        return view->private_slots[slot * BVM_PACKAGE_SLOT_SIZE];
    }
    const struct bvm_location_plan *place = &view->private_locations[slot - view->private_slot_count];
    const uint8_t repr = place->private_path[place->private_depth - 1u]->representation;
    return repr == BVM_LOCATION_BOOL ? BVM_LITERAL_BOOL :
           repr == BVM_LOCATION_I32 ? BVM_LITERAL_I32 : BVM_LITERAL_U32;
}

static inline struct bvm_entry_cursor bvm_package_entries(const struct bvm_verified_package *view)
{
    return (struct bvm_entry_cursor){view->private_bytes + BVM_PACKAGE_HEADER_SIZE,
                                     view->private_code};
}

/* Only use after framing has validated all entry records and code slices. */
static inline struct bvm_package_entry bvm_package_next_entry(struct bvm_entry_cursor *cursor)
{
    const uint8_t *p = cursor->record;
    const struct bvm_package_entry entry = {
        .code = cursor->code,
        .id = bvm_read_u32(p),
        .length = bvm_read_u16(p + 4),
        .stack = bvm_read_u16(p + 6),
        .fuel = bvm_read_u16(p + 8),
        .profile = p[10],
        .signature = {p[11], p[12], p + BVM_PACKAGE_ENTRY_PREFIX},
    };
    cursor->record += BVM_PACKAGE_ENTRY_PREFIX + bvm_signature_size(entry.signature);
    cursor->code += entry.length;
    return entry;
}

static inline uint_least64_t bvm_package_workspace_bytes(uint16_t length, uint16_t count,
                                                        uint16_t stack)
{
    /* All wire factors fit 16 bits, and the mathematical total fits 64. */
    return 2u * (uint_least64_t)length + (uint_least64_t)count * (4u + (uint_least64_t)stack) +
           stack;
}

static inline bool bvm_package_workspace_fits(size_t capacity, uint16_t length,
                                               uint16_t count, uint16_t stack)
{
    return bvm_package_workspace_bytes(length, count, stack) <= capacity;
}

enum bvm_package_admission bvm_package_verify_code(const struct bvm_verified_package *view,
                                                    struct bvm_vm_verify_space *space,
                                                    bool thread_only,
                                                    const struct bvm_msleep_config *msleep);

#endif
