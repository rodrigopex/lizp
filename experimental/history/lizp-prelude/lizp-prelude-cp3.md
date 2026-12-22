# Lizp prelude CP3 validation

CP3 adds the compiler-owned `defproperties` macro, with no global helper,
structure or schema-lowering support. The Zephyr reference sample uses the
prelude. [`lizp-prelude-properties.lizp`](../../../spec/fixtures/lizp-prelude-properties.lizp)
keeps the refinement primitive and pairs with the unchanged
[direct oracle](../../../spec/fixtures/lizp-prelude-direct.lizp).

## Intake and host checks

Isolated `bvm`, HEAD `7bb915c44447ba2796f7244c40974a775820e92e`, with
integrated CP0–CP2 digest
`41b4ab473186430f628763af4b998193705e5dbfc527f6a28411501cdc4e88d4`.
Identify a review snapshot with:

```sh
git ls-files -m -o --exclude-standard | LC_ALL=C sort -u |
while IFS= read -r path; do shasum -a 256 "$path"; done | shasum -a 256
```

Commands run from the repository root unless shown otherwise. Darwin arm64,
Apple Clang 21.0.0, CMake 4.4.5, Ninja 1.13.2, Python 3.15.2 for the regular
host build, and the existing `zephyr` pyenv's Python 3.12.2 and `pygls` 3.0.0
for the optional protocol tests.

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host
ctest --test-dir build/host --output-on-failure
cmake -S . -B build/san -DCMAKE_BUILD_TYPE=Debug -DBVM_SANITIZERS=ON
cmake --build build/san
ctest --test-dir build/san --output-on-failure
cmake -S . -B build/host-lsp -DCMAKE_BUILD_TYPE=Release \
  -DBVM_LSP_PYTHON="$(PYENV_VERSION=zephyr pyenv which python3)"
cmake --build build/host-lsp
ctest --test-dir build/host-lsp --output-on-failure
cmake -S samples/host/static -B build/static-sample -DCMAKE_BUILD_TYPE=Release
cmake --build build/static-sample
ctest --test-dir build/static-sample --output-on-failure
./build/static-sample/lizp_static_provisioning_sample
python3 -B -m unittest discover -s frontends/lizp/tests -v
PYENV_VERSION=zephyr python3 -B -m unittest discover -s frontends/lizp/tests -v
PYENV_VERSION=zephyr python3 -B -m unittest \
  frontends.lizp.tests.test_static_prelude \
  frontends.lizp.tests.test_static_build.StaticBuildTests.test_symlink_loop_identity_errors_return_cli_and_editor_diagnostics \
  frontends.lizp.tests.test_lsp_kconfig.LspKconfigTests.test_prelude_record_revision_and_snapshot_refresh_without_restart
