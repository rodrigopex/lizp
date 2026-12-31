#include "bvm_internal.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(condition) do { \
    if (!(condition)) { \
        fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); \
        return false; \
    } \
} while (0)

static bool encodings(void)
{
    /* Independent wire fixture: load slot 256; push i32 minimum and -1;
       drop -1; jump over a bool to a u32 literal. */
    const uint8_t code[] = {
        2, 0, 1, 1, 1, 0, 0, 0, 128, 1, 1, 255, 255, 255, 255, 4,
        5, 25, 0, 1, 0, 1, 0, 0, 0, 1, 2, 0x10, 0x32, 0x54, 0x76, 0,
    };
    uint32_t data[257] = {[256] = UINT32_C(0x89abcdef)};
    uint32_t stack[3];
    struct bvm vm = {
        .code = code, .code_size = sizeof(code),
        .data = data, .data_capacity = 257, .stack = stack, .stack_capacity = 3,
    };
    CHECK(bvm_exec_raw(&vm) == BVM_OK);
    CHECK(vm.result_count == 3 && stack[0] == UINT32_C(0x89abcdef));
    CHECK(bvm_cell_as_i32(stack[1]) == INT32_MIN);
    CHECK(stack[2] == UINT32_C(0x76543210));
    CHECK(bvm_cell_as_i32(UINT32_MAX) == -1);
    CHECK(bvm_cell_as_i32(INT32_MAX) == INT32_MAX);

    const uint8_t long_jump[257] = {5, 0, 1};
    vm.code = long_jump;
    vm.code_size = sizeof(long_jump);
    CHECK(bvm_exec_raw(&vm) == BVM_OK && vm.result_count == 0);
    const uint8_t package_only[][3] = {{8, 0, 0}, {9, 0, 0}};
    for (size_t i = 0; i < sizeof(package_only) / sizeof(package_only[0]); ++i) {
        vm.code = package_only[i];
        vm.code_size = sizeof(package_only[i]);
        CHECK(bvm_exec_raw(&vm) == BVM_ERR_OPCODE && vm.result_count == 0);
    }
    return true;
}

static bool program_size_boundaries(void)
{
    /* Byte 65534 is HALT. DROP at byte 3 would fault if the jump fell through. */
    static const uint8_t code[65536] = {5, 254, 255, 4};
    struct bvm vm = {.code = code, .code_size = 0};
    CHECK(bvm_exec_raw(&vm) == BVM_ERR_ARGUMENT && vm.result_count == 0 && !vm.busy);
    vm.code_size = sizeof(code) - 1;
    CHECK(bvm_exec_raw(&vm) == BVM_OK && vm.result_count == 0 && !vm.busy);
    --vm.code_size; /* The same target is now exactly one past the entry. */
    CHECK(bvm_exec_raw(&vm) == BVM_ERR_BRANCH && vm.result_count == 0 && !vm.busy);
    vm.code_size = sizeof(code);
    CHECK(bvm_exec_raw(&vm) == BVM_ERR_ARGUMENT && vm.result_count == 0 && !vm.busy);
    return true;
}

static bool branch_boundaries(void)
{
    const uint8_t jump_to_next[] = {5, 3, 0, 0};
    struct bvm vm = {.code = jump_to_next, .code_size = sizeof(jump_to_next)};
    CHECK(bvm_exec_raw(&vm) == BVM_OK && vm.result_count == 0);

    /* JZ to byte 10, the type byte of the PUSH at byte 9. A true condition
       falls through and returns 7; a false condition must fault at the JZ. */
    uint8_t conditional[] = {1, 0, 1, 0, 0, 0, 6, 10, 0, 1, 2, 7, 0, 0, 0, 0};
    uint32_t stack[1];
    vm.code = conditional;
    vm.code_size = sizeof(conditional);
    vm.stack = stack;
    vm.stack_capacity = 1;
    CHECK(bvm_exec_raw(&vm) == BVM_OK && vm.result_count == 1 && stack[0] == 7);
    conditional[2] = 0;
    CHECK(bvm_exec_raw(&vm) == BVM_ERR_BRANCH && vm.result_count == 0 && !vm.busy);

    /* A backward target is rejected even when the condition is true. */
    conditional[2] = 1;
    conditional[7] = 0;
    CHECK(bvm_exec_raw(&vm) == BVM_ERR_BRANCH && vm.result_count == 0 && !vm.busy);
    return true;
}

