# Proposal: compile a behavior against a VM trait

Status: checkpoints 1–4 implemented as host-only compiler surfaces and an
end-to-end portability proof (review/validation provenance in `PLAN.md`). See the
[actual checkpoint 1 syntax and CLI](../../../frontends/lizp/README.md#portable-behavior-package-without-a-vm).
The provisional Phase 7A machine-bound `--vm` and standalone `(body …)` path
has been replaced by shared traits and named behaviors. Machine bindings,
capacities and optional preload do not identify a reusable behavior package.

Checkpoint 2 uses explicit `--trait` and `--behavior-source` inputs with
`:implements TRAIT` and optional `:preload NAME`; see the
[machine syntax and CLI](../../../frontends/lizp/README.md#trait-backed-machine-generation).
Trait-backed machines use the shared access header and generic initializer.
The provisional inline-body generator and per-machine initializer are removed;
pre-7A firmware-linked builds and lower-level C APIs are unchanged.

## Separate the contract, implementation, and policy

| Artifact | Owns | Does not own |
|---|---|---|
| VM trait | Stable interface ID, scalar input/result types, and shared `defnative` definitions, including their C binding declarations | VM storage, mutable native context, or a preload |
| Machine | Selects a trait and thereby exposes its natives; supplies limits, storage, preload, and sealing policy | Per-native binding declarations or the implementation of a separately compiled behavior |
| Behavior | A single body, its state and initializers, and its actual native imports and resource requirements | A specific VM instance, native authorization, or machine capacities |

`:implements` brings in the trait's native definitions automatically. It is
the firmware's explicit decision to expose that set; there is no second
list of per-native bindings or grants. Two machines can implement the
same trait and reserve different capacities or preload different behaviors.
The same package can run on both if it meets each machine's verified limits.
The C implementations are linked by firmware as usual. Sharing a definition
does not imply shared mutable VM state. Per-machine binding overrides and
trait composition are deferred.

See the [native library proposal](native-libraries-proposal.md) for explicit
trait opt-in to maintained catalogs without changing package admission.

Illustrative authoring syntax (not frozen):

```lisp
(vm-trait counter :id 9100 :input u32 :result u32
  (defnative counter.step :id 17 :args (u32) :returns u32
    :effects nonblocking :c-function counter_step :binding adapter))

(vm desk-counter :implements counter
  ;; Explicitly provision an empty machine.
  :stack-cells 4 :data-cells 8 :binding-slots 1
  :scratch-bytes 512 :package-bytes 512 :fuel 64)
```

A Lizp file can define more than one named behavior. Each behavior
declares its required trait and names its one run input. The trait
supplies the type; the behavior does not repeat it.

```lisp
(behavior my-beh
  :requires counter
  :input value
  (counter.step value))

(behavior my-beh2
  :requires counter
  :input value
  (counter.step (counter.step value)))
```

Requiring a trait makes its natives available under their qualified names.
No additional `(import counter)` is needed, and requiring the trait does
not introduce unqualified names. Each behavior has its own logic and
state declarations; sharing a source file does not share runtime state.
Keep the existing `import` rules for other namespaces.

The trait can be read from a separate file during the build.
An illustrative replacement command is
`lizpc policy.lizp --emit package --behavior my-beh --trait counter.lizp --out-dir out`.
Emit one `.bvmp` per selected behavior; when more than one is declared,
require an explicit selection. Reject duplicate behavior names. The
compiler matches the selected behavior's `:requires` with the supplied
trait. It uses the trait's package-facing signatures, not its C binding
symbols or adapter kinds. It does not read a machine declaration or a C
header.

## Admission and build-time checks

Keep the package-v1 encoding and the fixed machine run interface. The
package carries the interface ID, exact input/result signature, and only
the native imports it uses. It does not carry a machine name, a C symbol,
or a firmware capacity table. Reuse the existing verifier: reject an
incompatible interface ID or signature, a missing or mismatched native
binding, or insufficient VM resources. Admission is independent of the
compiler and transactional; rejection must preserve the active behavior.

Standalone compilation reports the behavior's exact requirements rather
than imposing one machine's capacities. Machine generation inherits the
trait's bindings and checks that any preloaded behavior requires the same
trait and fits the machine's limits. A VM can refer to a named behavior
for its preload rather than duplicating the behavior. A preload and a
standalone build of the same behavior against the same trait should
produce identical package bytes. Changing only C binding
details must not change the package bytes. Explicit
`:sealed t` remains a machine policy, not a property of the package.

Use `LZ_VM_GET(echo)` to obtain a typed pointer to the generated object for
`(vm echo …)`. The generated header maps the short name to a deterministic,
namespaced C symbol; callers never spell that symbol. This is a compile-time
reference, not a registry lookup or an initialization call. Detect duplicate
public names in the same firmware build rather than mapping one silently to
another. The trait ID cannot disambiguate VM objects because many VMs may
implement the same trait. Do not derive symbols from absolute build paths.

Use one generic `bvm_init(LZ_VM_GET(echo))`, not a generated initializer
per machine. Generated provisioning supplies the configuration and optional
preload; initialization returns status and any preload admission failure
to the caller.

Keep native semantics, including units and errors, in the shared contract.
A different C implementation is compatible only when it honors that
contract. Use the existing ID evolution rules; do not accept a different
interface ID just because the current argument widths match. Compatibility
across different IDs, dynamic discovery and OTA are outside this change.

## Phased implementation

These are checkpoints within the Phase 7A host follow-up. Keep the
current host contract (`u32` input and `u32` result), package v1, and
pre-7A build modes and C APIs unchanged.

1. **Compile a behavior without a VM.** Parse `vm-trait` using the existing
   `defnative` declarations and lower a selected named `(behavior …)`
   against its `:requires` trait. Resolve the trait's qualified exports
   in that behavior's scope only. `--trait` supplies the explicit trait
   file; `--behavior` selects the output when the source has more than
   one behavior. Do not introduce implicit file discovery. Emit the
   package and its resource report without reading a VM or C header.
   **Gate:** build two behaviors from the same file as separate,
   deterministic packages; changing only C binding details leaves
   package bytes unchanged. Reject missing or incorrect trait selection,
   duplicate names or native IDs, invalid signatures or effects, and
   cross-behavior native leakage, with source diagnostics.
2. **Generate machines that implement a trait.** A VM inherits the
   trait's native definitions and supplies its own limits. Provision empty
   machines explicitly; allow `:preload` to select a named behavior from
   build inputs, inferring only omitted limits. Check the preload trait
   and requirements before generating C. Preserve explicit sealing.
   Include trait ID, native contracts, and fixed capacities in the VM
   report. **Gate:** generate empty, reloadable preloaded, and sealed VMs
   without handwritten descriptors. A standalone build and preload of
   the same behavior emit identical package bytes. Reject a wrong-trait
   or oversized preload before output.
3. **Provide the generated C entry point.** Take an explicit list of the
   firmware's VM sources and generate one access header. Reject duplicate
   public names across inputs, with both declaration sites. Generate
   deterministic, namespaced internal symbols and have `LZ_VM_GET(name)`
   return a typed pointer at compile time. Add one generic `bvm_init()`
   that uses the generated provisioning and preserves independent preload
   admission and its error status. **Gate:** build a program that finds two
   VMs through the shared header and initializes them with the same API.
   Test duplicate names across files, undeclared names, and failed preload
   admission; no runtime registry or machine-specific initializer is needed.
4. **Prove portability and migrate the proof.** Compile one behavior once
   and run the identical `.bvmp` on two generated machines with different
   capacities, checking independent state and expected native effects.
   A larger package that fits only one VM must be rejected by the other
   without disturbing its active behavior, state, staged input, or
   unread results. Retain tests for incompatible ABI and missing or
   mismatched native bindings. Migrate the 7A.3 fixtures and documentation
   off `--vm` and standalone `(body …)` instead of freezing two replacement
   workflows. **Gate:** integrated Release and ASan/UBSan CTest, frontend
   tests, and existing firmware-linked regressions pass.

Each implementation agent owns its Astra review and revision loop. The
coordinating agent requests one final Grok review of the integrated work
after all checkpoints pass. Trait composition, per-VM native overrides,
a standalone package-fit command, borrowed structured input, and OTA are
not required by these checkpoints.
