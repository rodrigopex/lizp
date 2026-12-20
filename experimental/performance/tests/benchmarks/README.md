# Matched workload acceptance suite

The [final results](RESULTS.md) close the current research round.
The synthetic replays measure performance on the board, not field
behavior; the general speed target was not reached.

The target is independently verified BVM at **at most half the matched
Lua steady-state p99**, not a speedup from changing the work or moving it
outside the timed interval. This page fixes the workload classes and
distinguishes tuning fixtures from acceptance evidence.

| Class | Workload and timed unit | Role | Current evidence |
|---|---|---|---|
| Mixed control and state | [Environmental controller](../../samples/zephyr/controller/README.md): one full 26-tick pass | Development | C, both BVM modes, and Lua board p99 |
| Scalar computation | [Resumable heavy workload](../../samples/zephyr/heavy/README.md): ten jobs, 250 active ticks | Development | C, both BVM modes, and Lua board p99; fixture rewrites do not qualify production performance |
| Stateful scalar input | [Digital input debouncer](debounce/README.md): five replays, one typed input and output per sample | Holdout | Host C/BVM/Lua correctness and synthetic board BVM/Lua p99; no physical input trace |
| Native-interaction-heavy policy | [Sampling startup and recovery](sampling/README.md): one ordered device-call and state trace, including a failing configuration | Holdout | Synthetic board p99 for C, verified BVM and Lua; no recorded application replay |
| Structured event policy | A typed borrowed event through the same caller-owned callback in both runtimes | Deferred | Requires the [typed borrowed event milestone](../../../history/PLAN.md#phase-5--structured-messages-and-typed-event-entries); not an inferred scalar result |

For the holdouts, fix the source, traces, and expected results before
timing or tuning on them. The checked-in debounce traces are correctness
fixtures, **not captured field data**. Use independently captured
digital-input traces for an application-level latency result. For the
sampling policy, record the ordered device calls and errors as well as
returned results; include an actual application trace before claiming
the class. Do not keep replacing the trace until one runtime wins.

Match observable semantics and the call boundary, not implementation
choices. C may compile ahead of time, Lua should use ordinary idioms and
its own precompiled bytecode, and BVM must independently admit ordinary
compiler output. Keep the I/O emulation, timing boundaries and reasons
for any unmatched errors explicit. If measuring time with real device
waits, report it separately from CPU-bound execution.

Report nearest-rank steady p99 with at least 100 samples, first-use cost,
flash, static RAM and stack use per workload. Keep Lua and unfavorable
results in the table. The provisional hardware is `nrf52833dk/nrf52833`;
a general claim also needs a representative second target or toolchain.
Any missing or failing class remains visible, and a tuning-suite win
does not substitute for holdout results.
