# LIZP v0.1.0 — Lizp and BVM

This is the architecture implemented in v0.1.0. The [quick start](README.md)
builds two examples. The project version is independent of the instruction
encoding and package versions. v0.1.0 does not promise a stable C ABI.

## What runs where

| Layer | Responsibility |
|---|---|
| [Lizp frontend](frontends/lizp/README.md) and [`lizpc`](tools/lizpc) | Expand source on the host, check names and types, lower to stack instructions, compute bounds and emit packages and C definitions. |
| [Host tools](tools/) | Assemble and disassemble trusted fixtures, analyze packages against supplied contracts and check the generated ISA header. |
| [Language server](frontends/lizp/lsp/) and [Zed extension](editors/zed/README.md) | Check editor buffers with the compiler's reader and semantic analysis using [recorded build arguments](spec/lizp-commands-v1.md). Only the optional server needs `pygls`. |
| [Portable C11 core](core/) | Independently admit a package, initialize state, execute instructions and enforce native frame boundaries. No frontend, OS or Python dependency. |
| [Scalar library](libraries/std/bvm_std.h) and [Zephyr integration](libraries/zephyr/) | Implement explicitly selected native operations outside the core. |
| [Lizp static backend](frontends/lizp/README.md#static-configuration-header) | Evaluate static configuration on the host and emit a standalone C macro header; it does not instantiate or initialize C objects. |
| Application C | Own storage, native functions and user objects, permissions, context, lifecycle and serialization. Decide when to run a policy and how to handle faults. |

Compilation does not execute the behavior. On the device BVM runs synchronously
in the caller's context. It allocates no heap, creates no thread or queue, and
does not register callbacks. Bounded instruction counts do not bound time
inside native code, interrupts or the scheduler.

## Two application interfaces

### Firmware-linked behavior

Use an instance when C chooses between a default entry and named entries.
[`lizpc --emit instance`](frontends/lizp/README.md#compile-a-verified-package-or-embedded-instance)
is the default. The build supplies a declarations header, instance name and
native grants. The compiler emits a package, a resource report, a manifest
and an instance header with fixed storage and entry selectors.

- [`bvm_exec_inst()`](core/bvm_behavior.h) selects ID 0;
  `bvm_exec_inst_entry()` takes an explicit ID. Both convenience calls
  take no behavior arguments and return VM status. The default is not a
  constructor. Named entries on the same instance share persistent state.
- With **target verification**, first use verifies the embedded bytes and
  initializes state. Subsequent calls reuse the verified view. A package
  cannot grant itself access to a native function.
- With **trusted embedding**, `--trusted-embedded` and `BVM_TRUSTED_EMBEDDED`
  must agree. The build checks the package and links immutable entry slices
  and bindings. The target omits package verification and runtime fuel
  accounting. This is only for code trusted as part of the firmware, never
  an alternate way to load unverified bytes.

See [setup](samples/host/setup/README.md) for a native setter and
[counters](samples/zephyr/counters/README.md) for named entries.

### Trait-backed machine

Use a machine when the application needs one fixed `u32` input and one
`u32` result, with a single thread-context body. A `vm-trait` declares
the interface ID, signature and allowed natives. A named `behavior`
requires the trait. A `vm` implements it, fixes capacities, and optionally
preloads a behavior. All files are explicit build inputs.

| Compiler output | Use |
|---|---|
| `--emit package --trait …` | `package.bvmp`, C initializer `package.inc` and `resources.json` for a selected behavior, independent of any one machine. |
| `--emit vm --trait …` | `bvm_machine_NAME.c`, `.h` and `vm_resources.json`, including capacities and optional preload requirements. |
| `--emit vm … --export-machine-contract` | Also write `machine-contract.lizp` for a replaceable package v1 machine without sleep. It contains only public grants and resolved limits. |
| `--emit package --machine-contract …` | Same portable package outputs as the trait path, with the requirements checked against the exported machine limits. |
| `--emit vm-access` | `lz_vms.h` with `LZ_VM_GET(name)` for the explicitly listed machines. No runtime registry. |

For a normal generated machine, call `bvm_init(LZ_VM_GET(name))`, then
`bvm_vm_push_u32()`, `bvm_vm_run(..., BVM_CALL_THREAD)` and
`bvm_vm_pop_u32()`. Check each status. The [host sample](samples/host/std/main.c)
shows this sequence. The [C API](core/bvm_vm.h) also supports caller
provisioning via `bvm_vm_init()`.

- An empty **fixed** machine requires six bounds: stack cells, data cells, binding
  slots **per bank**, verifier scratch bytes, package bytes and fuel.
  A preload can supply omitted minima. A sealed machine requires a
  preload and refuses replacement. Preloads are independently verified.
- `bvm_vm_load()` verifies a candidate using the inactive binding bank.
  Rejection preserves the active image, state, staged input and unread
  result. Success starts fresh state and clears input and results. A
  rejected initial image leaves an initialized, empty machine.
- The VM does not copy the active image. Keep its bytes live and immutable
  until the next successful load or `bvm_vm_deinit()`. Do not copy machine
  objects. Keep their provisioning, descriptors and backing storage valid.
- A successful push replaces an unread result. A rejected run preflight
  preserves input. Execution consumes it even on fault; a fault publishes
  no result and does not undo prior stores or native effects.

The [machine contract specification](spec/lizp-machine-contract-v1.md) and
[replacement sample](samples/host/machine_contract/README.md) describe
independent package compilation for an already-linked machine. No update
transport, package authentication, durable storage, rollback or state
migration is provided.

### Planned machine memory

Opt in with `--plan-memory`, `--known-behavior-source FILE` or a `:memory N`
declaration. The compiler can size private storage from the selected preload
and explicit, compatible workload files, or enforce a private byte cap in the
target C build. The scalar stack and data share a real `uint32_t` arena; the
two binding/plan banks, lifetime scope indices and real typed register
arrays stay private. Existing declarations default to fixed storage and
existing package and machine contract formats are unchanged.

Planned machines initialize with `bvm_init_with_workspace` or
`bvm_vm_init_planned`. The caller supplies one nonblocking verifier loan per
group. Transitions serialize on that group; execution on different machines
does not. The caller still serializes all operations on each machine.
Initialization independently verifies the immutable preload using shared
scratch alone. On later rejection, an ordinary load preserves active state,
bindings and I/O. Explicit `bvm_vm_force_load` may reclaim private scalar
storage only if releasing active state would meet the decoded scratch
requirement. A failed forced admission recovers a fresh preload or leaves
an empty machine. `bvm_vm_restore` safely reinstalls that immutable preload.
Neither operation invokes behavior or rolls back native effects.

The [compiler reference](frontends/lizp/README.md#planned-machine-memory)
defines sizing and contract limits. The [runnable sample](samples/host/memory/README.md)
exercises safe, forced, recovered, empty and busy transitions.

### Typed thread machines

Choose `:args` in a trait and its behavior instead of the legacy `:input`
option to use [package v3](spec/package-v3.md). A machine has one thread body,
zero to 255 `bool`, `i32` or `u32` inputs, and either one scalar result or none.
For generated machines, use `bvm_init()` and `bvm_machine_NAME_invoke()` with
the actual call context and ordinary C values. For caller provisioning, use
`bvm_vm_init_typed()` and `bvm_vm_invoke()`; the latter takes the complete call
signature and untagged cells. No entry selection, dummy input, or staged result.

The verified argument prefix uses data cells and is refreshed on every call.
Bytecode can read it but cannot write it. The operand stack starts empty.
Preflight failures do not execute code or modify caller output. Execution
faults preserve prior stores and native effects but publish no result.
Replacement still verifies before activating the candidate. The v3 profile
does not support sleep or object inputs.

[Machine contract v2](spec/lizp-machine-contract-v2.md) exports the signature,
grants and limits of a replaceable typed machine. See the
[typed machine sample](samples/host/typed_machine/README.md) for an
independent replacement build and an example C call.

### Verified native locations

[Package v4](spec/package-v4.md) adds borrowed C structure parameters to the
typed thread call, including mixed scalar/object signatures. The generated C
prototype takes ordinary typed pointers, const or mutable. Use `bvm_init()`
and the generated call as before, or provision with `bvm_vm_init_locations()`
and call `bvm_vm_invoke_locations()`. Native type, member and authority IDs
are explicit. Object borrows expire at return or fault, and writable loans
must not overlap any other loan. No object address lives in the bytecode,
operand stack or installed plan.

The target independently resolves verified `LOAD`/`STORE` places and checks
rights at the root and every member. Scalar fields use checked
representations; for example, a C `uint16_t` reads as `u32`, and a value over
65535 faults before a store. Runtime field witnesses depend on the linked
C layout, not the package. [Machine contract v3](spec/lizp-machine-contract-v3.md)
and the [two-layout host sample](samples/host/native_locations/README.md)
show how to compile the same independent policy for both layouts. Plan
slots have a separate per-bank capacity and are not data cells. No
ownership transfer, arrays, text, structure construction or object
arguments to behavior-to-native calls are part of this profile.

### Verified native object lifetimes

[Package v5](spec/package-v5.md) explicitly opts into typed C register
storage and generic `ENTER`/`LEAVE` plans. Lizp can initialize owned locals
and persistent native state, explicitly copy reviewed values (including
borrowed nested objects), and pass typed object operands to authorized
synchronous natives. Object addresses never enter operand cells. Local
registers are reused by disjoint lexical scopes and are cleared on entry,
normal exit and fault unwind. Borrowed aliases never clear caller storage.
Successful replacement clears all owned registers before persistent
defaults; safe rejection leaves the active state intact.

Use the generated typed invocation or provision with
`bvm_vm_init_lifetimes()` and `bvm_vm_invoke_locations()`. The
[v4 public machine contract](spec/lizp-machine-contract-v4.md) and
[host sample](samples/host/native_lifetimes/README.md) show separate
compilation, static capacities and the matched Cortex-M3 resource comparison.
Prior package formats and raw ISA v0 remain unchanged.

### Indexed native locations

[Package v6](spec/package-v6.md) adds opt-in fixed arrays of native
scalars or records. `aref` checks the full `u32` index at binding before
access. Ordinary `LOAD` and `STORE` use the checked selection; generic
`ENTER` and `LEAVE` start and release it. Releasing a selection never
clears caller memory. `with-slots` binds record member places, including
renamed fields, with their inherited rights. Typed synchronous calls
can consume selected records without pointers on the operand stack.

[Machine contract v5](spec/lizp-machine-contract-v5.md) publishes array
shapes and selection capacity without exposing C offsets, sizes or
addresses. See the [two-layout sample](samples/host/indexed_locations/README.md)
for an independent replacement and automatic planned storage.

### Bounded ASCII text

Package v6 machines may opt into immutable ASCII literals, lexical string
buffers and typed, host-compiled decimal formats. Text uses a private
character array and the existing scope stack, never a scalar cell or
a native array place. `format` returns a completion boolean and leaves
an empty NUL-terminated string on overflow. An explicitly granted native
may consume the resulting read-only view synchronously. The
[ASCII sample](samples/host/ascii_text/README.md) shows independent replacement
alongside a typed calibration copy and persistent scalar state.

The [integrated monitoring sample](samples/host/monitoring/README.md) combines
these features with a const sensor sample, planned storage and preload restore.
It compiles an update after linking and applies the same bytes on two compatible
C layouts. A display overflow skips publication without suppressing the alarm.

## Language, encoding and admission

The [language reference](frontends/lizp/README.md#evaluation-and-typing)
defines scalar `bool`, `i32`, `u32` and zero-result `void`. Built-in,
template and restricted programmable macros run only on the host under
explicit limits. Private function calls inline without recursion. `defvar`
scalar initializers are constants, `let` creates private bindings, and
scalar `setf` returns the stored value. `and` and `or` short-circuit. Runtime arithmetic
and comparisons use native bindings, not additional instructions.

[ISA v0](spec/isa-v0.md) has eight instructions: `HALT`, `PUSH`, `LOAD`,
`STORE`, `DROP`, `JMP`, `JZ` and `NATIVE`. Cells are untagged 32-bit
values. Branches are forward to instruction boundaries within one entry.
The [opcode table](spec/isa-v0.json) drives the assembler and generated C
header. Raw `.bvm` streams and `bvm_exec_raw()` are for trusted test
fixtures, not a deployment format.

[Package v1](spec/package-v1.md) is the default. It binds typed entry
signatures, slot initializers and native imports to code slices. The
[C verifier](core/bvm_package.c) checks framing, interface compatibility,
firmware authority and storage. [Code analysis](core/bvm_package_flow.c)
checks complete decoding, branches, reachability, profiles, typed stack
joins, result shape, peak stack and longest-path fuel. The interface
fingerprint checks compatibility, **not authenticity**. Host reports are
claims, not authority.

Size the operand stack for the largest entry, not the sum. Data includes
both persistent and compiler-private slots. For an entry of `L` bytes,
`I` instructions and stack peak `S`, verifier scratch is
`2*L + I*(4 + S) + S` bytes. Scratch is reusable between serialized
verifications. Budget separately for descriptors, bindings, application
objects, native and thread stacks. Use actual linker and stack measurements
for the target.

## Native calls and context

The [native contract](spec/native-manifest-v1.md) supports generated
adapters for typed C functions or handwritten `int` wrappers taking
`struct bvm_native_stack *` and `void *user`. Pop arguments in reverse
order, then push results in declaration order. Return the logical result
count; a negative wrapper return faults the VM. A declared negative
application status is an ordinary result. Frame errors are sticky. No
pointer comes from bytecode.

The application serializes operations on each instance. A busy guard
rejects synchronous reentry, not concurrent data races. `THREAD` and
`INLINE` require the matching actual context; inline code may call only
inline-safe bindings. ISR and unclassified contexts are not supported.
Package v1 cannot import a blocking native.

**Optional package v2** retains ISA v0 and the v1 record layout. It is
limited to a sleep-enabled fixed machine, thread entry ID 1 and the
reviewed `zephyr.msleep` blocking binding. The trait supplies the sleep
ID and limits, the machine explicitly allows sleep, and the behavior
selects `:package-version 2`. The fingerprint includes the sleep contract.
Admission bounds all emitted sleep sites times the maximum per-call
duration by the invocation budget. This bounds requested milliseconds,
not elapsed time. Use the dedicated generated init/run functions and the
[application qualification checklist](samples/zephyr/msleep/README.md).
The stock example refuses qualification. This is not generic blocking
support or a certification for a board.

## v0.1.0 decisions

- Keep the checked pointer decoder. Only verified or build-checked
  immutable slices may skip the raw branch-boundary scan.
- `--trim-discarded-reloads` is opt-in for non-trait v1 packages and
  instances. It removes the unused readback, not the store or producer.
  The Zephyr sample helper exposes `-DBVM_TRIM_DISCARDED_RELOADS=ON`.
  GCC `-Os` plus LTO is a measured option for size-sensitive builds, not
  a global default. Recheck the whole image on the intended target.
- Private arithmetic opcodes, fused instructions, the hybrid slot ISA,
  private-slot pruning, forced frame inlining and the copy-and-patch JIT
  are not release features. No general speed advantage over Lua was shown.
- The static Lizp backend is implemented in this checkout as an independent
  host-side configuration path; it is not a BVM runtime feature and is not
  claimed as shipped in v0.1.0. It emits macros only. C still owns object
  storage, instantiation, initialization and lifecycle. See the
  [static provisioning sample](samples/host/static/README.md).
- Device provisioning, structured events, Zbus integration and on-device
  updates are not implemented here.

The [test guide](tests/README.md) covers maintained regression checks.
The Git checkout retains the evidence and disposition notes under
`experimental/`. That directory is not required to build, test or use
v0.1.0.
