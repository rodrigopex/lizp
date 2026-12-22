# Lizp prelude CP0 baseline

This is evidence for [CP0](lizp-prelude-roadmap.md#0-gpt-6-luna-medium-pin-the-integration-baseline),
not a language change. Git HEAD was `7bb915c44447ba2796f7244c40974a775820e92e`;
`git diff --exit-code HEAD` returned 0 at intake. The only initial untracked
files were the two approved drafts: prelude roadmap (Git blob
`1664304847a55c16c819989afea78be65f6829be`) and metaprogramming contract
(`357eef5b7b843ad16c580893484bdac906b4cb36`). The compiler, modules, editor
and samples are unchanged.

Run the commands from the repository root unless shown otherwise. Use fresh
output directories and keep generated data private. In the results below,
successful commands returned 0 unless another status is given.

## Host checks

Darwin arm64 (Apple M3), Apple Clang 21.0.0, CMake 4.4.5 and host Python
3.15.2. LSP used the existing `zephyr` pyenv's Python 3.12.2 with the
[pinned](../../../frontends/lizp/lsp/requirements.txt) versions of `pygls` (3.0.0),
`lsprotocol` (2025.0.0), `cattrs` (26.2.1), `attrs` (26.1.0) and
`typing_extensions` (4.16.0).

```sh
mkdir -p build/cp0
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host
ctest --test-dir build/host --output-on-failure
python3 -B -m unittest discover -s frontends/lizp/tests

cmake -S samples/host/static -B build/static-sample -DCMAKE_BUILD_TYPE=Release
cmake --build build/static-sample
ctest --test-dir build/static-sample --output-on-failure
./build/static-sample/lizp_static_provisioning_sample

cmake -S . -B build/san -DCMAKE_BUILD_TYPE=Debug -DBVM_SANITIZERS=ON
cmake --build build/san
ctest --test-dir build/san --output-on-failure

cmake -S . -B build/host-lsp -DCMAKE_BUILD_TYPE=Release \
  -DBVM_LSP_PYTHON="$(PYENV_VERSION=zephyr pyenv which python3)"
cmake --build build/host-lsp
ctest --test-dir build/host-lsp --output-on-failure
```

| Check | Result |
|---|---|
| Host Release and ASan/UBSan Debug | Each: 43 passed, `lizp_lsp` and `lizp_lsp_composition` skipped without `pygls`, no failures |
| Python discovery (system interpreter) | 424 total, 414 passed, 10 skipped, no failures |
| Independent static C sample | 1/1 passed; reported configured and actual storage both 1,152 bytes; capacities 16 and 8 with 1,024 and 128 bytes |
| Host Release with LSP | 45/45 passed, including both optional protocol tests |
| Python discovery with LSP dependencies | 424/424 passed; no skips |

The last row used
`PYENV_VERSION=zephyr python3 -B -m unittest discover -s frontends/lizp/tests -v > build/cp0/python-zephyr.log 2>&1`.

The independent queue header at `build/static-sample/generated/lizp_generated.h`
matches the top-level build's `build/host/samples/host/static/generated/lizp_generated.h`
(`cmp`, 0). SHA-256:
`7decf8d17f8d1c72603049f67fad8149cd53a25b2f5f4fa5c769c555c021a1d8`.
Queue bytes are application storage, not total RAM.

## Direct acceptance oracle

[`lizp-prelude-direct.lizp`](../../../spec/fixtures/lizp-prelude-direct.lizp) originally used
`:extends` at CP0; the current fixture uses `:include`. Both use a same-name
`defprop` to refine `rx-buffer-size`. It keeps the assertion
and its lazy formatted message from the roadmap. The grouped/included spelling
is future work; CP0 does not claim direct/grouped parity. With the following
**synthetic** v1 inputs, header bytes differ only in the diagnostics value
line (`0` → `1`); both retain the property and export the inherited total
`5120UL`. The C check independently verifies the public accessors.

```sh
out=build/cp0; mkdir -p "$out"
for log in on off; do
  case "$log" in on) value=true; expected=1;; off) value=false; expected=0;; esac
  printf '{"version":1,"configuration":{"board":"qemu_cortex_m3"},"symbols":{"BOARD":{"type":"string","state":"resolved","value":"qemu_cortex_m3"},"LOG":{"type":"bool","state":"resolved","value":%s}}}\n' "$value" > "$out/synthetic-$log.json"
  python3 -B tools/lizpc spec/fixtures/lizp-prelude-direct.lizp \
    --emit static --kconfig "$out/synthetic-$log.json" --out-dir "$out/direct-$log"
  cc -std=c11 -pedantic-errors -I"$out/direct-$log" -DEXPECT_LOG="$expected" \
    -x c -fsyntax-only - <<'EOF'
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
diff -u "$out/direct-off/lizp_generated.h" "$out/direct-on/lizp_generated.h"
shasum -a 256 "$out"/direct-*/lizp_generated.h
```

`diff` returned 1 (one changed definition, `LZ_STATIC_PROP_VALUE_LZ_STATIC_N0_diagnostics`).
The `direct-on` SHA-256 is `ebe52a46eb443eadbb2a1eb1bbe5ca35e44d2601845bda17019f6813d05c025a`;
`direct-off` is `418510ff2510367381b957cdc70b8cf53eea2a5d0701ef9dda304edec2a3933c`.
Compare each future grouped result with its **same-snapshot** direct result,
not the on result with the off result.

### Ordering and compatibility probes

```sh
out=build/cp0
printf '(defconst value (if nil kconfig.CP0_UNKNOWN t))\n' > "$out/unselected.lizp"
printf '(deffeature probe (defprop include u32 :default 7))\n(feature probe :compatible probe :label probe :enabled t :include 9)\n(assert (= feat.probe.include 9))\n' > "$out/include-member.lizp"
printf '(deffeature base)\n(deffeature child :include base)\n' > "$out/include-option.lizp"
printf '(defmacro discard (x) `t)\n(assert (discard kconfig.CP0_UNKNOWN))\n' > "$out/discard.lizp"
for name in unselected include-member include-option discard; do
  rc=0
  python3 -B tools/lizpc "$out/$name.lizp" --emit static \
    --kconfig "$out/synthetic-off.json" --out-dir "$out/check-$name" || rc=$?
  printf '%s status=%s\n' "$name" "$rc"
