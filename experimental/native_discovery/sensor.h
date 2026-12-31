#ifndef SENSOR_H
#define SENSOR_H

#include <stdbool.h>
#include <stdint.h>

#define SENSOR_COUNT (2 * 4)
#define SENSOR_LIMIT 80

typedef uint16_t channel_id_t;
typedef channel_id_t sensor_id_t;

struct device;
enum sensor_status { SENSOR_OFF, SENSOR_READY, SENSOR_ERROR = 100 };

struct calibration {
    int16_t offset;
    uint16_t scale;
};

struct sensor_sample {
    sensor_id_t id;
    int32_t temperature;
#if WITH_HUMIDITY
    float humidity;
#endif
    bool valid;
    enum sensor_status status;
    struct calibration calibration;
    uint16_t history[SENSOR_COUNT];
    union {
        uint32_t raw;
        struct { uint16_t x, y; } coordinates;
    } payload;
};

extern struct sensor_sample current_sample;
extern const struct calibration factory_calibration;
int32_t sensor_read(struct sensor_sample *sample, uint32_t raw);
void alarm_activate(int32_t temperature);

/* Discovery-only prototypes. Neither has a definition in the linked image. */
int32_t sensor_calibrate(struct sensor_sample *sample, const struct calibration *config,
                         int32_t offset);
bool sensor_ready(const struct device *device);

/* Deliberately outside the selected interface. */
void sensor_reset(void);

#endif
