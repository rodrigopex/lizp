# Lizp public machine contract v3

Contract v3 exports a replaceable [native-location machine](package-v4.md).
It inherits [contract v2](lizp-machine-contract-v2.md) except as described
here. Versions 1 and 2 continue to describe their existing machine
profiles. A contract is host-side data, not authority to deploy an image.

```lisp
(machine-contract bridge :version 3 :package-version 4
  :trait transfer :interface-id 9401 :entry-id 1 :profile thread
  :args ((const sample :id 101) type.u32 (mut sample :id 102)) :result type.u32
  :stack-cells 3 :data-cells 4 :binding-slots 2
  :scratch-bytes 256 :package-bytes 256 :fuel 30 :location-slots 4
  (native-struct sample :id 10
    (member payload :id 1 :type payload :rights read-write))
  (native-struct payload :id 20
    (member count :id 1 :type u16 :rights read-write)))
```

- The complete signature includes 1..255 borrowed parameters and any
  scalar parameters in order, with at most 255 total. Each object specifies
  its mode (`const` or `mut`), a declared type and an explicit authority
  ID. The result can only be a scalar or `void`.
- A declaration is `(native-struct NAME :id ID (member NAME :id ID
  :type TYPE :rights RIGHTS) ...)`. There is at least one member per type.
  The member type is `bool`, `i32`, `u32`, `u16` (a field representation,
  not a behavior argument/result type), or the name of a declared native
  structure. The type graph must be acyclic. Rights are `read` or
  `read-write`. Type IDs are unique in the catalog, member IDs unique
  within their declaring type, and authority IDs unique among parameters.
  All IDs are nonzero 32-bit unsigned integers. The exporter sorts types
  and members by numeric ID; parsing does not require declaration order.
- `:location-slots` is required and specifies `0..65535` resolved places
  per bank. The `:data-cells` minimum counts scalar inputs only. The
  `:package-bytes` minimum is `67 + 10 * object_count`, before adding
  scalar type/slot records, places, native imports and additional code.
  All other resource bounds and library/native grant rules follow v2.

The firmware `vm-trait` uses the same ordered signature, with `:result` and
optional `:libraries` as before. It adds `:c-struct TAG` to every
`native-struct` and `:c-member IDENTIFIER` to every `member`. These are direct
C11 structure tags/members declared by the header in `--declarations`;
there is no discovery. The explicit declarations authorize only the listed
fields, and the public export omits all C spellings, layouts, symbols,
header paths and provisioning bytes. C structure tags and C members within a
structure must not be named twice in one trait. A trait with native
structures requires at least one borrowed argument.

The behavior repeats the ordered signature with local parameter names
and no IDs, using `(const TYPE)` for a read-only borrow and bare `TYPE`
for a mutable borrow. Parameter annotations are checked against the public
contract; they are not casts.

```lisp
(behavior update :requires transfer
  :args ((src (const sample)) (delta u32) (dst sample))
  (let ((from (field src payload)) (to (field dst payload)))
    (setf (field to count) (field from count))))
```

`field` is a v4 expression/place form, `(field OBJECT MEMBER)`. Its origin
is a borrowed argument, an object alias, or a nested `field` with an
aggregate type. The total path cannot exceed four selections, counting
steps before aliasing. `let` binds a borrowed object or a selected
subobject as a lexical alias without allocating storage. A scalar field
initializer in `let` reads a scalar **value**, not a place alias. Nested
selections and lexical aliases preserve origin, path, effective rights and
lifetime. Aggregates cannot be used as scalar expressions or assigned,
returned, merged through conditionals, or passed into private scalar
functions or imported natives. `setf` on a writable scalar field stores
and returns its scalar value. `u16` values read as `u32`; assignment
checks narrowing at run time. Earlier writes remain on fault.

The same `lizpc --emit vm --export-machine-contract` and
`lizpc --emit package --machine-contract FILE` commands select the new
profile. Trait and contract compilation emit identical bytes for the same
behavior. Sharing this contract does not share C layout, code, preload or
an authorization to update. A compatible firmware rebuild can move the
members or add unrelated declarations without recompiling the behavior.
Do not reuse a numeric ID for incompatible semantics, such as a different
unit or meaning with the same scalar representation.
