#include "heavy_workload.h"

bool heavy_even(void *user, int32_t value)
{
    (void)user;
    return value % 2 == 0;
}
