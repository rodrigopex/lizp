#include "bindings.h"
#include "bvm_behavior_cost_probe.h"

#include <inttypes.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/timing/timing.h>

#if !defined(CONFIG_BOARD_NRF52833DK_NRF52833) || !defined(CONFIG_CORTEX_M_DWT) || \
    defined(CONFIG_BOARD_HAS_TIMING_FUNCTIONS) || defined(CONFIG_SOC_HAS_TIMING_FUNCTIONS)
#error "The cost probe requires the nRF52833 DK Cortex-M DWT timing backend"
#endif

enum { TRIALS = 21, INVOCATIONS = 128 };
static uint32_t observed;

int probe_observe(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    return bvm_native_pop(frame, &observed) ? 0 : -1;
}

int probe_noop(struct bvm_native_stack *frame, void *user)
{
    (void)frame;
    (void)user;
    return 0;
}

int probe_pass(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t ignored;
    uint32_t left;
    if (!bvm_native_pop(frame, &ignored) || !bvm_native_pop(frame, &left)) {
        return -1;
    }
    return bvm_native_push(frame, left) ? 1 : -1;
}

static bool run(uint32_t id)
{
    return bvm_exec_inst_entry(&bvm_behavior_cost_probe, BVM_CALL_THREAD, id) == BVM_OK;
}

static bool measure(uint32_t id, uint64_t *cycles)
{
    timing_t start = timing_counter_get();
    for (unsigned int i = 0; i < INVOCATIONS; ++i) {
        if (!run(id)) {
            return false;
        }
    }
    timing_t end = timing_counter_get();
    *cycles = timing_cycles_get(&start, &end);
    observed = 0;
    return *cycles > 0 && run(PROBE_OBSERVE) && observed == 7u;
}

int main(void)
{
    static const struct {
        const char *name;
        uint32_t entry;
        uint32_t gate;
    } cases[] = {
        {"empty", PROBE_EMPTY, PROBE_GATE_OFF},
        {"taken0", PROBE_BRANCH_0, PROBE_GATE_OFF},
        {"taken8", PROBE_BRANCH_8, PROBE_GATE_OFF},
        {"taken32", PROBE_BRANCH_32, PROBE_GATE_OFF},
        {"taken128", PROBE_BRANCH_128, PROBE_GATE_OFF},
        {"untaken0", PROBE_BRANCH_0, PROBE_GATE_ON},
        {"drop", PROBE_DROP, PROBE_GATE_OFF},
        {"add", PROBE_ADD, PROBE_GATE_OFF},
        {"noop", PROBE_NOOP, PROBE_GATE_OFF},
        {"pass", PROBE_PASS, PROBE_GATE_OFF},
        {"load_store", PROBE_LOAD_STORE, PROBE_GATE_OFF},
        {"mul_pass", PROBE_MUL_PASS, PROBE_GATE_OFF},
        {"mul", PROBE_MUL, PROBE_GATE_OFF},
    };
    const size_t cases_count = sizeof(cases) / sizeof(cases[0]);
    timing_init();
    timing_start();
    if (timing_freq_get() != UINT64_C(64000000) || !run(PROBE_EMPTY)) {
        printk("COST PROBE FAILED: timing frequency or first use\n");
        return 1;
    }
    printk("COST PROBE Hz=64000000 trials=%u invocations=%u suite=heavy\n",
           (unsigned int)TRIALS, (unsigned int)INVOCATIONS);
    for (unsigned int trial = 0; trial < TRIALS; ++trial) {
        uint64_t elapsed[sizeof(cases) / sizeof(cases[0])];
        for (size_t offset = 0; offset < cases_count; ++offset) {
            const size_t i = (trial + offset) % cases_count;
            if (!run(cases[i].gate) || !measure(cases[i].entry, &elapsed[i])) {
                printk("COST PROBE FAILED: %s trial=%u\n", cases[i].name, trial);
                return 1;
            }
        }
        for (size_t i = 0; i < cases_count; ++i) {
            printk("COST %u %s %" PRIu64 "\n", trial, cases[i].name, elapsed[i]);
        }
    }
    timing_stop();
    printk("COST PROBE DONE\n");
    return 0;
}
