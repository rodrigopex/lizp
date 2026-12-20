# Phase 0B: compiler and linker flags

Compare the **unchanged** normal target-verified BVM and precompiled
Lua workloads on `nrf52833dk/nrf52833`. The heavy run uses the ordinary
v0 package and leaves all experimental opcodes and compiler
optimizations disabled. The runner requires byte-identical BVM packages
and Lua bytecode across the flag pairs.

| Pair | Code generation | ISR table | Compare with |
|---|---|---|---|
| Original | `-Os`, no LTO | Board default | Footprint reference |
| `o2` | `-O2`, no LTO | Board default | Original, to isolate optimization level |
| `os-local` | `-Os`, no LTO | Local declaration | Original, to observe the prerequisite alone |
| `os-lto` | `-Os`, LTO | Local declaration | `os-local`, to isolate LTO |

The pinned Zephyr Kconfig requires local ISR table declaration for LTO
with this board's generated interrupt tables. Do not treat a comparison
from the original build directly to `os-lto` as an isolated LTO effect.
The C and trusted BVM images stay at their original settings as controls;
the changing configurations are paired between verified BVM and Lua.

## Build and measure

Use the same pinned [heavy workspace and Lua module](../../../samples/zephyr/heavy/README.md)
as the original benchmark. Start from its ordinary `heavy-dwt` builds.
From the pinned Zephyr west workspace, with `bvm_root`, `app`, and
`lua_module` set as in that benchmark:

```sh
flags="$bvm_root/tests/zephyr/compiler_flags"
sweep="$bvm_root/build/heavy-flags"
for mode in o2 os-local os-lto; do
  case "$mode" in
    o2) overlay="$flags/o2.conf" ;;
    os-local) overlay="$flags/local-isr.conf" ;;
    os-lto) overlay="$flags/local-isr.conf;$flags/lto.conf" ;;
  esac
  west build -b nrf52833dk/nrf52833 -d "$sweep/$mode/verified" "$app" -- \
    -DCMAKE_EXPORT_COMPILE_COMMANDS=ON "-DEXTRA_CONF_FILE=$overlay"
  west build -b nrf52833dk/nrf52833 -d "$sweep/$mode/lua" "$app" -- \
    -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DHEAVY_BVM=OFF "-DZEPHYR_EXTRA_MODULES=$lua_module" \
    "-DEXTRA_CONF_FILE=lua.conf;$overlay"
done

python3 -B "$bvm_root/tests/zephyr/controller/timing.py" \
  "$bvm_root/build/heavy-dwt" "$bvm_root/build/heavy-flags-p99" --workspace "$PWD" \
  --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL --workload heavy --with-lua \
  --flag-pair o2 "$sweep/o2/verified" "$sweep/o2/lua" \
  --flag-pair os-local "$sweep/os-local/verified" "$sweep/os-local/lua" \
  --flag-pair os-lto "$sweep/os-lto/verified" "$sweep/os-lto/lua" \
  --rounds 10 --boots-per-round 10
```

Inspect `.config`, representative `compile_commands.json` entries, and
the final link command before interpreting results:

```sh
python3 -B "$bvm_root/tests/zephyr/compiler_flags/audit.py" "$sweep"
```

Keep the boot logs,
hashes, actual flags, and linker footprints with the data. No compiler
flag should change arithmetic semantics or the VM/native call contracts.
Confirm a promising configuration separately on the controller before
treating a heavy-only result as guidance for a default.

For the controller replication, use `samples/zephyr/controller` and the
same three pairs under `build/controller-flags`. Prefix each overlay
list with `timing.conf;`, retain `lua.conf` for the Lua builds, and use
`-DCONTROLLER_BVM=OFF` instead of `-DHEAVY_BVM=OFF` for Lua. Rebuild the
ordinary `build/controller-dwt` images on the same source revision, then
run the same collector without `--workload heavy`, passing the three
controller flag pairs. Board captures are independent of the QEMU
footprint regression.

### Quick screen before p99

For a first look, keep the same firmware and golden traces but flash only
the images needed for the decision. Add `--screen --variants ...` to the
collector and omit `--rounds` and `--boots-per-round`. For example, with the
flag pairs above available, screen LTO using:

