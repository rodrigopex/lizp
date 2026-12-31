#include "sensor.h"
#include "lz_vms.h"
#include "replay.h"
#include <stdio.h>

static bool check(struct bvm_vm *vm, bool valid, uint32_t expected)
{
    current_sample.valid = valid;
    uint32_t result;
    return bvm_vm_push_u32(vm, 42) == BVM_OK &&
           bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_OK &&
           bvm_vm_pop_u32(vm, &result) == BVM_OK && result == expected;
}

int main(void)
{
    struct bvm_vm *vm = LZ_VM_GET(monitor);
    if (bvm_init(vm).status != BVM_OK || !check(vm, true, 1) || !check(vm, false, 0)) return 1;
    const struct bvm_behavior_image image = {candidate, sizeof(candidate)};
    struct bvm_vm_load_result load = bvm_vm_load(vm, &image);
    if (load.status != EXPECTED_STATUS || load.admission != EXPECTED_REASON ||
        !check(vm, true, EXPECTED_VALID) || !check(vm, false, 0) ||
        bvm_vm_deinit(vm) != BVM_OK) return 1;
    puts("PASS");
    return 0;
}
