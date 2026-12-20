#include "heavy_workload.h"
#include "policy.h"

#include <inttypes.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/timing/timing.h>

#if !defined(CONFIG_BOARD_NRF52833DK_NRF52833) || !defined(CONFIG_CORTEX_M_DWT) || \
    defined(CONFIG_BOARD_HAS_TIMING_FUNCTIONS) || defined(CONFIG_SOC_HAS_TIMING_FUNCTIONS)
#error "The heavy benchmark requires the nRF52833 DK Cortex-M DWT timing backend"
#endif

enum { JOBS = 10, TICKS_PER_JOB = 25 };

static struct {
    int32_t job, result, letters;
    unsigned int tick;
} trace[JOBS];
static size_t reports;
static unsigned int tick;
static bool trace_full;
static bool completed;
static uint64_t cycles;
K_THREAD_STACK_DEFINE(policy_stack, 2048);
static struct k_thread policy_thread;

void heavy_publish(void *user, int32_t job, int32_t result, int32_t letter_sum)
{
    (void)user;
    if (reports == ARRAY_SIZE(trace)) {
        trace_full = true;
        return;
    }
    trace[reports].job = job;
    trace[reports].result = result;
    trace[reports].letters = letter_sum;
    trace[reports].tick = tick;
    ++reports;
}

static void clear_trace(void)
{
    reports = 0u;
    tick = 0u;
    trace_full = false;
}

static bool ticks(unsigned int count)
{
    for (unsigned int i = 0; i < count; ++i) {
        ++tick;
        if (!heavy_run(HEAVY_TICK)) {
            return false;
        }
    }
    return !trace_full;
}

static void run_workload(void *context, void *unused1, void *unused2)
{
    (void)unused1;
    (void)unused2;
    if (context != NULL && !heavy_run(HEAVY_RESET)) {
        return;
    }
    clear_trace();
    timing_t start = timing_counter_get();
    const bool ok = ticks(JOBS * TICKS_PER_JOB);
    timing_t end = timing_counter_get();
    cycles = timing_cycles_get(&start, &end);
    completed = ok && reports == JOBS && cycles != 0u;
}

static bool first_job_at(unsigned int expected_tick)
{
    return reports == 1u && trace[0].tick == expected_tick && trace[0].job == 0 &&
           trace[0].result == 838332356 && trace[0].letters == 3875;
}

static void check_lifecycle(void *unused0, void *unused1, void *unused2)
{
    (void)unused0;
    (void)unused1;
    (void)unused2;
    if (!ticks(25u) || !heavy_run(HEAVY_RESET)) {
        return;
    }
    clear_trace();
    if (!ticks(7u) || !heavy_run(HEAVY_PAUSE) || !ticks(50u) || reports != 0u ||
        !heavy_run(HEAVY_RESUME) || !ticks(17u) || reports != 0u ||
        !ticks(1u) || !first_job_at(75u) ||
        !ticks(8u) || !heavy_run(HEAVY_PAUSE) || !heavy_run(HEAVY_RESET)) {
        return;
    }
    clear_trace();
    completed = ticks(24u) && reports == 0u && ticks(1u) && first_job_at(25u);
}

static bool work(k_thread_entry_t entry, void *context)
{
    completed = false;
    k_tid_t worker = k_thread_create(&policy_thread, policy_stack,
                                    K_THREAD_STACK_SIZEOF(policy_stack), entry,
                                    context, NULL, NULL, K_PRIO_PREEMPT(1), 0u, K_NO_WAIT);
    return k_thread_join(worker, K_FOREVER) == 0 && completed;
}

static bool run_pass(const char *label, bool reset)
{
    if (!work(run_workload, reset ? &reset : NULL)) {
        return false;
    }
    size_t unused;
    if (k_thread_stack_space_get(&policy_thread, &unused) != 0) {
        return false;
    }
    printk("CYCLES %s %" PRIu64 "\n", label, cycles);
    printk("STACK %s %zu/%zu\n", label, policy_thread.stack_info.size - unused,
           policy_thread.stack_info.size);
    for (size_t i = 0; i < reports; ++i) {
        printk("JOB %s %" PRId32 " %u %" PRId32 " %" PRId32 "\n", label,
               trace[i].job, trace[i].tick, trace[i].result, trace[i].letters);
    }
    return true;
}

int main(void)
{
    timing_init();
    timing_start();
    printk("DWT HZ %" PRIu64 "\n", timing_freq_get());
    if (!run_pass("first", false) || !run_pass("steady", true) ||
        !work(check_lifecycle, NULL)) {
        printk("HEAVY FAILED\n");
        return 1;
    }
    timing_stop();
    printk("HEAVY DONE\n");
    return 0;
}