static bool stack_trace(void)
{
    const uint8_t code[] = {1, 2, 17, 0, 0, 0, 1, 2, 25, 0, 0, 0, 3, 0, 0, 2, 0, 0, 4};
    const struct {
        size_t end;
        size_t depth;
        uint32_t stack[2];
        uint32_t data;
    } steps[] = {
        {0, 0, {0}, 0},
        {6, 1, {17}, 0},
        {12, 2, {17, 25}, 0},
        {15, 1, {17}, 25},
        {18, 2, {17, 25}, 25},
        {19, 1, {17}, 25},
    };
    /* Halt after each prefix to inspect its exact stack, without a tracing API. */
    uint8_t prefix[sizeof(code) + 1];
    uint32_t stack[2];
    uint32_t data;
    struct bvm vm = {
        .code = prefix, .stack = stack, .stack_capacity = 2, .data = &data, .data_capacity = 1,
    };
    memcpy(prefix, code, sizeof(code));
    for (size_t i = sizeof(steps) / sizeof(steps[0]); i > 0; --i) {
        const size_t j = i - 1;
        const size_t end = steps[j].end;
        prefix[end] = 0;
        vm.code_size = end + 1;
        data = 0;
        CHECK(bvm_exec_raw(&vm) == BVM_OK && vm.result_count == steps[j].depth);
        for (size_t k = 0; k < vm.result_count; ++k) {
            CHECK(stack[k] == steps[j].stack[k]);
        }
        CHECK(data == steps[j].data);
    }
    return true;
}

static bool truncated_operands(void)
{
    static const struct {
        uint8_t opcode;
        size_t width;
    } cases[] = {{1, 6}, {2, 3}, {3, 3}, {5, 3}, {6, 3}, {7, 3}};

    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        for (size_t cut = 1; cut < cases[i].width; ++cut) {
            /* Make the backing allocation as short as the declared span so
             * ASan can detect an operand read before the bounds check. */
            uint8_t *code = calloc(cut, sizeof(*code));
            CHECK(code != NULL);
            code[0] = cases[i].opcode;
            struct bvm vm = {.code = code, .code_size = cut};
            const enum bvm_status status = bvm_exec_raw(&vm);
            free(code);
            CHECK(status == BVM_ERR_OPERAND && !vm.busy && vm.result_count == 0u);
        }
    }
    return true;
}

static bool runtime_faults(void)
{
    const struct {
        uint8_t code[10];
        size_t size;
        enum bvm_status fault;
    } cases[] = {
        {{255}, 1, BVM_ERR_OPCODE},
        {{1, 0, 1, 0, 0}, 5, BVM_ERR_OPERAND},
        {{2, 0}, 2, BVM_ERR_OPERAND},
        {{3, 0}, 2, BVM_ERR_OPERAND},
        {{5, 0}, 2, BVM_ERR_OPERAND},
        {{6, 0}, 2, BVM_ERR_OPERAND},
        {{7, 0}, 2, BVM_ERR_OPERAND},
        {{1, 3, 0, 0, 0, 0}, 6, BVM_ERR_OPERAND},
        {{1, 0, 2, 0, 0, 0}, 6, BVM_ERR_OPERAND},
        {{1, 2, 2, 0, 0, 0, 6, 9, 0, 0}, 10, BVM_ERR_OPERAND},
        {{1, 0, 1, 0, 0, 0, 6, 10, 0, 0}, 10, BVM_ERR_BRANCH},
        {{5, 0, 0, 0}, 4, BVM_ERR_BRANCH},
        {{5, 4, 0, 0}, 4, BVM_ERR_BRANCH},
        {{5, 4, 0, 2, 0, 0, 0}, 7, BVM_ERR_BRANCH},
        {{5, 4, 0, 255, 0}, 5, BVM_ERR_BRANCH},
        {{2, 1, 0}, 3, BVM_ERR_DATA},
        {{3, 1, 0}, 3, BVM_ERR_DATA},
        {{3, 0, 0}, 3, BVM_ERR_STACK},
        {{4}, 1, BVM_ERR_STACK},
        {{6, 3, 0, 0}, 4, BVM_ERR_STACK},
        {{2, 0, 0, 2, 0, 0}, 6, BVM_ERR_STACK},
        {{2, 0, 0, 1, 1, 0, 0, 0, 0}, 9, BVM_ERR_STACK},
        {{7, 255, 255}, 3, BVM_ERR_NATIVE},
        {{2, 0, 0}, 3, BVM_ERR_NO_HALT},
    };
    uint32_t data = 41;
    uint32_t stack[2] = {0, 99};
    struct bvm vm = {.data = &data, .data_capacity = 1, .stack = stack, .stack_capacity = 1};
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        vm.code = cases[i].code;
        vm.code_size = cases[i].size;
        const enum bvm_status status = bvm_exec_raw(&vm);
        if (status != cases[i].fault) {
            fprintf(stderr, "fixture %zu: expected status %d, got %d\n", i, cases[i].fault, status);
            return false;
        }
        CHECK(!vm.busy && vm.result_count == 0 && stack[1] == 99 && data == 41);
    }
    /* The STORE survives the subsequent fault. */
    const uint8_t update[] = {1, 2, 42, 0, 0, 0, 3, 0, 0, 255};
    vm.code = update;
    vm.code_size = sizeof(update);
    CHECK(bvm_exec_raw(&vm) == BVM_ERR_OPCODE && data == 42);
    const uint8_t load[] = {2, 0, 0, 0};
    vm.code = load;
    vm.code_size = sizeof(load);
    CHECK(bvm_exec_raw(&vm) == BVM_OK && vm.result_count == 1 && stack[0] == 42);
    vm.stack = NULL;
    CHECK(bvm_exec_raw(&vm) == BVM_ERR_ARGUMENT && vm.result_count == 0 && !vm.busy);
    CHECK(bvm_exec_raw(NULL) == BVM_ERR_ARGUMENT);
    return true;
}

