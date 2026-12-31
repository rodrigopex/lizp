#ifndef TRIAL_TEXT_H
#define TRIAL_TEXT_H
#include "bvm_package.h"

int text_format(struct bvm_native_stack *frame, void *user);
int text_display(struct bvm_native_stack *frame, void *user);
int literal_display(struct bvm_native_stack *frame, void *user);
/* Synchronous test sink. Neither pointer is retained by the application. */
void display_text(const char *text, size_t length);
#endif
