/* Compile against the original C library, not the typed build-tree copy. */
#include "bvm_vm.h"
#include <stdio.h>

int main(void)
{
    struct bvm_vm vm = {0};
    static const uint8_t types[] = {BVM_LITERAL_U32, BVM_LITERAL_U32};
    uint32_t stack[4], data[3];
    uint8_t scratch[256], candidate[192];
    const struct bvm_native_authority *banks[2][4];
    const struct bvm_vm_config config = {
        .interface_id = 1, .signature = {1, 1, types}, .fuel_ceiling = 24,
        .package_limit = sizeof(candidate), .stack = stack, .stack_capacity = 4,
        .data = data, .data_capacity = 3, .bindings = {banks[0], banks[1]},
        .binding_capacity = 4, .scratch = scratch, .scratch_size = sizeof(scratch),
    };
    const size_t size = fread(candidate, 1, sizeof(candidate), stdin);
    if (!size || ferror(stdin) || bvm_vm_init(&vm, &config, NULL).status != BVM_OK) return 1;
    const struct bvm_behavior_image image = {candidate, size};
    const struct bvm_vm_load_result result = bvm_vm_load(&vm, &image);
    return result.status == BVM_ERR_ADMISSION && result.admission == BVM_PACKAGE_FORMAT &&
           bvm_vm_deinit(&vm) == BVM_OK ? 0 : 1;
}