git diff --check
```

The first focused run exited 1 (test executable name collided with its
generated directory). The initial Python runs exited 1 and CTest exited 8
on a path diagnostic regression from the new output protection. The
protection now checks existing output identities without changing the
existing output directory resolution order. The focused rerun passed 7/7.
The independent C sample passed 1/1 and reported 1,152 bytes configured and
1,152 bytes actual queue storage (capacities 16 and 8).

Final configure, build, CTest, Python and standalone C commands exited 0.
Host Release and sanitizer CTest each passed 43, with `lizp_lsp` and
`lizp_lsp_composition` skipped without `pygls`. LSP-enabled CTest passed
45/45. System Python discovery passed 445 and skipped 14 protocol cases;
the `zephyr` Python passed all 459.

## Parity and replay

Run the first [CP1 parity block](lizp-prelude-cp1.md#cp0-parity) and the
[CP2 parity/probe block](lizp-prelude-cp2.md#parity-and-probes) unchanged.
Both scripts (`sh -x build/cp1/parity.sh`, `sh -x build/cp2/parity.sh`) exited
0. All ten baseline digests matched, including behavior packages and
resource reports. C11 API assertions passed. Macro-free diagnostic order,
Kconfig expression positions, and acceptance of 127/128/129 direct schemas
matched the prior evidence.

### CP3 synthetic pair

```sh
set -eu
out=build/cp3
fixture=spec/fixtures/lizp-prelude-properties.lizp
revision=$(python3 -B -c 'from frontends.lizp.static_prelude import read_prelude; print(read_prelude().revision)')
for log in on off; do
    case "$log" in on) expected=1;; off) expected=0;; esac
    snapshot=build/cp1/synthetic-$log.json
    generated="$out/properties-$log"
    python3 -B tools/lizp_static_build.py --out-dir "$generated" --tier builtins \
        --prelude-revision "$revision" --kconfig "$snapshot" "$fixture"
    cmp "$fixture" "$generated/lizp_combined.lizp"
    python3 -B tools/lizpc "$generated/lizp_combined.lizp" --emit static --tier builtins \
        --prelude-revision "$revision" --kconfig "$snapshot" --out-dir "$generated/replay"
    python3 -B tools/lizpc spec/fixtures/lizp-prelude-direct.lizp --emit static \
        --no-prelude --kconfig "$snapshot" --out-dir "$generated/primitive"
    cmp "$generated/lizp_generated.h" "$generated/replay/lizp_generated.h"
    cmp "$generated/lizp_generated.h" "$generated/primitive/lizp_generated.h"
    cmp "$generated/lizp_generated.h" "build/cp1/direct-$log/lizp_generated.h"
    cc -std=c11 -pedantic-errors -I"$generated" -DEXPECT_LOG="$expected" -x c -fsyntax-only - <<'EOF'