done
python3 -B tools/lizpc "$out/discard.lizp" --emit static --tier templates \
  --kconfig "$out/synthetic-off.json" --out-dir "$out/check-tier"
python3 -B tools/lizpc spec/fixtures/lizp-prelude-direct.lizp \
  --emit static --out-dir "$out/missing-snapshot"
```

| Case | Exit | Observation |
|---|---:|---|
| `unselected` | 1 | `1:25: unknown Kconfig symbol CP0_UNKNOWN` despite the false branch |
| `include-member` | 0 | `include` is a working member name, written as `:include` in a feature's overrides |
| `include-option` | 1 | `2:19: unknown schema option: :include` |
| `discard` | 1 | `1:2: unsupported static form: defmacro`; no macro expansion was exercised |
| Static `--tier templates` | 2 | `--emit static accepts only source and --out-dir, with optional --kconfig` |
| Direct without snapshot | 1 | `10:38: Kconfig configuration unavailable for LOG; supply --kconfig` |

The discard input is a CP2 regression candidate: once supported, the
discarded argument must not become a read. Preserve the baseline error in
the macro-free `unselected` input.

## Behavior compatibility oracles

The host build above generates the verified embedded `setup` instance and
the `std` trait-backed standalone policy package and preloaded machine.
Run `./build/host/bvm_setup_sample` (prints `Sampling period: 1000 ms`) and
`./build/host/bvm_std_sample` (prints `42` and checks overflow faults).
Both returned 0. The resource reports are build-tool estimates for these
packages, not measurements of device RAM, flash, stack or latency.

| Under `build/host/generated/` | Package/code bytes | Entry ID / instructions / fuel | Stack / data / binding cells or slots | Verifier scratch bytes |
|---|---:|---:|---:|---:|
| `setup-sample/` | 81 / 10 | 0 / 3 / 3 | 1 / 0 / 1 | 36 |
| `std/standalone/` | 96 / 16 | 1 / 5 / 5 | 2 / 1 / 1 | 64 |

Neither has persistent cells; the one `std` data cell is private.
`std/vm_resources.json` reports the same capacities as the standalone
requirements (binding slots are per bank). These five files matched their
`build/san/generated/` counterparts byte-for-byte using `cmp`:

```sh
for variant in setup-sample std/standalone; do
  for file in package.bvmp resources.json; do
    cmp "build/host/generated/$variant/$file" "build/san/generated/$variant/$file"
  done
