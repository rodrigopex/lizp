#ifndef CONTROLLER_BINDINGS_H
#define CONTROLLER_BINDINGS_H

#include "bvm.h"
#include "device.h"

int scalar_i32_ge(struct bvm_native_stack *frame, void *user);
int scalar_i32_gt(struct bvm_native_stack *frame, void *user);
int scalar_u32_ne(struct bvm_native_stack *frame, void *user);
int scalar_u32_sub(struct bvm_native_stack *frame, void *user);

#endif
