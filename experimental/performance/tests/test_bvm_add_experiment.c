#include "bvm_package_internal.h"
#include "bvm_isa_add_experiment.h"

#include <stdio.h>
#include <string.h>

#include "add_experiment_vectors.inc"

#define CHECK(cond) do { if (!(cond)) { \
    fprintf(stderr, "ADD experiment check at line %d failed: %s\n", __LINE__, #cond); \
    return false; \
} } while (0)

static int legacy_arithmetic(struct bvm_native_stack *frame, void *user)
{
    uint32_t lhs, rhs;
    if (!bvm_native_pop(frame, &rhs) || !bvm_native_pop(frame, &lhs)) {
        return -1;
    }
    const int64_t left = bvm_cell_as_i32(lhs), right = bvm_cell_as_i32(rhs);
    const int64_t result = user != NULL ? left * right : left + right;
    return result >= INT32_MIN && result <= INT32_MAX &&
           bvm_native_push(frame, (uint32_t)result) ? 1 : -1;
}

static const uint8_t i32_pair_result[] = {BVM_LITERAL_I32, BVM_LITERAL_I32, BVM_LITERAL_I32};
static const struct bvm_entry_authority pair_entry = {
    1u, BVM_PROFILE_THREAD, 6u, {2u, 1u, i32_pair_result},
};
static const struct bvm_native_authority pair_native = {
    1u, BVM_NATIVE_INLINE_SAFE, {2u, 1u, i32_pair_result}, legacy_arithmetic, NULL,
};
static const uint32_t grant[] = {1u};
static const struct bvm_package_authority pair_authority = {
    145u, &pair_entry, 1u, &pair_native, 1u, grant, 1u, 256u,
};

static bool arithmetic(const uint8_t *bytes, size_t size, enum bvm_package_admission expected,
                       bool multiply)
{
    struct binary_case {
        int32_t left, right, result;
        enum bvm_status status;
    };
    static const struct binary_case add_cases[] = {
        {0, 0, 0, BVM_OK}, {-3, 2, -1, BVM_OK}, {INT32_MIN, INT32_MAX, -1, BVM_OK},
        {INT32_MAX, 0, INT32_MAX, BVM_OK}, {INT32_MIN, 0, INT32_MIN, BVM_OK},
        {INT32_MAX, 1, 0, BVM_ERR_NATIVE_FAULT}, {INT32_MIN, -1, 0, BVM_ERR_NATIVE_FAULT},
        {INT32_MIN, INT32_MIN, 0, BVM_ERR_NATIVE_FAULT},
    };
    static const struct binary_case mul_cases[] = {
        {0, INT32_MAX, 0, BVM_OK}, {-3, 2, -6, BVM_OK}, {-3, -2, 6, BVM_OK},
        {INT32_MAX, 1, INT32_MAX, BVM_OK}, {INT32_MIN, 1, INT32_MIN, BVM_OK},
        {46340, 46340, 2147395600, BVM_OK}, {46341, 46341, 0, BVM_ERR_NATIVE_FAULT},
        {INT32_MIN, -1, 0, BVM_ERR_NATIVE_FAULT}, {INT32_MIN, 2, 0, BVM_ERR_NATIVE_FAULT},
        {INT32_MAX, INT32_MAX, 0, BVM_ERR_NATIVE_FAULT},
    };
    const struct binary_case *cases = multiply ? mul_cases : add_cases;
    const size_t count = multiply ? sizeof(mul_cases) / sizeof(mul_cases[0])
                                  : sizeof(add_cases) / sizeof(add_cases[0]);
    struct bvm_native_authority native = pair_native;
    native.user = multiply ? &native : NULL;
    struct bvm_package_authority authority = pair_authority;
    authority.natives = &native;
    for (size_t i = 0; i < count; ++i) {
        struct bvm_verified_package view;
        struct bvm_package_instance instance = {0};
        uint32_t stack[3], data[2];
        uint8_t scratch[256];
        const struct bvm_native_authority *bindings[1];
        const struct bvm_package_storage storage = {stack, 3u, data, 2u, bindings, 1u};
        CHECK(bvm_package_verify(&view, bytes, size, &authority, &storage,
                                 scratch, sizeof(scratch)) == expected);
        if (expected != BVM_PACKAGE_ACCEPT) {
            return true;
        }
        CHECK(bvm_package_init(&instance, &view) == BVM_OK);
        const uint32_t id = 1u;
        const uint32_t args[2] = {(uint32_t)cases[i].left, (uint32_t)cases[i].right};
        CHECK(bvm_exec_entry(&instance, &id, BVM_CALL_THREAD, args, 2u) == cases[i].status);
        const struct bvm_package_results result = bvm_package_results(&instance);
        CHECK(data[0] == 13u && !instance.private_busy);
        if (cases[i].status == BVM_OK) {
            CHECK(result.count == 1u && result.cells[0] == (uint32_t)cases[i].result);
            CHECK(data[1] == (uint32_t)cases[i].result);
        } else {
            CHECK(result.count == 0u && result.cells == NULL && data[1] == 99u);
        }
    }
    return true;
}

