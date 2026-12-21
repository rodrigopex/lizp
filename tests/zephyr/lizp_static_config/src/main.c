#include "provisioning.h"

#include <zephyr/sys/printk.h>
#include <zephyr/ztest.h>

ZTEST(lizp_static_config, test_native_queue_provisioning)
{
    zassert_equal(check_queue_provisioning(), 0, "Queue provisioning failed");
    printk("LIZP_STATIC_CONFIG_ZTEST_SUCCESS %s\n", CONFIG_BOARD);
}

ZTEST_SUITE(lizp_static_config, NULL, NULL, NULL, NULL, NULL);
