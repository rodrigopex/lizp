# Digital-input debounce holdout

A caller feeds one digital input level (`u32` value 0 or 1) per sample.
The policy starts low and publishes the new stable level only after
three consecutive samples at a different level. Any sample at the
current stable level resets the disagreement count. The returned level
is the only output; the caller decides how to act on a transition.

[`policy.lizp`](policy.lizp) uses ordinary portable behavior compilation
and the repository's `std` bindings. The host test uses the normal
independent fixed-machine admission API with one input and one result
per call. The Lua policy accepts the same level as a function argument
and uses a closure to retain the same state; it does not emulate BVM's
instruction sequence. The host drivers use I/O only to feed and check
traces and are not performance harnesses.

Run from the repository root with a C11 compiler, Python 3.10+, and Lua:

```sh
sh tests/benchmarks/debounce/run.sh
```

`BVM_OPTIMIZE_PRIVATE_SLOTS=1` reruns the same check with experimental
compiler-private-slot pruning. This source has no slots eligible for
that pass; both compiler settings produced byte-identical packages.

`BVM_STD_INLINE_FRAME=1` reruns the same verified replay with the
experimental inlined frame accessors in the shared `std` library.
This is a correctness check, not a timing mode.

`check.py` checks every returned sample against an independent run-length
oracle. Its five fixed traces cover stable input, initialization from
high, alternating noise, both directions of a transition, aborted
transitions, and exact threshold boundaries. These are synthetic
correctness traces. Board acceptance needs a separately recorded input
replay from a physical digital input, matched call/return boundaries and
the normal benchmark p99 protocol. The host test does not measure latency.

To check a recorded replay at the host boundary, pass one or more
nonempty ASCII files containing `0` and `1` samples (line breaks are
ignored):

```sh
sh tests/benchmarks/debounce/run.sh path/to/input-levels.txt
```

Keep the board, digital input, sample period, and capture method with the
recording; the file itself records only the sample sequence.

## Board screen: shared `std` frame inlining

Build this directory as a Zephyr app for `nrf52833dk/nrf52833` using the
[pinned Zephyr SDK and Lua module](../../../samples/zephyr/heavy/README.md#reproduce-on-nrf52833dknrf52833).
Use the `local-isr.conf` and `lto.conf`
[overlays](../../zephyr/compiler_flags/README.md) for all three images.
Build `verified` with defaults, `verified-inline` with
`-DDEBOUNCE_INLINE_FRAME=ON`, and `lua` with the Lua module and
`samples/zephyr/heavy/lua.conf` added to the overlays. The two verified
images embed the same ordinary Lizp machine and package.

Each pass sums the cycle counts of the five existing synthetic replays
(244 samples in total). A replay starts with fresh debounce state. Only
the first trace of the first-use pass includes initialization; other
trace initialization and all teardown occur outside the timed intervals.
Timing includes the host-to-policy call, the policy, the returned result,
and storing it in the output buffer, but excludes UART and golden checks.
The collector compares every returned sample against the same independent
oracle as the host test.

```sh
python3 -B tests/zephyr/controller/timing.py \
  build/debounce-board build/debounce-board/screen \
  --workspace "$workspace" --port "$port" --dev-id "$dev_id" \
  --workload debounce --with-lua --screen \
  --variants verified verified-inline lua
```

The three-boot screen is for the inlining adoption decision, not a p99 or
field-performance claim.

### Result: leave frame inlining off by default

All 18 passes across nine boots on the nRF52833 DK matched the oracle
using GCC 14.3.0 `-Os` + LTO. Each image reproduced its cycle counts
on all three boots; the screen took 14.85 seconds.

| Mode | First-use cycles | Steady cycles | Flash | Static RAM | Stack, first / steady |
|---|---:|---:|---:|---:|---:|
| Verified BVM | 570,370 | 363,876 | 28,144 B | 7,744 B | 724 / 724 B |
| Verified BVM, inline `std` | 576,486 | 361,977 | 28,416 B | 7,744 B | 724 / 724 B |
| Lua 5.5.0 | 247,133 | 201,907 | 66,228 B | 17,568 B | 752 / 744 B |

Inlining saved 0.52% in steady state, increased first-use cycles by
1.07%, and added 272 B of flash. The synthetic policy therefore does
not support enabling the opt-in by default. The inlined candidate
was not taken to p99.
The candidate still took 1.79× Lua's steady cycles. The firmware hashes
and raw captures are in `build/debounce-board/screen/`.

For the [final BVM/Lua comparison](../RESULTS.md#latency), the ordinary
`verified` and `lua` images were confirmed separately with 100 boots
each. Both reproduced their screen counts on every boot. To repeat,
use a fresh output directory and replace `--screen --variants verified
verified-inline lua` with `--variants verified lua`.
