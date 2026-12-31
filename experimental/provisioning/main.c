#include "lizp.h"
#include "sensor.h"

#ifdef __ZEPHYR__
#include <zephyr/sys/printk.h>
#define report printk
#else
#include <stdio.h>
#define report printf
#endif

extern unsigned trial_calls;
lz_vm *peer_vm(void);
const lz_behavior *peer_image(void);

#define CHECK(expr) do { if (!(expr)) { report("FAIL: line %d\n", __LINE__); return 1; } } while (0)

int main(void)
{
    lz_vm *primary_vm = LZ_VM_GET(primary);
    lz_vm *probe_vm = LZ_VM_GET(probe);
    uint32_t result = 0;
    CHECK(peer_vm() == primary_vm && peer_image() == LZ_BEHAVIOR_GET(replace));
    CHECK(!lz_vm_is_initialized(LZ_VM_GET(secondary)));
    CHECK(!lz_vm_is_initialized(LZ_VM_GET(spare)));
#ifndef CONFIG_LIZP_AUTO_INIT
    CHECK(!lz_vm_is_initialized(primary_vm));
#define INIT(n, priority) CHECK(lz_vm_init(LZ_VM_GET(n)).status == LZ_OK);
    LZ_FOREACH_AUTO_INIT_VM(INIT)
#undef INIT
#endif
    CHECK(lz_vm_is_ready(primary_vm) && lz_vm_is_ready(LZ_VM_GET(fixed)));
    CHECK(lz_vm_is_initialized(LZ_VM_GET(empty)) && !lz_vm_is_ready(LZ_VM_GET(empty)));
    CHECK(LZ_VM_RUN(empty, 0, &result) == LZ_ERR_NO_PROGRAM);
    CHECK(lz_vm_init(LZ_VM_GET(secondary)).status == LZ_OK);
    CHECK(lz_vm_init(LZ_VM_GET(spare)).status == LZ_OK);
    CHECK(!lz_vm_is_ready(LZ_VM_GET(spare)));
#ifdef CONFIG_LIZP_TEST_BAD_PRELOAD
    CHECK(lz_vm_is_initialized(probe_vm) && !lz_vm_is_ready(probe_vm));
    CHECK(lz_vm_init_result(probe_vm).status == LZ_ERR_ADMISSION);
    CHECK(lz_vm_load(probe_vm, LZ_BEHAVIOR_GET(measure)).status == LZ_OK);
#else
    CHECK(lz_vm_init_result(probe_vm).status == LZ_OK);
#endif
    CHECK(lz_vm_is_ready(probe_vm));
    CHECK(lz_vm_load(LZ_VM_GET(empty), LZ_BEHAVIOR_GET(accumulate)).status == LZ_OK);
    CHECK(lz_vm_is_ready(LZ_VM_GET(empty)));
    CHECK(trial_calls == 0);

    unsigned input = 1;
    CHECK(LZ_VM_RUN(primary, input++, &result) == LZ_OK && result == 1 && input == 2);
    CHECK(LZ_VM_RUN(primary, 2, &result) == LZ_OK && result == 3);
    CHECK(LZ_VM_RUN(secondary, 2, &result) == LZ_OK && result == 2);
    CHECK(LZ_VM_RUN(empty, 7, &result) == LZ_OK && result == 7);
    CHECK(lz_vm_load(primary_vm, LZ_BEHAVIOR_GET(identity)).status == LZ_ERR_ADMISSION);
    CHECK(lz_vm_is_ready(primary_vm));
    CHECK(LZ_VM_RUN(primary, 1, &result) == LZ_OK && result == 4);
    CHECK(lz_vm_load(primary_vm, peer_image()).status == LZ_OK);
    CHECK(trial_calls == 5);
    CHECK(LZ_VM_RUN(primary, 9, &result) == LZ_OK && result == 10);
    CHECK(LZ_VM_RUN(secondary, 2, &result) == LZ_OK && result == 4);
    CHECK(lz_vm_load(LZ_VM_GET(fixed), peer_image()).status == LZ_ERR_SEALED);
    CHECK(LZ_VM_RUN(fixed, 42, &result) == LZ_OK && result == 42);
    const struct sensor_sample sample = {.id = 17};
    CHECK(LZ_VM_RUN(probe, &sample, &result) == LZ_OK && result == 17);
    CHECK(LZ_VM_RUN(probe, NULL, &result) == LZ_ERR_ARGUMENT && trial_calls == 8);
#define STOP(n) CHECK(lz_vm_deinit(LZ_VM_GET(n)) == LZ_OK && !lz_vm_is_ready(LZ_VM_GET(n)));
    LZ_FOREACH_VM(STOP)
#undef STOP
    report("PASS: provisioning calls=%u\n", trial_calls);
    return 0;
}
