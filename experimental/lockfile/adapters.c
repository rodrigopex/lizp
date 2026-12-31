#include "sensor.h"
#include "adapters.h"

struct sensor_sample current_sample = {.valid = true, .temperature = 25};

int32_t sensor_read(struct sensor_sample *sample, uint32_t raw)
{
    return sample == &current_sample && raw == 42 ? sample->temperature : -1;
}

void alarm_activate(int32_t temperature)
{
    (void)temperature;
}

int32_t fetch_temperature(void *user, uint32_t raw)
{
    (void)user;
    return sensor_read(&current_sample, raw);
}

bool sample_valid(void *user)
{
    (void)user;
    return current_sample.valid;
}

void activate(void *user, int32_t temperature)
{
    (void)user;
    alarm_activate(temperature);
}
