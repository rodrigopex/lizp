#include "bvm_vm.h"
#include "bvm_package_internal.h"
#include "vm_fixtures.inc"

#include <stdio.h>
#include <string.h>

#define CHECK(condition) do { \
    if (!(condition)) { \
        fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); \
        return false; \
    } \
} while (0)
#define IMAGE(bytes_array) (struct bvm_behavior_image){bytes_array, sizeof(bytes_array)}

struct fixture {
    struct bvm_vm vm;
    struct bvm_vm_config config;
    uint32_t stack[2];
    uint32_t data[2];
    const struct bvm_native_authority *bindings[2][1];
    uint8_t scratch[256];
};

static int increment(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t value;
    if (!bvm_native_pop(frame, &value) || value == UINT32_MAX) {
        return -1;
    }
    return bvm_native_push(frame, value + 1u) ? 1 : -1;
}

static int double_value(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t value;
    if (!bvm_native_pop(frame, &value) || value > UINT32_MAX / 2u) {
        return -1;
    }
    return bvm_native_push(frame, value * 2u) ? 1 : -1;
}

static const uint8_t u32_pair[] = {BVM_LITERAL_U32, BVM_LITERAL_U32};
static const struct bvm_native_authority registry[] = {
    {12u, BVM_NATIVE_INLINE_SAFE, {1u, 1u, u32_pair}, increment, NULL},
    {13u, BVM_NATIVE_INLINE_SAFE, {1u, 1u, u32_pair}, double_value, NULL},
};

static void configure(struct fixture *f)
{
    *f = (struct fixture){0};
    f->config = (struct bvm_vm_config){
        .interface_id = 0x1007u, .signature = {1u, 1u, u32_pair},
        .natives = registry, .native_count = 2u,
        .fuel_ceiling = 7u, .package_limit = sizeof(different),
        .stack = f->stack, .stack_capacity = 2u, .data = f->data, .data_capacity = 2u,
        .bindings = {f->bindings[0], f->bindings[1]}, .binding_capacity = 1u,
        .scratch = f->scratch, .scratch_size = sizeof(f->scratch),
    };
}

static enum bvm_status run(struct bvm_vm *vm)
{
    const enum bvm_status status = bvm_vm_push_u32(vm, 123u);
    return status == BVM_OK ? bvm_vm_run(vm, BVM_CALL_THREAD) : status;
}

static bool pop_result(struct bvm_vm *vm, uint32_t expected)
{
    int32_t wrong = -17;
    bool wrong_bool = false;
    uint32_t value = UINT32_MAX;
    CHECK(bvm_vm_pop_i32(vm, &wrong) == BVM_ERR_RESULT_TYPE && wrong == -17);
    CHECK(bvm_vm_pop_bool(vm, &wrong_bool) == BVM_ERR_RESULT_TYPE && !wrong_bool);
    CHECK(bvm_vm_pop_u32(vm, &value) == BVM_OK && value == expected);
    CHECK(bvm_vm_pop_u32(vm, &value) == BVM_ERR_NO_RESULT && value == expected);
    return true;
}

