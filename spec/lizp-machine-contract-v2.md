# Lizp public machine contract v2

Version 2 exports the public portion of a replaceable typed thread machine
that accepts [package v3](package-v3.md). This is host-side data only. It
does not alter [machine-contract v1](lizp-machine-contract-v1.md), which
continues to describe a legacy package v1 machine. Neither contract is a
runtime manifest or an update authorization.

Use the v1 form structure, reader restrictions, ordering, public native and
library rules and six capacity checks with these changes:

```lisp
(machine-contract monitor :version 2 :package-version 3
  :trait monitoring :interface-id 9301 :entry-id 1
  :profile thread :args (type.bool type.i32 type.u32) :result type.i32
  :stack-cells 4
  :data-cells 6
  :binding-slots 4
  :scratch-bytes 256
  :package-bytes 256
  :fuel 64
  (native sensor.adjust :id 17 :args (type.i32 type.u32)
    :returns type.i32 :effects nonblocking))
```

- `:input` is not accepted. `:args` is the ordered list of 0..255 scalar
  types with no names. `:result` is one scalar type or `void`. `bool`, `i32`
  and `u32` accept an optional `type.` prefix. The exporter uses the prefix
  on scalar types and writes `void` for no result.
- Only `nonblocking` and `inline-safe` grants are accepted. `std` may be
  selected with its full v1 catalog; no sleep library, sleep options, or sealed
  machine export.
- Minimum declared capacities are 0 stack cells, `argc` data cells, 0 binding
  slots per bank, 6 scratch bytes, 64 package bytes and 1 fuel. Maximums are
  unchanged from v1. The actual behavior may require more; capacity equality
  fits. Data includes argument, persistent and compiler-private cells.
- A replacement names the public trait (`:requires`) and specifies the
  same ordered argument types in `:args ((name TYPE) ...)`; its names are
  private to the behavior. `:package-version 3` is optional with this syntax
  and no other package version is allowed. The result is fixed by the
  contract, not declared again by the behavior.

The ordinary `lizpc --emit vm --export-machine-contract` and
`lizpc --emit package --machine-contract FILE` commands select this version
from the validated machine and the contract file, respectively. There is
no runtime name lookup. A contract-based build uses no firmware C input,
trait file, SDK or preload and produces the same package and resource report
as a trait-based build when its requirements fit.
