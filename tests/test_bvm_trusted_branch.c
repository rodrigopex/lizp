#include "bvm_internal.h"

#include <stdio.h>

int main(void)
{
    /* Both targets contain a HALT byte; only offset 9 starts an instruction. */
    uint8_t code[] = {
        BVM_OP_JMP, 5, 0, BVM_OP_PUSH, BVM_LITERAL_U32, 0, 0, 0, 0, BVM_OP_HALT,
    };
    struct bvm raw = {.code = code, .code_size = sizeof(code)};
    if (bvm_exec_raw(&raw) != BVM_ERR_BRANCH || raw.busy || raw.result_count != 0u) {
        fputs("trusted-core raw executor accepted a branch into an operand\n", stderr);
        return 1;
    }
    code[1] = 9;
    if (bvm_exec_raw(&raw) != BVM_OK || raw.busy || raw.result_count != 0u) {
        fputs("trusted-core raw executor rejected a valid forward branch\n", stderr);
        return 1;
    }
    return 0;
}
