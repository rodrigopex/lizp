# Archived native binding design and conformance scenarios

Author native declarations directly in Lizp. This contract covers the
[firmware-linked behavior](../../../PROJECT.md#firmware-linked-behavior) and
non-trait `--emit package` workflows. See the
[Lizp type rules](../../../frontends/lizp/README.md#evaluation-and-typing),
[package v1](../../../spec/package-v1.md)
or [ISA v0](../../../spec/isa-v0.md). It covers statically embedded scalar programs with
default and/or named entries, not generic FFI, structured values or native
references, new types/opcodes, multiple returns, external loading or OTA.

## One authoring source; two independent checks

Use the application-owned `.lizp` source for names, stable IDs, logical signatures,
entry profiles and fuel ceilings, native effects and C binding symbols. Generate
the C descriptors from those declarations rather than hand-maintaining a second
copy. Firmware compiles them against the actual C headers. Declarations in an
independently built program cannot change the authority already in firmware.

| Owner | Input and responsibility |
|---|---|
| Lizp compiler and host generators | Validate declarations; resolve canonical exports, compare the exact entry set and signatures, check scalar types, arity, literal ranges and effects, and compute stack/fuel and resource requirements. Reject entries above their declared fuel ceiling. Generate C declarations and wrappers from the **firmware build's trusted Lizp declarations**, never from package bytes or a resource report. |
| Firmware integration in ordinary C | Select the interface, instantiate `bvm_entry_authority` and the sorted `bvm_native_authority` registry from generated descriptors, supply real function/user bindings, explicitly grant selected IDs and provide storage/limits. Registry membership is not a grant. Lizp declarations do not contain pointers, physical sizes or instance grants. |
| Independent C verifier and caller | Pass the compiled registry and grant array in `bvm_package_authority`, plus real `bvm_package_storage`, package span and scratch. `bvm_package_verify` validates the supplied descriptors and independently checks byte framing, exact entry descriptors, imported IDs/signatures/effects/callability, fingerprint, grants, capacities, control/type flow, profiles, and exact stack/fuel. Only after `BVM_PACKAGE_ACCEPT` call `bvm_package_init`; invoke explicitly from a classified, serialized call site. The verifier does not run wrappers, certify their C semantics, or prove that a C pointer names a sufficiently large live allocation. |

Grants are a separate sorted, duplicate-free list of native IDs for the
specific firmware registry and its bound resources. Every package import,
including unused ones and compiler intrinsics, must be granted; no wildcard,
grant-by-name prefix, implicit arithmetic grant, or per-entry grant table.
Successful compilation does not promise admission. When generating a
target-verified embedded instance, `lizpc` takes explicit build-owned
`--grant` flags; for standalone packages, firmware C supplies grants.
Trusted embedded output follows the build-time rule below.
`user` comes only from trusted C and is tied to the
authorized object; a package scalar cannot be an address or select an
ungranted object. Firmware checks that required objects exist and are bound
before verification; a stateless binding may use null. Keep the package,
registry, resolved rows, binding identity and authorization live and unchanged
for the verified view's lifetime; verify again if any changes. Give each
instance disjoint writable VM storage.

## Package-mode source (host input, not the admission ABI)

Default `lizpc` instance output and explicit `--emit package` both read
one UTF-8 Lizp file with one `behavior` and literal top-level declarations.
The regular reader's byte, token, depth and
AST limits apply, including the 1,000,000-byte input limit. Declarations are
not macro-expanded. IDs and ceilings are integer literals, not expressions.

| Form | Validation |
|---|---|
| `(interface id)` | Exactly once. Nonzero `u32`. |
| `(entry-abi name id (arg-types ...) result profile [fuel-ceiling])` | One row per public entry, except for the embedded-only inference rule below. Unique name and `u32` ID; `:default` pairs with ID `0` and no arguments. Profile is `thread` or `inline`; an explicit ceiling is `1..65535`. If omitted, the generated C descriptor uses the exact compiler-computed instruction bound. |
| `(native name (arg-types ...) result c-function :id id :effects effect :binding kind)` | Qualified export or recognized `lizp.scalar.*` intrinsic; unique name and nonzero `u32` ID. Exactly one of each option, except for `:id` in the trusted embedded case below. Effects: `nonblocking`, `inline-safe`, or `may-block`. A `may-block` row can describe a registry member but cannot become a package v1 import. |

`(defnative name :args (...) :returns result :c-function symbol :id id
:effects effect :binding kind)` is the preferred spelling of the same binding
in package mode. Fields are unordered and cannot repeat. Optional `:kind`
defaults to `native.function`, the only supported native kind. The same ID,
signature, effects, and binding rules apply to both spellings.

Arguments are an ordered list of up to 255 `bool`, `i32`, or `u32` types.
The result is one scalar or `void`; `void` is not a cell. Both `u32` and
`type.u32` spell the same type. Types supply literal context but do not
implicitly convert already-typed scalars. Behavior and named entry symbols
are unqualified and non-reserved. Native names allow up to 16 namespace
segments, with segments matching `[a-z][a-z0-9_-]*`; reserved roots and
namespace/export collisions are rejected. Use the same `import`/`as`/`use`
rules as other Lizp names.

Binding kind `adapter` generates a frame wrapper calling a typed C function;
`frame` registers a handwritten `bvm_native_fn_t`. Intrinsics use `frame`.
C function symbols must be non-reserved external identifiers. The build
supplies the trusted C header with `--declarations`, not through the package.

For target-verified and standalone packages, assign IDs in the maintained
declarations, not from order, spelling, hashes, source locations or addresses.
Entry and native ID spaces are separate within
an interface. Review revisions against the prior interface and keep retired IDs
reserved in interface history; a parser cannot detect recycling from one file.
An incompatible public entry contract needs a new interface ID, and an
incompatible native contract needs a new native ID even if its signature is
unchanged (for example, changing a unit or an error contract).

With `--trusted-embedded` and no `--grant` options, the compiler assigns
omitted native IDs in qualified-name order, using the lowest available
positive IDs and skipping explicitly assigned IDs. These IDs are local to
the build, not a stable deployment contract. The build authorizes exactly
the declared natives imported by the behavior and generates bindings only
for those imports. Supplying `--grant` opts into explicit authorization:
all native IDs must be explicit and every import needs a grant. Neither
inference rule applies to target-verified or standalone package output.

Feed the normalized catalog into name resolution, lowering and
`emit_package`. Unlike the test-only
`FixtureInterface`, production supplies authoritative entry signatures and
fuel ceilings. Match the Lizp behavior by name and the complete source entry
set by named entries and default presence, and compare inferred/annotated
signatures with the matched `entry-abi` declarations. Lowering attaches those
IDs after matching by name and default presence.

With `--embedded-instance`, a source with no `entry-abi` declarations may
have just one no-argument default entry. The compiler assigns ID `0` and
thread context, takes the signature from the lowered entry, and uses the
exact computed instruction bound. This applies to both verified and trusted
embedded builds. If any entry ABI is declared, the declarations must cover
the complete entry set. Standalone package builds always require declarations.

Check the analyzer's real fuel before publishing output. Reuse the resolver's
exact `lizp.scalar.{i32,u32}.*` signatures for checked arithmetic, numeric
comparisons and representation-changing integer casts. Those rows are not callable
exports. Require a matching row only when lowering emits the corresponding
runtime call, not for a folded expression, an identity cast, or Boolean
short-circuit lowering. Missing or mismatched intrinsics are compilation
errors, not fallback C operations. Keep checked overflow and zero-divisor
faults, truncation toward zero for division, and the current explicit cast
bit/warning rules.

Sort entry and native records, generated descriptors and ID lists numerically;
preserve signature element order. Package imports are the emitted native
subset sorted by ID; `NATIVE` encodes an import ordinal, not that ID.
Whitespace, declaration order and equivalent Lizp aliases must not affect emitted
bytes, normalized C output or resource reports. Slot ordinals retain the
compiler's deterministic semantic ordering. Generate no timestamps, host ABI
values or absolute paths into artifacts. Standalone `.bvmp`, the resource
report, registry/wrapper C and optional exact-byte `const uint8_t` embedding
are separate products. Generation depends on the `.lizp` source and the
compiler; the C declarations header is a target compile dependency.
Only package v1 §3's `BVM-IFACE-v1` SHA-256 projection
(ISA, interface ID, exact entries, imported subset) goes in the package. C
reconstructs it from the authoritative descriptors; never hash source text or compare
a single firmware-wide digest. Names, binding symbols, ceilings, grants,
storage and code are not fingerprinted. A stale artifact that changes an
imported descriptor fails `BVM_PACKAGE_INTERFACE`; one that only changes
policy is judged against current policy. A change to an unused native or to
a name alone need not affect admission. Fingerprint equality is not integrity,
authorization or evidence of unchanged C semantics.

## C frame and provisioning contract

- Use `int fn(struct bvm_native_stack *, void *)`. Consume the argument suffix last-pushed first
  into typed locals, preserving the caller prefix. Pop all arguments before
  pushing results, in declared result order. Return the logical count (`0` or
  `1`); no extra operand cells, frame escape or direct VM state access. Check
  every helper and stop on failure. Dispatcher checks available argument and
  result cells before the call (`BVM_ERR_STACK`), faults a negative return as
  `BVM_ERR_NATIVE_FAULT`, and faults a nonnegative count mismatch, sticky
  helper error, incomplete stack effect or noncanonical Boolean result as
  `BVM_ERR_NATIVE_EFFECT`. These checks do not validate arbitrary C code.
- A generated `adapter` thunk calls `result_type symbol(void *user, args...)`
  directly, where `args...` here denotes the fixed, fully prototyped argument
  list in signature order, **not C varargs** (just `void *user` for zero
  arguments). Map scalar types exactly to `bool`, `int32_t`, `uint32_t` and
  empty results to `void`. Both an `adapter` and a `frame` function must have a
  full prototype in a shared header included by its C implementation and
  generated callers/registry. Require strict-prototype diagnostics as errors
  on host and Zephyr (e.g. `-Werror=strict-prototypes`; reject old-style
  definitions as well). Additionally require an exact compatible function
  pointer type at build time (e.g. C11 `_Generic` on `&symbol`) and link the
  implementation. No function pointer casts. A declaration such as
  `int32_t sampling_start()` is not a prototype.
- The generated thunk performs only cell encoding/decoding and frame checks,
  not fallible adaptation to a physical API. Check Boolean argument bits are
  `0` or `1` before converting, and encode true as `1`; untagged integer cells
  do not carry a runtime type marker. Decode `i32` with `bvm_cell_as_i32`;
  encode via defined conversion to `uint32_t`. Any trusted C code adapting
  to a physical API must prove that the full relevant range fits or check the
  value **before** every potentially lossy conversion, in both argument and
  result directions. Typed locals, layout assertions and checked copies can
  establish representation properties, not numeric representability. Validate
  needed properties in the actual Zephyr build, never using host C sizes.
  Fallible physical conversion reports an application error through a declared
  `i32` status, or uses a handwritten `frame` wrapper when the contract calls
  for a true VM fault. A `void` or value-only `adapter` has no failure
  channel and must not use a fallible conversion.
- A declared application status is one `i32` result: on `-ERANGE`, push its
  bits and return `1`, not `-ERANGE` from the wrapper. Domain/representability
  failures that the application API defines as status use that result; broken
  frame input and checked-arithmetic traps are VM faults. A `frame` wrapper
  can report these directly with a negative return; a generated `adapter`
  thunk faults on its own failed frame checks, not on an application return.
  The sample's C caller requires one valid writable `int32_t` destination for
  status. A null destination returns `BVM_ERR_ARGUMENT` **before** calling
  `bvm_exec_entry`: no invocation, no output write, and previous published
  VM results stay valid. After an actual nonbusy invocation attempt the
  previous results are invalidated; a VM fault publishes zero results and
  leaves the caller's destination untouched. On success decode the one cell
  from `bvm_package_results` into the destination before the next nonbusy
  attempt. No new variable-size result buffer interface. A VM fault does not
  undo completed stores or native effects, including any effect of the wrapper
  that faulted. No rollback or implicit retry.
- A grant does not certify context. v1 forbids waits and ISR execution;
  `INLINE_SAFE` additionally requires a binding-specific callback guarantee
  accounting for locks, reentrancy and publication. C classifies the actual
  call site as `BVM_CALL_THREAD`, `BVM_CALL_INLINE` or `BVM_CALL_OTHER`; the
  core checks the exact profile match, and its busy guard is not a lock. Native
  code is bounded, heap-free and synchronous for the approved context. Fuel
  bounds VM dispatches, not time or native C stack.
- Provision explicit package bytes, `uint32_t` operand/data cells, typed
  resolved-reference slots, verifier bytes and fixed view/instance objects
  in C. Derive capacity claims from actual arrays; use null/count zero where
  appropriate. Compare the report to C's budget, never grow or infer authority
  from the report. Stack and scratch use maxima across entries; data includes
  both persistent and compiler-private backing cells. Scratch follows package
  v1 §6 and is not retained. Report the portable counts separately from target
  registry/embedding bytes, pointer and object sizes, native stack and OS
  overhead. Measure exact flash/RAM/native-stack costs when the target allows
  it; otherwise label the evidence and any unmeasured part.

## Setup conformance fixture

The complete declarations and behavior are in
[`setup.lizp`](../../../tests/fixtures/native_setup/setup.lizp). Invalid variations:

| Replacement | Host result |
|---|---|
| Add a second `(interface 4101)` | Duplicate interface; there is no last-one-wins rule. |
| Change ID `21` to `11` | Duplicate native ID across export and intrinsic. |
| Use fuel ceiling `65536`, ID `t`, or ID `0` for a named entry | Out of range, wrong type, or wrong default pairing. |
| Name a behavior `nil` or an entry `type` | Boolean literal or reserved name. |
| Add a `:user` option to a native | Unknown option; C owns user bindings. |
| Give `lizp.scalar.i32.eq` an `i32` result | Intrinsic signature mismatch. |

C binds IDs `11`, `12`, `13` to the same preallocated sampling object and
`21` to the stateless comparison; grant exactly `[11,12,13,21]`. The component
accepts period `1..60000` ms and threshold `0..100`, returns `-ERANGE` without
changing its field otherwise, and records `started` when both settings are
present (`-EDOM` otherwise). `start` is an in-memory state change for the
smoke test, not a timer or thread. `low-power` and `normal` select period
settings, not different execution contexts. C explicitly calls the default,
then the named settings by ID. A second static package that changes `35` to
`101` exercises the error path without changing component C or authority.
Changing the default's period from `1000` to `0` exercises the first setter's
failure. The compiler emits all three variants at
228 package bytes, 2 operand cells, 2 compiler-private data cells, 4 binding
slots, 262 verifier bytes, and fuel `18`, `3`, `3` in entry ID order. Use
these as host test capacities, not target RAM estimates.

| Regression | Required evidence |
|---|---|
| Host declarations and artifacts | Reject malformed UTF-8, over-limit files and names, duplicate or invalid IDs, unknown options and invalid types/effects/profiles. Compare `entry-abi` declarations to the source entry set and signatures. Wrong native arity/signedness, out-of-range scalar literals, missing intrinsics or default fuel ceiling `17` (claim `18`) fail before emission. Reordered declarations and qualified/aliased/exposed Lizp emit identical artifacts for equivalent inputs. Compare an independent fingerprint/descriptor vector and check embedding against the standalone bytes. |
| Generated adapter conformance | Exercise generated `bool probe(void *user, bool, int32_t, uint32_t)` and `void record(void *user, uint32_t, int32_t, bool)` thunks. Verify argument order and user binding, a sentinel prefix unchanged below the consumed suffix, both Boolean values encoded canonically, and zero cells pushed for `void`. Cover `INT32_MIN`, `INT32_MAX`, `0`, and `UINT32_MAX` in the appropriate arguments. In a conversion-to-narrower-API status fixture, cover the last representable and first unrepresentable value and verify the latter reaches no physical call. Negative C builds must reject a missing declaration, `symbol()` without a prototype, an old-style definition, wrong signedness/order or result, and varargs. |
| Host admission | Run the unchanged verifier against embedded bytes and independent firmware authority. Compile under a valid test manifest changing named ID `2` to `3`, with corresponding digest; reject against the original firmware with `BVM_PACKAGE_INTERFACE`, separately from stale signature/effects or corrupted digest cases. Remove one grant with identical bytes/registry → `BVM_PACKAGE_CAPABILITY`. For each `BVM_PACKAGE_PROFILE` test, keep package descriptors and digest matched to authority, grant all imports, and provide valid code and capacities: an `INLINE` entry calls a `NONBLOCKING` native, or a `THREAD` package imports a `MAY_BLOCK` native. Exact report capacities accept; independently set bytes/data/binding/stack/scratch one short and the default's fuel ceiling to `17` against claim `18`. Require the corresponding `BVM_PACKAGE_*CAPACITY` (`BVM_PACKAGE_CAPACITY` for bytes) or `BVM_PACKAGE_VERIFY_SCRATCH`. No wrapper calls or live-state writes on rejection. |
| Host execution | Check call order, state, invalid inputs and contexts, application errors, native faults and invalid frame effects. Rejected output preflight preserves a result; actual faults clear it without rolling back prior effects. |
| Zephyr execution | Run the [setup Ztest](../../../tests/zephyr/setup/README.md) in QEMU with the same component, generated C and package bytes. A build alone does not establish execution. |
