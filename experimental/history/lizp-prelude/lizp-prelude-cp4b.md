# Lizp prelude CP4B validation

CP4B adds immutable host `defstruct` to the compiler prelude and the
`programmable` static tier. The static scalar language, behavior frontend,
BVM, C API, and distributed `defproperties` source are unchanged. There is
no mutation or CP5 schema lowering.

The definition table publishes each operation family together. It preserves
source-order visibility for helpers and slot defaults, including defaults
inherited from a different lexical prefix. Records use compilation-local
type identity, a flattened immutable slot layout and shared immutable
payloads for shallow copying. The evaluator rejects records at each of its
syntax-output boundaries; retained syntax still carries its span, fresh
identity and original Kconfig symbol spelling.

## Intake and commands

Verified isolated `bvm` HEAD `7bb915c44447ba2796f7244c40974a775820e92e`
and integrated CP0–CP4A digest
`a8b4d86df0a32a9998b9861c21fcf87a8cd3cb9bced6396d41f0c56fc56973ef`.
Use the same command to identify the reviewed worktree:

```sh
git ls-files -m -o --exclude-standard | LC_ALL=C sort -u |
while IFS= read -r path; do shasum -a 256 "$path"; done | shasum -a 256
```

Commands ran from the repository root on Darwin arm64 with Apple Clang
21.0.0, CMake 4.4.5, Python 3.15.2 for host builds, and the existing
`zephyr` pyenv (Python 3.12.2, `pygls` 3.0.0) for LSP.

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
PYENV_VERSION=zephyr python3 -B -m unittest discover -s frontends/lizp/tests -v
python3 -B -m unittest frontends.lizp.tests.test_static_structures \
  frontends.lizp.tests.test_static_macros frontends.lizp.tests.test_static_prelude
PYENV_VERSION=zephyr python3 -B -m unittest \
  frontends.lizp.tests.test_lsp_kconfig.LspKconfigTests.test_recorded_structure_tier_and_syntax_location \
  frontends.lizp.tests.test_lsp_kconfig.LspKconfigTests.test_structure_duplicates_report_both_locations_in_cli_and_lsp
git diff --check
```

Release and ASan/UBSan configure, build and CTest exited 0: each passed 43
tests with two skips (`lizp_lsp` and `lizp_lsp_composition`, because system
Python has no `pygls`). LSP-enabled configure, build and CTest exited 0
with 45/45 tests passed. Python discovery with LSP passed 481/481 (exit 0).
The independent C sample configure, build, CTest (1/1) and binary exited 0;
the binary printed 1,152 bytes of configured and actual storage. Focused tests
passed 38/38 (exit 0), and the paired CLI/stdio cases passed 2/2 (exit 0).
`git diff --check` exited 0. An initial focused run (exit 1) still expected CP4A's
rejection of `defstruct`; those assertions now test CP4B tier permissions.
A second focused run (exit 1) compared a `/var` path with its `/private/var`
alias; the test now resolves both diagnostic paths before comparing.

## Primary review follow-up

Astra found that a generated accessor collision, repeated inclusion override
or repeated inherited slot could lose the first definition location or the
precise conflicting slot location. Duplicate definitions now use one
diagnostic convention: the newer occurrence is primary, CLI text identifies
the first occurrence, and LSP retains it as a related location. The paired
CLI/stdio test checks generated names within a family, repeated overrides,
inherited slots, and cross-definition collisions. Follow-up review found
that inherited `make` and `copy` slots could still produce two identical
locations when the descendant accessor collided with its constructor or
copier. These cases now point to the descendant declaration and retain the
original inherited slot as related information; both are covered by the
same CLI/stdio test.
The commands above and the parity checks below were repeated on the revised
implementation; the final rerun logs use the `r4-` prefix.

## CP0–CP3 parity

Copy the first shell block under *CP0 parity* in
[`lizp-prelude-cp1.md`](lizp-prelude-cp1.md#cp0-parity), the first under
*Parity and probes* in [`lizp-prelude-cp2.md`](lizp-prelude-cp2.md#parity-and-probes)
and the block under *CP3 synthetic pair* in
[`lizp-prelude-cp3.md`](lizp-prelude-cp3.md#cp3-synthetic-pair) unchanged:

```sh
mkdir -p build/cp1 build/cp2 build/cp3
sh -x build/cp1/parity.sh
sh -x build/cp2/parity.sh
sh -x build/cp3/parity.sh
awk '/^(127|128|129) [a-f0-9]+$/ {print $2 "  build/cp2/schemas-" $1 "/lizp_generated.h"}' \
  experimental/history/lizp-prelude/lizp-prelude-baseline.md | shasum -a 256 -c
```

All commands exited 0. All ten CP0 digests and all three schema-count
digests matched. In both LOG states, direct, grouped, composed, pinned
replay and primitive headers agreed and passed independent C11 assertions.
The Kconfig ordering and permission probes and the Release/sanitizer
behavior-package and resource comparisons passed.

## Explicit skips and retained output

This checkpoint did not rerun the CP3-only Zephyr adapter, module,
incremental build, real replay, QEMU logging variants or board builds.
System Python discovery without LSP, Twister, physical flashing and target
measurements were not run. Private logs are retained in `build/cp4b-audit/`;
generated host, sample and parity outputs remain in ignored `build/`
directories. No generated output is part of the handoff.
