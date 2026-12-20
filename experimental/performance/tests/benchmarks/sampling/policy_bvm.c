#include "bench.h"
#include "bvm_manifest.h"
#include "sampling.h"

static const uint8_t package[] = {
#include "package.inc"
};
static struct bvm_native_authority natives[BVM_MANIFEST_NATIVE_COUNT];
static const struct bvm_native_authority *bindings[BVM_MANIFEST_NATIVE_COUNT];
/* The fixed holdout's ordinary lizpc resources.json. Admission checks them. */
static uint32_t stack[2], data[6];
static uint8_t scratch[286];
static struct bvm_verified_package verified;
static struct bvm_package_instance instance;
static bool initialized;

static bool admit(void)
{
    static const uint32_t grants[] = {11u, 12u, 13u, 21u};
    const struct bvm_package_authority authority = {
        .interface_id = BVM_MANIFEST_INTERFACE_ID,
        .entries = bvm_manifest_entries, .entry_count = BVM_MANIFEST_ENTRY_COUNT,
        .natives = natives, .native_count = BVM_MANIFEST_NATIVE_COUNT,
        .grants = grants, .grant_count = sizeof(grants) / sizeof(grants[0]),
        .package_limit = sizeof(package),
    };
    const struct bvm_package_storage storage = {
        .stack = stack, .stack_capacity = sizeof(stack) / sizeof(stack[0]),
        .data = data, .data_capacity = sizeof(data) / sizeof(data[0]),
        .bindings = bindings, .binding_capacity = BVM_MANIFEST_NATIVE_COUNT,
    };
    return bvm_manifest_bind_natives(natives, BVM_MANIFEST_NATIVE_COUNT, NULL) &&
        bvm_package_verify(&verified, package, sizeof(package), &authority, &storage,
                           scratch, sizeof(scratch)) == BVM_PACKAGE_ACCEPT &&
        bvm_package_init(&instance, &verified) == BVM_OK;
}

bool bench_run(enum sampling_step step, int32_t *status)
{
    if (!initialized) {
        initialized = admit();
    }
    /* Entry IDs are fixed in the holdout source. */
    return initialized && sampling_invoke(&instance, (uint32_t)step, status) == BVM_OK;
}