done
cmp build/host/generated/std/vm_resources.json build/san/generated/std/vm_resources.json
```

```text
b16aef6f413594f9a232702da202495e57610344de9112d4c1b40e635df502ee  setup-sample/package.bvmp
d0214d30263a339817fd051e9760b5abbc25ab16bd2a084bc2d98f5acbfd8b8d  setup-sample/resources.json
1f570292541d08ff301337bac429c77c4035732c692d6947fb137b9a3bd14c65  std/standalone/package.bvmp
4c603dbe2e68abd7f5dd9187f92b1bd647b39d228ae424be5786e29ac88cff63  std/standalone/resources.json
5d32c3bd12ec43906530f9e94ef5eca4605fb0c8dec8a3542cb7f0c5e9a9dca7  std/vm_resources.json
```

## Compatibility inventory

| Boundary | Landed behavior to preserve |
|---|---|
| Static CLI and schema parser | One positional source with `--emit static --out-dir DIR [--kconfig PATH]`; no static tier, prelude switches, macro expander or `:include` schema option. One literal `:extends` immediately after the schema name, with forward references and validation of even unused chains. Same-name typed `defprop` refines an inherited property; defaults can change, bounds can only tighten, and requiredness cannot be weakened. Inherited calculations see final instance values; schema inheritance is not tree ancestry. |
| Reader and resolver | Shared bounded reader canonicalizes names but keeps original symbol spelling and spans. `$` is allowed and `%` is not; Kconfig namespace folds case but the key is exact. Contextual substitution after reading and before static checks/selection uses typed literals and provenance, not textual interpolation. Known `false` differs from unknown; names, keys, assignment targets and string text are not substituted. |
| Module and build record | With `CONFIG_LIZP_STATIC=y`, append exactly one `app.lizp` (or explicit `lizp_static_entry`) after literal `lizp_static_sources` registrations in order, preserving repeats. No scanning. `lizp_commands.json` v1 records `static_compositions` with ordered `sources`, `directory`, `out_dir` and optional absolute `kconfig`, not staged text or snapshot contents. Direct static commands use `arguments` for `--kconfig`. Snapshot-byte changes invalidate generation; unchanged inputs do not require rewriting; a failed configure withdraws the live record. Staged text is unsubstituted. |
| Editor | Zed's Lizp queries and the LSP have no `:include`/`:extends`-specific completion or migration rule in this snapshot. The LSP checks the original composition with buffer overrides and reports contexts by database/output directory, reads recorded snapshots for Kconfig hover/completion and checks dependencies on requests and periodically. No generator, build or staged file is used in editor analysis. |
| Tracked sources and tests | `git grep -n -E ':extends|defprop include|:include' -- '*.lizp' editors/zed ':!experimental/**'` returned 1 on HEAD: no matching shipped `.lizp` or Zed query. Existing `:extends` examples are in `lizp-static.md`, `lizp-static-evaluation.md` and inline tests. `test_static_schema.py` covers inheritance, ordering, refinement and cycles; `test_static_instances.py`, `test_static_templates.py` and `test_static_dependencies.py` cover elaboration/capture; the Kconfig, LSP and production module tests exercise related composed cases. The explicit `include` member probe above is needed even without an existing shipped caller. |

The Milestone 1 [evaluation document](../../../spec/lizp-static-evaluation.md#route-and-check-inputs)
describes single-source CLI use. The later
[Kconfig](../../../spec/lizp-static.md#resolved-kconfig-expressions-cp4),
[Zephyr](../../../spec/lizp-zephyr-static.md#zephyr-module-and-build-composition-cp6)
and [editor](../../../spec/lizp-commands-v1.md#editor-analysis) sections add the snapshot
and build-side discovery without changing that single-source CLI rule.

[`reader.py`](../../../frontends/lizp/reader.py) defaults: 1,000,000 source bytes,
256 characters per ordinary token, 100,000 syntax nodes and depth 128.
Behavior macro limits: 128 rewrites, depth 128, 10,000 evaluator work steps,
64 evaluator recursion, 10,000 value nodes and 256-bit integers; `dotimes`
cap 16. These are not a static macro quota today. The separate static
elaboration limits are 4,096 nodes, 250,000 graph records, 1,000,000
evaluation steps and demand depth 1,024 (see the
[evaluation specification](../../../spec/lizp-static-evaluation.md#limits-diagnostics-and-output)).

## Clean host compile timing and schema-count boundary

Fresh Python process and previously absent output subdirectory for each run.
The wall time includes interpreter launch/import, read, compile and header
write. One warm-up is excluded; report median and range of the next ten
serial runs. Input files are on the local filesystem with no attempt to flush
OS caches; these are comparison references, not throughput or target timings.

| Input | Median ms | Min–max ms |
|---|---:|---:|
| Direct with synthetic LOG on | 130.3 | 129.6–133.6 |
| Staged portable queue | 130.8 | 130.0–132.3 |
| 129 minimal schemas | 118.4 | 117.7–118.8 |

```sh
python3 -B - <<'PY'
from pathlib import Path
import hashlib
import statistics
import subprocess
import sys
import time

