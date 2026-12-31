#ifndef TRIAL_BINDINGS_H
#define TRIAL_BINDINGS_H

#include <stdbool.h>
#include <stdint.h>

bool read_valid(void *user);
uint32_t read_celsius(void *user, uint32_t raw);
uint32_t read_fahrenheit(void *user, uint32_t raw);
int32_t read_signed(void *user, uint32_t raw);
uint32_t read_history(void *user, uint32_t index);
uint32_t record_history(void *user, uint32_t raw);
uint32_t read_id(void *user);

#endif
