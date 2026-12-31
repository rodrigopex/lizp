#include "sensor.h"
#include "lz_vms.h"
#include <stdio.h>

/* QEMU loads a length-prefixed package just beyond the linker's RAM region.
 * No application object, stack or package is placed there by the linker. */
extern const uint8_t mailbox[514];

static bool check(struct bvm_vm *vm, bool valid, uint32_t expected)
{
    uint32_t result;
    current_sample.valid = valid;
    return bvm_vm_push_u32(vm, 42) == BVM_OK &&
           bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_OK &&
           bvm_vm_pop_u32(vm, &result) == BVM_OK && result == expected;
}

int main(void)
{
    struct bvm_vm *vm = LZ_VM_GET(monitor);
    if (bvm_init(vm).status != BVM_OK || !check(vm, true, 1) || !check(vm, false, 0)) return 1;
    const size_t size = (size_t)mailbox[0] | ((size_t)mailbox[1] << 8);
    if (size == 0 || size > sizeof(mailbox) - 2) return 1;
    const struct bvm_behavior_image image = {mailbox + 2, size};
    if (bvm_vm_push_u32(vm, 42) != BVM_OK) return 1;
    current_sample.valid = true;
    const struct bvm_vm_load_result load = bvm_vm_load(vm, &image);
    if (load.status == BVM_OK) {
        if (!check(vm, true, 0) || !check(vm, false, 0)) return 1;
        puts("PASS replacement");
    } else {
        uint32_t result;
        if (load.status != BVM_ERR_ADMISSION ||
            bvm_vm_run(vm, BVM_CALL_THREAD) != BVM_OK ||
            bvm_vm_pop_u32(vm, &result) != BVM_OK || result != 1) return 1;
        if (load.admission == BVM_PACKAGE_INTERFACE) puts("PASS rejected interface");
        else if (load.admission == BVM_PACKAGE_CAPACITY) puts("PASS rejected capacity");
        else return 1;
    }
    return bvm_vm_deinit(vm) == BVM_OK ? 0 : 1;
}
