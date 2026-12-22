# Lizp prelude CP5A validation

CP5A adds the reserved static `$deffeature` and `$refineprop` operators.
Both schema spellings use one declaration registry, inheritance resolver,
body checker and elaborator. Only the public form accepts `:extends`.
Both property spellings occupy the same member index; the explicit marker
in `PropertyDecl` additionally prevents an unmatched `$refineprop` from
introducing a member. Refinements retain the written sites, original
declaration and previous refinement. Kconfig substitution and incomplete
editor completion classify the same operand slots as for the public forms.
The public parser remains Python. There is no grouped include parser,
new prelude module, or change to the behavior frontend or generated C ABI.

## Snapshot and validation

The isolated worktree started at Git HEAD
`7bb915c44447ba2796f7244c40974a775820e92e` with integrated CP0–CP4B digest
`9a80e53181074b480cd819528c89f2486129c00ebe2bf4945efbc76107dfd0fe`.
Digest the worktree from the root with:

```sh
git ls-files -m -o --exclude-standard | LC_ALL=C sort -u |
while IFS= read -r path; do shasum -a 256 "$path"; done | shasum -a 256
```

Tests ran on Darwin arm64 with Apple Clang 21.0.0, CMake 4.4.5,
system Python 3.15.2, and the existing `zephyr` pyenv interpreter
(Python 3.12.2 with `pygls`).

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
python3 -B -m unittest discover -s frontends/lizp/tests
PYENV_VERSION=zephyr python3 -B -m unittest discover -s frontends/lizp/tests -v
PYENV_VERSION=zephyr python3 -B -m unittest -v \
  frontends.lizp.tests.test_static_primitives \
  frontends.lizp.tests.test_lsp_kconfig.StaticEditorTests \
  frontends.lizp.tests.test_lsp_kconfig.LspKconfigTests.test_primitive_refinement_completion_and_cross_file_diagnostics
git diff --check
```

All commands exited 0 on the reviewed revision. Release and ASan/UBSan each passed 43 CTest
cases; `lizp_lsp` and `lizp_lsp_composition` were skipped because the
system Python does not have `pygls`. LSP-enabled CTest passed 45/45.
System Python discovery passed 472 with 19 optional LSP skips; discovery
with LSP passed 491/491. Focused tests passed 15/15, including CLI and
stdio location checks and the no-output failure path. The independent C
sample passed 1/1 and reported 1,152 bytes of configured and actual queue
storage. An initial focused run of the new cases failed on test assumptions:
the result field is `schema_names`, a plain `feature` requires
`:compatible` before checking its body, and completion labels omit the
`kconfig.` prefix. The recorded focused command passed after correcting
those expectations.

The intake configure/build/CTest chains used the same LSP Release and
independent C commands above, with `build/cp5a-baseline-host` and
`build/cp5a-baseline-sample` respectively; both chains and the intake C
binary exited 0. The start digest was verified before those commands.
CTest finished after implementation had started and imports live Python
sources, so this run is not an independent immutable intake test pass.
The acceptance baseline is the [CP0 record](lizp-prelude-baseline.md) and
the [cleared CP4B validation](lizp-prelude-cp4b.md).

## Primary review follow-up

Astra found that a missing schema name before `:include` could expose the
putative parent as an expression: expansion could execute a macro there,
substitution could look up a Kconfig key, and completion could suggest
that key. The shared operand walker now leaves the malformed header
alone when an option occupies the name slot, while still charging its
syntax nodes. Both spellings report the bad name at the option. Negative
tests cover lookup, macro invocation, and incomplete completion; the
stdio test also checks that a resolved key in that position has no hover.
Astra also noted that CTest did not run the new primitive unit tests.
They are now included in `lizp_static` as well as discovery.

```sh
printf '($deffeature :include kconfig.NoSuchParent)\n' > build/cp5a/missing-name.lizp
python3 -B tools/lizpc build/cp5a/missing-name.lizp --emit static --no-prelude \
  --kconfig build/cp1/synthetic-on.json --out-dir build/cp5a/invalid-cli