out = Path('build/cp0')
for n in (127, 128, 129):
    source = out / f'schemas-{n}.lizp'
    source.write_text(''.join(f'(deffeature s{i})\n' for i in range(n)), encoding='ascii')
    dest = out / f'schemas-{n}'
    subprocess.run([sys.executable, '-B', 'tools/lizpc', str(source), '--emit', 'static',
                    '--out-dir', str(dest)], check=True)
    print(n, hashlib.sha256((dest / 'lizp_generated.h').read_bytes()).hexdigest())

cases = [
    ('direct', Path('spec/fixtures/lizp-prelude-direct.lizp'),
     ['--kconfig', str(out / 'synthetic-on.json')], out / 'direct-on'),
    ('queue', Path('build/static-sample/generated/lizp_combined.lizp'),
     [], Path('build/static-sample/generated')),
    ('schemas-129', out / 'schemas-129.lizp', [], out / 'schemas-129'),
]
root = out / 'timing'
root.mkdir()
for name, source, args, oracle in cases:
    expected = (oracle / 'lizp_generated.h').read_bytes()
    times = []
    for i in range(11):
        dest = root / f'{name}-{i}'
        start = time.perf_counter_ns()
        subprocess.run([sys.executable, '-B', 'tools/lizpc', str(source), '--emit', 'static',
                        *args, '--out-dir', str(dest)], check=True)
        elapsed = (time.perf_counter_ns() - start) / 1e6
        assert (dest / 'lizp_generated.h').read_bytes() == expected
        if i:
            times.append(elapsed)
    print(f'{name}: median={statistics.median(times):.1f}, '
          f'range={min(times):.1f}..{max(times):.1f} ms')
PY
```

All three counts (127, 128, 129) passed, and all timed header comparisons
passed. Do not interpret 128 behavior macro rewrites as a cap on existing
static declarations. Header SHA-256 for the three count cases in order:

```text
127 b005209515fb485e14738cfa93af2db6845e5dbb7a16b83ee1c6ca0899f7a297
128 cda5102ce85e72ec514d2485c7045ccf9c4afc607fe0e088e8e3132673c203bc
129 aab949985f356f8d06e42884721743bf4e027487ed190a91e9268205a46e2f01
```

## Zephyr integration

The isolated checkout had no `ws/` initially. `sh tests/zephyr/workspace/setup.sh`
returned 0 and created it with west 1.4.0 using the pinned manifest:
Zephyr 4.5.0 `41d10b59730406bbab4ca9f1fbbe9e96aafb4966`, CMSIS
`1c1840af7a7e757d6e2fec3ddb0e5ce0dfcc93c8`, Nordic HAL
`c708b9fe1b7a36090c468374811a6e934b97e54a`. The builds used the existing
Zephyr SDK 1.0.1, Arm GCC 14.3.0, Python 3.12.2 and QEMU 11.1.3. No global
dependencies were installed.

```sh
PYENV_VERSION=zephyr python3 -B tests/zephyr/workspace/test_setup.py
PYENV_VERSION=zephyr python3 -B samples/zephyr/static/tests/test_run_qemu.py

