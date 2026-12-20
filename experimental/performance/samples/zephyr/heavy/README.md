# Resumable heavy workload: board benchmark

This is the [bounded Lizp heavy workload](../../host/heavy/README.md), not
the upstream Lua script that recurses and allocates a table. C, trusted
embedded BVM, target-verified BVM, and Lua all process 10 jobs with 25 ticks
per job. Each tick processes 10 items. All modes use the same C parity and
publication functions. The Lua and C versions do the same numeric work on
these bounded inputs; their arithmetic is not a general replacement for
checked Lizp operations.

## Measurement

A sample is a contiguous pass of 250 active ticks. It includes entry calls,
workload execution and capture of published results. The first-use pass
starts on a fresh boot and includes first-use admission or Lua state
creation. The steady pass resets the policy before starting the timer,
without readmitting BVM or recreating Lua. No console output, thread
creation, reset, or golden comparison is inside either timed interval.
Both phases of each job are included; this harness does not time them
individually.

Every capture must match all ten results, ASCII checksums, and exact
completion ticks on both passes. The board also checks that a completed
workload stops, that pause/resume preserves the active tick count, and that
reset discards a paused partial job. These checks run after timing and
stack watermark inspection. The collector reports nearest-rank p99 from
100 boots per mode by default and keeps the per-boot logs. Observed maxima
are not WCET bounds.

## Reproduce on `nrf52833dk/nrf52833`

Use the pinned [Zephyr and SDK versions](../../../tests/zephyr/timing_probe/README.md)
and the [Lua Zephyr checkout and submodule](../controller/README.md#physical-board-latency-on-nrf52833dknrf52833)
used by the controller comparison. From that west workspace:

```sh
export PYENV_VERSION=zephyr
export ZEPHYR_SDK_INSTALL_DIR=/path/to/zephyr-sdk-1.0.1
bvm_root=/absolute/path/to/bvm
app="$bvm_root/samples/zephyr/heavy"
build="$bvm_root/build/heavy-dwt"
lua_module="$PWD/lua_zephyr"

west build -b nrf52833dk/nrf52833 -d "$build/c" "$app" -- -DHEAVY_BVM=OFF
west build -b nrf52833dk/nrf52833 -d "$build/trusted" "$app" -- \
  -DEXTRA_CONF_FILE=trusted.conf
west build -b nrf52833dk/nrf52833 -d "$build/verified" "$app"
west build -b nrf52833dk/nrf52833 -d "$build/lua" "$app" -- \
  -DHEAVY_BVM=OFF "-DZEPHYR_EXTRA_MODULES=$lua_module" -DEXTRA_CONF_FILE=lua.conf

python3 -B "$bvm_root/tests/zephyr/controller/timing.py" \
  "$build" "$bvm_root/build/heavy-dwt-p99" --workspace "$PWD" \
  --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL --workload heavy --with-lua
```

The collector programs the selected board and leaves the last image on it.
All builds use Picolibc, `-Os`, no LTO and the same reserved 2,048 B policy
stack. The Lua comparator loads stripped 32-bit bytecode with no standard
libraries opened, retains the default GC policy, and reserves an 8,192 B
private `sys_heap` (not a claimed minimum). Like the controller Lua
variant, it does not use Zbus but includes the module's one-buffer pool.

## Measured p99 results

For the final pointer-decoder and reload-trimmed `-Os` + LTO comparison,
see the [research closeout](../../../tests/benchmarks/RESULTS.md).
The figures below are the original non-LTO baseline.

Four rounds of 25 boots per variant on the nRF52833 DK yielded **400 boots
and 800 checked passes**. The 64 MHz DWT measurements below use the same
Zephyr v4.5.0, SDK 1.0.1, and Lua Zephyr revisions as the controller run.

| Mode | First-use p99 cycles | Steady p99 cycles | Observed max, first / steady cycles | Flash | Static RAM | Max policy stack, first / steady |
|---|---:|---:|---:|---:|---:|---:|
| C | 74,881 | 74,369 | 74,881 / 74,369 | 22,268 B | 7,040 B | 256 / 256 B |
| Trusted embedded BVM | 6,805,736 | 6,805,719 | 6,805,750 / 6,805,724 | 25,728 B | 7,232 B | 312 / 312 B |
| Target-verified BVM | 8,212,373 | 7,805,121 | 8,212,376 / 7,805,130 | 31,108 B | 16,960 B | 644 / 424 B |
| Lua 5.5.0 | 3,076,824 | 2,999,279 | 3,076,826 / 2,999,282 | 74,460 B | 17,440 B | 800 / 672 B |

Lua's steady p99 was **46.86 ms**, compared with **106.34 ms** for trusted
BVM and **121.96 ms** for target-verified BVM. The heavy workload widens
Lua's latency lead over BVM relative to the controller. BVM still uses
less flash; target-verified BVM's static RAM in this build is close to
Lua's because it includes 9,684 B of reserved verifier scratch. The two
BVM images used byte-identical 2,811 B packages with identical resource
claims. Trusted embedded omits verifier scratch; the Lua RAM number
includes its configured heap. These are whole-image numbers, not
minimum runtime requirements.
