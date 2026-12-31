#ifndef INDEXED_BOARD_API_H
#define INDEXED_BOARD_API_H

#include <stdbool.h>
#include <stdint.h>

struct channel {
#if BOARD_LAYOUT_B
    uint32_t status;
#endif
    uint16_t duty;
    uint16_t limit;
    bool enabled;
    uint32_t applied;
};

struct sensor {
#if BOARD_LAYOUT_B
    uint32_t generation;
#endif
    uint16_t history[4];
    uint16_t commands[4];
    struct channel channels[3];
    struct channel spares[3];
};

uint32_t board_index(void *user, uint32_t value);
uint32_t board_value(void *user, uint32_t value);
uint32_t board_apply(void *user, const struct channel *source, uint32_t limit, struct channel *destination);

#endif
