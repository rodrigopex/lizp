#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#ifdef DEBOUNCE_BVM
#include "lz_vms.h"
#endif

int main(void)
{
#ifdef DEBOUNCE_BVM
    struct bvm_vm *const vm = LZ_VM_GET(debounce);
    if (bvm_init(vm).status != BVM_OK) {
        return 1;
    }
#else
    uint32_t stable = 0, different = 0;
#endif
    bool ok = true;
    for (int ch = getchar(); ch != EOF; ch = getchar()) {
        if (ch == '\n') {
            continue;
        }
        if (ch != '0' && ch != '1') {
            ok = false;
            break;
        }
        const uint32_t level = (uint32_t)(ch - '0');
        uint32_t result;
#ifdef DEBOUNCE_BVM
        if (bvm_vm_push_u32(vm, level) != BVM_OK ||
            bvm_vm_run(vm, BVM_CALL_THREAD) != BVM_OK ||
            bvm_vm_pop_u32(vm, &result) != BVM_OK) {
            ok = false;
            break;
        }
#else
        if (level == stable) {
            different = 0;
        } else if (++different == 3u) {
            stable = level;
            different = 0;
        }
        result = stable;
#endif
        if (result > 1u || putchar((int)result + '0') == EOF) {
            ok = false;
            break;
        }
    }
#ifdef DEBOUNCE_BVM
    if (bvm_vm_deinit(vm) != BVM_OK) {
        ok = false;
    }
#endif
    return ok && !ferror(stdin) && putchar('\n') != EOF ? 0 : 1;
}
