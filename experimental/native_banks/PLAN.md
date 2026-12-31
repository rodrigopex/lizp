# Native data plan after the register and slot experiments

Design notes, not a released language or package contract. The [bank](README.md)
and [slot](slots/README.md) results cover fixed scalar fields, not general C calls.

## Firmware and behavior contracts

- `import` is the only hand-authored source of C bindings. Group names by
  kind and declare native execution effects on the function import. Neither a
  trait nor a behavior can override them. Keep the C header authoritative for
  declarations and reject missing or conflicting safety information rather
  than inferring safety from a prototype. `defctype` and `defextern` in the
  discovery catalog are generated descriptions, not another input to maintain.
- Start with `import` forms directly inside `vm-trait`, not a separate
  interface module or a second list repeating the imported names. Resolve
  needed types transitively; knowing a type does not grant access to an
  object. The machine supplies concrete bindings and capacity. The target
  independently checks grants, context, signatures and resource requirements.
  Defer sharing imports across traits. The existing Zephyr experiment still
  separates the discovery fixture from its generated scalar trait.
- Put typed parameters in the trait. Write `(behavior name ((a u16) (b f32))
  :requires trait ...)` with explicit positional types checked against the
  trait and independently chosen local names, or `()` for no parameters.
  Support scalar and authorized native object arguments, initially with one
  scalar result or `void`. These are design targets; the current fixed machine
  still takes and returns one `u32`.
- [Integrated argument model](../integrated/DESIGN.md): aggregate arguments
  implicitly borrow caller storage for one synchronous invocation. `(const T)`
  is read-only; `T` requires a writable binding. Aliases retain permissions and
  lifetime. Keep C pointer syntax in discovery and adapters, not behavior code.
- Check replacement compatibility against what the behavior actually uses.
  Discover the complete current C type (or explicitly mark it opaque), but
  do not reject an old behavior solely because an unrelated field was added.
  Resolve its required field identities against current firmware, never stale
  offsets. Include construction, array shapes, whole-object operations, access
  rights, effects and capacity where required by the behavior.
  The [firmware replay](../compatibility/README.md) demonstrates this for
  scalar adapters. Maintain historical operation IDs: changing units without
  changing a wire signature is invisible to the target if the ID is reused.
- Preserve the eight instructions. Keep bitwise operations in scalar libraries
  with defined fixed-width semantics. Fuel counts VM instructions, not elapsed
  time inside native calls. Defer a separate native-cost budget.

## Automatic identities and `lizp.lock`

- The proposed import workflow has no hand-assigned `:id`, even as an
  override. Host tooling allocates stable numeric IDs and records them in
  a version-controlled, canonical S-expression `lizp.lock`. This does not
  change the explicit IDs required by existing v0.1.0 forms.
- Allocate monotonically within each namespace: traits within an application
  family, operations within a trait, members within their containing type.
  Preserve existing assignments across declaration reordering and C refactors.
  Explicit retirement permanently reserves the number. Absence from one
  board or configuration is not retirement.
- A C symbol change alone needs no migration if the logical name and contract
  remain unchanged. For a public Lizp rename, declare the previous name on
  the new import, for example:

  ```lisp
  (sensor.fetch sensor_fetch_sample
    :renamed-from sensor.read
    :effects nonblocking)
  ```

  Validate the old contract and preserve its ID. Record the rename so a
  repeated build is a no-op. Never guess a rename from similar declarations.
  Binary compatibility does not automatically create a source alias.
- Reject incompatible changes under an existing identity. Allocate a new
  identity through an explicit migration or retain the old contract through
  an adapter. Check declared semantics as well as signatures and effects.
- Ordinary tracked builds automatically record compatible additions and
  compatible renames declared with `:renamed-from`. Validate all changes
  before writing `lizp.lock`. Breaking changes, identity conflicts and
  permanent retirements require an explicit developer decision.
- CI and release builds use frozen mode: fail if `lizp.lock` is missing or
  needs an update, without creating or modifying it.
  The lockfile tracks history; the firmware manifest lists current grants;
  packages import only what they require. The target never reads `lizp.lock`
  and bytecode continues to use package-local indices.
- The [lockfile experiment](../lockfile/README.md) supports using `dev`
  before publication rather than exposing a separate scratch mode. Keep
  replaceable packages compatible within a build-local session. A clean
  build or incompatible edit starts a new session. Seal VMs independently
  when replacement is unwanted. Rebuild from source in tracked mode before
  distributing packages.

## Strings: bounded C text, not Unicode operations