static bool malformed(void)
{
    static const struct bvm_entry_authority entry = {1u, BVM_PROFILE_THREAD, 5u, {0u, 0u, NULL}};
    static const struct bvm_package_authority authority = {146u, &entry, 1u, NULL, 0u, NULL, 0u, 256u};
    static const struct bvm_package_authority machine = {.interface_id = 146u, .package_limit = 256u};
    static const uint8_t machine_types[] = {BVM_LITERAL_U32, BVM_LITERAL_U32};
    uint32_t stack[2];
    uint8_t bytes[sizeof(template)], scratch[256];
    const struct bvm_package_storage storage = {.stack = stack, .stack_capacity = 2u};
    struct bvm_verified_package view;
    const size_t code = sizeof(template) - bvm_read_u16(template + 12u);
    for (size_t i = 0; i < 2; ++i) {
        memcpy(bytes, template, sizeof(bytes));
        bytes[code + 12u + i] = BVM_OP_ADD_I32;
        CHECK(bvm_package_verify(&view, bytes, sizeof(bytes), &authority, &storage,
                                 scratch, sizeof(scratch)) == BVM_PACKAGE_CODE);
        bytes[4] = BVM_ADD_EXPERIMENT_PACKAGE_VERSION;
        bytes[5] = BVM_ADD_EXPERIMENT_ISA_VERSION;
        CHECK(bvm_package_verify_machine(&view, bytes, sizeof(bytes), &machine, &storage,
                                         scratch, sizeof(scratch), 5u,
                                         (struct bvm_signature){1u, 1u, machine_types}) ==
              BVM_PACKAGE_VERSION);
#ifdef BVM_ENABLE_ADD_EXPERIMENT
        const enum bvm_package_admission expected = BVM_PACKAGE_STACK_SHAPE;
#else
        const enum bvm_package_admission expected = BVM_PACKAGE_VERSION;
#endif
        CHECK(bvm_package_verify(&view, bytes, sizeof(bytes), &authority, &storage,
                                 scratch, sizeof(scratch)) == expected);
        bytes[code + 12u + i] = BVM_OP_MUL_I32;
#ifdef BVM_ENABLE_ADD_EXPERIMENT
        const enum bvm_package_admission add_only = BVM_PACKAGE_CODE;
#else
        const enum bvm_package_admission add_only = BVM_PACKAGE_VERSION;
#endif
        CHECK(bvm_package_verify(&view, bytes, sizeof(bytes), &authority, &storage,
                                 scratch, sizeof(scratch)) == add_only);
        bytes[4] = BVM_MUL_EXPERIMENT_PACKAGE_VERSION;
        bytes[5] = BVM_MUL_EXPERIMENT_ISA_VERSION;
        CHECK(bvm_package_verify_machine(&view, bytes, sizeof(bytes), &machine, &storage,
                                         scratch, sizeof(scratch), 5u,
                                         (struct bvm_signature){1u, 1u, machine_types}) ==
              BVM_PACKAGE_VERSION);
        CHECK(bvm_package_verify(&view, bytes, sizeof(bytes), &authority, &storage,
                                 scratch, sizeof(scratch)) == expected);
        bytes[4] = 2u;
        CHECK(bvm_package_verify(&view, bytes, sizeof(bytes), &authority, &storage,
                                 scratch, sizeof(scratch)) == BVM_PACKAGE_VERSION);
    }
    static const uint8_t raw_code[] = {BVM_OP_ADD_I32, BVM_OP_HALT};
    struct bvm raw = {.code = raw_code, .code_size = sizeof(raw_code)};
    CHECK(bvm_exec_raw(&raw) == BVM_ERR_OPCODE);
    return true;
}

static const uint8_t inc_types[] = {BVM_LITERAL_I32};
static const struct bvm_entry_authority inc_entry = {
    1u, BVM_PROFILE_THREAD, 8u, {0u, 1u, inc_types},
};
static const struct bvm_package_authority inc_authority = {
    .interface_id = 147u, .entries = &inc_entry, .entry_count = 1u, .package_limit = 256u,
};

