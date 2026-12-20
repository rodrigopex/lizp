#include "bvm_manifest.h"
#include "sampling.h"

#include <errno.h>
#include <string.h>
#include <zephyr/sys/printk.h>
#include <zephyr/ztest.h>

static const uint8_t embedded_package[] = {
#include "package.inc"
};

static const uint8_t rejected_threshold_package[] = {
#include "rejected-threshold/package.inc"
};

#define PACKAGE_CAPACITY (sizeof(embedded_package))
#define STACK_CAPACITY 2u
#define DATA_CAPACITY 2u
#define BINDING_CAPACITY ((size_t)BVM_MANIFEST_NATIVE_COUNT)
#define SCRATCH_CAPACITY 262u

static uint8_t verifier_scratch[SCRATCH_CAPACITY];
static uint32_t vm_stack[STACK_CAPACITY];
static uint32_t vm_data[DATA_CAPACITY];
static struct bvm_native_authority native_rows[BINDING_CAPACITY];
static const struct bvm_native_authority *bindings[BINDING_CAPACITY];
static struct bvm_verified_package verified;
static struct bvm_package_instance instance;
static struct sampling sample_state;
static const uint32_t grants[] = {11u, 12u, 13u, 21u};

static struct bvm_package_authority authority(void)
{
    const struct bvm_package_authority result = {
        .interface_id = BVM_MANIFEST_INTERFACE_ID,
        .entries = bvm_manifest_entries,
        .entry_count = BVM_MANIFEST_ENTRY_COUNT,
        .natives = native_rows,
        .native_count = BVM_MANIFEST_NATIVE_COUNT,
        .grants = grants,
        .grant_count = (uint16_t)(sizeof(grants) / sizeof(grants[0])),
        .package_limit = PACKAGE_CAPACITY,
    };
    return result;
}

static struct bvm_package_storage storage(size_t stack_capacity)
{
    const struct bvm_package_storage result = {
        .stack = vm_stack, .stack_capacity = stack_capacity,
        .data = vm_data, .data_capacity = DATA_CAPACITY,
        .bindings = bindings, .binding_capacity = BINDING_CAPACITY,
    };
    return result;
}

static bool bind_sample(void)
{
    void *users[BVM_MANIFEST_NATIVE_COUNT];
    for (size_t i = 0u; i < BVM_MANIFEST_NATIVE_COUNT; ++i) {
        users[i] = &sample_state;
    }
    if (!bvm_manifest_bind_natives(native_rows, BINDING_CAPACITY, users)) {
        return false;
    }
    for (size_t i = 0u; i < BINDING_CAPACITY; ++i) {
        bindings[i] = &native_rows[i];
    }
    return true;
}

static void reset_sample(void)
{
    (void)memset(&sample_state, 0, sizeof(sample_state));
    (void)memset(&verified, 0, sizeof(verified));
    (void)memset(&instance, 0, sizeof(instance));
    zassert_true(bind_sample());
}

