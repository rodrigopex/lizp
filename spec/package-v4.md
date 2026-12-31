# BVM package v4: verified native locations

Package v4 is an opt-in fixed thread-machine profile over [ISA v0](isa-v0.md).
It extends the [typed scalar machine](package-v3.md) with invocation-scoped
borrows of caller-owned C structs. This profile cannot create, copy, retain,
return, index, or pass objects to native functions. The operand stack,
scalar data slots, and behavior-to-native calls still carry only scalars.
No package offset is interpreted as a C offset, pointer, or handle.

For owned values and native object operands, explicitly opt into the
successor [package v5](package-v5.md). Its metadata and instructions are not
part of v4.

## Wire format

Use the v3 format, with header byte 4 set to `4` and ISA byte 5 still `0`.
The entry type vector is the **scalar projection** of the complete
signature: omit object parameters, keep scalar parameters in order, then
include the optional scalar result. The header's `slot_count` still counts
only scalar slots, including the scalar argument prefix. There is one
additional section after the last native import and before code. All
multibyte integers are little endian. The section consists of:

| Record | Format and constraints |
|---|---|
| Object count | `u8`, 1..255. Combined scalar and object arity must fit 255. |
| Object parameter × object count | `position:u8`, `rights:u8`, `authority_id:u32`, `type_id:u32`. Position is zero-based in the **complete** ordered signature, strictly increasing. Rights are `1` (read) or `3` (read-write). IDs are nonzero; authority IDs are unique within the signature. |
| Place count | `u16`. `slot_count + place_count` must be at most 65535. |
| Place × place count | `authority_id:u32`, `representation:u8`, `rights:u8`, `depth:u8`, then `depth` path steps. Authority ID is nonzero. Rights are `1` (read), `2` (write), or `3` (read-write). Depth is 1..4. |
| Path step | `member_id:u32`, `child_type_id:u32`. Member ID is nonzero and scoped to the current type. The child type ID is nonzero at intermediate steps and zero at the terminal scalar. |

Places are strictly ordered by numeric authority ID and then by the
lexicographic sequence of numeric member IDs (a proper prefix sorts first).
No two records may identify the same authority and member sequence, even
if their other fields differ. Code follows immediately; there is no
padding, unclaimed section space, or extra feature flag.

| Representation byte | C field type | Operand stack type |
|---:|---|---|
| 1 | `bool` | `bool` |
| 2 | `int32_t` | `i32` |
| 3 | `uint32_t` | `u32` |
| 4 | `uint16_t` | `u32` (zero-extended) |

Other representations are invalid. Intermediate steps select embedded
struct members, never pointers, unions, arrays or dynamically selected
locations. `LOAD` and `STORE` keep their existing width and operand
encoding. In v4 only, scalar slots occupy ordinals `[0, slot_count)`;
place ordinal `j` occupies `slot_count + j`. Other instructions and other
readers keep their previous rules. `STORE` to a scalar argument is invalid.

As in v3, the fingerprint is an interface compatibility check, not
authentication. Use the canonical descriptor encoding with domain
`BVM-IFACE-v4` followed by one zero byte, and append the entire object/place
section verbatim **after** the import descriptors in the hash input. There
is no sleep trailer. Include neither the entire C catalog nor unused field
grants. Exact root signatures and required paths still need authorization
even if the fingerprint matches.

## Independent admission

Provision v4 explicitly; all other package and raw readers retain their
version semantics. Apply v3's framing, entry, native, scalar-slot and
capacity rules with the new section as part of framing. Malformed widths,
counts (including combined scalar and object arity above 255),
representations, rights bits and path ordering give `FORMAT`.
After the existing capacity checks:

1. Compare the complete object parameter vector to firmware authority
   (`INTERFACE` on mismatch, including positions, type and rights).
2. Check the plan capacity (`LOCATION_CAPACITY`). For each place, resolve
   the root authority to a provisioned object position, then resolve
   each member by ID in the current native type. Require the exact child
   type at every intermediate step and exact final representation.
   Intersect root rights with **every** member's rights. Reject missing
   bindings, mismatches and requests outside the intersection
   (`CAPABILITY`), including paths later unused by the code.
