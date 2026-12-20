# Pointer-cursor decode experiment

The candidate replaces the byte index in `bvm_run` with a cursor
and one-past-end pointer into the same entry slice. The switch, opcode
widths, operand representations, fuel, stack/data checks, and native
calls remain unchanged. Compare only identical packages. Controller
and heavy use the ordinary reload-trimmed ISA v0 packages; sampling
uses its unchanged standalone verified package.

In the GCC 14.3.0 Cortex-M4 `-Os` disassembly, the original dispatcher
loads the code base and constructs `base + index + 1` before the `TBB`
switch. The candidate reads the opcode directly through the cursor.
Both still use `TBB`; the candidate relocates some operand-address
computations into individual handlers and is four bytes larger in
the controller's `bvm_run` symbol. The disassembly alone does not
show a latency win.

## Bounds and compatibility

Raw execution and package/linked entry construction cap an entry span
at `UINT16_MAX`. That fits in `ptrdiff_t`; differences are taken only
within the same entry array, including its one-past pointer. Before
advancing, handlers compare the width against the remaining bytes.
Branches still read an entry-relative wire offset and reject offsets
at or beyond the length before creating a pointer; backward targets
are rejected even for untaken conditional branches. Raw execution
still checks that a taken destination is an instruction boundary.
The maximum-size raw fixture tests the same target both at the last
valid byte and at the first invalid byte.

## GCC board screen

The nRF52833 DK quick screens passed **66 golden-checked passes across
33 boots**. The comparisons use three-boot steady-cycle medians, not p99.
The reference images come from the documented
[reload-trim](../add_probe/README.md#discarded-reloads-in-ordinary-lizp-output),
[trim + LTO](README.md#discarded-reload-trimming-with--os--lto), and
[sampling](../../benchmarks/sampling/README.md#three-boot-screen) screens.

| Workload and flags | Index cursor | Pointer cursor | Change | Matched Lua |
|---|---:|---:|---:|---:|
| Controller, `-Os` | 204,481 | 202,381 | −1.03% | 143,576 |
| Controller, `-Os` + LTO | 149,573 | 149,978 | +0.27% | 134,075 |
| Heavy, `-Os` | 7,111,520 | 6,719,770 | −5.51% | 2.999M |
| Heavy, `-Os` + LTO | 6,577,106 | 6,369,673 | −3.15% | 2.773M |
| Synthetic sampling, `-Os` | 9,403 | 9,051 | −3.74% | 8,149 |

Flash was unchanged without LTO and grew by 16 B in both LTO builds.
Static RAM was unchanged. The only higher observed stack watermark
versus the saved reference screens was heavy first use with LTO
(716 → 724 B). Lua remained faster in steady state on all three
workloads. Correctness checks with the candidate included 41/41 Release
and 41/41 ASan/UBSan CTests.

The existing Cortex-M3 controller regression and the four-image
RV32 QEMU golden replay passed with the candidate. Those runs are
correctness checks, not emulator timing measurements.

To repeat the board matrix, build the usual verified images on both
source revisions, keeping the generated packages byte-identical.
Use the flag-pair command from the trim + LTO screen with
`--screen --variants verified verified-os-lto lua lua-os-lto` for
controller and heavy. Sampling runs the usual
`--screen --variants c verified lua` without LTO. The unchanged C,
trusted and Lua images can be reused; the trusted image is a
package-identity control, not part of this timing matrix.

## Clang replication

The same change passed all **54 passes across 27 boots** with Zephyr SDK
Clang 19.1.7 at `-Os` without LTO. This comparison uses the untrimmed
[Clang baseline](clang-screen.md#measured-results); both cursor builds
have identical packages, Kconfig and effective core compiler flags.
The C and Lua images were reused.

| Workload | Index cursor | Pointer cursor | Change | Matched Lua |
|---|---:|---:|---:|---:|
| Controller | 193,470 | 189,632 | −1.98% | 146,438 |
| Heavy | 8,159,686 | 7,922,797 | −2.90% | 2,958,582 |
| Synthetic sampling | 8,787 | 8,686 | −1.15% | 7,800 |

Verified flash shrank 16 B per image; static RAM was unchanged. The
heavy steady stack watermark decreased from 472 to 440 B; the other
verified stack watermarks were unchanged. The improvement replicated
across toolchains, with the small GCC LTO controller regression
remaining visible.

Keep the pointer cursor in the worktree: it preserves the portable
switch and all checks, helps the heavy workload on both compilers, and
does not require a parallel interpreter or a build flag. These are
quick screens; the heavy p99 confirmation is below. Lua remains faster
in steady state. Firmware and captures are under `build/pointer-decode/`.

## Heavy p99 confirmation

The three previously screened images were reflashed on the nRF52833 DK.
Four rotating rounds of 25 boots per image produced **300 boots and 600
golden-checked passes**. Both independently verified BVM images used
the same trimmed package and Zephyr configuration. All three images
used GCC `-Os` + LTO and local ISR tables.

| Mode | First-use p99 cycles | Steady p99 cycles | Max observed stack, first / steady |
|---|---:|---:|---:|
| Verified BVM, index | 6,979,510 | 6,584,155 | 716 / 288 B |
| Verified BVM, pointer | 6,766,198 | 6,369,744 | 724 / 296 B |
| Lua 5.5.0 | 2,846,310 | 2,773,505 | 760 / 744 B |

The pointer cursor cut steady p99 by **3.26%** (102.88 → 99.53 ms)
and added 16 B of flash, with unchanged static RAM. Its observed
worker-stack watermark rose by 8 B in both passes. Verified BVM
still took **2.30×** Lua's steady p99. This A/B confirms the decoder
change on heavy only. The [research closeout](../../benchmarks/RESULTS.md)
reports the retained interpreter against Lua, not a new decoder A/B.

To reproduce, use the heavy trimmed non-LTO build root and register
two `--flag-pair` entries, `index` and `pointer`, each with its LTO
verified build and the same LTO Lua build. Select
`--variants verified-index verified-pointer lua-index --rounds 4
--boots-per-round 25` without `--screen`. Collection took 294 seconds;
the hashes and raw logs are in `build/pointer-decode/heavy-p99/`.