#include "lizp_generated.h"
#define ETH LZ_FEAT_LABEL(eth)
_Static_assert(LZ_FEAT_IS_ENABLED(ETH), "ethernet enabled");
_Static_assert(LZ_FEAT_PROP(ETH, rx_buffer_size) == 4096UL, "refined default");
_Static_assert(LZ_FEAT_PROP(ETH, tx_buffer_size) == 1024UL, "instance override");
_Static_assert(LZ_FEAT_PROP(ETH, mtu) == 1500UL, "MTU");
_Static_assert(LZ_FEAT_CONST(ETH, total_buffer_size) == 5120UL, "inherited total");
_Static_assert(LZ_FEAT_PROP_EXISTS(ETH, diagnostics), "false is present");
_Static_assert(LZ_FEAT_PROP(ETH, diagnostics) == EXPECT_LOG, "LOG");
EOF
done
```

`sh -x build/cp3/parity.sh` exited 0. The staged source was unchanged;
both pinned replays, both primitive-mode direct oracles and the matching
CP0 headers compared byte-for-byte. Both C11 accessor checks passed,
including the false-but-present LOG property.

The incremental regression in `test_static_prelude` copies the distribution,
builds from an unrelated directory, edits only the copied prelude, checks
that stale replay exits 1, rebuilds without clean/reconfigure flags, and
checks that the updated record replays the changed header exactly. The
protocol test edits the copied prelude without changing its mtime and
observes stale-revision diagnostics and recovery, then replaces the Kconfig
snapshot without restarting the server. Completion does not run unfinished
calls.

## Primary review follow-up

- A cache variable named like the CMake parser's `TIER` result could grant
  permissions when no keyword was supplied. Check exact option tokens,
  excluding the target name. The copied-distribution test sets adversarial
  cache values and uses a target named `TIER`; it confirms that the default
  tier remains `builtins` and the prelude remains enabled.
- A direct CMake command using `--` could receive the new flags after
  the separator. Read and augment only the option prefix; the same test
  builds the ordinary invocation and compares its header with composition
  output on both sides of a prelude edit.
- Without a context, the editor skipped an unavailable Kconfig property
  default written inside `defproperties`. Reuse the non-evaluating
  expression classifier and check the diagnostic's key location over stdio.
- CMake and Ninja schedule checks by timestamp. Explicit configure is
  required after a timestamp-preserving replacement, now documented and
  tested. Pinned replay and LSP detect the content change immediately.
- Opening a directory in place of the prelude could leak a file descriptor
  on each editor refresh. Check file type before wrapping the descriptor
  and always close it. The focused test checks repeated failure and recovery.

The post-fix host/sanitizer/LSP, Python discovery, focused 7-case suite,
standalone C and CP1–CP3 parity checks all repeated successfully
(`build/cp3/r3-*.log` for redirected checks). An extra Unix Makefiles
probe also rebuilt a direct command after explicit configure of a
timestamp-preserving edit and emitted the expected new property.

## Zephyr

CP3 cloned the existing CP0 workspace into its isolated `ws/` using
`cp -cR`, verified the manifest with `PYENV_VERSION=zephyr west list -f
'{name} {path} {revision}'`, and confirmed clean checkouts at Zephyr
`41d10b59730406bbab4ca9f1fbbe9e96aafb4966`, CMSIS
`1c1840af7a7e757d6e2fec3ddb0e5ce0dfcc93c8`, and Nordic HAL
`c708b9fe1b7a36090c468374811a6e934b97e54a`. West 1.4.0, Zephyr SDK 1.0.1
(Arm GCC 14.3.0), QEMU 11.1.3.

```sh
export repo="$(pwd -P)" PYENV_VERSION=zephyr CCACHE_DISABLE=1
export ZEPHYR_BASE="$repo/ws/zephyr" ZEPHYR_SDK_INSTALL_DIR="$HOME/.local/zephyr-sdk-1.0.1"
python3 -B tests/zephyr/workspace/test_lizp_zephyr_kconfig.py
python3 -B tests/zephyr/workspace/test_lizp_zephyr_kconfig.py --build-dir build/cp3-configure-checks
python3 -B tests/zephyr/workspace/test_lizp_zephyr_static.py --build-dir build/cp3-module -v
printf 'CONFIG_LOG=n\n' > "$repo/build/cp3/log-off.conf"
(
  cd "$repo/ws"
  for variant in qemu-on qemu-off dk-on; do
    board=qemu_cortex_m3
    if test "$variant" = dk-on; then board=nrf52833dk/nrf52833; fi
    set --
    if test "$variant" = qemu-off; then set -- -DEXTRA_CONF_FILE="$repo/build/cp3/log-off.conf"; fi
    west build --cmake -b "$board" -d "$repo/build/cp3/$variant" \
      "$repo/samples/zephyr/static" -- -DZEPHYR_EXTRA_MODULES="$repo" \
      -DUSER_CACHE_DIR="$repo/build/cp3/cache-$variant" "$@"
  done
)
```

The focused adapter passed 21/21; the build/configure adapter passed 28/28
(both exit 0). The production module suite passed 5/5 (exit 0), including
source and snapshot changes, unchanged/configured rebuilds, missing-output
recovery, recorded-revision replay, and withdrawal on configure failure.
The separate adapter fixture commands below also exited 0
for the fresh QEMU configure, cached QEMU configure and DK build.

```sh
(
  cd "$repo/ws"
  for suffix in qemu qemu-cached dk; do
    case "$suffix" in
      dk) board=nrf52833dk/nrf52833; image=adapter-dk; cache=adapter-cache-dk;;
      *) board=qemu_cortex_m3; image=adapter-qemu; cache=adapter-cache;;
    esac
    CFLAGS=-DCP5_TEST_Q=1 LIZP_KCONFIG_REDACT='OFF;CACHE' \
      west build --cmake -b "$board" -d "$repo/build/cp3/$image" \
      "$repo/tests/zephyr/lizp_kconfig_snapshot" -- -DUSER_CACHE_DIR="$repo/build/cp3/$cache"
  done
)
```

For the reference builds, use the run/replay/inspection commands below.
Never print the real Kconfig snapshot. No runtime checks were run on the DK.

```sh
toolbin="$ZEPHYR_SDK_INSTALL_DIR/gnu/arm-zephyr-eabi/bin"
for variant in qemu-on qemu-off dk-on; do
  dir="$repo/build/cp3/$variant"; elf="$dir/zephyr/zephyr.elf"
  case "$variant" in
    qemu-*) python3 -B samples/zephyr/static/tests/run_qemu.py --elf "$elf";;
  esac
  python3 -B samples/zephyr/static/tests/replay_and_negative.py --repo "$repo" --build-dir "$dir"
  for form in direct properties; do
    python3 -B tools/lizpc "spec/fixtures/lizp-prelude-$form.lizp" --emit static \
      --kconfig "$dir/lizp-static/lizp_kconfig.json" --out-dir "$dir/$form"
  done
  cmp "$dir/direct/lizp_generated.h" "$dir/properties/lizp_generated.h"
  shasum -a 256 "$dir/lizp-static/lizp_generated.h" "$dir/direct/lizp_generated.h"
  "$toolbin/arm-zephyr-eabi-size" "$elf"
  "$toolbin/arm-zephyr-eabi-nm" -u "$elf"
  "$toolbin/arm-zephyr-eabi-nm" -S --size-sort "$elf" | grep -E 'telemetry_storage|diagnostics_storage'
  "$toolbin/arm-zephyr-eabi-nm" "$elf" | grep -E 'bvm_(exec|init|vm_)|lizp_format|bvm_format|lz_format'
