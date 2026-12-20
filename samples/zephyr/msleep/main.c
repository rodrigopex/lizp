#include "app.h"
#include "bvm_machine_sleeper.h"

/* This application owns the main thread exclusively. It registers no callbacks,
 * holds no application locks and co-exposes only the two pure wrappers below.
 * No other thread may access the VM, including load/results/deinit. */
static bool in_call;
static int32_t last_remaining;

int32_t app_duration(void *user, uint32_t value)
{
    (void)user;
    return bvm_cell_as_i32(value);
}

void app_remaining(void *user, int32_t value)
{
    (void)user;
    last_remaining = value;
}

static bool caller(void)
{
    /* Private call path, not a public context enum. Kernel checks and thread
     * identity supplement this audit; they do not identify callbacks. */
    return in_call;
}

static bool qualify(const struct bvm_vm_config *config)
{
    (void)config;
    /* Intentionally fail closed. Replace only after reviewing this target
     * and application against the README qualification checklist.
     * A version string or Boolean build flag alone is NOT a qualification. */
    return false;
}

static enum bvm_status application_call(uint32_t requested, uint32_t *result)
{
    struct bvm_vm *vm = &lz_vm_object_7_sleeper;
    enum bvm_status status = bvm_vm_push_u32(vm, requested);
    if (status != BVM_OK) {
        return status;
    }
    in_call = true;
    status = bvm_machine_sleeper_run();
    in_call = false;
    return status == BVM_OK ? bvm_vm_pop_u32(vm, result) : status;
}

int main(void)
{
    /* Initialized once, then immutable, alive until this thread exits after
     * deinit. Main is not a shared workqueue or a listener callback. */
    const struct bvm_zephyr_policy policy = {k_current_get(), qualify, caller};
    const struct bvm_vm_load_result initialized = bvm_machine_sleeper_init(&policy);
    if (initialized.status == BVM_ERR_ADMISSION) {
        /* Initial admission rejection leaves an initialized empty machine
         * that still holds this stack-local policy: release it first. */
        const enum bvm_status released = bvm_vm_deinit(&lz_vm_object_7_sleeper);
        return released == BVM_OK ? (int)initialized.status : (int)released;
    }
    if (initialized.status != BVM_OK) {
        return (int)initialized.status;
    }
    uint32_t result = 0;
    const enum bvm_status status = application_call(10, &result);
    const enum bvm_status deinitialized = bvm_vm_deinit(&lz_vm_object_7_sleeper);
    return status == BVM_OK && deinitialized == BVM_OK && result == 10 &&
        last_remaining == 0 ? 0 : 1;
}