static bool invalid_configuration(void)
{
    const uint8_t halt[] = {0};
    /* Each fixture violates one pointer/size contract, independent of opcode use. */
    struct bvm cases[] = {
        {.code_size = sizeof(halt)},
        {.code = halt, .code_size = sizeof(halt), .data_capacity = 1},
        {.code = halt, .code_size = sizeof(halt), .native_count = 1},
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        struct bvm *vm = &cases[i];
        CHECK(bvm_exec_raw(vm) == BVM_ERR_ARGUMENT);
        CHECK(vm->result_count == 0 && !vm->busy);
    }
    return true;
}

struct native_trace {
    struct bvm *current;
    struct bvm *other;
    unsigned int calls;
};

static int swap_cells(struct bvm_native_stack *frame, void *user)
{
    struct native_trace *trace = user;
    uint32_t left;
    uint32_t right;
    ++trace->calls;
    if (bvm_exec_raw(trace->current) != BVM_ERR_BUSY || bvm_exec_raw(trace->other) != BVM_OK ||
        !bvm_native_pop(frame, &right) || !bvm_native_pop(frame, &left) ||
        left != 21 || right != 34) {
        return -1;
    }
    return bvm_native_push(frame, right) && bvm_native_push(frame, left) ? 2 : -1;
}

static bool native_trace_test(void)
{
    const uint8_t code[] = {
        1, 2, 13, 0, 0, 0, 1, 2, 21, 0, 0, 0, 1, 2, 34, 0, 0, 0, 7, 0, 0, 0,
    };
    const uint8_t halt[] = {0};
    uint32_t stack[3];
    struct bvm vm = {
        .code = code, .code_size = sizeof(code), .stack = stack, .stack_capacity = 3,
    };
    struct bvm other = {.code = halt, .code_size = sizeof(halt)};
    struct native_trace trace = {.current = &vm, .other = &other};
    const struct bvm_native binding = {.call = swap_cells, .user = &trace, .args = 2, .results = 2};
    vm.natives = &binding;
    vm.native_count = 1;
    CHECK(bvm_exec_raw(&vm) == BVM_OK && trace.calls == 1);
    CHECK(vm.result_count == 3 && stack[0] == 13 && stack[1] == 34 && stack[2] == 21);
    CHECK(!vm.busy && !other.busy && other.result_count == 0);
    return true;
}

static int produce_pair(struct bvm_native_stack *frame, void *user)
{
    unsigned int *calls = user;
    ++*calls;
    if (!bvm_native_push(frame, 23)) {
        return -1;
    }
    return bvm_native_push(frame, 42) ? 2 : -1;
}

