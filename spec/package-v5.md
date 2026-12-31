# BVM package v5: verified native object lifetimes

This profile extends [package v4](package-v4.md) for fixed, verified thread
machines. It adds statically provisioned C value registers, construction,
copy, persistence, and synchronous typed native object operands. It is
explicitly selected through [machine contract v4](lizp-machine-contract-v4.md)
or caller provisioning. No earlier package, private instance profile or raw
[ISA v0](isa-v0.md) reader interprets the new instructions or metadata.

The operand stack, data cells and results remain entirely scalar. Object
locations are roots plus typed paths, not pointers, offsets, array indices
or runtime handle values. The package cannot retain a caller loan, manage
memory, or grant itself access to a C type or native. There is no support for
sleep, arrays, text, plugin loading or Zbus here.

Fixed native arrays are available only through the separate opt-in
[package v6](package-v6.md) profile.

## Wire format

Use the [v4 framing and entry format](package-v4.md), modified as follows.
Header byte 4 is `5`; byte 5 remains `0` (the base ISA). All multibyte
integers are little endian. Nonempty object signatures still have the same
rules; the object count may also be zero. The combined original argument
arity is still limited to 255.

Places use this format, with the same count and scalar slot numbering:

| Field | Encoding |
|---|---|
| Root ID | `u32` nonzero: borrowed authority ID or owned type ID |
| Representation | `u8`: v4 scalar values 1..4, or 0 for an object |
| Rights | `u8`: 1 read, 2 write, 3 read-write |
| Depth | `u8`: 0..4; zero is legal only for a whole object |
| Origin | `u8`: 0 borrowed, 1 owning local, 2 persistent register |
| Register index | `u16`: zero for borrowed; otherwise ordinal within `(origin, type ID)` |
| Path | `depth` × `(member_id:u32, child_type_id:u32)` |

Each member ID is nonzero. A child type ID is zero exactly at a terminal
scalar; all object edges identify the exact child type. Sort places by
`(origin, root ID, register index, member ID sequence)`, strictly, with a
proper path prefix before its extensions. A place is an object iff its
representation is zero; object places are never legal `LOAD` or `STORE`
operands. When a metadata row below refers to a *place index*, it is the
zero-based ordinal in the place table (not the combined scalar-slot ordinal).
At most 65535 scalar slots plus places are representable.

The following tables immediately follow the last place and precede code.
Their counts are a fixed header of four `u16`s in table order:

| Table | Record layout |
|---|---|
| Enter plans | `destination:u16`, `source:u16`: two place indices; source `65535` means typed-zero only |
| Persistent defaults | `destination:u16`, `bits:u32`; strictly increasing destination place index |
| Native object call sites | `pc:u16`, `first:u16`, `count:u8`; strictly increasing code byte offset; count must be nonzero |
| Native object operands | `place:u16`, `position:u8`, `rights:u8`; records grouped by call site, in full argument order |

Each site's `first,count` range must consume the next contiguous operands
and the sites must partition the operand table, without gaps, overlaps or
trailing data. The three plan/default/site tables can each be empty.
Object position and rights are checked against the firmware grant, not
inferred from the scalar projection or a place's maximum rights. Native
import records are unchanged and use the scalar projection for arguments
(all object arguments omitted; scalar arguments in original order). Result
types remain scalar or void.

The interface fingerprint uses domain `BVM-IFACE-v5` and a terminating
zero byte, then the v4 descriptor encoding with the v5 section (object
parameters, places and all four lifetime tables) appended after the import
descriptors. It checks compatibility, **not authenticity**. The wire never
contains the firmware's sizes, witnesses, capacity inventory or addresses.

## Instructions and admission

All base opcodes retain their encodings and scalar effects. Only the
v5 package decoder also accepts:

| Bytes | Instruction | Scalar effect | Lifetime effect |
|---|---|---|---|
| `08 index:u16` | `ENTER` | None | Enter a checked plan, start an owned local |
| `09` | `LEAVE` | None | Clear and release the innermost owned local |

The trial's `u8` plan operand would stop at 256 sites even when the code,
places and fuel still fit. A `u16` operand uses the existing ordinal width
and leaves limits to the package and machine capacities. Neither opcode
depends on the C type. Each instruction costs one unit of fuel; fuel does
not bound C projection, zero, copy or native latency.

Apply v4 admission for framing, scalar argument slots, signature, grants,
effects and capacities. An owned root must match a provisioned `(type ID,
kind, index)` and carries initial read-write authority. Each member edge
intersects permissions as in v4. Resolve all places into the inactive bank,
not only ones used by reachable instructions. `ENTER` requires a writable
whole local root. Copy additionally requires that register's reviewed
typed copy witness and a readable whole object place of the exact same
type, including an embedded subobject. Defaults require a writable scalar
place rooted in persistent storage and a representable bit value
(including `bool` and `u16` limits). Passing a place as a native object
operand requires the exact type and granted access, including permissions
along its entire path. A const view of a writable place is allowed.