python3 -B tools/lizp_static_build.py --out-dir build/cp5a/invalid-compose --no-prelude \
  --kconfig build/cp1/synthetic-on.json build/cp5a/missing-name.lizp
```

Both compiler commands returned the expected exit 1 at
`missing-name.lizp:1:14` (`:include`) and produced no header.
All regression and parity commands were repeated after the fixes;
the final logs have the `r2-` prefix.

## Generated-output parity

Extract the first shell blocks under *CP0 parity*, *Parity and probes*,
and *CP3 synthetic pair* from the [CP1](lizp-prelude-cp1.md#cp0-parity),
[CP2](lizp-prelude-cp2.md#parity-and-probes), and
[CP3](lizp-prelude-cp3.md#cp3-synthetic-pair) notes respectively into
`build/cp1/parity.sh`, `build/cp2/parity.sh`, and `build/cp3/parity.sh`.

```sh
sh -x build/cp1/parity.sh
sh -x build/cp2/parity.sh
sh -x build/cp3/parity.sh
awk '/^(127|128|129) [a-f0-9]+$/ {print $2 "  build/cp2/schemas-" $1 "/lizp_generated.h"}' \
  experimental/history/lizp-prelude/lizp-prelude-baseline.md | shasum -a 256 -c
```

All exited 0. All ten CP0 hashes and the three schema-count header hashes
matched. The CP2 negative commands for `discard builtins`, `keep templates`,
`unselected builtins`, and `missing-snapshot` each returned the expected
1; the other CP2 probes returned 0. The CP5A commands below ran as
`sh -x build/cp5a/parity.sh` (exit 0, after creating `build/cp5a`).

```sh
set -eu
out=build/cp5a
fixture=spec/fixtures/lizp-prelude-primitive.lizp
for log in on off; do
    case "$log" in on) expected=1;; off) expected=0;; esac
    snapshot=build/cp1/synthetic-$log.json
    python3 -B tools/lizpc "$fixture" --emit static --kconfig "$snapshot" --no-prelude \
        --out-dir "$out/cli-$log"
    python3 -B tools/lizp_static_build.py --out-dir "$out/compose-$log" --no-prelude \
        --kconfig "$snapshot" "$fixture"
    cmp "$out/cli-$log/lizp_generated.h" "build/cp1/direct-$log/lizp_generated.h"
    cmp "$out/cli-$log/lizp_generated.h" "$out/compose-$log/lizp_generated.h"
    cc -std=c11 -pedantic-errors -I"$out/cli-$log" -DEXPECT_LOG="$expected" -x c -fsyntax-only - <<'EOF'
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
for n in 127 128 129; do
    sed 's/(deffeature /($deffeature /' "build/cp2/schemas-$n.lizp" >"$out/schemas-$n.lizp"
    python3 -B tools/lizpc "$out/schemas-$n.lizp" --emit static --no-prelude --out-dir "$out/schemas-$n"
    cmp "$out/schemas-$n/lizp_generated.h" "build/cp2/schemas-$n/lizp_generated.h"
done
cmp build/static-sample/generated/lizp_generated.h build/cp5a-baseline-sample/generated/lizp_generated.h
for f in setup-sample/package.bvmp setup-sample/resources.json std/standalone/package.bvmp std/standalone/resources.json std/vm_resources.json; do
    cmp "build/host/generated/$f" "build/cp5a-baseline-host/generated/$f"
