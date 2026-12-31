# BVM package v6: indexed native locations

This opt-in thread-machine profile extends [package v5](package-v5.md).
It adds checked lexical selections of elements in fixed native arrays.
Prior package formats, raw ISA v0, scalar slots, and the v5 instruction
encodings are unchanged. No index is an address. The operand stack
contains only scalar cells, and application structs stay outside the core.

## Wire format

Header byte 4 is `6`; ISA byte 5 remains `0`. Use the v5 section order and
tables, including the v5 object signature and scalar projection. A `u32`
immediately after the place count gives the byte length of the complete
place table, not including the length field or the selection table that
follows. Each **place** carries these three bytes immediately after its
register index, before the path steps:

| Field | Width | Meaning |
|---|---:|---|
| Array step | `u8` | One-based path step selecting the array member |
| Extent | `u16` | Exact number of C elements |

After the last place and before the lifetime tables, exactly one `u16`
selection ordinal per place appears in the same order. Each ordinal is
one-based in the private selection cells, or zero for a direct place.

All multibyte values are little endian. For a direct place all three
fields are zero. Otherwise the extent is nonzero and the array step is
in `1..depth`. The step's child type or scalar representation describes
the **element**, not the array. Other steps must select ordinary embedded
members. A path can contain only one array step; an array is not itself a
scalar value, object operand or standalone root. The existing four-step
limit counts the array step once.

The strict place sort key is `(origin, root ID, register index, selection,
member ID sequence)`. A proper path prefix sorts before its extensions.
Zero requested rights are permitted only on a selected place whose path
ends at the array step: `ENTER` may bind an element without requesting
permission to access its value. All attached operations still require
their exact respective rights.

