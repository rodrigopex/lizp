#ifndef MONITORING_BOARD_API_H
#define MONITORING_BOARD_API_H

#include <stdbool.h>
#include <stdint.h>

struct calibration {
#if MONITOR_LAYOUT_B
    uint32_t board_revision;
#endif
    uint32_t gain;
};

struct sensor_sample {
#if MONITOR_LAYOUT_B
    struct calibration calibration;
    int32_t temperature;
    bool valid;
#else
    bool valid;
    int32_t temperature;
    struct calibration calibration;
#endif
};

void monitor_calibrate(void *user, struct calibration *value);
void monitor_alarm(void *user, const struct calibration *value);
void monitor_display(void *user, const char *message);

#endif