static bool increment(const uint8_t *source, size_t size, enum bvm_package_admission expected)
{
    uint8_t bytes[sizeof(inc_control)], scratch[256];
    uint32_t stack[2], data[3];
    const struct bvm_package_storage storage = {
        .stack = stack, .stack_capacity = 2u, .data = data, .data_capacity = 3u,
    };
    const uint32_t inputs[] = {0u, UINT32_MAX, UINT32_C(0x80000000),
                               UINT32_C(0x7ffffffe), UINT32_C(0x7fffffff)};
    for (size_t i = 0; i < sizeof(inputs) / sizeof(inputs[0]); ++i) {
        memcpy(bytes, source, size);
        /* One result type, then slot 0, then slot 1's signed initializer. */
        for (unsigned int j = 0; j < 4u; ++j) {
            bytes[70u + j] = (uint8_t)(inputs[i] >> (j * 8u));
        }
        struct bvm_verified_package view;
        struct bvm_package_instance instance = {0};
        CHECK(bvm_package_verify(&view, bytes, size, &inc_authority, &storage,
                                 scratch, sizeof(scratch)) == expected);
        if (expected != BVM_PACKAGE_ACCEPT) {
            return true;
        }
        CHECK(bvm_package_init(&instance, &view) == BVM_OK);
        const uint32_t id = 1u;
        const bool overflow = inputs[i] == UINT32_C(0x7fffffff);
        CHECK(bvm_exec_entry(&instance, &id, BVM_CALL_THREAD, NULL, 0u) ==
              (overflow ? BVM_ERR_NATIVE_FAULT : BVM_OK));
        const struct bvm_package_results result = bvm_package_results(&instance);
        CHECK(data[0] == 13u && data[2] == 0u && !instance.private_busy);
        if (overflow) {
            CHECK(result.count == 0u && result.cells == NULL && data[1] == inputs[i]);
        } else {
            const uint32_t next = (uint32_t)((unsigned long)inputs[i] + 1ul);
            CHECK(result.count == 1u && result.cells[0] == next && data[1] == next);
        }
    }
    return true;
}

static int observe_product(struct bvm_native_stack *frame, void *user)
{
    unsigned int *calls = user;
    uint32_t product_bits, sentinel;
    if (!bvm_native_pop(frame, &product_bits) || !bvm_native_pop(frame, &sentinel) ||
        sentinel != 37u || !bvm_native_push(frame, product_bits)) {
        return -1;
    }
    ++*calls;
    return 1;
}

static void write_u32(uint8_t *bytes, uint32_t value)
{
    for (unsigned int i = 0; i < 4u; ++i) {
        bytes[i] = (uint8_t)(value >> (i * 8u));
    }
}

static const struct bvm_entry_authority hybrid_entry = {
    1u, BVM_PROFILE_THREAD, 8u, {0u, 1u, inc_types},
};

static bool hybrid_multiply(void)
{
    const uint8_t *fixtures[] = {slot_stack, slot_mixed};
    const size_t sizes[] = {sizeof(slot_stack), sizeof(slot_mixed)};
    uint8_t bytes[sizeof(slot_stack)], scratch[256];
    uint32_t stack[3], data[4];
    const struct bvm_native_authority *bindings[1];
    const struct bvm_package_storage storage = {stack, 3u, data, 4u, bindings, 1u};
    unsigned int calls;
    const struct bvm_native_authority observer = {
        1u, BVM_NATIVE_INLINE_SAFE, {2u, 1u, i32_pair_result}, observe_product, &calls,
    };
    const struct bvm_package_authority authority = {
        148u, &hybrid_entry, 1u, &observer, 1u, grant, 1u, 256u,
    };
#ifdef BVM_ENABLE_ADD_EXPERIMENT
    const enum bvm_package_admission expected = BVM_PACKAGE_ACCEPT;
#else
    const enum bvm_package_admission expected = BVM_PACKAGE_VERSION;
#endif
    static const struct {
        int32_t left, right, product;
        bool overflow;
    } cases[] = {{-13, 7, -91, false}, {INT32_MIN, 1, INT32_MIN, false},
                 {INT32_MAX, 0, 0, false}, {INT32_MIN, -1, 0, true}};
    for (size_t f = 0; f < 2u; ++f) {
        for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
            memcpy(bytes, fixtures[f], sizes[f]);
            /* Header, entry, one result type, then the signed slot records. */
            write_u32(bytes + 65u, (uint32_t)cases[i].left);
            write_u32(bytes + 70u, (uint32_t)cases[i].right);
            struct bvm_verified_package view;
            CHECK(bvm_package_verify(&view, bytes, sizes[f], &authority, &storage,
                                     scratch, sizeof(scratch)) == expected);
            if (expected != BVM_PACKAGE_ACCEPT) {
                break;
            }
            struct bvm_package_instance instance = {0};
            CHECK(bvm_package_init(&instance, &view) == BVM_OK);
            calls = 0u;
            const uint32_t id = 1u;
            const bool overflow = cases[i].overflow;
            CHECK(bvm_exec_entry(&instance, &id, BVM_CALL_THREAD, NULL, 0u) ==
                  (overflow ? BVM_ERR_NATIVE_FAULT : BVM_OK));
            const struct bvm_package_results result = bvm_package_results(&instance);
            CHECK(data[0] == (uint32_t)cases[i].left && data[1] == (uint32_t)cases[i].right &&
                  !instance.private_busy);
            if (overflow) {
                CHECK(result.count == 0u && result.cells == NULL && data[2] == 99u && calls == 0u);
            } else {
                CHECK(result.count == 1u && result.cells[0] == (uint32_t)cases[i].product &&
                      data[2] == (uint32_t)cases[i].product && calls == 1u);
            }
        }
    }
