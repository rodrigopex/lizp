# Lizp machine contract v4: native lifetime plans

The public export for a replaceable [package v5](package-v5.md) thread
machine uses the [v3 location contract](lizp-machine-contract-v3.md), with
`:version 4 :package-version 5`, the changes below, and the same independent
`lizpc --emit package --machine-contract` workflow. It contains no source
path, preload, C struct/member spelling, C function, offsets, storage
addresses or byte sizes. It is data, not a macro program.

For explicit indexed array grants and selection limits, see
[contract v5](lizp-machine-contract-v5.md).

Select this profile in firmware by adding `:package-version 5` to the
`vm-trait`, alongside its typed `:args` and at least one `native-struct`.
The behavior can state the version explicitly or inherit it from the trait.
Unlike package v4, `:args` need not contain an object borrow.

- `native-struct` may include `:value zero` (typed construction only) or
  `:value copy` (construction and whole-object copying). Omit it for
  borrow-only types. The opt-in is a firmware review of the actual C
  structure, including unexposed members. It is not inferred from the C
  prototype or from read access to individual members.
- A `defnative` can include `(const TYPE)` and `(mut TYPE)` in its `:args`
  alongside scalars. The export reproduces this exact full order under
  `native`. Exported library declarations remain scalar. Adapters check
  their ordinary C function prototype, including constness; `:binding
  frame` can use the explicit checked object-frame API instead.
- A `vm` can provision `:owned-registers ((TYPE LOCAL PERSISTENT) ...)`.
  Counts are independent capacities, not a property of the trait's types.
  An omitted type in an explicit list provisions zero for that type. If
  the option is absent, fixed machines provision none; [planned machines](../frontends/lizp/README.md#planned-machine-memory)
  infer maxima by type and lifetime from the preload and eligible known
  workloads. Preloads and replacements must fit the provisioned counts.
  The public contract exports those counts in type ID order; the consumer
  checks them along with `:location-slots` and the existing machine limits.
  The sum of the local counts provisions the generated scope stack unless
  a [compact export](lizp-machine-contract-v1.md#capacity-check-and-package-output)
  specifies a joint `:scope-slots` ceiling. Local
  and persistent storage never share a register.

## Behavior rules

`(make-TYPE :member expression ...)` requires a reviewed value type.
Scalar initializer names are unique direct writable members. Omitted
members are typed-zero. The initializer expressions run left to right
after typed zero and store each value with the same representation checks
as `setf`. A known out-of-range `u16` initializer is a source error; a
dynamic out-of-range value faults before that field store.

Use a constructor or `(copy-structure object-place)` as the initializer
of an owning `let`. Copy accepts an exact readable object or nested
subobject of a copy-enabled type, never a scalar or an optional/dynamic
place. It copies the whole C value into a separate, writable register.
`let` initializers evaluate in the outer lexical environment; bindings
are visible only in the body. Local siblings reuse registers of the
same type when their owners are not simultaneously live (including
across inlined `defun` calls). The compiler cannot hoist owning scopes
out of conditionals. A `let` initialized with a borrowed or owned place
(rather than a constructor or copy) merely aliases the originating place
with its existing rights and lifetime. It does not start or release
storage.

`(defvar NAME (make-TYPE ...) [:type TYPE])` declares persistent native
storage. Its defaults must be constant scalars; it cannot use borrowed
parameters, state reads, copies, native calls or mutable initialization
code. Persistence lasts until successful installation, deinit or explicit
forced eviction. A rejected safe load is not a reset. A late failure after
forced eviction can recover the immutable preload with fresh state or leave
the machine empty. Ordinary scalar state continues to use `defvar` and
the existing data cells.

Native object operands must identify authorized local, persistent or
borrowed objects of the exact type. For example:

```lisp
(board.adjust (copy-structure (field source calibration)) delta
              (field source calibration))
```

This gives a native a writable temporary and a read-only view of the
original nested calibration. A constructor or explicit copy used as a
native operand has call-expression scope: it is entered when evaluating
that operand and cleared after the call or on fault. All operands are
evaluated left to right. Invocation is synchronous. Native object returns,
rebinding an object with `setf`, saving a borrow, passing read-only objects
as mutable, and choosing/merging dynamic object values are not supported.
