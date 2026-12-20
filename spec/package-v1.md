# BVM package v1 over ISA v0

This is the package and resource contract for v1. See the
[counter](package-v1-counter.hex) and [named-only](package-v1-named-only.hex)
wire examples and the
[application interfaces](../PROJECT.md#two-application-interfaces).
Admission does not authenticate packages or authorize updates.

Package v1 adds typed scalar entries, persistent slots and bound native imports
around [ISA v0](isa-v0.md). An entry's code is one complete v0 instruction
stream, with branches absolute **within that stream**. `NATIVE` still indexes a
table; the package declares how that table is bound. The package layer adds
entry selection, typed arguments/results, verification, profiles and fuel.
Nothing here changes any v0 opcode, operand, raw assembler input/output,
`bvm_exec_raw(vm)`, or its trusted-host boundary. A raw stream is not a
package.

Only `bool`, `i32` and `u32` scalars are supported. No borrowed structured inputs,
references, separate locals, backward branches, inter-entry calls, blocking
execution, subscriptions or scheduling. Transport, authentication, activation,
state replacement/migration, and the concrete C API are not specified here.

## 1. Wire format

The input is exactly one bounded byte span. All bytes are 8 bits. Integers are
unsigned little-endian unless noted; `u8`, `u16`, `u32` occupy 1, 2 and 4 bytes.
Records are packed byte sequences, not C structures. There is no alignment
padding, trailing data, extension record, optional flag area, or string table.
Reject unsupported versions; do not fall back to raw execution. Field offsets
below are decimal and zero-based.

| Header offset | Encoding | Meaning |
|---:|---|---|
| 0 | 4 bytes | ASCII `BVMP` (`42 56 4d 50`) |
| 4 | `u8` | Package version, `1` |
| 5 | `u8` | ISA version, `0` |
| 6 | `u16` | Entry count, `1..65535` |
| 8 | `u16` | Slot count, `0..65535` |
| 10 | `u16` | Native import count, `0..65535` |
| 12 | `u16` | Total code bytes, `1..65535` |
| 14 | `u32` | Interface ID, nonzero |
| 18 | 32 bytes | Compatibility fingerprint (§3) |

After the 50-byte header, concatenate the entry records, slot records and
native import records, in that order, followed by exactly `code_bytes` bytes
of code. The metadata ends at `span_length - code_bytes`; its record counts
must consume exactly the metadata extent. Check bounds before subtraction,
multiplication, addition, narrowing or pointer formation. Specifically, check
that `span_length >= 50` and `code_bytes <= span_length - 50` before computing
the metadata end, and that each prefix and its type vector fit the remaining
metadata before reading them. A length/count that cannot fit is invalid, never
wrapped, saturated or truncated. Parse bytes without assuming alignment or
native endianness.

In the layouts below `types` is one `u8` per cell type, arguments first then
results, each in bottom-to-top stack order. Counts are unsigned, with zero
meaning empty. Type IDs are v0's: `0` = `bool`, `1` = `i32`, `2` = `u32`.
Reject any other ID. A `bool` cell must be 0 or 1; all `i32` (two's-complement
bits) and `u32` bit patterns are legal. Numerically equal cells of different
types are not interchangeable.

| Record | Fields in wire order | Rules |
|---|---|---|
| Entry | `id:u32, code_len:u16, stack_cells:u16, fuel:u16, profile:u8, argc:u8, resultc:u8, types[argc+resultc]` | Strictly increasing IDs. `0` is the optional default; it must have zero arguments. `code_len` and `fuel` must be nonzero; `stack_cells` is `0..65534`. Profile must be defined in §4. |
| Slot | `type:u8, initial_bits:u32` | The logical slot index is its zero-based record ordinal. One read/write persistent cell per record. Validate initial bits by type. |
| Native import | `id:u32, effects:u8, argc:u8, resultc:u8, types[argc+resultc]` | Nonzero, strictly increasing IDs. The `NATIVE` operand selects the zero-based record ordinal, **not** this ID. The effect byte must be `0x00`, `0x01` or `0x02`; see §4. |

The code region is partitioned into contiguous slices in entry-record order.
Each slice begins at the sum of preceding `code_len` values; the sum of all
lengths must equal `code_bytes`. Check each length against the remaining code
extent before advancing. An entry starts at byte zero of its slice. There is
no entry sharing, padding or cross-entry fallthrough/branch. The code bytes are
otherwise the v0 bytes, including `u16` `LOAD`/`STORE` operands (slot ordinal)
and `u16` `NATIVE` operands (import ordinal). Ordinals outside the declared
table are invalid even if physical storage is larger.

## 2. Stable interface and authority

The application assigns an interface ID to each distinct public contract in
its firmware/application family. Firmware selects one such contract for the
instance being verified; the package cannot select a different contract or
instance. Entry IDs and native IDs occupy separate namespaces scoped to that
interface. Assign them explicitly in a maintained registry, not from source
order, symbol addresses or a name hash. Keep IDs stable across builds and policy
revisions. Do not recycle a retired ID. An incompatible public entry contract
requires a new interface ID. An incompatible native contract (including changed
semantics without a type change) requires a new ID for that native. Slot
ordinals, import ordinals and code offsets are package-local, not stable IDs.

Firmware supplies the expected interface ID and **exact entry ID set** with
each entry's argument types, result types and profile. A named-only interface
does not list `0`. A package cannot add or remove entries, including the
default, relative to that contract. Firmware also supplies a native registry
of approved identities, typed signatures, effect flags, wrapper functions and
user/resource bindings. A package names any subset of registry IDs in its
import records; each row must match its registry descriptor exactly and resolve
to a callable wrapper. Unused imports are allowed but are checked and resolved
like any other import. An extra native in the firmware registry does not cause
a mismatch.

A per-instance grant is permission to import a native ID. All imported IDs
must be granted, independently of matching the registry or fingerprint; a
grant is not a substitute for the entry profile. Grants cover the specific
firmware binding and the resources that binding exposes. Packages cannot supply
function pointers, user pointers, capability grants or resource capacities.
Native wrappers must not use package-supplied scalars to select ungranted
resources or interpret them as addresses. The firmware also owns the actual
call contexts and bounded storage. A package cannot provision or subscribe to
anything by being verified.

Treat every package byte as an untrusted claim, including a byte embedded in
firmware. The verifier compares interface declarations against trusted firmware
descriptors; checks format, ranges, code, type flow, and effects independently;
derives all resource requirements and checks the stack/fuel claims. It does
not rely on compiler analysis. It cannot establish that a C wrapper
honors its semantics, effects, resource usage or lifetime rules: firmware
and its native code are trusted to uphold them. Successful verification is
neither authentication nor permission to admit an update.

## 3. Compatibility fingerprint

Use the 32 output bytes of SHA-256, in digest order (not a little-endian
integer or hexadecimal text). Hash this byte sequence, with no separators or
padding other than the specified NUL:

1. ASCII `BVM-IFACE-v1` then one `00` byte; `isa_version:u8`;
   `interface_id:u32`; `entry_count:u16`.
2. For every entry in increasing ID order:
   `id:u32, profile:u8, argc:u8, resultc:u8, types[argc+resultc]`.
3. `import_count:u16`. For every imported native in increasing ID order:
   `id:u32, effects:u8, argc:u8, resultc:u8, types[argc+resultc]`.

The producer writes the digest of this encoding. After exact descriptor
comparison, the verifier independently encodes the **firmware** interface and
the firmware descriptors for the imported IDs only, and checks the computed
digest against the header. The exact comparison makes this the same sequence
as the matched package projection; no double hash is required. The selected
native subset can change between compatible packages, so the digest is not a
single firmware-wide constant or a replacement decision. No code, slot
layout/initializers, lengths, fuel/stack claims, memory limits, grant set,
pointer values, native layout or host names enter the digest. It is a
compatibility check, not package integrity, a grant or an authentication
mechanism.

## 4. Native effects and profiles

Only these native `effects` bytes are well-formed: `0x00` (nonblocking with no
inline guarantee), `0x01` (`MAY_BLOCK`) and `0x02` (`INLINE_SAFE`, which
includes nonblocking). `0x03` and all other values are `FORMAT` errors. A
`MAY_BLOCK` descriptor is well-formed but is rejected as `PROFILE` if it
reaches the profile check, even if unused. In v1 a native may not wait for I/O,
a timer, a resource or a contested lock. In addition, each decoded call in an
`INLINE` entry must import an `INLINE_SAFE` native.

| Profile | Context and additional restriction |
|---|---|
| `0` — `THREAD` | Ordinary synchronous thread context in which firmware permits the bound wrappers. No blocking native, ISR or implicit scheduling. |
| `1` — `INLINE` | Synchronous non-ISR callback context, with trusted caller and firmware confirmation that the particular bindings are safe there. Requires `INLINE_SAFE` for every native call. |

At invocation, the trusted firmware boundary classifies the actual call site
using the actual context and firmware's safety policy for the selected
bindings, not the entry's declared profile or a supplied profile number.
The classes are disjoint: an eligible synchronous callback is `INLINE`, not
`THREAD` even when running on a thread; `THREAD` is an eligible ordinary
thread call outside a callback. Any site not established as one of these,
including any ISR or an unsafe callback, is `OTHER`. The match rule is total:

| Trusted caller class | `THREAD` entry | `INLINE` entry |
|---|---|---|
| `THREAD` | Match | `CONTEXT` |
| `INLINE` | `CONTEXT` | Match |
| `OTHER` | `CONTEXT` | `CONTEXT` |

`INLINE_SAFE` is a positive binding-specific guarantee, not inferred from
nonblocking. Firmware must account for caller-held locks, callback/publication
effects, reentrancy and resource bounds in the actual allowed contexts.
Profiles are not a general promise that a wrapper is safe in any thread or
callback. Both profiles allow application side effects. Wrappers must have
bounded resource use and bounded completion in the approved context, without
heap allocation in this subset.
Fuel bounds dispatch count, not the time or C stack used by a native.

Native calls retain the [v0 frame ABI](isa-v0.md#execution-and-native-abi),
not a generic C calling convention. The caller's stack prefix below the
arguments is preserved. Wrappers pop arguments last-pushed first and push
results first-result first. The call must have room for the declared results
after removing arguments. Negative wrapper return is `NATIVE_FAULT`;
otherwise the return must equal the result count and successful checked
frame operations must have consumed/produced exactly the signature. A failed
helper is sticky. Check the bits of all `bool` results before making results
available to the VM. A nonnegative return with a bad frame effect or result
encoding is `NATIVE_EFFECT`. Application errors such as errno are ordinary
typed cells when included in the signature. Frame references cannot escape
the wrapper; wrappers do not write VM state directly.

## 5. Independent code analysis and bounds

Decode every byte of every slice into v0 instructions, checking operands
even on paths not taken in a particular call. For a branch, require a target
at an instruction start, at or after the branch's next byte and before the
slice end. For `JZ` require both the target and fallthrough; they may be the
same instruction. For `JMP` require only the target. `HALT` has no successor.
Every other instruction must have a fallthrough instruction in the same
slice.

Reachability is structural from byte zero of each slice. Both edges of `JZ`
are possible, regardless of literal values or native semantics. An
instruction with no path from byte zero is invalid (`CONTROL_FLOW`), even
after a `HALT` or an unconditional jump. Check structural edges across all
slices, then structural reachability across all slices, before any `PROFILE`
or stack/type-flow checks. Code after `HALT` is not intrinsically dead; a
different forward path can reach it.

Analyze each slice from the argument vector at offset zero. At any join,
require identical incoming stack depths **and ordered types**. `PUSH` adds
its literal type; `LOAD` adds the slot type; `STORE` pops exactly the slot
type; `DROP` pops any single cell; `JZ` pops `bool`; `JMP` preserves the shape.
For `NATIVE`, the input shape must have at least `argc` cells and the top
`argc` cells, read bottom to top within that suffix, must exactly match the
declared argument types in order. Underflow or any differing type is
`STACK_SHAPE`. Remove that suffix, preserve the prefix, and append the
declared results in order. For `argc=0`, the suffix is empty and the
entire input shape is preserved before appending results. At every `HALT`
require the entire shape to equal the declared entry results. Underflow or
type mismatch is invalid regardless of whether particular inputs would
take that path or bits would fit another type.

For each entry independently compute:

- **Stack cells:** maximum depth including initial arguments and every pre-
  and post-instruction shape. A native consumes arguments before producing
  results, so it needs no additional operand cells beyond these shapes.
  Analyze within the declared stack ceiling; reject a shape exceeding it.
  An overstated ceiling also fails: the claim must equal the computed maximum.
- **Fuel units:** maximum number of instructions on an entry-to-`HALT` path,
  including `HALT` and counting each `NATIVE` as one instruction. Compute the
  longest path on the forward graph, not just a stack fixed point. Every path
  that does not fault reaches `HALT`; it visits at most the decoded instruction
  count (at most 65,535). The wire claim must equal the computed maximum, and
  that maximum must fit the firmware's per-entry fuel ceiling.

At execution start set fuel to the verified bound for the selected entry.
Before each instruction, fault `FUEL` if no unit remains; otherwise consume
one unit before dispatch. An instruction may use the last unit, including
`HALT`. A correct admitted program cannot exhaust the bound unless execution
departs from the verified model. Fuel does not time out or interrupt a wrapper.

## 6. Storage and verified lifetime

All provisioned limits are inclusive. Actual, correctly sized caller-owned
storage must back them; a numerical claim cannot make a buffer larger.
For a buffer supplied as a pointer and count, including the input span,
stack, data, resolved slots, scratch and invocation arguments, zero count
allows a null or unused nonnull pointer. Do not access that buffer or do
pointer arithmetic on its pointer at zero count. A positive count requires
a nonnull pointer to an appropriately sized live buffer. A null pointer with
positive count is a caller configuration error for verification or storage
provisioning, and `ARGUMENT` for an invocation argument vector. An empty
package span, including `(null, 0)`, still fails framing.

| Resource | Unit and requirement |
|---|---|
| Package span | Bytes, including all metadata and code; must fit the firmware package byte limit. One read-only span, no padding counted as code. |
| Operand stack | Cells (`uint32_t`, four bytes per cell), maximum of the independently verified entry requirements, not their sum. |
| Persistent data | Cells (`uint32_t`), exactly one per slot (four bytes per slot). Extra capacity is not addressable by bytecode. |
| Resolved bindings | Reference slots in caller-owned storage, one per import ordinal. Slot size is target ABI dependent, not on the wire. |
| VM runtime scratch | Zero additional variable-sized workspace bytes in v1; the operand stack holds arguments and results. No return stack or separate local/message workspace. |
| Verifier scratch | Caller-owned byte workspace, reusable across entries and released after verification. See the quota below. |

The instance and verified view use fixed-size bookkeeping. Apart from the
resolved binding slots, the view refers to the in-place package metadata and
code rather than requiring additional input-sized tables or copies.

For a slice of `L` bytes with `I` decoded instructions and claimed peak `S`
cells, the required verifier quota in bytes is

```
W = 2*L + I*(4 + S) + S
```

The package requires `max(W)` over entries, not the sum. This is a portable
capacity rule, not a required layout: it budgets a two-byte per-code-byte
instruction-ordinal map, one two-byte depth and one two-byte path count plus
`S` one-byte types per instruction, and `S` temporary type bytes. The limit
`S <= 65534` leaves a two-byte sentinel for an unreached row. `I` is counted
by independent decode; `S` budgets the analysis but does not establish the
runtime stack requirement. Check depth before writing a type vector into
that workspace. `W` is a mathematical byte count, not a 32-bit field; it
can exceed `UINT32_MAX`. Compare it exactly with the addressable byte
capacity made available by the caller's scratch span. Use checked,
sufficiently wide arithmetic before narrowing, or subtract `2*L`, `4*I`,
`I*S` and `S` from remaining
capacity in that order. For each product, skip a zero factor; otherwise
test `b <= remaining / a` before multiplying `a*b`, and check the final
`S` against the remaining capacity before subtracting it. The factors must
be representable before comparison, not silently narrowed. If any term
does not fit, reject as `VERIFY_SCRATCH`; do not wrap or truncate a quota
to make it fit.
No scratch alignment pad may be required beyond this quota; an implementation
may use less internally but uses the same admission threshold. No heap or
input-sized C stack storage in the verifier. Report its
workspace separately from the view/instance metadata, immutable firmware
registry, resolved binding storage, fixed bookkeeping/hash state, native C
stack and other platform resource costs. The formula is a budget, not a
measurement of target RAM.

An accepted view applies to **those exact bytes**, authoritative descriptors,
resolved wrapper and user bindings, grants and provisioned limits. The
verification inputs must stay live and immutable from the start of
verification through the view's last use; the resolved bindings must do so
from verification success. Changes require fresh verification, not a digest
comparison. Immutable program bytes/metadata may
be shared. Native objects referenced by a binding may change application state
under their own contract, but their identity, authorization and lifetime may
not change under the view. Mutable VM buffers are private per instance.
Stack/data must be suitably aligned typed cells and disjoint from one another,
the instance, binding storage and read-only inputs. Scratch and the unpublished
binding output must not overlap live VM or verification inputs. No view may
retain a reference into verifier scratch. Rejecting verification produces no
executable view and must not touch live VM state; unpublished output and
scratch may be overwritten. Verification never invokes a wrapper.

## 7. Invocation and fault cleanup

Firmware explicitly constructs an instance with a verified view and compatible
storage. For a new instance, initialize each declared persistent slot once
from the record's bits before invocation. Do not run the default at
construction, reset slots on each call or implicitly rerun after a fault.
Replacement and its state policy are separate decisions.

Execution is synchronous. A missing ID selector means ID `0`; an explicitly
supplied ID, including `0`, selects exactly that ID. If absent, return
`NO_ENTRY` without executing code or falling back. This includes a default
request on a named-only package. The caller supplies the exact argument count
and cell bits in declared order, subject to the buffer rules in §6.
The invocation boundary rejects a wrong count, null pointer with positive
count or noncanonical `bool` as `ARGUMENT`. With untagged cells, the trusted
caller is responsible for the declared integer interpretation. Copy arguments
from caller-owned input into the stack before running; the input must stay
live through the copy and be disjoint from writable VM storage. No borrowed
objects are passed or retained.

Callers serialize entry calls and result reads on an instance. The synchronous
busy guard rejects same-instance reentrancy as `BUSY`; it is not thread
synchronization. A busy rejection leaves the active invocation untouched.
For a nonbusy invocation attempt on a valid instance, invalidate earlier
results, then check entry ID, context (`CONTEXT` if incompatible) and
arguments, in that order, before running any code. A successful `HALT`
publishes the exact declared results in operand stack order, valid until the
next nonbusy attempt or the end of the instance's lifetime. If an API exposes
a result span, expose no pointer when the result count is zero. On fault after
starting execution, release the busy guard, discard invocation stack depth,
fuel and frame state, and report zero results. Stack contents need not be
zeroed and are not results. Persistent stores already performed and native
side effects remain; faults are not transactions and do not apply to other
instances.

## 8. Deterministic admission

The input is a byte span and a valid firmware descriptor/capacity set. Missing
or inconsistent trusted inputs are caller configuration errors, not a package
result. The names below are contract outcomes, not C enum values. Use the
first failing stage in this order, otherwise `ACCEPT`. Stages covering
multiple entries run in increasing entry ID order; scan instructions in
increasing slice offset. An implementation can combine work if it preserves
these outcomes.

1. `PACKAGE_CAPACITY` if the input span exceeds the package byte limit.
   `FORMAT` for a short header or wrong magic. `VERSION` for unsupported
   package or ISA version. `FORMAT` for any remaining wire framing, record,
   type, value or ordering error, including code slices that do not partition
   the declared code region. A defined but disallowed effect is not a wire error.
2. `INTERFACE` for a mismatch against authoritative interface/entry/native
   descriptors, missing or noncallable binding, or fingerprint mismatch.
   Then `CAPABILITY` if any import lacks a grant.
3. `DATA_CAPACITY` for insufficient data cells, then `BINDING_CAPACITY` for
   insufficient reference slots, then `STACK_CAPACITY` for any stack claim
   exceeding the provisioned operand stack, then `FUEL_CAPACITY` for any
   fuel claim exceeding the corresponding firmware ceiling. Passing these
   comparisons alone never establishes the claims.
4. `CODE` for any unknown/truncated instruction, bad literal or slot/import
   ordinal. Count instructions in each slice. Then `VERIFY_SCRATCH` if the
   workspace quota does not fit.
5. Across the entire package, check structural edges in entry ID and
   instruction offset order: `CONTROL_FLOW` for any invalid branch
   direction/range/boundary or missing fallthrough. Then check reachability in
   the same order: `CONTROL_FLOW` for any unreachable instruction. Only after
   these structural checks succeed for every entry, check for `PROFILE`:
   any imported `MAY_BLOCK` native or any `INLINE` call without the inline
   guarantee. An earlier entry's disallowed effect does not take precedence
   over a later entry's structural error.
6. Analyze flow in increasing instruction offset; propagate the fallthrough
   before a distinct branch target. `STACK_SHAPE` for an invalid transfer,
   incompatible join (detected when propagating an incoming shape), or bad
   `HALT` result shape. `STACK_CLAIM` if the initial argument depth exceeds
   the claim, or if a valid transfer's output depth before propagation
   exceeds the claim. After analyzing each entry, `STACK_CLAIM` if the claim
   differs from the actual peak; then `FUEL_CLAIM` if the claim differs from
   the longest path. Capacity or scratch checks may reject first if an
   invalid claim also exceeds a provisioning limit.
