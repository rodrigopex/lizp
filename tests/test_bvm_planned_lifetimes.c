#include "board_api.h"
#include "bvm_machine_planned_owned.h"
#include "bvm_vm_atomic.h"

#include <stdio.h>
#include <string.h>

#define CHECK(ok) do { if (!(ok)) { fprintf(stderr, "%d: %s\n", __LINE__, #ok); return 1; } } while (0)

static unsigned char scratch[BVM_MACHINE_PLANNED_OWNED_SHARED_SCRATCH_BYTES];
static atomic_flag group_lock = ATOMIC_FLAG_INIT;
static const struct bvm_vm_workspace group = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(scratch, group_lock);
static const uint8_t bytes[] = {
#include "replacement/package.inc"
};
static const struct bvm_behavior_image replacement = {bytes, sizeof(bytes)};
static uint8_t invalid_bytes[sizeof(bytes)];
static const struct bvm_behavior_image invalid = {invalid_bytes, sizeof(invalid_bytes)};

uint32_t board_adjust(void *user, struct calibration *temp, uint32_t delta,
                      const struct calibration *source)
{
    (void)user;
    if (temp == source || temp->board_value != source->board_value || temp->limit != source->limit) {
        return UINT32_MAX;
    }
    temp->limit = (uint16_t)((uint32_t)temp->limit + delta);
    return temp->limit;
}

uint32_t board_inspect(void *user, const struct calibration *value)
{
    (void)user;
    return value->limit;
}

uint32_t board_default(void *user, uint32_t value)
{
    (void)user;
    return value;
}

static bool invoke_is(bool enabled, uint32_t expected)
{
    const struct sample source = {.calibration = {7, 813}};
    uint32_t result;
    return bvm_machine_planned_owned_invoke(BVM_CALL_THREAD, &source, 4, enabled, &result) == BVM_OK &&
           result == expected && source.calibration.limit == 7;
}

int main(void)
{
    struct bvm_vm *const vm = &lz_vm_object_13_planned_owned;
    CHECK(bvm_machine_planned_owned_private_bytes() <= BVM_MACHINE_PLANNED_OWNED_PRIVATE_CAP_BYTES);
    CHECK(bvm_init_with_workspace(vm, &group).status == BVM_OK);
    CHECK(invoke_is(false, 21)); /* Initial owned register default 10. */
    CHECK(bvm_vm_load(vm, &replacement).status == BVM_OK);
    CHECK(invoke_is(false, 21));
    memcpy(invalid_bytes, bytes, sizeof(bytes));
    --invalid_bytes[58];
    const struct bvm_vm_transition rejected = bvm_vm_force_load(vm, &invalid);
    CHECK(rejected.outcome == BVM_VM_UNCHANGED && rejected.load.status == BVM_ERR_ADMISSION &&
          rejected.load.admission == BVM_PACKAGE_FUEL_CLAIM);
    CHECK(invoke_is(true, 37)); /* The installed typed registers survived. */
    CHECK(bvm_vm_restore(vm).outcome == BVM_VM_INSTALLED && invoke_is(false, 21));
    CHECK(bvm_vm_deinit(vm) == BVM_OK);
    return 0;
}