3. Check `LOAD` and `STORE` against their exact resolved place's requested
   rights and the scalar argument prefix (`CODE`). Verify complete
   decoding, edges, reachability, profile, typed stack shapes and joins,
   exact peak and fuel as in v3. `LOAD` pushes the representation's stack
   type, and `STORE` consumes that type. No additional verifier scratch is
   needed for the bounded path resolution.

The verifier writes plans only to the inactive bank and does not touch the
current image, active plans, caller memory or state on rejection. Successful
replacement resets scalar behavior state, not caller objects. Plans hold
approved C witnesses and positional indices, never borrowed object pointers.

## C provisioning and invocation

Use `bvm_init` on a generated machine, or `bvm_vm_init_locations` for
caller provisioning. The [C declarations](../core/bvm_locations.h) are
trusted: every projection must select the exact typed embedded member and
may not have other effects. Generated C checks types, addressability,
alignment, write qualification and object size at compile time. Firmware
type and member tables are immutable and strictly ordered by IDs. The
type size used for overlap checks is the real `sizeof` (1..65535 bytes),
not an estimate or a value from the package. A readonly member has no
write witness. Hidden C fields confer no package authority.

Use the generated ordinary C prototype or `bvm_vm_invoke_locations` with
the scalar signature and cells plus an ordered vector of object loans.
Each loan supplies the exact type ID, rights tag, and corresponding
`const void *` or `void *` union arm. Follow the lifetime, effective type,
alignment, disjoint backing and serialization preconditions in
[`bvm_vm.h`](../core/bvm_vm.h). In particular the caller must ensure that
the result, argument frame, package and VM infrastructure do not overlap
loaned objects. The low-level API cannot determine the actual C type or
lifetime from a pointer and a numeric type claim.

1. Reject uninitialized, busy, empty, wrong-profile, context and scalar-frame
   errors as for v3. Check the object count (`INPUT_COUNT`), null frame or
   object pointer (`ARGUMENT`), exact type and rights (`INPUT_TYPE`).
   All object spans must be disjoint if either of their two views is
   writable (`LOAN_OVERLAP`); read-only views may overlap. The same error
   rejects any object overlapping the VM, its backing and workspace,
   provisioning and authority tables, installed or retained preload bytes,
   signature, scalar cells, loan descriptors or result. This applies to
   v4 and later; opaque native user data remains the caller's responsibility.
   The portable
   check compares pointer equality across the two actual byte spans. It
   can detect a loan of an embedded subobject even at a nonzero offset.
   Ports guaranteeing byte-linear, ordered `uintptr_t` addresses for all
   data pointers may compile the core with `-DBVM_FLAT_ADDRESS_SPACE=1`
   for constant-time span comparisons instead of byte scans. Merely having
   `uintptr_t` is not sufficient on segmented or tagged architectures.
2. Only after successful preflight, copy scalar cells and run with an
   empty stack. Object loans are reachable only through the synchronous
   C invocation, not retained VM state. `LOAD` uses the const witnesses
   through the entire path. `STORE` uses writable witnesses; it checks
   representation before mutation. `u16` values above 65535 fault with
   `LOCATION_RANGE` rather than truncate.
3. Return or fault ends the loan. A busy reentry does not modify the
   active frame. A fault does not publish a scalar result or undo earlier
   writes or native effects. A subsequent invocation can supply different
   objects. Result publication does not stage a value in the instance.

The VM needs two caller-provisioned location plan banks with a shared
capacity per bank; the byte cost is `2 * capacity * sizeof(struct
bvm_location_plan)`. Target C witness tables and extents are separately
linked; the generated call helper uses one C `bvm_object_loan` record per
object argument and one `uint32_t` per scalar argument on its stack. There
is no object data slot or copy. Portable overlap checking is bounded by
the pair count and byte extents, outside instruction fuel, so qualify
actual call latency on the target.
