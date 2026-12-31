# Integrated Lizp design: values, places and borrowed objects

Design target, not the [released language](../../PROJECT.md). The
[executable example](README.md) covers a strict subset. In particular, its
v1 packages carry scalar accessor imports, **not** the object records below.
Keep the existing v1 and v2 readers unchanged. No plugin or Zbus work is
required for these contracts.

## 1. One source-level rule for aggregates

**An aggregate parameter borrows the caller's object for this invocation.**
`(const T)` grants a read-only view. Bare `T` asks for a writable view, not
a copy, and requires writable storage from the caller. Scalar parameters
are values. CType discovery understands pointers; ordinary Lizp behavior
code does not construct, dereference or do arithmetic on them.

```lisp
(vm-trait transfer
  :args ((source (const sensor-sample))
         (destination sensor-sample)
         (increment u32))
  :returns u32
  :libraries (std)
  (import "sensor.h"
    (:struct (sensor-sample sensor_sample))))

(behavior transfer-id ((src (const sensor-sample)) (dst sensor-sample) (delta u32))
  :requires transfer
  (let ((out dst))
    (setf (sensor-sample-id out)
          (+ (sensor-sample-id src) delta))))
```

The trait owns the ordered signature. Behavior parameters explicitly repeat
the types so the source stands on its own; the compiler checks them against
the manifest rather than treating them as casts. Local names may differ.
The older [borrow control](transfer.lizp) still uses its untyped shorthand.
Renaming `dst` does not change its authority. `out` and `dst` identify the
same object. Substituting `src` on the right of the `let` binding must make
the store invalid. The caller observes a successful change to `dst` as soon
as the store happens. No copy-back step is involved.

| Operation | Rule |
|---|---|
| `(let ((alias obj)) ...)` | Preserve origin, selected element, rights and lifetime. Do not allocate object storage. |
| `(with-slots (id valid) obj ...)` | Evaluate the object once and bind member places, not snapshots. |
| `(setf (sensor-sample-id obj) value)` | Require write access and a representable value before mutation. Return the stored scalar. |
| `(setf dst src)` on native aggregates | Reject. Neither implicit copying nor rebinding native storage is supported. |
| `(copy-structure src)` | Explicitly construct a writable local in a provisioned register, only for a type with a whole-object copy grant. |
| Passing a mutable object to a `const` parameter | Allowed, without granting write access through the callee's view. |
| Passing a `const` object to a mutable parameter | Reject, even through aliases, nested fields, array elements or an imported function. |
| Saving a borrowed object in `defvar`, returning it, or retaining it in C | Reject in Lizp; prohibit retention in the trusted native contract. A scalar snapshot may persist. |

`const` restricts access through this view; it does not make arbitrary shared
C memory immutable. Require initialized, non-null, correctly aligned, live
objects. The caller must keep them stable and serialize access. Start with
disjoint objects whenever any view permits mutation; multiple read-only
views may coincide. Reject duplicate writable bindings before running. A
typed caller is responsible for preventing hidden overlap, e.g. subobjects
or alternate firmware aliases. Do not infer ownership, array extent, string
semantics or permission to retain a pointer from its C prototype.

## 2. Firmware configuration and independent behavior source

The following is a **design example** for the integrated compiler. The C
header defines a sample with `float temperature`, `float humidity`,
`uint32_t flags` and `bool valid`; calibration is a plain copyable type.
Firmware approves `sensor_calibrate(struct sensor_sample *, const struct
calibration *)`, `alarm_activate(float)` and `display_text(const char *)`
as synchronous, non-retaining operations. `display_text` additionally needs
a bounded string contract. None of those guarantees follows from the names.

