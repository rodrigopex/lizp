#ifndef HEAVY_WORKLOAD_H
#define HEAVY_WORKLOAD_H

#include <stdbool.h>
#include <stdint.h>

void heavy_publish(void *user, int32_t job, int32_t result, int32_t letter_sum);
bool heavy_even(void *user, int32_t value);

#endif