static bool input_lifecycle(void)
{
    struct fixture f;
    configure(&f);
    uint32_t value = 17u;
    CHECK(bvm_vm_push_u32(NULL, 1u) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_init(&f.vm, &f.config, NULL).status == BVM_OK);
    CHECK(bvm_vm_push_u32(&f.vm, 1u) == BVM_ERR_NO_PROGRAM);
    CHECK(bvm_vm_push_bool(&f.vm, true) == BVM_ERR_NO_PROGRAM);
    CHECK(bvm_vm_pop_u32(&f.vm, &value) == BVM_ERR_NO_PROGRAM && value == 17u);
    CHECK(bvm_vm_load(&f.vm, &IMAGE(echo)).status == BVM_OK);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_INPUT_COUNT);
    CHECK(bvm_vm_push_i32(&f.vm, -1) == BVM_ERR_INPUT_TYPE);
    CHECK(bvm_vm_push_bool(&f.vm, true) == BVM_ERR_INPUT_TYPE);
    CHECK(!f.vm.private_input_pending);
    const uint32_t inputs[] = {0u, 123u, UINT32_MAX};
    for (size_t i = 0; i < sizeof(inputs) / sizeof(inputs[0]); ++i) {
        CHECK(bvm_vm_push_u32(&f.vm, inputs[i]) == BVM_OK);
        CHECK(f.stack[0] == inputs[i] && f.vm.private_input_pending);
        CHECK(bvm_vm_pop_u32(&f.vm, &value) == BVM_ERR_NO_RESULT && value == 17u);
        CHECK(bvm_vm_push_u32(&f.vm, 456u) == BVM_ERR_INPUT_COUNT);
        CHECK(bvm_vm_push_bool(&f.vm, false) == BVM_ERR_INPUT_TYPE);
        CHECK(bvm_vm_push_i32(&f.vm, 9) == BVM_ERR_INPUT_TYPE);
        CHECK(bvm_vm_run(&f.vm, BVM_CALL_INLINE) == BVM_ERR_CONTEXT);
        CHECK(bvm_vm_run(&f.vm, (enum bvm_call_context)99) == BVM_ERR_CONTEXT);
        CHECK(f.stack[0] == inputs[i] && f.vm.private_input_pending);
        CHECK(bvm_vm_load(&f.vm, NULL).status == BVM_ERR_ARGUMENT);
        CHECK(bvm_vm_load(&f.vm, &IMAGE(input_i32)).admission == BVM_PACKAGE_INTERFACE);
        CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_OK);
        CHECK(!f.vm.private_input_pending);
        CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_INPUT_COUNT);
        CHECK(bvm_vm_run(&f.vm, BVM_CALL_INLINE) == BVM_ERR_CONTEXT);
        CHECK(bvm_vm_push_i32(&f.vm, -5) == BVM_ERR_INPUT_TYPE);
        CHECK(bvm_vm_push_bool(&f.vm, true) == BVM_ERR_INPUT_TYPE);
        CHECK(bvm_vm_pop_u32(&f.vm, NULL) == BVM_ERR_ARGUMENT);
        CHECK(pop_result(&f.vm, inputs[i]));
    }
    CHECK(run(&f.vm) == BVM_OK);
    CHECK(bvm_vm_push_u32(&f.vm, 44u) == BVM_OK);
    CHECK(bvm_vm_pop_u32(&f.vm, &value) == BVM_ERR_NO_RESULT);
    CHECK(bvm_vm_load(&f.vm, &IMAGE(input_native)).status == BVM_OK);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_INPUT_COUNT);
    CHECK(f.vm.private_instance.private_result_count == 0u);
    CHECK(bvm_vm_push_u32(&f.vm, 44u) == BVM_OK);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_OK && pop_result(&f.vm, 45u));
    CHECK(bvm_vm_push_u32(&f.vm, UINT32_MAX) == BVM_OK);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_NATIVE_FAULT);
    CHECK(bvm_vm_pop_u32(&f.vm, &value) == BVM_ERR_NO_RESULT);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_INPUT_COUNT);
    CHECK(bvm_vm_push_u32(&f.vm, 0u) == BVM_OK);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_OK && pop_result(&f.vm, 1u));
    CHECK(bvm_vm_deinit(&f.vm) == BVM_OK);
    CHECK(bvm_vm_push_u32(&f.vm, 1u) == BVM_ERR_ARGUMENT);
    return true;
}

