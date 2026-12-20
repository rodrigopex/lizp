# Private checked `ADD_I32` experiment

This is a measurement fixture, not a deployment format or a production
Lizp lowering option. It uses private package/ISA bytes `(128, 128)`,
distinct from package v1 / ISA v0 `(1, 0)` and the bounded-sleep package
v2 / ISA v0 `(2, 0)` introduced by PR #6. The private pair uses the v1
record layout and interface descriptor rules. The default runtime,
trusted embedded executor, fixed-machine admission and raw test executor
do not accept the private opcode. The normal assembler and Lizp output
remain v0.

| Opcode | Encoding | Inputs | Output | Fuel |
|---|---|---|---|---:|
| `ADD_I32` | `0x08`, no operand bytes | Two `i32` cells, lhs below rhs | One `i32` | 1 |

The target verifier independently checks stack shape, branch boundaries,
and resource claims. The interpreter accepts the opcode only on an
admitted private package. It uses unsigned cell arithmetic and checks the
two's-complement sign bits for overflow before replacing either operand.
For experimental differential tests, overflow returns the same
`BVM_ERR_NATIVE_FAULT` as the heavy fixture's checked binding. Invocation
cleanup and previously completed stores do not change. This is not a
proposal to freeze the opcode number or a permanent arithmetic fault ABI.

The heavy-only emitter explicitly matches the fixture's known native
descriptor and `heavy_add` binding, replaces its `NATIVE` instructions,
then re-emits lengths, branch targets, imports, and resource claims.
It does not substitute a binding by name in general Lizp builds; the new
`std` library still uses native wrappers. Sleep-budget behavior is
unchanged and cannot be combined with this experiment.

## Validation and board measurement

Configure the host test build with `-DBVM_ADD_EXPERIMENT_TESTS=ON` and run
CTest. The two focused tests build against the default and experimental
executors. They exercise signed boundaries, both overflow signs, state
and result behavior on fault, underflow, type mismatch, raw/v0 opcode
rejection and a mixed version pair.

Use the [heavy build and board setup](../../../samples/zephyr/heavy/README.md)
to build C, trusted and verified BVM, and Lua. From the same west workspace,
add a v0 control on the experimental executor and the private package:

```sh
west build -b nrf52833dk/nrf52833 -d "$bvm_root/build/heavy-add-native" "$app" -- \
  -DHEAVY_ADD_EXPERIMENT=ON
west build -b nrf52833dk/nrf52833 -d "$bvm_root/build/heavy-add-op" "$app" -- \
  -DHEAVY_ADD_EXPERIMENT=ON -DHEAVY_ADD_OPCODE=ON
python3 -B "$bvm_root/tests/zephyr/controller/timing.py" \
  "$build" "$bvm_root/build/heavy-add-p99" --workspace "$PWD" \
  --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL --workload heavy --with-lua \
  --verified-add-native-build "$bvm_root/build/heavy-add-native" \
  --verified-add-op-build "$bvm_root/build/heavy-add-op" \
  --rounds 6 --boots-per-round 17
```

The three verified variants separate the effect of building the experimental
executor from the effect of selecting `ADD_I32` in the fixture. Compare
against Lua as a workload reference, not as an exact overflow oracle.
The opcode delta includes its smaller package and removal of one native
binding; it is not a standalone instruction-cycle measurement.

## Results on rebased `main`

