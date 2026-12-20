#ifndef CONTROLLER_POLICY_H
#define CONTROLLER_POLICY_H

#include <stdbool.h>

/* The harness sends a mode change before the next tick. A tick always runs
 * fault handling, climate control, then reporting, in that order. */
bool policy_set_low_power(bool low_power);
bool policy_tick(void);

#endif
