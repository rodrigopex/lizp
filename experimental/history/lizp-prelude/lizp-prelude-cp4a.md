# Lizp prelude CP4A validation

CP4A adds macro-only static `defun` and the syntax operators documented in
the [metaprogramming contract](../../../spec/lizp-static-metaprogramming.md). It does not
add scalar calls, structures, mutation, or behavior-language changes. The
distributed `defproperties` source and revision are unchanged.

Each macro or helper sees a bounded prefix of its own source's helper
table, not a copy of the table. A helper's prefix includes its own binding.
Local `labels` functions and caller values do not cross into a top-level
helper's body. The prelude and application use separate tables, but all
calls during application expansion charge the same application budget.

## Intake and validation

Isolated `bvm` intake: Git HEAD `7bb915c44447ba2796f7244c40974a775820e92e`,
integrated CP0–CP3 digest
`a6f7538957a026e1d5d99aa67b572d5e14bbbe958c88c7f81125737299f6509c`.
Use the same command for each review snapshot:

```sh
git ls-files -m -o --exclude-standard | LC_ALL=C sort -u |
while IFS= read -r path; do shasum -a 256 "$path"; done | shasum -a 256
```

Commands ran from the repository root, on Darwin arm64 with Apple Clang
21.0.0, CMake 4.4.5, Python 3.15.2 for regular host builds and the existing
`zephyr` pyenv (Python 3.12.2, `pygls` 3.0.0) for the LSP tests.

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
python3 -B -m unittest frontends.lizp.tests.test_static_macros frontends.lizp.tests.test_static_prelude
PYENV_VERSION=zephyr python3 -B -m unittest \
  frontends.lizp.tests.test_lsp_kconfig.LspKconfigTests.test_recorded_helper_tier_and_located_error \
  frontends.lizp.tests.test_lsp_kconfig.LspKconfigTests.test_prelude_helper_error_on_synthetic_list_targets_calling_fragment
git diff --check
```

All final commands exited 0. Host Release and Debug ASan/UBSan passed 43
CTest cases each, with `lizp_lsp` and `lizp_lsp_composition` skipped in each
because system Python does not have `pygls`. LSP-enabled CTest passed 45/45;
Python discovery with LSP passed 470/470. The independent C sample passed
1/1 and printed 1,152 bytes of configured and actual queue storage. The
focused runs passed 29/29 and 2/2. An initial focused run exited 1 because
the test expected a generic reserved-name rejection for `defproperties`;
with the prelude loaded the diagnostic instead names the first definition.
The focused tests now check both that diagnostic and no-prelude reservation.

## Primary review follow-up

- When a prelude helper reports an error on an evaluator-created value,
  such as a rest list or `cdr` result, point at the application invocation
  and retain the failing prelude span as related information. A precise
  application argument span still takes precedence. Check the call range
  against CLI stderr and LSP diagnostics in a multi-fragment composition.
- Use the existing bounded diagnostic renderer for literal macro error
  messages. Test control-character escaping in CLI and LSP and truncation
  after escaping.

The first follow-up LSP test timed out (exit 1) because its composition
record did not enable and pin the copied prelude. The corrected test
records the copied distribution's revision. All host, focused, LSP,
independent C and parity checks repeated successfully after the fixes
(`build/cp4a-audit/r3-*.log`).

## CP0–CP3 parity

Copy the first shell block under *CP0 parity* in
[`lizp-prelude-cp1.md`](lizp-prelude-cp1.md#cp0-parity), the first block under
*Parity and probes* in [`lizp-prelude-cp2.md`](lizp-prelude-cp2.md#parity-and-probes),
and the block under *CP3 synthetic pair* in
[`lizp-prelude-cp3.md`](lizp-prelude-cp3.md#cp3-synthetic-pair) unchanged:

```sh
mkdir -p build/cp1 build/cp2 build/cp3
sh -x build/cp1/parity.sh
sh -x build/cp2/parity.sh
sh -x build/cp3/parity.sh
```

All three scripts exited 0. All ten CP0 baseline digests and the
127/128/129 direct-schema digests matched. Direct/grouped, composed/replayed,
and prelude/primitive header comparisons passed in both LOG states, as did
the independent C11 assertions, Kconfig diagnostic probes, and Release vs
sanitizer behavior package/resource comparisons. CP3 incremental replay
and editor refresh checks also ran in the suites above.

This checkpoint did not repeat the CP3-only Zephyr adapter, production module,
real replay and board/QEMU runs; synthetic checks do not stand in for those
runs. System Python discovery without LSP, Twister, physical flashing,
and target measurements were not run. Private logs remain in ignored
`build/cp4a-audit/`; generated build/parity outputs remain in `build/` for
audit and are not part of the handoff.
