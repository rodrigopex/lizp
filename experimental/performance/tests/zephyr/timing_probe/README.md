# nRF52833 DK timing probe

This probe checks the timing backend for the BVM controller benchmark. It
does not run BVM or measure policy latency.

## Build and run

Use Zephyr v4.5.0 (`41d10b59730406bbab4ca9f1fbbe9e96aafb4966`), SDK 1.0.1
(Arm GNU 14.3.0), and the Zephyr manifest's `cmsis_6`
(`1c1840af7a7e757d6e2fec3ddb0e5ce0dfcc93c8`) and `hal_nordic`
(`c708b9fe1b7a36090c468374811a6e934b97e54a`) revisions. The repository's
QEMU-only workspace setup does not fetch `hal_nordic`. With the pinned
sources in a west workspace, run from the BVM root:

```sh
ZEPHYR_BASE=/path/to/workspace/zephyr \
ZEPHYR_SDK_INSTALL_DIR=/path/to/zephyr-sdk-1.0.1 \
PYENV_VERSION=zephyr CCACHE_DISABLE=1 \
west build -b nrf52833dk/nrf52833 -d build/timing-probe tests/zephyr/timing_probe
```

If using source archives instead of a west workspace, configure with CMake
and supply the unpacked module paths:

```sh
export ZEPHYR_BASE=/path/to/unpacked/zephyr
export ZEPHYR_SDK_INSTALL_DIR=/path/to/zephyr-sdk-1.0.1
export ZEPHYR_TOOLCHAIN_VARIANT=zephyr PYENV_VERSION=zephyr CCACHE_DISABLE=1
cmake -S tests/zephyr/timing_probe -B build/timing-probe -G Ninja \
  -DBOARD=nrf52833dk/nrf52833 \
  -DZephyr_DIR="$ZEPHYR_BASE/share/zephyr-package/cmake" \
  -DPython3_EXECUTABLE="$(pyenv which python3)" \
  -DZEPHYR_MODULES="/path/to/unpacked/cmsis_6;/path/to/unpacked/nordic" \
  -DUSER_CACHE_DIR="$PWD/build/timing-probe-cache" \
  -DBUILD_VERSION=41d10b597304
cmake --build build/timing-probe
```

Connect to the board console at 115200 baud. When it is OK to replace the
board's firmware, flash `build/timing-probe/zephyr/zephyr.hex` using the
board's J-Link probe. Reset the board with the debugger detached. Capture
both the `DWT Hz=...` line and `BVM timing probe: PASS` (or `FAIL`). No mass
erase is needed.

## What qualifies the counter

The build must select Cortex-M DWT, not a board or SoC override. The probe
expects the Zephyr timing API to report 64 MHz and checks that the counter
advances, measures the minimum and maximum of 128 consecutive read pairs,
and compares a 10 ms busy wait with a coarse expected cycle range. It also
checks the API's wrap arithmetic with a synthetic crossing of the 32-bit
boundary. The busy wait is a sanity check, not an external calibration.
The pinned build's kernel cycle clock is the 32,768 Hz RTC, not the DWT.

At 64 MHz the DWT wraps about every 67 s. Keep each benchmark interval
shorter than one wrap and use `timing_cycles_get()` to calculate elapsed
cycles. Report unadjusted cycle counts and the separately measured read-pair
overhead. Keep normal interrupts enabled, leave the debugger detached, and
keep console output and golden-trace validation outside the timed region.

The primary interval is one complete 26-tick policy pass: start immediately
before the first tick's policy work and stop immediately after the last tick's
policy work, with device shims and policy order held constant. Measure the
first pass on a fresh boot and the steady pass after returning the scenario
and policy state to their starting values without repeating admission. Keep
raw samples grouped by boot and build. Compare p99 with at least 100 boots
per variant, report the sample count, and do not treat the maximum as WCET.

## Checkpoint evidence

The archive-based CMake build passed for `nrf52833dk/nrf52833` with
Zephyr v4.5.0, SDK 1.0.1, Picolibc, `-Os`, and no LTO. The linker map contains
`arch_timing_counter_get`; `.config` confirms `CONFIG_CORTEX_M_DWT=y`.

From the local Zephyr west workspace, the following command programmed,
verified, and reset the attached DK (without a mass erase):

```sh
PYENV_VERSION=zephyr west flash --build-dir "$bvm_root/build/timing-probe" \
  --dev-id 000685037258
```

`bvm_root` is the absolute path to the BVM worktree. The 115200-baud console
capture from that boot, with no interactive debugger attached, reported:

```text
*** Booting Zephyr OS build 41d10b597304 ***
DWT Hz=64000000 empty read pairs=128 min=12 max=14 busy_wait_us=10000 cycles=640059 synthetic wrap cycles=6
BVM timing probe: PASS
```

These are probe results from one boot, not controller timing or a bound on
measurement overhead.
