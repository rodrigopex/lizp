# Lizp prelude CP2 validation

CP2 adds opt-in static macro expansion. It does not load a prelude or
implement global macro helpers, structures or schema lowering. The
[direct](../../../spec/fixtures/lizp-prelude-direct.lizp) and
[grouped](../../../spec/fixtures/lizp-prelude-grouped.lizp) fixtures are unchanged.
The [CP2 fixture](../../../spec/fixtures/lizp-prelude-macros.lizp) defines its own
macro and emits several properties at each schema body use.

## Intake

Isolated `bvm`, HEAD `7bb915c44447ba2796f7244c40974a775820e92e`, with
cleared CP0 and CP1. The command below returned
`e8b6504aca9858fd59a6e796ec88ae2fa4432ecedd12755f1c06e5848be08e05` at intake.
Use the same command to identify the reviewed snapshot; do not replace it
with a commit or a digest of generated output.

```sh
git ls-files -m -o --exclude-standard | LC_ALL=C sort -u | while IFS= read -r path; do shasum -a 256 "$path"; done | shasum -a 256
```

## Regression

Run from the repository root. Darwin arm64, Apple Clang 21.0.0, CMake 4.4.5,
Python 3.15.2; optional LSP tests used Python 3.12.2 from the existing `zephyr`
pyenv with `pygls` 3.0.0 and `lsprotocol` 2025.0.0.

```sh
mkdir -p build/cp2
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
  frontends.lizp.tests.test_static_macros frontends.lizp.tests.test_static_declarations \
  frontends.lizp.tests.test_static_compose frontends.lizp.tests.test_lsp_kconfig \
  frontends.lizp.tests.test_static_eval frontends.lizp.tests.test_static_kconfig \
  frontends.lizp.tests.test_frontend
git diff --check
```

All commands exited 0. Host Release and sanitizer configurations each
passed 43 tests, with the two optional LSP protocol targets skipped without
`pygls`. LSP-enabled Host Release passed all 45. Final system discovery ran
453 cases: 440 passed, 13 protocol cases skipped. Discovery with `pygls`
passed all 453 and the focused run passed all 119. The independent sample
passed 1/1 and reported 1,152 bytes each for configured and actual storage
with queue capacities 16 and 8. No target measurement is implied.

The first focused macro-suite run failed five assertions in the new tests
(wrong C label spelling, type spelling and diagnostic prefixes). The
corrected standalone 11-case suite and isolated protocol case both
passed before the full regression was run.

## Review follow-up

The primary review found four issues in the first validation snapshot:

1. An inner macro could fit only because fixed syntax in an enclosing
   operand tree had not been charged yet. Charge that syntax before any
   child rewrite. Test an intermediate result at exactly the cap and
   one over, even when another macro would discard it.
2. Observations from distinct macro placements at the same physical token
   could overwrite one another. Keep separate placed spans and use them
   for editor facts; show the invocation and fragment at hover. Test two
   independent invocations and repeated arguments around a mutation.
3. A missing/misplaced option could shift a node header's literal operands
   into macro call positions. Stop expansion and incomplete completion at
   the malformed boundary. Preserve the existing substitution diagnostics
   for handwritten malformed inputs.
4. Generated C-key collisions named the template rather than the first
   invocation. Preserve both use sites, and include template provenance
   in related editor locations.

The follow-up also registered the CP2 macro suite in CTest and corrected
outdated wording about the static `--tier` option. The final rerun of the
regression and both parity blocks exited 0 (logs `build/cp2/r3-*.log`).

## Parity and probes

Run the first CP0 parity shell block in [CP1 evidence](lizp-prelude-cp1.md)
unchanged, with `sh -x build/cp1/parity.sh`. It checks ten baseline digests,
direct/grouped header equality in both LOG states, independent C11 assertions,
the synthetic telemetry host composition, standalone replay, and behavior
package/resource equality between Release and sanitizer builds. It exited 0
and all ten digests matched. Then run this CP2-specific shell block:

