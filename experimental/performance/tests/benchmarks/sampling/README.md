# Sampling startup and recovery holdout

One pass replays four caller actions against the shared sampling component
from the [Phase 4 proof](../../../../../tests/zephyr/setup/README.md):

| Step | Requested action | Expected effect |
|---|---|---|
| 0 | Start at 1,000 ms with threshold 101 | Set the period, reject the threshold with `-ERANGE`, do not start |
| 1 | Retry at 1,000 ms with threshold 35 | Apply both settings and start |
| 2 | Switch to low power | Set the period to 10,000 ms while sampling remains started |
| 3 | Return to normal | Restore the 1,000 ms period |

The state left by rejection is carried into the retry. The timed unit is
one complete replay, not a loop of repeated startup calls. Each C, BVM,
and Lua image calls the same C device functions and records the same
ordered operation IDs, arguments, statuses, and state after each step.
The collector checks the full trace independently. The BVM build uses
ordinary Lizp compilation and admits the package on first use. The Lua
build uses precompiled Lua, with ordinary comparisons and no standard
libraries opened. VM status is separate from application status: the
threshold error is an ordinary return, not a VM fault.

The first-use pass includes BVM admission or Lua state creation and chunk
loading. The steady pass keeps the language runtime and resets only the
device and trace outside the timer. Shared trace recording and state
snapshots are timed, but validation and UART output are not. There are
seven device calls in all modes. BVM also executes four scalar equality
bindings; C and Lua compare statuses in their own language. This is
synthetic CPU-bound evidence with no device waits, not an application
trace captured from hardware.

## Board run

Use the same pinned nRF52833 DK dependencies as the
[heavy benchmark](../../../samples/zephyr/heavy/README.md#reproduce-on-nrf52833dknrf52833).
In the west workspace, with `root` pointing to this repository and
`lua_module` pointing to the pinned Lua Zephyr module:

```sh
app="$root/tests/benchmarks/sampling"
build="$root/build/sampling-dwt"
west build -b nrf52833dk/nrf52833 -d "$build/verified" "$app"
west build -b nrf52833dk/nrf52833 -d "$build/c" "$app" -- -DSAMPLING_BVM=OFF
west build -b nrf52833dk/nrf52833 -d "$build/lua" "$app" -- \
  -DSAMPLING_BVM=OFF "-DZEPHYR_EXTRA_MODULES=$lua_module" \
  "-DEXTRA_CONF_FILE=$root/samples/zephyr/heavy/lua.conf"
python3 -B "$root/tests/zephyr/controller/timing.py" \
  "$build" "$root/build/sampling-screen" --workspace "$PWD" \
  --port "$port" --dev-id "$dev_id" --workload sampling --with-lua \
  --screen --variants c verified lua
```

The collector flashes the board and leaves the last image on it.
For a full confirmation, use a fresh output directory and omit
`--screen`; the default collects 100 boots per image.

## Three-boot screen

On the nRF52833 DK (Zephyr 4.5.0, SDK 1.0.1 / GCC 14.3.0, 64 MHz DWT,
Picolibc, `-Os`, no LTO), the screen took 15.2 seconds and all 18 passes
matched the golden. Each of the three boots per image produced the same
cycle counts shown below. These are observations, **not p99**.

| Mode | First-use cycles | Steady cycles | Flash | Static RAM | Max observed stack, first / steady |
|---|---:|---:|---:|---:|---:|
| C | 1,007 | 1,007 | 22,068 B | 7,232 B | 256 / 256 B |
| Verified BVM | 63,317 | 9,403 | 29,000 B | 7,744 B | 708 / 484 B |
| Lua 5.5.0 | 73,877 | 8,149 | 74,148 B | 17,632 B | 792 / 628 B |

BVM had lower first-use latency, but took 15.4% more cycles than Lua
in steady state (146.9 vs. 127.3 µs). Its 344 B package reserves 286 B
of verifier scratch, two stack cells, and six data cells. Lua's static
RAM includes its configured 8,192 B heap. These footprints are for the
whole benchmark firmware, not minimum runtime requirements.

Raw captures and image hashes for the screen are in `build/sampling-screen/`.

## Confirmed synthetic p99

This is the non-LTO baseline. The [research closeout](../RESULTS.md)
uses `-Os` + LTO for both verified BVM and Lua. For that configuration,
append the `local-isr.conf;lto.conf` overlays from
[`tests/zephyr/compiler_flags`](../../zephyr/compiler_flags/README.md)
to each build and select `--variants verified lua` without `--screen`.

The same three firmware images, verified by SHA-256, were reflashed for
four rounds of 25 boots per image. All **600 passes across 300 boots**
matched the golden trace and native-call counts. First-use and steady
p99 in cycles were **1,007 / 1,007** for C, **63,317 / 9,403** for verified
BVM, and **73,877 / 8,149** for Lua. Every observation equaled its mode's
p99; the flash, static RAM, and stack watermarks matched the screen above.
Collection took 244 seconds; captures and summaries are in
`build/sampling-p99/`.

Verified BVM's first-use p99 was 14.3% lower than Lua's, but its steady p99
was 15.4% higher. The synthetic baseline confirms the wrapper counts. It
does not establish the share of time spent in the call boundary or justify
a second calling convention. An actual application replay is still
needed to qualify the workload class; report device waits separately.

## Closeout configuration

The retained pointer decoder with `-Os` + LTO reversed the steady-state
ordering on this synthetic replay: **6,908 cycles for verified BVM vs.
7,157 for Lua**, or 3.48% less time. First use took 62,521 and 70,701
cycles respectively. Each image reproduced its counts on 100 boots
and every pass matched the calls, error, state and return values. The
package and Lua bytecode matched the non-LTO baseline, but both the
interpreter and compiler settings changed; this is not an isolated LTO
effect. See the [matched results](../RESULTS.md#latency) for the other
workloads and the limits on this comparison.
