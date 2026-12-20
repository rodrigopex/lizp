#ifndef BVM_NATIVE_FRAME_INTERNAL_H
#define BVM_NATIVE_FRAME_INTERNAL_H

#include "bvm.h"

/* Private layout. Native consumers outside the in-tree experiment use
 * the opaque frame and the public bvm_native_pop/push functions. */
struct bvm_native_stack {
    uint32_t *cells;
    size_t args_left;
    size_t results_written;
    size_t result_limit;
    bool failed;
};

#ifndef BVM_FRAME_INLINE
#define BVM_FRAME_INLINE static inline
#endif

BVM_FRAME_INLINE bool bvm_frame_pop(struct bvm_native_stack *stack, uint32_t *cell)
{
    if (stack->failed || stack->args_left == 0u || cell == NULL) {
        stack->failed = true;
        return false;
    }
    --stack->args_left;
    *cell = stack->cells[stack->args_left];
    return true;
}

BVM_FRAME_INLINE bool bvm_frame_push(struct bvm_native_stack *stack, uint32_t cell)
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

#undef BVM_FRAME_INLINE

#endif