The worktree was rebased onto `afb4335` (the PR #6 tree). On the nRF52833 DK,
six rounds of 17 boots per variant passed all **1,224 golden-checked
passes**. This table uses that run, not the earlier pre-rebase heavy matrix.
Configuration: DWT at 64 MHz, Zephyr v4.5.0, SDK 1.0.1, Picolibc, `-Os`,
no LTO, and the same Lua 5.5.0 module checkout.

| Mode | First-pass p99 cycles | Steady p99 cycles | Flash | Static RAM |
|---|---:|---:|---:|---:|
| C | 74,881 | 74,369 | 22,268 B | 7,040 B |
| Trusted embedded BVM | 6,805,704 | 6,805,699 | 25,728 B | 7,232 B |
| Target-verified BVM, normal executor | 8,191,519 | 7,783,929 | 31,572 B | 16,960 B |
| Target-verified BVM, experimental executor + v0 native add | 8,341,075 | 7,850,512 | 31,780 B | 16,960 B |
| Target-verified BVM, experimental executor + `ADD_I32` | 6,608,129 | 6,164,318 | 31,528 B | 16,640 B |
| Lua 5.5.0 | 3,076,817 | 2,999,275 | 74,460 B | 17,440 B |

The opcode reduced steady-state p99 by **21.5%** against the same
executor using native addition (**20.8%** versus the normal verified
build). It removed one native import and 150 code bytes. The serialized
package shrank from 2,811 B to 2,651 B and reserved verifier scratch from
9,684 B to 9,384 B. Stack cell and fuel requirements did not change.
The verified max observed policy stack was 660 B first-use and 424 B
steady across the three verified variants. Lua's steady p99 remained
about half the opcode result on this workload.

The host Release and ASan/UBSan CTest suites passed 40/40 each on the
rebased worktree, including PR #6's standard-library and sleep tests.
The stock msleep QEMU image built without changing its fail-closed
qualification. The controller QEMU regression passed. The final opt-in
firmware rebuilt byte-for-byte identical to the measured images.

## Checked multiplication and compiler builtins

The follow-on private pair `(129, 129)` adds `MUL_I32` (`0x09`) to the
ADD profile. It has the same `i32, i32 -> i32` stack effect and one-unit
fuel charge. The original private pair `(128, 128)` is still ADD-only
and rejects `MUL_I32`. Normal production formats still reject both
experiments. In the portable implementation, the product of two i32
values fits in `int64_t`; a range check precedes publication to the
operand stack. Overflow, including `INT32_MIN * -1`, uses the same fault
and cleanup rule as ADD. The benchmark replaces only its reviewed
`heavy_mul` binding in addition to `heavy_add`.

GCC 14.3.0 `-Os` on Cortex-M4 generated shorter checks in isolated
wrappers with `__builtin_add_overflow` and `__builtin_mul_overflow`.
The add builtin used the `ADDS` overflow flag directly instead of
checking signs with XORs. Both multiply forms used `SMULL`; the builtin
checked the high word against the sign extension of the low word.
The compiler eliminated cell-to-signed conversions in the test.
This is code-generation evidence, not a substitute for board p99.

`HEAVY_SCALAR_BUILTINS=ON` opts into both builtins on the experimental
executor. Without it the implementation remains standard C. Where the
compiler supports both builtins, `BVM_ADD_EXPERIMENT_TESTS=ON` also runs
the same checked arithmetic and rejection vectors with them enabled.

Use the same `$app`, `$build`, and pinned workspace as above:

```sh
scalar="$bvm_root/build/heavy-scalar"
west build -b nrf52833dk/nrf52833 -d "$scalar/add" "$app" -- \
  -DHEAVY_ADD_EXPERIMENT=ON -DHEAVY_ADD_OPCODE=ON
west build -b nrf52833dk/nrf52833 -d "$scalar/add-mul" "$app" -- \
  -DHEAVY_ADD_EXPERIMENT=ON -DHEAVY_ADD_OPCODE=ON -DHEAVY_MUL_OPCODE=ON
west build -b nrf52833dk/nrf52833 -d "$scalar/builtins" "$app" -- \
  -DHEAVY_ADD_EXPERIMENT=ON -DHEAVY_ADD_OPCODE=ON -DHEAVY_MUL_OPCODE=ON \
  -DHEAVY_SCALAR_BUILTINS=ON
python3 -B "$bvm_root/tests/zephyr/controller/timing.py" \
  "$build" "$bvm_root/build/heavy-scalar-p99" --workspace "$PWD" \
  --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL --workload heavy --with-lua \
  --verified-add-op-build "$scalar/add" --verified-add-mul-build "$scalar/add-mul" \
  --verified-scalar-builtins-build "$scalar/builtins" --rounds 7 --boots-per-round 15
```

The collector checks byte-identical ADD+MUL packages for the portable
and builtin firmware. That comparison measures enabling both builtins
together, not the individual contribution of either builtin.

### Multiplication and builtin results

The nRF52833 DK run used the same pinned configuration as above, with
105 boots per variant: **735 boots and 1,470 golden-checked passes**.
The C, trusted, normal verified, and Lua firmware images were
byte-identical to the preceding run's controls.

| Mode | First-use p99 cycles | Steady p99 cycles | Flash | Static RAM |
|---|---:|---:|---:|---:|
| C | 74,881 | 74,369 | 22,268 B | 7,040 B |
| Trusted embedded BVM | 6,805,751 | 6,805,672 | 25,728 B | 7,232 B |
| Normal target-verified BVM | 8,191,488 | 7,783,709 | 31,572 B | 16,960 B |
| Verified, ADD-only package on the scalar experimental executor | 6,552,067 | 6,096,373 | 31,656 B | 16,640 B |
| Verified, ADD+MUL with portable checks | 5,908,727 | 5,444,981 | 31,524 B | 16,576 B |
| Verified, same ADD+MUL package with overflow builtins | 5,912,621 | 5,449,772 | 31,492 B | 16,576 B |
| Lua 5.5.0 | 3,076,826 | 2,999,276 | 74,460 B | 17,440 B |

Adding `MUL_I32` reduced steady p99 by **10.7%** versus ADD-only on the
same experimental executor. It removed one more binding and 40 code
bytes: the serialized package shrank from 2,651 B to 2,601 B and verifier
scratch from 9,384 B to 9,304 B. Operand-stack and fuel requirements did
not change.

The builtin build saved **32 B of flash**, with identical package bytes
and static RAM. Its steady p99 was 4,791 cycles (**0.09% higher**) than
the portable build. The observed steady stack watermark was 432 B
instead of 424 B. This run supports the builtins as an optional size
tradeoff, not a latency improvement or a reason to replace the portable
default. Lua still took about 55% of the portable ADD+MUL steady p99.

Release and ASan/UBSan passed 41/41 CTests each, including the same
arithmetic vectors with the builtins enabled. Lizp discovery passed
153/153 and the heavy host workload passed. No superinstructions,
production format changes, or general automatic lowering were included.

## One fused increment

The private pair `(130, 130)` adds `INC_I32_SLOT` (`0x0a` followed by a
little-endian `u16` slot). The ADD and ADD+MUL profiles reject it. The
verifier independently checks the slot ordinal, signed slot type, and
weighted fuel bound. The instruction takes no operand-stack cells. It
increments the slot only if the old value is less than `INT32_MAX`,
otherwise it reports the checked arithmetic fault without a write.

The heavy-fixture emitter matches adjacent
`LOAD slot; PUSH i32 1; ADD_I32; STORE slot` instructions. It matches
only the same signed slot on both ends and does not cross labels.
There are 21 static matches in the default entry (`cursor` and `job`).
Each uses 3 code bytes instead of 13 and one dispatch instead of four.
The fused instruction still costs **four fuel units**, so the longest
path and each entry's fuel claim stay the same. This pilot does not add a
general optimizer or change what production `lizpc` emits.

The opt-in host vectors compare overflow and successful stores with the
unfused sequence, check version, slot type, and slot bounds, and cover
both undercharged claims and a weighted path above `UINT16_MAX`.
The executor checks that all four fuel units are available before
changing persistent state.

Use the same `$app`, `$build`, and west workspace as above. Build all
three experimental variants with the same executor configuration; vary
only which private package the fixture emitter selects:

```sh
fusion="$bvm_root/build/heavy-inc"
west build -b nrf52833dk/nrf52833 -d "$fusion/add" "$app" -- \
  -DHEAVY_ADD_EXPERIMENT=ON -DHEAVY_ADD_OPCODE=ON
west build -b nrf52833dk/nrf52833 -d "$fusion/add-mul" "$app" -- \
  -DHEAVY_ADD_EXPERIMENT=ON -DHEAVY_ADD_OPCODE=ON -DHEAVY_MUL_OPCODE=ON
west build -b nrf52833dk/nrf52833 -d "$fusion/inc" "$app" -- \
  -DHEAVY_ADD_EXPERIMENT=ON -DHEAVY_ADD_OPCODE=ON -DHEAVY_MUL_OPCODE=ON \
  -DHEAVY_INC_OPCODE=ON
python3 -B "$bvm_root/tests/zephyr/controller/timing.py" \
  "$build" "$bvm_root/build/heavy-inc-p99" --workspace "$PWD" \
  --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL --workload heavy --with-lua \
  --verified-add-op-build "$fusion/add" --verified-add-mul-build "$fusion/add-mul" \
  --verified-inc-build "$fusion/inc" --rounds 7 --boots-per-round 15
```

### Fused increment results

On the same nRF52833 DK and toolchain, **105 boots per variant** yielded
**1,470 golden-checked passes**. The C, trusted, normal verified, and Lua
control images were byte-identical to the preceding run.

| Mode | First-use p99 cycles | Steady p99 cycles | Flash | Static RAM |
|---|---:|---:|---:|---:|
| C | 74,881 | 74,369 | 22,268 B | 7,040 B |
| Trusted embedded BVM | 6,805,756 | 6,805,673 | 25,728 B | 7,232 B |
| Normal target-verified BVM | 8,191,336 | 7,783,598 | 31,572 B | 16,960 B |
| Verified, ADD-only package on the fusion-capable executor | 6,666,145 | 6,184,594 | 31,816 B | 16,640 B |
| Verified, unfused ADD+MUL on the same executor | 5,986,745 | 5,522,805 | 31,668 B | 16,576 B |
| Verified, ADD+MUL+fused increment | 5,474,403 | 5,041,158 | 31,460 B | 15,744 B |
| Lua 5.5.0 | 3,076,826 | 2,999,274 | 74,460 B | 17,440 B |

On the same executor, fusing the increment reduced steady p99 by
**8.72%** (86.29 to 78.77 ms), whole-image flash by 208 B, and static RAM
by 832 B. The fused image also beats the previous experiment's
ADD+MUL executor and package (5,444,981 cycles in the preceding run).
The package shrank from 2,601 B to 2,391 B and reserved verifier scratch
from 9,304 B to 8,443 B. The default entry contained 658 encoded
instructions instead of 721, but its longest-path fuel remained 397.
The two verified builds had the same observed policy stack watermarks
(660 B first-use, 424 B steady). Lua still had lower steady p99.

Release and ASan/UBSan passed 41/41 CTests each, including exact-budget
runtime checks and rejection of a weighted path that exceeds 16-bit
fuel. Lizp discovery passed 153/153. This is evidence for one private
superinstruction on this workload, not for adopting a general slot ISA.

## Removing discarded assignment reloads

The optional heavy-fixture pass removes `LOAD slot; DROP` immediately
after `STORE slot` when all three are adjacent and the slots match. It
keeps the store, does not cross labels, and leaves used assignment results
alone. Both variants use the same existing ADD+MUL+INC executor and
private version pair. The emitter recomputes the exact fuel claim because
two instructions are gone; each fused increment still costs four units.
Production lowering and the production ISA are unchanged.

Build the [fused control](#one-fused-increment) without trimming, then:

```sh
west build -b nrf52833dk/nrf52833 -d "$bvm_root/build/heavy-trim" "$app" -- \
  -DHEAVY_ADD_EXPERIMENT=ON -DHEAVY_ADD_OPCODE=ON -DHEAVY_MUL_OPCODE=ON \
  -DHEAVY_INC_OPCODE=ON -DHEAVY_TRIM_RELOADS=ON
python3 -B "$bvm_root/tests/zephyr/controller/timing.py" \
  "$build" "$bvm_root/build/heavy-trim-p99" --workspace "$PWD" \
  --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL --workload heavy --with-lua \
  --verified-inc-build "$bvm_root/build/heavy-inc/inc" \
  --verified-trim-build "$bvm_root/build/heavy-trim" --rounds 6 --boots-per-round 17
```

The same board and toolchain recorded **102 boots per variant**, with all
**1,224 passes** matching the original workload results, publication ticks
and checksums.

| Mode | First-use p99 cycles | Steady p99 cycles | Flash | Static RAM |
|---|---:|---:|---:|---:|
| C | 74,881 | 74,369 | 22,268 B | 7,040 B |
| Trusted embedded BVM | 6,805,726 | 6,805,684 | 25,728 B | 7,232 B |
| Normal target-verified BVM | 8,191,595 | 7,783,315 | 31,572 B | 16,960 B |
| Verified ADD+MUL+INC, before trimming | 5,474,347 | 5,041,155 | 31,460 B | 15,744 B |
| Verified ADD+MUL+INC, after trimming | 4,999,185 | 4,628,041 | 31,224 B | 14,656 B |
| Lua 5.5.0 | 3,076,828 | 2,999,275 | 74,460 B | 17,440 B |

This lowered steady p99 by **8.2%** (78.77 to 72.31 ms). The package
shrank by 236 B, reserved verifier scratch by 1,078 B, and static RAM by
1,088 B. The default entry's fuel claim fell from 397 to 331 and its
operand stack still reserves three cells. The host profile counted 9,020
fewer dispatches with identical native-call and taken-branch counts.
Loads and stores still accounted for 48.1% of remaining dispatches in
that host profile, not necessarily 48.1% of runtime.

Lua measured **46.86 ms**. The local development target for 2× Lua
throughput is **23.43 ms** on this workload, so even this experimental
build needs another **3.09×** improvement. This fixture-only pass does
not qualify the general performance goal.

## Pruning unread private slots

Unlike the fixture's opcode selection, this is a general Lizp IR pass
also available in ordinary verified v1 builds with
`--optimize-private-slots`. It removes only compiler-private slots that
no entry reads. For an adjacent literal and dead store, both instructions
can disappear. Otherwise the store becomes `DROP` so evaluation, effects
and fault order are retained. The compiler validates the original and
the rewritten IR before emission and keeps persistent ordinals. There
is no new opcode, native binding, or runtime path.

The heavy fixture had 20 unread loop-index backing cells after the
discarded-reload pass. They account for the only differences in the
following comparison. The host heavy profile fell from **66,267 to
60,107 dispatches**; native calls, taken branches and checksums were
unchanged. The controller and debounce compiled packages were
byte-identical with or without the flag. This optimization is applicable
to ordinary source, but not a speedup for programs without this pattern.
The heavy host runner also passed unchanged with ordinary ISA v0 packages
on the default verified executor: the opt-in flag reduced its package
from 2,811 B to 2,531 B and its exact default fuel from 397 to 377.
That is a host correctness and resource check, not board timing for v0.

Using the same `$app`, `$build`, pinned west workspace and previously
built increment and trimmed controls:

```sh
west build -b nrf52833dk/nrf52833 -d "$bvm_root/build/heavy-prune" "$app" -- \
  -DHEAVY_ADD_EXPERIMENT=ON -DHEAVY_ADD_OPCODE=ON -DHEAVY_MUL_OPCODE=ON \
  -DHEAVY_INC_OPCODE=ON -DHEAVY_TRIM_RELOADS=ON -DHEAVY_PRUNE_PRIVATE_SLOTS=ON
python3 -B "$bvm_root/tests/zephyr/controller/timing.py" \
  "$build" "$bvm_root/build/heavy-prune-p99" --workspace "$PWD" \
  --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL --workload heavy --with-lua \
  --verified-inc-build "$bvm_root/build/heavy-inc/inc" \
  --verified-trim-build "$bvm_root/build/heavy-trim" \
  --verified-prune-build "$bvm_root/build/heavy-prune" --rounds 7 --boots-per-round 15
```

### Private-slot board results

Seven variants passed **105 boots each**, for **1,470 golden-checked
passes**, on the same nRF52833 DK and pinned toolchain. The pruning and
trim control builds used the same experimental executor.

| Mode | First-use p99 cycles | Steady p99 cycles | Flash | Static RAM |
|---|---:|---:|---:|---:|
| C | 74,881 | 74,369 | 22,268 B | 7,040 B |
| Trusted embedded BVM | 6,805,753 | 6,805,674 | 25,728 B | 7,232 B |
| Normal target-verified BVM | 8,191,330 | 7,783,531 | 31,572 B | 16,960 B |
| Verified ADD+MUL+INC | 5,474,370 | 5,041,151 | 31,460 B | 15,744 B |
| Verified ADD+MUL+INC, trimmed reloads | 4,999,165 | 4,628,049 | 31,224 B | 14,656 B |
| Verified ADD+MUL+INC, trimmed and pruned | 4,667,833 | 4,318,260 | 30,944 B | 13,952 B |
| Lua 5.5.0 | 3,076,838 | 2,999,272 | 74,460 B | 17,440 B |

Pruning reduced steady p99 **6.7%** versus trimmed reloads alone (72.31
to 67.47 ms). It removed 20 of 38 data cells, reduced the package from
2,155 to 1,875 B and scratch from 7,365 to 6,725 B, and cut the default
entry's fuel claim from 331 to 311. Static RAM fell 704 B; the verified
firmware's observed stack watermarks were unchanged (660 B first-use,
424 B steady).

Against the same-run normal verified control, `S_BVM` was **1.80×**.
Against Lua, `S_Lua` was **0.695×**. These are distinct ratios. The
experimental build still needs another **2.88×** speedup to reach half
Lua's p99 on this workload. The controller and debounce packages do not
benefit from this pass, so this is not a general performance result.

Release and ASan/UBSan passed 41/41 CTests each, Lizp discovery passed
156/156, and the QEMU controller and host debounce regressions passed.

## Phase 1C feasibility scope

Reproduce the static inventory from the fixed build artifacts:

```sh
python3 -B tests/zephyr/add_probe/slot_inventory.py \
  build/heavy-dwt/verified/generated/heavy/package.bvmp \
  build/heavy-prune/generated/heavy/package.bvmp \
  build/controller-dwt/verified/generated/climate/package.bvmp \
  build/controller-dwt/verified/generated/fault/package.bvmp \
  build/controller-dwt/verified/generated/report/package.bvmp \
  build/prune-shape/debounce/default/package.bvmp
```

| Package | Adjacent `LOAD; LOAD` | `LOAD; LOAD; MUL_I32` | Of those, followed by `STORE` |
|---|---:|---:|---:|
| Heavy, v0 | 52 | Not an ISA v0 opcode | — |
| Heavy, current experimental | 52 | 20 | 10 |
| Controller, all three v0 packages | 1 | Not an ISA v0 opcode | — |
| Debounce, v0, static portability check | 1 | Not an ISA v0 opcode | — |

Counts are encoded sites, not executed instructions or time. Labels
break adjacency. The v0 counts do not identify equivalent multiplication
by native name; arbitrary native bindings must remain untouched. The
controller and debounce counts show why a heavy-only win would not
qualify the general target.

**Approved feasibility scope:** Compare the hand-authored
typed stack sequence `LOAD lhs; LOAD rhs; MUL_I32` against one private
`MUL_PUSH_I32 lhs, rhs`, first in a store-result fixture and then when a
native consumes the pushed result. With two explicit little-endian
`u16` slots, the mixed form is 5 bytes rather than 7 and one dispatch
rather than three. It pushes one checked `i32` result, reads both typed
slots without modifying them, and charges all three original fuel
units. On overflow it publishes no result or destination write.

Check wrong slot type/range, truncated operands, stack capacity, signed
product boundaries, unchanged effects on fault, and identical native
argument order. Leave direct-to-slot multiply as a separate alternative
only if this experiment shows a useful gain. Screen with the portable
stack control and measure against unchanged workloads before any wider
lowering. No production ISA or native ABI change is proposed.

The [hand-authored board screen](../mul_push_probe/README.md#isolated-screen-results)
has now run both consumer forms. The experimental heavy follow-on
selects only adjacent `LOAD; LOAD; MUL_I32` on the reviewed typed
fixture and leaves ordinary Lizp output unchanged.

The [matched heavy screen](../mul_push_probe/README.md#matched-heavy-workload-screen)
also finished, with about 6.4% fewer observed steady cycles than the
same-executor stack control. This is screening evidence, not p99.

## Discarded reloads in ordinary Lizp output

The same `STORE x; LOAD x; DROP` rule is now available to ordinary
`lizpc` v1 package/instance builds via `--trim-discarded-reloads`.
Both the private fixture and the compiler use the same transformation.
The ordinary path validates the original package before rewriting and
recomputes the optimized package's resource claims. The store and its
producer execute as before; an intervening label or a load from another
slot blocks the rewrite. This is not a new opcode or a default change.

For the board comparison, use the standard controller and heavy builds
with `-DBVM_TRIM_DISCARDED_RELOADS=ON` in the verified and trusted
applications, and leave C and Lua unchanged. Keep the heavy sample's
scalar and fusion options off. Use the standard three-boot
`--screen --variants c verified lua` with the relevant `--workload`.
The collector still checks that the trusted and verified builds carry
byte-identical packages, even though only the verified build is timed.

On the nRF52833 DK, GCC 14.3.0 `-Os` without LTO, the opt-in reduced
observed steady latency in both ordinary ISA v0 workloads:

| Workload | Verified reference (cycles) | Verified trimmed (cycles) | Lua 5.5.0 (cycles) | Reduction |
|---|---:|---:|---:|---:|
| Controller | 215,161 | 204,481 | 143,576 | 4.96% |
| Heavy | 7,783,257–7,783,396 | 7,111,485–7,111,603 | 2,999,246–2,999,259 | 8.63% |

These are three-boot screen observations, **not p99**. The heavy reference
is the fresh, unchanged control from the
[native descriptor screen](../cost_probe/README.md#native-descriptor-forwarding-screen).
All 54 passes in the three new screens matched the golden outputs, with
unchanged C and Lua inputs and firmware. The sampling holdout produced a
byte-identical package with and without the flag.

The controller's three packages shrank by 24 B in total, and the verified
image saved 24 B of flash and 64 B of static RAM. The heavy package shrank
from 2,811 to 2,491 B, verifier scratch from 9,684 to 8,144 B, and default
entry fuel from 397 to 311. The heavy verified image saved 320 B of flash
and 1,536 B of static RAM. Operand-stack and data-cell provisioning did
not change. The observed heavy steady thread stack watermark rose from
412 to 424 B; controller stayed at 384 B.

Retain the opt-in. No new ISA, runtime path, or compiler default is needed.
The screens do not show a win against Lua or qualify the general speed goal.
