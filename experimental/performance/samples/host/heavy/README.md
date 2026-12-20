# Resumable heavy workload in Lizp

This host sample adapts the numeric workload in Zano's
[Lua Zephyr heavy sample](https://github.com/zano-systems/lua_zephyr/blob/fef85a7ef3810525fd81ad310453112a652d54c9/samples/heavy/src/heavy.lua).
It exercises shared state across entries, typed private functions, bounded
`dotimes` expansion, checked arithmetic, and native result publication.

[`heavy.lizp`](heavy.lizp) processes ten items per active call to its default
entry. Each job takes five ticks to accumulate 50 polynomial terms and 20 ticks
to reduce 200 weighted values. The caller can pause, resume, or reset between
ticks. Progress lives in the Lizp instance. The C runner schedules the calls
and validates each result.

The original Lua script creates functions at runtime, recurses, builds a
string, and fills a table before reducing it. This sample uses the closed
form of the fixed recursive term, tracks an ASCII checksum as characters
are produced, and folds weighted values as they are generated. Job zero
matches the original numeric result, `838332356`. Jobs 1–9 add their job
index to the score so both parity branches are exercised. Each job also emits
the ASCII checksum `3875`. This is an adaptation, not a direct benchmark of
the upstream Lua workload.

The [nRF52833 benchmark](../../zephyr/heavy/README.md) runs this same
resumable adaptation in C, both BVM modes, and Lua.

## Run on a host

With Python 3.10+ and a C11 compiler such as Clang or GCC, run from the
repository root:

```sh
sh samples/host/heavy/run.sh
```

The runner builds and executes both the verified-package and trusted embedded
variants on the host. It checks byte-identical packages and traces, publication
on the exact completion tick, pause/resume mid-job, reset during a paused partial
job, and reset after all ten jobs finish. Build artifacts are temporary. Set
`PYTHON` or `CC` to select the interpreter or compiler.

## Profile instruction activity on a host

With Clang and the matching `llvm-profdata` and `llvm-cov` tools:

```sh
BVM_HEAVY_PROFILE=1 CC=clang sh samples/host/heavy/run.sh
```

Set `LLVM_PROFDATA` and `LLVM_COV` to their full paths if they are not on
`PATH`. The profile build runs the same golden workload, including
pause/resume, completed and idle ticks, and resets. Clang coverage counts
executions in `core/bvm.c`; the interpreter has no profiling code in it.

| Mode | Dispatches | Native calls | Taken branches | Skipped instruction decodes |
|---|---:|---:|---:|---:|
| Target-verified BVM (host) | 84,563 | 15,622 | 4,845 | 0 |
| Trusted embedded BVM, before branch change (host) | 84,563 | 15,622 | 4,845 | 191,661 |
| Trusted embedded BVM, after branch change (host) | 84,563 | 15,622 | 4,845 | 0 |

Recorded with Apple Clang 21.0.0. A skipped instruction decode means one
opcode read and width lookup in the branch-boundary scan. It is not a count
of encoded operand bytes or a timing measurement. The dispatch, native-call
and taken-branch counts stayed identical after reusing the trusted build's
branch-boundary check. See the [board cost probe](../../../tests/zephyr/cost_probe/README.md)
for the separate timing experiments. Lua remains a workload-level comparator;
these are BVM interpreter diagnostics only.

The profile also accounts for every native dispatch by callback. In the
15,622 calls above, both modes recorded 7,644 adds, 3,080 multiplies,
1,165 subtracts, 958 equality checks, 333 less-than checks, 2,430 parity
checks, and 12 publications. Adds were 48.9% of the native calls in this
host scenario. That identifies an experiment to try, not a share of
elapsed cycles or a predicted speedup.

### Match the board's steady replay

```sh
BVM_HEAVY_PROFILE=steady CC=clang sh samples/host/heavy/run.sh
```

This mode uses the ordinary v1 package with discarded reloads trimmed,
matching the [confirmed pointer-cursor board build](../../../tests/zephyr/compiler_flags/pointer-decode.md#heavy-p99-confirmation).
It completes a warm-up pass and resets the behavior, then clears the
coverage counters. The counted pass checks all ten jobs at their
publication ticks and runs exactly 250 tick entries, excluding reset
and lifecycle checks. Verified and trusted executions produce the
same trace, package and counts.

| Opcode | Executions per pass |
|---|---:|
| `LOAD` | 17,560 |
| `NATIVE` | 12,550 |
| `STORE` | 10,600 |
| `PUSH` | 7,840 |
| `JZ` | 3,750 |
| `JMP` | 2,230 |
| `DROP` | 480 |
| `HALT` | 250 |
| **Total** | **55,260** |

There were 3,750 taken branches and no branch-boundary scans. The native
calls were 6,040 adds, 2,500 multiplies, 2,000 parity checks, 1,000
subtracts, 750 equality checks, 250 less-than checks, and 10 publications.
Loads and stores made up 51.0% of all dispatches; add and multiply
made up 68.0% of native calls. These are execution counts, not shares of
elapsed cycles. See the [paired board probes](../../../tests/zephyr/cost_probe/README.md#heavy-steady-pass-attribution)
for timing evidence.

## Compiler resource report

| Resource | Value |
|---|---:|
| Serialized package | 2,811 B |
| Operand stack peak | 3 cells |
| Data storage | 38 cells, including 8 persistent and 30 private |
| Default entry maximum path | 397 VM instructions |
| Verifier scratch | 9,684 B |

The compiler unrolls the ten-item `dotimes` bodies. Each active tick advances
one phase only. The fuel count bounds VM instructions, not work inside the
C bindings. Verifier scratch is generated provisioning for the verified
variant. Trusted embedded checks the package at build time and omits that
buffer. These figures are compiler resource counts, not whole-firmware
flash or RAM measurements.

## Recorded Zephyr footprint baseline

The following measurements are from `qemu_cortex_m3` with Zephyr v4.5.0,
Zephyr SDK 1.0.1, Picolibc, and size optimization without LTO. All three
firmware variants used the same scheduling and result checks as the host
runner. They produced identical traces for all ten jobs and passed the
completion-tick, pause/resume, and reset checks.

| Measurement | Trusted embedded BVM | Target-verified BVM | `lua_zephyr` |
|---|---:|---:|---:|
| Whole firmware flash | 15,280 B | 20,432 B | 60,596 B |
| Whole firmware static RAM | 5,440 B | 15,208 B | 11,648 B |
| Observed main-thread stack use | 336 B | 668 B | 840 B |
| Reserved verifier scratch | 0 B | 9,684 B | — |
| Reserved private Lua heap | — | — | 4,160 B |

Flash and static RAM are from the linker memory-region summary. Static RAM
already includes the shared 2,048 B main-thread stack reservation and any
verifier scratch or Lua heap. Stack use is an observed watermark, not a
worst-case bound. Target-verified BVM uses 3,560 B more static RAM than Lua
in this build; it keeps verifier scratch reserved after first use.

The Lua variant used `lua_zephyr` at `fef85a7`, with one Lua 5.5.0 state,
stripped precompiled bytecode, and no standard libraries. It implemented
this resumable scalar workload, not the upstream script that creates strings
and tables. The module still selected Zbus, with its unused subscriber pool
sized to one buffer. The 4,160 B heap was the smallest tested size that
completed without an allocation failure.

This table preserves the measured baseline. The checked-in `run.sh` reruns
the host checks only; the temporary Zephyr and Lua harnesses are not included.