```sh
python3 -B "$bvm_root/tests/zephyr/controller/timing.py" \
  "$bvm_root/build/heavy-dwt" "$bvm_root/build/heavy-lto-screen" --workspace "$PWD" \
  --port /dev/cu.usbmodemYOURPORT --dev-id YOUR_JLINK_SERIAL --workload heavy --with-lua \
  --flag-pair os-local "$sweep/os-local/verified" "$sweep/os-local/lua" \
  --flag-pair os-lto "$sweep/os-lto/verified" "$sweep/os-lto/lua" \
  --screen --variants verified-os-local verified-os-lto lua-os-lto
```

This flashes three images and takes three fresh boots each. Both passes
still have to match the same goldens. The summary is marked `screen`,
with observed min/max and no p99. Use it to reject clear regressions or
select a candidate for confirmation, not to assert a tail-latency win.
Keep the normal 100-sample protocol for that confirmation and the wider
holdout suite for any general Lua claim.

## Heavy workload results

On the nRF52833 DK with Zephyr 4.5.0, SDK 1.0.1 / GCC 14.3.0, Picolibc
and the pinned Lua 5.5.0 module, all ten images passed **100 boots each**:
1,000 boots and 2,000 checked passes. No runtime or ISA code changed
between the flag variants. The bytecode and explicitly provisioned data,
operand stack, and verifier scratch were unchanged.

| Mode / flags | First-use p99 cycles | Steady p99 cycles | Flash | Static RAM | Observed max stack, first / steady |
|---|---:|---:|---:|---:|---:|
| C, original `-Os` | 74,881 | 74,369 | 22,268 B | 7,040 B | 256 / 256 B |
| Trusted embedded, original `-Os` | 6,805,741 | 6,805,679 | 25,728 B | 7,232 B | 312 / 312 B |
| Verified, original `-Os` | 8,191,497 | 7,783,572 | 31,572 B | 16,960 B | 660 / 424 B |
| Verified, `-O2` | 7,900,730 | 7,591,119 | 38,460 B | 16,960 B | 652 / 424 B |
| Verified, `-Os`, local ISR, no LTO | 8,191,588 | 7,783,648 | 31,572 B | 16,960 B | 660 / 424 B |
| Verified, `-Os`, local ISR, LTO | 7,621,973 | 7,156,677 | 27,600 B | 16,960 B | 716 / 288 B |
| Lua, original `-Os` | 3,076,826 | 2,999,275 | 74,460 B | 17,440 B | 800 / 672 B |
| Lua, `-O2` | 2,407,943 | 2,345,211 | 89,260 B | 17,440 B | 840 / 608 B |
| Lua, `-Os`, local ISR, no LTO | 3,076,829 | 2,999,278 | 74,464 B | 17,440 B | 800 / 672 B |
| Lua, `-Os`, local ISR, LTO | 2,845,554 | 2,772,925 | 69,884 B | 17,440 B | 904 / 744 B |

- **`-O2` versus original `-Os`:** Verified BVM saved 2.5% of steady p99
  and added 6,888 B of flash. Lua saved 21.8% and added 14,800 B.
- **LTO versus the local-ISR control:** Verified BVM saved 8.1% of steady
  p99 and 3,972 B of flash. Lua saved 7.5% and 4,580 B. Static RAM stayed
  fixed, but both first-use stack watermarks increased. The BVM steady
  watermark decreased. These watermarks are observations, not bounds.
- **Cross-runtime:** With matching `-Os` + LTO settings, `S_Lua` is
  0.387×. The fastest Lua build in the sweep was `-O2` (36.64 ms p99);
  the fastest verified BVM build was `-Os` + LTO (111.82 ms p99), giving
  0.328× when comparing the fastest measured configurations. The 2× goal
  is not reached under either comparison.

## Controller replication

All ten controller images also passed 100 boots each and 2,000 checked
passes on the same board, toolchain and workload-specific Lua heap. The
four ordinary images were rebuilt at the same source revision as the
flag variants; this result is not a comparison against an older
pre-rebase controller image.

