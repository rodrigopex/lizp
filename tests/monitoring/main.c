/* nRF52833 DK: keep all console traffic outside the measured intervals. */
#include <zephyr/kernel.h>
#include <zephyr/timing/timing.h>
#include "workload.h"

enum { TRIALS = 100 };
struct measurement {
    uint32_t minimum;
    uint32_t maximum;
    uint64_t sum;
};

static void record(struct measurement *row, timing_t start, timing_t end)
{
    const uint32_t cycles = (uint32_t)timing_cycles_get(&start, &end);
    if (cycles < row->minimum) {
        row->minimum = cycles;
    }
    if (cycles > row->maximum) {
        row->maximum = cycles;
    }
    row->sum += cycles;
}

static bool trial(struct measurement *rows)
{
    const struct bvm_behavior_image image = {replacement, sizeof(replacement)};
    alarms = displays = 0;
    const timing_t start = timing_counter_get();
    const struct bvm_vm_load_result init = bvm_init_with_workspace(MACHINE, &workspace);
    const timing_t ready = timing_counter_get();
    if (init.status != BVM_OK || !reading(81, 1)) {
        return false;
    }
    const timing_t before_load = timing_counter_get();
    const struct bvm_vm_load_result load = bvm_vm_load(MACHINE, &image);
    const timing_t loaded = timing_counter_get();
    if (load.status != BVM_OK) {
        return false;
    }
    const timing_t before_call = timing_counter_get();
    const bool cold = reading(60, 10);
    const timing_t threshold = timing_counter_get();
    const bool hot = reading(61, 11);
    const timing_t formatted = timing_counter_get();
    const bool overflow = reading(INT32_MAX, 12);
    const timing_t done = timing_counter_get();
    if (!cold || !hot || !overflow || alarms != 3 || displays != 2 ||
        strcmp(displayed, "Early 11: 61 C") != 0 ||
        bvm_vm_restore(MACHINE).outcome != BVM_VM_INSTALLED || !reading(80, 0) ||
        bvm_vm_deinit(MACHINE) != BVM_OK) {
        return false;
    }
    record(&rows[0], start, ready);
    record(&rows[1], before_load, loaded);
    record(&rows[2], before_call, threshold);
    record(&rows[3], threshold, formatted);
    record(&rows[4], formatted, done);
    return true;
}

int main(void)
{
    static const char *const names[] = {"init", "load", "threshold", "display", "overflow"};
    struct measurement rows[ARRAY_SIZE(names)] = {0};
    for (size_t i = 0; i < ARRAY_SIZE(rows); ++i) {
        rows[i].minimum = UINT32_MAX;
    }
    timing_init();
    timing_start();
    const uint32_t frequency = (uint32_t)timing_freq_get();
    for (unsigned i = 0; i < TRIALS; ++i) {
        if (!trial(rows)) {
            printk("monitor FAIL trial %u\n", i);
            return 1;
        }
    }
    timing_stop();
    printk("monitor %u Hz, %u trials, cycles min/mean/max\n", frequency, TRIALS);
    for (size_t i = 0; i < ARRAY_SIZE(rows); ++i) {
        printk("%s %u %u %u\n", names[i], rows[i].minimum,
               (uint32_t)(rows[i].sum / TRIALS), rows[i].maximum);
        if (rows[i].minimum == 0 || frequency == 0) {
            printk("monitor FAIL timer\n");
            return 1;
        }
    }
    printk("monitor PASS\n");
    return 0;
}
