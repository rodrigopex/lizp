# BVM performance plan

**Status: research closed.** Keep the portable interpreter. Across four
matched nRF52833 DK workloads, verified BVM averaged **61.6% less flash**
and **42.1% less static RAM** than Lua. Its steady passes took **1.45×**
as long (geometric mean of per-workload time ratios). It beat Lua on
synthetic sampling only. The general 2× speed target was **not met**.
See the [final results and adoption decisions](tests/benchmarks/RESULTS.md)
for the matched comparisons, averaging method, and separate JIT findings.
The phases below record the investigation, not a queue of remaining work.

**Target:** Portable Zephyr execution across CPU architectures. The
initial reference is the Nordic nRF52833 DK (`nrf52833dk/nrf52833`,
Cortex-M4), GCC, and its qualified 64 MHz DWT timer. GCC build flags
and optional Clang are separate experiments. Flash/RAM budgets for a
production change are still open.

## Goal and boundaries

Target **at least 2× Lua's throughput on fixed work**, measured as
target-verified BVM steady-state p99 at or below half Lua's p99 for the same
unit of work, while retaining the heap-free, explicitly bounded, portable C
engine. The target is a general advantage on representative embedded
behaviors that both runtimes can express, not a win on one selected fixture
or a claim about every Lua program. Use conventional Lua, not LuaJIT.

### Performance targets and baselines

For the same workload, pass, hardware and matched build conditions,
report **`S_Lua = Lua p99 / BVM p99`** and **`S_BVM = original BVM p99 /
candidate BVM p99`** separately. Also report the delta against the
immediately preceding accepted BVM build. Keep the original artifact
and manifest; if a rebase or toolchain change invalidates the comparison,
rebuild and rerun the named reference rather than mix runs.

| Target | `S_Lua` | Candidate BVM latency |
|---|---:|---:|
| Minimum | 1.0× | Same as Lua |
| Competitive | 1.5× | At most two-thirds of Lua's |
| Main goal | 2.0× | At most half of Lua's |
| Stretch | 3.0× | At most one-third of Lua's |

The early heavy-workload milestone is **`S_BVM ≥ 2.0×`**, independent of
Lua parity. Neither that milestone nor a synthetic workload win qualifies
the general claim. Do not average away a miss or multiply hypothetical
speedups from independent experiments.

### What qualifies as a general result

The [acceptance suite register](tests/benchmarks/README.md) separates
the tuning benchmarks from holdouts and tracks outstanding real input
traces and board validation.

- **Separate development from acceptance.** The controller and heavy
  benchmarks help identify costs. Before optimizing further, fix a broader
  matched suite and hold out workloads and input sequences from tuning.
  Include scalar and branch-heavy policies, stateful event handling where
  BVM supports the same contract, and native-interaction-heavy behaviors.
  Include representative application code, not only synthetic kernels.
- **Match observable work.** Use the same input traces, checkpoints,
  outputs and side-effect order. Compare idiomatic Lua with its normal
  native arithmetic, precompiled bytecode, and a realistic memory/GC
  configuration. Do not move Lua work into slower adapters, force it to
  follow BVM's instruction structure, or move BVM work out of the timed
  region. If overflow or other semantics differ, disclose them and report
  an additional matched checked-semantics comparison where appropriate.
- **Require a general implementation.** Benchmark-only opcode selection
  and fixture transforms are diagnostic evidence, not acceptance.
  Qualify the goal on ordinary source builds with independently verified
  bytecode and a documented production configuration. A faster C translation,
  trusted-only result, or narrower input contract does not substitute for
  verified BVM.
- **Report per workload, not just an aggregate.** Use nearest-rank p99
  with at least 100 samples per workload and configuration; report startup,
  stack, flash and RAM too. To claim the general result, reach at most
  half Lua's p99 in each predeclared CPU-bound workload class, including
  holdouts, and reproduce it on another representative target or toolchain.
  Report misses and I/O-bound results separately; a shared external wait may
  limit the end-to-end speedup no matter how fast the interpreter is.
  Keep Lua in every workload-level table and label missing measurements.