done
cmp build/cp3/qemu-on/lizp-static/lizp_generated.h build/cp3/dk-on/lizp-static/lizp_generated.h
(cd ws && west build -d "$repo/build/cp3/qemu-on")
```

| Reference build | Build status | Runtime | Array symbols | Linker FLASH / RAM bytes | `size` text / data / bss |
|---|---:|---|---|---:|---:|
| QEMU LOG on | 0 | Exit 0, `LIZP_STATIC_SAMPLE_SUCCESS` | Telemetry 256 B, diagnostics 48 B | 19,632 / 6,624 | 19,476 / 156 / 6,472 |
| QEMU LOG off | 0 | Exit 0, `LIZP_STATIC_SAMPLE_SUCCESS` | Telemetry 256 B, diagnostics absent | 10,420 / 4,432 | 10,352 / 68 / 4,370 |
| DK LOG on | 0 | Not run | Telemetry 256 B, diagnostics 48 B | 29,332 / 7,104 | 29,032 / 288 / 6,815 |

All three replays (including their two negative probes), both fixture
compilations per board, and the `cmp`, `shasum`, `size` and `nm` checks
exited 0. Undefined-symbol listings were empty; the runtime-symbol `grep`
exited 1 as expected on each ELF. All six emitted header digests matched
the corresponding CP0 digests. The unchanged QEMU LOG-on repeat exited 0
and Ninja reported `no work to do`.

After the output-path fix, `west build -d "$dir"` was rerun from `ws/` for
all three images. The two `run_qemu.py` invocations, all three replays, the
synthetic-to-real direct header comparisons, and the QEMU LOG-on no-op
recheck exited 0 again (`build/cp3/final-*-build.log`).
After the review fixes, the three incremental reference builds, both
emulator runs, all pinned replays, baseline header digest checks and QEMU
LOG-on no-op repeated with exit 0 (`build/cp3/r3-*-build.log`).
For production suite review reruns, the command is unchanged except for
a new `--build-dir` (`build/cp3-r2-module`, `build/cp3-r3-module` and
`build/cp3-r4-module`); logs remain under `build/cp3/`. The r2 run overlapped
a short-lived edit of the descriptor fix and exited 1: two configure
negative cases hit an intermediate `UnboundLocalError` instead of their
expected path diagnostics. The descriptor regression and later runs use
the corrected file.

## Output disposition

Generated logs and binaries under ignored `build/` and the local pinned
`ws/` are retained for validation, not part of the handoff. No snapshots
were printed. Twister, optional DK shields, DK execution/flash, target
latency and stack measurements, and the workspace-bootstrap unit suite
were not run; the actual adapter/module/reference gates above do not imply
those verdicts. No global installations, commits, pushes or manual cleanup.