```sh
set -eu
out=build/cp2
fixture=spec/fixtures/lizp-prelude-macros.lizp
expect() {
    expected=$1; name=$2; shift 2
    actual=0
    "$@" > "$out/$name.log" 2>&1 || actual=$?
    printf '%s status=%s\n' "$name" "$actual"
    test "$actual" = "$expected"
}
for log in on off; do
    case "$log" in on) expected=1;; off) expected=0;; esac
    snapshot=build/cp1/synthetic-$log.json
    for tier in templates programmable; do
        config="$out/$tier-$log"
        python3 -B tools/lizp_static_build.py --out-dir "$config" --tier "$tier" \
            --kconfig "$snapshot" "$fixture"
        cmp "$fixture" "$config/lizp_combined.lizp"
        python3 -B tools/lizpc "$config/lizp_combined.lizp" --emit static \
            --out-dir "$config/replay" --tier "$tier" --kconfig "$snapshot"
        cmp "$config/lizp_generated.h" "$config/replay/lizp_generated.h"
        cmp "build/cp1/direct-$log/lizp_generated.h" "$config/lizp_generated.h"
        cc -std=c11 -pedantic-errors -I"$config" -DEXPECT_LOG="$expected" -x c -fsyntax-only - <<'EOF'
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
done
printf '(defmacro discard (x) `t)\n(assert (discard kconfig.CP0_UNKNOWN))\n' > "$out/discard.lizp"
printf '(defmacro keep () `(if nil kconfig.CP0_UNKNOWN t))\n(assert (keep))\n' > "$out/keep.lizp"
printf '(defconst value (if nil kconfig.CP0_UNKNOWN t))\n' > "$out/unselected.lizp"
printf '(deffeature probe (defprop include u32 :default 7))\n(feature probe :compatible probe :label probe :enabled t :include 9)\n(assert (= feat.probe.include 9))\n' > "$out/include-member.lizp"
printf '(deffeature base)\n(deffeature child :include base)\n' > "$out/include-option.lizp"
for spec in 'discard builtins 1' 'discard templates 0' 'discard programmable 0' \
    'keep templates 1' 'unselected builtins 1' 'include-member builtins 0' 'include-option builtins 0'; do
    set -- $spec
    expect "$3" "$1-$2" python3 -B tools/lizpc "$out/$1.lizp" --emit static --tier "$2" \
        --kconfig build/cp1/synthetic-off.json --out-dir "$out/check-$1-$2"
done
expect 1 missing-snapshot python3 -B tools/lizpc spec/fixtures/lizp-prelude-direct.lizp \
    --emit static --out-dir "$out/missing-snapshot"
grep -F '1:2: macro-tier: defmacro requires templates or programmable' "$out/discard-builtins.log"
grep -F '2:9: unknown Kconfig symbol CP0_UNKNOWN' "$out/keep-templates.log"
grep -F '1:25: unknown Kconfig symbol CP0_UNKNOWN' "$out/unselected-builtins.log"
grep -F '10:38: Kconfig configuration unavailable for LOG' "$out/missing-snapshot.log"
for count in 127 128 129; do
    awk -v count="$count" 'BEGIN { for (i=0;i<count;++i) print "(deffeature s" i ")" }' > "$out/schemas-$count.lizp"
    expect 0 "schemas-$count" python3 -B tools/lizpc "$out/schemas-$count.lizp" --emit static \
        --out-dir "$out/schemas-$count"
    shasum -a 256 "$out/schemas-$count/lizp_generated.h"
done
```

The CP2 block ran as `sh -x build/cp2/parity.sh` and exited 0. All four
composed and replayed macro headers matched the direct oracle by `cmp`,
including the false-but-present diagnostics property. The eight
ordering/permission probes returned `1, 0, 0, 1, 1, 0, 0, 1` in written
order, and the four error locations matched. Minimal inputs with
127, 128 and 129 schemas each compiled and their digests matched the CP0
baseline. No timing comparison is claimed.

The fixture uses two rewrites, 74 evaluator value nodes and 77 output
AST nodes in both tiers. It takes six evaluator steps in `templates`
and ten in `programmable`; these are host compiler counters, not time
or memory measurements. Reproduce independently of Kconfig substitution:

```sh
python3 -B - <<'PY'
from pathlib import Path
from frontends.lizp.reader import Limits, read, node_size
from frontends.lizp.static_expand import _StaticExpansion
from frontends.lizp.static_syntax import Site
p = Path('spec/fixtures/lizp-prelude-macros.lizp')
forms = read(p.read_text(), str(p))
for tier in ('templates', 'programmable'):
    compiler = _StaticExpansion(tier, Limits())
    output = [compiler.walk(f, Site.TOP, 0) for f in forms]
    print(tier, compiler.rewrites, compiler.work, compiler.value_nodes, sum(node_size(n) for n in output), compiler.output.remaining)
PY
```

## Outputs and skips

No prelude mode, exported prelude macro, private helper or structure tests
apply at this checkpoint. The live Zephyr Kconfig adapter/module, QEMU
and DK builds/runs, incremental Zephyr replay and Twister were not repeated;
the roadmap repeats actual Zephyr integration at CP3 and CP5B. No flashing,
global dependency installation, commit, push or manual deletion.

Generated logs, synthetic snapshots, replay sources and headers are kept
under ignored `build/cp1/` and `build/cp2/`. Host, sanitizer, LSP and independent
sample build trees remain under `build/`. None belong in the handoff patch.
