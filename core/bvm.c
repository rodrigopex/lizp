#include "bvm_internal.h"

struct bvm_native_stack {
    uint32_t *cells;
    size_t args_left;
    size_t results_written;
    size_t result_limit;
    bool failed;
};

bool bvm_native_pop(struct bvm_native_stack *stack, uint32_t *cell)
{
    if (stack->failed || stack->args_left == 0u || cell == NULL) {
        stack->failed = true;
        return false;
    }
    --stack->args_left;
    *cell = stack->cells[stack->args_left];
    return true;
}

bool bvm_native_push(struct bvm_native_stack *stack, uint32_t cell)
{
    if (stack->failed || stack->args_left != 0u ||
        stack->results_written == stack->result_limit) {
        stack->failed = true;
        return false;
    }
    stack->cells[stack->results_written] = cell;
    ++stack->results_written;
    return true;
}

static enum bvm_status invoke_native(uint32_t *stack, size_t capacity, size_t *depth,
                                     const struct bvm_native *native, const uint8_t *types,
                                     enum bvm_status fault)
{
    const size_t args = native->args;
    const size_t results = native->results;
    if (native->call == NULL) {
        return fault;
    }
    if (args > *depth) {
        return BVM_ERR_STACK;
    }
    const size_t base = *depth - args;
    if (results > capacity - base) {
        return BVM_ERR_STACK;
    }
    struct bvm_native_stack frame = {
        .cells = args == 0u && results == 0u ? NULL : &stack[base],
        .args_left = args,
        .result_limit = results,
    };
    /* The wrapper can overwrite argument cells. On failure only the prefix
     * below the frame is still live. */
    *depth = base;
    const int result = native->call(&frame, native->user);
    if (result < 0) {
        return fault;
    }
    if ((unsigned int)result != results || frame.failed ||
        frame.args_left != 0u || frame.results_written != results) {
        return BVM_ERR_NATIVE_EFFECT;
    }
    if (types != NULL) {
        for (size_t i = 0; i < results; ++i) {
            if (!bvm_cell_valid(types[args + i], frame.cells[i])) {
                return BVM_ERR_NATIVE_EFFECT;
            }
        }
    }
    *depth = base + frame.results_written;
    return BVM_OK;
}

static enum bvm_status call_native(const struct bvm_execution *vm, size_t ordinal,
                                   size_t *depth)
{
#ifdef BVM_TRUSTED_EMBEDDED
    if (ordinal >= vm->native_count) {
        return BVM_ERR_NATIVE_FAULT;
    }
    return invoke_native(vm->stack, vm->stack_capacity, depth,
                         &vm->raw_natives[ordinal], NULL, BVM_ERR_NATIVE_FAULT);
#else
    /* Non-trusted builds only mark admitted packages as validated. */
    const enum bvm_status fault = vm->code_validated ? BVM_ERR_NATIVE_FAULT : BVM_ERR_NATIVE;
    if (ordinal >= vm->native_count) {
        return fault;
    }
    if (!vm->code_validated) {
        return invoke_native(vm->stack, vm->stack_capacity, depth,
                             &vm->raw_natives[ordinal], NULL, fault);
    }
    const struct bvm_native_authority *binding = vm->bindings[ordinal];
    if (binding == NULL) {
        return fault;
    }
    const struct bvm_native native = {
        .call = binding->call,
        .user = binding->user,
        .args = binding->signature.argc,
        .results = binding->signature.resultc,
    };
    return invoke_native(vm->stack, vm->stack_capacity, depth,
                         &native, binding->signature.types, fault);
#endif
}

static bool branch_boundary(const uint8_t *next, const uint8_t *target)
{
    /* Scan only skipped instructions, never bytes past the target. */
    while (next < target) {
        const size_t width = bvm_instruction_width(*next);
        if (width == 0u || width > (size_t)(target - next)) {
            return false;
        }
        next += width;
    }
    return true;
}

static inline bool advance(const uint8_t **pc, const uint8_t *end, size_t width)
{
    if (width > (size_t)(end - *pc)) {
        return false;
    }
    *pc += width;
    return true;
}

/* Admission fixed the path, witness types and permissions; invocation
 * preflight fixed the root type and borrow mode. Narrow before mutation. */
static uint32_t location_load(const struct bvm_execution *vm, size_t ordinal)
{
    const struct bvm_location_plan *place = &vm->locations[ordinal];
    const struct bvm_object_loan *loan = &vm->objects[place->private_object];
    const void *p = loan->rights == BVM_LOCATION_RW ? loan->object.write : loan->object.read;
    for (size_t i = 0; i < place->private_depth; ++i) {
        p = place->private_path[i]->read(p);
    }
    switch (place->private_path[place->private_depth - 1u]->representation) {
    case BVM_LOCATION_BOOL: return *(const bool *)p ? 1u : 0u;
    case BVM_LOCATION_I32: return (uint32_t)*(const int32_t *)p;
    case BVM_LOCATION_U16: return *(const uint16_t *)p;
    default: return *(const uint32_t *)p;
    }
}