ZTEST(bvm_setup, test_scalar_setup_admission_and_lifetimes)
{
    reset_sample();
    struct bvm_package_authority auth = authority();
    struct bvm_package_storage backing = storage(STACK_CAPACITY);
    zassert_equal(bvm_package_verify(&verified, embedded_package,
                                     sizeof(embedded_package), &auth, &backing,
                                     verifier_scratch, sizeof(verifier_scratch)),
                  BVM_PACKAGE_ACCEPT);
    zassert_equal(bvm_package_init(&instance, &verified), BVM_OK);

    int32_t app_status = INT32_MIN;
    zassert_equal(sampling_invoke(&instance, 0u, &app_status), BVM_OK);
    zassert_equal(app_status, 0);
    zassert_equal(sample_state.period_ms, 1000u);
    zassert_equal(sample_state.threshold, 35);
    zassert_true(sample_state.threshold_configured);
    zassert_true(sample_state.started);

    zassert_equal(sampling_invoke(&instance, 1u, &app_status), BVM_OK);
    zassert_equal(app_status, 0);
    zassert_equal(sample_state.period_ms, 10000u);
    zassert_equal(sampling_invoke(&instance, 2u, &app_status), BVM_OK);
    zassert_equal(app_status, 0);
    zassert_equal(sample_state.period_ms, 1000u);

    const struct bvm_package_results last_results = bvm_package_results(&instance);
    zassert_equal(last_results.count, 1u);
    app_status = 123456;
    zassert_equal(sampling_invoke(&instance, 0u, NULL), BVM_ERR_ARGUMENT);
    zassert_equal(app_status, 123456);
    zassert_equal(bvm_package_results(&instance).count, 1u);

    sample_state.fault_i32_eq_call = sample_state.i32_eq_calls + 1u;
    zassert_equal(sampling_invoke(&instance, 0u, &app_status), BVM_ERR_NATIVE_FAULT);
    zassert_equal(app_status, 123456);
    zassert_equal(bvm_package_results(&instance).count, 0u);

    reset_sample();
    auth = authority();
    backing = storage(STACK_CAPACITY);
    uint8_t incompatible[PACKAGE_CAPACITY];
    (void)memcpy(incompatible, embedded_package, sizeof(incompatible));
    /* Package v1 stores interface_id at byte offset 14. */
    incompatible[14] ^= 1u;
    zassert_equal(bvm_package_verify(&verified, incompatible, sizeof(incompatible),
                                     &auth, &backing, verifier_scratch,
                                     sizeof(verifier_scratch)),
                  BVM_PACKAGE_INTERFACE);
    zassert_equal(sample_state.calls, 0u);
    zassert_equal(sample_state.period_ms, 0u);

    (void)memset(&verified, 0, sizeof(verified));
    backing = storage(STACK_CAPACITY - 1u);
    zassert_equal(bvm_package_verify(&verified, embedded_package,
                                     sizeof(embedded_package), &auth, &backing,
                                     verifier_scratch, sizeof(verifier_scratch)),
                  BVM_PACKAGE_STACK_CAPACITY);
    zassert_equal(sample_state.calls, 0u);
    zassert_equal(sample_state.period_ms, 0u);
    zassert_false(sample_state.started);

    /* Keep the same package and registry, but withhold the equality binding. */
    struct bvm_package_authority no_eq_grant = authority();
    no_eq_grant.grant_count -= 1u;
    backing = storage(STACK_CAPACITY);
    zassert_equal(bvm_package_verify(&verified, embedded_package,
                                     sizeof(embedded_package), &no_eq_grant,
                                     &backing, verifier_scratch,
                                     sizeof(verifier_scratch)),
                  BVM_PACKAGE_CAPABILITY);
    zassert_equal(bvm_package_init(&instance, &verified), BVM_ERR_ARGUMENT);
    zassert_equal(sample_state.calls, 0u);
    zassert_equal(sample_state.i32_eq_calls, 0u);
    zassert_equal(sample_state.period_ms, 0u);
    zassert_false(sample_state.started);

    reset_sample();
    auth = authority();
    backing = storage(STACK_CAPACITY);
    zassert_equal(bvm_package_verify(&verified, rejected_threshold_package,
                                     sizeof(rejected_threshold_package), &auth, &backing,
                                     verifier_scratch, sizeof(verifier_scratch)),
                  BVM_PACKAGE_ACCEPT);
    zassert_equal(bvm_package_init(&instance, &verified), BVM_OK);
    zassert_equal(sampling_invoke(&instance, 0u, &app_status), BVM_OK);
    zassert_equal(app_status, -ERANGE);
    zassert_equal(bvm_package_results(&instance).count, 1u);
    zassert_equal(sample_state.period_ms, 1000u);
    zassert_false(sample_state.threshold_configured);
    zassert_false(sample_state.started);
    zassert_equal(sample_state.calls, 2u);
    zassert_equal(sample_state.trace[0], 11u);
    zassert_equal(sample_state.trace[1], 12u);
    printk("BVM_SETUP_ZTEST_SUCCESS\n");
}

ZTEST_SUITE(bvm_setup, NULL, NULL, NULL, NULL, NULL);
