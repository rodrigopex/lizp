#ifndef BVM_SAMPLING_BENCH_H
#define BVM_SAMPLING_BENCH_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum sampling_step { REJECTED, RETRY, LOW_POWER, NORMAL, STEP_COUNT };

int32_t bench_period(void *user, uint32_t period);
int32_t bench_threshold(void *user, int32_t threshold);
int32_t bench_start(void *user);
struct bvm_native_stack;
int bench_equal(struct bvm_native_stack *stack, void *user);
bool bench_run(enum sampling_step step, int32_t *status);

#endif