static bool location_store(const struct bvm_execution *vm, size_t ordinal, uint32_t cell)
{
    const struct bvm_location_plan *place = &vm->locations[ordinal];
    const uint8_t repr = place->private_path[place->private_depth - 1u]->representation;
    if ((repr == BVM_LOCATION_U16 && cell > UINT16_MAX) ||
        (repr == BVM_LOCATION_BOOL && cell > 1u)) {
        return false;
    }
    void *p = vm->objects[place->private_object].object.write;
    for (size_t i = 0; i < place->private_depth; ++i) {
        p = place->private_path[i]->write(p);
    }
    switch (repr) {
    case BVM_LOCATION_BOOL: *(bool *)p = cell != 0u; break;
    case BVM_LOCATION_I32: *(int32_t *)p = bvm_cell_as_i32(cell); break;
    case BVM_LOCATION_U16: *(uint16_t *)p = (uint16_t)cell; break;
    default: *(uint32_t *)p = cell; break;
    }
    return true;
}

enum bvm_status bvm_run(const struct bvm_execution *vm, size_t depth,
                         uint16_t fuel, size_t *result_count)
{
    if (vm->code_size == 0u) {
        return BVM_ERR_NO_HALT;
    }
    /* Entry slices fit in uint16_t, including raw callers' checked spans.
     * Every cursor and difference stays within this one array or its end. */
    const uint8_t *pc = vm->code;
    const uint8_t *const end = pc + vm->code_size;
#ifdef BVM_TRUSTED_EMBEDDED
    (void)fuel; /* Build-checked forward-only code cannot loop. */
#endif
    while (pc < end) {
#ifndef BVM_TRUSTED_EMBEDDED
        if (vm->code_validated) {
            if (fuel == 0u) {
                return BVM_ERR_FUEL;
            }
            --fuel;
        }
#endif
        const uint8_t op = *pc;
        const uint8_t *operand = pc + 1u;

        /* Use the width table with a constant opcode in each handler so the
         * compiler can fold the lookup. Check bounds before reading operands. */
        switch (op) {
        case (uint8_t)BVM_OP_HALT:
            *result_count = depth;
            return BVM_OK;
        case (uint8_t)BVM_OP_PUSH: {
            if (!advance(&pc, end, bvm_instruction_width(BVM_OP_PUSH))) {
                return BVM_ERR_OPERAND;
            }
            const uint32_t cell = bvm_read_u32(&operand[1]);
            const uint8_t type = operand[0];
            if (!bvm_cell_valid(type, cell)) {
                return BVM_ERR_OPERAND;
            }
            if (depth == vm->stack_capacity) {
                return BVM_ERR_STACK;
            }
            vm->stack[depth] = cell;
            ++depth;
            break;
        }
        case (uint8_t)BVM_OP_LOAD:
        case (uint8_t)BVM_OP_STORE: {
            if (!advance(&pc, end, op == (uint8_t)BVM_OP_LOAD
                         ? bvm_instruction_width(BVM_OP_LOAD)
                         : bvm_instruction_width(BVM_OP_STORE))) {
                return BVM_ERR_OPERAND;
            }
            const size_t slot = bvm_read_u16(operand);
            const bool mapped = slot >= vm->data_capacity;
            const size_t place = mapped ? slot - vm->data_capacity : 0u;
            if (mapped && place >= vm->location_count) {
                return BVM_ERR_DATA;
            }
            if (op == (uint8_t)BVM_OP_LOAD) {
                if (depth == vm->stack_capacity) {
                    return BVM_ERR_STACK;
                }
                vm->stack[depth] = mapped ? location_load(vm, place) : vm->data[slot];
                ++depth;
            } else {
                if (depth == 0u) {
                    return BVM_ERR_STACK;
                }
                --depth;
                if (mapped) {
                    if (!location_store(vm, place, vm->stack[depth])) {
                        return BVM_ERR_LOCATION_RANGE;
                    }
                } else {
                    vm->data[slot] = vm->stack[depth];
                }
            }
            break;
        }
        case (uint8_t)BVM_OP_DROP:
            pc += bvm_instruction_width(BVM_OP_DROP); /* No operands. */
            if (depth == 0u) {
                return BVM_ERR_STACK;
            }
            --depth;
            break;
        case (uint8_t)BVM_OP_JMP:
        case (uint8_t)BVM_OP_JZ: {
            if (!advance(&pc, end, op == (uint8_t)BVM_OP_JMP
                         ? bvm_instruction_width(BVM_OP_JMP)
                         : bvm_instruction_width(BVM_OP_JZ))) {
                return BVM_ERR_OPERAND;
            }
            const size_t offset = bvm_read_u16(operand);
            if (offset >= vm->code_size) {
                return BVM_ERR_BRANCH;
            }
            const uint8_t *const target = vm->code + offset;
            if (target < pc) {
                return BVM_ERR_BRANCH;
            }
            if (op == (uint8_t)BVM_OP_JZ) {
                if (depth == 0u) {
                    return BVM_ERR_STACK;
                }
                --depth;
                const uint32_t condition = vm->stack[depth];
                if (condition > 1u) {
                    return BVM_ERR_OPERAND;
                }
                if (condition != 0u) {
                    break;
                }
            }
            if (!vm->code_validated && !branch_boundary(pc, target)) {
                return BVM_ERR_BRANCH;
            }
            pc = target;
            break;
        }
        case (uint8_t)BVM_OP_NATIVE: {
            if (!advance(&pc, end, bvm_instruction_width(BVM_OP_NATIVE))) {
                return BVM_ERR_OPERAND;
            }
            const enum bvm_status status = call_native(vm, bvm_read_u16(operand), &depth);
            if (status != BVM_OK) {
                return status;
            }
            break;
        }
        default:
            return BVM_ERR_OPCODE;
        }
    }
    return BVM_ERR_NO_HALT;
}

