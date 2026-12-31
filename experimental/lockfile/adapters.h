#include <stdbool.h>
#include <stdint.h>

int32_t fetch_temperature(void *user, uint32_t raw);
bool sample_valid(void *user);
void activate(void *user, int32_t temperature);