static bool replacement(void)
{
    struct fixture f;
    configure(&f);
    uint8_t first[sizeof(counter) + 2u], second[sizeof(different)];
    const struct bvm_behavior_image initial = {first + 1, sizeof(counter)};
    memcpy(first + 1, counter, sizeof(counter));
    memcpy(second, different, sizeof(second));
    CHECK(bvm_vm_init(&f.vm, &f.config, NULL).status == BVM_OK);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_NO_PROGRAM);
    CHECK(bvm_vm_load(&f.vm, &initial).status == BVM_OK);
    CHECK(f.data[0] == 5u); /* Activation executes no code or native. */
    CHECK(f.vm.private_instance.private_view->private_bytes == first + 1);
    CHECK(run(&f.vm) == BVM_OK && pop_result(&f.vm, 6u));
    CHECK(run(&f.vm) == BVM_OK);
    CHECK(bvm_vm_load(&f.vm, &initial).status == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_load(&f.vm, &(struct bvm_behavior_image){first, sizeof(counter)}).status ==
          BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_load(&f.vm, &(struct bvm_behavior_image){first + 2, sizeof(counter)}).status ==
          BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_load(&f.vm, &(struct bvm_behavior_image){f.scratch, sizeof(counter)}).status ==
          BVM_ERR_ARGUMENT);
    CHECK(pop_result(&f.vm, 7u));
    CHECK(run(&f.vm) == BVM_OK);
    CHECK(bvm_vm_load(&f.vm, &IMAGE(second)).status == BVM_OK);
    CHECK(f.data[0] == 90u && f.data[1] == 1u);
    CHECK(memcmp(first + 1, counter, sizeof(counter)) == 0 &&
          memcmp(second, different, sizeof(second)) == 0);
    memset(first, 0, sizeof(first)); /* Old buffer loan has ended. */
    uint32_t value = 0;
    CHECK(bvm_vm_pop_u32(&f.vm, &value) == BVM_ERR_NO_RESULT);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_INPUT_COUNT);
    CHECK(run(&f.vm) == BVM_OK && pop_result(&f.vm, 360u));
    CHECK(run(&f.vm) == BVM_OK && pop_result(&f.vm, 1440u));
    CHECK(run(&f.vm) == BVM_OK);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_INPUT_COUNT);
    CHECK(pop_result(&f.vm, 5760u));
    CHECK(bvm_vm_push_u32(&f.vm, 0u) == BVM_OK);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_INLINE) == BVM_ERR_CONTEXT);
    memcpy(first + 1, counter, sizeof(counter));
    CHECK(bvm_vm_load(&f.vm, &initial).status == BVM_OK);
    CHECK(f.data[0] == 5u);
    CHECK(run(&f.vm) == BVM_OK && pop_result(&f.vm, 6u));
    CHECK(bvm_vm_deinit(&f.vm) == BVM_OK);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_ARGUMENT);
    return true;
}

