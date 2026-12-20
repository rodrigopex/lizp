#include "bindings.h"
#include "bvm_behavior_mul_probe.h"

#include <inttypes.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/timing/timing.h>

#if !defined(CONFIG_BOARD_NRF52833DK_NRF52833) || !defined(CONFIG_CORTEX_M_DWT) || \
    defined(CONFIG_BOARD_HAS_TIMING_FUNCTIONS) || defined(CONFIG_SOC_HAS_TIMING_FUNCTIONS)
#error "The mixed multiplication probe requires the nRF52833 DK DWT timing backend"
#endif

enum { TRIALS = 9, INVOCATIONS = 128 };
static uint32_t calls;

int observe_pair(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t product, sentinel;
    if (!bvm_native_pop(frame, &product) || !bvm_native_pop(frame, &sentinel) ||
        sentinel != 37u || bvm_cell_as_i32(product) != -91) {
        return -1;
    }
    ++calls;
    return 0;
}

static bool run(uint32_t id)
{
    return bvm_exec_inst_entry(&bvm_behavior_mul_probe, BVM_CALL_THREAD, id) == BVM_OK;
}

static bool measure(uint32_t entry, uint64_t *cycles)
{
    calls = 0u;
    timing_t start = timing_counter_get();
    for (unsigned int i = 0; i < INVOCATIONS; ++i) {
        if (!run(entry)) {
            return false;
        }
    }
    timing_t end = timing_counter_get();
    *cycles = timing_cycles_get(&start, &end);
    if (entry == MUL_PROBE_STORE) {
        return *cycles != 0u && calls == 0u && run(MUL_PROBE_OBSERVE) && calls == 1u;
    }
    return *cycles != 0u && calls == MUL_PROBE_REPETITIONS * INVOCATIONS;
}

int main(void)
{
    timing_init();
    timing_start();
    if (timing_freq_get() != UINT64_C(64000000) || !run(MUL_PROBE_STORE) ||
        !run(MUL_PROBE_OBSERVE) || calls != 1u || !run(MUL_PROBE_NATIVE)) {
        printk("MUL PROBE FAILED: timing or first use\n");
        return 1;
    }
    printk("MUL PROBE Hz=64000000 trials=%u invocations=%u repeats=%u\n",
           (unsigned int)TRIALS, (unsigned int)INVOCATIONS, MUL_PROBE_REPETITIONS);
    for (unsigned int trial = 0; trial < TRIALS; ++trial) {
        uint64_t store, native;
        const bool ok = trial % 2u == 0u ?
            measure(MUL_PROBE_STORE, &store) && measure(MUL_PROBE_NATIVE, &native) :
            measure(MUL_PROBE_NATIVE, &native) && measure(MUL_PROBE_STORE, &store);
        if (!ok) {
            printk("MUL PROBE FAILED: trial %u\n", trial);
            return 1;
        }
        printk("MUL %u store %" PRIu64 "\nMUL %u native %" PRIu64 "\n",
               trial, store, trial, native);
    }
    timing_stop();
    printk("MUL PROBE DONE\n");
    return 0;
}
