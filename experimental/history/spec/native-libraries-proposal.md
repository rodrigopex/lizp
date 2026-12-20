# Proposal: native libraries for trait-backed machines

Status: scalar `std` implemented on the trait-backed path; `zephyr` and
runtime pairs remain proposals. This does not freeze a new ABI. It applies to the
[trait-backed machine](portable-behavior-proposal.md), not the legacy instance
build. Keep the existing ISA, package v1, machine entry signature and
verification path.

## Authority and source scope

Add an optional `:libraries` list to `vm-trait`. It selects maintained
native catalogs; it is not a path, plugin, trait composition mechanism, or
runtime operation. For the first implementation the only supported library
is `std`:

```lisp
;; counter-trait.lizp
(vm-trait counter :id 9100 :input u32 :result u32
  :libraries (std))

;; policy.lizp
(import std)
(behavior next-count :requires counter :input n
  (+ n 1))
```

- The trait authorizes the listed catalogs alongside its explicit `defnative`
  rows. A machine inherits that combined catalog through `:implements`.
  Standalone behavior compilation and machine generation consume the same
  normalized trait catalog. Neither a behavior nor a machine can extend it.
- Behavior-level `import` opts into library names or compiler bindings in
  that source file; it does not expand the native authority. Reject an import
  of a library not in the trait rather than loading it implicitly. Preserve
  existing namespace resolution for application-native declarations in traits
  that do not select libraries, including a pre-existing application namespace
  named `std`. Reject a namespace collision when a trait selects that library.
- Library namespaces are not implicitly imported by `:requires`. The
  existing implicit qualified imports of application-native namespaces stay
  unchanged. A library alias, when used, is only a source qualifier; it never
  changes the canonical name or ID.
- Reject unknown or repeated library names, repeated IDs or canonical names
  in the combined catalog, and namespace collisions during trait validation.
  Never assign replacement IDs. With no `:libraries`, existing traits and
  packages retain their current behavior.

## `std` v0

Supply checked scalar implementations for `+`, `-`, `*`, `/`, `=`, `/=`, `<`,
`<=`, `>` and `>=`. Reuse the existing `lizp.scalar.i32.*` and
`lizp.scalar.u32.*` compiler bindings. These are not callable exports; there
is no `std.add` and no requirement for `(use std)`. `(use std)` cannot expose
any operators as names. Explicit casts, Boolean forms, literal folding, and
manually declared intrinsics not supplied by `std` keep their existing rules.

Only an emitted runtime call to a `std`-supplied intrinsic requires
`(import std)`. For example, `(+ 1 2)` can still fold without it, while
`(+ n 1)` using the library binding requires it. A legacy trait with its own
explicit intrinsic still uses that binding without a library import. Do not
fall back to an undeclared wrapper when an intrinsic is missing.

Both operands have the same integer type. Arithmetic returns that type;
comparisons return `bool`. Runtime overflow, unsigned underflow, a zero
divisor and `i32.min / -1` fault. Division truncates toward zero. Keep the
existing compile-time diagnostics for known invalid arithmetic. The wrappers
are pure, bounded scalar operations with no platform dependency or mutable
context; assign `inline-safe` and use the existing frame ABI.

Use these proposed stable IDs in one maintained catalog. IDs are scoped to
the trait interface, not a new global reservation in package v1. An opting-in
trait must reject a conflict with an application row. A trait that would
replace an existing intrinsic must handle migration explicitly; a library
import does not replace that binding or change the meaning of an existing
package.

| Intrinsic suffix | `i32` ID | `u32` ID |
|---|---:|---:|
| `add` | `0x53544401` | `0x53544411` |
| `sub` | `0x53544402` | `0x53544412` |
| `mul` | `0x53544403` | `0x53544413` |
| `div` | `0x53544404` | `0x53544414` |
| `eq` | `0x53544405` | `0x53544415` |
| `ne` | `0x53544406` | `0x53544416` |
| `lt` | `0x53544407` | `0x53544417` |
| `le` | `0x53544408` | `0x53544418` |
| `gt` | `0x53544409` | `0x53544419` |
| `ge` | `0x5354440a` | `0x5354441a` |

The catalog owns names, IDs, signatures, effects, and C binding symbols.
Machine generation uses the existing C prototype checks. Standalone builds
need no library C header or implementation and emit only the native imports
actually used. Reports distinguish the machine's complete native authority
from each behavior's import count and binding-slot requirement. A preload and
standalone build of the same behavior and trait must emit identical packages.

## `zephyr` and runtime pairs are separate checkpoints

`zephyr` names the Zephyr-specific library, not a new execution mode. Reserve
the proposed surface for `msleep`, `yield`, and `printk`; admit
none until their [effects contract](zephyr-effects-proposal.md) is reviewed.
A future trait selection uses the
same authority rules, and `(import zephyr as z)` is ordinary source aliasing.
[Package v1](../../../spec/package-v1.md#4-native-effects-and-profiles) rejects `MAY_BLOCK`
even in thread entries. Preloading and sealing do not bypass that rule.
Review scheduling, timer waits, and the actual output
backend separately. Do not assign a misleading effect or replace verification
with a compiler assertion. The proposed `printk` format is a compile-time
literal (`%d`, `%u`, `%%`), not a package pointer or a runtime string; how its
typed arguments and format reach an admitted binding is addressed by the
checkpoint-3 draft: recommend trait-declared, stable-ID fixed-signature format
bindings shared by empty machines, preloads and standalone packages, rather
than preload-only generation. The draft recommends a minimal versioned opt-in
for the user-selected direct `msleep` API only. Trait/firmware authors choose
whether to expose it; recommend a nonfatal emitted-call warning that sleep
suspends the caller and keeps the VM busy, not a compiler ban on authorized
opt-in calls. The warning cannot waive versioned admission, context or limits.
Concrete admission specification approval is still required; v1 is unchanged.
Neither recommendation is shipped behavior.

Runtime `cons`, `car`, and `cdr` need their own representation, capacity, and
lifetime contract. They are not part of scalar `std` or a prerequisite for
literal-format printing.

## Acceptance for the first implementation

- Compile and run a trait-backed host sample with a dynamic scalar
  expression and no application-supplied arithmetic wrapper. Independently
  exercise both integer types, all operators, and the arithmetic fault
  boundaries; ensure folded expressions still behave as before.
- Check an opted-in trait with and without the source import, an unauthorized
  import, duplicate and unknown libraries, combined-catalog ID and name
  collisions, and a legacy trait with its own intrinsic or application
  namespace. Do not emit a package after a contract diagnostic.
- Compare standalone and preload package bytes and inspect their imports.
  Verify the resulting package with the existing target admission path, and
  check that a machine missing the used library binding rejects it.