| Mode / flags | First-use p99 cycles | Steady p99 cycles | Flash | Static RAM | Observed max stack, first / steady |
|---|---:|---:|---:|---:|---:|
| C, original `-Os` | 6,686 | 6,686 | 22,060 B | 7,104 B | 256 / 256 B |
| Trusted embedded, original `-Os` | 173,252 | 173,252 | 23,852 B | 7,168 B | 272 / 272 B |
| Verified, original `-Os` | 341,548 | 215,161 | 30,020 B | 8,640 B | 660 / 384 B |
| Verified, `-O2` | 274,517 | 186,393 | 36,716 B | 8,640 B | 660 / 376 B |
| Verified, `-Os`, local ISR, no LTO | 341,548 | 215,161 | 30,020 B | 8,640 B | 660 / 384 B |
| Verified, `-Os`, local ISR, LTO | 289,975 | 158,885 | 25,952 B | 8,640 B | 724 / 256 B |
| Lua, original `-Os` | 214,495 | 143,576 | 74,624 B | 15,456 B | 816 / 644 B |
| Lua, `-O2` | 175,001 | 116,732 | 89,444 B | 15,456 B | 856 / 572 B |
| Lua, `-Os`, local ISR, no LTO | 214,495 | 143,576 | 74,624 B | 15,456 B | 816 / 644 B |
| Lua, `-Os`, local ISR, LTO | 202,981 | 134,075 | 69,932 B | 15,456 B | 720 / 604 B |

- **`-O2` versus original `-Os`:** Verified BVM reduced steady p99 by
  13.4% and added 6,696 B of flash. Lua reduced p99 by 18.7% and added
  14,820 B.
- **LTO versus the local-ISR control:** Verified BVM reduced steady p99
  by 26.2% and flash by 4,068 B. Lua reduced p99 by 6.6% and flash by
  4,692 B. Static RAM was unchanged. The observed verified BVM first-use
  stack increased by 64 B, as it did by 56 B on the heavy workload.
- **Cross-runtime:** With matching `-Os` + LTO, `S_Lua` is 0.844×.
  Comparing the fastest measured configurations, Lua `-O2` took
  1.824 ms and BVM `-Os` + LTO took 2.483 ms (`S_Lua` = 0.735×).

**Recommendation:** Keep `-Os` without LTO as the portable footprint
reference. Qualify `-Os` + LTO as an opt-in for this GCC/board combination
when the caller stack has room for the measured first-use increase.
Of the tested configurations, it gave verified BVM the lowest steady
p99 and flash on both workloads in the confirmed matrix. `-O2` is not a
compelling BVM default on these results. `-O2` + LTO was screened
separately below. See the [Clang screen](clang-screen.md) and
[four-workload closeout](../../benchmarks/RESULTS.md) for later runs.

### Quick-screen board check

After the full controller run, the quick screen flashed only
`verified-os-local`, `verified-os-lto`, and `lua-os-lto`. All nine boots
and eighteen passes matched their golden traces. The complete command
took **15.32 seconds** wall time, including flashes, resets, and capture.
The three steady samples in each group were equal: 215,161, 158,885,
and 134,075 cycles respectively. This validates the short workflow on
the board, not a three-sample p99.

### Combined `-O2` + LTO screen

After measuring the flags independently, build another pair per workload
with the same setup as `os-lto` and add `o2.conf` to its overlays. Run
`audit.py --config o2-lto` and use the quick screen with both flag pairs:
`--screen --variants verified-os-lto verified-o2-lto lua-os-lto lua-o2-lto`.
The collector checked that the BVM packages and Lua bytecode were
unchanged. Both pairs use the same local ISR table and have LTO enabled,
so the comparison changes only `-Os` to `-O2`.

| Workload / engine | Steady cycles, `-Os` + LTO, min–max | Steady cycles, `-O2` + LTO, min–max | Flash change |
|---|---:|---:|---:|
| Heavy, verified BVM | 7,129,355–7,137,736 | 6,261,370–6,261,377 | +7,088 B |
| Heavy, Lua | 2,772,909–2,772,922 | 2,603,611–2,603,885 | +15,560 B |
| Controller, verified BVM | 158,885–158,885 | 135,089–135,089 | +7,056 B |
| Controller, Lua | 134,075–134,075 | 116,803–116,803 | +15,352 B |

Each four-image screen passed 12 boots and 24 checked passes. They took
23.80 seconds (heavy) and 22.46 seconds (controller), including flashing
and resets. Static RAM was unchanged. The combination is a credible
latency candidate if the larger flash budget is acceptable, not a p99
result. Keep `-Os` + LTO as the footprint recommendation; confirm the
combination with the full protocol only for a latency-oriented choice.

