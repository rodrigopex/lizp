#ifndef BOARD_API_H
#define BOARD_API_H

#include <stdint.h>

struct calibration {
    uint16_t limit;
    uint32_t board_value;
};

struct sample {
    uint32_t sequence;
    struct calibration calibration;
};

struct alarm {
    uint32_t code;
};

uint32_t board_adjust(void *user, struct calibration *temporary, uint32_t delta,
                       const struct calibration *source);
uint32_t board_inspect(void *user, const struct calibration *value);
uint32_t board_default(void *user, uint32_t value);

#endif