done
```

## Bounded dispatch and resource baseline

The [current accounting policy](../../../spec/lizp-static-metaprogramming.md#limits-and-compatibility-gates)
exempts only the mandatory dispatch of a written direct schema site from
the 128 ordinary rewrite quota. Source and output AST bounds still apply,
as do the shared evaluator work/value budgets and the semantic graph
budgets. CP5A does not implement that exemption: its public name is not a
macro. Direct and primitive tests both fit the exact 3-nodes-per-schema
bound at 127, 128 and 129, fail one node below that bound, and do not spend
any ordinary rewrites, even when the quota is zero.

The retained private script ran as
`PYTHONPATH=. python3 -B build/cp5a-audit/resource-probe.py` (exit 0;
initial harness run exited 1 by reading the renderer output tuple as an
object, before making any measurements). It uses each fixture directly
and with primitive schema heads; `network16` repeats the network fixture
16 times with distinct schemas, nodes and labels. The portable queue is
the staged independent C sample source. The probe also replaces primitive
heads with a user macro that only wraps an already-normalized body:

```lisp
(defstruct probe-shape (name nil :type symbol) (body nil :type list))
(defun probe-lower (d)
  (cons '$deffeature (cons (probe-shape-name d) (probe-shape-body d))))
(defmacro probe-schema (name &body forms)
  (probe-lower (make-probe-shape :name name :body forms)))
```

The probe runs in `programmable` with no prelude and reads the
`_StaticExpansion` counters after traversal. Macro work includes the
probe's three definition forms. The semantic numbers are the reduction
of `_Budget.work` and `_Budget.storage` during `render_prepared` (charged
steps/records, not bytes). Every output matched its direct header.
The probe failed as expected at schema 129 with the default rewrite
quota; the raised 129 quota was measurement-only. The probe measures
record construction and syntax assembly, not the CP5B parser or any
grouped refinement processing.

| Input | Direct / primitive output nodes | Static work / records (all spellings) | Probe dispatches | Probe macro work / value nodes |
|---|---:|---:|---:|---:|
| 127 empty schemas | 381 | 1,524 / 1,524 | 127 | 1,926 / 1,270 |
| 128 empty schemas | 384 | 1,536 / 1,536 | 128 | 1,941 / 1,280 |
| 129 empty schemas | 387 | 1,548 / 1,548 | 129 | 1,956 / 1,290 |
| Network acceptance pair | 71 | 391 / 268 | 2 | 51 / 149 |
| Portable queue composition | 142 | 917 / 718 | 1 | 36 / 169 |
| `network16` stress input | 1,136 | 5,506 / 4,288 | 32 | 501 / 2,384 |

Direct and primitive cases had zero macro work and values in no-prelude
mode. The resource script also ran
`python3 -B tools/lizpc SOURCE --emit static --no-prelude --kconfig build/cp5a-audit/snapshot.json --out-dir DEST`
once for warm-up and ten times with fresh interpreter processes and
output subdirectories per case. Headers were compared on every run.
Median direct/primitive wall times in ms were 168.9/166.3 (127),
160.7/173.0 (128), 166.0/164.8 (129), 182.0/173.4 (network),
181.0/167.8 (queue), and 162.8/156.1 (`network16`). These include interpreter
startup and file I/O; ranges overlapped and do not establish a speedup.
After the review fix, rerun the probe with a fresh output root:

```sh
mkdir -p build/cp5a-audit/r2-resources
sed "s|root = Path('build/cp5a-audit')|root = Path('build/cp5a-audit/r2-resources')|" \
  build/cp5a-audit/resource-probe.py >build/cp5a-audit/r2-resources/resource-probe.py
PYTHONPATH=. python3 -B build/cp5a-audit/r2-resources/resource-probe.py
```

This rerun exited 0, with the same counters, boundary failure and output
hashes. Median direct/primitive times in ms were 163.0/153.1 (127),
149.7/147.8 (128), 148.7/135.3 (129), 158.5/182.5 (network),
184.7/181.2 (queue), and 201.4/197.6 (`network16`).
Do not infer that CP5B will fit the remaining budget: even syntax assembly
can spend a significant share of the 10,000 value nodes on realistic
bodies. Keep the Python parser if CP5B cannot meet the parity and
headroom gates without a reviewed accounting change.

## Skips and retained output

No CP3/CP5B-only live Zephyr adapter, module, real replay, incremental,
QEMU logging, or DK builds were rerun. Synthetic composition and replay
did run. No Twister, physical runs, flashing, target timing, or new target
resource measurements. Private logs and the measurement script are
retained in `build/cp5a-audit/`; generated files remain in their ignored
build directories and are excluded from the integration snapshot. No
cleanup deletion was performed.
