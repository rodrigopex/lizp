#ifndef BVM_H
#define BVM_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum bvm_status {
    BVM_OK = 0,
    BVM_ERR_ARGUMENT,
    BVM_ERR_BUSY,
    BVM_ERR_OPCODE,
    BVM_ERR_OPERAND,
    BVM_ERR_BRANCH,
    BVM_ERR_STACK,
    BVM_ERR_DATA,
    BVM_ERR_NATIVE,
    BVM_ERR_NATIVE_EFFECT,
    BVM_ERR_NO_HALT,
    /* Package invocation only. */
    BVM_ERR_NO_ENTRY,
    BVM_ERR_CONTEXT,
    BVM_ERR_NATIVE_FAULT,
    BVM_ERR_FUEL,
    /* Package verification failed. */
    BVM_ERR_ADMISSION,
    BVM_ERR_NO_PROGRAM,
    BVM_ERR_SEALED,
    BVM_ERR_NO_RESULT,
    BVM_ERR_RESULT_TYPE,
    BVM_ERR_INPUT_TYPE,
    BVM_ERR_INPUT_COUNT,
    BVM_ERR_LOAN_OVERLAP,
    BVM_ERR_LOCATION_RANGE
};

struct bvm_native_stack;
typedef int (*bvm_native_fn_t)(struct bvm_native_stack *stack, void *user);

struct bvm_native {
    bvm_native_fn_t call;
    void *user;
    uint16_t args;
    uint16_t results;
};

struct bvm {
    const uint8_t *code;
    size_t code_size;
    uint32_t *stack;
    size_t stack_capacity;
    uint32_t *data;
    size_t data_capacity;
    const struct bvm_native *natives;
    size_t native_count;
    /* VM-owned fields; initialize to zero. result_count is the live stack
     * depth between direct calls, or the number of results of bvm_exec_raw. */
    size_t result_count;
    bool busy;
};

/* Direct calls from trusted C; only .stack and .stack_capacity are needed.
 * Cells are untagged: the caller supplies and interprets i32 values.
 * On failure a push or pop leaves the stack and output unchanged.
 * All operations on an instance require caller serialization; reentrant
 * operations from a native on the same instance return BVM_ERR_BUSY. */
enum bvm_status bvm_push_i32(struct bvm *vm, int32_t value);
enum bvm_status bvm_pop_i32(struct bvm *vm, int32_t *value);

/* Calls the wrapper with a NULL user pointer. The top args cells become its
 * bounded frame. On success they are replaced by results cells. A preflight
 * error leaves the stack unchanged; a wrapper fault or effect mismatch drops
 * the args and any partial results, keeping lower cells. C side effects are
 * not rolled back. This API does not use package bindings or grants. */
enum bvm_status bvm_call_native(struct bvm *vm, bvm_native_fn_t call,
                                uint16_t args, uint16_t results);

/* Use the frame supplied to the active wrapper. Pop all arguments before
 * pushing results. Failures are sticky. */
bool bvm_native_pop(struct bvm_native_stack *stack, uint32_t *cell);
bool bvm_native_push(struct bvm_native_stack *stack, uint32_t cell);

/* Decode a two's-complement wire value without an out-of-range signed cast. */
static inline int32_t bvm_cell_as_i32(uint32_t cell)
{
    if (cell <= (uint32_t)INT32_MAX) {
        return (int32_t)cell;
    }
    const uint32_t distance_from_max = (uint32_t)UINT32_MAX - cell;
    return -1 - (int32_t)distance_from_max;
}

#endif
