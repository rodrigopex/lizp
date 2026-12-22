# Lizp prelude CP1 validation

CP1 adds literal schema `:include` and unconditional declaration `progn`. It
does not add a prelude, macros, grouped refinement syntax, or new behavior
forms. [CP0](lizp-prelude-baseline.md) remains the baseline, including the
unchanged direct fixture. The grouped counterpart is
[`lizp-prelude-grouped.lizp`](../../../spec/fixtures/lizp-prelude-grouped.lizp).

## Reproduce the checks

Run at the repository root. CP1 uses the same host and existing Python
environments as CP0: Darwin arm64, Apple Clang 21.0.0, CMake 4.4.5, system
Python 3.15.2, and Python 3.12.2 in the `zephyr` pyenv with optional LSP
dependencies. No global installs are needed.

```sh
mkdir -p build/cp1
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
PYENV_VERSION=zephyr python3 -B -m unittest discover -s frontends/lizp/tests -v
```

### CP0 parity

Use the exact CP0 fixture pair inputs for both LOG states, run an independent
C API check, and compare the generated headers against the CP0 digests.
The Zephyr reference sample is checked below as a host composition using
synthetic capabilities, not as a Zephyr build.

```sh
set -eu
out=build/cp1
for log in on off; do
  case "$log" in on) value=true; expected=1;; off) value=false; expected=0;; esac
  printf '{"version":1,"configuration":{"board":"qemu_cortex_m3"},"symbols":{"BOARD":{"type":"string","state":"resolved","value":"qemu_cortex_m3"},"LOG":{"type":"bool","state":"resolved","value":%s}}}\n' "$value" > "$out/synthetic-$log.json"
  for form in direct grouped; do
    python3 -B tools/lizpc "spec/fixtures/lizp-prelude-$form.lizp" \
      --emit static --kconfig "$out/synthetic-$log.json" --out-dir "$out/$form-$log"
  done
  cmp "$out/direct-$log/lizp_generated.h" "$out/grouped-$log/lizp_generated.h"
  cc -std=c11 -pedantic-errors -I"$out/grouped-$log" -DEXPECT_LOG="$expected" \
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

python3 -B - <<'PY'
import json
from pathlib import Path
from frontends.lizp.static_compose import build

for log in ("on", "off"):
    snapshot = json.loads(Path(f"build/cp1/synthetic-{log}.json").read_text())
    for key in ("SERIAL", "UART_CONSOLE"):
        snapshot["symbols"][key] = {"type": "bool", "state": "resolved", "value": True}
    path = Path(f"build/cp1/telemetry-snapshot-{log}.json")
    path.write_text(json.dumps(snapshot))
    build(["samples/zephyr/static/schema.lizp", "samples/zephyr/static/app.lizp"],
          f"build/cp1/telemetry-{log}", kconfig=path)
PY

cmp build/host/samples/host/static/generated/lizp_generated.h \
    build/static-sample/generated/lizp_generated.h
python3 -B tools/lizpc build/static-sample/generated/lizp_combined.lizp \
  --emit static --out-dir build/static-sample/replay
cmp build/static-sample/generated/lizp_generated.h \
    build/static-sample/replay/lizp_generated.h
./build/host/bvm_setup_sample
./build/host/bvm_std_sample
for variant in setup-sample std/standalone; do
  for file in package.bvmp resources.json; do
    cmp "build/host/generated/$variant/$file" "build/san/generated/$variant/$file"
  done
done
cmp build/host/generated/std/vm_resources.json build/san/generated/std/vm_resources.json
shasum -a 256 -c <<'EOF'
ebe52a46eb443eadbb2a1eb1bbe5ca35e44d2601845bda17019f6813d05c025a  build/cp1/direct-on/lizp_generated.h
418510ff2510367381b957cdc70b8cf53eea2a5d0701ef9dda304edec2a3933c  build/cp1/direct-off/lizp_generated.h
a28a906066f00caa56a43ed4b3ef4677bd0e576e0b96c55e49bfe9dbdedf3651  build/cp1/telemetry-on/lizp_generated.h
074e0518e7c34880377209bb2b9cb3a88bd37b0e379bfea421bec42db71b95e9  build/cp1/telemetry-off/lizp_generated.h
7decf8d17f8d1c72603049f67fad8149cd53a25b2f5f4fa5c769c555c021a1d8  build/static-sample/generated/lizp_generated.h
b16aef6f413594f9a232702da202495e57610344de9112d4c1b40e635df502ee  build/host/generated/setup-sample/package.bvmp
d0214d30263a339817fd051e9760b5abbc25ab16bd2a084bc2d98f5acbfd8b8d  build/host/generated/setup-sample/resources.json
1f570292541d08ff301337bac429c77c4035732c692d6947fb137b9a3bd14c65  build/host/generated/std/standalone/package.bvmp
4c603dbe2e68abd7f5dd9187f92b1bd647b39d228ae424be5786e29ac88cff63  build/host/generated/std/standalone/resources.json
5d32c3bd12ec43906530f9e94ef5eca4605fb0c8dec8a3542cb7f0c5e9a9dca7  build/host/generated/std/vm_resources.json
EOF
```

The CP0 ordering and compatibility probes have the following expectations:
`include-option` now succeeds; the other statuses and error sites remain
unchanged.

