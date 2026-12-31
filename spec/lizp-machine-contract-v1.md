# Lizp public machine contract v1

A contract is host-side data for building a replacement behavior for one
fixed machine. `lizpc --emit vm --export-machine-contract` adds
`machine-contract.lizp` to the normal machine outputs. It exports the public
portion of the same validated machine used to generate the C provisioning,
after resolving any limits inferred from the preload. `lizpc --emit package
--machine-contract FILE` consumes the file instead of a trait.

This format describes only a **replaceable**, **thread-mode**, `u32` to `u32`
machine using [package v1](package-v1.md). The contract version is separate
from the package version. Sealed machines and machines with the optional
v2 sleep contract cannot be exported in this format. No runtime component
reads this file; the ISA, package encoding and admission rules are unchanged.

## Syntax

The file contains exactly one S-expression. The following is a complete
example with one custom native and no libraries:

```lisp
(machine-contract monitor :version 1 :package-version 1
  :trait monitoring :interface-id 9300 :entry-id 1
  :profile thread :input type.u32 :result type.u32
  :stack-cells 4
  :data-cells 8
  :binding-slots 2
  :scratch-bytes 512
  :package-bytes 256
  :fuel 32
  (native sensor.adjust :id 17 :args (type.u32)
    :returns type.u32 :effects nonblocking)
)
```

- The first symbol after `machine-contract` is the public VM name, following
  the same name rules as a `vm` declaration. `:trait` is the public trait
  name a behavior uses with `:requires`. The machine name is descriptive;
  it does not select a C symbol or change package identity.
- All shown keywords are required once, before the child forms. The
  interface ID is in `1..4294967295`. The Lizp entry ID is `1` and its
  profile is `thread`. The input and result must both be `u32`.
- The only child forms are `(native NAME :id ID :args (...) :returns TYPE
  :effects EFFECT)` and `(library NAME NATIVE ...)`. Native options may
  be reordered but are required once. Arguments are zero to 255 scalar
  types (`bool`, `i32`, `u32`); a result may also be `void`. Types may
  have the `type.` prefix. Names follow the native declaration rules,
  including exact signatures for the `lizp.scalar` intrinsics.
  Native IDs are in `1..4294967295`; native IDs and names must be unique
  across custom and library grants.
- Effects are `nonblocking`, `inline-safe`, or `may-block`, as declared
  by the machine. Package v1 cannot import a `may-block` native, even
  if its descriptor appears in the contract.
- A `library` form explicitly selects a maintained library. Contract v1
  supports `std` only. For each selected library the file must include
  its complete maintained catalog of names, IDs, signatures and effects
  (see [`native_libraries.py`](../frontends/lizp/native_libraries.py)).
  A missing, changed, extra or duplicate descriptor is an error, not a
  request to substitute or grant additional natives. Custom natives
  cannot use a selected library's namespace or duplicate one of its
  IDs or names. As with trait compilation, a behavior uses `(import std)`
  to bring the library into scope.
- The bounded Lizp reader handles case-insensitive symbols, integers,
  lists, whitespace and `;` comments. Other forms and unknown fields are
  rejected. There is no expansion, evaluation, file inclusion, or path
  resolution from the contract data.

The exporter writes ASCII with LF line endings, lowercase names, decimal
integers, canonical `type.` spellings for scalar types and a fixed
keyword order. Custom natives are ordered by ID; libraries are ordered
by name and their natives by ID. The file contains no C function or
adapter names, binding kinds, file or header paths, addresses, preload
selection, preload code, or preload state.

Use separate input and output files. Both contract-related commands reject
output paths that alias an input or another output, including through links.

## Capacity check and package output

| Limit | Allowed range | What it bounds |
|---|---:|---|
| `:stack-cells` | 1..65534 | Peak operand stack cells |
| `:data-cells` | 0..65535 | Persistent and compiler-private cells together |
| `:binding-slots` | 0..65535 | Imported native bindings, capacity per bank |
| `:scratch-bytes` | 8..4294967295 | Verifier scratch bytes |
| `:package-bytes` | 66..4294967295 | Full encoded package, not only its code |
| `:fuel` | 1..65535 | Worst-case instruction count per invocation |

The compiler uses the normal portable behavior lowering and package
emitter, then compares all six computed requirements with the corresponding
capacities. Equality fits. The binding limit bounds the behavior's actual
imports, not the size of the available native catalog. A rejected check
reports the limit's source location and writes no artifacts.

Across all contract versions, a [compact plan](../frontends/lizp/README.md#planned-machine-memory)
adds `:arena-cells`. This jointly limits the sum of stack and data cells
in each package, in addition to their separate limits. The ceiling cannot
exceed the sum of those limits and must cover the scalar arguments (at
least one cell for v1). For contracts v4 and v5 this field also requires
`:scope-slots` (0..65535, at least `:text-scopes` when present), the maximum
simultaneous depth of owning, selection and text scopes together. No other
contract may specify `:scope-slots`. The target checks these bounds through
the actual arena length and scope stack capacity. A reader unaware of
these fields rejects the contract rather than promising more than fits.

A successful build writes `package.bvmp`, `package.inc` and
`resources.json`. They match the trait build for the same behavior, grants
and compiler settings. A contract replaces `--trait` on the package
command; C declaration, trust, grant, instance and VM source options do
not apply. `--behavior` and `--tier` remain available.

A contract is a description for an independent compiler, **not** a
credential, authenticated identity, or device admission decision. An
outdated or edited contract can describe a machine other than the one
the application actually linked. The firmware still checks imports and
all limits independently and decides whether to install the package.
See the [host sample](../samples/host/machine_contract/README.md).