The [format experiment](../strings/README.md) exercises literals, borrowed
text and one writable buffer without changing the ISA. This is not release
compiler support. Keep source decoding distinct from the runtime
representation. Store immutable literal bytes in the behavior package
with a trailing NUL. `length` counts bytes before NUL, not Unicode characters;
indexing is zero-based and excludes the terminator. No target UTF-8 decoder
or normalization. Binary data with embedded zeros remains a byte array.

- Verify package extents, termination and each imported parameter's byte
  limit. Annotate string semantics, capacity and lifetime explicitly; a
  `const char *` prototype alone is insufficient. Native calls cannot retain
  temporary pointers. Never scan beyond the firmware-guaranteed readable
  extent. Distinguish empty `""` from an absent pointer.
- Use the same fixed C array storage and `:registers` provisioning for
  `(string-buffer N)` and `(array char (N))`, but keep their types distinct.
  A buffer starts empty; `capacity` is N including NUL and `length` is at
  most N−1. An array's `length` is N and it need not contain a terminator.
  Do not implicitly treat an arbitrary array as text or allow array writes
  to invalidate a string. No heap or implicit resizing.
- Prefer compact, host-compiled plans for `(format destination literal args...)`.
  Validate the restricted C `%` directives and argument types at compile
  time. Deduplicate package literals. Reject provable overflow on the host;
  return `t` for complete output and `nil` for runtime truncation, leaving a
  terminated prefix. Verify plan bounds before execution. No unrestricted
  variadic calls, runtime format parsing or additional VM instructions.
- Use `?` for new predicates; absence (`null?`), empty text (`empty?`) and
  provider-specific validity are distinct. Keep Zephyr logging in a future
  `zephyr.lizp` integration; deferred consumers must copy or otherwise
  guarantee the text lifetime.

## State belongs to the installed behavior

Do not add `:stateful` to the trait or machine. A behavior may introduce or
remove `defvar` without changing its interface. Check actual storage needs,
not a statefulness flag. On an unsealed machine, reserve data cells and typed
registers beyond the preload minimum when future behaviors may require them.
Also budget stack, bindings, scratch, package size and fuel.

Successful installation initializes fresh behavior state. Rejection preserves
the previous state. Neither event resets unrelated firmware-owned variables.
Loading a different program for every notification does **not** preserve
per-handler state across loads. Report that lifecycle in integration tooling;
never silently promise persistence or disallow state for all replacements.
Test a no-state preload, a stateful replacement, repeated execution, an
oversized rejected replacement, and a successful reload that resets state.

## Passing typed registers to native functions

The [object call experiment](calls/README.md) exercises two approved pairings
on the stock VM. Prefer shared wrappers with fixed records for statically
selected registers and a checked index within an authorized array for `aref`.
Do not pre-generate every possible object combination. A production object
contract and on-target measurements are still open.

Use the registers themselves as storage for C object arguments. Start with
statically selected registers and firmware objects (Model A). Separate **which
object** a call uses from **what values** the behavior computes at runtime.

For `(sensor.calibrate sample config offset)`, resolve the sample and
calibration bank indices at admission. A generated adapter takes their typed
addresses from the machine, pops the scalar offset and pushes the C status.
Check the function grant, type, bank bounds, writability, initialization and
non-escaping lifetime. No bytecode-supplied addresses. A rejected replacement
must leave the previous bindings and objects usable.

Compare specialized wrappers with per-call binding records that reuse one
wrapper per function. Measure firmware size, metadata per call site, stack
and latency. Test two calls to the same function with different objects,
read-only arguments, missing registers, reentry and failed replacement.

## Language and storage decisions

- Infer per-type counts; allow explicit `:registers` on the machine.
  Reserve persistent objects plus the peak simultaneous locals of each type.
  Persistent `defvar` registers live across invocations, not across successful
  behavior replacement. Borrowed invocation data cannot escape into `defvar`.
- Initialize eligible native objects with typed C zero initialization, not
  raw byte clearing. Initialize locals at construction and persistent objects
  on successful installation. Defer custom `:initializer` hooks. Exclude types
  requiring special setup until the contract supports them.
- Local aliases do not copy. Reject whole-object `setf` for C aggregates;
  writable fields remain assignable. For Lisp structures, assigning a
  variable rebinds it to the same object; `copy-<type>` requests a shallow copy.

## Scalar contracts

- Four computation types: `bool`, `i32`, `u32`, `f32`. Each uses one 32-bit
  operand cell; `void` produces no cell. Keep type information in the contract
  and verifier, not runtime cell tags. No new arithmetic opcodes.
