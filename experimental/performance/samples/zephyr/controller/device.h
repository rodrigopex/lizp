#ifndef CONTROLLER_DEVICE_H
#define CONTROLLER_DEVICE_H

#include <stdbool.h>
#include <stdint.h>

struct device_sample {
    int32_t temperature;
    bool low_power;
    bool sensor_failed;
    bool acknowledge;
    bool heartbeat;
};

struct device_output {
    bool fan;
    bool fault;
    bool reported;
    uint32_t report;
};

void device_begin_tick(const struct device_sample *sample);
struct device_output device_get_output(void);

/* These same device operations serve the C policies and the Lizp adapters. */
bool device_sensor_failed(void *user);
bool device_acknowledge(void *user);
void device_set_fault(void *user, bool fault);
int32_t device_temperature(void *user);
bool device_fault(void *user);
void device_set_fan(void *user, bool fan);
uint32_t device_status(void *user);
bool device_heartbeat(void *user);
void device_report(void *user, uint32_t status);

#endif
