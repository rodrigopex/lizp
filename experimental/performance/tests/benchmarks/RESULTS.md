# BVM performance research closeout

**Keep the portable, independently verified interpreter.** The reason to
choose it over Lua in these builds is a smaller, explicitly provisioned
firmware image, not a general speed advantage. The target was at most
half Lua's steady p99 **in each workload**. None reached it.

| Four-workload comparison | Verified BVM | Lua 5.5.0 | BVM vs. Lua |
|---|---:|---:|---:|
| Mean firmware flash | 26,457 B | 68,894 B | **61.6% less** |
| Mean static RAM | 9,856 B | 17,024 B | **42.1% less** |
| Relative first-use time | 1.60× | 1.00× | 60.2% longer |
| Relative steady time | 1.45× | 1.00× | **45.4% longer** |

Relative times give each workload equal weight using the geometric mean
of its BVM/Lua time ratio. **Sampling was the exception:** BVM took
3.5% less steady time. Lua led on the controller, heavy and debounce.
The [JIT comparison](#copy-and-patch-jit) used different builds and
is not part of these averages.

## Matched board comparison

Each row compares the same work on one `nrf52833dk/nrf52833` at 64 MHz,
with Zephyr 4.5.0, SDK 1.0.1, GCC 14.3.0, Picolibc, `-Os` + LTO, local
ISR tables and the Nordic instruction cache enabled. This is the selected
small-image configuration, not the fastest build of every workload or a
change to the defaults. BVM uses the pointer decoder and ordinary ISA v0
packages, with discarded reloads trimmed on controller and heavy. Standard
frame access is used. Lua 5.5.0 runs precompiled bytecode without opening
the standard libraries.

| Workload | One timed pass | Role |
|---|---|---|
| [Controller](../../samples/zephyr/controller/README.md#physical-board-latency-on-nrf52833dknrf52833) | 26 ticks, three policies, simulated devices and output capture | Development |
| [Heavy](../../samples/zephyr/heavy/README.md#measurement) | Ten resumable jobs, 250 active ticks, exact publication ticks and checksums | Development |
| [Sampling](sampling/README.md) | Rejected startup, retry, low power and normal; seven device calls | Synthetic holdout |
| [Debounce](debounce/README.md#board-screen-shared-std-frame-inlining) | Five fixed replays totaling 244 input/return pairs | Synthetic holdout |

First use includes admission or Lua initialization and the first full
pass, not boot time or admission alone. Steady timing excludes setup,
teardown, UART and golden checks. Debounce sums five intervals with
fresh policy state per trace; only the first interval on a fresh boot
includes initialization. The stack watermark can include untimed setup.
The fixtures match outputs and effects for bounded inputs; checked
Lizp arithmetic and Lua arithmetic need not agree on overflow.

### Memory

| Workload | BVM flash | Lua flash | BVM static RAM | Lua static RAM | BVM scratch | Lua heap |
|---|---:|---:|---:|---:|---:|---:|
| Controller | 25,944 | 69,932 | 8,576 | 15,456 | 1,208 | 6,144 |
| Heavy | 27,296 | 69,884 | 15,424 | 17,440 | 8,144 | 8,192 |
| Sampling | 24,444 | 69,532 | 7,680 | 17,632 | 286 | 8,192 |
| Debounce | 28,144 | 66,228 | 7,744 | 17,568 | 404 | 8,192 |
| **Mean bytes per image** | **26,457** | **68,894** | **9,856** | **17,024** | | |

The arithmetic mean of the four whole-image linker totals gives **42,437 B
less flash (61.6%)** and **7,168 B less static RAM (42.1%)** for BVM,
relative to Lua's means. These are four separate firmware images, not four
policies linked into one application. The totals include Zephyr, the harness,
the reserved 2,048 B worker stack, and the listed scratch or heap. **Do not
add those columns again.** They are provisions, not measured minimums. In
particular the RAM saving on heavy is just 2,016 B: the verifier reserves
almost as much scratch as Lua's entire configured heap.

| BVM provisioning | Package / code bytes | Operand stack / data cells | Fuel bounds in entry order |
|---|---:|---:|---|
| Controller: climate | 418 / 240 | 2 / 5 | 41, 3, 3 |
| Controller: fault | 135 / 43 | 1 / 1 | 10 |
| Controller: report | 173 / 66 | 2 / 2 | 17 |
| Heavy | 2,491 / 2,130 | 3 / 38 | 311, 3, 3, 17 |
| Sampling | 344 / 172 | 2 / 6 | 20, 20, 3, 3 |
| Debounce | 202 / 102 | 2 / 3 | 26 |

These are compiler resource claims, not additional allocations. Code is
part of the package. Each stack or data cell is 4 B. The interpreter and
verifier use statically provisioned storage, not a heap. Lua's private
heaps are separate from Zephyr's system heap, which was configured to
zero in all eight images.

### Latency

Each pair used **100 boots per image** in four rotating
rounds of 25, with one first-use and one steady pass per boot. All
**1,600 passes in 800 boots** matched the golden outputs. Controller,
sampling and debounce were collected at closeout. Heavy uses the
pointer-decoder and Lua rows from the confirmed heavy run, excluding
the extra index-decoder control. All counts and firmware hashes were
rechecked against the saved logs and manifests.

| Pass | BVM steady mean | Lua steady mean | BVM / Lua time | `S_Lua` at steady p99 |
|---|---:|---:|---:|---:|
| Controller | 2.343 ms | 2.095 ms | 1.119× | 0.894× |
| Heavy | 99.526 ms | 43.327 ms | 2.297× | 0.435× |
| Sampling | 0.108 ms | 0.112 ms | 0.965× | 1.036× |
| Debounce | 5.686 ms | 3.155 ms | 1.802× | 0.555× |

For each workload, divide BVM's mean steady cycles across boots by Lua's
mean for that same pass. The suite ratio is the geometric mean of those
four ratios, giving each workload equal weight. A ratio above 1 means BVM
took longer. Pooling raw milliseconds would give heavy most of the weight
without any deployment frequencies to justify that. Use the same method
for first use. For the tail decision use nearest-rank p99 (99th of 100
sorted observations), not the mean. The plan's `S_Lua` is **Lua p99 /
BVM p99**, so **higher** is better there; the goal is at least 2.0×.

| Workload | Runtime | First-use p99 cycles | Steady p99 cycles | Peak worker stack, first / steady |
|---|---|---:|---:|---:|
| Controller | Verified BVM | 275,223 | 149,978 | 724 / 256 B |
| Controller | Lua | 202,981 | 134,075 | 720 / 604 B |
| Heavy | Verified BVM | 6,766,198 | 6,369,744 | 724 / 296 B |
| Heavy | Lua | 2,846,310 | 2,773,505 | 760 / 744 B |
| Sampling | Verified BVM | 62,521 | 6,908 | 572 / 460 B |
| Sampling | Lua | 70,701 | 7,157 | 720 / 700 B |
| Debounce | Verified BVM | 570,370 | 363,876 | 724 / 724 B |
| Debounce | Lua | 247,133 | 201,907 | 752 / 744 B |

Controller, sampling and debounce reproduced the same count on every
boot of each image for each phase. Heavy's first / steady mean cycles
were 6,765,062.10 / 6,369,683.08 for BVM and 2,845,561.41 / 2,772,955.71
for Lua. The observed heavy first / steady ranges were 6,764,523–6,766,232
/ 6,369,651–6,369,745 for BVM and 2,845,458–2,848,986 / 2,772,832–2,776,333
for Lua. Divide cycles by 64,000 for ms. Observations are not worst-case
time or stack bounds.

## Historical four-way controls

The [original GCC flag sweep](../zephyr/compiler_flags/README.md#heavy-workload-results)
has matched C, trusted embedded, verified and Lua images for both development
workloads. The two rightmost columns are arithmetic mean bytes per image
across just these two workloads. These earlier **non-LTO** controls use
untrimmed packages and the index decoder. They are not pooled with the
four-workload comparison. The four selected modes in each sweep had
100 boots each (`build/{controller,heavy}-flags-p99/`).

| Mode | Controller steady p99 cycles | Heavy steady p99 cycles | Mean flash | Mean static RAM |
|---|---:|---:|---:|---:|
| C | 6,686 | 74,369 | 22,164 | 7,072 |
| Trusted embedded BVM | 173,252 | 6,805,679 | 24,790 | 7,200 |
| Target-verified BVM | 215,161 | 7,783,572 | 30,796 | 12,800 |
| Lua 5.5.0 | 143,576 | 2,999,275 | 74,542 | 16,448 |

C was fastest. Trusted embedding omits target verification and trusts
the firmware build; it is not a drop-in latency or memory result for the
verified deployment contract.

Against the earlier ordinary `-Os` verified reference, the final
configuration used **30.3% fewer** steady p99 cycles on controller
(`S_BVM = 1.43×`) and **18.2% fewer** on heavy (`1.22×`). These are
historical whole-configuration comparisons, not an isolated effect of
LTO, the decoder, or the compiler. Against the previous [trimmed LTO
index builds](../zephyr/compiler_flags/README.md#confirmed-trim--lto-p99),
the controller changed by **+0.27%** (149,573 → 149,978; separate runs)
and heavy by **−3.26%** (6,584,155 → 6,369,744; same-run index control).
Neither the 2× heavy milestone nor the 2× Lua goal was reached.

## Copy-and-patch JIT

**Keep it an opt-in research prototype.** The
[separate JIT study](delta://thread/ksQQr9uYFWZ5QROcoO0vEaUQSJLOAGTjY5IBxBAYBxVFZNZNVJ81ozhe_-ms)
ran a different controller pair: user-mode execution, instruction cache
disabled, GCC `-Os` **without** LTO, and the untrimmed controller packages.
It tested generated blocks plus interpreter fallback against its own
interpreter. There is **no matched JIT vs. Lua or C timing**. Do not apply
its percentage to the optimized interpreter or include it in the average.

| DK controller, timing images | Matched interpreter | Mixed execution |
|---|---:|---:|
| Flash | 58,868 B | 62,108 B |
| Static RAM | 29,760 B | 29,760 B |
| Preparation + user-mode handoff | 209,006 cycles | 315,357 cycles |
| First 26-tick pass, excluding preparation | 280,229 cycles | 257,094 cycles |
| Steady 26-tick pass | 280,235 cycles | 257,094 cycles |
| Peak observed startup / user stack | 780 / 440 B | 868 / 448 B |

Cycle counts are **three-boot medians**, not p99. The mixed image saved 23,141
steady cycles per pass (**8.26%**, about 0.362 ms) but added 3,240 B of
flash and 106,351 startup cycles. Both images reserve the same protected
storage, including an 8 KiB executable arena and 4 KiB map. Equal RAM
does **not** mean the JIT needs no RAM. Only 234 bytes of generated code
were used by the 11 controller blocks. The timing images omit the separate
correctness build's block-call counter.

Including startup, mixed execution costs **83,216 extra cycles after one
pass**. At those medians, four more passes save 92,564 cycles, leaving a
9,348-cycle advantage after **five passes (130 ticks)**. This is a model,
not a measured five-pass run or a known deployment cadence. The board
demonstrated startup-only publication with write/execute protection in
the tested user domain, not live replacement or cache-enabled operation.

On QEMU `mps2/an385`, the private typed heavy fixture fell from 3,032,990
to 1,927,280 **guest instructions** (1.5737×), and the controller used
12.58% fewer guest instructions. These are not elapsed-time speedups.
The physical heavy images were **build-only**: 74,120 B interpreter and
77,664 B mixed, both above the study's provisional 72 KiB flash budget;
both reserved 46,144 B of RAM. The hardware, budget and independent
review gates for deployment were not cleared.

Source: JIT thread's `experimental/jit/native/README.md`, “Matched DK
controller cycle screen”, `cycles.csv`, linker logs, and six timing UART
captures. The timing records and golden traces were cross-checked here.
No JIT code was imported.

## What to keep

- **Interpreter:** retain the trusted branch-scan change and checked
  portable pointer decoder. In the [same-run heavy A/B](../zephyr/compiler_flags/pointer-decode.md#heavy-p99-confirmation),
  steady p99 fell 3.26% for 16 B more flash. The controller with LTO did
  not show the same gain.
- **Build options:** keep [reload trimming](../zephyr/add_probe/README.md#discarded-reloads-in-ordinary-lizp-output)
  and `-Os` + LTO opt-in. Clang's [second-toolchain screen](../zephyr/compiler_flags/clang-screen.md#measured-results)
  did not reverse the overall latency result. The [RV32 replay](../../samples/zephyr/controller/README.md#rv32-correctness-replay)
  confirms correctness in emulation, not physical timing.
- **Private experiments:** do not promote a new ISA or ABI. The
  [hybrid heavy fixture](../zephyr/mul_push_probe/README.md#confirmed-heavy-p99)
  reached 65.39 ms p99 versus its own 46.86 ms Lua control. Its 6.40%
  same-executor benefit was only 3.14% net once the handler cost was
  included. The [inline wrapper screen](debounce/README.md#result-leave-frame-inlining-off-by-default)
  saved just 0.52% on debounce for 272 B of extra flash; keep it off.

This closes the research round, not a production release. No general
speed claim follows from synthetic traces, or from a single physical
board. Reopen only for a concrete deployment with recorded inputs,
activation lifetime, memory and latency budgets, and matched controls.

## Reproduction and checks

Source: performance worktree based on `afb4335` plus the uncommitted
changes recorded in the [performance plan](../../BVM_PERFORMANCE_PLAN.md).
Use the [pinned board dependencies and DWT setup](../zephyr/timing_probe/README.md)
and [Lua module and submodule](../../samples/zephyr/controller/README.md#physical-board-latency-on-nrf52833dknrf52833).
The 64 MHz counter was read with normal interrupts and no overhead
subtraction. The earlier probe observed 12–14 cycles per empty read pair.

Follow the workload links above for the individual `west build` commands.
For all timed images append `local-isr.conf;lto.conf` from
[`tests/zephyr/compiler_flags`](../zephyr/compiler_flags/README.md) to
the workload's overlays, and set `-DCMAKE_EXPORT_COMPILE_COMMANDS=ON`.
Use `-DBVM_TRIM_DISCARDED_RELOADS=ON` for the two development workloads'
BVM builds, including their package-identity controls. Do not enable
private opcodes or frame inlining in the timed comparison. Build sampling's
`c/`, `verified/` and `lua/` siblings and debounce's `verified/`,
`verified-inline/` and `lua/` siblings as documented; the collector checks
the siblings but times only the selected variants.

With exclusive access to the DK, these are the collector invocations for
the new confirmations. They replace the board firmware. `workspace` is
the west workspace; `port` and `dev_id` identify the same physical unit.
Use fresh output directories on repeat runs.

```sh
collect() {
  python3 -B tests/zephyr/controller/timing.py "$@" \
    --workspace "$workspace" --port "$port" --dev-id "$dev_id" \
    --with-lua --rounds 4 --boots-per-round 25
}
out=build/perf-closeout
collect build/discard-setf/controller "$out/controller-p99" --workload controller \
  --flag-pair os-lto build/pointer-decode/controller-lto/os-lto/verified \
                     build/controller-flags/os-lto/lua \
  --variants verified-os-lto lua-os-lto
collect "$out/sampling" "$out/sampling-p99" --workload sampling --variants verified lua
collect build/debounce-board "$out/debounce-p99" --workload debounce --variants verified lua
```

The heavy pair was already confirmed. Use `verified-pointer` and
`lua-index` from `build/pointer-decode/heavy-p99/`; the `lua-index`
label identifies the same Lua image used for both cursor comparisons.
To reproduce that pair without rebuilding the historical index control:

```sh
collect build/discard-setf/heavy "$out/heavy-p99" --workload heavy \
  --flag-pair pointer build/pointer-decode/heavy-lto/os-lto/verified \
                      build/heavy-flags/os-lto/lua \
  --variants verified-pointer lua-pointer
```

The local `build/` captures include `manifest.json` with full firmware
hashes, `results.json` with per-boot samples, and per-boot serial logs.
Image identifiers below are SHA-256 prefixes for the actual `.hex`
files, not source revisions.

| Workload | Verified BVM | Lua |
|---|---|---|
| Controller | `edb6ac3b1f94` | `e4b5d8cfd32f` |
| Heavy | `d13e47b1074a` | `f3b9fca42673` |
| Sampling | `1c774d127854` | `71b0cecc109c` |
| Debounce | `18f418f66afa` | `c9720fc385b1` |

Host and emulator checks at closeout, all passed:

```sh
# Release builds with BVM_ADD_EXPERIMENT_TESTS=ON; san also sets BVM_SANITIZERS=ON.
for d in build/perf-host-release build/perf-host-san; do
  cmake --build "$d" -j 8
  ctest --test-dir "$d" --output-on-failure -j 8   # 42/42 each
done
python3 -B -m unittest discover -q -s frontends/lizp/tests    # 158
python3 -B -m unittest discover -s tests/zephyr/controller    # 11
python3 -B tests/zephyr/cost_probe/test_collect.py             # 4
python3 -B tests/zephyr/mul_push_probe/test_screen.py          # 2
sh samples/host/heavy/run.sh
sh tests/benchmarks/debounce/run.sh
PYENV_VERSION=zephyr sh tests/zephyr/controller/benchmark.sh
PYENV_VERSION=zephyr BVM_CONTROLLER_QEMU_BOARD=qemu_riscv32 \
  BVM_CONTROLLER_QEMU_LUA_MODULE=build/timing-probe-deps/lua_zephyr \
  sh tests/zephyr/controller/benchmark.sh
```

The QEMU checks used the pinned `ws` workspace, `CCACHE_DISABLE=1`,
`USER_CACHE_DIR="$PWD/build/controller-qemu-cache"` and SDK 1.0.1.
The Cortex-M3 and RV32 runs matched the same golden controller traces
and used identical ordinary controller packages. No emulator time,
microbenchmark, or build-only result enters the board averages.