After the last native object operand table, a `u32` gives the byte length
of an extension payload. Code follows exactly those bytes. All four length
bytes are required even for the empty payload. Array-only v6 images keep
the original empty trailer and dense selection table. The only nonempty
payload defined here is the opt-in [ASCII extension](#bounded-ascii-extension).

As in v5, append the complete location section (including the extension
trailer) to the interface descriptors for compatibility checking under the
`BVM-IFACE-v6` domain and a terminating zero byte. This is not
authentication. C offsets, strides, addresses, and capacity inventories
are not serialized.

## Independent admission and execution

Apply the v5 checks except where specified here:

- **Resolve:** each C member must match the requested representation,
  child type and extent exactly. Every direct edge must have zero extent.
  Intersect the root and every edge's rights, including the array edge.
  A resolved path must have a nonempty effective grant even for a
  selection-only place, and the requested rights must be a subset.
  Reject incorrect shapes or rights with `CAPABILITY`. A selection
  ordinal beyond provisioned capacity is `LOCATION_CAPACITY`.
- **Enter:** if the destination is direct, use the v5 owning plan as
  before. Otherwise the destination path must end at the array step
  and source must be `65535` (no copy), or admission gives `CAPABILITY`.
  This `ENTER` consumes one `u32` (`STACK_SHAPE` on type/arity mismatch).
  It requires a live root, and its selection ordinal must not already
  be live. Check the full-width index against the extent before storing
  it in the cell or projecting any array element. An index outside
  `[0, extent)` faults with `BVM_ERR_LOCATION_RANGE`.
- **Use:** selected `LOAD`, `STORE`, readable copy sources, and native
  object operands require a live selection matching both the ordinal
  and the exact resolved root and path through the array edge. A live
  ordinal for a different array confers no access. Scalar load/store
  effects are unchanged; there is no array opcode or extra stack
  index on these operations. A scalar write checks narrowing before
  touching the element.
- **Join and leave:** the v5 complete ENTER-site sequence includes
  selections. An expired, mismatched, or duplicate live selection,
  exhausted scope capacity, or incompatible join is `LIFETIME`.
  `LEAVE` and fault unwind clear the selection cell, not the caller's
  object. Owning scopes still clear their private registers. Persistent
  defaults cannot address selected places.
- **Native aliasing:** ignore selection ordinals when testing overlapping
  native object operands. For the same root, coincident or prefix paths
  are rejected if either operand is writable, even for different dynamic
  indices in the same array. Different embedded member paths are
  disjoint. Distinct writable loans still must pass invocation preflight.

An invalid invocation or instruction fault does not publish a result.
Earlier successful stores, scalar state changes, and native effects are
not rolled back. A rejected safe image only changes scratch and inactive
banks; it neither resets state nor leaves a live selection. Successful
activation clears selection backing and owned state before defaults.

## Provisioning and resources

Use `bvm_init()` on a generated fixed machine,
`bvm_init_with_workspace()` on a generated planned machine, or
`bvm_vm_init_indexed()` for explicit fixed caller provisioning
(`bvm_vm_init_planned()` for planned caller provisioning). Select v6
with non-NULL `bvm_location_config.indexed` and `.lifetimes`, even if
their capacities are zero. Invoke via the generated C prototype or
`bvm_vm_invoke_locations()`. Reuse all v4/v5 effective-type, alignment,
disjointness, and serialization rules. In particular, writable loans
must be disjoint from private backing and no native may retain an operand
address. `bvm_vm_init_lifetimes()` remains v5-only.

The trusted member witnesses select the address of the **complete** C
array, not a pointer-valued field or its first element. An array witness
adds the exact extent and `sizeof(element)` as its stride. The generated
C checks the array type, extent, alignment and write qualification.
Only the checked index and trusted stride participate in projecting an
element. Witnesses are required only for the declared rights: v6 also
permits write-only members. Writes cannot silently demand a read.

In addition to the two location banks, v6 needs one `uint16_t` for each
provisioned selection cell. The resolved plan banks retain the v5 layout;
their selection ordinals stay in borrowed immutable wire bytes so earlier
private memory caps do not pay for v6. The lifetime scope stack uses one
`uint16_t` ENTER ordinal per live scope (owned or selected); no pointers
are kept there. Verifier scratch and fuel retain the v5 formulas. Index checks and
pointer projections are bounded work inside ordinary instructions;
the fuel count still does not bound time inside C natives or preflight.
Use the [public machine contract](lizp-machine-contract-v5.md) for resource
planning and the [host replay](../samples/host/indexed_locations/README.md)
for runnable examples.

## Bounded ASCII extension

This extension requires explicit `bvm_location_config.text` authority.
Its bytes, including the trailer length and all literal and format bytes,
are included in the existing v6 interface fingerprint. No additional
opcodes, scalar types, application types or persistent text are defined.
The extension does not read or write native array places.

### Payload records

A nonempty payload is at most 65535 bytes, with only these sections in order:

| Section | Fields in wire order |
|---|---|
| Header | `u8` kind = 1, `u16` buffer count, `u16` site count |
| Buffer rows | `u16` offset in private text backing, `u16` capacity in bytes (1..65535, including NUL) |
| Site rows | `u16` entry-relative instruction PC, `u8` kind, `u16` buffer ordinal or zero, `u16` data offset, `u16` data length |
| Data | The site data concatenated in site order |

At least one buffer or site is required. Site PCs strictly increase. Data
offsets are relative to the start of the data section and must equal the
sum of preceding data lengths, even for zero-length data. All data bytes
must belong to a row. Buffer ordinals are zero-based. Table sizes, lengths,
version and kinds are checked before processing any referenced data.

| Site kind | Operand reference | Data |
|---|---|---|
| 1: format | Buffer ordinal | `u8` argument count; one ISA type byte per argument (`i32` or `u32` only); then count + 1 chunks, each a `u16` length and that many nonzero ASCII bytes |
| 2: native buffer | Buffer ordinal | None |
| 3: native literal | Zero | Zero or more ASCII bytes `0x01..0x7f` followed by one `0x00` terminator |

The format chunks alternate with conversions, starting and ending with a
chunk. There is no runtime parsing of format directives. Reject embedded
NUL, high-bit bytes, unknown kinds, truncated records, invalid references
in site data, or surplus bytes with `FORMAT`.

### Admission and execution

- **`ENTER` and `LEAVE`:** with the ASCII extension only, an ENTER plan's
  destination `65535` indicates a buffer, and its source field is the buffer
  ordinal. It takes no stack input and performs no object copy. Both the
  per-buffer range and the complete scope stack are checked. Active
  buffer ranges may not overlap; disjoint lexical scopes may reuse the
  same range. A buffer use requires that exact ordinal to be active.
  Text scopes are included in the same full ENTER-site sequence checked at
  joins; `LEAVE` releases the innermost scope. Invalid ENTER references
  give `CAPABILITY`; non-live uses, overlapping live ranges or excess
  simultaneous scopes give `LIFETIME`. A row exceeding the private byte
  capacity gives `LOCATION_CAPACITY`.
- **`NATIVE 65535`:** this reserved ordinal is not a native import. It is
  legal only at a kind 1 site and may not have an object-call row. It
  consumes the declared integer types from the scalar stack, in order,
  and produces one `bool`. Type or arity mismatch gives `STACK_SHAPE`.
  Execution renders ordinary decimal, including negative `i32` values,
  into the live buffer. A complete result (including NUL) returns true.
  If any part does not fit, execution clears the whole buffer and returns
  false, not a fault. No native runs during formatting. An unguarded
  subsequent display sees the empty string, not old or partial text.
- **Ordinary `NATIVE`:** one kind 2 or 3 site is required at every call to
  an ID with a text grant, and forbidden for other IDs. This projected
  signature has no scalar or object arguments, and zero or one ordinary
  scalar results. Object and text grants on one ID are not combined.
  Incorrect or missing grants give `CAPABILITY`. An out-of-range native
  ordinal or row PC that is not an instruction start gives `CODE`; a row
  at an instruction of the wrong kind gives `CAPABILITY`.

The runtime zeroes the complete buffer on entry, normal exit and fault
unwind. Successful activation and deinitializing an installed image clear
the private text backing. An initialized empty machine leaves the backing
as supplied; rejected safe loads never write it. Persistent scalars and typed
copies continue to follow their existing state and lifetime rules. Native
calls borrow a NUL-terminated `const char *` via `bvm_native_read_text()`.
Invalid frame access is sticky; neither literal nor buffer addresses may
be retained or modified. There is no pointer on the operand stack.

Supply one private, disjoint `char` array (or NULL at zero capacity), a
text scope ceiling no greater than the total lifetime scope capacity, and
the immutable, increasing native IDs. The text array is disjoint from
scratch, package images, borrows, and all other backing. There are no
additional candidate banks: admission points into immutable framed wire
records. Fuel and verifier scratch formulas are unchanged; formatting
one site also takes bounded work proportional to the literal bytes it
copies, decimal digits it renders, and any buffer it clears. Fuel is an
instruction count, not a cycle or native-call latency bound.
