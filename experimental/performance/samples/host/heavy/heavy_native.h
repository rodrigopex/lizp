#ifndef HEAVY_NATIVE_H
#define HEAVY_NATIVE_H

#include "bvm.h"
#include "heavy_workload.h"

int heavy_add(struct bvm_native_stack *frame, void *user);
int heavy_sub(struct bvm_native_stack *frame, void *user);
int heavy_mul(struct bvm_native_stack *frame, void *user);
int heavy_equal(struct bvm_native_stack *frame, void *user);
int heavy_less(struct bvm_native_stack *frame, void *user);

#endif
