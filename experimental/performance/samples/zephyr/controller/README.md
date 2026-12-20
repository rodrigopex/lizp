# Environmental controller: C versus Lizp

This is a footprint benchmark for moving application policy from C into
Lizp. All three builds use the same simulated device,
26-tick input sequence, and output tracing. The C baseline does not link
BVM. Both Lizp builds link one BVM runtime and three behavior instances.
The default BVM build verifies packages on target. The opt-in trusted
embedded build checks emitted package bytes on the host and links only the
code slices, entry table, native calls, and instance storage. It cannot
admit a separately supplied `.bvmp`.

| Policy | What it does |
|---|---|
| [`fault`](fault.lizp) | Latches a failed sensor until it is healthy and an acknowledgement arrives. |
| [`climate`](climate.lizp) | Controls a fan with hysteresis and a restart lockout. Named entries switch its shared state between normal and low-power modes. A latched fault forces the simulated output off. |
| [`report`](report.lizp) | Emits the current status on a change or a simulated heartbeat. |

C owns the input sequence and invokes fault, climate, then reporting on
each tick. It sends the named climate entries when the mode changes.
Reports encode fan, fault, and low power as bits `1`, `2`, and `4`.
This is a simulation, not a safety policy for a physical device.

After any on-to-off transition, the fan cannot restart on the next two
ticks. The countdown advances even while a fault is latched; changing mode
or acknowledging a fault does not clear it. After the countdown reaches
zero, the fan can restart on the next tick if there is no latched fault
and the temperature meets the active turn-on threshold. The
[golden trace](../../../tests/zephyr/controller/compare.py) checks exact
threshold boundaries, a mode change during lockout in each direction,
and fault acknowledgements both before and after the lockout expires.

## Reproduce on `qemu_cortex_m3`