static bool rejected_loads(void)
{
    static const uint8_t oversized[sizeof(different) + 1u];
    const struct rejection {
        struct bvm_behavior_image image;
        enum bvm_package_admission admission;
    } cases[] = {
        {{different, sizeof(different) - 1u}, BVM_PACKAGE_FORMAT},
        {IMAGE(oversized), BVM_PACKAGE_CAPACITY},
        {IMAGE(late_reject), BVM_PACKAGE_CODE},
        {IMAGE(truncated_operand), BVM_PACKAGE_CODE},
        {IMAGE(bad_branch), BVM_PACKAGE_CONTROL_FLOW},
        {IMAGE(bad_import), BVM_PACKAGE_INTERFACE},
        {IMAGE(bad_effect), BVM_PACKAGE_INTERFACE},
        {IMAGE(wrong_interface), BVM_PACKAGE_INTERFACE},
        {IMAGE(bad_fingerprint), BVM_PACKAGE_INTERFACE},
        {IMAGE(input_i32), BVM_PACKAGE_INTERFACE},
        {IMAGE(input_bool), BVM_PACKAGE_INTERFACE},
        {IMAGE(output_i32), BVM_PACKAGE_INTERFACE},
        {IMAGE(output_bool), BVM_PACKAGE_INTERFACE},
        {IMAGE(no_input), BVM_PACKAGE_INTERFACE},
        {IMAGE(two_inputs), BVM_PACKAGE_INTERFACE},
        {IMAGE(no_output), BVM_PACKAGE_INTERFACE},
        {IMAGE(two_outputs), BVM_PACKAGE_INTERFACE},
        {IMAGE(multi_body), BVM_PACKAGE_INTERFACE},
        {IMAGE(malformed_multi), BVM_PACKAGE_FORMAT},
        {IMAGE(mismatch_bad_code), BVM_PACKAGE_INTERFACE},
        {IMAGE(machine_hash_input_i32), BVM_PACKAGE_INTERFACE},
        {IMAGE(machine_hash_output_i32), BVM_PACKAGE_INTERFACE},
        {IMAGE(machine_hash_two_inputs), BVM_PACKAGE_INTERFACE},
        {IMAGE(bad_shape), BVM_PACKAGE_STACK_SHAPE},
        {IMAGE(inline_only), BVM_PACKAGE_PROFILE},
        {IMAGE(malformed_inline), BVM_PACKAGE_CODE},
        {IMAGE(oversize_data), BVM_PACKAGE_DATA_CAPACITY},
        {IMAGE(oversize_stack), BVM_PACKAGE_STACK_CAPACITY},
        {IMAGE(oversize_fuel), BVM_PACKAGE_FUEL_CAPACITY},
    };
    struct fixture f;
    configure(&f);
    CHECK(bvm_vm_init(&f.vm, &f.config, &IMAGE(counter)).status == BVM_OK);
    uint32_t expected = 6u;
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i, ++expected) {
        CHECK(run(&f.vm) == BVM_OK);
        const struct bvm_verified_package *active = f.vm.private_instance.private_view;
        const unsigned int bank = f.vm.private_bank;
        const struct bvm_native_authority *binding = f.bindings[bank][0];
        const uint32_t stack = f.stack[0];
        const struct bvm_vm_load_result result = bvm_vm_load(&f.vm, &cases[i].image);
        if (result.admission != cases[i].admission) {
            fprintf(stderr, "rejection %zu: got %d, expected %d\n", i,
                    (int)result.admission, (int)cases[i].admission);
        }
        CHECK(result.status == BVM_ERR_ADMISSION && result.admission == cases[i].admission);
        CHECK(f.vm.private_instance.private_view == active && f.vm.private_bank == bank);
        CHECK(f.vm.private_image.bytes == counter && f.vm.private_image.size == sizeof(counter));
        CHECK(f.bindings[bank][0] == binding && binding == &registry[0]);
        CHECK(f.data[0] == expected && f.stack[0] == stack);
        CHECK(pop_result(&f.vm, expected));
        CHECK(bvm_vm_push_u32(&f.vm, (uint32_t)i) == BVM_OK);
        const struct bvm_vm_load_result staged = bvm_vm_load(&f.vm, &cases[i].image);
        CHECK(staged.status == BVM_ERR_ADMISSION && staged.admission == cases[i].admission);
        CHECK(f.vm.private_instance.private_view == active && f.vm.private_bank == bank);
        CHECK(f.bindings[bank][0] == binding && f.data[0] == expected);
        CHECK(f.vm.private_input_pending && f.stack[0] == (uint32_t)i);
        CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_OK);
        ++expected;
        CHECK(pop_result(&f.vm, expected));
    }
    CHECK(run(&f.vm) == BVM_OK && pop_result(&f.vm, expected));
    CHECK(bvm_vm_deinit(&f.vm) == BVM_OK);
    return true;
}

