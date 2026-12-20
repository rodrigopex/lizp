# BVM ISA v0 — trusted host fixture contract

This is the instruction encoding used inside [package v1](package-v1.md).
Raw code has no header, version field or metadata. Version 0 is selected
by the tools and interpreter, not inferred from input. Raw execution is
for trusted host fixtures only; use packages for verified execution.

## Encoding

One-byte opcode with the following operands, all little-endian regardless of
host byte order. The [opcode table](isa-v0.json) drives the Python tools and the
generated C opcode/width table.

| Opcode | Assembly | Operand | Effect |
|---|---|---|---|
| 0 | `HALT` | none | Finish with the entire current stack as results, bottom first |
| 1 | `PUSH type value` | type byte, then `u32` bits | Push one cell |
| 2 | `LOAD slot` | `u16` index | Push persistent cell |
| 3 | `STORE slot` | `u16` index | Pop into persistent cell |
| 4 | `DROP` | none | Pop one cell |
| 5 | `JMP label` | absolute `u16` byte offset | Jump forward |
| 6 | `JZ label` | absolute `u16` byte offset | Pop a bool and jump forward if false |
| 7 | `NATIVE id` | `u16` table index | Invoke statically registered wrapper |

Code is 1–65,535 bytes. The only entry is byte zero. Every branch target
is an instruction start at or after the next instruction, strictly inside code.
Variable widths keep frequent no-operand instructions at one byte. Absolute
forward offsets avoid signed displacement arithmetic and make every path finite
in VM instructions; they do not bound time in native calls.

Cells are `uint32_t`. `PUSH` uses type IDs 0 (`bool`, bits 0 or 1), 1 (`i32`,
two's-complement bits), and 2 (`u32`, all bits valid). Stack and data carry no
type tags. `JZ` rejects noncanonical bool bits but cannot detect an integer
with the same bits. There is no implicit coercion. Arithmetic is not an
opcode: any arithmetic native must document its contract. The initial
checked integer arithmetic convention is to fault on overflow or division
by zero, including `INT32_MIN / -1`; the sample implements only checked
`u32` addition and unsigned comparison. An application status such as errno
is an ordinary result cell when declared by a wrapper.

Assembly is line-based: `;` begins a comment; identifier labels
(`[A-Za-z_][A-Za-z0-9_]*:`) occupy their own line. Mnemonics and type names are
case-sensitive. Values are decimal or `0x`-prefixed hexadecimal, optionally
signed; bool also accepts `false`/`true`. Disassembly uses one canonical label
per target in offset order, and decimal numeric output. The assembler and
disassembler validate encodings and branch boundaries, not stack effects or
types of values on the stack.

## Execution and native ABI

`bvm_exec_raw(vm)` executes synchronously in trusted tests. A writable, initially zeroed
`struct bvm` holds the configuration and invocation status. The caller
provides appropriately sized typed buffers: stack and data are writable and
disjoint from one another, the instance and read-only configuration. Code and
native table remain immutable while executing. They may be shared across
instances; writable execution buffers may not. The caller initializes data,
which persists across calls and faults. Raw calls have no locals or input
arguments. Each call starts from an empty stack. On success `result_count`
cells in the stack hold results until the next call; on a fault it is zero
and stack contents are unspecified. Stores and native side effects are not
rolled back. Running past the code without `HALT` faults.

Callers must serialize concurrent access to an instance (including result
reads). A busy guard rejects synchronous same-instance recursion; it is not
thread synchronization. The interpreter checks executed instructions and
operands and scans from the current instruction's end to a taken branch
target to check the boundary. It checks the direction and range even for an
untaken `JZ` but not its target boundary. It does not validate an entire
program, unreachable instructions, stack types or merge shapes.

Each native table entry supplies a wrapper, user pointer, argument count
and result count. The callback receives only an invocation-scoped frame and
the user pointer: `int fn(struct bvm_native_stack *, void *)`. This keeps
ordinary wrappers from accessing VM internals and protects the caller's
stack prefix. Wrappers pop all arguments last-pushed first, then push results
first-result first. All scalars occupy one cell, so logical result counts
equal cell counts in v0. A negative wrapper return becomes `BVM_ERR_NATIVE`;
otherwise the return must match the binding's result count and the checked
stack operations must consume/produce exactly the declared counts. A failed
stack helper is sticky and cannot be ignored to make a call succeed. Frame
references must not escape the callback. Wrappers are trusted C code, must
respect lifetimes and must not directly modify VM state. Individual wrappers
enforce their scalar semantics. Typed native signatures and effects metadata
belong to the package, not the raw instruction stream.

The host sample reserves three operand cells and one persistent cell (12 B
and 4 B respectively on a host with 8-bit bytes), plus one instance, two
immutable bindings and embedded code. Execution requires no heap, return
stack or verifier scratch. Native C call stack, ABI-dependent struct sizes and
deployment resources are separate; target footprint and latency are not measured.