static bool native_stack_growth(void)
{
    const uint8_t code[] = {1, 2, 17, 0, 0, 0, 7, 0, 0, 0};
    unsigned int calls = 0;
    const struct bvm_native binding = {.call = &produce_pair, .user = &calls, .results = 2};
    uint32_t stack[3] = {0, 0, 99};
    struct bvm vm = {
        .code = code, .code_size = sizeof(code), .stack = stack, .stack_capacity = 2,
        .natives = &binding, .native_count = 1,
    };
    CHECK(bvm_exec_raw(&vm) == BVM_ERR_STACK && calls == 0);
    CHECK(vm.result_count == 0 && !vm.busy && stack[2] == 99);
    vm.stack_capacity = 3;
    CHECK(bvm_exec_raw(&vm) == BVM_OK && calls == 1);
    CHECK(vm.result_count == 3 && stack[0] == 17 && stack[1] == 23 && stack[2] == 42);
    return true;
}

enum native_mode {
    NEGATIVE, BAD_COUNT, EXTRA_POP, EXTRA_PUSH, MISSING_PUSH, EARLY_PUSH,
    NULL_POP, PUSH_AFTER_FAILURE, NO_OP
};

static int native_probe(struct bvm_native_stack *frame, void *user)
{
    uint32_t cell;
    switch (*(const enum native_mode *)user) {
    case NEGATIVE:
        return -42;
    case BAD_COUNT:
        (void)bvm_native_push(frame, 1);
        return 0;
    case EXTRA_POP:
        (void)bvm_native_pop(frame, &cell);
        return 0;
    case EXTRA_PUSH:
        (void)bvm_native_push(frame, 1);
        return 0;
    case MISSING_PUSH:
        return 1;
    case EARLY_PUSH:
        if (bvm_native_push(frame, 1)) {
            return -1;
        }
        cell = 99;
        return bvm_native_pop(frame, &cell) || cell != 99 ? -1 : 1;
    case NULL_POP:
        /* There is an argument available, so only the null destination rejects this pop. */
        return bvm_native_pop(frame, NULL) ? -1 : 0;
    case PUSH_AFTER_FAILURE:
        /* The pop fails because there are no arguments. A result would fit but
           the helper must reject the push because the frame has already failed. */
        if (bvm_native_pop(frame, &cell)) {
            return -1;
        }
        return bvm_native_push(frame, 1) ? -1 : 1;
    case NO_OP:
        return 0;
    }
    return -1;
}

static bool native_faults(void)
{
    const uint8_t code[] = {1, 2, 17, 0, 0, 0, 7, 0, 0, 0};
    const struct {
        enum native_mode mode;
        uint16_t args;
        uint16_t results;
        enum bvm_status want;
    } cases[] = {
        {NEGATIVE, 0, 0, BVM_ERR_NATIVE},
        {BAD_COUNT, 0, 1, BVM_ERR_NATIVE_EFFECT},
        {EXTRA_POP, 0, 0, BVM_ERR_NATIVE_EFFECT},
        {EXTRA_PUSH, 0, 0, BVM_ERR_NATIVE_EFFECT},
        {MISSING_PUSH, 0, 1, BVM_ERR_NATIVE_EFFECT},
        {EARLY_PUSH, 1, 1, BVM_ERR_NATIVE_EFFECT},
        {NULL_POP, 1, 0, BVM_ERR_NATIVE_EFFECT},
        {PUSH_AFTER_FAILURE, 0, 1, BVM_ERR_NATIVE_EFFECT},
        {NO_OP, 1, 0, BVM_ERR_NATIVE_EFFECT},
        {NEGATIVE, 2, 0, BVM_ERR_STACK}, /* Must fail before dispatch. */
        {NEGATIVE, 0, 2, BVM_ERR_STACK},
        {NO_OP, 0, 0, BVM_OK},
    };
    enum native_mode mode;
    struct bvm_native binding = {.call = native_probe, .user = &mode};
    uint32_t stack[2];
    struct bvm vm = {
        .code = code, .code_size = sizeof(code), .stack = stack, .stack_capacity = 2,
        .natives = &binding, .native_count = 1,
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        mode = cases[i].mode;
        binding.args = cases[i].args;
        binding.results = cases[i].results;
        CHECK(bvm_exec_raw(&vm) == cases[i].want);
        CHECK(vm.result_count == (cases[i].want == BVM_OK ? 1u : 0u));
        CHECK(!vm.busy && stack[0] == 17);
    }
    binding.call = NULL;
    CHECK(bvm_exec_raw(&vm) == BVM_ERR_NATIVE);
    return true;
}