```lisp
(vm-trait monitoring
  :args ((sample (const sensor-sample)))
  :returns void
  :libraries (std std.bit std.float std.string std.format)
  (import "sensor.h"
    (:struct (sensor-sample sensor_sample)
             (calibration calibration))
    (:variable (factory-calibration factory_calibration))
    (:function
      (sensor.calibrate sensor_calibrate :effects nonblocking)
      (alarm.activate alarm_activate :effects nonblocking)
      (display.text display_text :effects nonblocking))))

(vm monitor
  :implements monitoring
  :memory 1024
  :fuel 500)
```

Prefer one VM RAM budget in bytes over separate developer-facing capacities.
Keep fuel independent. The numbers are illustrative, not measured requirements.
Report the breakdown (including place slots) rather than requiring the author
to partition it. This is a proposed interface, not current compiler syntax.

The [memory experiment](../memory/README.md) supports two forms. Omit
`:memory` to infer the peak for a sealed preload or all known compatible
replacement pairs. Set `:memory N` to cap total private VM RAM in bytes.
With no known behavior, require a budget. Account for alignment, typed
storage, metadata and live state during admission. Two packages that each
fit alone may not fit the transition. Report borrowed package storage, shared
resources and caller stack separately. A budget is not permission to allocate
a heap or to relax type, capability or replacement checks.