The targets depend on the matched Lua image. With the original `-Os`
settings, the development thresholds were **1.122 ms** for the 26-tick
controller pass and **23.432 ms** for the 250-tick heavy pass. The
[private hybrid experiment](tests/zephyr/mul_push_probe/README.md#confirmed-heavy-p99)
reached 65.393 ms on heavy, still 2.79× the allowed time in that run.
It is not the ordinary verified build. Never substitute a trusted build
or a changed workload for the target-verified comparison.

This is a performance track alongside the [project roadmap](../history/PLAN.md), not a
renumbering of that roadmap or a change in deployment policy. Keep
architecture-independent bytecode and a checked, standard C switch
reference that runs every supported program. Optional GCC/Clang paths
must have a portable fallback. Do not add a JIT, generated executable
memory, architecture-specific assembly, LLEXT, runtime type tags,
adaptive specialization, a new register bank, or a register-VM rewrite.

Preserve independent admission, native grants and effects, context and
reentrancy checks, checked arithmetic, canonical Booleans, explicit
conversions, and statically bounded resources. Native calls remain the
boundary for external effects. Never reinterpret old bytes or imports;
version incompatible changes and test default rejection of unsupported
pairs. Activation rejection must preserve active state. Host activation
evidence does not establish [target OTA support](../history/PLAN.md#phase-7--verified-runtime-replacement-and-bytecode-only-ota).

## Starting evidence

At `ab73223`, [ISA v0](../../spec/isa-v0.md) has eight opcodes, and Lizp runtime
integer operations use declared scalar natives. Replacing a native operation
could save frame setup, argument/result handling and an indirect call. Width
decode, stack traffic and dispatch are separate hypotheses. The taken-branch
boundary scan is a **trusted embedded and raw** cost, not a target-verified
cost; the verified path already skips that scan. Conversely, packaged execution
charges fuel per instruction and checks typed native results; the current
trusted embedded path relies on build-checked forward-only code and does not
perform the same runtime checks. Do not present these modes as interchangeable.
See [`core/bvm.c`](../../core/bvm.c) and the [package contract](../../spec/package-v1.md).

| Historical QEMU footprint | C | Trusted BVM | Target-verified BVM | Lua |
|---|---:|---:|---:|---:|
| Heavy, flash | — | 15,280 B | 20,432 B | 60,596 B |
| Heavy, static RAM | — | 5,440 B | 15,208 B | 11,648 B |
| Controller, flash (Picolibc comparison) | 11,820 B | 13,596 B | 19,072 B | 60,896 B |
| Controller, static RAM (Picolibc comparison) | 6,648 B | 6,712 B | 8,216 B | 12,696 B |

Sources and limitations: [heavy sample](samples/host/heavy/README.md) and
[controller sample](samples/zephyr/controller/README.md). These are whole-image
figures for Zephyr v4.5.0 / SDK 1.0.1, `qemu_cortex_m3`, size optimization
without LTO. Heavy verified RAM includes 9,684 B of verifier scratch;
heavy Lua RAM includes a 4,160 B heap. Neither table measures board latency.
The original Lua harnesses for those historical measurements were not
checked in. The current [controller](samples/zephyr/controller/README.md#measured-controller-baseline)
and [heavy](samples/zephyr/heavy/README.md#measured-p99-results) board
harnesses now reproduce matched C/BVM/Lua measurements. The separate
controller QEMU regression still covers C and both BVM modes.

Lua's virtual registers are indexed cells, not CPU registers. It can use
dedicated arithmetic and register-addressed instructions while its C API
remains stack-based. BVM can likewise explore direct access to existing
data slots without changing its native calling convention.

## Execution priority and implementation waves

These phases belong to this performance plan, not to `PLAN.md`. Phase
numbers identify experiments; waves determine execution order. Earlier
measurements remain evidence even where the new order differs. Expected
benefits are hypotheses. Apply each change in isolation and keep
negative results; these waves are not permission to start all of them.

| Wave | Phases | Priority and decision |
|---|---|---|
| 0 — Establish evidence | 0 | Matched board workloads and profiles recorded. The holdout inputs are synthetic, not field recordings. |
| 1 — Low-risk changes | 0B, 1A–1B | GCC flags measured independently. Keep `-Os` + LTO optional and checked arithmetic opcodes private. |
| 2 — Execute fewer instructions | 1C, selected 6A–6C, 4A | With approval, compare a small slot/stack hybrid with the stack reference, then test profile-selected fusion and compact immediates. The increment pilot is already measured. |
| 3 — Lower per-instruction cost | 2, 3 | Change proven-redundant checks and dispatch independently. Trusted branch and portable decode changes have evidence; broader check removal and computed goto do not. |
| 4 — Move work to the host | 4B–4C | Prefer general constant/copy/dead-code/liveness reductions before adding another native ABI. Reload and private-slot passes already provide initial evidence. |
| 5 — Alternative representations | 5, 5A–5B | Consider stack caching, fixed/mixed widths, or bounded pre-decoding/threading only if overhead remains material. Tail-call dispatch is last within this wave. |
| 6 — Advanced optional work | 6D–6E | Consider offline PGO and range proofs only when earlier measured work leaves a justified gap. |
| Closeout | 7 | Complete after the last accepted wave, even if optional experiments are skipped. Stop adding complexity if the agreed performance and resource targets are met. |

**Scope at closeout:** No further opcode, ABI, or dispatcher work is
scheduled. A new deployment claim would need representative recorded
inputs, including sampling startup/recovery and debounce, and a fresh
matched validation under the intended resource limits.

**Second-toolchain screen:** The
[Zephyr SDK Clang comparison](tests/zephyr/compiler_flags/clang-screen.md#measured-results)
ran the ordinary controller, heavy, and synthetic sampling workloads on
the same Cortex-M4 board. Lua remained faster in steady state on all
three. Clang improved verified controller and sampling latency versus
the GCC `-Os` baseline, but regressed heavy and increased flash. This is
quick-screen evidence on a second toolchain, not a second physical
target, p99, or field-trace coverage.

**Cross-architecture correctness:** The
[RV32 QEMU controller replay](samples/zephyr/controller/README.md#rv32-correctness-replay)
passed all 208 golden ticks across C, trusted embedded, independently
verified BVM, and Lua. Package and Lua bytecode artifacts matched the
Cortex-M builds. This confirms behavior on a second architecture in
emulation; it does not substitute for latency on a physical target.

## Phase 0 — Make the baseline reproducible

**Timing checkpoint (#0):** [Build and run the nRF52833 DK timing
probe](tests/zephyr/timing_probe/README.md) before collecting controller
latency. The probe passed on the attached board: 64 MHz DWT, 12–14 cycles
across 128 empty read pairs, and the expected synthetic wrap result.

**First checkpoint: one timed workload end to end.** Reuse the controller's
shared scenario and existing golden trace. Add an opt-in benchmark build for C,
trusted BVM and target-verified BVM; leave the existing footprint regression
unchanged. Use the same device shims, 26-tick sequence, policy order, state
initialization and output checks. Report the full pass as the primary unit;
capture per-tick samples if the timing overhead permits. Wrong results
invalidate the timing run.

**Checkpoint #1 evidence:** The initial [controller baseline](samples/zephyr/controller/README.md#measured-controller-baseline)
passed 45 physical-board boots and both traces per boot. Target-verified BVM
used 351,253 cycles on the first pass and 226,029 in steady state. These
whole-pass counts do not yet rank interpreter costs.

**Second checkpoint: isolate the costs.** Reuse the heavy host workload and
its ten-job, completion-tick, pause/resume and reset checks. Measure the
resumable adaptation, not the upstream recursive/table-building Lua script.
Report complete-job cycles and separate accumulation and reduction tick results;
report paused and completion ticks separately rather than mixing them with active
ticks. Start with microbenchmarks for empty entry, checked native arithmetic,
and taken branches with different skipped spans (plus untaken controls).
Add load/store or dispatch-specific cases only to answer a finding from those
tests. Use runtime-fed inputs, consume results, and keep the same harness for
comparison. A separate profiling build counts opcodes, native calls, taken
branches and scanned bytes by workload and mode; counts guide experiments but
do not establish how many cycles a component costs.

**Checkpoint #2 evidence so far:** The [heavy host profile](samples/host/heavy/README.md#profile-instruction-activity-on-a-host)
counted 84,563 dispatches and 15,622 native calls in each BVM mode. Trusted
embedded decoded 191,661 skipped instructions in branch scans; the verified
path decoded none. The [board cost probe](tests/zephyr/cost_probe/README.md)
confirmed a large trusted scan cost with long skipped spans. The separate
verified arithmetic probe measured the cost of the checked native path
relative to a `DROP` control, not the savings from a hypothetical opcode.

**Comparator checkpoint:** Add the matched Lua controller to the
`nrf52833dk/nrf52833` baseline using the same scenario, timing boundaries,
and golden traces. Do this before publishing the cross-runtime comparison.
Check in or reproducibly generate the missing matched C/Lua heavy harnesses
before making performance claims about those variants.
Pin Lua 5.5.0 and its module revision, use precompiled bytecode and document
libraries, allocator limits and whether GC activity is included. Use the same
logical work per tick, with native I/O and publication at the same boundaries.
For Lua and C, distinguish equivalent normal inputs/results from equivalent
checked arithmetic: do not compare unchecked arithmetic as if it had the
same overflow behavior. Report it separately if measured. Within-BVM
microbenchmarks can proceed independently and do not need a Lua equivalent;
only workload-level results need the Lua comparator.

**Comparator result:** In a fresh four-way run with 100 boots per mode,
Lua 5.5.0 measured 143,576 steady-state p99 cycles versus 198,593 for
trusted BVM and 226,029 for target-verified BVM. Lua used 74,624 B of
flash and 15,456 B of static RAM. See the
[controller matrix](samples/zephyr/controller/README.md#measured-controller-baseline)
for the exact module revision and heap configuration. The
[matched heavy run](samples/zephyr/heavy/README.md#measured-p99-results)
also used 100 boots per mode. Its steady p99 was 2,999,279 cycles in Lua,
6,805,719 in trusted BVM and 7,805,121 in verified BVM. That gap is larger
than on the controller. In the separate heavy host profile, checked `i32`
addition was the most frequent native binding (7,644 of 15,622 calls).
That supports prioritizing it for a single-op experiment, not assuming
that it explains the entire gap.

### Measurement contract

- **Screen before confirming.** Use the board collector's `--screen
  --variants REFERENCE CANDIDATE LUA` mode for three verified boots per
  selected image. Look at first-use and steady ranges, resource deltas,
  and correctness. Overlapping or noisy ranges are inconclusive; a
  screen is never p99 or acceptance evidence. Run the full matched p99
  confirmation only for candidates worth retaining or a release decision.
- **Host:** correctness, profiling and optional directional timing. **QEMU:**
  correctness and footprint. **Physical board:** cycles for adoption decisions.
  Record revision, board/CPU, clock and timing source, toolchain, Zephyr config,
  libc, optimization flags and LTO. Record interrupt policy, debug/trace state,
  counter resolution, read overhead and wrap handling. Keep the configuration
  fixed for each baseline/candidate pair.
- On `nrf52833dk/nrf52833`, start by checking Zephyr's timing API and the
  backend selected by the pinned build. Confirm on hardware that the
  counter advances, verify its frequency and read overhead, and handle wrap
  for the longest timed interval. Do not assume that a kernel timing tick
  is a CPU cycle.
- Separate **first use** (initialization/admission plus the first call) from
  **steady state** (already initialized/admitted). If reporting admission alone,
  time it directly and label it separately. Reinitialize state at the same
  boundaries for each trial. Keep logging, validation, state reset between
  trials and unrelated scheduling outside timed regions; include operations
  that are part of the workload itself.
- Use **p99** as the primary latency statistic. Report the nearest-rank p99
  only with at least 100 samples per workload, pass, and variant. Record
  sample and boot counts, observations of the minimum and maximum (not WCET),
  raw samples, and build manifests. Repeat paired runs to characterize
  board-to-board or run-to-run variation as applicable. Report speedup as
  baseline p99 / candidate p99 for the same operation and mode.
- Report whole-image flash/static RAM, VM-attributed flash where available,
  serialized package and code-section bytes, reserved verifier scratch,
  data and operand stack capacity/peak, observed C stack use, and per-entry
  fuel. Identify components already included in static RAM. No speed claims
  from opcode counts alone.

**Gate:** Save reproducible commands, raw outputs, matching golden results,
and a physical-board baseline for at least one decision workload. Rank measured
costs by mode; label hypotheses not isolated by an experiment. If board access
is unavailable, finish the host/QEMU harness and report the missing measurement
without picking a production optimization. Before benchmarking candidates,
agree on the primary mode/workload and acceptable latency, flash and RAM
tradeoffs.

### Phase 0B — Compiler and linker configurations

Keep `-Os` without LTO as the footprint reference. Measure GCC `-O2`
and, separately, LTO; add `-O3` or Clang only when useful and available.
Record actual compiler/linker commands, Kconfig, generated ARM code,
first-use and steady p99, flash, RAM and stack. Run equivalent Lua
builds and retain a fixed Lua reference as well as its measured
configuration results; never select flags that intentionally slow
the comparator. Do not use unsafe integer or floating-point relaxations.

**Gate:** Select a reproducible configuration from measured tradeoffs.
Run each flag experiment without changing the interpreter or package,
and retest a selection independently if combined with another change.

**Result:** The [matched flag matrix](tests/zephyr/compiler_flags/README.md)
tested 100 boots per mode on both development workloads. Against `-Os`
with the same local ISR table, LTO lowered verified p99 by 8.1% on heavy
and 26.2% on the controller, reduced flash in both, and increased observed
first-use stack. Recommend it as an opt-in on the measured GCC/board
configuration, not as a universal default. `-O2` increased flash and
benefited Lua more on both workloads. No flag choice meets the 2× goal.

**Combination screen:** [`-O2` + LTO](tests/zephyr/compiler_flags/README.md#combined--o2--lto-screen)
lowered observed BVM steady cycles versus `-Os` + LTO in both
development workloads, with about 7 KiB more flash in each. This is
three-boot evidence only. Keep `-Os` + LTO as the footprint recommendation
and confirm the combination at p99 only if a latency-oriented flash
budget warrants it.

## Phase 1 — Typed arithmetic, comparisons and early hybrid feasibility

Compare against the unchanged ISA v0 reference and a same-executor
control when available. Different phases are separate experiments.

### Phase 1A — Remove the native call from a hot scalar operation

Start with one or two measured hot `i32` operations in the heavy workload,
using a hand-authored, independently verified equivalent pair. For example,
`ADD_I32` would consume two `i32` cells, lhs below rhs, and produce one
`i32` or fault on overflow. Compare a one-byte stack opcode with the existing
`NATIVE` sequence, holding the rest of the entry and its effects constant.
Choose comparison or other arithmetic opcodes only if the workload warrants
them. The controller uses other relations and `u32` operations, so it is a
regression workload, not necessarily an acceleration workload for this probe.

The [private ADD fixture](tests/zephyr/add_probe/README.md) is based on
`afb4335`, including PR #6's scalar standard library and package v2 sleep
support. It measures one replacement in the heavy fixture, retains a v0
control on the same experimental executor, and keeps the private package
version separate from both production package modes.

**Result:** On the matched heavy workload, the private opcode reduced
steady-state p99 from 7,850,512 to 6,164,318 cycles (21.5%) against the
same experimental executor with native addition. Lua still measured
2,999,275 cycles. This supports the opcode as an experiment, not freezing
the encoding or replacing application-defined native bindings.

**Follow-on:** The separate private ADD+MUL profile cut another 10.7% off
steady heavy p99 versus ADD-only on the same executor. Compiler overflow
builtins saved 32 B of flash but did not improve p99; keep portable C as
the default. The [follow-on matrix](tests/zephyr/add_probe/README.md#multiplication-and-builtin-results)
includes Lua and is separate from the optional instruction-fusion work below.

- Specify the versioned encoding and admission matrix before editing. Package
  v1 explicitly fixes ISA v0 despite having an ISA field; a new negotiated
  version or an explicitly revised package/ISA pairing needs approval. Check
  old artifacts remain supported on the reference path, and unsupported pairs
  fail closed. Review native grant/import handling, fingerprints and fixed
  machine capacity; keep existing native IDs and declarations meaningful.
- Specify bit-level results, canonical Booleans, defined C arithmetic and fault
  mapping. Preserve zero published results and prior persistent stores and
  native effects on fault. Later division must truncate toward zero and fault
  for zero divisor or `INT32_MIN / -1`; later Boolean lowering must preserve
  source short-circuiting. Do not add conversions, division or floating point
  to the initial probe.
- Update assembler/disassembler, host resource analysis and independent C
  verification for any new encoding used by the probe. Test wrong stack types,
  underflow, CFG joins, arithmetic boundaries and unsupported versions. Test
  same observable results, faults and effects using the existing intrinsic
  path and independent expected cases. Define the new instruction's fuel
  charge and recompute the entry bound.
- Add opt-in Lizp selection only after the isolated result warrants it.
  Scalar operators currently resolve to declared wrappers. A name or
  signature alone does not prove that a wrapper is pure or semantically
  identical. Use an explicit compiler-owned semantics contract or reviewed
  opt-in; preserve custom bindings, evaluation order and legacy output.

### Phase 1B — Expand the ALU only where measured

Use typed inline primitives with defined C fallbacks and share numeric
semantics across stack, slot, and mixed handlers. Inspect GCC `-Os` and
`-O2` output before choosing builtins, macros, or forced inlining; do not
assume they are faster. The measured overflow builtins were a flash
tradeoff, not a latency win. Evaluate subtraction, comparison, signed
division, `u32`, Boolean operations, and conversions by workload need,
not as a required instruction list. Defer `f32` until its semantics and
target cost are specified.

Test sign boundaries, overflow/underflow, division by zero and
`INT32_MIN / -1`, conversions, short-circuit evaluation, and unchanged
destination on fault. Signed division truncates toward zero. Keep the
normal compiler/runtime path compatible until the experimental encoding,
fault mapping, and selection rules are reviewed.

### Phase 1C — Early hybrid feasibility (approval required)

Prototype a small hand-authored, independently verified pair on
existing `data[]` and `stack[]`. Compare typed stack operands, direct
slots, and a mixed form such as multiply from slots and push its result.
Use the same checked primitives, include preparation for native calls,
and compare cycles, flash, code bytes, and aggregate slot/stack RAM.
Do not add a separate register bank or change native ABI. Obtain approval
before this experiment and record adopt, defer, or reject before Phase 6
compiler work. Keep the stack-only reference regardless.

**Proposed first pair:** The [static inventory](tests/zephyr/add_probe/README.md#phase-1c-feasibility-scope)
found 20 `LOAD; LOAD; MUL_I32` sites in the optimized heavy package,
including 10 immediately followed by `STORE`. Compare that sequence
with one private `MUL_PUSH_I32 lhs_slot, rhs_slot`. It can feed either
a store or an existing native frame without an ABI change. Keep the
same three fuel units, checked overflow, and signed slot types. This is
one feasibility probe, not authorization to add a production opcode or
build a family of slot instructions.

**Phase 1C result:** The [approved screen](tests/zephyr/mul_push_probe/README.md)
showed non-overlapping cycle ranges in both the stored-product and native
consumer fixtures. Selecting only that mixed form in the unchanged heavy
workload reduced observed steady cycles about 6.4% relative to the
same-executor stack control, with unchanged fuel and native ABI. Lua was
still faster. Retain the private feasibility result; do not generalize the
instruction family or freeze an encoding from this screen.

**Confirmation:** The [four-image p99 run](tests/zephyr/mul_push_probe/README.md#confirmed-heavy-p99)
measured 6.40% lower steady p99 versus the same-executor control, but only
3.14% net versus the earlier pruned executor because the hybrid-capable
executor added overhead on unchanged stack code. Keep the experiment
private and defer expanding the slot ISA until it demonstrates broader
benefit. Do not use this as general Lua parity evidence.

## Phase 2 — Reuse proven structural checks

If taken-branch scans are material, target that one check. Establish that the
trusted entry point can only use the exact build-checked, immutable code slice
for the invocation lifetime. Do not infer this from a build flag alone if
the same executor also accepts raw test input. Keep raw checking and existing
verified invocation, fuel and native checks unchanged. Check raw rejection
of non-boundary targets, correct execution for generated trusted artifacts,
and unchanged admission and activation behavior within the supported scope.
Do not remove any other check without naming the exact proof, lifetime and
runtime assumptions that replace it.

**Selected candidate (#3):** Generated firmware-linked entries use the exact
immutable byte slice checked by the embedding build. The interpreter reuses
that proof for instruction boundaries only. It still checks branch range,
direction, and runtime conditions. Raw execution still scans, even in a
trusted build. The target-verified controller image is byte-identical.

**Gate:** Inventory each additional check before removing it. Name the
verifier proof and lifetime assumptions for bounds, entry inputs, aliases,
capacities and immutable code. Keep fuel, value faults, context, native
effects and busy checks. Exercise invalid admission and unchanged active
state on rejection. Raw execution always retains its defensive checks.

**Operand-width result:** The [matched screen](tests/zephyr/compiler_flags/width-proof.md)
reused only the independent verifier's width proof. Against unchanged
ISA v0 packages, the candidate increased observed steady cycles by 0.72%
on the controller and 5.12–5.79% on heavy, with 32 B more flash in each
build and unchanged static RAM. Keep the original width checks. The
experiment was removed; the truncated-operand activation test remains.

## Phase 3 — Simplify decode or dispatch without changing the ISA

If evidence points to decode/dispatch, inspect optimized ARM assembly first.
Try one change to the portable switch/operand decoding before considering
computed goto. Compare optimization levels and LTO independently of source
changes. Keep compiler extensions optional; require a repeatable board
advantage and acceptable flash before retaining a second dispatcher.

**Follow-on experiment:** GCC `-Os` already emits a Thumb `TBB` dispatch
table, but the old loop also looked up each executed instruction's width
before dispatch. Move operand checks into the handlers and use the existing
ISA width table with constant opcodes, so the compiler can fold the lookup.
Keep every operand check before the first operand read and preserve raw
branch-boundary scanning, unknown-opcode handling and fuel. The admission
decoder is unchanged. Test every truncated operand length with a backing
allocation that ends at the declared code span.

**Result:** Retain the portable decode change. With 100 boots per mode,
target-verified controller steady p99 decreased from 226,029 to 211,779
cycles (6.30%) and trusted embedded from 198,593 to 173,252 cycles
(12.76%). Trusted flash increased by 16 B; verified flash and both static
RAM totals were unchanged. C and Lua were byte-identical controls. The
[controller matrix](samples/zephyr/controller/README.md#measured-controller-baseline)
records the current numbers; no second dispatcher is needed.

**Pointer cursor follow-on:** The
[byte-identical decode screens](tests/zephyr/compiler_flags/pointer-decode.md)
kept the switch and safety checks, but tracked the current byte with a
pointer instead of an index. Heavy improved 5.51% at GCC `-Os` and 3.15%
at `-Os` + LTO; the GCC LTO controller used 0.27% more steady cycles.
Clang `-Os` improved all three screened workloads by 1.15–2.90%.
The [matched heavy confirmation](tests/zephyr/compiler_flags/pointer-decode.md#heavy-p99-confirmation)
measured 3.26% lower steady p99 with GCC `-Os` + LTO, with unchanged
static RAM and 16 B more flash. It still took 2.30× Lua's steady p99.
Keep the portable change. Only heavy has a matched decoder A/B at
p99. The [final matrix](tests/benchmarks/RESULTS.md#latency) compares
the retained decoder against Lua, not against the index decoder.

**Gate:** Keep only changes with the same defined observable behavior and a
repeatable benefit above measurement variation within agreed resource budgets.
Record unsupported cases and negative tests, including rejected admission
leaving active state unchanged when applicable. Stop or revise a candidate
that misses the gate.

## Phase 4 — Compiler-selected fusions, host passes, and native boundary

### Phase 4A — Superinstructions and compact immediates

Use measured sequences to select one representative candidate. For example,
`LOAD counter; PUSH i32 1; ADD_I32; STORE counter` could become a checked
`INC_I32 counter`, or a direct-slot `ADD_RRI_I32 counter, counter, 1`.
Compare these as alternatives for the same workload, not separate work streams.
Use existing `data[]` slots and keep the operand stack for expression values
and the unchanged native ABI. Consider a mixed form such as `MUL_PUSH_I32`
only if native argument preparation or short-lived values show material cost.
Compare code bytes, dispatch count and aggregate RAM including any temporary
slots. Stack caching, wider addressing families and a separate scratch-memory
project are deferred unless the data identifies a distinct need.

A fusion must not cross control-flow targets or observable side effects.
Specify operation order, aliased reads before writes, no destination update
on arithmetic fault, and exact fuel charging before testing. Compare fault
order, state and effects, not just successful outputs. If a fusion charges
less than the unfused sequence, evaluate it explicitly against the existing
fuel policy and machine ceilings rather than silently redefining the budget.
Keep a stack-only compiler mode for differential testing and require
maintainer approval before adding another ISA form. Consider compact
signed/unsigned immediates with full-width fallbacks; specify range,
extension, and endianness and measure fetch, code bytes, and decode cost.

**Selected fusion:** [`INC_I32_SLOT`](tests/zephyr/add_probe/README.md#one-fused-increment)
matches the same signed slot at both ends of the four-instruction
increment sequence. The heavy fixture has 21 static matches. An
independently verified private profile charges four fuel units to retain
the original invocation limit, and the interpreter leaves the slot
unchanged on overflow. The ADD+MUL control keeps those sequences unfused.

**Result:** The [matched board comparison](tests/zephyr/add_probe/README.md#fused-increment-results)
reduced steady target-verified heavy p99 from 5,522,805 to 5,041,158 cycles
(8.72%) on the same experimental executor. This saved 210 package bytes
and 861 B of reserved verifier scratch without changing the fuel claim.
Lua measured 2,999,274 cycles. Retain the experiment as evidence for one
fusion; a general production lowering or encoding still needs review.

### Phase 4B — Host-side optimization

**Ordinary compiler replay:** The
[discarded-reload experiment](tests/zephyr/add_probe/README.md#discarded-reloads-in-ordinary-lizp-output)
now uses the same rewrite in ordinary opt-in Lizp v1 builds, without any
private opcodes. The controller and heavy screens showed 4.96% and 8.63%
lower steady cycles respectively and smaller packages. The sampling
holdout package was unchanged. Retain the opt-in, not a default change
or a general Lua speed claim.

**Combination screen:** With GCC `-Os` + LTO held fixed, the
[same rewrite](tests/zephyr/compiler_flags/README.md#discarded-reload-trimming-with--os--lto)
lowered observed steady cycles by 5.86% on the controller and 7.71%
on heavy, with smaller flash and static RAM on both. Lua at matching
flags still took fewer cycles. A
[100-boot confirmation](tests/zephyr/compiler_flags/README.md#confirmed-trim--lto-p99)
measured verified steady p99 of 149,573 and 6,584,184 cycles on controller
and heavy, versus Lua's 134,075 and 2,773,517. This confirms the
cross-runtime comparison, not the isolated effect of trimming or the
holdout goal. Keep the combined opt-in footprint configuration.

**Reload experiment:** Remove `LOAD slot; DROP` immediately after `STORE
slot` when the assignment value is unused. Use the existing fused opcode
profile on both sides. Removing real work can lower the exact fuel claim;
keep the original fuel charge for each remaining `INC_I32_SLOT`. The
[measured comparison](tests/zephyr/add_probe/README.md#removing-discarded-assignment-reloads)
cut steady p99 by 8.2% without a new opcode. Use the remaining gap and the
measured load/store traffic to judge general compiler or execution changes
on the wider suite.

**Private-slot experiment:** The opt-in `--optimize-private-slots` pass
validates ordinary v1 IR before and after pruning unread compiler-private
slots. It preserves evaluation and faults of native calls, deletes pure
dead literal writes, and does not move persistent ordinals. The heavy
host workload and debounce correctness fixture passed; controller and
debounce packages were byte-identical with the flag. The
[matched board run](tests/zephyr/add_probe/README.md#private-slot-board-results)
cut heavy steady p99 6.7% against the trimmed control and saved 704 B
static RAM. Against the same-run ordinary verified control `S_BVM`
was 1.80×; `S_Lua` was 0.695×. Neither the early 2× milestone nor Lua
parity has been reached.

Extend constant folding/propagation, copy and dead-code elimination,
common subexpressions, liveness-based reuse, or strength reduction only
as separate focused passes. Do not delete potentially faulting expressions
or reassociate across checked overflow, division truncation, or floating
point. Native calls are effectful unless the full contract proves
otherwise. Preserve evaluation order and short-circuiting. Compare output,
faults, persistent state, effects, dispatches, package bytes, stack/data
capacity, and host compile time. A useful pass must generalize beyond the
fixture that motivated it.

### Phase 4C — Fast native boundary (conditional)

Measure a no-op wrapper, scalar wrappers, and multi-result wrappers to
separate native boundary cost from callback work. Only if it is material,
test generated typed adapters for selected signatures with no ABI casts
or FFI. Keep the generic frame ABI, argument/result types and counts,
permissions, context, isolation, fault mapping, and effects. Compare
flash/RAM and the maintenance cost of two paths. No faster native path
may bypass existing authorization or effect checks.

**Initial result:** The [board cost probe](tests/zephyr/cost_probe/README.md#native-frame-costs)
measured verified paired medians of 213.9 extra cycles for a no-op
native versus an empty entry and 237.8 for a scalar pass-through versus
`DROP`. The add-versus-pass-through delta was much smaller and changed
sign across builds. This makes boundary cost worth investigating, but
does not isolate individual checks or predict a workload speedup.
Multiple-result frames were not timed.

**Confirmed-build attribution:** The
[matched steady profile and board probes](tests/zephyr/cost_probe/README.md#heavy-steady-pass-attribution)
counted 55,260 instructions and 12,550 native calls across the exact
250-tick heavy replay. Under the same `-Os` + LTO configuration, the
verified two-input pass-through cost 261.9 additional cycles relative
to `DROP`; real checked add/multiply added 36.3/44.9 relative to their
pass-through controls. This ranks the scalar boundary ahead of
arithmetic inside those wrappers for the next focused experiment.
It does not isolate a workload-level cycle share or authorize a new ABI.

**Scalar frame-access candidate:** The
[heavy wrapper experiment](tests/zephyr/cost_probe/README.md#follow-up-inline-frame-access-in-the-heavy-scalar-wrappers)
inlines the same checked pop/push operations in five fixture-owned
scalar wrappers and leaves the public ABI and interpreter checks
unchanged. Plain inline was byte-identical to the confirmed control.
Forced inline removed the out-of-line accessor calls on GCC `-Os`
+ LTO, costing 16 B of flash and no static RAM. The matched heavy board
screen showed 6.33% fewer steady cycles, with every golden trace
unchanged. The candidate still took 2.15× Lua's cycles. Keep it private
until there is evidence outside the fixture; this is not p99.

**Shared scalar follow-on:** The [shared `std` probe](tests/zephyr/cost_probe/README.md#shared-std-wrapper-trial)
removed the same frame calls in the ordinary arithmetic wrappers.
On GCC `-Os` + LTO, checked add and multiply improved by about 28
cycles per operation relative to their same-signature pass-through
controls. The verified probe added 48 B of flash, with unchanged
static RAM. The unchanged debounce policy passed its five host
replays with both settings. Keep the opt-in private until an ordinary
`std` workload shows an end-to-end benefit against matched Lua.

**Shared scalar closeout:** The
[matched debounce board screen](tests/benchmarks/debounce/README.md#result-leave-frame-inlining-off-by-default)
saved just 0.52% of steady cycles with the inline `std` build, while
first use cost 1.07% more cycles and flash grew by 272 B. Static RAM and
observed BVM stack were unchanged. All outputs matched; Lua still used
fewer cycles. Leave frame inlining off by default and close this
inline experiment without a longer p99 run. The final cross-runtime
comparison uses the ordinary, non-inlined `std` build.

**Matched workload screen:** The [sampling startup/recovery holdout](tests/benchmarks/sampling/README.md#three-boot-screen)
confirmed seven identical device calls per replay in C, verified BVM
and Lua, plus four scalar equality calls in BVM. Verified BVM used
9,403 steady cycles versus Lua's 8,149, with lower first-use cycles.
The [synthetic p99 confirmation](tests/benchmarks/sampling/README.md#confirmed-synthetic-p99)
reproduced those cycle counts over 100 boots per image, with all 600
passes checked. This is not field evidence. Do not infer the effect of
a faster boundary from the microprobe alone.

**Descriptor-forwarding screen:** Passing the admitted binding fields
directly to the same frame helper instead of copying the verified
descriptor kept all runtime checks. The
[board screen](tests/zephyr/cost_probe/README.md#native-descriptor-forwarding-screen)
showed 4.2% higher steady cycles on sampling and no useful change on
heavy, with unchanged flash and static RAM. Keep the original helper.
This does not rule out a different calling convention, but does not
support adding one.

**Depth writeback screen:** Giving the native call its own addressable
depth [removed interpreter depth spills](tests/zephyr/cost_probe/README.md#native-depth-writeback)
in the GCC `-Os` build. It improved some controller and heavy
configurations by 1.7–2.7%, but regressed heavy with LTO by 2.8% and
sampling without LTO by 3.3%. Keep the original call path. Spill
reduction alone is not sufficient evidence for a larger stack cache.

## Phase 5 — Optional execution representations

### Phase 5 — Stack caching

Inspect the optimized assembly first. If it shows avoidable stack
memory traffic, test keeping one or two top cells in local variables.
Specify synchronization at control-flow joins, native calls, entry,
halt, fault, and externally observable stack access. Require measured
improvement including register pressure, spills, flash, and native stack.

### Phase 5A — Fixed or mixed widths

Compare interoperable variable-width little-endian bytecode with
experimental fixed 32-bit and mixed 16/32-bit encodings, holding
operations and workloads constant. Measure fetched bytes, code size,
alignment, branch offsets, operand widths, and decode cost. Specify
large-operand extensions and use defined C loads; no native endianness
or unaligned casts on wire bytes. Do not migrate encoding unless the
benefit pays for versioning, tooling and verification.

### Phase 5B — Pre-decoding and threading

If dispatch still dominates, compare bounded decoded records prepared
after independent admission with a compiler-generated immutable
representation that is itself independently checked. Report admission
cost, steady p99, persistent RAM and scratch separately. Handler
addresses are allowed only as trusted local implementation details,
never in bytecode or a serialized package. A portable loop remains the
reference; tail-call dispatch needs a bounded-stack guarantee from the
toolchain, not optional optimization. Invalidate prepared records on
replacement and preserve fuel, activation atomicity, and active state
on capacity failure. No executable RAM, generated machine code or heap.

## Phase 6 — Extend the hybrid only if Phase 1C warrants it

### Phases 6A–6C — Addressing, encoding, and lowering

Candidate forms, not a full Cartesian product: stack `ADD_I32`, direct
`ADD_RRR_I32 dst,lhs,rhs`, immediate `ADD_RRI_I32 dst,lhs,imm`, mixed
`ADD_SR_I32 rhs`, pushed `MUL_PUSH_I32 lhs,rhs`, and stored
`ADD_POP_I32 dst`. Reuse bounded, typed data slots and retain the operand
stack for native calls and multiple results. Keep an explicit stack-only
reference. Define operand order, including noncommutative cases, alias
reads-before-writes, initialization, and store-on-success behavior.
Compare selected one-byte opcodes with a structured operation/type/mode
header, explicit `u8`/`u16` slot widths and full-width immediates; version
each incompatible layout.

For `result = a*b + c*d`, a stack sequence uses two load pairs, two
multiplies, add and store. A direct-slot sequence can use two temporary
slots and three operations; a mixed sequence can push both products then
pop the sum into `result`. With one-byte opcodes and uniform slot
indices, illustrative `u8`/`u16` sizes are 13/18, 12/21, and 8/13 bytes
respectively, before `HALT`. These are encoding counts, not predicted
latency. A native call may instead consume the pushed result normally.

Introduce three-address values or an IR extension only if it simplifies
selection. Use liveness and measured costs to select slots, stack and
immediates; do not overwrite persistent destinations before computing
a result. The independent verifier must validate slots, initialization,
aliasing where required, stack/CFG joins, targets, permissions, fuel,
and fixed-machine replacement capacity. Test malformed widths and modes,
aliased operands, overflow before writes, and native calls with multiple
results. Compare against Phase 4A before keeping overlapping formats.
Require maintainer approval and record adopt, defer, or reject.

### Phase 6D — Offline profiling and PGO (optional)

Use offline opcode, branch, address-mode and native-signature profiles
to select candidates. If the toolchain supports GCC PGO, fix a training
set before tuning, keep separate holdouts, and measure the resulting
uninstrumented executable. Report configuration and training cost.
Do not change bytecode semantics or adaptively rewrite programs at runtime.

### Phase 6E — Static range proofs (optional)

Only if checks still dominate, test conservative typed IR/CFG intervals
for overflow, division, shifts, or bounds. Treat unknown native values,
joins, and persistent state across invocations conservatively. Checked
operations remain default; unchecked forms require an independent
admission proof, or an explicitly trusted immutable build contract,
never a compiler assertion from an untrusted package. Test adversarial
ranges, fault order, and replacement; require bounded proof resources and
measurable benefit before retaining this path.

## Phase 7 — Consolidate, validate and release

**Checkpoint #4 evidence:** 100 boots per measured image on the same board,
800 checked passes in all. Trusted controller steady p99 decreased from
209,554 to 198,593 cycles (5.23%) with unchanged board flash and static RAM.
C and target-verified firmware were byte-identical to their baselines.
A subsequent matched run added Lua to the controller matrix without
changing the C or BVM images or their p99 values.

**Closed as research, not a release.** The [final comparison](tests/benchmarks/RESULTS.md)
records first-use and steady latency, firmware footprint, worker-stack
watermarks, controls, commands, and validation. The separate
[copy-and-patch study](tests/benchmarks/RESULTS.md#copy-and-patch-jit)
saved 8.26% of controller steady cycles against its own cache-disabled
interpreter, but added 106,351 startup cycles and 3,240 B of flash.
The modeled break-even is five 26-tick passes. The study did not
establish a win over the optimized interpreter or Lua.

- Retain the trusted-only branch-scan improvement and the checked portable
  pointer decoder. Raw branch scans and independent target admission stay.
- Leave reload trimming and GCC `-Os` + LTO opt-in. Do not enable wrapper
  inlining by default. Keep private scalar and hybrid encodings out of
  production; no new ISA, native ABI or JIT integration is recommended.
- Defer optional execution representations, wider hybrid work, PGO,
  unchecked operations and verifier-scratch reuse. These were not release
  requirements. Neither this closeout nor any measured ratio authorizes
  a merge, release, or deployment.

## Executing the plan

Before each approved experiment, record the starting revision,
hypothesis, impacted contracts, tests, and resource tradeoff. Keep ISA,
compiler, and unrelated changes independently reviewable; only commit
or land work when authorized by the repository workflow. Add independent
negative and differential tests for execution and admission changes.
At the gate, record the exact commands and artifact revisions, measured
results, limitations, rejected alternatives, and next recommendation.
