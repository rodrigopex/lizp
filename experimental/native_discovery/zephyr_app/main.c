#include "board_api.h"
#include "lz_vms.h"
#include <zephyr/sys/printk.h>

const struct gpio_dt_spec board_pin = {.port = DEVICE_DT_GET(DT_NODELABEL(gpio0)), .pin = 1};
ZBUS_CHAN_DEFINE(event_chan, uint32_t, NULL, NULL, ZBUS_OBSERVERS_EMPTY, ZBUS_MSG_INIT(0));

int main(void)
{
    struct bvm_vm *vm = LZ_VM_GET(board);
    if (bvm_init(vm).status != BVM_OK) goto fail;
    for (uint32_t i = 0; i < 2; ++i) {
        uint32_t result;
        if (bvm_vm_push_u32(vm, BOARD_BAUD + i) != BVM_OK ||
            bvm_vm_run(vm, BVM_CALL_THREAD) != BVM_OK ||
            bvm_vm_pop_u32(vm, &result) != BVM_OK ||
            result != (i == 0 ? sizeof(uint32_t) : 0u)) goto fail;
        printk("baud=%u result=%u\n", (unsigned)(BOARD_BAUD + i), (unsigned)result);
    }
    if (bvm_vm_deinit(vm) != BVM_OK) goto fail;
    printk("PASS: discovery channel=%u\n", (unsigned)sizeof(struct zbus_channel));
    return 0;
fail:
    printk("FAIL: discovery\n");
    return 1;
}
