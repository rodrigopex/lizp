# BVM package v3: typed thread machines over ISA v0

Package v3 is an opt-in fixed-machine profile. Use a v3-provisioned machine
and call it directly, without an entry selector, staged input, or staged
result. It does not extend v1 instances, the legacy machine API, the v2 sleep
contract or the [raw ISA](isa-v0.md). Readers reject versions they did not opt
into. Neither verification nor the compatibility fingerprint authenticates
a package or authorizes an update.

## Wire and authority

Use the [package v1 layout](package-v1.md#1-wire-format) with header byte 4
set to `3`, ISA byte 5 still `0`, and these additional rules:

- Exactly one entry, wire ID `1`, profile `THREAD` (`0`). The ID is encoding
  metadata, not a C API selector. The argument vector contains 0..255 scalar
  type bytes, followed by 0..1 scalar result type bytes. The scalars and their
  encodings are unchanged: `bool`, `i32`, `u32`. `void` means zero results,
  not a type byte.
- The trusted machine fixes the interface ID and complete signature, and
  exposes an explicit registry of callable native grants. The package may
  import a subset of those grants. Every import must agree with the grant
  in ID, signature and effects, and no imported binding may be `MAY_BLOCK`,
  even if unused. There is no sleep exception.
- The v1 [fingerprint](package-v1.md#3-compatibility-fingerprint) algorithm
  and descriptor encoding use domain `BVM-IFACE-v3` followed by a single
  `00` byte. There is no sleep trailer.
- The first `argc` slot records are argument locations. In argument order,
  each record has the corresponding scalar type and initial bits `0`.
  These records count against data capacity, even if a parameter is unused.
  `LOAD` reads these locations. `STORE` to any of them is invalid anywhere
  in the body. All later slots keep the v1 semantics and are writable.
  The compiler distinguishes `argument_cells`, `persistent_cells` and
  `private_cells` in `resources.json`; their sum is `data_cells`.

The v1 admission order applies except for these additions: version 3 is
required at framing; the exact body count, ID and signature are checked
at `INTERFACE`; the argument prefix is checked after the interface checks
and before capacity checks (`FORMAT` for a missing slot, wrong slot type
or nonzero initializer); `STORE` into that prefix is `CODE`; a known
non-thread profile is `PROFILE`. The typed flow verifier starts with an
**empty** operand stack. Its exact shape at every `HALT` must match the result
vector. The same branch reachability, join, fuel, scratch and exact peak
checks apply. In particular the stack capacity can be smaller than `argc`;
a zero-argument void body with only `HALT` uses zero operand and data cells,
zero binding slots, six scratch bytes, 64 package bytes and one unit of fuel.

## C provisioning and calls

Use `bvm_init` for a generated machine, or `bvm_vm_init_typed` with
caller-owned [`bvm_vm_config`](../core/bvm_vm.h) provisioning and no `.msleep`.
The legacy `bvm_vm_init` does not opt in. Loading and deinit use the same
lifecycle and storage contracts as legacy machines. No generated metadata or
valid fingerprint skips target admission. A rejected candidate does not
change the active image or its data; successful replacement starts fresh
state. The VM borrows, not copies, the package span. Keep its bytes immutable
and live until replacement or deinit.

The low-level [`bvm_vm_invoke`](../core/bvm_vm.h) takes the actual context,
ordered call signature, argument cells and optional result cell. Generated
helpers take ordinary C scalar values and a typed result pointer when needed.
They pack the frame and use the same preflight. All operations are serialized
by the caller. Ordinary eligible thread context is required; an ISR, inline
callback or unclassified caller is not a thread call for this contract.

1. Reject a bad/uninitialized object, synchronous reentry, or missing image
   (`ARGUMENT`, `BUSY`, `NO_PROGRAM`, respectively). Reject a loaded legacy
   machine (`ARGUMENT`); conversely, legacy push/run/pop reject a loaded v3
   machine with `ARGUMENT`.
2. Check context (`CONTEXT`), exact argument count (`INPUT_COUNT`), and
   presence of required pointers (`ARGUMENT`). A void call must not supply a
   result pointer. When the count of type bytes or arguments is zero, the
   corresponding input pointer is ignored.
3. Check the ordered argument types (`INPUT_TYPE`), exact result count and
   type (`RESULT_TYPE`), and argument value encodings (`INPUT_TYPE` for a bool
   outside 0..1). No checks in this preflight change VM state or caller output.
4. Copy all argument values into the prefix and execute on an empty operand
   stack. `HALT` publishes the result only on success, through the caller's
   output pointer. A fault releases the busy guard, discards invocation
   stack/results and leaves the output untouched. Stores and native effects
   before the fault remain. The next invocation refreshes the entire prefix.

All inputs and outputs must meet the buffer, lifetime and disjointness rules of
the C header. The caller may use the machine's immutable type vector and may
reuse a writable argument cell for the result. C conversions at a generated C
prototype occur before the helper
sees argument values; pass valid domain values at that boundary. The runtime
allocates no heap and no argument-sized local C array. The generated helper
uses a fixed `4 * argc` bytes for its argument cells when nonempty, plus normal
call bookkeeping; budget the actual C stack for the target.
