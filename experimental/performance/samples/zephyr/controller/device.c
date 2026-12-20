#include "device.h"

static const struct device_sample *input;
static struct device_output output;

void device_begin_tick(const struct device_sample *sample)
{
    input = sample;
    output.reported = false;
}

struct device_output device_get_output(void)
{
    return output;
}

bool device_sensor_failed(void *user)
{
    (void)user;
    return input->sensor_failed;
}

bool device_acknowledge(void *user)
{
    (void)user;
    return input->acknowledge;
}

void device_set_fault(void *user, bool fault)
{
    (void)user;
    output.fault = fault;
}

int32_t device_temperature(void *user)
{
    (void)user;
    return input->temperature;
}

bool device_fault(void *user)
{
    (void)user;
    return output.fault;
}

void device_set_fan(void *user, bool fan)
{
    (void)user;
    output.fan = fan;
}

uint32_t device_status(void *user)
{
    (void)user;
    return (output.fan ? 1u : 0u) | (output.fault ? 2u : 0u) |
           (input->low_power ? 4u : 0u);
}

bool device_heartbeat(void *user)
{
    (void)user;
    return input->heartbeat;
}

void device_report(void *user, uint32_t status)
{
    (void)user;
    output.reported = true;
    output.report = status;
}
