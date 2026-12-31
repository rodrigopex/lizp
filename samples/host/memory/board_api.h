#ifndef MEMORY_BOARD_API_H
#define MEMORY_BOARD_API_H

#include <stdint.h>

uint32_t board_add(void *user, uint32_t left, uint32_t right);
uint32_t board_scale(void *user, uint32_t value);

#endif
