#ifndef EXPERIMENT_FORMAT_H
#define EXPERIMENT_FORMAT_H

#include "bvm_vm.h"
#include "fixture.h"

/* The envelope and its inner package are borrowed together. Only replace the
 * active image after both the envelope and the ordinary BVM package pass. */
struct pool {
    const uint8_t *image;
    uint16_t literals[MAX_LITERALS];
    uint8_t count;
#if PLAN
    const uint8_t *operations;
    uint8_t length;
#endif
};

struct label {
    char bytes[8];
};

struct panel {
    struct pool pool;
    const struct label *label; /* valid only during one synchronous invocation */
    char message[BUFFER_BYTES];
    uint8_t used;
    bool complete;
    bool displayed;
};

bool install(struct bvm_vm *vm, struct panel *panel, const uint8_t *bytes, size_t size);
int fmt_display(struct bvm_native_stack *frame, void *user);
#if PLAN
int fmt_execute(struct bvm_native_stack *frame, void *user);
#else
int fmt_begin(struct bvm_native_stack *frame, void *user);
int fmt_text(struct bvm_native_stack *frame, void *user);
int fmt_label(struct bvm_native_stack *frame, void *user);
int fmt_signed(struct bvm_native_stack *frame, void *user);
int fmt_unsigned(struct bvm_native_stack *frame, void *user);
int fmt_hex(struct bvm_native_stack *frame, void *user);
#endif

#endif