#ifdef BVM_ENABLE_ADD_EXPERIMENT
    struct bvm_verified_package view;
    const size_t code = sizeof(slot_mixed) - bvm_read_u16(slot_mixed + 12u);
    memcpy(bytes, slot_mixed, sizeof(slot_mixed));
    bytes[code + 9u] = 3u;
    CHECK(bvm_package_verify(&view, bytes, sizeof(slot_mixed), &authority, &storage,
                             scratch, sizeof(scratch)) == BVM_PACKAGE_STACK_SHAPE);
    bytes[code + 9u] = 4u;
    CHECK(bvm_package_verify(&view, bytes, sizeof(slot_mixed), &authority, &storage,
                             scratch, sizeof(scratch)) == BVM_PACKAGE_CODE);
    bytes[code + 9u] = 1u;
    bytes[56] = 1u;
    CHECK(bvm_package_verify(&view, bytes, sizeof(slot_mixed), &authority, &storage,
                             scratch, sizeof(scratch)) == BVM_PACKAGE_STACK_CLAIM);
    bytes[56] = 2u;
    bytes[4] = BVM_INC_EXPERIMENT_PACKAGE_VERSION;
    bytes[5] = BVM_INC_EXPERIMENT_ISA_VERSION;
    CHECK(bvm_package_verify(&view, bytes, sizeof(slot_mixed), &authority, &storage,
                             scratch, sizeof(scratch)) == BVM_PACKAGE_CODE);
    const uint8_t truncated[] = {BVM_OP_MUL_PUSH_I32, 0u, 0u, 1u};
    struct bvm_execution run = {
        .code = truncated, .code_size = sizeof(truncated), .stack = stack, .stack_capacity = 3u,
        .data = data, .data_capacity = 4u, .code_validated = true,
        .scalar_experiment = BVM_HYBRID_EXPERIMENT_ISA_VERSION,
    };
    size_t count = 0u;
    CHECK(bvm_run(&run, 0u, 4u, &count) == BVM_ERR_OPERAND);
    const uint8_t complete[] = {BVM_OP_MUL_PUSH_I32, 0u, 0u, 1u, 0u, BVM_OP_HALT};
    run.code = complete;
    run.code_size = sizeof(complete);
    data[0] = (uint32_t)-13;
    data[1] = 7u;
    stack[0] = 99u;
    CHECK(bvm_run(&run, 0u, 2u, &count) == BVM_ERR_FUEL && stack[0] == 99u);
    CHECK(bvm_run(&run, 0u, 4u, &count) == BVM_OK && count == 1u &&
          bvm_cell_as_i32(stack[0]) == -91);
#endif
    return true;
}