export repo="$(pwd -P)" PYENV_VERSION=zephyr CCACHE_DISABLE=1
export ZEPHYR_BASE="$repo/ws/zephyr" ZEPHYR_SDK_INSTALL_DIR="$HOME/.local/zephyr-sdk-1.0.1"
python3 -B tests/zephyr/workspace/test_lizp_zephyr_kconfig.py
python3 -B tests/zephyr/workspace/test_lizp_zephyr_kconfig.py \
  --build-dir build/cp5-configure-checks > build/cp0/cp5.log 2>&1
python3 -B tests/zephyr/workspace/test_lizp_zephyr_static.py \
  --build-dir build/cp6-module -v > build/cp0/cp6.log 2>&1
```

Workspace setup unit tests and sample runner unit tests each passed 4/4.
The focused adapter suite passed 21/21 against the real pinned Kconfiglib;
with `--build-dir` it passed 28/28, including actual configure transactions.
The production module suite passed 5/5. It checks
ordered `app.lizp` discovery, records, incremental invalidation, recovery,
configure failure and standalone parity. Its test apps are not the reference
app below.

### Reference application (production module)

No source files are edited to switch logging. The off variant uses a
configuration fragment in a separate output directory.

```sh
printf 'CONFIG_LOG=n\n' > "$repo/build/cp0/log-off.conf"
(
  cd "$repo/ws"
  for variant in qemu-on qemu-off dk-on; do
    board=qemu_cortex_m3
    if test "$variant" = dk-on; then board=nrf52833dk/nrf52833; fi
    set --
    if test "$variant" = qemu-off; then set -- -DEXTRA_CONF_FILE="$repo/build/cp0/log-off.conf"; fi
    west build --cmake -b "$board" -d "$repo/build/cp0/$variant" \
      "$repo/samples/zephyr/static" -- -DZEPHYR_EXTRA_MODULES="$repo" \
      -DUSER_CACHE_DIR="$repo/build/cp0/cache-$variant" "$@" \
      > "$repo/build/cp0/$variant.log" 2>&1
    printf '%s status=%s\n' "$variant" "$?"
  done
)
```

Use only the emitted headers or selected public facts as evidence; never
print or share the actual Kconfig snapshot JSON.

```sh
toolbin="$ZEPHYR_SDK_INSTALL_DIR/gnu/arm-zephyr-eabi/bin"
for variant in qemu-on qemu-off dk-on; do
  dir="$repo/build/cp0/$variant"; elf="$dir/zephyr/zephyr.elf"
  case "$variant" in
    qemu-*) python3 -B samples/zephyr/static/tests/run_qemu.py --elf "$elf";;
  esac
  python3 -B samples/zephyr/static/tests/replay_and_negative.py --repo "$repo" --build-dir "$dir"
  python3 -B tools/lizpc spec/fixtures/lizp-prelude-direct.lizp --emit static \
    --kconfig "$dir/lizp-static/lizp_kconfig.json" --out-dir "$dir/direct"
  cmp "$dir/direct/lizp_generated.h" "$repo/build/cp0/direct-${variant#*-}/lizp_generated.h"
  shasum -a 256 "$dir/lizp-static/lizp_generated.h" "$dir/direct/lizp_generated.h"
  "$toolbin/arm-zephyr-eabi-size" "$elf"
  "$toolbin/arm-zephyr-eabi-nm" -u "$elf"
  "$toolbin/arm-zephyr-eabi-nm" -S --size-sort "$elf" | grep -E 'telemetry_storage|diagnostics_storage'
  "$toolbin/arm-zephyr-eabi-nm" "$elf" | grep -E 'bvm_(exec|init|vm_)|lizp_format|bvm_format|lz_format'
