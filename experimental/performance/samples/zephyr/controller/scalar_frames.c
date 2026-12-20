#include "bindings.h"

static bool pop_pair(struct bvm_native_stack *frame, uint32_t *left, uint32_t *right)
{
    return bvm_native_pop(frame, right) && bvm_native_pop(frame, left);
}

int scalar_i32_ge(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t left, right;
    if (!pop_pair(frame, &left, &right)) {
        return -1;
    }
    return bvm_native_push(frame, bvm_cell_as_i32(left) >= bvm_cell_as_i32(right)) ? 1 : -1;
}

int scalar_i32_gt(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t left, right;
    if (!pop_pair(frame, &left, &right)) {
        return -1;
    }
    return bvm_native_push(frame, bvm_cell_as_i32(left) > bvm_cell_as_i32(right)) ? 1 : -1;
}

int scalar_u32_ne(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t left, right;
    if (!pop_pair(frame, &left, &right)) {
        return -1;
    }
    return bvm_native_push(frame, left != right) ? 1 : -1;
}

int scalar_u32_sub(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t left, right;
    if (!pop_pair(frame, &left, &right) || left < right) {
        return -1;
    }
    return bvm_native_push(frame, left - right) ? 1 : -1;
}