Each `NATIVE` dispatch still selects an import. Every call to a binding
with object arguments requires exactly one object-operand plan at its
instruction offset; no plan may refer to a scalar-only call or another
instruction. If either of two operands is writable, check that they do
not identify the same place or overlapping ancestor/descendant places.
Distinct paths diverging at embedded structure members cannot overlap with
the reviewed C witnesses. Distinct borrowed roots with writable authority
are checked against actual storage at invocation; owned roots are disjoint
by provisioning. Read-only aliases may coincide. Unauthorized places,
defaults and typed call plans are `CAPABILITY`. An invalid instruction,
ordinal, or call-site PC outside the set of decoded instruction starts
is `CODE`. Check those call-site PCs before reporting an absent or
unauthorized call plan.

The target separately verifies scalar shape/peak/fuel and object origins.
For a local place the matching register must have an active `ENTER` on
every path to each load, store, copy source or native call that uses it.
Entering a live register, overflowing the provisioned scope stack, leaving
an empty scope stack or halting with live owners is `LIFETIME`. At joins
the entire ordered sequence of active **ENTER sites** must agree, even if
the competing scopes refer to the same register and same plan. The site
offset and its unique incoming parent describe the sequence inductively:
after structural checks, a forward pass records the incoming top at each
instruction byte offset and the parent in the unused cell at the first
`ENTER` operand byte. This reuses the two-byte-per-code-byte workspace
after scalar verification. No extra verifier scratch, small-code
restriction, or fixed two-scope ceiling is used.

## C lifetime and storage contract

Initialize a generated machine with `bvm_init()`. For caller provisioning,
use `bvm_vm_init_lifetimes()`, `bvm_location_config` and
`bvm_lifetime_config`. Do not use `bvm_vm_init_locations()` to opt into v5.
Invoke with the generated typed C prototype or
`bvm_vm_invoke_locations()` (zero object count permits NULL). The latter
uses the scalar and loan projections from v4. All actual arguments,
result storage, descriptors, images and buffers must meet the v4
effective-type, size, lifetime, disjointness and serialization rules.

Register objects must be real, writable, correctly aligned C structures
of the named type, not untyped backing bytes. Firmware owns disjoint
register objects, backing and descriptors and must not lend or otherwise
access private registers concurrently. A zero/copy witness is ordinary
typed assignment with C value semantics, not a promise about padding or
secure erasure. Only plain reviewed types may be registered: no references
requiring lifetime management, owned pointers, flexible extents, unions
requiring active-member tracking, or user-defined resource lifecycles.
Review hidden fields too; C cannot infer that whole-object assignment is
safe from visible field abstractions. Projections, zero and copy witnesses
must not retain addresses, reenter BVM, fail or have unrelated effects.

Successful activation first clears **every** owned register (including
unused and persistent registers), before applying persistent defaults.
Safe rejection may modify scratch and inactive plan/binding banks only:
the current image, plans and objects are unchanged. Each executed
`ENTER` clears its destination, then copies if requested. Constructor
defaults execute locally as checked scalar stores after entry, not before
a branch. `LEAVE` clears and releases owned storage. On fault, the VM
unwinds all live locals in reverse entry order before releasing the busy
state. It does not roll back earlier persistent stores, caller writes or
native effects, and publishes no result. No alias clears borrowed storage.
Deinitializing an installed v5 machine clears its owned registers.

Native object addresses are resolved only inside the synchronous frame.
Generated adapters use exact `struct TYPE *` / `const struct TYPE *`
parameters; explicit frame wrappers use `bvm_native_write_object()` /
`bvm_native_read_object()` with object-projection ordinal and exact type
ID. A frame error is sticky. Native C must not retain the address, return
it in a scalar, or mutate through a read-only operand. It may affect
authorized mutable objects before returning or faulting.

## Resource requirements

The [v4 place bank formula](package-v4.md#c-provisioning-and-invocation)
and v3 scalar scratch formula still apply. The same place bank resolves
object and scalar terminal paths; other lifetime plans remain in borrowed
immutable image bytes. C provisioning adds typed register storage and
immutable descriptors plus `scope_capacity * sizeof(uint16_t)` private
backing. The scope stack records only register ordinals. Reports give
per-type local peaks and persistent register counts, peak scope depth,
number of enter plans, object call sites and defaults; use target `sizeof`
and the linked image for byte sizes. Provisioning and preflight overlap
checks, origin validation and native work are not part of invocation
fuel. No heap, runtime budget inference, or allocation in the verifier.

See the [host sample](../samples/host/native_lifetimes/README.md)
and its measured target resource comparison.
