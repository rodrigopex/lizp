#include "lizp.h"
#include <zephyr/init.h>
#include <zephyr/sys/printk.h>

#ifdef CONFIG_LIZP_AUTO_INIT
/* SYS_INIT ignores the return code. Retain the per-machine result as well. */
#define LZ_START(n, priority)                                        \
    static int start_##n(void)                                      \
    {                                                               \
        lz_load_result result = lz_vm_init(LZ_VM_GET(n));           \
        printk("init " #n " %d %d\n", priority, result.status);    \
        return result.status == LZ_OK ? 0 : -1;                     \
    }                                                               \
    SYS_INIT(start_##n, APPLICATION, priority);
LZ_FOREACH_AUTO_INIT_VM(LZ_START)
#endif