static bool provisioning(void)
{
    struct fixture left, right;
    configure(&left);
    configure(&right);
    left.config.native_count = 1u;
    CHECK(bvm_vm_init(&left.vm, &left.config, &IMAGE(counter)).status == BVM_OK);
    struct bvm_vm copy = left.vm;
    CHECK(bvm_vm_run(&copy, BVM_CALL_THREAD) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_init(&right.vm, &right.config, &IMAGE(counter)).status == BVM_OK);
    CHECK(run(&left.vm) == BVM_OK && pop_result(&left.vm, 6u));
    CHECK(run(&right.vm) == BVM_OK && pop_result(&right.vm, 6u));
    CHECK(run(&left.vm) == BVM_OK);
    CHECK(bvm_vm_load(&left.vm, &IMAGE(other_native)).admission == BVM_PACKAGE_INTERFACE);
    CHECK(pop_result(&left.vm, 7u));
    CHECK(bvm_vm_push_u32(&left.vm, 0x81234567u) == BVM_OK);
    CHECK(bvm_vm_load(&left.vm, &IMAGE(other_native)).admission == BVM_PACKAGE_INTERFACE);
    CHECK(left.vm.private_input_pending && left.stack[0] == 0x81234567u &&
          left.data[0] == 7u && left.bindings[left.vm.private_bank][0] == &registry[0]);
    CHECK(bvm_vm_run(&left.vm, BVM_CALL_THREAD) == BVM_OK && pop_result(&left.vm, 8u));
    CHECK(bvm_vm_load(&right.vm, &IMAGE(other_native)).status == BVM_OK);
    CHECK(run(&right.vm) == BVM_OK && pop_result(&right.vm, 10u));
    CHECK(run(&left.vm) == BVM_OK && pop_result(&left.vm, 9u));
    CHECK(bvm_vm_deinit(&left.vm) == BVM_OK && bvm_vm_deinit(&right.vm) == BVM_OK);
    configure(&left);
    left.config.sealed = true;
    CHECK(bvm_vm_init(&left.vm, &left.config, NULL).status == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_init(&left.vm, &left.config, &IMAGE(counter)).status == BVM_OK);
    CHECK(bvm_vm_load(&left.vm, NULL).status == BVM_ERR_SEALED);
    CHECK(bvm_vm_push_u32(&left.vm, 111u) == BVM_OK);
    CHECK(bvm_vm_load(&left.vm, &IMAGE(different)).status == BVM_ERR_SEALED);
    CHECK(left.vm.private_input_pending && left.stack[0] == 111u);
    CHECK(bvm_vm_run(&left.vm, BVM_CALL_THREAD) == BVM_OK);
    CHECK(bvm_vm_load(&left.vm, &IMAGE(different)).status == BVM_ERR_SEALED);
    CHECK(pop_result(&left.vm, 6u));
    CHECK(run(&left.vm) == BVM_OK && pop_result(&left.vm, 7u));
    CHECK(bvm_vm_deinit(&left.vm) == BVM_OK);
    configure(&left);
    left.config.bindings[1] = left.config.bindings[0];
    CHECK(bvm_vm_init(&left.vm, &left.config, NULL).status == BVM_ERR_ARGUMENT);
    configure(&left);
    const struct bvm_native_authority unsorted[] = {registry[1], registry[0]};
    left.config.natives = unsorted;
    CHECK(bvm_vm_init(&left.vm, &left.config, NULL).status == BVM_ERR_ARGUMENT);
    configure(&left);
    union {
        struct bvm_native_authority native;
        uint32_t data[1];
    } aliased;
    aliased.native = registry[0];
    left.config.natives = &aliased.native;
    left.config.native_count = 1u;
    left.config.data = aliased.data;
    left.config.data_capacity = 1u;
    CHECK(bvm_vm_init(&left.vm, &left.config, &IMAGE(counter)).status == BVM_ERR_ARGUMENT);
    CHECK(aliased.native.call == increment);
    configure(&left);
    left.config.signature.types = (const uint8_t *)left.stack;
    left.stack[0] = 0x02020202u; /* Valid types, but overlapping backing. */
    CHECK(bvm_vm_init(&left.vm, &left.config, NULL).status == BVM_ERR_ARGUMENT);
    const struct bvm_signature invalid[] = {
        {0u, 0u, NULL}, {1u, 1u, NULL}, {0u, 1u, u32_pair},
        {1u, 0u, u32_pair}, {2u, 1u, u32_pair},
        {1u, 1u, (const uint8_t[]){BVM_LITERAL_I32, BVM_LITERAL_U32}},
        {1u, 1u, (const uint8_t[]){BVM_LITERAL_U32, BVM_LITERAL_BOOL}},
    };
    for (size_t i = 0; i < sizeof(invalid) / sizeof(invalid[0]); ++i) {
        configure(&left);
        left.config.signature = invalid[i];
        CHECK(bvm_vm_init(&left.vm, &left.config, NULL).status == BVM_ERR_ARGUMENT);
        CHECK(left.vm.private_self == NULL);
    }
    configure(&left);
    left.config.binding_capacity = 0u;
    CHECK(bvm_vm_init(&left.vm, &left.config, &IMAGE(counter)).admission ==
          BVM_PACKAGE_BINDING_CAPACITY);
    CHECK(bvm_vm_run(&left.vm, BVM_CALL_THREAD) == BVM_ERR_NO_PROGRAM);
    CHECK(bvm_vm_deinit(&left.vm) == BVM_OK);
    configure(&left);
    left.config.scratch_size = 0u;
    const struct bvm_vm_load_result reject = bvm_vm_init(&left.vm, &left.config, &IMAGE(counter));
    CHECK(reject.status == BVM_ERR_ADMISSION && reject.admission == BVM_PACKAGE_VERIFY_SCRATCH);
    CHECK(bvm_vm_run(&left.vm, BVM_CALL_THREAD) == BVM_ERR_NO_PROGRAM);
    CHECK(bvm_vm_deinit(&left.vm) == BVM_OK);
    configure(&left);
    left.config.stack_capacity = 1u;
    left.config.scratch_size = 70u; /* Exact quota for the seven-instruction body. */
    CHECK(bvm_vm_init(&left.vm, &left.config, &IMAGE(different)).status == BVM_OK);
    CHECK(run(&left.vm) == BVM_OK && pop_result(&left.vm, 360u));
    CHECK(bvm_vm_deinit(&left.vm) == BVM_OK);
    return true;
}

