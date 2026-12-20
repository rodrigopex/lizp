# BVM interpreter cost probe

This test-only app runs exact ISA-v0 instruction pairs with no interpreter
instrumentation. It uses the same build-checked trusted embedding and
independent target admission paths as the controller. The two builds must
generate byte-identical packages.

Use the pinned [nRF52833 timing probe](../timing_probe/README.md) dependencies.
From that Zephyr west workspace, use:

```sh
export PYENV_VERSION=zephyr
export ZEPHYR_SDK_INSTALL_DIR=/path/to/zephyr-sdk-1.0.1
bvm_root=/absolute/path/to/bvm
app="$bvm_root/tests/zephyr/cost_probe"
build="$bvm_root/build/cost-probe"
west build -b nrf52833dk/nrf52833 -d "$build/verified" "$app"
west build -b nrf52833dk/nrf52833 -d "$build/trusted" "$app" -- \
  -DEXTRA_CONF_FILE=trusted.conf
python3 -B "$app/collect.py" "$build" "$bvm_root/build/cost-probe-results" \
  --workspace "$PWD" --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL
```

The collector requires `pyserial` and replaces firmware on the selected
board. It keeps flash logs, raw console captures, and a JSON summary.
The first invocation, gate setup, result checks, and UART output are not
timed. A sample is a batch of 128 calls under normal interrupts. Each boot
reports 21 trials with rotated case order. The collector defaults to five
boots per image and reports nearest-rank p99 from the resulting 105 samples
per case. These are repeated samples within five boots, not 105 independent
boots. Pass `--trusted-baseline-hex` to include a retained pre-change image.

- **Empty:** one `HALT`. This includes named-entry invocation and the
  measurement loop; it is not the cost of `HALT` alone.
- **Branches:** the taken cases execute `LOAD; JZ; HALT`, with 0, 8, 32,
  or 128 `PUSH; DROP` pairs skipped. The untaken control has no skipped
  pairs and uses the same entry as the zero-span taken case. Different
  spans use different entry IDs, so subtractions across spans include
  entry lookup and code placement. Check the same entry against its own
  baseline image to compare the scan optimization.
- **Checked add:** 32 repetitions of `LOAD value; LOAD zero; NATIVE add;
  STORE value`. The control uses `DROP` in place of `NATIVE` and leaves the
  same value. The delta includes the native instruction and its wrapper,
  arithmetic, stack checks, and encoding differences; it is not an
  estimate of the savings from a hypothetical opcode.
- **No-op native:** 32 zero-input, zero-result calls compared with the
  empty entry. The wrapper returns zero without accessing the frame. The
  delta includes native dispatch, binding lookup, frame setup, the
  indirect call, and post-call checks.
- **Scalar pass-through:** the same 32 `LOAD; LOAD; NATIVE; STORE`
  repetitions and the same two-input, one-result signature as checked
  add. The wrapper pops both arguments and pushes the left one without
  checking or performing arithmetic. Right is zero, so the add,
  pass-through, and `DROP` cases all leave the same value. Comparing
  pass-through with `DROP` estimates the extra cost of this scalar
  boundary; comparing add with pass-through estimates the incremental
  cost of checked arithmetic with the same frame shape.

The original native extension labeled captures `suite=native`; current
builds emit `suite=heavy` and the collector still accepts the archived
suites. Deltas are computed
within a trial and divided by 128 invocations and 32 operations per
invocation before summarizing. Different entry IDs and code placement
can contribute to the differences. These are differential board probes,
not isolated timings of individual C functions.

## Measured p99 costs

The second run captured **105 batches from five boots per image** on the
nRF52833 DK (64 MHz DWT, Zephyr 4.5.0, SDK 1.0.1, Picolibc, `-Os`, no LTO).
The initial 21-trial pilot is not used for p99.

Each row compares the same entry and package on the same board. The only
runtime change is that generated trusted code no longer scans skipped
instructions. Target-verified firmware was byte-identical to the baseline.