- Allow `i8`, `u8`, `i16`, `u16` on locals, persistent variables, constants,
  native fields and signatures. Preserve declared ranges on writes and calls.
  A VM scalar still costs one cell; native storage retains its actual width.
  Promote narrow integers to `i32` or `u32` preserving signedness. Reject
  mixed signed/unsigned arithmetic and comparisons without explicit conversion.
  Contextual integer literals must fit. Keep `bool` separate from numbers.
- Ordinary integer assignments remain checked. An explicit integer-to-integer
  cast `(u8 300)` keeps the low eight bits (44), consistent with `i32`/`u32`.
  No separate `u8.wrap` alias. `(u8.checked 300)` is a compile-time error;
  if the value is dynamic, an out-of-range checked conversion faults before
  the destination is modified. `(u8.saturate 300)` yields 255. Apply the
  same conventions to signed widths, interpreting retained bits as two's
  complement. Conversions do not suppress overflow in the input expression.
- Keep ordinary integer arithmetic in `std`. Opt in to `std.bit` for Lisp
  operations such as `logand`, `logior`, `logxor`, `lognot`, `ash` and
  `logbitp`. Specify fixed-width shift and signed edge cases before shipping.
- Opt in to `std.float` for `f32` on qualified binary32 targets. Use C
  `float` storage, representation-preserving cell transport and native
  operations. No implicit integer/float mixing. Follow the target C `float`
  semantics under the qualified build flags and floating-point environment.
  Do not turn defined NaN or infinity results into VM faults. Only rely on
  floating division by zero producing a defined result where the target
  contract guarantees it; otherwise guard before dividing. Reject non-finite
  or unrepresentable results before casting to an integer. Measure software
  and hardware floating point separately, including the cost of granting
  unused operations.

## Arrays: Common Lisp surface, fixed firmware storage

The [array place experiment](arrays/README.md) compares checked helpers and
private opcodes on the same vectors. Both support the same source forms.
Keep helpers as the baseline pending target measurements.

Use `(array element-type (dimensions...))` for `defctype` members, e.g.
`(array channel (8))` rather than the bank fixture's experimental
`(array 8 channel)`. Start with fixed, nonempty rank-one arrays. Reject
unspecified dimensions, adjustable arrays, fill pointers and pointer decay.
Check the declared shape against C and bound all storage calculations.
No runtime allocation, resizing or implicit whole-array copy.

- `length` on a vector returns its fixed extent. A separate `count` member is
  application data, not an implicit fill pointer. `array-dimension` takes a
  zero-based axis; `array-in-bounds-p` checks indices without accessing data.
- `(aref vector i)` is a zero-based place. `(setf (aref vector i) value)`
  evaluates the vector, index and value once, in order, and returns the
  stored value on success. Reject known out-of-bounds indices at build time;
  checked dynamic accesses fault before an invalid read, write or address
  calculation. Never clamp or wrap. Validate narrowing and respect `const`.
- An aggregate element designates the original C object. Support field access
  and `with-slots` without copying. Capture the index once for the whole
  binding. Reject whole-element replacement for C structures. Start with
  constant selection; dynamic object arguments require a checked, authorized
  array binding and a bounded borrow, never an address supplied by bytecode.
- For behavior `dotimes`, first allow statically known lengths of fixed
  arrays within the existing expansion limits. Evaluate the count expression
  once; never erase effects when folding. Account for expanded code, stack
  and worst-case fuel. Keep the static configuration language unchanged.
  Defer runtime trip counts until we can prove a bound. For now, iterate
  the fixed extent and guard the body using a captured active count.

## Still to investigate

1. Measure indexed access on target and compare against bulk native operations
   for common loops. Later consider fixed multidimensional arrays with
   `(aref matrix row col)`.
2. The [header discovery experiment](../native_discovery/README.md) compares
   Zephyr SDK Clang AST and targeted Arm GCC DWARF on a standalone header.
   The [Zephyr follow-up](../native_discovery/zephyr_app/README.md) validates
   `(import "header.h" (:kind ...))` against two configured Zephyr translation units.
   Keep discovery separate from trait grants and machine resources.
3. Use a versioned S-expression firmware manifest as the canonical input to
   independent compilation; JSON is an optional inspection export. The
   [manifest experiment](../manifest/README.md) demonstrates one scalar
   machine, a read-only field accessor, stable identities, effects and six
   resource limits without runtime addresses. Extend this to multiple machines,
   native logical types and direct member permissions. Target verification
   remains authoritative. Define compatibility and migration separately from
   the existing native manifest and the experimental slot prefix.
4. Validate on embedded targets before proposing changes to the production
   compiler, verifier or package format. Keep plugin and Zbus work separate.