After [reconstructing the study](../../../README.md#reconstruct-the-study)
and running `sh zephyr-test/setup.sh` in that copy,
run this from the repository root:

```sh
PYENV_VERSION=zephyr sh tests/zephyr/controller/benchmark.sh
```

The runner prints and saves `summary.txt` in a fresh
`build/controller-benchmark.*` directory each time. It keeps the three
ELFs, build logs, and ROM/RAM reports alongside the summary so you can
compare runs without overwriting the previous measurements. The runner
uses the active Zephyr toolchain; to reproduce the numbers below, select
Zephyr SDK 1.0.1 if you have multiple toolchains installed.

The comparison boots each image and checks every tick of the first and
steady-state passes against a golden trace. It compares the two sets of host
`.bvmp` artifacts byte for byte and checks that only the BVM ELFs link the
executor and only the target-verified ELF links the verifier and SHA-256.
It also prints the policy worker's observed stack use. The scenario returns
the policy state to its initial values before the second pass. Each pass
starts with a newly filled worker stack; logging and watermark inspection
run on the main thread after the worker has returned.

### RV32 correctness replay

With the pinned Zephyr workspace and the SDK's RISC-V compiler and
`qemu-system-riscv32` installed, run the same controller replay on RV32:

```sh
PYENV_VERSION=zephyr \
  BVM_CONTROLLER_QEMU_BOARD=qemu_riscv32 \
  BVM_CONTROLLER_QEMU_LUA_MODULE=/absolute/path/to/pinned/lua_zephyr \
  sh tests/zephyr/controller/benchmark.sh
```

The Lua module and submodule revisions are the same as for the board
comparator below. Setting `BVM_CONTROLLER_QEMU_LUA_MODULE` adds the
precompiled Lua image and selects Picolibc for **every** image in the
run: the Lua module needs stdio APIs not provided by minimal libc.
With neither option set, the original three-image Cortex-M3 run is
unchanged. A RISC-V run does not use the Cortex-M DWT; it checks behavior
and linking, not runtime latency.

On Zephyr 4.5.0 with SDK 1.0.1 / GCC 14.3.0 at `-Os` without LTO, all
four RV32 images passed both 26-tick golden replays (208 checked ticks).
The verified and trusted packages matched the Cortex-M builds byte for
byte, and the Lua bytecode matched the nRF52833 DK Lua build.

| Mode | RV32 image RAM region used | Observed worker stack, first / steady |
|---|---:|---:|
| C | 31,280 B | 208 / 208 B |
| Trusted embedded | 35,440 B | 336 / 336 B |
| Target verified | 41,040 B | 696 / 464 B |
| Lua 5.5.0 | 105,168 B | 1,084 / 872 B |

`qemu_riscv32` is a RAM-loaded image (`CONFIG_XIP=n`): the linker RAM
region includes code and read-only data. These are not static RAM
figures comparable to the nRF52833 DK table, or stack bounds.

## Measured footprint

Zephyr v4.5.0, Zephyr SDK 1.0.1, `qemu_cortex_m3`, stock size optimization
without LTO:

| Measurement | C baseline | Trusted embedded | Target verified |
|---|---:|---:|---:|
| Whole firmware flash | 12,868 B | 14,644 B (+1,776 B) | 20,096 B (+7,228 B) |
| Whole firmware static RAM | 6,624 B | 6,688 B (+64 B) | 8,184 B (+1,560 B) |
| Policy worker stack used, first pass | 176 B | 240 B | 572 B |
| Policy worker stack used, steady pass | 176 B | 240 B | 344 B |

Whole-image sizes are from the linker memory-region summary; deltas are
relative to C. All builds
reserve the same 2,048 B worker stack, already included in static RAM.
The measured stack use is a watermark for this scenario, not a worst-case
stack guarantee or a hardware timing measurement.

`west ram_report` attributes the generated instance objects and buffers
as follows. Scratch is reserved per behavior even though verification is
only invoked on first use.

| Behavior | Target verified RAM | Of which verifier scratch | Trusted embedded RAM |
|---|---:|---:|---:|
| Fault | 250 B | 170 B | 16 B |
| Climate | 952 B | 836 B | 36 B |
| Report | 372 B | 280 B | 24 B |
| **Total** | **1,574 B** | **1,286 B** | **76 B** |

The generated objects total slightly more than the whole-image RAM
increase because the BVM policies replace the C policy globals and the
linker lays out the images differently. `west rom_report` attributes
5,177 B of flash to the target-verified BVM core and 1,934 B to its three
generated behaviors, including their native adapters. Trusted embedded
uses 676 B and 1,021 B, respectively.

Trusted embedded keeps the same Lizp declarations and analyzes the
serialized package on the host against the build's grants and provisioning.
That analysis shares the emitter's code-resource analysis; it is not a
second independent verifier. The target retains caller-context, busy,
bytecode bounds (including branch direction and range), and native frame
count checks. A taken branch reuses the build's proof that the target starts
an instruction in the exact immutable linked entry slice; raw test execution
still scans. Trusted embedded does not track native effects or recheck native
result scalar types at runtime. The firmware build and linked image are the
trust boundary.

## Matched `lua_zephyr` comparison

All four variants below use Picolibc, the same Zephyr SDK and board as
above, size optimization without LTO, and the same C device, scenario,
console trace, and 2,048 B policy worker stack. All four matched the
26-tick golden trace on both passes. The C and BVM variants were rebuilt
with Picolibc rather than comparing Lua against the Minimal libc builds above.

| Measurement | C baseline | Trusted embedded | Target verified | `lua_zephyr` |
|---|---:|---:|---:|---:|
| Whole firmware flash | 11,820 B | 13,596 B | 19,072 B | 60,896 B |
| Whole firmware static RAM | 6,648 B | 6,712 B | 8,216 B | 12,696 B |
| Policy worker stack used, first pass | 192 B | 256 B | 596 B | 768 B |
| Policy worker stack used, steady pass | 192 B | 256 B | 360 B | 588 B |

The [`lua_zephyr` build](https://github.com/zano-systems/lua_zephyr/tree/fef85a7ef3810525fd81ad310453112a652d54c9)
uses Lua 5.5.0 and stripped, precompiled bytecode. It calls the same three
policies in order through the same native device operations, using one Lua
state on the shared policy worker. It does not use the source parser,
standard libraries, Lua Zbus bindings, REPL, filesystem, or async scheduler.
The module still selects Zbus; its unused subscriber pool was set to one
buffer. The 3,840 B private Lua heap is included in static RAM. It was the
smallest tested heap that ran both passes without an allocation failure.
These are measurements of this firmware, not universal runtime minima.
The current runner's [optional Lua comparison](#rv32-correctness-replay)
uses the board comparator below, not this historical harness.

## Physical-board latency on `nrf52833dk/nrf52833`

See the [research closeout](../../../tests/benchmarks/RESULTS.md) for
the final pointer-decoder comparison with `-Os` + LTO. The original
non-LTO baseline is documented here for comparison.

Run the [DWT timing probe](../../../tests/zephyr/timing_probe/README.md)
first. Use its pinned Zephyr, `cmsis_6`, `hal_nordic`, and SDK revisions for
this test. The latency builds use Picolibc, `-Os`, and no LTO in all modes;
they are separate from the QEMU footprint builds.

Build each mode from the pinned nRF52833-capable west workspace:

```sh
export PYENV_VERSION=zephyr
export ZEPHYR_SDK_INSTALL_DIR=/path/to/zephyr-sdk-1.0.1
bvm_root=/absolute/path/to/bvm
app="$bvm_root/samples/zephyr/controller"
build="$bvm_root/build/controller-dwt"

west build -b nrf52833dk/nrf52833 -d "$build/c" "$app" -- \
  -DCONTROLLER_BVM=OFF -DEXTRA_CONF_FILE=timing.conf
west build -b nrf52833dk/nrf52833 -d "$build/trusted" "$app" -- \
  -DCONTROLLER_BVM=ON '-DEXTRA_CONF_FILE=timing.conf;trusted.conf'
west build -b nrf52833dk/nrf52833 -d "$build/verified" "$app" -- \
  -DCONTROLLER_BVM=ON -DEXTRA_CONF_FILE=timing.conf
```

For the Lua row, point Zephyr at a local `lua_zephyr` checkout with its `lua`
submodule populated. This build uses the module's own matching 32-bit `luac`
and does not need a system Lua compiler. The board run uses module
`4ffe0a8095c60e42727d1e845f63436df5c5704e` and Lua 5.5.0 submodule
`a5522f06d2679b8f18534fd6a9968f7eb539dc31`, not the module revision used for
the historical QEMU footprint table:

```sh
lua_module="$PWD/lua_zephyr"
west build -b nrf52833dk/nrf52833 -d "$build/lua" "$app" -- \
  -DCONTROLLER_BVM=OFF "-DZEPHYR_EXTRA_MODULES=$lua_module" \
  '-DEXTRA_CONF_FILE=timing.conf;lua.conf'
```

The Lua comparator creates one state in the existing controller policy
worker on its first tick, loads stripped bytecode, and keeps the state
between passes. Lua's default garbage collector stays enabled. The build
omits the source parser, does not open standard libraries, and uses no
Lua-created threads, filesystem, or REPL. It includes a private 6,144 B
`sys_heap` in static RAM; a 4,096 B test build failed allocation on board.
The larger reservation is the tested capacity, not a minimum. The module
selects Zbus, but the comparator does not use it and reserves one subscriber
buffer. Only the controller's bounded test inputs are compared; this does
not assert that Lua's integer overflow behavior matches checked Lizp.

On a host with pyserial and nRF Util installed, allow the runner to replace
the selected board's firmware, then collect a fresh set of results:

```sh
python3 -B "$bvm_root/tests/zephyr/controller/timing.py" \
  "$build" "$bvm_root/build/controller-dwt-results" --workspace "$PWD" \
  --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL --with-lua
```

Omit `--with-lua` to run the three non-Lua images by themselves. The runner
hashes and checks the selected images before programming, rotates
variant order across four rounds, and collects 25 boots per variant per
round by default. Pass `--trusted-baseline-hex` to include a retained
pre-change trusted image in the rotation. Each boot produces one first-use
pass and one steady-state pass; both must match the existing golden trace.
Each timed interval covers the 26 ticks, simulated device calls, and trace capture. It excludes thread
startup and join, the serial console, and golden-trace validation. Interrupts
remain enabled. Steady state replays the same scenario without readmitting
the BVM instances. The interval is a whole pass, not admission alone.

The output directory holds the command and console logs, image hashes, raw
samples, and a JSON summary. Values are unadjusted DWT cycles. **p99** is the
primary statistic, using the nearest-rank method. The runner does not report
p99 from fewer than 100 boots per variant; observed maxima are not WCET
bounds. Save the build logs and `zephyr/.config` alongside the
results to reproduce the configurations and compare footprint. The final
image programmed by the runner remains on the board.

### Measured controller baseline

Four rounds of 25 boots per variant (C, trusted BVM, verified BVM and Lua)
passed both golden traces on the nRF52833 DK: **400 boots and 800 checked
passes**. The board used the
DWT at 64 MHz, Zephyr v4.5.0 (`41d10b597304`), SDK 1.0.1 (GCC 14.3.0),
Picolibc, `-Os`, and no LTO. All 100 samples within each variant/pass group
had the same cycle count, so p99, minimum, and observed maximum coincide.

| Mode | First-pass p99 cycles | Steady-pass p99 cycles | Flash | Static RAM | Max observed policy stack, first / steady |
|---|---:|---:|---:|---:|---:|
| C | 6,686 | 6,686 | 22,060 B | 7,104 B | 256 / 256 B |
| Trusted embedded | 173,252 | 173,252 | 23,852 B | 7,168 B | 272 / 272 B |
| Target verified | 337,547 | 211,779 | 29,572 B | 8,640 B | 644 / 384 B |
| Lua 5.5.0 | 214,495 | 143,576 | 74,624 B | 15,456 B | 816 / 644 B |

In the separate branch-change A/B run on the same board, the pre-change
trusted image took 209,554 p99 cycles on both passes. Reusing the trusted
build's branch-boundary check reduced steady-state controller p99 by
10,961 cycles (5.23%), with no change in board flash, static RAM, or
observed policy stack. That branch-only change did not affect the C or
target-verified images.

The follow-on portable decode change moved operand-width checks into the
handlers without changing the ISA, admission decoder, or fuel. Compared
with the branch-only run, it reduced steady-state p99 from 198,593 to
173,252 cycles in trusted embedded (12.76%) and from 226,029 to 211,779 in
target-verified (6.30%). Board flash grew by 16 B in trusted embedded and
did not change in target-verified; static RAM was unchanged in both.
C and Lua images were byte-identical and their p99 results were unchanged.

Lua had the lowest steady-state latency of the three VM configurations:
2.243 ms versus 2.707 ms for trusted BVM and 3.309 ms for target-verified
BVM. Trusted BVM had the lowest first-use p99 among the VMs. Lua uses more
flash and static RAM in this firmware; its [historical QEMU footprint
comparison](#matched-lua_zephyr-comparison) used a different module revision
and is not directly comparable. The verified first-use pass took 5.274 ms.
Its 125,768-cycle difference from steady state includes first-use work;
it is **not** a direct verifier-only measurement.

The two BVM builds emitted identical packages: 750 B serialized total,
including 387 B of code. Together the three behaviors reserve eight data
cells and five operand stack cells. Their entry fuel bounds are 12 (fault),
45/5/5 (climate), and 19 (report). The verified image reserves 1,286 B of
verifier scratch, already included in its static RAM. The trusted image
omits it. Flash and RAM are whole-image measurements, including the timing
harness and system reservations.

### Lua comparator: host correctness check

[`controller.lua`](controller.lua) implements the four policy entries. Its C
bridge calls the same simulated device operations as the other variants and
loads stripped bytecode without opening the Lua standard libraries. The host
driver uses the same 26 inputs, the same two passes on one state, and the same
golden trace as the board harness.

With `luac`, a C compiler, Python 3.10+, and a `pkg-config` entry for the
matching Lua development library, run:

```sh
sh tests/zephyr/controller/check_lua_host.sh
```

Set `LUAC` and `LUA_PKG_CONFIG` if the compiler and library have versioned
names. The check passed with the installed Lua 5.5.1 compiler and library;
it also rejected Lua source text and an incomplete entry set. The host
driver uses Lua's default allocator and does not collect performance or
footprint data. Host correctness does not qualify the hardware Lua row.
