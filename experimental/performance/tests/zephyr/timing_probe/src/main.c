/* SPDX-License-Identifier: Apache-2.0 */
#include <inttypes.h>
#include <stdint.h>

#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/timing/timing.h>

#if !defined(CONFIG_BOARD_NRF52833DK_NRF52833) || !defined(CONFIG_CORTEX_M_DWT) || \
	defined(CONFIG_BOARD_HAS_TIMING_FUNCTIONS) || defined(CONFIG_SOC_HAS_TIMING_FUNCTIONS)
#error "This probe requires the nRF52833 DK Cortex-M DWT timing backend"
#endif

enum {
	READ_PAIRS = 128,
	CHECK_US = 10000,
	EXPECTED_HZ = 64000000,
};

int main(void)
{
	uint64_t min_cycles = UINT64_MAX;
	uint64_t max_cycles = 0u;
	timing_t wrap_start = UINT32_MAX - 2u;
	timing_t wrap_end = 3u;

	timing_init();
	timing_start();
	const uint64_t freq = timing_freq_get();
	for (unsigned int i = 0; i < READ_PAIRS; ++i) {
		timing_t start = timing_counter_get();
		timing_t end = timing_counter_get();
		const uint64_t cycles = timing_cycles_get(&start, &end);

		if (cycles < min_cycles) {
			min_cycles = cycles;
		}
		if (cycles > max_cycles) {
			max_cycles = cycles;
		}
	}
	timing_t start = timing_counter_get();
	k_busy_wait(CHECK_US);
	timing_t end = timing_counter_get();
	const uint64_t busy_cycles = timing_cycles_get(&start, &end);
	const uint64_t wrap_cycles = timing_cycles_get(&wrap_start, &wrap_end);
	timing_stop();

	const uint64_t expected = (uint64_t)EXPECTED_HZ * CHECK_US / 1000000u;
	/* A coarse cross-check against the busy-wait clock, not a calibration. */
	const bool ok = freq == EXPECTED_HZ && min_cycles > 0u &&
			busy_cycles >= expected * 9u / 10u &&
			busy_cycles <= expected * 11u / 10u && wrap_cycles == 6u;

	printk("DWT Hz=%" PRIu64 " empty read pairs=%u min=%" PRIu64 " max=%" PRIu64
	       " busy_wait_us=%u cycles=%" PRIu64 " synthetic wrap cycles=%" PRIu64 "\n",
	       freq, (unsigned int)READ_PAIRS, min_cycles, max_cycles,
	       (unsigned int)CHECK_US, busy_cycles, wrap_cycles);
	printk("BVM timing probe: %s\n", ok ? "PASS" : "FAIL");
	return ok ? 0 : 1;
}
