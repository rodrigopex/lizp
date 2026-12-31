#ifndef TRIAL_NATIVES_H
#define TRIAL_NATIVES_H

#include "bvm.h"

int trace_value(struct bvm_native_stack *frame, void *user);
int sample_id(struct bvm_native_stack *frame, void *user);

#endif
