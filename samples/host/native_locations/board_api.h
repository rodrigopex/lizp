#ifndef BOARD_API_H
#define BOARD_API_H

#include "bvm.h"

/* Both build variants keep the same logical declarations. B moves the root
 * and nested members, with different unexposed fields around them. */
struct metrics {
#if BOARD_LAYOUT_B
    uint32_t sequence;
    int32_t offset;
    bool enabled;
    uint32_t private_tag;
    uint16_t count;
#else
    uint16_t count;
    bool enabled;
    int32_t offset;
    uint32_t sequence;
    uint32_t private_tag;
#endif
};

struct measurement {
#if BOARD_LAYOUT_B
    struct metrics reference;
    uint32_t board_only;
    struct metrics current;
#else
    struct metrics current;
    struct metrics reference;
    uint32_t board_only;
#endif
};

int probe_check(struct bvm_native_stack *stack, void *user);

#endif