static bool oversized_preload(void)
{
    struct fixture f;
    configure(&f);
    f.config.package_limit = BVM_PACKAGE_HEADER_SIZE;
    struct {
        struct bvm_vm vm;
        uint8_t padding[16];
    } backing;
    memset(&backing, 0, sizeof(backing));
    uint8_t before[sizeof(backing)];
    memcpy(before, &backing, sizeof(before));
    const struct bvm_behavior_image aliased = {
        (const uint8_t *)&backing, sizeof(backing),
    };
    CHECK(aliased.size > f.config.package_limit);
    CHECK(bvm_vm_init(&backing.vm, &f.config, &aliased).status == BVM_ERR_ARGUMENT);
    CHECK(memcmp(before, &backing, sizeof(backing)) == 0);
    CHECK(backing.vm.private_self == NULL);

    /* The same capacity failure with disjoint bytes still initializes empty. */
    const struct bvm_behavior_image disjoint = {before, sizeof(before)};
    const struct bvm_vm_load_result reject = bvm_vm_init(&f.vm, &f.config, &disjoint);
    CHECK(reject.status == BVM_ERR_ADMISSION && reject.admission == BVM_PACKAGE_CAPACITY);
    CHECK(f.vm.private_self == &f.vm && f.vm.private_instance.private_view == NULL);
    CHECK(memcmp(before, &backing, sizeof(backing)) == 0);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_NO_PROGRAM);
    CHECK(bvm_vm_deinit(&f.vm) == BVM_OK);
    return true;
}

static bool initial_contract_rejection(void)
{
    const struct bvm_behavior_image images[] = {
        IMAGE(input_i32), IMAGE(input_bool), IMAGE(output_i32), IMAGE(output_bool),
        IMAGE(no_input), IMAGE(two_inputs), IMAGE(no_output), IMAGE(two_outputs), IMAGE(multi_body),
    };
    for (size_t i = 0; i < sizeof(images) / sizeof(images[0]); ++i) {
        for (unsigned int sealed = 0u; sealed < 2u; ++sealed) {
            struct fixture f;
            configure(&f);
            f.config.sealed = sealed != 0u;
            f.data[0] = 99u;
            f.stack[0] = 123u;
            const struct bvm_vm_load_result reject = bvm_vm_init(&f.vm, &f.config, &images[i]);
            CHECK(reject.status == BVM_ERR_ADMISSION && reject.admission == BVM_PACKAGE_INTERFACE);
            CHECK(f.data[0] == 99u && f.stack[0] == 123u);
            CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_NO_PROGRAM);
            if (!f.config.sealed) {
                CHECK(bvm_vm_load(&f.vm, &IMAGE(counter)).status == BVM_OK);
                CHECK(run(&f.vm) == BVM_OK && pop_result(&f.vm, 6u));
            }
            CHECK(bvm_vm_deinit(&f.vm) == BVM_OK);
        }
    }
    return true;
}

/* Contract-negative fixtures are valid under their own exact legacy authority.
 * This isolates the machine rule from wire/code/hash failures and preserves
 * explicit coverage of exact-entry mode, including multi-entry admission. */