#ifdef BVM_ENABLE_ADD_EXPERIMENT
static bool increment_rejections(void)
{
    uint8_t bytes[sizeof(inc)], scratch[256];
    uint32_t stack[2], data[3];
    const struct bvm_package_storage storage = {
        .stack = stack, .stack_capacity = 2u, .data = data, .data_capacity = 3u,
    };
    struct bvm_verified_package view;
    const size_t operand = sizeof(inc) - bvm_read_u16(inc + 12u) + 10u;
    memcpy(bytes, inc, sizeof(bytes));
    bytes[operand] = 2u; /* An existing but unsigned slot. */
    CHECK(bvm_package_verify(&view, bytes, sizeof(bytes), &inc_authority, &storage,
                             scratch, sizeof(scratch)) == BVM_PACKAGE_STACK_SHAPE);
    bytes[operand] = 3u;
    CHECK(bvm_package_verify(&view, bytes, sizeof(bytes), &inc_authority, &storage,
                             scratch, sizeof(scratch)) == BVM_PACKAGE_CODE);
    bytes[operand] = 1u;
    bytes[58] = 5u; /* Dispatch count, not the weighted path cost (8). */
    CHECK(bvm_package_verify(&view, bytes, sizeof(bytes), &inc_authority, &storage,
                             scratch, sizeof(scratch)) == BVM_PACKAGE_FUEL_CLAIM);
    bytes[58] = 8u;
    bytes[4] = BVM_MUL_EXPERIMENT_PACKAGE_VERSION;
    bytes[5] = BVM_MUL_EXPERIMENT_ISA_VERSION;
    CHECK(bvm_package_verify(&view, bytes, sizeof(bytes), &inc_authority, &storage,
                             scratch, sizeof(scratch)) == BVM_PACKAGE_CODE);

    /* Internal executor defense: admission would never issue these short
     * budgets. The fused store only takes effect with its full charge. */
    const uint8_t code[] = {BVM_OP_INC_I32_SLOT, 0u, 0u, BVM_OP_HALT};
    const struct bvm_execution run = {
        .code = code, .code_size = sizeof(code), .data = data, .data_capacity = 1u,
        .code_validated = true, .scalar_experiment = BVM_INC_EXPERIMENT_ISA_VERSION,
    };
    size_t result_count = 0u;
    data[0] = 0u;
    CHECK(bvm_run(&run, 0u, 3u, &result_count) == BVM_ERR_FUEL && data[0] == 0u);
    CHECK(bvm_run(&run, 0u, 4u, &result_count) == BVM_ERR_FUEL && data[0] == 1u);
    CHECK(bvm_run(&run, 0u, 5u, &result_count) == BVM_OK && data[0] == 2u);
    return true;
}

static bool weighted_fuel_does_not_wrap(void)
{
    enum { REPEATS = 16384 };
    static uint8_t bytes[sizeof(inc) + (REPEATS - 1u) * 3u];
    static uint8_t scratch[200000];
    uint32_t stack[2], data[3];
    const struct bvm_package_storage storage = {
        .stack = stack, .stack_capacity = 2u, .data = data, .data_capacity = 3u,
    };
    const size_t code = sizeof(inc) - bvm_read_u16(inc + 12u);
    const uint16_t length = (uint16_t)(sizeof(bytes) - code);
    /* Preserve the authentic entry/slot descriptors and the pre/postamble. */
    memcpy(bytes, inc, code + 9u);
    for (size_t i = 0; i < REPEATS; ++i) {
        memcpy(bytes + code + 9u + 3u * i, inc + code + 9u, 3u);
    }
    memcpy(bytes + code + 9u + 3u * REPEATS, inc + code + 12u, 4u);
    bytes[12] = bytes[54] = (uint8_t)length;
    bytes[13] = bytes[55] = (uint8_t)(length >> 8);
    bytes[58] = 4u; /* 65540 modulo 65536, not a valid claim. */
    struct bvm_verified_package view;
    struct bvm_package_authority authority = inc_authority;
    authority.package_limit = sizeof(bytes);
    CHECK(bvm_package_verify(&view, bytes, sizeof(bytes), &authority, &storage,
                             scratch, sizeof(scratch)) == BVM_PACKAGE_FUEL_CLAIM);
    return true;
}
#endif

int main(void)
{
#ifdef BVM_ENABLE_ADD_EXPERIMENT
    const enum bvm_package_admission expected = BVM_PACKAGE_ACCEPT;
#else
    const enum bvm_package_admission expected = BVM_PACKAGE_VERSION;
#endif
    if (!(arithmetic(legacy, sizeof(legacy), BVM_PACKAGE_ACCEPT, false) &&
           arithmetic(experiment, sizeof(experiment), expected, false) &&
           arithmetic(legacy, sizeof(legacy), BVM_PACKAGE_ACCEPT, true) &&
           arithmetic(product, sizeof(product), expected, true) && malformed() &&
           increment(inc_control, sizeof(inc_control), expected) &&
           increment(inc, sizeof(inc), expected) && hybrid_multiply())) {
        return 1;
    }
#ifdef BVM_ENABLE_ADD_EXPERIMENT
    if (!increment_rejections() || !weighted_fuel_does_not_wrap()) {
        return 1;
    }
#endif
    return 0;
}