Prefer one [shared transition workspace](../memory/README.md#shared-workspace-and-replacement-policy)
per serialized group. Reserve enough to reverify every immutable preload
independently of private execution storage. A machine retains private state
and resolved bindings. A busy workspace rejects another transition, not an
unrelated invocation. Account for the shared reserve once, outside `:memory`.

An independent developer receives the manifest, not the header, `lizp.lock`
or generated C. The application supplies the immutable `factory-calibration`
object. The trait must grant reading it and copying the complete sample;
simple field reads alone are insufficient to authorize either operation.

```lisp
(behavior calibrated-monitor ((reading (const sensor-sample)))
  :requires monitoring
  (when (sensor-sample-valid reading)
    (let ((adjusted (copy-structure reading)))
      (sensor.calibrate adjusted factory-calibration)
      (with-slots (temperature humidity flags) adjusted
        (when (and (logbitp 0 flags) (> temperature (f32 80)))
          (alarm.activate temperature))
        (let ((message (make-string-buffer 64)))
          (when (format message "T: %.1f C, RH: %.1f%%" temperature humidity)
            (display.text message)))))))
```

Here calibration mutates only the explicit copy. Replacing `adjusted` with
`reading` in the native call is an error. A copy must not extend borrowed
subobjects' lifetimes: initially exclude pointer-bearing types, unions with
unknown active members and objects requiring special initialization. Prefer
typed C initialization and copy operations, not raw byte clearing or treating
padding as data.

## 3. Execution model

Keep the [eight ISA v0 instructions](../../spec/isa-v0.md). Separate three
things the compiler and verifier must never confuse:

| Kind | Representation | Example |
|---|---|---|
| Computed scalar | One 32-bit cell, logical type tracked in analysis | `delta`, `temperature > 80.0` |
| Object storage | Actual typed C object or bounded immutable package data | Caller sample, local register, literal |
| Object place | Verified origin plus typed path and effective rights | Argument 1, member `id` |

**Decision: the operand stack carries scalars only.** The compiler fixes
the object origin and member path; admission resolves the approved bindings.
For `(aref samples index)`, the array origin is fixed, but `index` may be
a runtime scalar. No pointer or opaque object handle enters a cell.
Never allow a scalar `PUSH`,
integer cast, local slot, branch join or native result to manufacture a
reference. Reject control flow that would merge distinct object origins
until there is a verified representation for that case.

| Origin | Bound when | Expires when |
|---|---|---|
| Positional aggregate argument | Invocation preflight | Return or fault |
| Indexed element alias | Successful bounds check at borrowing `let` | Lexical exit or fault, never beyond the caller's loan |
| Local register | Execution of the owning `let` | Lexical exit or fault |
| Persistent register | Successful package installation | Next successful installation or teardown |
| Firmware object | Firmware provisioning | End of guaranteed firmware lifetime |
| Literal | Admission of immutable package | Package release |

On successful installation, reset the entire VM-owned native register bank
to typed zero values before applying installation defaults. Never clear the
active bank while attempting a safe replacement. Each executed owning `let`
resets its own register again, then applies any defaults or authorized copy.
An alias allocates and clears nothing. Skipped scopes perform no construction.
Clear released locals on lexical exit and unwind live locals on faults.
These are value semantics, not a requirement to scrub C padding or caller
storage. Persistent objects do not share local lifetimes.

Admission resolves an argument **position**, never its current address.
Each invocation binds that position to the new caller object. A field path
preserves the origin and cannot extend its lifetime. Its permissions are the
intersection of the root grant, every member grant and any const view.
Native argument requirements must fit that intersection. For array aliases,
evaluate the index once, carry the selected index, and bounds-check before
address calculation. No array-to-pointer decay.

### Example: transfer-id

| Source | Logical operation | Target design |
|---|---|---|
| `src` | Borrow argument 0 | Read-only sample binding |
| `out` | Alias argument 1 | Same writable sample binding; no new register |
| `(sensor-sample-id src)` | Read a `u16` field | `LOAD` resolved source slot, zero-extend to `u32` |
| `delta` | Read scalar argument 2 | `LOAD` ordinary scalar slot |
| `+` | Checked unsigned addition | `NATIVE` resolved `std` operation |
| `setf` | Checked narrowing and assignment | `STORE` resolved destination slot; reload when the result is needed |

The slot plan selects an approved typed field accessor. Firmware derives
actual addresses from its current layout. No serialized pointer, raw offset
or general C ABI call is involved. The [slot experiment](../native_banks/slots/README.md)
tests the addressing mechanism separately. The [borrow trial](README.md)
uses `NATIVE` instead of mapped `LOAD` and `STORE` as its control.

### Machine lifecycle (proposed integration)

Define each machine once in Lizp. The compiler emits properties and lists;
maintained C macros declare (`LZ_VM_DECLARE`, `LZ_BEHAVIOR_DECLARE`) and
statically instantiate selected machines and embedded images in the build.
Application code uses `LZ_VM_GET` and `LZ_BEHAVIOR_GET`; it need not repeat
the declarations or allocate storage.

Use `LZ_` for application macros and constants, `lz_` for types and functions
including `lz_vm_is_ready`, and keep `bvm_` calls inside the integration.
The [provisioning comparison](../provisioning/README.md) tests this boundary
with shared immutable trait tables and private machine storage on Zephyr.

With platform auto-initialization enabled, initialize each machine and admit
its optional preload at startup unless `:deferred-init t` is set. Deferred
machines still get storage; the application chooses when to call `bvm_init`.
Without platform integration, initialization is explicit.

For the Zephyr trial, allow a per-machine `:init-priority` integer in Lizp
at a fixed `APPLICATION` level. Use the port default when omitted. Validate
against the port's supported range and reject an explicit priority when
initialization is deferred or unavailable. This controls initialization
order only, not thread priority, scheduling or behavior execution.

Keep execution explicit. Neither initialization nor replacement runs a
behavior. Do not add `:auto-run` to the machine: a zero-argument signature
does not establish a safe caller context, stack budget or dependency
readiness. A platform or application may explicitly invoke a startup
behavior from a suitable context. The portable core owns no startup hooks.

### Invocation API and behavior binding

Select a typed call from the trait using generated metadata and maintained
C invocation helpers, backed by a bounded internal frame. Keep the stack
ABI for the opposite direction (behavior calling native code). The call
must not hard-code a behavior: its signature follows the trait, not the
name of a package.

Keep installation distinct from invocation as in the
[current machine API](../../core/bvm_vm.h). An optional `:preload` supplies
the initial image; otherwise the machine starts empty. An explicit successful
load binds one verified image until replacement or deinitialization. The
caller keeps its bytes live and immutable. Repeated runs reuse the active
instance, not a fresh installation. The interface ID identifies a contract,
not which behavior currently implements it.

### Invocation and failure

1. The caller selects an instance, not an entry. Reject busy, empty, wrong
   context, wrong arity, invalid references and incompatible aliases before
   binding anything. One active invocation per machine; no implicit queue.
2. After validating the complete frame, copy scalar arguments into read-only
   data slots in signature order and bind the typed objects to the bounded
   per-instance frame. Start the operand stack empty. Initialize local
   readiness state, not persistent state. The [direct-slot trial](../typed/README.md)
   tests the scalar part independently of object resolution.
3. Run synchronously within fuel. Validate dynamic bounds, readiness and
   narrowing before each affected access. Do not publish a result on fault.
4. Clear all borrowed bindings on every exit, including native faults.
   A rejected reentrant invocation must not clear the active caller's frame.
   Earlier successful writes and native effects are not rolled back.
5. Permit replacement only while idle. Safe replacement is the default:
   verify against an inactive plan and commit only after complete success.
   Rejection preserves the installed behavior, state, staged input and unread
   result. Successful installation resets behavior state, not caller objects.
6. Explicit force replacement may discard the old installation if reclaiming
   private state makes verification possible. It must not bypass verification.
   On late failure restore the firmware preload with fresh state, or report
   an empty VM if none exists. Report candidate failure separately from the
   resulting installation. Neither recovery nor installation executes code.

## 4. Scalar and aggregate rules

- `bool`, `i32`, `u32`, `f32` are the computation types; `void` has no
  result. Extend smaller signed and unsigned integers preserving signedness.
  Reject mixed arithmetic without explicit conversion; allow representable
  contextual literals. Ordinary assignments and parameter ranges are checked.
- Integer-to-integer casts retain low bits, `.checked` validates and
  `.saturate` clamps. None recovers overflow evaluating its input. For
  `f32` follow qualified target C `float` semantics and check representability
  before conversion to integers. No implicit integer/float mixing.
- `std.bit` supplies fixed-width operations. The trial discards high bits on
  left shift and checks counts. `std.float` is opt-in; `std.math` is separate.
  Keep arithmetic in native operations. Fuel measures instructions, not time.
- Fixed arrays retain element type and dimensions. `aref` denotes a place;
  `length` counts elements for a vector. Bounded text, character arrays and
  binary buffers are distinct logical types even if they share storage.
  `string` is immutable; `(string-buffer N)` reserves N bytes including NUL.
  Use ASCII bytes for embedded text. Reject embedded NUL and high-bit
  payload bytes; do not interpret arbitrary binary data as a string.
  `format` uses checked host plans and reports completion as a Boolean.
- `defvar` belongs to the installed behavior, not the trait. Register budgets
  include persistent storage plus peak simultaneously live locals by type.
  Aliases do not consume additional object storage. See the
  [native data plan](../native_banks/PLAN.md) for individual trial results.

## 5. Manifest and package obligations

| Artifact | Required meaning |
|---|---|
| `lizp.lock` | Stable scoped identities, previous names and retired IDs. Never deployed to the VM. |
| Firmware manifest | Canonical S-expressions; current trait signatures, type/member grants, function effects, supported versions, libraries and machine budgets. JSON is an inspection export. |
| Behavior package | Ordered public signature and only the imported operations, object paths, access modes and storage requirements used by this behavior. |
| Resolved plan | Firmware-approved descriptors indexed by compact local ordinals; no runtime name lookup. |

`dev` uses disposable build-local history, `auto` updates compatible tracked
declarations and `frozen` refuses drift. Use `:renamed-from` to preserve
compatible logical identities. A disabled capability is not retired. A
breaking change of units needs a different ID even if the scalar type matches.

The next **experimental** wire format must use a distinct discriminator,
not a changed interpretation of v1/v2, an unchecked prefix or a special
integer sentinel. Specify bounded section lengths and counts, scalar and
object signatures, member paths, operations and effects, storage classes,
literal/plan extents and code. For the transfer example the requirements are:

```text
signature: (borrow read sample, borrow read-write sample, u32) -> u32
place 0: argument 0 / sample.id : u16, read
place 1: argument 1 / sample.id : u16, write
operation: checked add(u32, u32) -> u32
```

An emitted reload of place 1 also requires read permission. Identities in
these records are stable numeric IDs, not the names shown here. Match the
public signature and exact native contracts, then verify the required rights
against current grants. Do not compare a hash of the entire firmware catalog.
Adding an unrelated field must not invalidate a field-only behavior. Whole
object copy, construction and array shape impose separate compatibility
requirements.

The target must independently validate framing, unique in-range IDs and
ordinals, root/type/member compatibility, permissions on **every** path,
operation effects, storage counts, initialization, stack types and joins,
fuel and scratch bounds. Reject unreachable or malformed instructions
according to the existing verifier rules. Cross-check code against the
declared plan, not just the manifest's names. The host report is not
authority. A wire match is not authentication.

Open before allocating a package version: exact record layouts, typed frame
ABI, maximum path depth, encoding for dynamic indices, scratch requirements
and evidence for compatibility across library revisions. The public design
does not require a new opcode to answer these questions.

## 6. Integration checkpoints

1. **Typed scalar signatures.** The [BVMT experiment](../typed/README.md)
   exercises multiple arguments, zero or one result, independent `f32`
   verification and checked `u16` boundaries. Generalize beyond its three
   signature helpers before proposing a production package version.
2. **Object arguments.** The [unified experiment](../unified/README.md)
   replaces position-specific wrappers with verified places for two `u16`
   paths. It tests nested fields, changing C offsets, missing permissions,
   null and stale arguments, and rejected replacement. Budget the two plan
   banks explicitly: fewer native imports do not imply lower total RAM.
3. **Storage and calls.** The [typed local trial](../unified/README.md#typed-local-construction-and-copying)
   infers a single invocation-local calibration register, constructs or
   copies it at entry and passes it to a non-retaining native. It rejects
   an uninitialized import and a second register. The [lexical trial](../unified/README.md#lexical-registers)
   adds conditional construction, two live objects, sibling reuse, checked
   joins and fault cleanup. The [generic plan trial](../unified/README.md#generic-scope-instructions-and-persistent-state)
   uses `ENTER u8` and `LEAVE` for two C types. It validates a constant
   `defvar` initializer at admission and applies it only after commit.
   Prefer that pair for further trials; do not assign production opcodes
   until plan identities, mixed-type limits and native arguments generalize.
4. **Arrays and strings.** The [indexed history trial](../unified/README.md#indexed-history-places)
   checks shape, index evaluation, bounds and narrowing for a fixed `u16`
   array. Prefer verified place descriptors over new opcodes for this case.
   Both verifiers must derive operand counts from the place. The
   [borrowed channel trial](../unified/README.md#borrowed-channel-elements)
   uses index-consuming `ENTER` plans, `with-slots` and an authorized native
   call. `LEAVE` invalidates the selection without clearing caller storage.
   The [text trial](../unified/README.md#scoped-ascii-text) checks ASCII,
   NUL termination, typed format plans and `ENTER`/`LEAVE` buffer lifetime.
   On overflow it returns false and clears the partial output. Generalize
   beyond two object lanes and one format site before fixing a package ABI.
5. **End-to-end.** The [monitor baseline](../monitor/README.md) exports
   one contract from discovery and the ledger, compiles an update with
   just the manifest, source and staged tools, and replays it on prebuilt
   firmware revisions. One machine uses a borrowed sample, counter,
   calibration copy, scoped ASCII buffer and shared admission workspace.
   Measure package, flash, RAM, binding/plan overhead, verifier scratch and
   stack. Measure latency on hardware, not from QEMU wall-clock time.

Run host negatives, sanitized execution and target admission at each step.
Keep release changes separate until the independent compiler and C verifier
agree on positive and negative vectors.