### Discarded-reload trimming with `-Os` + LTO

Build the ordinary verified controller and heavy packages twice using
the same `os-lto` overlays: once with defaults and once with
`-DBVM_TRIM_DISCARDED_RELOADS=ON`. Leave private opcodes and other package
optimizations off. Use the same `os-lto` Lua image in both screens.
For each collector invocation, pair the LTO images with the corresponding
non-LTO build root (with the same trimming setting), for example:

```sh
python3 -B tests/zephyr/controller/timing.py "$non_lto_root" "$output" \
  --workspace "$workspace" --port "$port" --dev-id "$dev_id" \
  --workload "$workload" --with-lua \
  --flag-pair os-lto "$lto_verified" "$lto_lua" \
  --screen --variants verified verified-os-lto lua-os-lto
```

This checks that LTO did not change package bytes within either compiler
setting. Compare the two `verified-os-lto` results to isolate trimming
with local ISR tables held fixed. The non-LTO rows describe the whole
configuration change, not LTO in isolation, because they use the default
ISR table. Use `audit.py --config os-lto` on both LTO build roots.

The nRF52833 DK screens confirmed that the gains combine. The values
below are medians of three boots, **not p99**. All 72 passes across 36
boots matched the golden traces. Both LTO pairs passed the compile and
link flag audit; the same Lua firmware was used in both screens for
each workload.

| Workload | Verified, stock `-Os` | Verified, `-Os` + LTO | Verified, trim + `-Os` + LTO | Lua, `-Os` + LTO |
|---|---:|---:|---:|---:|
| Controller | 215,161 cycles | 158,885 cycles | **149,573 cycles** | 134,075 cycles |
| Heavy | 7,783,358 cycles | 7,126,179 cycles | **6,577,106 cycles** | 2,772,931 cycles |

At fixed LTO settings, trimming cut steady cycles by 5.86% on controller
and 7.71% on heavy. Relative to the stock `-Os` builds, the entire
configuration saved 30.48% and 15.50%, respectively. The combined
verified builds still took 1.12× and 2.37× as many steady cycles as
their matched Lua builds.

| Verified BVM | Flash, LTO → trim + LTO | Static RAM, LTO → trim + LTO | Observed stack, first / steady |
|---|---:|---:|---:|
| Controller | 25,952 → 25,928 B | 8,640 → 8,576 B | 724 / 256 B in both |
| Heavy | 27,600 → 27,280 B | 16,960 → 15,424 B | 716 / 288 → 716 / 264 B |

First-use cycle ranges also decreased: controller from 289,975 to
274,786; heavy from 7,593,711–7,606,551 to 6,948,052–6,970,165.
Retain the combination as an opt-in footprint configuration. Firmware
and captures are under `build/trim-lto/`.

### Confirmed trim + LTO p99

Reflash only the screened trimmed BVM and matched Lua images using the
command above with `--variants verified-os-lto lua-os-lto` and without
`--screen`. The SHA-256 hashes matched the earlier captures. Four rounds
of 25 boots per image produced **400 boots and 800 golden-checked passes**
across the two workloads.

| Workload | Runtime (`-Os` + LTO) | First-use p99 cycles | Steady p99 cycles | Max observed stack, first / steady |
|---|---|---:|---:|---:|
| Controller | Verified BVM, trimmed | 274,786 | 149,573 | 724 / 256 B |
| Controller | Lua | 202,981 | 134,075 | 720 / 604 B |
| Heavy | Verified BVM, trimmed | 6,979,477 | 6,584,184 | 716 / 288 B |
| Heavy | Lua | 2,846,300 | 2,773,517 | 760 / 744 B |

Verified BVM took 1.12× Lua's steady p99 on the controller and 2.37×
on heavy. The untrimmed LTO p99 in the earlier Phase 0B run was 158,885
and 7,156,677 cycles respectively; those are historical references,
not same-run controls. The same-executor comparison that isolates
trimming remains the screen above. No C or untrimmed BVM image was
reflashed for this confirmation. Raw captures are in each workload's
`candidate-p99/` directory under `build/trim-lto/`.
