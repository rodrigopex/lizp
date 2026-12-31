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
of an extension payload. Code follows exactly those bytes. This checkpoint
recognizes no extension records: it accepts **only** an empty payload, with
all four length bytes present, and rejects nonzero lengths, unknown content
and trailing bytes as `FORMAT`. Future readers can define opt-in records in
this boundary without changing these empty-payload images or the meaning
of their places and instructions.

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