enum bvm_status bvm_exec_raw(struct bvm *vm)
{
    if (vm == NULL) {
        return BVM_ERR_ARGUMENT;
    }
    if (vm->busy) {
        return BVM_ERR_BUSY;
    }
    vm->result_count = 0u;
    if (vm->code == NULL || vm->code_size == 0u || vm->code_size > (size_t)UINT16_MAX ||
        (vm->stack == NULL && vm->stack_capacity != 0u) ||
        (vm->data == NULL && vm->data_capacity != 0u) ||
        (vm->natives == NULL && vm->native_count != 0u)) {
        return BVM_ERR_ARGUMENT;
    }
    const struct bvm_execution execution = {
        .code = vm->code,
        .code_size = vm->code_size,
        .stack = vm->stack,
        .stack_capacity = vm->stack_capacity,
        .data = vm->data,
        .data_capacity = vm->data_capacity,
        .native_count = vm->native_count,
        .raw_natives = vm->natives,
        .code_validated = false,
    };
    vm->busy = true;
    const enum bvm_status status = bvm_run(&execution, 0u, 0u, &vm->result_count);
    vm->busy = false;
    return status;
}

static enum bvm_status check_direct_stack(const struct bvm *vm)
{
    if (vm == NULL) {
        return BVM_ERR_ARGUMENT;
    }
    if (vm->busy) {
        return BVM_ERR_BUSY;
    }
    if ((vm->stack == NULL && vm->stack_capacity != 0u) ||
        vm->result_count > vm->stack_capacity) {
        return BVM_ERR_ARGUMENT;
    }
    return BVM_OK;
}

enum bvm_status bvm_push_i32(struct bvm *vm, int32_t value)
{
    const enum bvm_status status = check_direct_stack(vm);
    if (status != BVM_OK) {
        return status;
    }
    if (vm->result_count == vm->stack_capacity) {
        return BVM_ERR_STACK;
    }
    vm->stack[vm->result_count] = (uint32_t)value;
    ++vm->result_count;
    return BVM_OK;
}

enum bvm_status bvm_pop_i32(struct bvm *vm, int32_t *value)
{
    const enum bvm_status status = check_direct_stack(vm);
    if (status != BVM_OK) {
        return status;
    }
    if (value == NULL) {
        return BVM_ERR_ARGUMENT;
    }
    if (vm->result_count == 0u) {
        return BVM_ERR_STACK;
    }
    --vm->result_count;
    *value = bvm_cell_as_i32(vm->stack[vm->result_count]);
    return BVM_OK;
}

enum bvm_status bvm_call_native(struct bvm *vm, bvm_native_fn_t call,
                                uint16_t args, uint16_t results)
{
    const enum bvm_status status = check_direct_stack(vm);
    if (status != BVM_OK) {
        return status;
    }
    if (call == NULL) {
        return BVM_ERR_ARGUMENT;
    }
    const struct bvm_native native = {.call = call, .args = args, .results = results};
    vm->busy = true;
    const enum bvm_status called = invoke_native(vm->stack, vm->stack_capacity,
                                                 &vm->result_count, &native, NULL,
                                                 BVM_ERR_NATIVE);
    vm->busy = false;
    return called;
}