static bool native_without_stack(void)
{
    const uint8_t code[] = {7, 0, 0, 0};
    enum native_mode mode = NO_OP;
    const struct bvm_native binding = {.call = native_probe, .user = &mode};
    struct bvm vm = {
        .code = code, .code_size = sizeof(code), .natives = &binding, .native_count = 1,
    };
    CHECK(bvm_exec_raw(&vm) == BVM_OK && vm.result_count == 0 && !vm.busy);
    mode = NEGATIVE;
    /* Observe the callback's failure so a bypass of stackless dispatch cannot pass. */
    CHECK(bvm_exec_raw(&vm) == BVM_ERR_NATIVE && vm.result_count == 0 && !vm.busy);
    return true;
}

static struct bvm *direct_active;

static int direct_subtract(struct bvm_native_stack *frame, void *user)
{
    uint32_t right, left;
    int32_t value = 99;
    if (user != NULL || bvm_exec_raw(direct_active) != BVM_ERR_BUSY ||
        bvm_push_i32(direct_active, 99) != BVM_ERR_BUSY ||
        bvm_pop_i32(direct_active, &value) != BVM_ERR_BUSY || value != 99 ||
        bvm_call_native(direct_active, direct_subtract, 2, 1) != BVM_ERR_BUSY ||
        !bvm_native_pop(frame, &right) || !bvm_native_pop(frame, &left)) {
        return -1;
    }
    return bvm_native_push(frame, left - right) ? 1 : -1;
}

static int direct_bad_count(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t cell;
    if (!bvm_native_pop(frame, &cell) || !bvm_native_push(frame, 99)) {
        return -1;
    }
    return 0;
}

static int direct_fault(struct bvm_native_stack *frame, void *user)
{
    (void)direct_bad_count(frame, user);
    return -1;
}

static bool direct_stack_test(void)
{
    const uint8_t halt[] = {0};
    uint32_t stack[3];
    struct bvm vm = {.stack = stack, .stack_capacity = 3};
    int32_t value = 99;
    CHECK(bvm_pop_i32(&vm, &value) == BVM_ERR_STACK && value == 99);
    CHECK(bvm_push_i32(&vm, INT32_MIN) == BVM_OK);
    CHECK(bvm_call_native(&vm, direct_subtract, 2, 1) == BVM_ERR_STACK);
    CHECK(bvm_push_i32(&vm, 10) == BVM_OK);
    CHECK(bvm_push_i32(&vm, 20) == BVM_OK);
    CHECK(bvm_push_i32(&vm, 30) == BVM_ERR_STACK);
    CHECK(bvm_pop_i32(&vm, NULL) == BVM_ERR_ARGUMENT);
    CHECK(bvm_call_native(&vm, NULL, 2, 1) == BVM_ERR_ARGUMENT);
    CHECK(bvm_call_native(&vm, direct_subtract, 2, 3) == BVM_ERR_STACK);
    CHECK(!vm.busy && vm.result_count == 3);
    direct_active = &vm;
    const enum bvm_status status = bvm_call_native(&vm, direct_subtract, 2, 1);
    direct_active = NULL;
    CHECK(status == BVM_OK && !vm.busy && vm.result_count == 2);
    CHECK(bvm_pop_i32(&vm, &value) == BVM_OK && value == -10);

    CHECK(bvm_push_i32(&vm, 10) == BVM_OK);
    CHECK(bvm_call_native(&vm, direct_bad_count, 1, 1) == BVM_ERR_NATIVE_EFFECT);
    CHECK(!vm.busy && vm.result_count == 1);
    CHECK(bvm_push_i32(&vm, 20) == BVM_OK);
    CHECK(bvm_call_native(&vm, direct_fault, 1, 1) == BVM_ERR_NATIVE);
    CHECK(!vm.busy && vm.result_count == 1);
    CHECK(bvm_pop_i32(&vm, &value) == BVM_OK && value == INT32_MIN);
    CHECK(bvm_pop_i32(&vm, &value) == BVM_ERR_STACK && value == INT32_MIN);

    vm.code = halt;
    vm.code_size = sizeof halt;
    CHECK(bvm_push_i32(&vm, 7) == BVM_OK);
    CHECK(bvm_exec_raw(&vm) == BVM_OK && vm.result_count == 0);
    return true;
}

int main(void)
{
    return encodings() && program_size_boundaries() && branch_boundaries() &&
           stack_trace() && truncated_operands() && runtime_faults() && invalid_configuration() &&
           native_trace_test() && native_stack_growth() && native_faults() &&
           native_without_stack() && direct_stack_test() ? 0 : 1;
}