static bool legacy_contract_fixtures(void)
{
    const uint8_t i32_u32[] = {BVM_LITERAL_I32, BVM_LITERAL_U32};
    const uint8_t bool_u32[] = {BVM_LITERAL_BOOL, BVM_LITERAL_U32};
    const uint8_t u32_i32[] = {BVM_LITERAL_U32, BVM_LITERAL_I32};
    const uint8_t u32_bool[] = {BVM_LITERAL_U32, BVM_LITERAL_BOOL};
    const uint8_t triple[] = {BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32};
    const struct {
        struct bvm_behavior_image image;
        uint32_t id;
        struct bvm_signature signature;
    } cases[] = {
        {IMAGE(input_i32), 7u, {1u, 1u, i32_u32}},
        {IMAGE(input_bool), 7u, {1u, 1u, bool_u32}},
        {IMAGE(output_i32), 7u, {1u, 1u, u32_i32}},
        {IMAGE(output_bool), 7u, {1u, 1u, u32_bool}},
        {IMAGE(no_input), 0u, {0u, 1u, u32_pair}},
        {IMAGE(two_inputs), 7u, {2u, 1u, triple}},
        {IMAGE(no_output), 7u, {1u, 0u, u32_pair}},
        {IMAGE(two_outputs), 7u, {1u, 2u, triple}},
        {IMAGE(multi_body), 7u, {1u, 1u, u32_pair}},
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        struct fixture f;
        configure(&f);
        struct bvm_entry_authority entries[] = {
            {cases[i].id, BVM_PROFILE_THREAD, 6u, cases[i].signature},
            {8u, BVM_PROFILE_THREAD, 6u, {1u, 1u, u32_pair}},
        };
        const bool multiple = cases[i].image.bytes == multi_body;
        const struct bvm_package_authority authority = {
            .interface_id = 0x1007u, .entries = entries,
            .entry_count = multiple ? 2u : 1u, .package_limit = sizeof(different),
        };
        const struct bvm_package_storage storage = {
            .stack = f.stack, .stack_capacity = 2u,
            .data = f.data, .data_capacity = 2u,
        };
        struct bvm_verified_package view;
        CHECK(bvm_package_verify(&view, cases[i].image.bytes, cases[i].image.size,
                                 &authority, &storage, f.scratch, sizeof(f.scratch)) ==
              BVM_PACKAGE_ACCEPT);
        entries[0].id = multiple ? 6u : entries[0].id + 1u;
        CHECK(bvm_package_verify(&view, cases[i].image.bytes, cases[i].image.size,
                                 &authority, &storage, f.scratch, sizeof(f.scratch)) ==
              BVM_PACKAGE_INTERFACE);
    }
    return true;
}

static bool live_capacity_rejection(void)
{
    static const enum bvm_package_admission failures[] = {
        BVM_PACKAGE_BINDING_CAPACITY, BVM_PACKAGE_VERIFY_SCRATCH,
    };
    for (size_t i = 0; i < sizeof(failures) / sizeof(failures[0]); ++i) {
        struct fixture f;
        configure(&f);
        if (failures[i] == BVM_PACKAGE_BINDING_CAPACITY) {
            f.config.binding_capacity = 0u;
        } else {
            f.config.scratch_size = 26u; /* Exact read_only quota; counter needs 59. */
        }
        CHECK(bvm_vm_init(&f.vm, &f.config, &IMAGE(read_only)).status == BVM_OK);
        CHECK(run(&f.vm) == BVM_OK);
        const struct bvm_vm_load_result reject = bvm_vm_load(&f.vm, &IMAGE(counter));
        CHECK(reject.status == BVM_ERR_ADMISSION && reject.admission == failures[i]);
        CHECK(pop_result(&f.vm, 90u));
        CHECK(run(&f.vm) == BVM_OK && pop_result(&f.vm, 90u));
        CHECK(bvm_vm_load(&f.vm, &IMAGE(echo)).status == BVM_OK);
        CHECK(bvm_vm_push_u32(&f.vm, 0x81234567u) == BVM_OK);
        const struct bvm_verified_package *active = f.vm.private_instance.private_view;
        const unsigned int bank = f.vm.private_bank;
        const struct bvm_vm_load_result staged = bvm_vm_load(&f.vm, &IMAGE(counter));
        CHECK(staged.status == BVM_ERR_ADMISSION && staged.admission == failures[i]);
        CHECK(f.vm.private_instance.private_view == active && f.vm.private_bank == bank);
        CHECK(f.vm.private_input_pending && f.stack[0] == 0x81234567u);
        CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_OK &&
              pop_result(&f.vm, 0x81234567u));
        CHECK(bvm_vm_deinit(&f.vm) == BVM_OK);
    }
    return true;
}