```sh
set -eu
out=build/cp1
printf '(defconst value (if nil kconfig.CP0_UNKNOWN t))\n' > "$out/unselected.lizp"
printf '(deffeature probe (defprop include u32 :default 7))\n(feature probe :compatible probe :label probe :enabled t :include 9)\n(assert (= feat.probe.include 9))\n' > "$out/include-member.lizp"
printf '(deffeature base)\n(deffeature child :include base)\n' > "$out/include-option.lizp"
printf '(defmacro discard (x) `t)\n(assert (discard kconfig.CP0_UNKNOWN))\n' > "$out/discard.lizp"
expect() {
  expected=$1; name=$2; shift 2
  actual=0
  "$@" > "$out/$name.log" 2>&1 || actual=$?
  printf '%s status=%s\n' "$name" "$actual"
  test "$actual" = "$expected"
}
for name in unselected include-member include-option discard; do
  case "$name" in unselected|discard) expected=1;; *) expected=0;; esac
  expect "$expected" "$name" python3 -B tools/lizpc "$out/$name.lizp" --emit static \
    --kconfig "$out/synthetic-off.json" --out-dir "$out/check-$name"
done
expect 2 static-tier python3 -B tools/lizpc "$out/discard.lizp" --emit static --tier templates \
  --kconfig "$out/synthetic-off.json" --out-dir "$out/check-tier"
expect 1 missing-snapshot python3 -B tools/lizpc spec/fixtures/lizp-prelude-direct.lizp \
  --emit static --out-dir "$out/missing-snapshot"
grep -F '1:25: unknown Kconfig symbol CP0_UNKNOWN' "$out/unselected.log"
grep -F '1:2: unsupported static form: defmacro' "$out/discard.log"
grep -F -- '--emit static accepts only source and --out-dir, with optional --kconfig' "$out/static-tier.log"
grep -F '10:38: Kconfig configuration unavailable for LOG' "$out/missing-snapshot.log"
```

## Results

| Check | Result |
|---|---|
| Host Release, ASan/UBSan Debug | Each configured, built and tested with exit 0; 43 passed, 2 optional protocol tests skipped without `pygls` |
| LSP-enabled Host Release | Configure, build and CTest exit 0; 45/45 passed, including `lizp_lsp` and `lizp_lsp_composition` |
| Python discovery | Exit 0 with 425 passed and 11 protocol cases skipped (system); exit 0 with all 436 passed (`zephyr`) |
| Standalone C11 sample | Configure, build, CTest (1/1) and manual sample run exit 0; 1152 bytes configured and measured, queue capacities 16 and 8 |
| CP0 header and behavior parity | Exit 0: both direct/grouped pairs matched by `cmp`, C11 accessor checks passed, and all ten baseline digests matched |
| CP0 ordering probes | Probe script exit 0; child statuses `1, 0, 0, 1, 2, 1` in written order and all expected diagnostics matched |

The first targeted run had one failing assertion expecting a graph-route
diagnostic from scalar-only input; the assertion now checks the existing
scalar diagnostic. The review follow-up also corrected stale test
assumptions about the internal body entries and which span the schema/node
context check reaches first at the depth limit. The final focused rerun
passed 126/126 (`build/cp1/r4-focused.log`):

```sh
PYENV_VERSION=zephyr python3 -B -m unittest \
  frontends.lizp.tests.test_static_declarations frontends.lizp.tests.test_static_eval \
  frontends.lizp.tests.test_static_file frontends.lizp.tests.test_static_nodes \
  frontends.lizp.tests.test_static_schema frontends.lizp.tests.test_static_templates \
  frontends.lizp.tests.test_static_dependencies frontends.lizp.tests.test_static_instances \
  frontends.lizp.tests.test_lsp_kconfig
```

The two shell blocks
under CP0 parity were run as `sh build/cp1/parity.sh` and
`sh build/cp1/probes.sh`, respectively, extracted verbatim from this page.
Logs, scripts, synthetic snapshots and parity output remain under `build/cp1/`;
the host, standalone, sanitizer and LSP build trees remain under `build/`.
The actual Zephyr Kconfig adapter, module, QEMU, DK and Twister checks were
not repeated at CP1 (the roadmap calls for real integration runs again at
CP3 and CP5B). No device was flashed and no outputs were manually deleted.

## Review fixes

- Keep each surviving declaration's written depth, including nested groups,
  without treating a top-level `progn` head as a scalar operand. If the
  graph route is selected, still check the written head depth at its
  original position. Check the node's written body sequence from both
  its syntax depth and its evaluator depth, so implicit control-body
  sequences still contribute to the limit even for empty groups.
- Leave a malformed schema header unchanged when a second keyword appears
  where the parent name is required. This preserves the missing-parent
  diagnostic and prevents Kconfig completion in that slot.

## Snapshot identity

The starting HEAD and unchanged CP0 four-file digest are
`7bb915c44447ba2796f7244c40974a775820e92e` and
`f1bbc98a086e38b1253836538a0343bc3d29e429bd2e793e847a1b4b3e6caa98`.
Regenerate the checkpoint digest from all modified and new non-ignored
paths (including the integrated CP0 files, which are untracked at this HEAD):

```sh
git ls-files -m -o --exclude-standard | LC_ALL=C sort -u |
while IFS= read -r path; do shasum -a 256 "$path"; done |
tee build/cp1/changed-files.sha256 | shasum -a 256
```