done
cmp build/cp0/qemu-on/lizp-static/lizp_generated.h build/cp0/dk-on/lizp-static/lizp_generated.h
cmp build/cp0/qemu-on/lizp-static/lizp_generated.h build/cp0/qemu-off/lizp-static/lizp_generated.h
(cd ws && west build -d "$repo/build/cp0/qemu-on") > build/cp0/qemu-on-noop.log 2>&1
```

| Reference build (all exit 0) | Runtime | `nm` application arrays | Linker FLASH / RAM bytes | `size` text / data / bss |
|---|---|---|---:|---:|
| QEMU LOG on | `LIZP_STATIC_SAMPLE_SUCCESS` | Telemetry 256 B + diagnostics 48 B | 19,632 / 6,624 | 19,476 / 156 / 6,472 |
| QEMU LOG off | `LIZP_STATIC_SAMPLE_SUCCESS` | Telemetry 256 B; no diagnostics symbol | 10,420 / 4,432 | 10,352 / 68 / 4,370 |
| DK LOG on | Build only | Telemetry 256 B + diagnostics 48 B | 29,332 / 7,104 | 29,032 / 288 / 6,815 |

`nm -u` was empty; the runtime-symbol `grep` returned 1 (no matching BVM or
Lizp format symbols). No target stack, latency or physical execution was
measured. The upstream sample README's historical FLASH totals differ by
4 bytes on each logging-on image; the table is from this run, not that README.

Real-snapshot replay matched byte-for-byte and both negative cases passed
on all three builds. The reference sample header matched between the two
logging-on boards (`cmp`, 0; SHA-256
`a28a906066f00caa56a43ed4b3ef4677bd0e576e0b96c55e49bfe9dbdedf3651`).
The logging-off header differed (`cmp`, 1; SHA-256
`074e0518e7c34880377209bb2b9cb3a88bd37b0e379bfea421bec42db71b95e9`);
in this **separate** sample the entire diagnostics node is conditional.
Compiling the direct oracle against each real snapshot matched the synthetic
oracle for the corresponding LOG state (`cmp`, 0 in all three). The repeat
QEMU LOG-on build returned 0 and Ninja reported `no work to do`.

A read-only inspection of all three `lizp_commands.json` files confirmed
version 1, one composition with `schema.lizp` then `app.lizp`, and absolute
image-local output and snapshot paths. Resolved LOG matched the variant.
Actual snapshot board metadata was `qemu_cortex_m3/ti_lm3s6965` or
`nrf52833dk/nrf52833`; the initial probe assuming unqualified QEMU
metadata returned 1, and the corrected probe passed:

```sh
PYENV_VERSION=zephyr python3 -B - <<'PY'
from pathlib import Path
import json

for variant, log in [('qemu-on', True), ('qemu-off', False), ('dk-on', True)]:
    root = Path('build/cp0', variant).resolve()
    record = json.loads((root / 'lizp_commands.json').read_bytes())
    assert record['version'] == 1
    c, = record['static_compositions']
    app = Path('samples/zephyr/static').resolve()
    assert c['sources'] == [str(app / f) for f in ('schema.lizp', 'app.lizp')]
    assert c['out_dir'] == str(root / 'lizp-static')
    assert c['kconfig'] == str(root / 'lizp-static/lizp_kconfig.json')
    snapshot = json.loads(Path(c['kconfig']).read_bytes())
    assert snapshot['symbols']['LOG'] == {'type': 'bool', 'state': 'resolved', 'value': log}
    assert snapshot['configuration']['board'] == (
        'nrf52833dk/nrf52833' if variant == 'dk-on' else 'qemu_cortex_m3/ti_lm3s6965')
PY
```

The `BOARD` symbol used in the format message is distinct from the metadata:

```sh
sed 's/5120/5119/' spec/fixtures/lizp-prelude-direct.lizp > build/cp0/direct-false-assert.lizp
PYENV_VERSION=zephyr python3 -B tools/lizpc build/cp0/direct-false-assert.lizp \
  --emit static --kconfig build/cp0/qemu-on/lizp-static/lizp_kconfig.json \
  --out-dir build/cp0/direct-false-assert
