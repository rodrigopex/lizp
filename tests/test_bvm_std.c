#include "bvm_std.h"
#include "bvm_vm.h"

#include <stdio.h>
#include <stdlib.h>

struct test_case {
    bvm_native_fn_t call;
    uint32_t left;
    uint32_t right;
    uint32_t expected;
    bool fault;
};

static bool rejects_missing_std_binding(void)
{
    static const uint8_t bytes[] = {
#include "standalone/package.inc"
    };
    static const uint8_t types[] = {BVM_LITERAL_U32, BVM_LITERAL_U32};
    uint32_t stack[4];
    const struct bvm_native_authority *bindings[2];
    uint8_t scratch[512];
    struct bvm_vm vm = {0};
    const struct bvm_vm_config config = {
        .interface_id = 9100u, .signature = {1u, 1u, types},
        .fuel_ceiling = 64u, .package_limit = sizeof(bytes),
        .stack = stack, .stack_capacity = 4u,
        .bindings = {&bindings[0], &bindings[1]}, .binding_capacity = 1u,
        .scratch = scratch, .scratch_size = sizeof(scratch),
    };
    const struct bvm_behavior_image image = {bytes, sizeof(bytes)};
    if (bvm_vm_init(&vm, &config, NULL).status != BVM_OK) {
        return false;
    }
    const struct bvm_vm_load_result loaded = bvm_vm_load(&vm, &image);
    return bvm_vm_deinit(&vm) == BVM_OK &&
           loaded.status == BVM_ERR_ADMISSION && loaded.admission == BVM_PACKAGE_INTERFACE;
}

static bool rejects_wrong_frame_shape(void)
{
    uint32_t cells[4];
    struct bvm vm = {.stack = cells, .stack_capacity = 4u};
    /* Invoke with one arg, three args, or no space for a result as
     * described by the frame. A prefix outside the frame stays live. */
    const uint16_t args[] = {1u, 3u, 2u};
    const uint16_t results[] = {1u, 1u, 0u};
    for (size_t i = 0; i < sizeof(args) / sizeof(args[0]); ++i) {
        if (bvm_push_i32(&vm, 17) != BVM_OK) {
            return false;
        }
        for (uint16_t j = 0; j < args[i]; ++j) {
            if (bvm_push_i32(&vm, 1) != BVM_OK) {
                return false;
            }
        }
        int32_t prefix;
        if (bvm_call_native(&vm, bvm_std_i32_add, args[i], results[i]) != BVM_ERR_NATIVE ||
            vm.result_count != 1u || bvm_pop_i32(&vm, &prefix) != BVM_OK || prefix != 17) {
            return false;
        }
    }
    return true;
}

int main(void)
{
    const struct test_case tests[] = {
        {bvm_std_i32_add, (uint32_t)-7, 3u, (uint32_t)-4, false},
        {bvm_std_i32_sub, (uint32_t)-7, 3u, (uint32_t)-10, false},
        {bvm_std_i32_mul, (uint32_t)-7, 3u, (uint32_t)-21, false},
        {bvm_std_i32_div, (uint32_t)-7, 3u, (uint32_t)-2, false},
        {bvm_std_i32_add, INT32_MAX, 1u, 0u, true},
        {bvm_std_i32_sub, (uint32_t)INT32_MIN, 1u, 0u, true},
        {bvm_std_i32_mul, (uint32_t)INT32_MIN, 2u, 0u, true},
        {bvm_std_i32_div, (uint32_t)INT32_MIN, (uint32_t)-1, 0u, true},
        {bvm_std_i32_div, 1u, 0u, 0u, true},
        {bvm_std_i32_eq, (uint32_t)-1, (uint32_t)-1, 1u, false},
        {bvm_std_i32_ne, (uint32_t)-1, 1u, 1u, false},
        {bvm_std_i32_lt, (uint32_t)-1, 1u, 1u, false},
        {bvm_std_i32_le, (uint32_t)-1, (uint32_t)-1, 1u, false},
        {bvm_std_i32_gt, (uint32_t)-1, 1u, 0u, false},
        {bvm_std_i32_ge, (uint32_t)-1, (uint32_t)-1, 1u, false},
        {bvm_std_u32_add, UINT32_MAX - 1u, 1u, UINT32_MAX, false},
        {bvm_std_u32_sub, UINT32_MAX, 1u, UINT32_MAX - 1u, false},
        {bvm_std_u32_mul, 7u, 3u, 21u, false},
        {bvm_std_u32_div, UINT32_MAX, 2u, UINT32_MAX / 2u, false},
        {bvm_std_u32_add, UINT32_MAX, 1u, 0u, true},
        {bvm_std_u32_sub, 0u, 1u, 0u, true},
        {bvm_std_u32_mul, UINT32_MAX, UINT32_MAX, 0u, true},
        {bvm_std_u32_div, 1u, 0u, 0u, true},
        {bvm_std_u32_eq, UINT32_MAX, 1u, 0u, false},
        {bvm_std_u32_ne, UINT32_MAX, UINT32_MAX, 0u, false},
        {bvm_std_u32_lt, UINT32_MAX, 1u, 0u, false},
        {bvm_std_u32_le, UINT32_MAX, UINT32_MAX, 1u, false},
        {bvm_std_u32_gt, UINT32_MAX, 1u, 1u, false},
        {bvm_std_u32_ge, UINT32_MAX, UINT32_MAX, 1u, false},
    };
    for (size_t i = 0; i < sizeof(tests) / sizeof(tests[0]); ++i) {
        const struct test_case *test = &tests[i];
        uint32_t stack[2];
        struct bvm vm = {.stack = stack, .stack_capacity = 2u};
        int32_t result = 0;
        if (bvm_push_i32(&vm, bvm_cell_as_i32(test->left)) != BVM_OK ||
            bvm_push_i32(&vm, bvm_cell_as_i32(test->right)) != BVM_OK ||
            bvm_call_native(&vm, test->call, 2u, 1u) !=
                (test->fault ? BVM_ERR_NATIVE : BVM_OK) ||
            (test->fault ? vm.result_count != 0u
                         : (bvm_pop_i32(&vm, &result) != BVM_OK ||
                            (uint32_t)result != test->expected))) {
            fprintf(stderr, "std test case %zu failed\n", i);
            return EXIT_FAILURE;
        }
    }
    if (!rejects_missing_std_binding()) {
        fputs("std package was not rejected for a missing native binding\n", stderr);
        return EXIT_FAILURE;
    }
    if (!rejects_wrong_frame_shape()) {
        fputs("std wrapper accepted a mismatched frame or disturbed its prefix\n", stderr);
        return EXIT_FAILURE;
    }
    return EXIT_SUCCESS;
}
