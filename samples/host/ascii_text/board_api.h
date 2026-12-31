#ifndef ASCII_TEXT_BOARD_API_H
#define ASCII_TEXT_BOARD_API_H

#include "bvm_locations.h"

struct calibration { uint32_t gain; };
struct reading { struct calibration calibration; int32_t value; };

void sample_adjust(void *user, struct calibration *calibration);
int sample_check(struct bvm_native_stack *frame, void *user);
void sample_display(void *user, const char *text);
int sample_display_frame(struct bvm_native_stack *frame, void *user);

/* Test-only backing check, not needed to use the generated machine. */
struct bvm_vm;
struct bvm_behavior_image;
bool ascii_storage_clean(const struct bvm_vm *vm);
bool ascii_authority_checks(const struct bvm_vm *vm, const struct bvm_behavior_image *image);

#endif
