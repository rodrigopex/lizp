#ifndef BVM_PACKAGE_H
#define BVM_PACKAGE_H

#include "bvm.h"
#include "bvm_isa_v0.h"

enum bvm_package_admission {
    BVM_PACKAGE_ACCEPT = 0,
    BVM_PACKAGE_CONFIGURATION,
    BVM_PACKAGE_CAPACITY,
    BVM_PACKAGE_FORMAT,
    BVM_PACKAGE_VERSION,
    BVM_PACKAGE_INTERFACE,
    BVM_PACKAGE_CAPABILITY,
    BVM_PACKAGE_DATA_CAPACITY,
    BVM_PACKAGE_BINDING_CAPACITY,
    BVM_PACKAGE_STACK_CAPACITY,
    BVM_PACKAGE_FUEL_CAPACITY,
    BVM_PACKAGE_CODE,
    BVM_PACKAGE_VERIFY_SCRATCH,
    BVM_PACKAGE_CONTROL_FLOW,
    BVM_PACKAGE_PROFILE,
    BVM_PACKAGE_STACK_SHAPE,
    BVM_PACKAGE_STACK_CLAIM,
    BVM_PACKAGE_FUEL_CLAIM,
    BVM_PACKAGE_LOCATION_CAPACITY,
    BVM_PACKAGE_LIFETIME
};

enum bvm_package_profile {
    BVM_PROFILE_THREAD = 0,
    BVM_PROFILE_INLINE = 1
};

enum bvm_native_effects {
    BVM_NATIVE_NONBLOCKING = 0,
    BVM_NATIVE_MAY_BLOCK = 1,
    BVM_NATIVE_INLINE_SAFE = 2
};

/* Trusted call-site classification, not an entry profile. The caller must
 * establish this for the actual context and the particular bound resources. */
enum bvm_call_context {
    BVM_CALL_OTHER = 0, /* Includes ISR and unsafe or unclassified callbacks. */
    BVM_CALL_THREAD,
    BVM_CALL_INLINE
};

/* types has argc + resultc bytes (BVM_LITERAL_*), each group bottom-to-top. */
struct bvm_signature {
    uint8_t argc;
    uint8_t resultc;
    const uint8_t *types;
};

struct bvm_entry_authority {
    uint32_t id;
    uint8_t profile;
    uint16_t fuel_ceiling;
    struct bvm_signature signature;
};

struct bvm_native_authority {
    uint32_t id;
    uint8_t effects;
    struct bvm_signature signature;
    bvm_native_fn_t call;
    void *user;
};

#define BVM_MSLEEP_NATIVE_ID UINT32_C(0x5a4d0001)

/* Dedicated fixed-machine v2 contract. Immutable and live through deinit.
 * NULL disables v2. The platform provisioning boundary must additionally
 * validate the reviewed wrapper identity and kernel/call-site eligibility. */
struct bvm_msleep_config {
    uint32_t sleep_native_id;
    uint32_t max_call_ms;
    uint32_t max_invocation_ms;
};

/* Trusted, instance-specific contract. Each list is sorted by strictly
 * increasing ID. A grant authorizes the corresponding binding in natives. */
struct bvm_package_authority {
    uint32_t interface_id;
    const struct bvm_entry_authority *entries;
    uint16_t entry_count;
    const struct bvm_native_authority *natives;
    uint16_t native_count;
    const uint32_t *grants;
    uint16_t grant_count;
    size_t package_limit;
};

/* Instance-private backing. Only the VM writes stack/data while the instance
 * is live; bindings is writable only during verification. */
struct bvm_package_storage {
    uint32_t *stack;
    size_t stack_capacity;
    uint32_t *data;
    size_t data_capacity;
    const struct bvm_native_authority **bindings;
    size_t binding_capacity;
};

/* Caller-allocated, library-owned representations. Do not copy or edit their
 * fields. The verifier writes a view; zero-initialize an instance before init. */
struct bvm_verified_package {
    const struct bvm_verified_package *private_verified;
    const uint8_t *private_bytes;
    const uint8_t *private_slots;
    const uint8_t *private_code;
    uint32_t *private_stack;
    uint32_t *private_data;
    const struct bvm_native_authority *const *private_bindings;
    uint16_t private_entry_count;
    uint16_t private_slot_count;
    uint16_t private_import_count;
    uint16_t private_location_count;
    const struct bvm_location_plan *private_locations;
    const struct bvm_location_config *private_lifetime_config;
    const uint8_t *private_lifetime_wire;
};

struct bvm_package_instance {
    const struct bvm_package_instance *private_instance;
    const struct bvm_verified_package *private_view;
    size_t private_result_count;
    bool private_busy;
};

/* Verify a host package, without executing it or touching its stack/data.
 * out and binding storage must be unpublished; failure leaves out invalid.
 * All spans must be live, suitably sized and (for typed arrays) aligned.
 * A zero count permits NULL. The view output, binding slots, scratch, stack,
 * data and instance must be disjoint from each other and from read-only inputs.
 * Package bytes, authority, descriptors, grants and their referenced objects
 * must stay live with unchanged bindings/authorization from verification
 * through the last use of the view. Resolved slots must not change after
 * success. The storage descriptor is not retained; its backing must remain live.
 * Scratch may be unaligned and is not retained. Neither verification nor this
 * API grants permission to admit firmware packages or external updates. */
enum bvm_package_admission bvm_package_verify(
    struct bvm_verified_package *out, const uint8_t *bytes, size_t size,
    const struct bvm_package_authority *authority,
    const struct bvm_package_storage *storage, uint8_t *scratch, size_t scratch_size);

/* Construct once on zero-initialized instance storage with an accepted view
 * and its exact provisioned buffers. One live instance per view/backing store.
 * Construction initializes data without running code; it is not activation,
 * replacement, or reset of a live instance. The view must outlive the instance. */
enum bvm_status bvm_package_init(struct bvm_package_instance *instance,
                                 const struct bvm_verified_package *view);

struct bvm_package_results {
    const uint32_t *cells;
    size_t count;
};

/* Results expire on the next nonbusy invocation attempt or instance end. */
struct bvm_package_results bvm_package_results(const struct bvm_package_instance *instance);

#endif
