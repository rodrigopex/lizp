#include "device.h"
#include "policy.h"

#include <stddef.h>

static bool low_power;
static bool fault_latched;
static bool fan;
static uint32_t restart_delay;
static uint32_t last_report;

bool policy_set_low_power(bool enabled)
{
    low_power = enabled;
    return true;
}

bool policy_tick(void)
{
    if (device_sensor_failed(NULL)) {
        fault_latched = true;
    } else if (device_acknowledge(NULL)) {
        fault_latched = false;
    }
    device_set_fault(NULL, fault_latched);

    bool next_fan = false;
    if (!device_fault(NULL)) {
        next_fan = fan ? device_temperature(NULL) > (low_power ? 30 : 26)
                       : restart_delay == 0u &&
                             device_temperature(NULL) >= (low_power ? 35 : 30);
    }
    if (fan && !next_fan) {
        restart_delay = 2u;
    } else if (restart_delay != 0u) {
        --restart_delay;
    }
    fan = next_fan;
    device_set_fan(NULL, fan);

    const uint32_t status = device_status(NULL);
    if (status != last_report || device_heartbeat(NULL)) {
        last_report = status;
        device_report(NULL, status);
    }
    return true;
}