| Case | Trusted baseline p99 cycles/invocation | Trusted candidate p99 cycles/invocation | Target-verified p99 cycles/invocation |
|---|---:|---:|---:|
| Empty | 496.5 | 500.3 | 677.4 |
| Taken, zero pairs skipped | 665.4 | 663.7 | 926.0 |
| Taken, eight pairs skipped | 1,033.7 | 664.3 | 1,009.5 |
| Taken, 32 pairs skipped | 2,119.6 | 705.6 | 1,095.2 |
| Taken, 128 pairs skipped | 6,381.3 | 724.5 | 1,172.9 |
| Untaken, zero pairs skipped | 654.8 | 657.6 | 923.9 |
| 32 `DROP` controls | 8,851.1 | 8,595.3 | 10,963.2 |
| 32 checked native adds | 14,854.6 | 14,547.0 | 18,338.4 |

The 128-pair case was 8.81× as fast by p99 in trusted embedded. It is
intentionally branch-heavy and does not predict the controller speedup.
The probe image grew by 16 B of flash and used the same static RAM.

The p99 of the **paired** add-versus-drop deltas was 191.9 cycles per
operation in the trusted baseline and 259.0 in target-verified. This is
the percentile of per-trial differences, not the difference of the two
columns' percentiles. Lua is a workload-level comparator; see the
[controller matrix](../../../samples/zephyr/controller/README.md#measured-controller-baseline).

## Native frame costs

The extended suite ran on the nRF52833 DK with GCC 14.3.0, `-Os`, and no
LTO, using byte-identical packages across the trusted and independently
verified builds. Collection took 36.21 seconds. Five boots per image
produced 105 batches per case; every batch reached the expected state
and reported success. Percentiles below describe those batches, not
boot-level or application-level latency.

| Paired delta, cycles per operation | Verified median / p99 | Trusted median / p99 |
|---|---:|---:|
| No-op native vs. empty entry | 213.9 / 217.5 | 152.4 / 155.2 |
| Scalar pass-through vs. `DROP` | 237.8 / 239.9 | 195.2 / 202.8 |
| Checked add vs. scalar pass-through | −9.0 / −8.4 | 8.2 / 10.3 |

The verified probe used 30,676 B flash and 7,808 B static RAM. The trusted
probe used 25,008 B flash and 4,608 B static RAM. These are probe footprints,
not an estimate of the size of a faster call path.

The runtime path costs hundreds of cycles in this probe even when the
callback has no work to do. The much smaller, sign-changing add delta
does not isolate the price of overflow checking: the two compiled
wrappers use different instruction layouts and branch directions, and
the bytecode entries and binding ordinals differ. The verified add
wrapper still executes a checked `adds` followed by a carry branch.
Neither column predicts a workload speedup, and multiple-result frames
were not measured.

The raw captures and summary are in `build/native-cost-screen/`. To
repeat, use the build and collection commands above with a fresh
output directory. The collector's compatibility, pairing, and
normalization checks can be run with
`python3 -B tests/zephyr/cost_probe/test_collect.py`.

## Native descriptor forwarding screen

On the Cortex-M4 reference build, the verified `NATIVE` handler copies
the admitted binding's callback, user, and argument/result counts into a
temporary `struct bvm_native` before passing a pointer to the frame helper.
The candidate passed those fields directly instead, retaining the same
helper for raw, trusted, verified, and direct calls. It kept ordinal and
NULL checks, stack/capacity checks, the callback ABI and user pointer,
frame effect validation, result type checks, and native fault mapping.

The candidate eliminates the descriptor copy, but GCC still places five
helper arguments on the caller's stack at `-Os` on this target. Eliminating
a temporary C object is therefore not equivalent to eliminating stack
traffic. No binding tables, package bytes, or compiler options changed.

On the nRF52833 DK, all 54 passes in three quick screens matched the
golden traces. Each screen took about 15 seconds and used three fresh
boots per image, with C and Lua included. The sampling reference below
is the unchanged confirmed image, whose 100 observations were identical;
the heavy reference was rebuilt and screened alongside the candidate.
Candidate observations are **not p99**.

| Workload | Verified reference, steady cycles | Direct fields, steady cycles | Lua control, steady cycles |
|---|---:|---:|---:|
| Sampling startup/recovery | 9,403 | 9,796 | 8,149 |
| Heavy | 7,783,257–7,783,396 | 7,784,106–7,784,343 | 2,999,245–2,999,265 |

Sampling took 4.2% more steady cycles and heavy was effectively flat in
steady state. The candidate also increased observed first-use cycles on
both workloads. Flash and static RAM did not change, and heavy's observed
steady stack watermark grew from 412 B to 424 B. The candidate passed all
41 CTests in Release and ASan/UBSan, but was removed on performance grounds.
Keep the existing frame helper. Raw captures and image hashes are under
`build/native-fields/`; no longer p99 run was made.

## Native depth writeback

The earlier descriptor experiment changed how values were passed to the
frame helper. This experiment leaves that helper alone. The interpreter
passes an addressable depth temporary to each native call and copies the
updated depth back only on success. On error the interpreter returns
immediately, as before; its local depth is not published. The public
direct-call API is unchanged, including its prefix-preserving fault
behavior. The native frame ABI, fuel, bounds and effect checks are
unchanged.

In the Cortex-M4 GCC 14.3.0 `-Os` controller disassembly without LTO,
the old `bvm_run` spilled the address-taken depth at entry and looked it
up in `PUSH`, `LOAD`, `STORE`, `DROP`, `JZ`, and `HALT`. With the temporary,
the hot depth stays in a register across those handlers and the stack
load/store for depth is restricted to the native handler. The binary
function shrank by four bytes.

On the nRF52833 DK, all **66 passes across 33 boots** matched the
golden outputs. These are three-boot medians, not p99. The references
are the earlier reload-trim and trim + LTO screens for controller
and heavy, and the unchanged synthetic sampling baseline. Each row
uses identical package bytes before and after.

| Workload / GCC flags | Reference steady cycles | Candidate steady cycles | Change |
|---|---:|---:|---:|
| Controller, `-Os` | 204,481 | 200,956 | −1.72% |
| Controller, `-Os` + LTO | 149,573 | 145,585 | −2.67% |
| Heavy, `-Os` | 7,111,520 | 6,976,597 | −1.90% |
| Heavy, `-Os` + LTO | 6,577,106 | 6,759,279 | +2.77% |
| Sampling, `-Os` | 9,403 | 9,717 | +3.34% |

Flash was unchanged or 16–32 B smaller, with unchanged static RAM.
The stack watermarks matched the corresponding references when
compared with the larger of the earlier screen and p99 observations.
Lua was still faster in steady state in each screen. Both Release
and ASan/UBSan passed 41/41 CTests with the candidate, including
existing raw and verified native effect and fault cases.

Reject the change: reducing spills in one build was not a reliable
workload improvement. The original helper call was restored without
adding an option or starting a p99 run. Build and screen artifacts
are under `build/native-depth/`.

## Heavy steady-pass attribution

The [host steady replay](../../../samples/host/heavy/README.md#match-the-boards-steady-replay)
counted the exact 250-tick, reload-trimmed package used in the pointer
cursor confirmation. It executed 55,260 instructions, including
28,160 loads/stores and 12,550 native calls. The 8,540 calls to heavy
add and multiply alone accounted for 68.0% of native dispatches.

The separate `suite=heavy` board fixture uses the real `heavy_add` and
`heavy_mul` frame callbacks, and the same GCC 14.3.0 `-Os` + LTO and
local ISR settings as the confirmed workload. Add-zero and
multiply-by-one preserve the checked value of 7, and each has a
two-input, one-result pass-through control with the same loads and
store. No extra instrumentation runs inside the executor or callbacks.
The new stack cases separately compare a repeated `LOAD; STORE` pair
with an empty entry and add `LOAD; DROP` on top of that pair.

| Paired delta, median cycles per operation or pair | Verified | Trusted |
|---|---:|---:|
| `LOAD; STORE` vs. empty | 145.4 | 93.3 |
| Additional `LOAD; DROP` | 84.2 | 67.3 |
| No-op `NATIVE` vs. empty | 209.5 | 121.3 |
| Scalar pass-through vs. `DROP` | 261.9 | 170.5 |
| Checked heavy add vs. same-frame pass-through | 36.3 | 38.2 |
| Checked heavy multiply vs. same-frame pass-through | 44.9 | 43.6 |

All 63 batches per case completed in each mode, from three boots per
image. The 29.84-second run produced paired medians, not p99. Packages
were byte-identical across modes. These are marginal differences in
short probes, not additive buckets for the 99.53 ms full replay: code
placement, entry lookup, result checks and wrapper code shape can
affect the deltas. In particular, a pass-through still moves cells
through the native frame. Do not multiply the probes by dispatch
counts to claim elapsed-time shares or a predicted speedup.

The most promising next target is the repeated scalar call path, not
faster checked arithmetic inside the wrappers. Slot traffic is also
frequent, but this result does not justify broadening the slot ISA or
adding a second ABI. Keep any candidate limited to compiler-owned
operations, and screen the same change outside the heavy fixture.

To repeat the board probe, use the build and collection commands above,
adding `local-isr.conf;lto.conf` from the
[compiler flag experiment](../compiler_flags/README.md) to each
firmware's overlays (keep `trusted.conf` for the trusted build) and
passing `--boots 3` to the collector. Raw captures are under
`build/heavy-cost-lto-capture/`.

### Follow-up: inline frame access in the heavy scalar wrappers

The confirmed GCC `-Os` + LTO build still calls `pop_pair` from
`heavy_add`, which calls the frame pop helper twice; the add separately
calls the frame push helper. The experiment exposes the same checked
accessors to the heavy scalar translation unit as private inline
functions. The public C functions delegate to those same accessors.
There is no public frame layout change, new entry point, different
calling convention, or change to overflow handling or the interpreter's
post-call validation. The parity and publication bindings are unchanged.

Build the ordinary trimmed heavy sample twice with the same `-Os` + LTO
overlays, toggling `-DHEAVY_INLINE_FRAME=ON` only in the candidate. Keep
all private opcode options off. Check the emitted package and `.config`
for identity. Plain `static inline` produced byte-identical firmware to
the control: GCC still outlined the accessors at `-Os` + LTO. The
candidate therefore requests `always_inline` for these two accessors
in `heavy_native.c` only on GCC/Clang. Assembly confirms that the
add and multiply wrappers still call `pop_pair`, but the two
`bvm_frame_pop` calls inside it and the separate `bvm_frame_push`
calls in the wrappers are gone.

The rebuilt control matches the previously confirmed pointer-cursor
firmware byte for byte. With matched packages and Kconfig, the
candidate uses 27,312 B flash versus 27,296 B for the control and
the same 15,424 B static RAM. Host lifecycle and steady-count checks
passed; the latter reproduced 55,260 dispatches and 12,550 native calls.

Use the existing heavy timing runner with the two verified images
and the same Lua image (from the repository root):

```sh
root=build/heavy-inline-frame
lua=build/heavy-flags/os-lto/lua
python3 -B tests/zephyr/controller/timing.py build/discard-setf/heavy \
  "$root/screen" --workspace "$workspace" --port "$port" --dev-id "$dev_id" \
  --workload heavy --with-lua \
  --flag-pair frame-control "$root/control/verified" "$lua" \
  --flag-pair frame-inline "$root/candidate/verified" "$lua" \
  --screen --variants verified-frame-control verified-frame-inline lua-frame-control
```

This initial experiment affects only the heavy fixture's five scalar
wrappers. It cannot establish a speedup in controller or sampling, and
does not change their bindings or lowering.

On the nRF52833 DK, all **18 passes across nine boots** matched the
golden trace. The matched GCC `-Os` + LTO screen took 15.7 seconds.

| Mode | Observed steady cycles (min–max) | Median steady cycles | Max observed stack, first / steady |
|---|---:|---:|---:|
| Verified BVM, control | 6,369,669–6,369,692 | 6,369,672 | 724 / 288 B |
| Verified BVM, inline frame | 5,963,720–5,971,907 | 5,966,729 | 724 / 260 B |
| Lua 5.5.0 | 2,772,914–2,772,923 | 2,772,922 | 760 / 724 B |

Inlining cut the observed steady median by **6.33%** (99.53 → 93.23 ms).
The three-boot watermarks do not establish stack bounds or p99.
Verified BVM still took **2.15×** Lua's steady cycles. Retain this as a
private candidate, not a default. The next check is applicability to
shared, compiler-owned scalar wrappers beyond this fixture before
treating the result as evidence for broader adoption. Logs and image
hashes are in `build/heavy-inline-frame/screen/`.

Host lifecycle and steady-count checks can be run with
`BVM_HEAVY_INLINE_FRAME=1 sh samples/host/heavy/run.sh` and the
[steady profiling command](../../../samples/host/heavy/README.md#match-the-boards-steady-replay).

### Shared `std` wrapper trial

`BVM_STD_INLINE_FRAME` applies the same checked accessors to the shared
`std` library without changing its IDs, function signatures, arithmetic
or fault handling. It is private and off by default. The verified
debounce replay uses ordinary `std` bindings and can exercise the opt-in
with `BVM_STD_INLINE_FRAME=1 sh tests/benchmarks/debounce/run.sh`.

For board attribution, build two verified images as in the heavy LTO
probe, both with `-DBVM_COST_PROBE_STD=ON`. Add
`-DBVM_COST_PROBE_STD_INLINE=ON` only to the candidate. `add` and `mul`
then call the shared `std` implementations, while the pass-through
controls remain unchanged. Collect three boots per image:

```sh
root=build/std-inline-frame
python3 -B tests/zephyr/cost_probe/collect.py "$root/control" "$root/capture" \
  --verified-candidate "$root/candidate/verified" --boots 3 \
  --workspace "$workspace" --port "$port" --dev-id "$dev_id"
```

The collector requires byte-identical packages and Kconfig and records
each image hash. This measures the shared arithmetic bindings in an
isolated probe; the debounce check measures correctness, not latency.

With GCC 14.3.0 `-Os` + LTO, disassembly shows the control add and
multiply each call the pop helper twice and the push helper once.
The candidate has no out-of-line calls in either wrapper. Verified
probe flash grew from 28,016 to 28,064 B; static RAM stayed at 7,808 B.
The ordinary and inlined `std` wrapper tests both check numeric
boundaries and verify that a malformed frame faults without changing
the live stack prefix.

The nRF52833 DK run took 32.3 seconds. All 63 batches per case in each
image passed their state checks and the image hashes were verified.
These are paired medians in cycles per operation, not p99:

| Comparison | Standard frame access | Inline frame access |
|---|---:|---:|
| `std` checked add vs. `DROP` | 262.61 | 224.91 |
| `std` checked multiply vs. `DROP` | 278.07 | 240.30 |
| `std` checked add vs. its pass-through | −0.70 | −28.65 |
| `std` checked multiply vs. its pass-through | 8.49 | −19.66 |
| Unchanged pass-through vs. `DROP` | 263.27 | 253.56 |

The arithmetic cases improved by about 38 cycles per operation
against `DROP`; the same-signature pass-through comparisons improved
by about 28 cycles. The unchanged pass-through itself moved by about
10 cycles against `DROP`, so the full difference cannot be assigned
to the removed calls. A negative delta against the pass-through means
the inlined arithmetic wrapper beat a control that still used the
out-of-line helpers, not that arithmetic took negative time.

Both debounce runs agreed with C and Lua on all five correctness
traces. The next gate is end-to-end timing for an ordinary `std` policy
against the same inputs and Lua, not adoption based on the microprobe.
