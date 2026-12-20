#include "bench.h"

static int32_t configure(int32_t threshold)
{
    int32_t status = bench_period(NULL, 1000u);
    if (status != 0) {
        return status;
    }
    status = bench_threshold(NULL, threshold);
    return status == 0 ? bench_start(NULL) : status;
}

bool bench_run(enum sampling_step step, int32_t *status)
{
    switch (step) {
    case REJECTED: *status = configure(101); return true;
    case RETRY: *status = configure(35); return true;
    case LOW_POWER: *status = bench_period(NULL, 10000u); return true;
    case NORMAL: *status = bench_period(NULL, 1000u); return true;
    default: return false;
    }
}
