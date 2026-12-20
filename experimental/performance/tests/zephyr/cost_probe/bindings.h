#ifndef BVM_COST_PROBE_BINDINGS_H
#define BVM_COST_PROBE_BINDINGS_H

#ifdef BVM_COST_PROBE_STD
#include "bvm_std.h"
#define cost_add bvm_std_i32_add
#define cost_mul bvm_std_i32_mul
#else
#include "heavy_native.h"
#define cost_add heavy_add
#define cost_mul heavy_mul
#endif

int probe_observe(struct bvm_native_stack *frame, void *user);
int probe_noop(struct bvm_native_stack *frame, void *user);
int probe_pass(struct bvm_native_stack *frame, void *user);

#endif
