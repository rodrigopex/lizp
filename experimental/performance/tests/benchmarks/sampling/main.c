#include "bench.h"
#include "sampling.h"

#include <inttypes.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/timing/timing.h>

#if !defined(CONFIG_BOARD_NRF52833DK_NRF52833) || !defined(CONFIG_CORTEX_M_DWT) || \
    defined(CONFIG_BOARD_HAS_TIMING_FUNCTIONS) || defined(CONFIG_SOC_HAS_TIMING_FUNCTIONS)
#error "The sampling benchmark requires the nRF52833 DK Cortex-M DWT timing backend"
#endif

static struct sampling device;
static struct {
    unsigned int id;
    int32_t argument, status;
} calls[SAMPLING_TRACE_CAPACITY];
static struct {
    int32_t status, threshold;
    uint32_t period;
    bool configured, started;
    size_t end;
} steps[STEP_COUNT];
static size_t count;
static bool overflow, completed;
static uint64_t cycles;
K_THREAD_STACK_DEFINE(policy_stack, 2048);
static struct k_thread worker;

static int32_t record(unsigned int id, int32_t argument, int32_t status)
{
    if (count == ARRAY_SIZE(calls)) {
        overflow = true;
        return status;
    }
    calls[count].id = id;
    calls[count].argument = argument;
    calls[count].status = status;
    ++count;
    return status;
}

int32_t bench_period(void *user, uint32_t period)
{
    (void)user;
    /* The trace field represents the full u32 argument without narrowing. */
    return record(11u, bvm_cell_as_i32(period), sampling_set_period(&device, period));
}

int32_t bench_threshold(void *user, int32_t threshold)
{
    (void)user;
    return record(12u, threshold, sampling_set_threshold(&device, threshold));
}

int32_t bench_start(void *user)
{
    (void)user;
    return record(13u, 0, sampling_start(&device));
}

#ifdef SAMPLING_BVM
int bench_equal(struct bvm_native_stack *stack, void *user)
{
    (void)user;
    return sampling_i32_eq_frame(stack, &device);
}
#endif

static void run_pass(void *unused0, void *unused1, void *unused2)
{
    (void)unused0;
    (void)unused1;
    (void)unused2;
    timing_t start = timing_counter_get();
    for (enum sampling_step step = REJECTED; step < STEP_COUNT; ++step) {
        if (!bench_run(step, &steps[step].status)) {
            return;
        }
        steps[step].period = device.period_ms;
        steps[step].threshold = device.threshold;
        steps[step].configured = device.threshold_configured;
        steps[step].started = device.started;
        steps[step].end = count;
    }
    timing_t end = timing_counter_get();
    cycles = timing_cycles_get(&start, &end);
    completed = !overflow && count == device.calls && cycles != 0u;
}

static bool measure(const char *label)
{
    device = (struct sampling){0};
    count = 0u;
    overflow = false;
    completed = false;
    k_tid_t thread = k_thread_create(&worker, policy_stack, K_THREAD_STACK_SIZEOF(policy_stack),
                                     run_pass, NULL, NULL, NULL, K_PRIO_PREEMPT(1), 0u, K_NO_WAIT);
    size_t unused;
    if (k_thread_join(thread, K_FOREVER) != 0 || !completed ||
        k_thread_stack_space_get(&worker, &unused) != 0) {
        return false;
    }
    printk("CYCLES %s %" PRIu64 "\n", label, cycles);
    printk("STACK %s %zu/%zu\n", label, worker.stack_info.size - unused, worker.stack_info.size);
    size_t i = 0;
    for (unsigned int step = 0; step < STEP_COUNT; ++step) {
        for (; i < steps[step].end; ++i) {
            printk("CALL %s %u %u %" PRId32 " %" PRId32 "\n", label, step,
                   calls[i].id, calls[i].argument, calls[i].status);
        }
        printk("STEP %s %u %" PRId32 " %" PRIu32 " %" PRId32 " %u %u\n", label, step,
               steps[step].status, steps[step].period, steps[step].threshold,
               (unsigned int)steps[step].configured, (unsigned int)steps[step].started);
    }
    printk("NATIVES %s %zu %" PRIu32 "\n", label, count, device.i32_eq_calls);
    return true;
}

int main(void)
{
    timing_init();
    timing_start();
    printk("DWT HZ %" PRIu64 "\n", timing_freq_get());
    if (!measure("first") || !measure("steady")) {
        printk("SAMPLING FAILED\n");
        return 1;
    }
    timing_stop();
    printk("SAMPLING DONE\n");
    return 0;
}
