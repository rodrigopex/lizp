# Typed scalar packages: direct argument slots versus stack spills

`LZ_VM_RUN(calibration_vm, raw, scale, offset, &voltage)` executes a
`(u16, f32, f32) -> f32` package on the host and two Arm targets. An
otherwise well-formed package asking an authorized integer operation to
consume two floats fails **type flow**, not interface resolution. The
existing eight opcodes and the bytecode dispatch loop are unchanged.

This is a build-only experiment. **Do not deploy `BVMT` or `BVMA` images as `BVMP`
v1/v2 packages.** The stock VM rejects the experimental magic. No release
CLI, package reader or application ABI has been changed.

## Reproduce

From the repository root with Python 3.10+, `patch`, a C11 compiler with
ASan/UBSan, and optionally Zephyr SDK 1.x with Arm GCC and host QEMU:

```sh
python3 -B experimental/typed/test_typed.py -v
python3 -B experimental/typed/run.py
python3 -B experimental/typed/run.py --sdk ~/.local/zephyr-sdk-1.0.1

python3 -B experimental/typed/test_typed.py --slots -v
python3 -B experimental/typed/run.py --slots
python3 -B experimental/typed/run.py --slots --sdk ~/.local/zephyr-sdk-1.0.1
```

The runner copies the core, Python reader, assembler, analyzer and ISA table
to `build/typed/host` or `build/typed/arm`. It applies [trial.patch](trial.patch)
there and regenerates the copy's type constants from the extended ISA table.
`--slots` uses a separate `slots/` subdirectory and additionally applies
[slots.patch](slots.patch) to change the argument convention. The instruction
encoding, native stack ABI and two-bank admission/activation path are reused.
This is not a new
production compiler backend. Use the staged `compiler.py` with its sibling
modules and spec, **not** the unpatched repository tools.

For an independent replacement build after the Arm run:

```sh
cd build/typed/arm/slots/consumer
python3 -I -S -B compiler.py --manifest calibration.manifest \
  alternative.lizp -o manual.bvm
cmp manual.bvm replacement.bvm
```

The runner invokes this standalone compiler in an isolated Python process
with an empty environment. The consumer directory needs no C headers, SDK,
firmware project or registry. Both Arm ELFs are linked **before** replacement
compilation. QEMU's generic loader stages the resulting bytes at `0x20300000`
with a two-byte little-endian length, outside the linker's 3 MiB RAM region.
The harness bounds the payload at 512 bytes. This is delivery for the test,
not a package header or a production update protocol. The sanitized host
embeds the alternative as a test fixture.

## Explicit parameters

```lisp
(behavior calibrate ((raw u16) (scale f32) (offset f32))
  :requires calibration
  (+ (* (f32 raw) scale) offset))
```

Both variants require `(name type)` pairs. The types are assertions checked
positionally against the required trait, not implicit conversions. For
example, `(scale u32)` produces `scale: calibration requires f32, got u32`
even if the parameter is unused. Local names can differ from the trait;
renaming them does not change the package. The expression `(f32 raw)` is
still needed because the first argument is a `u16`.

## What the compiler and verifier agree on

[machines.lizp](machines.lizp) supplies ordered parameters, result, libraries
and resources. The fixture uses the ledger allocator on empty history and
a small catalog of reviewed, nonblocking operations. It emits S-expression
manifests, properties, native rows and immutable preloads. The
[maintained provisioning macros](../provisioning/instantiate.h) instantiate
the three VMs with the trial's typed signatures and result counts. The
`limits` order in this closed manifest is package bytes, stack cells, data
cells, binding slots, scratch bytes and fuel. The actual function signatures
and grants, not all operations known to the host, drive overload selection.

`BVMT` revision 1 uses the [v1 layout](../../spec/package-v1.md) with
different magic, fingerprint domain `BVM-IFACE-t1` followed by a zero byte,
and two additional wire types: `f32` = 3 and `u16` = 4. There is one thread
body with fixed wire ID 1, positional parameters and zero or one scalar
result. No public entry selector. A `u16` occupies a cell but has a checked
range. Like Boolean canonicality, this is checked at literal, slot initializer,
argument and native result boundaries. Native operations must explicitly
convert to another type. This subset does not implement general integer
promotion. `f32` carries binary32 bits, including non-finite values, not an
integer alias.

The [typed call helpers](typed.c) accept ordinary C arguments, pack float
bits with `memcpy`, and compare the complete call signature against firmware
before execution. All argument cells are supplied together. No result is
written to the caller on failure. Normal C conversions still happen at a
typed function boundary: narrowing an unchecked C integer to `uint16_t`
*before* calling cannot be detected by the VM. Use a wider checked input
such as the `limiter` machine when validating a `uint32_t`.

For the `BVMT` control, the stack initially holds `raw`, `scale`,
`offset` in that order. The compiler spills them in reverse order into
typed private slots:

```text
STORE 2     ; offset: f32
STORE 1     ; scale: f32
STORE 0     ; raw: u16
LOAD 0
NATIVE 0    ; u16 -> f32
LOAD 1
NATIVE 1    ; f32 multiply
LOAD 2
NATIVE 2    ; f32 add
HALT
```

In the preferred `BVMA` variant the first three instructions disappear.
The caller validates the entire frame before copying `raw`, `scale`, `offset`
into data slots 0, 1, 2. Each call refreshes just this prefix. The verifier
starts analysis at depth zero and execution begins with an empty operand
stack. Admission requires at least one matching, zero-initialized slot per
parameter and rejects `STORE` anywhere into this prefix, including writes
behind a branch. The host tests also check that the next slot remains
writable. Signature and slot records are intentionally retained in both
formats to isolate the effect of removing the spills.

The calling conventions are not interchangeable. The direct-slot trial uses
`typed-manifest` 2, `BVMA` revision 1 and fingerprint domain `BVM-IFACE-a1`
followed by a zero byte. Both variants reject the other's magic. Neither
changes a production package or the eight opcodes.

The initial value at `(10, 2, 3)` is `10 * 2 + 3 = 23`. After each failed
replacement the same invocation still returns 23. The independently compiled
[alternative](alternative.lizp) computes `(10 + 3) * 2 = 26`.

## Validation and measurements

The host analyzer and target agreed on all [negative vectors](fixtures.py)
(16 stack, 19 direct). These include wrong magic/version, malformed
metadata, invalid narrow values, bad ordinals, a wrong input signature,
bad stores, incompatible branch joins, wrong result shape and false
stack/fuel claims. For the integer-add control the emitter recomputes the
fingerprint for a *granted* `u32 + u32` binding at the same ordinal. Both
verifiers reject the unchanged bytecode at the native argument type check.
The fingerprint is not authentication.

The C harness also exercises wrong call arity and types, missing inputs or
output, invalid Boolean and `u16` argument cells, NaN propagation, checked
65535/65536 narrowing and fault recovery, and a Boolean/signed `void` call.
Host tests additionally reject every strict prefix of the calibration
package, each resource ceiling one short, and invalid source calls.

| Behavior | Convention | Package / code bytes | Stack / data cells | Imports | Scratch bytes | Fuel |
|---|---|---:|---:|---:|---:|---:|
| Calibration and replacement | Stack | 139 / 28 | 3 / 3 | 3 | 129 | 10 |
| Calibration and replacement | Direct | 130 / 19 | 2 / 3 | 3 | 82 | 7 |
| Checked `u32 → u16` | Stack | 89 / 10 | 1 / 1 | 1 | 41 | 4 |
| Checked `u32 → u16` | Direct | 86 / 7 | 1 / 1 | 1 | 30 | 3 |
| Guard `(bool, i32) → void` | Stack | 100 / 16 | 2 / 2 | 1 | 70 | 6 |
| Guard `(bool, i32) → void` | Direct | 94 / 10 | 2 / 2 | 1 | 46 | 4 |

The direct harness also runs calibration twice with a separate, exactly
sized two-cell stack, three data cells, three bindings per bank, 82 bytes
of scratch and seven fuel. Changing all three arguments changes the result
from 23 to 3.5. The two-cell stack is sufficient even with three arguments.

All four packages matched across host and Arm within each variant. Zephyr SDK 1.0.1
Arm GCC 14.3.0, `-Os`, picolibc semihosting, bare-metal QEMU:

| Target | Stack flash | Direct flash | Static RAM (both) | VM object | GCC local frames: invoke / calibration |
|---|---:|---:|---:|---:|---:|
| Cortex-M3 `mps2-an385`, soft ABI | 19,120 B | 19,184 B | 2,208 B | 116 B | 72 / 40 B |
| Cortex-M4F `mps2-an386`, FPv4-SP hard ABI | 18,096 B | 18,128 B | 2,208 B | 116 B | 72 / 48 B |

Flash sums `.init + .text + .rodata + .data`; RAM sums `.data + .bss`.
The table compares executed three-machine `control` images built with the
same provisioning and without the unequal rejection suites or tight-stack
test. Direct slots cost 64/32 more flash bytes here, not an isolated verifier
cost. The lower minimum capacities do not automatically resize the firmware.
Fuel is not a latency measurement. Compiler local frames are not stack high-water
measurements. No Zephyr OS, hardware timing or interrupt FP preservation test.

This trial implements three signature helpers and a single-expression Lizp
subset (explicitly typed parameters, typed calls and integer-derived `f32`
literals). No arbitrary decimal reader, general `std.float`, generated
arbitrary C signatures, object references, persistent state migration or
shared production ABI. The next checkpoint is a verified object place,
not a pointer-valued stack cell.