struct probe {
    struct bvm_vm *vm;
    enum bvm_status load_status, valid_load_status, run_status, pop_status, deinit_status;
    enum bvm_status init_status;
    enum bvm_status push_status, wrong_push_status;
    unsigned int effects;
    bool fail;
    bool bad_effect;
};

static int reenter(struct bvm_native_stack *frame, void *user)
{
    struct probe *probe = user;
    uint32_t value = 42u;
    probe->load_status = bvm_vm_load(probe->vm, NULL).status;
    probe->valid_load_status = bvm_vm_load(probe->vm, &IMAGE(different)).status;
    probe->init_status = bvm_vm_init(probe->vm, NULL, NULL).status;
    probe->run_status = bvm_vm_run(probe->vm, BVM_CALL_THREAD);
    probe->push_status = bvm_vm_push_u32(probe->vm, 99u);
    probe->wrong_push_status = bvm_vm_push_bool(probe->vm, false);
    probe->pop_status = bvm_vm_pop_u32(probe->vm, &value);
    probe->deinit_status = bvm_vm_deinit(probe->vm);
    ++probe->effects; /* Deliberate native effect, including on fault. */
    if (probe->fail || value != 42u) {
        return -1;
    }
    const int results = increment(frame, NULL);
    return probe->bad_effect ? 0 : results;
}

static bool busy_and_fault(void)
{
    struct fixture f;
    configure(&f);
    struct probe probe = {.vm = &f.vm};
    struct bvm_native_authority native = registry[0];
    native.call = reenter;
    native.user = &probe;
    f.config.natives = &native;
    f.config.native_count = 1u;
    CHECK(bvm_vm_init(&f.vm, &f.config, &IMAGE(counter)).status == BVM_OK);
    uint8_t scratch_before[sizeof(f.scratch)];
    memcpy(scratch_before, f.scratch, sizeof(f.scratch));
    CHECK(run(&f.vm) == BVM_OK);
    CHECK(probe.load_status == BVM_ERR_BUSY && probe.valid_load_status == BVM_ERR_BUSY &&
          probe.init_status == BVM_ERR_BUSY && probe.run_status == BVM_ERR_BUSY &&
          probe.push_status == BVM_ERR_BUSY && probe.wrong_push_status == BVM_ERR_BUSY &&
          probe.pop_status == BVM_ERR_BUSY && probe.deinit_status == BVM_ERR_BUSY);
    CHECK(memcmp(f.scratch, scratch_before, sizeof(f.scratch)) == 0 &&
          f.vm.private_views[0].private_verified == NULL && f.bindings[0][0] == NULL);
    probe.fail = true;
    CHECK(run(&f.vm) == BVM_ERR_NATIVE_FAULT);
    uint32_t result = 12u;
    CHECK(bvm_vm_pop_u32(&f.vm, &result) == BVM_ERR_NO_RESULT && result == 12u);
    CHECK(f.data[0] == 6u);
    CHECK(probe.effects == 2u);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_INPUT_COUNT);
    probe.fail = false;
    CHECK(run(&f.vm) == BVM_OK && pop_result(&f.vm, 7u));
    CHECK(probe.effects == 3u);
    probe.bad_effect = true;
    CHECK(run(&f.vm) == BVM_ERR_NATIVE_EFFECT);
    CHECK(bvm_vm_run(&f.vm, BVM_CALL_THREAD) == BVM_ERR_INPUT_COUNT);
    CHECK(bvm_vm_pop_u32(&f.vm, &result) == BVM_ERR_NO_RESULT);
    CHECK(probe.effects == 4u && f.data[0] == 7u);
    probe.bad_effect = false;
    CHECK(run(&f.vm) == BVM_OK && pop_result(&f.vm, 8u));
    return bvm_vm_deinit(&f.vm) == BVM_OK;
}

int main(void)
{
    return input_lifecycle() && replacement() && rejected_loads() && provisioning() && oversized_preload() &&
           initial_contract_rejection() &&
           legacy_contract_fixtures() && live_capacity_rejection() && busy_and_fault() ? 0 : 1;
}
