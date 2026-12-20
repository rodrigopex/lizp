#include "device.h"
#include "policy.h"
#include "scenario.h"

#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>

#ifdef CONFIG_CONTROLLER_TIMING
#include <inttypes.h>
#include <zephyr/timing/timing.h>

#if !defined(CONFIG_CORTEX_M_DWT) || defined(CONFIG_BOARD_HAS_TIMING_FUNCTIONS) || \
    defined(CONFIG_SOC_HAS_TIMING_FUNCTIONS)
#error "Controller timing requires the Cortex-M DWT backend"
#endif
#endif

K_THREAD_STACK_DEFINE(policy_stack, 2048);
static struct k_thread policy_thread;
static struct device_output trace[ARRAY_SIZE(scenario)];
static bool completed;
#ifdef CONFIG_CONTROLLER_TIMING
static uint64_t pass_cycles;
#endif

static void run_scenario(void *unused1, void *unused2, void *unused3)
{
    (void)unused1;
    (void)unused2;
    (void)unused3;
    bool low_power = false;

#ifdef CONFIG_CONTROLLER_TIMING
    timing_t start = timing_counter_get();
#endif
    for (size_t i = 0; i < ARRAY_SIZE(scenario); ++i) {
        const struct device_sample *const sample = &scenario[i];
        device_begin_tick(sample);
        if (sample->low_power != low_power) {
            low_power = sample->low_power;
            if (!policy_set_low_power(low_power)) {
                return;
            }
        }
        if (!policy_tick()) {
            return;
        }
        trace[i] = device_get_output();
    }
#ifdef CONFIG_CONTROLLER_TIMING
    timing_t end = timing_counter_get();
    pass_cycles = timing_cycles_get(&start, &end);
#endif
    completed = true;
}

static bool run_pass(const char *label)
{
    completed = false;
    /* Starting a new thread refills the same stack with Zephyr's watermark
     * pattern. Inspect it after join so console output is not measured. */
    k_tid_t worker = k_thread_create(&policy_thread, policy_stack,
                                    K_THREAD_STACK_SIZEOF(policy_stack), run_scenario,
                                    NULL, NULL, NULL, K_PRIO_PREEMPT(1), 0u, K_NO_WAIT);
    if (k_thread_join(worker, K_FOREVER) != 0 || !completed) {
        return false;
    }
    size_t unused;
    if (k_thread_stack_space_get(worker, &unused) != 0) {
        return false;
    }
#ifdef CONFIG_CONTROLLER_TIMING
    printk("CYCLES %s %" PRIu64 "\n", label, pass_cycles);
#endif
    printk("STACK %s %zu/%zu\n", label, policy_thread.stack_info.size - unused,
           policy_thread.stack_info.size);
    for (size_t i = 0; i < ARRAY_SIZE(trace); ++i) {
        const struct device_output result = trace[i];
        printk("TRACE %s %zu %u %u %d\n", label, i, (unsigned int)result.fan,
               (unsigned int)result.fault, result.reported ? (int)result.report : -1);
    }
    return true;
}

int main(void)
{
#ifdef CONFIG_CONTROLLER_TIMING
    timing_init();
    timing_start();
    printk("DWT HZ %" PRIu64 "\n", timing_freq_get());
#endif
    if (!run_pass("first") || !run_pass("steady")) {
        printk("CONTROLLER FAILED\n");
        return 1;
    }
    printk("CONTROLLER DONE\n");
    return 0;
}
