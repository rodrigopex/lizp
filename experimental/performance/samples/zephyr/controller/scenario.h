#ifndef CONTROLLER_SCENARIO_H
#define CONTROLLER_SCENARIO_H

#include "device.h"

/* Ends in the starting policy state: normal mode, fan and fault off, no
 * restart delay, and last reported status zero. Warm VMs can run it again. */
static const struct device_sample scenario[] = {
    /* temperature, low power, sensor failed, acknowledge, heartbeat */
    {24, false, false, false, true},
    {29, false, false, false, false},
    {30, false, false, false, false},
    {27, false, false, false, false},
    {26, false, false, false, false},
    {36, true,  false, false, false},
    {35, true,  false, false, false},
    {34, true,  false, false, false},
    {35, true,  false, false, false},
    {31, true,  false, false, false},
    {36, true,  true,  false, false},
    {36, true,  true,  true,  false},
    {36, true,  false, false, false},
    {36, true,  false, true,  false},
    {36, true,  true,  false, false},
    {36, true,  false, true,  false},
    {36, true,  false, false, false},
    {36, true,  false, false, false},
    {34, true,  false, false, true},
    {30, true,  false, false, false},
    {31, false, false, false, false},
    {30, false, false, false, false},
    {30, false, false, false, false},
    {26, false, false, false, false},
    {25, false, false, false, false},
    {27, false, false, false, false},
};

#endif
