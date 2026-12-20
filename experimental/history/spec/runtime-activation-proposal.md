# Phase 7A proposal: one VM, replaceable behavior

Status: C-provisioned Phase 7A host proof in `core/bvm_vm.h` and
`tests/test_bvm_vm.c`; API and syntax are not frozen. It uses trusted
fixtures, including deliberately invalid fixtures. It does not enable
target loading or change package v1, ISA v0, or the existing
firmware-linked sample APIs. Typed
events, OTA authentication, storage durability, rollback, and state
migration are outside this proof.

The [fixed machine contract proposal](single-entry-input-proposal.md)
supersedes the original multi-entry VM API. Checkpoint **7A.1** now fixes
one `u32` input and one `u32` result at provisioning and admits exactly one
code body. It is implemented and Astra-cleared for host testing.
**7A.2** replaces the temporary named invocation/signature-query
plumbing with staged push/run/pop.
Checkpoint 7A.3 implements proposed frontend generation; primary Astra review is cleared.

## Machine declaration

`(vm …)` is a proposed build-time declaration for machine configuration.
The machine explicitly implements a shared VM trait that defines its exposed
natives and fixed input/result types. The behavior requires that trait and
supplies one code body and initial state.
A separately compiled behavior is still a `.bvmp`; it cannot change the
VM's configuration. The current portable host spelling is documented in the
[frontend README](../../../frontends/lizp/README.md#trait-backed-machine-generation).
C `bvm_vm_config.signature` remains the underlying contract declaration.
The earlier sketches below are illustrative, not accepted spellings.

```lisp
(vm my-vm :stack-cells 12
  (native ...))

(vm my-vm2
  (native ...)
  (behavior a ...))

(vm fixed-vm :sealed t
  (native ...)
  (behavior a ...))
```

| Form | Initial behavior | Can be replaced? |
|---|---|---|
| Empty | None. Running before a successful load reports `NO_PROGRAM`. | Yes |
| Preloaded | Firmware supplies an initial behavior. No application-level `load` call is required, but a verified runtime must admit it before the first execution. Failed initial admission leaves the VM empty and reports the failure. | Yes |
| Sealed (`:sealed t`) | An initial behavior is required and independently admitted on the host. This checkpoint adds no trusted target path. | No |

Preloading and sealing are independent. Capacity may be derived from a
preloaded behavior when not specified. That is not a seal: future
behaviors are still eligible if they fit all reserved resources.
`stack-cells` counts 32-bit cells, not bytes. Sealing forbids replacement;
it is not itself a bytecode verification policy or a reason to omit the
verifier for other, reloadable VMs in the same firmware.

Prove the empty and preloaded lifecycles with C configuration first.
Frontend syntax and code generation follow the host proof; the existing
trusted embedded path remains separate.

## What a behavior contains and does

A behavior is a policy the caller can run. Its one body accepts and returns
the machine's declared types. It can read or change persistent variables,
call private Lizp helpers, and call natives exposed by the machine.
Nothing runs just because a behavior is loaded. A behavior does not own a
thread or subscribe to events. Input values and any command meanings
belong to the application, not the VM framework.

The compiled `.bvmp` contains bytecode, entry IDs and signatures, slot
types and initial values, the native imports actually used, and claims for
stack depth and fuel. The behavior object holds those package bytes, not
the changing state: live state and results reside in the
VM's execution buffers. On replacement, state starts from the new
behavior's declared initial values.

## What stays fixed and who owns storage

The caller provisions one noncopyable VM. Firmware fixes its interface
identity, input/result signature, native bindings, and resource ceilings. A package can use a
subset of the VM's natives; it cannot add bindings or grant itself access.
In the proposed `(vm … :implements TRAIT)` form, selecting the trait exposes its natives;
there is no redundant source-level `grant`. Generate the corresponding
authorized native IDs rather than changing the package authorization model.

Multiple VMs may explicitly select the same firmware-owned native
definitions. Share immutable descriptors and C wrapper code where their
bindings are identical. Each VM still selects its own exposed set. Trusted
C binds any per-instance native context; sharing a definition does not
make mutable native context or VM execution state shared by default. No
runtime discovery or automatic exposure of every linked native. Grouping
and selection syntax are deferred; the host proof can reuse C descriptors
directly.

The verified operand stack requirement of the one body has
to fit the reserved stack. Data, binding,
package, and verification scratch capacities also have to fit.

## Fixed machine contract and verification

The VM's signature is mandatory even when initially empty. Checkpoint
7A.1 supports exactly one `u32` input and one `u32` result. A replacement
cannot change counts or types; same-width `bool`, `i32` and `u32` are
not interchangeable. There must be exactly one body. These mismatches
are `INTERFACE` failures after framing and before capacity/code checks.

The existing package-v1 verifier matches an exact firmware-owned entry
list. That path is unchanged, including multi-entry admission. The host
machine path reuses the same framing, fingerprint, capacity and code
analysis machinery, rather than retaining unrestricted behavior-owned
entry admission. Compare the one body's signature with the provisioned
signature. For the v1 fingerprint, hash its internal wire ID and profile,
the matched machine signature, and imported descriptors from the
machine's matching native registry. Independently verify code, stack shape,
profile and exact stack/fuel claims in the existing diagnostic order.
Only thread-profile bodies are supported in this host proof. The wire
ID is not an application contract; v1 requires a nonzero ID for a body
with arguments. The fingerprint grants no permission and authenticates
nothing.

The behavior object supplies the package byte buffer and its used length.
A writable behavior also has a capacity that constrains whoever fills it.
The VM keeps a reference to its active behavior; it neither embeds the
program buffer nor copies its bytes. To prepare a replacement without
disturbing the active behavior, the caller fills a different buffer.
The VM snapshots the span descriptor; it does not retain a pointer to
it. Once submitted, the used bytes must remain live and unchanged until
the load is rejected or, if accepted, until the behavior is released
after replacement or VM teardown. This is an
ownership contract with trusted C; `const` alone does not enforce it. A
writable behavior loaned to one VM is not shared in this proof.

The VM uses one operand stack, one data buffer, and one live execution
instance. It needs separate active and candidate verified views and
resolved binding tables at stable addresses so a failed attempt cannot
overwrite active bindings. Scratch is reusable and not retained after
verification. Report caller-owned active and candidate program buffers,
VM metadata, execution storage, and verifier scratch separately. There
is no rollback guarantee.

## Load and activation

`load` takes a reference to a filled behavior object, not a running
instance. Reject a load on a sealed or busy VM before touching candidate
metadata. The caller must serialize loads, invocations, and result
access; the busy check prevents reentry from within a native callback
and is not a lock.

1. Check the candidate's byte span and resource limit. Its bytes must be
   disjoint from VM-owned writable storage and must not overlap the
   active behavior's bytes. The loader does not write to either behavior
   buffer.
2. Independently verify the exact candidate bytes in place using the fixed
   authority, candidate view and binding table, shared stack and data
   capacities, and scratch. Verification must not write the execution
   stack or data. Keep the verifier's rejection reason available to the
   caller.
3. Once the candidate has passed all fallible checks, retire the old view
   and initialize the candidate's data from its declared initializers.
   Activate the candidate and clear staged input and old results. After success the old
   behavior is no longer referenced and its buffer may be refilled.
   This step runs no bytecode or natives. Do not copy a verified view to
   a different address or create two live execution instances over the
   shared buffers. Keep all steps after the first write to live data
   non-failing.

An empty VM cannot run. A rejected load leaves the active program,
persistent data, staged input, and unread results unchanged. It does not retain the
candidate; its metadata and scratch may be overwritten. Successful
replacement always resets behavior state, including when the candidate
contains the same bytes in a different buffer. It does not undo native
side effects from earlier executions. There is no forced stop: a
synchronous invocation returns before a new behavior can be activated.

## Invocation and results

The 7A.2 API runs the machine without an entry selector. The caller supplies the
actual context; begin with thread-context entries and calls only in the
host proof. Neither a VM declaration nor a package can reclassify an
unsafe call site as safe.
Use the existing verified executor rather than the raw test executor.
The internal wire ID is resolved from the sole independently verified body;
it is not a default-entry selector or a fallback.
Execution status is separate from result values.

Keep the successful `u32` result in the operand stack and interpret it using
the matched signature, not runtime type tags. An incorrect typed pop or an
empty result stack does not consume anything. Mixed results and `void`
remain covered by legacy package tests, not admitted by this machine.
A successful first push invalidates old results. Wrong/extra pushes and
missing-input runs preserve pending state and results. Rejected context
is preflight and preserves input because execution did not begin. Actual
execution consumes input even on fault; faults publish no results. A
successful load clears input and results and resets persistent state.
Busy rejection and failed loads preserve them. Legacy package invocation
invalidation semantics remain unchanged. Do not expose a borrowed result
pointer in this API.

The 7A.2 host proof uses `bvm_vm_init` with an optional initial `bvm_behavior_image`,
`bvm_vm_load` for replacement, `bvm_vm_push_u32`, selector-free `bvm_vm_run`,
and typed `bvm_vm_pop_*` functions. Typed bool/i32 pushes diagnose a wrong
input type; they do not admit other contracts. There is one operand stack,
no argument buffer and no argument copy in the machine execution path.
`bvm_vm_deinit` releases the active buffer
loan. `bvm_run` remains the internal instruction interpreter.

## Acceptance tests

- Start empty and show that execution reports `NO_PROGRAM`. Load one
  independently assembled fixture, advance its persistent state, and
  replace it with a second compatible fixture without rebuilding the
  runner. Observe the new code and initial state. Refill the released old
  buffer and load it again. Include a fixture at the reserved capacity.
- Start a preloaded, reloadable VM with an admitted initial behavior and
  run it without an application load. Replace it successfully. Check that
  failed initial admission leaves no runnable program and that a sealed
  configuration rejects replacement.
- Admit a package that uses fewer than the exposed natives. Reuse native
  definitions in two VMs and check that each can call only its selected
  bindings and retains independent execution state. Accept replacements
  with different code, initial state, native subsets and internal wire IDs,
  but the same machine signature and one body. Reject a truncated
  package, malformed entries or control flow, incompatible native
  imports, a native not exposed by that VM, and insufficient program,
  execution, or verifier storage. After each rejected load, observe the
  old behavior, its prior state, and its unread results.
- From a native callback, attempt a load and assert `BUSY` without
  overwriting candidate metadata or disturbing the active call. Check that
  an accepted view refers to the caller's buffer without copying the
  package, that the loader never writes the behavior bytes, and that an
  overlapping candidate is rejected.
- Reject input/output type and arity mismatches and multiple bodies on
  both preload and replacement. Verify each otherwise-valid incompatible
  fixture independently passes legacy exact-entry admission under its
  own authority. Check non-consuming typed-pop mismatch, execution faults,
  and invalidation on the next successful push or load. Keep legacy
  mixed-result/void and embedded behavior regressions passing.

The Phase 7B target gate remains separate: an update transport must
authenticate and authorize the candidate and define replay and power-loss
handling. Bytecode verification alone does not authenticate an update.

## Reproduce the host proof

### Checkpoint 7A.3 generated-machine host evidence

On Darwin arm64, Apple Clang 21.0.0 and Python 3.15.2, the complete Release
and ASan/UBSan CTest suites passed **22/22** each, with no failures or skips.
Frontend unittest discovery passed **111/111**. `git diff --check` passed.
Primary Astra review cleared the final material candidate, including all
review follow-ups; the final integrated Grok gate is separate.
The [Astra review](delta://thread/ksQQqtHdZbh3R4W859yDncoyl5LOAF47tJIBxBAYBxVFZNZNVJ81ozhe_-ms)
verified the 26-file candidate manifest SHA-256
`53fd1e2b87b8b652a7c450c92aabec19a318e9cf21c74610aab73b1d71db27fc`
on base `cb8dc95648b12baaa6415998f61125b83388131b`.
Subsequent edits only record this clearance in the plan and proposals.

```sh
cmake -S . -B build/7a3-sol-release-20261216-c84e-r2 -DCMAKE_BUILD_TYPE=Release
cmake --build build/7a3-sol-release-20261216-c84e-r2 --parallel
ctest --test-dir build/7a3-sol-release-20261216-c84e-r2 --output-on-failure
cmake -S . -B build/7a3-sol-sanitized-20261216-c84e-r2 \
  -DCMAKE_BUILD_TYPE=Debug -DBVM_SANITIZERS=ON
cmake --build build/7a3-sol-sanitized-20261216-c84e-r2 --parallel
ctest --test-dir build/7a3-sol-sanitized-20261216-c84e-r2 --output-on-failure
python3 -B -m unittest discover -s frontends/lizp/tests
git diff --check
```

The generated-machine C proof uses no handwritten config, descriptors or
execution buffers. One caller observes input 40 produce 41 from the preload
and 42 from the separately compiled replacement. An empty VM admits the same
replacement; the inferred sealed preload runs but rejects replacement.
Independent wire fixtures reject an unexposed native, a same-width wrong
return type and excess data capacity, preserving staged input and the active
behavior. Generated immutable preload bytes and caller-owned replacement
bytes remain separate from fixed execution backing.

The reloadable demo reserves 4 stack cells, 8 data cells, two banks of one
binding pointer each, and 512 scratch bytes. Its package ceiling is 512 bytes
and fuel ceiling 64; the preload itself is 104 bytes. The sealed fixture
infers 1 stack cell, 1 data cell, two banks of one binding pointer each,
41 scratch bytes, 89 package bytes and 4 fuel units. These are host fixture
capacities and byte sizes, not target RAM/flash measurements.

Implementation iterations found and fixed a parallel-build directory creation
race and corrected the new test's expected unknown-native diagnostic to the
existing `INTERFACE` rule. Astra's first review identified public-name
collisions, reconstructed diagnostic locations, an internal entry spelling
colliding with private declarations, and a compound native-exposure negative
fixture. The revised candidate uses disjoint object/initializer namespaces,
existing syntax nodes with retained source spans, a collision-free internal
entry name, and a matched-effect negative plus an allowed-native positive
control. Tests now retain one-short/exact/one-above replacement checks for
every resource dimension, macro provenance and the `demo`/`demo_init` pair.
Follow-up review moved reserved-native-prefix validation into the shared
machine reader, strengthened the stack boundary fixture to require two cells,
and restored legacy sorted, lazy text reading. Regressions cover both CLI
workflows' shared validation and insertion-order-independent diagnostics.
The final suites above passed in fresh `-r2` directories after those fixes.
Earlier iterative build directories also remain cleanup candidates; none was
deleted. No target build, activation or OTA was run for this checkpoint.

```sh
cmake -S . -B build/phase7a-host -DCMAKE_BUILD_TYPE=Release
cmake --build build/phase7a-host --parallel
ctest --test-dir build/phase7a-host --output-on-failure
```

The `vm_activation` test loads independently assembled package-v1
fixtures. Its replacement scenario reserves the following storage on
arm64 macOS (these are object sizes and fixture capacities, not firmware
measurements or minimum sizes):

| Storage | Bytes |
|---|---:|
| Caller-owned initial image buffer (93 B of package bytes plus overlap-test padding) | 95 |
| Caller-owned candidate image buffer | 101 |
| VM and both view descriptors (`sizeof(struct bvm_vm)`, 7A.2 layout) | 200 |
| Separate VM configuration descriptor | 128 |
| Two resolved binding banks | 16 |
| Shared operand stack and data | 16 |
| Reusable verifier scratch | 256 |

The two program buffers exchange roles after activation. No additional
program copy, rollback buffer or heap is used. Native descriptors and the
platform's C call stack are separate.

### Checkpoint 7A.2 host evidence

On Darwin arm64 with Apple Clang 21.0.0 and Python 3.15.2, both complete
sequences exited 0: Release CTest **20/20** and ASan/UBSan CTest **20/20**,
no failures or skipped tests.

```sh
cmake -S . -B build/7a2-sol-release-20261218-f31c -DCMAKE_BUILD_TYPE=Release
cmake --build build/7a2-sol-release-20261218-f31c --parallel
ctest --test-dir build/7a2-sol-release-20261218-f31c --output-on-failure
cmake -S . -B build/7a2-sol-sanitized-20261218-f31c \
  -DCMAKE_BUILD_TYPE=Debug -DBVM_SANITIZERS=ON
cmake --build build/7a2-sol-sanitized-20261218-f31c --parallel
ctest --test-dir build/7a2-sol-sanitized-20261218-f31c --output-on-failure
```

The machine tests cover `0`, `123` and `UINT32_MAX` through an echo body,
input-sensitive native execution, missing/wrong/extra input, wrong/NULL
pops, context rejection preserving staged input and unread results,
successful replacement clearing input/results, and all admission-negative
fixtures preserving both lifecycle states. Busy callbacks reject typed
pushes as well as run/load/pop/init/deinit. Native faults and effect
mismatches consume input, publish no result, preserve earlier native
effects, and allow a fresh push/run. Sealed rejection preserves both
staged input and unread results. Earlier firmware-linked/package regressions
are included; target activation, frontend generation and OTA were not run
or implemented.

### Checkpoint 7A.1 host evidence

On Darwin arm64 with Apple Clang 21.0.0, CMake 4.4.5 and Python 3.15.2,
both sequences below exited 0: Release CTest **20/20** and
ASan/UBSan CTest **20/20**, no failures or skipped tests.

```sh
cmake -S . -B build/7a1-sol-release-20261218-a91f -DCMAKE_BUILD_TYPE=Release
cmake --build build/7a1-sol-release-20261218-a91f --parallel
ctest --test-dir build/7a1-sol-release-20261218-a91f --output-on-failure
cmake -S . -B build/7a1-sol-sanitized-20261218-a91f \
  -DCMAKE_BUILD_TYPE=Debug -DBVM_SANITIZERS=ON
cmake --build build/7a1-sol-sanitized-20261218-a91f --parallel
ctest --test-dir build/7a1-sol-sanitized-20261218-a91f --output-on-failure
```

The initial body ignores its input token and increments state from 5.
The replacement ignores the same token and doubles state twice from 90.
They have different bytecode, initial state, native subsets and wire IDs,
but the same provisioned input/result types. A 70-byte exact scratch quota,
one stack cell, seven fuel units and the 101-byte package ceiling admit
the replacement. Independent exact-entry checks accept all nine
otherwise-valid contract-negative fixtures under their own authorities.
Compound failures pin framing before machine compatibility, compatibility
before code, and code before thread-profile policy. Rejected loads
preserve the active image/view, binding bank, state and unread result.
Forged machine-compatible fingerprints over incompatible input, result,
and arity descriptors still fail explicit signature comparison.
Oversized preloads overlapping the VM object reject as caller arguments
without writing the image; disjoint oversized preloads retain normal
capacity rejection and initialized-empty semantics.
Staged input is not implemented or tested until 7A.2.

These are host-only trusted-fixture results, not OTA authentication,
target activation, or target resource measurements. The following
controller evidence is inherited from the earlier activation proof and
was **not rerun for 7A.1**.

The existing three-way Zephyr controller benchmark is a regression check
for the firmware-linked paths, not a target activation proof. On
`qemu_cortex_m3` with Zephyr v4.5.0 and SDK 1.0.1, all three images still
matched both golden traces. The shared verifier change added 116 B of
linked flash to the target-verified controller versus its documented
Minimal libc baseline; static RAM was unchanged for all three images.
