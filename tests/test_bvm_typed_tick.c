#include "bvm_machine_tick.h"

#include <stdio.h>

#define CHECK(expr) do { \
    if (!(expr)) { \
        fprintf(stderr, "line %d: %s\n", __LINE__, #expr); \
        return 1; \
    } \
} while (0)

static const uint8_t bool_type[] = {BVM_LITERAL_BOOL};
static const uint8_t unused_type[] = {99u}; /* Ignored for zero supplied type bytes. */

static int check_poll(void)
{
    static const uint8_t bytes[] = {
#include "poll/package.inc"
    };
    struct bvm_vm vm = {0};
    uint32_t stack[1], data[2];
    uint8_t scratch[128];
    const struct bvm_signature signature = {0u, 1u, bool_type};
    const struct bvm_vm_config config = {
        .interface_id = 9304u, .signature = signature, .fuel_ceiling = 16u,
        .package_limit = sizeof(bytes),
        .stack = stack, .stack_capacity = 1u, .data = data, .data_capacity = 2u,
        .scratch = scratch, .scratch_size = sizeof(scratch),
    };
    const struct bvm_behavior_image image = {bytes, sizeof(bytes)};
    CHECK(bvm_vm_init_typed(&vm, &config, &image).status == BVM_OK);

    uint32_t cell = 42u;
    CHECK(bvm_vm_invoke(&vm, BVM_CALL_THREAD, (struct bvm_signature){0u, 0u, NULL},
                        NULL, &cell) == BVM_ERR_RESULT_TYPE);
    CHECK(cell == 42u);
    CHECK(bvm_vm_invoke(&vm, BVM_CALL_THREAD, (struct bvm_signature){0u, 0u, unused_type},
                        NULL, &cell) == BVM_ERR_RESULT_TYPE);
    CHECK(cell == 42u);
    CHECK(bvm_vm_invoke(&vm, BVM_CALL_THREAD, signature, NULL, &cell) == BVM_OK);
    CHECK(cell == 0u); /* Neither failed call reached the body that sets seen. */
    CHECK(bvm_vm_invoke(&vm, BVM_CALL_THREAD, signature, NULL, &cell) == BVM_OK);
    CHECK(cell == 1u);
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
    return 0;
}

int main(void)
{
    struct bvm_vm *const vm = &lz_vm_object_4_tick;
    const struct bvm_signature sig = bvm_machine_tick_signature;
    CHECK(sig.argc == 0u && sig.resultc == 0u && sig.types == NULL);
    CHECK(bvm_init(vm).status == BVM_OK); /* No stack, data or binding cells. */
    uint32_t cell = 42;
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, sig, NULL, &cell) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, (struct bvm_signature){0u, 1u, bool_type},
                        NULL, NULL) == BVM_ERR_RESULT_TYPE);
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, (struct bvm_signature){0u, 1u, NULL},
                        NULL, NULL) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, (struct bvm_signature){0u, 0u, unused_type},
                        NULL, NULL) == BVM_OK);
    CHECK(cell == 42u);
    CHECK(bvm_machine_tick_invoke(BVM_CALL_THREAD) == BVM_OK);
    CHECK(bvm_machine_tick_invoke(BVM_CALL_THREAD) == BVM_OK);
    CHECK(bvm_vm_deinit(vm) == BVM_OK);

    struct bvm_vm manual = {0};
    struct bvm_vm_config config = {.interface_id = 9302u, .fuel_ceiling = 1u, .package_limit = 64u};
    const uint8_t old_header[50] = {0x42u, 0x56u, 0x4du, 0x50u, 1u};
    const struct bvm_behavior_image old = {old_header, sizeof(old_header)};
    CHECK(bvm_vm_init(&manual, &config, NULL).status == BVM_ERR_ARGUMENT);
    const struct bvm_vm_load_result rejected = bvm_vm_init_typed(&manual, &config, &old);
    CHECK(rejected.status == BVM_ERR_ADMISSION && rejected.admission == BVM_PACKAGE_VERSION);
    CHECK(bvm_vm_invoke(&manual, BVM_CALL_THREAD, sig, NULL, NULL) == BVM_ERR_NO_PROGRAM);
    CHECK(bvm_vm_deinit(&manual) == BVM_OK);
    const uint8_t unsupported[] = {99u};
    config.signature = (struct bvm_signature){0u, 1u, unsupported};
    CHECK(bvm_vm_init_typed(&manual, &config, NULL).status == BVM_ERR_ARGUMENT);
    config.signature = (struct bvm_signature){0u, 2u, NULL};
    CHECK(bvm_vm_init_typed(&manual, &config, NULL).status == BVM_ERR_ARGUMENT);
    config.signature = sig;
    const struct bvm_msleep_config sleep = {0};
    config.msleep = &sleep;
    CHECK(bvm_vm_init_typed(&manual, &config, NULL).status == BVM_ERR_ARGUMENT);
    return check_poll();
}
