#ifndef HEAVY_POLICY_H
#define HEAVY_POLICY_H

#include <stdbool.h>

enum heavy_entry { HEAVY_TICK, HEAVY_PAUSE, HEAVY_RESUME, HEAVY_RESET };

bool heavy_run(enum heavy_entry entry);

#endif