```

Expected exit 1: `14:9: static assertion failed`, with `u32` operands
`5120` and `5119` and `message: Unexpected buffer total on qemu_cortex_m3`.

### Adapter fixture and independent Ztests

The fresh and cached QEMU adapter builds and the DK adapter build returned
0. Optional DK shields were not used.

```sh
(
  cd "$repo/ws"
  for suffix in qemu qemu-cached dk; do
    case "$suffix" in
      dk) board=nrf52833dk/nrf52833; image=cp5-dk; cache=cp5-cache-dk;;
      *) board=qemu_cortex_m3; image=cp5-qemu; cache=cp5-cache;;
    esac
    CFLAGS=-DCP5_TEST_Q=1 LIZP_KCONFIG_REDACT='OFF;CACHE' \
      west build --cmake -b "$board" -d "$repo/build/$image" \
      "$repo/tests/zephyr/lizp_kconfig_snapshot" -- -DUSER_CACHE_DIR="$repo/build/$cache" \
      > "$repo/build/cp0/cp5-$suffix.log" 2>&1
  done
)
```

The documented Twister commands below each returned 1. The Python
multiprocessing manager failed to bind an `AF_UNIX` socket (`path too long`)
in the Delta terminal environment, before any test verdict.

```sh
(
  cd ws
  west twister -T ../tests/zephyr/lizp_static_config -p qemu_cortex_m3 --inline-logs \
    -O ../build/twister-lizp-qemu > ../build/cp0/twister-lizp-qemu.log 2>&1
  west twister -T ../tests/zephyr/lizp_static_config -p nrf52833dk/nrf52833 --build-only --inline-logs \
    -O ../build/twister-lizp-dk-build > ../build/cp0/twister-lizp-dk-build.log 2>&1
  west twister -T ../tests/zephyr/setup -p qemu_cortex_m3 --inline-logs \
    -O ../build/twister-setup > ../build/cp0/twister-setup.log 2>&1
)
```

Substitution: direct `west build` for the same applications and a serial
stdio QEMU runner, not a passing Twister run. Both QEMU Ztests reported
one case passed and `PROJECT EXECUTION SUCCESSFUL`. The queue DK image
built successfully, was not run, and generated the same queue header as
QEMU and the standalone C sample.

```sh
(
  cd ws
  west build -b qemu_cortex_m3 -d ../build/zephyr-setup ../tests/zephyr/setup \
    > ../build/cp0/setup-direct.log 2>&1
  qemu=$(sed -n 's/^QEMU:FILEPATH=//p' ../build/zephyr-setup/CMakeCache.txt)
  python3 -B ../tests/zephyr/setup/run_qemu.py --qemu "$qemu" \
    --elf ../build/zephyr-setup/zephyr/zephyr.elf
  for board in qemu_cortex_m3 nrf52833dk/nrf52833; do
    variant=qemu; test "$board" = qemu_cortex_m3 || variant=dk
    west build -b "$board" -d "$repo/build/cp0/queue-$variant" \
      "$repo/tests/zephyr/lizp_static_config" \
      -- -DUSER_CACHE_DIR="$repo/build/cp0/cache-queue-$variant" \
      > "$repo/build/cp0/queue-$variant.log" 2>&1
  done
)
PYENV_VERSION=zephyr python3 -B - <<'PY'
import runpy
import shutil
from pathlib import Path

runner = runpy.run_path('tests/zephyr/setup/run_qemu.py')['run']
runner.__globals__['SUCCESS'] = b'LIZP_STATIC_CONFIG_ZTEST_SUCCESS'
raise SystemExit(runner(Path(shutil.which('qemu-system-arm')),
                        Path('build/cp0/queue-qemu/zephyr/zephyr.elf'), 30.0))
PY
for variant in qemu dk; do
  cmp build/static-sample/generated/lizp_generated.h "build/cp0/queue-$variant/generated/lizp_generated.h"
done
```

Validation output stays under ignored `build/` and the pinned source
workspace under ignored `ws/`. No outputs were manually deleted and no
hardware was flashed.
