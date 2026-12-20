# BVM / Lizp — archived implementation plan

This is the historical sequence of milestones, not the current backlog.
Consult [PROJECT.md](../../PROJECT.md) for v0.1.0. Commands below refer
to the tree at each recorded revision.

Work incrementally, with an executable artifact at each milestone. Do not start the full compiler or Zephyr integration before validating the portable VM contract. Each phase ends with a reproducible test report and explicit unresolved items. No estimated calendar dates; phases are dependency ordered, not promises.

## Current phase

**Part 1 is complete. Phase 5 — a single typed borrowed event — is next.** Phase 0 is complete
and Phase 1 closed as a **host-only** milestone in `65a7741`, with review fixes
in `3766250`. Both commits are on `origin/main`. Phase 2A froze the
[package v1 contract](../../spec/package-v1.md) over the unchanged ISA v0.
Phase 2B implemented the Python analyzer and independent C verifier.
Phase 2C validated admission and resource bounds on the host and cleared
both milestone reviews. Phase 3A delivered the production reader and
bounded macro frontend, Phase 3B delivered scalar resolution and lowering,
and Phase 3C proved deterministic package output and execution on the host.
The compiler follows the
[Lizp language design](PROJECT.md#12-language-design-namespaces-references-and-configuration)
and [type-system decisions](TYPE_SYSTEM.md), without extending the frozen
package. External loading is not enabled.

Phase 4 closed **Part 1: validate BVM** after Astra cleared the host and
[scalar Zephyr/QEMU proofs](#part-1-zephyr-execution-evidence--2026-12-14).
Part 1 did not include Zbus. Part 2 starts with an explicit C callback in
Phase 5, then adds Zbus in Phase 6. The upstream static feature configuration
design at `108b23b` remains deferred and does not change either gate.

The MVP samples use generated `struct bvm_behavior` instances before Phase 5.
C calls `bvm_exec_inst()` for the default entry or `bvm_exec_inst_entry()` with
a generated selector for a named entry with no arguments. Target-verified
instances verify on first use; trusted embedded instances are checked and
provisioned at build time. Raw execution and direct invocation of prepared
entries are not application APIs. This changes neither the ISA nor the
package format and does not introduce event binding.

The [controller benchmark](../performance/samples/zephyr/controller/README.md) also has an
opt-in trusted embedded build. Its build-checked code is linked into the
firmware, and it does not accept separate packages. Target verification is
still the default. The benchmark does not close or replace the independent
replacement gates in Phase 7.

### MVP authoring simplification

Native-library follow-up checkpoint 3 is a **documentation-only decision
draft**, not a new phase closure: see the
[`zephyr` admission and format-binding proposal](spec/zephyr-effects-proposal.md).
The proposed public namespace is `zephyr`, superseding older design examples
named `kernel`; no automatic alias or shipped library is implied. Scalar `std`
is unchanged. Direct `msleep` is the user-selected API under explicit
trait/firmware authority; its smallest versioned opt-in contract still needs
concrete specification approval before wrapper work. Recommend a nonfatal
emitted-call warning about suspending the caller and keeping the VM busy,
not a compiler ban on authorized opt-in calls. A warning does not change
package-v1 rejection of blocking imports. Yield and literal printk remain
conditional on configuration-specific evidence and review. Caller-owned
timing remains an application alternative.

The first authoring change lets firmware-linked builds omit `entry-abi`
for a behavior with only a default entry. The compiler derives the
signature and fuel bound, using entry ID `0` and thread context. Named
entries and standalone packages keep explicit contracts. This does not
change package v1, the VM, or the firmware's verification mode.

The second authoring change lets trusted embedded builds omit native IDs
and grant lists. The generated bindings are limited to declared imports.
Target-verified and standalone package builds keep explicit IDs and their
existing authorization rules. No deployment default changes.

The third authoring change makes firmware-linked `instance` output the
`lizpc` default. The build supplies `--embedded-instance` and `--declarations`.
Standalone packages still use explicit `--emit package`; its legacy use
with `--embedded-instance` remains supported. Raw test output requires
`--emit raw`. The firmware still selects its verification mode separately.

#### MVP simplification — integrated validation

Host Release and ASan/UBSan passed 19/19 CTest checks each. Frontend
unittest discovery passed 96/96. The host setup sample printed
`Sampling period: 1000 ms`.

On `qemu_cortex_m3` (Zephyr v4.5.0, SDK 1.0.1), trusted embedded Hello World
and the calculator printed their documented output. Both target-verified
counter variants produced the expected shared and separate sequences. The
target-verified [setup Ztest](../../tests/zephyr/setup/README.md) passed 1/1.

The [three controller builds](../performance/samples/zephyr/controller/README.md) matched
both golden traces. Whole-image flash, static RAM, and first/steady worker
stack watermarks all matched the recorded baseline (0 B difference on
each metric). The test also checked byte-for-byte package parity between the
two BVM builds and confirmed the trusted ELF excludes package, SHA-256,
and raw execution symbols. These are emulator results, not hardware
timing measurements or worst-case stack bounds.

Astra 6.3 and Grok 4.7 cleared the integrated authoring changes. The
trusted ELF symbol result applies to the tested Zephyr builds: package and
SHA-256 sources are omitted, while the unreferenced raw test executor is
discarded at link time.

## Roadmap and review policy

The roadmap has two parts. **Part 1 (Phases 0–4)** validates BVM with one
verified scalar configuration behavior on Zephyr. **Part 2 (Phases 5–10)**
first makes BVM useful for one typed Zbus policy, then adds verified
replacement in stages and hardens the capabilities selected for release.
Phase numbers and review assignments are retained. Optional integrations
and deferred expansions do not block either part's initial proof.

The [architecture update on main](https://github.com/rodrigopex/bvm/blob/5b0d997b074b378ae0985139805bfc28680ac607/PROJECT.md)
makes verified bytecode-only OTA replacement a first-class goal. Phase 2
defines the deployment package boundary, Phase 4 proves static provisioning
in ordinary C, and Phase 7 proves replacement before adding loops and
blocking coordination. The later [language and target decision](PROJECT.md#12-language-design-namespaces-references-and-configuration)
keeps the core host-testable and makes Zephyr the only planned firmware
target. The static configuration backend is deferred unless a concrete
Zephyr use case justifies it. It is not required for runtime configuration,
Zbus, OTA, or the BVM release.

Use the following implementation and review assignments. `Sol` is
`openai-subscribed/gpt-6.2-sol`, `Luna` is `openai-subscribed/gpt-6-luna`,
`Astra` is `openai-subscribed/gpt-6.3-astra`, and `Grok` is
`x_ai-subscribed/grok-4.7`. Astra owns the primary review and revision
loop. Use Grok for an independent second review only at the named
milestones. A dash means no second review is required.

| Phase or checkpoint | Execution model / effort, in order | Primary: Astra | Second: Grok |
|---|---|---|---|
| 0 and 1 (already complete) | Luna `medium`: assemble the existing evidence per phase | `high` per retrospective; reopen only for a confirmed defect | — |
| 2A — package and resource contract | Sol `xhigh`: specify package semantics and hand-authored wire and rejection cases | `xhigh` before freezing | `xhigh` before freezing the public wire contract |
| 2B — independent verification | Luna `high`: Python CFG analysis; Sol `xhigh`: independent C verifier and verify-before-execute integration | `xhigh` on the integrated change | —; covered by 2C |
| 2C — evidence and closeout | Luna `high`: golden, boundary and differential tests; Sol `high`: verify the admission gate and resource report | `xhigh` | `xhigh` on verifier, admission and test evidence |
| 3A — production frontend foundation | Luna `high`: reader, source spans and bounded macros | `high` | — |
| 3B — name resolution and typed lowering | Sol `xhigh`: file-scoped namespace resolution, v1 subset of `TYPE_SYSTEM.md`, and typed lowering | `xhigh` | — |
| 3C — package output and end-to-end host proof | Luna `high`: deterministic output and evaluator comparisons | `xhigh` on the integrated phase | — |
| 4 — native configuration | Sol `high`: manifest, wrapper contract and C provisioning; Luna `high`: wrappers, samples and portable-first build integration | `high` | — |
| 5 — typed messages and events | Sol `xhigh`: descriptors, target layout and borrowed lifetimes; Luna `high`: adapters, wrappers and direct C tests | `xhigh` | — |
| 6 — Zbus integration | Sol `xhigh`: context, locking and bounded deferral; Luna `high`: samples, concurrency tests and measurements | `xhigh` | — |
| 7A — host replacement | Sol `xhigh`: define activation, compatibility and state contract, then implement it after design approval; Luna `high`: transition and failure-path tests | `xhigh` before implementation and on each checkpoint | `xhigh` once on the integrated fixed-machine milestone |
| 7B — bytecode-only OTA | Sol `xhigh`: define trust policy and target admission/activation, then implement them after design approval; Luna `high`: target update workflow and rejection tests | `xhigh` before implementation and at closeout | `xhigh` at closeout on trust, activation and target evidence |
| 8 — bounded coordination | Sol `xhigh`: loop bounds, fuel, waits and cancellation; Luna `high`: macros, adapters and tests, including replacement during and after native waits | `xhigh` | — |
| 9 — optional Zephlets plugin | Luna `high`: inspect integrations, build the external adapter and test with and without it | `high` | — |
| 10 — hardening and release | Sol `xhigh`: audit correctness and resource bounds; Luna `high`: reproduce builds, expand coverage and document supported configurations | `xhigh` | `xhigh` before release on supported configurations and claims |
| S1–S3 — optional static configuration | See the independent track below | See the independent track below | — |

Give each read-only reviewer the exact revision or diff, applicable
contract, and reproducible test evidence. Fix each finding and add a
regression case where applicable, or document why it does not apply and
get the reviewer's agreement. Rerun affected checks. Astra re-reviews the
updated result; at a two-review milestone, Grok also rechecks its findings
and material changes in its assigned scope, not every routine iteration.
Usually send Grok the Astra-cleared candidate. An in-flight Grok review can
count if it covers that candidate and any material follow-up changes.
No phase closes and no dependent phase starts with open findings or a
missing required review in its prerequisite gate. If a required reviewer
is unavailable, only the gates that require that reviewer wait.

Prefix subthread titles with the phase, model and effort, for example
`Phase 2A (Astra-6.3, xhigh): Review the package contract` or
`Phase 3 (Sol-6.2, xhigh): Define typed lowering`.

## Phase 0 — Preserve evidence and establish baseline

The retained baseline is [`lizp-macro-experiment/`](../lizp-macro-experiment/README.md) at commit `eeee879`. It includes the Python implementation, fixtures, test runner and comparison report. The SBCL lane was removed before that commit; paired reproduction is not available from the current tree and is not a gate for the Python path.

- From `lizp-macro-experiment/`, run `PYTHONDONTWRITEBYTECODE=1 python3 tests/run.py`. The retained baseline passed all 39 Python cases: 21 built-ins, 12 templates and 6 programmable. This is host evidence only; see the [archived report](../lizp-macro-experiment/REPORT.md) for the earlier paired results and measurements.
- Retain the baseline in Git and leave the production migration and review of the reusable reader, macro tiers, fresh identifiers and evaluator to Phase 3.

**Gate met:** the Python baseline is reproducible and the original comparison is documented with its limits. The prototype does not establish the VM instruction encoding or runtime semantics.

## Phase 1 — ISA, assembler and portable C VM

1. Freeze the [ISA and host execution contract](../../spec/isa-v0.md). Keep an opcode/operand table in JSON and check the committed C header against it. Defer the package format, entry descriptors, typed verification and execution profiles to Phase 2.
2. Add a Python assembler/disassembler with deterministic labels and output, independently exercised by wire-format goldens and rejection tests. Add a C11 interpreter with caller-owned buffers, checked stack/data access, a frame-scoped native ABI and explicit faults.
3. Compile an assembled, embedded counter fixture into a host sample. Test exact outputs and stack effects, branches, persistent state, instance isolation and faults. Run the host build with warnings and with sanitizers where supported; record capacities and toolchain evidence.

**Gate:** assemble-disassemble-assemble round trip; exact instruction/stack traces and expected outputs; invalid opcode/operand/branch, bounds and native fault tests; no dynamic allocation in core; host sample builds and runs. Until the independent verifier exists, run only trusted host fixtures, including deliberately malformed test vectors. Do not expose a deployment path for unverified programs.

### Phase 1 validation — 2026-12-12

Working-tree implementation based on `ce35d84`; Darwin arm64, Apple Clang
21.0.0, CMake 4.4.5, Python 3.15.2. All command sequences exited 0.

- `cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release && cmake --build build/host && ctest --test-dir build/host --output-on-failure`: 4/4 passed, none skipped (ISA header, assembler, runtime, embedded counter).
- `cmake -S . -B build/sanitized -DCMAKE_BUILD_TYPE=Debug -DBVM_SANITIZERS=ON && cmake --build build/sanitized && ctest --test-dir build/sanitized --output-on-failure`: 4/4 passed, none skipped, with ASan and UBSan.
- `./build/host/bvm_counter`: independent persistent counters, both branch outcomes and checked addition overflow. The runtime test checks exact stack/data checkpoints and native frame order, busy rejection, and fault cleanup.
- The original README CLI round trip, through `cmp`, matched all 49 bytes of the counter image. The sample reserves 12 B of operand cells and 4 B of persistent state per instance, excluding instance metadata, code, bindings and native C stack.
- `cmake -S . -B build/core-only -DBUILD_TESTING=OFF && cmake --build build/core-only`: built the library without Python discovery. The sandbox blocked a temporary Xcode cache write during clean archive builds; the archive step still succeeded. `nm -u build/host/libbvm.a` showed no undefined symbols in the release core object.
- `cd lizp-macro-experiment && PYTHONDONTWRITEBYTECODE=1 python3 tests/run.py`: 39/39 retained Python cases passed, none skipped.

No BVM firmware build, board execution, or target flash/RAM/stack/latency
measurements. The Phase 1 gate is met for the host milestone only.

Review follow-up: regression tests now pin the VM size and forward-branch
boundaries. They also pin an intentional Phase 1 difference: disassembly
rejects a branch into an operand regardless of whether the VM would take it.
The independent verifier must validate every branch target, including those
not taken in a particular execution. C review cleanups do not change the ISA
or establish MISRA compliance.

On `3766250`, the Release and ASan/UBSan host suites passed 4/4 checks each.
`PYENV_VERSION=zephyr python3 -B zephyr-test/test_setup.py` passed four offline
bootstrap checks. The earlier Zephyr v4.5.0 `qemu_cortex_m3` Hello World smoke
build produced an ELF with minimal libc; the Twister run stopped before QEMU
with `AF_UNIX path too long`. Retry Twister with a shorter temporary
directory before claiming emulator results. Neither smoke check executes BVM.

## Phase 2 — Independent verifier and resource contract

1. **2A — contract.** Document and freeze the package header, versioning, entry metadata,
   slot and native types, interface fingerprint, and units for capacities
   and scratch. Define which metadata is trusted and which claims are
   recomputed. Specify default/missing entry behavior, native effects and
   execution profiles, fuel, and fault cleanup. Keep the existing eight v0
   opcodes and forward-only subset unless a separate decision justifies a
   change. Stack-depth analysis is not a termination check.
   Define stable numeric identities, the boundary with firmware-owned
   capabilities and capacities, and the lifetime of verified bytes and
   bindings. Keep transport, authentication, and activation out of 2A.
   **Closed.** The [package and resource contract](../../spec/package-v1.md) and
   [hand-authored vectors](spec/package-v1-vectors.md) cleared independent
   Astra 6.3 and Grok 4.7 reviews at `xhigh`. The project owner approved
   exact public entry matching, scalar nonblocking non-ISR execution, and
   the portable scratch quota, with target RAM evidence deferred until
   target support is claimed. Fixture bytes, fingerprints and quotas were
   reproduced, and the Release host suite passed 4/4; no packaged verifier
   or target execution was validated at this gate.
2. **2B — implementation.** Implement the host CFG stack/type analysis and the independent portable C
   verifier. Decode the whole instruction stream and validate all branch
   targets, even untaken ones; check offsets and lengths with overflow-safe
   arithmetic. Verify entry points, native IDs and signatures, stack effects
   and merge shapes, profile restrictions, and resource limits with bounded
   caller-supplied scratch. Reject before execution. **Closed.** The integrated
   implementation and fixes cleared Astra 6.3 review at `xhigh`. Release and
   ASan/UBSan host CTest suites each passed 6/6, and the standalone C core
   built without Python discovery.
3. **2C — validation.** Test valid packages at exact capacity, insufficient capacity for otherwise
   valid packages, and malformed or incompatible packages. Add differential
   host/target-analysis tests and fuzz/property tests where practical.
   Isolate an incompatible join from a bad `HALT` result shape in separate
   conformance cases. Exercise heterogeneous native argument order and
   rejection of an unused `MAY_BLOCK` import independently.
   Check that verification neither
   allocates nor permits out-of-bounds access or unchecked native dispatch.
   Keep the host suite as the gate; any later Zephyr test adapter must reuse
   the portable contracts without adding a core dependency. **Closed.**
   Astra 6.3 and Grok 4.7 independently cleared the host gate at `xhigh`,
   after evidence findings were resolved. See validation below.

**Gate:** independently rejects corrupted package, signature/ABI mismatch, too-small stack/data/scratch, branch into operand, stack underflow/merge mismatch and disallowed effects; accepts valid sample at exact capacity; deterministic fault codes. Report verifier scratch separately. Keep deployment update admission disabled until the authentication and verification checks in 7B are validated.

### Phase 2C host validation and resources — 2026-12-13

Validation was run on the integrated Phase 2 working tree based on
`c44bc6a`, on Darwin arm64, macOS 27.2.1, Apple Clang 21.0.0, SDK 27.2,
CMake 4.4.5 and Python 3.15.2. These are host results, not target budgets.
The wire package size includes the code.

| Resource | Counter | Named-only |
|---|---:|---:|
| Wire package / code | 129 B / 35 B | 64 B / 1 B |
| Operand stack | 2 cells / 8 B | 0 |
| Persistent state | 1 cell / 4 B | 0 |
| Resolved binding storage | 1 pointer / 8 B | 0 |
| Runtime instance / verified view (`sizeof`) | 32 B / 64 B | 32 B / 64 B |
| Caller-owned verifier scratch | 76 B | 6 B |
| Additional variable runtime scratch | 0 | 0 |

The `package` CTest case exercises exact quotas and verifier/instance
lifecycle, including misaligned scratch and no native dispatch during
verification. `admission_conformance` checks independent Python and C
admission against expected outcomes in 34 deterministic cases (4 accept,
30 reject), including independent signature and fingerprint failures.
An independent C probe also exercised
both fixtures at the exact and one-short quotas, rejected-view
initialization, and invocation after overwriting misaligned scratch.
The instance and view sizes exclude the trusted authority, descriptor
arrays and caller storage descriptor.

In a core-only Release build (`-O3 -DNDEBUG -std=c11 -arch arm64
-fstack-usage`, no LTO), compiler reports and emitted assembly account for
688 B of selected nested fingerprint-path frames, 400 B on the flow path,
and 288 B on invocation before a wrapper. These are not measured high-water
marks or whole-program bounds; caller, native, libc and platform stack use
are excluded. The fixed SHA state is 112 B; do not add it again to the
compiler frame figures. `nm -u` on the archive and a host link probe showed
no direct allocator dependency, not a claim about libc or native wrappers.
The portable quota scales with instruction count and claimed stack depth.
For 9,362 `PUSH u32`, 9,362 `DROP` and one `HALT`, the formula inputs
are `(L, I, S) = (65535, 18725, 9362)`, implying 175,518,782 B of scratch
without executing that workload. Use application-specific ceilings; wire
maxima are not practical provisioning budgets.

Reproduce the host checks from the repository root:

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release &&
  cmake --build build/host && ctest --test-dir build/host --output-on-failure
cmake -S . -B build/sanitized -DCMAKE_BUILD_TYPE=Debug -DBVM_SANITIZERS=ON &&
  cmake --build build/sanitized && ctest --test-dir build/sanitized --output-on-failure
cmake -S . -B build/core-stack -DBUILD_TESTING=OFF -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_C_FLAGS=-fstack-usage -DCMAKE_INTERPROCEDURAL_OPTIMIZATION=OFF \
  -DCMAKE_OSX_ARCHITECTURES=arm64 &&
  cmake --build build/core-stack && nm -u build/core-stack/libbvm.a
find build/core-stack/CMakeFiles/bvm.dir -name '*.su' -exec cat {} \;
```

To reproduce the host `sizeof` figures, build and run a small C11 program
including `bvm_package.h` and `bvm_sha256.h` from `core/`, printing `sizeof`
for `struct bvm_package_instance`, `struct bvm_verified_package`,
`struct bvm_sha256`, `uint32_t` and `const struct bvm_native_authority *`.
To reproduce wire sizes and exact quotas, use the
[fixture reconstruction command](spec/package-v1-vectors.md#reproducing-the-fixture-checks);
the CTest `package` case confirms the actual admission outcomes.
Release and ASan/UBSan CTest each passed 7/7 with no failures or skips.
The core-only build and archive inspection exited 0. Xcode cache diagnostics
did not prevent compilation. No fuzzing, firmware execution or target
resource measurements were performed for this gate.

## Phase 3 — Production Lizp frontend and scalar compilation

1. **3A — production frontend foundation.** Review provenance and behavior of the prototype reader, syntax, macro tiers and evaluator before promoting reusable code into `frontends/lizp`. Add source spans and expansion diagnostics; preserve identity-based fresh names, quotation and scope-aware traversal. Bound rewrites, expansion depth, evaluator work and recursion, and AST/value sizes. Keep all 39 original fixture cases runnable unchanged, and test production semantics separately. Preserve `&namespace.identifier` as symbolic source syntax, distinct from `&rest` and `&body` in parameter context. This checkpoint does not emit packages or resolve firmware objects.
   **Closed.** Astra 6.3 at `high` cleared the frontend after review fixes.
   The [production suite](../../frontends/lizp/README.md) passed 25/25, the unchanged
   historical suite 39/39, and Release CTest 8/8. Astra also compared 32
   non-deferred historical/production outcomes in an earlier revision; this
   is not full production compatibility. `machine` and `bt` remain deferred.
2. **3B — name resolution and typed lowering.** Resolve file-scoped `import`, `as`, and `use` plus the automatically exposed `type` namespace. Preserve canonical identities for qualified and short spellings such as `type.u32`/`u32` and their limits; reject collisions, ambiguity and unknown exports. Use explicit scalar fixture exports, not the Phase 4 production manifest.
   - Implement the [v1 scalar subset](TYPE_SYSTEM.md): `bool`, `i32`, `u32`, and zero results for `void` (not a cell). Add bounded decimal, `#x`, `#b`, and `#o` integer literals with contextual range checking and an `i32` default. Support `defvar :type`, typed function parameters and `:returns`; infer only when unambiguous. Keep the bounded macro evaluator separate from runtime typing.
   - Enforce Boolean-only conditions and short-circuit `and`/`or`, same-type arithmetic and comparisons, and no implicit `i32`/`u32` conversion. Explicit integer casts preserve low-order bits and warn when potentially lossy. For supported checked operations, diagnose known overflow and zero divisors; express runtime checking through typed native bindings, with division truncating toward zero. No new opcode or implicit C promotions.
   - Define lexical scope, evaluation order, persistent initialization, `let`, `if`, `progn`, `setf`, function inlining and default/named entries within frozen package v1. Diagnose real runtime references, structured fields and value types that v1 cannot verify instead of encoding them as unchecked scalars.
   **Closed.** Astra 6.3 at `xhigh` cleared the typed IR and review fixes.
   At closeout the focused frontend and lowering suites passed 59/59,
   the historical suite 39/39, and Release CTest 9/9. No Lizp output
   package or target behavior was validated at this checkpoint.
3. **3C — package output and host proof.** Lower typed IR deterministically to package v1 and a resource report. Use explicit host fixture authority in ordinary C to verify and invoke the emitted package at exact capacities. C embedding is optional packaging, not the required compiler output. Compare return values, persistent state, native call traces and controlled numeric faults against an independent fixed-width evaluator. Test nested branches, macro composition, literal/range cases, conversion diagnostics and Boolean short-circuiting.
   **Closed.** Astra 6.3 at `xhigh` cleared the integrated host gate after
   review fixes.

**Gate:** compile a scalar behavior with multiple entries to a reproducible standalone package; invoke it after independent C verification at exact capacities. Prove file-local aliases, exposure and built-in type spellings preserve canonical identity and output. Check the supported scalar type rules and reject unsupported forms. The original 39 cases remain runnable, with no target macro runtime or new package format. Static configuration, Zephyr and external loading are not prerequisites.

### Phase 3C host validation — 2026-12-13

On the Phase 3 working tree based on `c44bc6a`, Darwin arm64, Apple Clang
21.0.0 and Python 3.15.2, the [host proof commands](host-replay.md)
passed in Release and ASan/UBSan: 12/12 CTest checks each, none skipped.
The historical macro runner passed 39/39. The optimized Python proof
matched the ordinary package bytes and all 16 observed invocation records.
The sample uses a 319-byte package, 3 operand cells, 3 data cells, 5 binding
slots and 258 bytes of verifier scratch; per-entry fuel is 2, 9, 11, 6 and
2. C admission accepts exact provisioning and rejects each one-short
limit. The source-level reference comparison includes both checked addition
fault sites, stale-result rejection sensitivity and recovery with persistent
state intact. These are host fixture results, not target measurements
or permission to load external programs.

Additional widths, floating point, enum and distinct-type identity, and runtime
compound values are not Phase 3 deliverables. Stage each only when a concrete
consumer needs it and its compiler, manifest, independent verifier, representation
and fault contracts have been agreed. Specialized `math.wrap`, `math.sat` and
named `bitwise` operations are later typed native libraries, not implicit
arithmetic policies. Preserve settled semantics; use well-defined C behavior
as a default only for open questions that retain Lizp's guarantees.

## Phase 4 — Native interoperability and configuration MVP

- **Design cleared.** Implement the [scalar native manifest and C wrapper
  contract](spec/native-manifest-v1.md) after Astra 6.3 review at `high`.
  Start with host tooling and the setup sample; validate Zephyr only after
  the portable host path works.
- **Host gate cleared.** Astra 6.3 at `high` confirmed the fixes and
  regression checks. Release and ASan/UBSan CTest each passed 18/18.
  The host setup package uses 228 B of wire data, 2 stack cells, 2 data
  cells, 4 binding slots and 262 B of verifier scratch, with entry fuel
  18/3/3. These are host fixture values; no target measurement is implied.
- Freeze the manifest schema and map canonical exports to typed native registry entries and stable IDs using the package v1 fingerprint rules. Model exported capabilities explicitly; validate the actual Zephyr build's C widths, signedness and layout when they matter, or adapt at the wrapper boundary. Do not infer firmware ABI from host C. Support manually registered ordinary C functions; generated or handwritten typed wrappers, checked argument/result stack effects, errno as normal result. Validate unknown functions, type/range/arity mismatch, stale manifest, native fault and output capacity.
- Use explicit status handling with at most one scalar result. Compile
  standalone `setup` calling `sampling.set-period`, `sampling.set-threshold`,
  and `sampling.start`; demonstrate the default and at least one named
  setting. Document partial side effects and no hidden rollback.
- Run the portable host sample first, then build and run the statically
  embedded behavior on one named Zephyr configuration. `qemu_cortex_m3`
  is sufficient for initial target execution, not hardware timing. No
  cross-RTOS layer, Zbus, structured messages, nanopb, Zephlets, blocking
  operations, multiple results or runtime replacement in Part 1.
- Provision native bindings, VM storage and capabilities in ordinary C. Keep a deterministic standalone package separate from its optional generated C embedding so later deployments can update the behavior without changing firmware-owned resources.

**Part 1 gate (closed):** On both the host and the named Zephyr configuration,
independently verify and invoke the package, show native state changes
without changing the firmware's C logic, reject an incompatible package
and one-short capacity before execution, and distinguish application errors
from VM faults. Report flash and static RAM for the Zephyr build, plus
VM buffers and verifier scratch separately. Label compiler stack estimates
and emulator evidence as such, not hardware timing or stack high-water
measurements. Record a blocker and leave the gate open if Zephyr execution
cannot be demonstrated. The core remains platform-independent.

### Part 1 Zephyr execution evidence — 2026-12-14

The [scalar Ztest app](../../tests/zephyr/setup/README.md) built and ran on
`qemu_cortex_m3/ti_lm3s6965`, with pinned Zephyr `41d10b597304`,
CMSIS `1c1840af7a7e`, SDK 1.0.1, ARM GCC 14.3.0 and Picolibc.
The final pristine build and direct SDK QEMU run exited 0 with **1 passed, 0 failed, 0 skipped**
and `PROJECT EXECUTION SUCCESSFUL`. The test independently admitted the
embedded setup package, checked default and named state changes, observed
`-ERANGE` as an application result separately from a VM native fault, and
rejected an incompatible interface, a one-cell-short stack and a missing grant before
execution. The host and Zephyr builds emitted identical setup package bytes.

Whole Ztest firmware linker usage: **30,720 B flash, 9,288 B static RAM**,
including test code, two embedded fixtures, libc and Zephyr. The setup package
is 228 B in flash; the application-error fixture is 188 B. Target VM buffers
are 8 B operand stack, 8 B data and 16 B resolved binding pointers, plus
262 B verifier scratch. The linked view and instance occupy 36 B and 16 B
respectively, excluding the registry and native component state. Zephyr
configured a 4,096 B main stack and 1,024 B Ztest stack; these are capacities,
not measured use. No hardware timing or native C stack high-water was measured.

```sh
(cd ws && PYENV_VERSION=zephyr west build -b qemu_cortex_m3 \
  -d ../build/phase4-zephyr -p always ../tests/zephyr/setup)
qemu=$(sed -n 's/^QEMU:FILEPATH=//p' build/phase4-zephyr/CMakeCache.txt)
python3 -B tests/zephyr/setup/run_qemu.py --qemu "$qemu" \
  --elf build/phase4-zephyr/zephyr/zephyr.elf
```

Twister's Hello World probe failed before QEMU with `AF_UNIX path too long`
in this sandbox; it did not run the BVM test here. Direct QEMU is a distinct
execution check. The post-integration host Release CTest rerun passed 18/18.
Astra 6.3 at `high` cleared the target source and contract after the grant
rejection check was added. No Zbus, OTA, hardware or general board support
is claimed.

## Part 2 — Typed Zbus policy, then verified replacement

Phases 5 and 6 form one narrow use case with two review checkpoints: a
typed borrowed event first, then the same event path bound explicitly to
Zbus for a sensor-to-fan policy. Phase 7 adds replacement separately.
Phases 8 and 9 and the static backend are deferred beyond the first useful
release. Phase 10 hardens and reviews the features actually shipped.

## Phase 5 — Structured messages and typed event entries

- Start with one handwritten C descriptor and the fields required by the
  sensor-to-fan policy. Validate field IDs, offset, size and type. Use typed
  locals or checked copies, not unsafe casts. Defer nanopb generation,
  generalized descriptors and nested or dynamic layouts until needed.
- Implement typed input context, descriptor binding and field access native words; compile `on &namespace.source (ev)` as an entry only. Define how non-nullable typed exported identities map to admitted bindings before supporting them; `nil` is Boolean false, not absence. Keep initial field exposure within the verified scalar subset or specify checked adaptation. Do not change the v1 scalar wire contract implicitly. Generate C event wrappers and demonstrate direct C callbacks before Zbus. No new opcode, no heap, no retained borrowed event. Define immutable/borrowed inputs and outputs.
- Validate wrong schema/size/field/type, unbound source, duplicate event declaration, use-after-invocation prevention and multiple entries sharing persistent state. Check target layout rather than host layout assumptions.

**Gate:** direct native typed event invokes behavior, accesses only requested fields and updates state; invalid descriptor rejected; exact target layout/workspace explicit; no subscription or scheduling implied.

## Phase 6 — Zbus first-class integration and reactive policies

- Export only the existing input and output channels needed by the policy.
  Validate `zbus.channel.declare` against native exports, derive `ev` from
  the supplied message descriptor, and preserve canonical channel identities.
  Bind a listener explicitly in C and implement the publication needed
  for sensor-to-fan. A declaration neither allocates a channel nor subscribes
  an entry. Account for publish errors before state transition. No Zephlets
  dependency. Defer broader observer exports, reads and larger demos.
- Enforce inline context safety (locks, recursion, ISR, bounded CPU), one active invocation per instance; observable busy/overflow behavior. Add deferred work with fixed queue/copy if inline unsafe; no blocking shared worker. Validate publisher context, ordering, simultaneous publishers and recursive callbacks. Document loss/coalescing policy.
- Record the working Zephyr configuration and resource usage. Defer
  comparative throughput and latency benchmarks until there is a concrete
  representative workload.

**Gate:** A typed Zbus event drives the sensor-to-fan behavior with C-owned
channel and listener, bounded execution, and observable busy and error
handling. Use bounded deferred work only if inline execution is unsafe.
Test the actual execution context and any queue or concurrency behavior
introduced by the sample. No comparative benchmark is required.

## Phase 7 — Verified runtime replacement and bytecode-only OTA

The [Phase 7A activation proposal](spec/runtime-activation-proposal.md)
defines VM-owned native authority, a fixed machine input/result contract, and
caller-owned behavior buffers. Preloaded VMs are reloadable unless
explicitly sealed. This does not change the Phase 5/6 gates or enable
target loading.

The [fixed machine contract proposal](spec/single-entry-input-proposal.md)
replaces the host proof's multi-entry VM API with typed input
pushes, one machine run, and typed result pops. Machine input and result
types do not change on replacement. This does not claim the structured-input
or OTA gates.

Checkpoint **7A.1** implements C-provisioned machine signature and
single-body admission for one `u32` input and one `u32` result, including
empty and preloaded machines. It passed its Astra review and the integrated
host regression suite.
Checkpoint **7A.2** implements staged push/run/pop and removes the old
Phase 7A named invocation and signature-query plumbing. One `u32` is staged
directly on the execution operand stack; rejected context preserves it,
while execution consumes it even on fault. Astra cleared this checkpoint.
Checkpoint **7A.3** originally added proposed Lizp `(vm …)` generation and
machine-bound standalone compilation. Portability checkpoint 4 below migrates
that provisional spelling to traits and named behaviors.
Generated typed native wrappers and fixed provisioning eliminate handwritten
machine descriptors. Empty, reloadable preload and explicitly sealed preload
all use the existing independent host admission path. Astra cleared this
checkpoint. See the
[current frontend spelling and commands](../../frontends/lizp/README.md#trait-backed-machine-generation).
No pre-Phase-7 firmware-linked API or frozen wire format changes.

Grok 4.7 at `xhigh` cleared the integrated host milestone with no blockers.
The integrated worktree and final review independently passed 22/22
Release CTests, 22/22 ASan/UBSan CTests, and 111/111 Lizp frontend tests.
The old standalone-body diagnostic follow-up is superseded by named behavior
parsing; the existing lowering's input spill remains a follow-up. This does not validate
target activation, structured input, or OTA.

The [portable behavior follow-up](spec/portable-behavior-proposal.md)
plans to remove the standalone behavior build's dependency on a specific
VM declaration. Its acceptance proof is one compiled package admitted on
two machines that implement the same VM trait.

Portability checkpoint **1** adds host-only `vm-trait` and selected named
`behavior :requires … :input …` standalone package compilation with
`--trait`/`--behavior`, using the normal frontend and package-v1 emitter.
That standalone path does not generate machines or change runtime admission.
The interim machine-bound path is superseded by checkpoint 4. See the
[checkpoint surface](../../frontends/lizp/README.md#portable-behavior-package-without-a-vm).

Portability checkpoint **2** adds host-only trait-backed VM generation with
`:implements`, named `:preload`, explicit `--trait`/`--behavior-source` inputs,
full inherited native bindings, fixed capacity reporting and ordinary independent
preload admission. Empty machines require explicit capacities; preloads infer
only omitted limits. Current per-machine C APIs and legacy build paths remain.
Checkpoint 3 adds identity-only `--emit vm-access` over explicit VM sources,
one `lz_vms.h` with typed `LZ_VM_GET(name)`, and generic `bvm_init()` for
trait-backed generated objects. Independent preload admission and its detailed
result are unchanged; private provisioning survives deinit for repeated init.
Checkpoint **4** migrates the provisional 7A.3 fixtures in place to shared
traits, named behaviors, a shared access header and generic initialization.
`generated_vm_portability` compiles `stateful` once as a standalone package
against its trait, compares its embedded bytes with that `.bvmp`, and loans
the same immutable buffer to two separately generated, initially empty VMs.
Different capacities, independent persistent state, exact native effects,
complete inherited exposure, and separately built preload byte parity are
checked end to end. A larger named package runs on the larger VM but fails
the smaller VM's data capacity; separate staged-input and unread-result
scenarios prove transactional rejection. Independent hand-assembled malformed,
interface/signature, absent/mismatched native, and data-bound negatives remain.
The superseded `--vm`, standalone `body`, inline machine body and per-machine
initializer generator paths are removed, not aliased to new semantics.
Pre-7A `instance`/`package`/`raw`, lower-level C APIs and package v1 are unchanged.

### Portability checkpoint 4 — worker validation

Validation is against inherited HEAD `cb8dc95648b12baaa6415998f61125b83388131b`
plus uncommitted Phase 7A and portability checkpoints 1–3, including checkpoint
3's integrated worker frontier `31f45998-25f4-4130-bc49-fb7f679ae8f1.6273674`,
plus checkpoint 4. These are fresh worker-local builds, not the parent's
earlier 26/26 Release result:

```sh
cmake -S . -B build/portable-c4-sol-release-20261215 -DCMAKE_BUILD_TYPE=Release
cmake --build build/portable-c4-sol-release-20261215 -j 4
ctest --test-dir build/portable-c4-sol-release-20261215 --output-on-failure
cmake -S . -B build/portable-c4-sol-sanitize-20261215 -DCMAKE_BUILD_TYPE=Release -DBVM_SANITIZERS=ON
cmake --build build/portable-c4-sol-sanitize-20261215 -j 4
ctest --test-dir build/portable-c4-sol-sanitize-20261215 --output-on-failure
python3 -B -m unittest discover -s frontends/lizp/tests -v
git diff --check
```

All commands exited 0: Release CTest **26/26**, ASan/UBSan CTest **26/26**,
frontend discovery **136/136**. Compiler: AppleClang 21.0.0.21000401;
CMake-selected Python 3.15.2. Both CTest suites were repeated successfully
after the final frontend resource-partition assertion. CTest count stays 26;
`generated_vm` becomes `generated_vm_portability`, and provisional frontend
tests are migrated rather than retained as a second workflow. Existing
firmware-linked host C/CLI coverage passes, including native setup/adapter,
legacy CLI package/instance/raw, and prototype rejection tests.
The isolated worker has no `ws/` pinned Zephyr checkout; firmware-linked
Zephyr/QEMU regressions were **not run here** and remain the parent's gate.
No target footprint or execution timing was measured.

The generated standalone resource reports are:

| Behavior | Package bytes | Stack cells | Persistent + private data cells | Binding slots | Fuel | Verifier scratch bytes |
|---|---:|---:|---:|---:|---:|---:|
| `stateful` | 111 | 1 | 1 + 1 | 1 | 11 | 110 |
| `larger` | 134 | 1 | 9 + 1 | 1 | 4 | 41 |

The two portability VMs reserve stack/data/bindings-per-bank of 4/8/1 and
8/32/2, scratch/package bytes of 512/512 and 4096/2048, and fuel ceilings of
64 and 256. A frontend assertion pins data as the larger behavior's **only**
over-limit dimension on the smaller VM. These are declared host proof
reservations, not target RAM/flash measurements. Checkpoint 4 changes no core
C implementation or VM object layout relative to its inherited baseline.
No commits, pushes, landing, file deletions, target/OTA changes, ISA additions,
or package wire changes were made. Ignored build directories are cleanup
candidates only; deletion requires explicit path approval.

#### Checkpoint 4 — primary Astra revision

The [primary read-only Astra xhigh review](delta://thread/ksQQqtHdZbh3R4W859yDncoyl5LOAF_pO5IBxBAYBxVFZNZNVJ81ozhe_-ms)
reviewed the initial 209-file source digest
`3e00dc6938ca6e7ac6fbce0d399f5d561e1f856caaf149e7dd75574e640607e4`.
It independently passed Release 26/26, ASan/UBSan 26/26, discovery 136/136
and the host setup sample. It requested one medium test-oracle fix (M1):
the larger VM's native input arguments were not asserted, and a targeted
wrong-input mutation survived despite correct implementation behavior.

The revision uses one stateful-run assertion helper to check every ordinary
invocation's exact two native arguments, result, call-count delta, and unchanged
observation count; staged/rejection scenarios assert their native arguments
and effects separately. It also addresses the review's four nonblocking notes:
a fitting replacement distinguishes reloadable from sealed preloads; a
`vm-access --vm` negative pins refusal to reinterpret the retired option as
an abbreviation; stale machine-bound/legacy-only documentation is qualified;
and both fixture generators declare `vm_resources.json` as a build output.
Final confirmation is recorded in the same review thread against the submitted
final source digest, rather than inferred from passing tests.

Fresh post-revision worker validation (all commands exited 0):

```sh
cmake -S . -B build/portable-c4-sol-final-release-20261215 -DCMAKE_BUILD_TYPE=Release
cmake --build build/portable-c4-sol-final-release-20261215 -j 4
ctest --test-dir build/portable-c4-sol-final-release-20261215 --output-on-failure
cmake -G Ninja -S . -B build/portable-c4-sol-final-sanitize-20261215 -DCMAKE_BUILD_TYPE=Release -DBVM_SANITIZERS=ON
cmake --build build/portable-c4-sol-final-sanitize-20261215 -j 4
ctest --test-dir build/portable-c4-sol-final-sanitize-20261215 --output-on-failure
cmake --build build/portable-c4-sol-final-sanitize-20261215 --target generated/vm/demo/vm_resources.json generated/trait_vm/trait_empty/vm_resources.json
python3 -B -m unittest discover -s frontends/lizp/tests -v
git diff --check
```

Final results: Release **26/26**, ASan/UBSan **26/26**, frontend discovery
**137/137**; Ninja recognizes both report targets. Resource reservations and
package sizes are unchanged by the revision. Worker cleanup candidates are
exactly the four `build/portable-c4-sol-*20261215` directories named in the
commands above. The reviewer's separate isolated checkout reports
`build/portable-c4-astra-3e00dc69-release` and
`build/portable-c4-astra-3e00dc69-san` as its own approval-gated cleanup candidates.

#### Portable behavior — integrated host clearance

All four portability checkpoints were integrated. The source manifest
matched the Astra-cleared 209-file snapshot
`a3ba6dcf1eb86ccfe03e7f0affc41dbae01064eef955a1cd63d8b226838a576e`.
The integrated worktree passed fresh Release CTest **26/26**, Ninja
Release ASan/UBSan CTest **26/26**, and Lizp discovery **137/137**.

The pinned `PYENV_VERSION=zephyr sh tests/zephyr/controller/benchmark.sh`
regression on `qemu_cortex_m3` (Zephyr v4.5.0, SDK 1.0.1) matched both
golden traces in all three existing firmware-linked modes. Flash/static RAM
were 12,868/6,624 B (C), 14,644/6,688 B (trusted embedded), and
20,360/8,184 B (target verified), unchanged from the integrated Phase 7A
controller run. This is not a target activation test.

The [final Grok 4.7 `xhigh` review](delta://thread/ksQQqtHdZbh3R4W859yDncoyl5LOAGAYU5IBxBAYBxVFZNZNVJ81ozhe_-ms)
independently verified the source hash and cleared the host scope.
It passed 7/7 focused Release CTests and 137/137 frontend tests. Missing
source locations for a malformed VM declaration and the compiler's
existing input spill remain nonblocking follow-ups. Structured input and
OTA are outside this clearance.

For the fixed-machine follow-on, each implementation agent starts and
owns the Astra review and fix loop for its checkpoint. After all three
checkpoints (machine contract and admission, push/run/pop, and Lizp VM
generation) are integrated and validated, the coordinating agent starts
one final Grok 4.7 review at `xhigh`. Do not request a separate Grok
review at each checkpoint. The Phase 7B review gate remains separate.

1. **7A — host activation proof.** Use trusted host fixtures only, including intentionally invalid test packages; this checkpoint does not admit deployment updates. Reuse the Phase 2 package and independent checks with distinct caller-owned active and candidate behavior buffers. Keep the VM's stack and data storage fixed; activation does not copy program bytes. Verify the behavior's declared entries and compare its native imports and resource claims against the VM's authority and capacity. Serialize activation at idle and keep the active behavior immutable until released. Start with explicit state reset; defer preservation, migration and optional rollback. Activation failure leaves the active program and its persistent state unchanged; it does not roll back arbitrary native side effects.

   **7A gate:** on the host, activate a compatible artifact at the reserved capacity and show the declared state policy takes effect. Reject truncated, malformed, oversized, incompatible and busy updates and show the active program and state are unchanged and the program remains invocable. If migration or rollback is supported, verify failed migration leaves the active program and state unchanged and test rollback success and rejection. Report active, staging and any rollback storage separately.

2. **7B — target OTA proof.** Define authentication and integrity, replay/version policy, and storage and power-loss behavior for one supported deployment. Keep the first transport outside the BVM core and defer additional transports. The update may change policy, not the firmware's channels, observer bindings, or reserved capacities. Do not admit untrusted updates before authentication and verification are validated.

   **7B gate:** on the target, deliver a separately compiled package and show that it changes observable behavior within reserved capacity at idle, applies the declared state policy, and leaves firmware, boot session and native bindings unchanged. Test rejection of unauthenticated, stale or replayed, truncated and incompatible updates and recovery under the declared storage and power-loss policy. Rejected updates leave the active program and state unchanged. Report active, staging and any rollback storage separately. Make no production security claims beyond actual validation.

Phase 7 uses the bounded, nonblocking subset. It does not depend on the static backend or Phase 8. If target evidence is blocked, leave 7B open and record the blocker. A closed 7A and the earlier applicable gates unblock Phase 8; an open 7B still blocks OTA release and any claim of target replacement support.

## Phase 8 — Bounded state machines, loops and sequential coordination

Deferred beyond the first useful release.

- Build state-machine macro library from tested patterns, group transitions per event, explicit state initialization/error policy. Boolean tree library may follow; RUNNING/resumption separate design, not implicitly provided.
- Define bounded `dotimes` runtime lowering vs explicit `unroll`; preserve static iteration/cost analysis and fuel, test nested loops and limits. Review the [`zephyr` native effects proposal](spec/zephyr-effects-proposal.md) before adding the selected direct `zephyr.msleep` with explicit versioned opt-in and advisory warning, or conditional `zephyr.yield` and `zephyr.printk`; no generic OS layer. Add `zbus.wait-msg` on typed observers, homogeneous first and heterogeneous only after narrowing semantics. Define wait outputs, lifetimes and finite timeout/cancel behavior.
- Optional dedicated thread adapter or caller's existing thread; no VM scheduler/continuations. Explicit priorities, C stack, queue capacity. Reject blocking native call in inline/workqueue profile. Test sleep, wait, timeout, cancellation, concurrent policy/monitor subscriptions, busy behavior and error status.
- Extend the replacement tests for an active native wait, cooperative cancellation, borrowed-input lifetime and activation after return to idle. Do not force termination of a running native call.

**Gate:** reactive state machine and blocking sequential behavior use same BVM core; execution profiles enforce limits; no target heap or implicit threads. Replacement rejects activation while a native wait or borrowed invocation input is live; cooperative cancellation returns control and activation is permitted only after idle, without forced termination. Report code growth vs unrolling and native stack overhead.

## Phase 9 — Optional Zephlets plugin

Deferred beyond the first useful release.

- Generate general interface manifests and wrappers using existing Zephlets/nanopb tooling; integrate typed RPC and event bindings outside BVM core. Inspect actual `zephlet`, `ports_adapter_zbus`, `lua_zephyr` interfaces before changes. Use `tick.config`, ordinary named RPC fields and explicit bindings; timeout separate metadata.
- Port setup, policies and application example; validate `ui.blink` context safety and defer if needed; handle RPC errors. Compare C/Lua/BVM where meaningful, same semantics/workload. Keep generic Zbus samples/builds working without Zephlets.

**Gate:** plugin requires no core instruction or architecture changes; equivalent configuration/policy workflow tested; optional dependency proven by builds with plugin disabled.

## Phase 10 — Hardening and release

- Run release hardening and milestone review against the capabilities being
  shipped; Phases 8–9 and the static backend are not prerequisites. An
  open 7B still forbids shipping OTA or claiming target replacement support.
- Expand differential/property/fuzz tests, malformed package corpus, coverage and mutation testing where useful; document platform matrix. Evaluate native stack usage, memory, latency and resource bounds under worst expected workload. Audit heap absence and verifier scratch; document limitations and unsupported features.
- Finalize API/ISA versions, reproducible packaging, `lizpc` CLI, CMake/west integration, sample docs, diagnostics and migration policy. Release with explicit capability matrix and measurements. Reassess optimizations or new frontends only based on evidence.

**Gate:** reproducible host and supported target tests, reviewable limits, no unsupported security/determinism claims; examples and docs match implementation. No target support claimed for untested board/config.

## Independent track S — deferred Lizp static configuration

Reuse the reviewed Phase 3 Python reader, AST, macro engine and bounded
evaluator as needed. Keep component graph semantics separate from behavior
IR. The static-only output is C preprocessor macros, optionally with a
host-only normalized graph. Native C owns instantiation, memory and bindings:
no generated runtime parser, registry, allocation or automatic subscription.
The behavior pipeline must build and run with this track disabled.
[STATIC_CONFIGURATION.md](STATIC_CONFIGURATION.md) is the design source of
truth; adopting it does not activate this track or make it a Part 2 dependency.

| Checkpoint | Execution model / effort | Gate | Primary: Astra |
|---|---|---|---|
| **S1 — portable proof of concept** | Sol `high`: settle minimal schema and graph rules; Luna `high`: implement `defcomponent`, nested `component`, `:compatible`, defaults, validation, scalar arrays and header generation | Real portable C builds a multi-instance sample using path, label, property, count, enumeration and array macros, without BVM or Zephyr. Pin deterministic output and test token escaping, identifier collisions and empty arrays. | `high` |
| **S2 — references and elaboration** | Sol `high`: stage inheritance, composites and overlays against the static design; Luna `high`: implement the selected reference/elaboration subset with bounded evaluation | Resolve label-anchored descendants and explicit `self` paths where supported, never implicit hierarchy lookup. Keep `(ref type)` as a schema type; reject ambiguous, missing and wrong-domain references. Quoted reference data is not executed. | `high` |
| **S3 — observer configuration** | Sol `xhigh`: validate actual Zbus observer and storage contracts; Luna `high`: implement a sample and collect developer feedback | Generate observer provisioning macros against existing C- or Protobuf-defined channels. Native C instantiates and binds observers; no behavior subscription or OTA dependency is implied. Keep syntax and APIs exploratory until validated. | `xhigh` |

S1 starts only if a concrete Zephyr use case exposes a gap in Devicetree,
Kconfig and native C, the shared frontend is ready, and work will not delay
the runtime roadmap. S3 reuses Phase 6's native integration; Phase 6 does not
depend on S3. Devicetree/Kconfig replacement, complex overlays and additional
provisioning backends are outside this experiment.

## Independent track T1 — Lizp language server

Developer tooling per [PROJECT §12.10](PROJECT.md#1210-language-server-and-developer-tooling).
Never blocks Part 2; Part 2 never waits for it. Outside the review table:
implemented in-session and reviewed by the maintainer through its commits.
Compiler output, the ISA and package formats do not change.

| Checkpoint | Scope | Gate |
|---|---|---|
| **T1.0 — decision** | Record the design and the [`lizp_commands.json` format](../../spec/lizp-commands-v1.md) | Docs only |
| **T1.1 — shared analysis** | Error-tolerant `scan()` shared by `read()`; source overrides for unsaved buffers; split build functions into analyze and write; `frontends/lizp/analysis.py` `check(argv, overrides)` that never writes | Existing tests pass; every sample's generated files byte-identical before and after; new analysis tests |
| **T1.2 — Zephyr build context** | `cmake/bvm_lizpc.cmake` helper writes `lizp_commands.json`; migrate Zephyr samples and `tests/zephyr/setup` only | Generated C unchanged; every recorded entry checks clean; a `west build` of the msleep sample produces the file |
| **T1.3 — server** | `frontends/lizp/lsp/` (pygls) launched by `tools/lizp-lsp`: syntax diagnostics, highlighting, folding and outline as you type; `check` on save; no-context fallback | Client tests for syntax, semantic, warning, multi-file and position-encoding cases; frontend tests still pass without pygls |
| **T1.4 — Zed** | `editors/zed/` extension: existing Common Lisp tree-sitter grammar (Scheme as fallback) pinned by commit, Lizp queries, Rust/WASM launcher for the Python server | Pinned grammar parses every repository `.lizp` file without error nodes, or limits are recorded; manual smoke test on the msleep sample |
| **T1.5 — docs** | Editor setup in the READMEs | Docs match the shipped behavior |
| **T1.6a — compiler facts** | `analysis.inspect()` returns `check()`'s issues plus an index: native signatures and declarations, file scopes and aliases, resolved references, macros, traits. Declaration options move to shared tables in `frontends/lizp/options.py` | Compiler outputs byte-identical; index and option-table tests |

Deferred: editor navigation (completion, hover, go-to-definition, signature
help) and live semantic checks while typing. The language is still
changing, so the server keeps to the minimum until it settles; the T1.6a
index is the base those features will use. Also deferred: multi-error recovery in the compiler, VS Code, Neovim and Helix
support, a dedicated Lizp tree-sitter grammar, and host CTest build context.

### Track T1 validation — 2026-12-19

Host checks on macOS (Python 3.15.2, CMake 4.4.5):
- Frontend unittest discovery passed 187/187.
- Host CTest passed 41/41, both Release and `BVM_SANITIZERS=ON`.
- `lizp_lsp` reports Skipped without pygls. It passed with
  `BVM_LSP_PYTHON` set to a Python 3.12 virtualenv holding the pinned
  requirements, and five repeated runs all passed.

T1.1 compiler outputs were compared before and after the refactor and are
byte-identical. That covers stdout, stderr and exit status for every Zephyr
`lizpc` invocation and every host CTest artifact.

T1.2 Zephyr builds: msleep, hello, counters and the setup Ztest built for
`qemu_cortex_m3`, using Zephyr v4.5.0 and SDK 1.0.1 from a reused pinned
workspace. Compared with the pre-change build they kept identical generated
files, object files, `zephyr.elf` and `lizpc` command lines. Every recorded
command checks clean apart from msleep's intended `W_ZEPHYR_MSLEEP`. Editing
a `.lizp` input or a compiler module reruns `lizpc`; a no-op build does not.

T1.4 Zed: the extension's Rust tests passed 4/4, and it builds for
`wasm32-wasip2` with `zed_extension_api` 0.7.0 and no warnings. Every node,
field and token named in its queries exists in the pinned grammar's
`node-types.json`.

The pinned grammar was compiled locally with maintainer approval, using
tree-sitter CLI 0.24.5. It parsed all 64 tracked `.lizp` files with no
errors. All four query files compile against it. On a sample with
quasiquote, splice, `#x-1F`, `:type`, `nil`, `t` and `&feat.eth`, every
construct gets the intended node and final capture. `defmacro` and `defun`
are Common Lisp `defun` nodes, which the outline query handles.

T1.4 manual Zed smoke: the maintainer reported the server running in Zed on
the msleep sample, with diagnostics shown. Zed must start the server with a
Python that has the pinned requirements (`lsp.lizp-lsp.binary` setting).

T1.6a: frontend unittest discovery passed 198/198. Host CTest passed 41/41
in Release, and also with `BVM_SANITIZERS=ON` plus `BVM_LSP_PYTHON`
(`lizp_lsp` Passed). The outputs, stderr and exit status of all 135 Zephyr
`lizpc` invocations, and all 81 host CTest artifacts, were byte-identical
to the pre-change baseline.

## Cross-phase tracking

| Area | Required evidence |
|---|---|
| Semantics | Golden AST, typed IR, independent evaluator and runtime result tests |
| Native ABI | Stack effect, logical result count, error and type tests |
| Verifier | Independent malformed-bytecode and capacity tests |
| Memory | Static buffers, verifier/workspace/queue/native stack separately reported |
| Context | Lock/ISR/blocking profile and serialization tests |
| Integration | Host build first; Zephyr native simulation/board as available |
| Macros | Original 39 cases, budgets, capture avoidance, diagnostics |
| Runtime updates | Compatibility, idle, rejection, state policy and trust checks |

At each gate record date, source revision, toolchain/board/configuration, commands, pass/fail/skip counts, resource measurements, unresolved decisions and next phase. Proposed signatures and estimates are not measured facts. If a phase is blocked, document the smallest reproducible blocker and continue only independent work.
