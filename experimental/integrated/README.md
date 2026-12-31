# Integrated Lizp: borrowed argument control

Start with the [integrated design](DESIGN.md) for the proposed language,
execution model, manifest, package obligations and checkpoints. This first
control asks whether the caller can lend two real C objects to a behavior
without passing either address through a BVM cell.

## Try it

From the repository root with Python 3.10+, C11 and host ASan/UBSan:

```sh
python3 -B experimental/integrated/test_borrow.py -v
python3 -B experimental/integrated/run.py
python3 -B experimental/integrated/run.py --sdk ~/.local/zephyr-sdk-1.0.1
```

The last command uses Zephyr SDK Arm GCC, picolibc and bare-metal Cortex-M3
QEMU `mps2-an385`. Outputs live under `build/integrated/{host,m3}`. To
recompile from just the generated manifest and behavior using the in-tree
Python compiler, without the SDK, C header, generator or trait source:

```sh
python3 -I -S -B experimental/integrated/borrow.py \
  --manifest build/integrated/m3/transfer.manifest \
  experimental/integrated/transfer.lizp -o build/integrated/m3/recompiled.bvm
cmp build/integrated/m3/transfer.bvm build/integrated/m3/recompiled.bvm
```

## What runs

1. [run.py](run.py) checks the closed [trait fixture](trait.lizp) against the
   C caller's fixed signature. It uses the ledger allocator with empty history
   for test identities and emits an experimental `borrow-trial` manifest around
   the [scalar manifest](../manifest/README.md). No history is published.
2. [borrow.py](borrow.py) binds the behavior's local names by position.
   The [transfer](transfer.lizp) alias `out` becomes the same place as `dst`.
   The receiver selects a fixed accessor, never a bytecode-supplied pointer
   or object number. The scalar compiler sees the equivalent of
   `(arg1.write-id (+ (arg0.read-id) input))`. The direct and aliased forms
   produce identical packages. `arg0.write-id` does not exist in firmware.
3. [bench.c](bench.c) uses the actual [sensor struct](../native_discovery/sensor.h).
   For each invocation it binds `const struct sensor_sample *` and
   `struct sensor_sample *` in the instance's native context, supplies the
   `u32` increment through the existing VM input, then clears both pointers.
   The C field is `uint16_t`; `u32` in the scalar manifest describes its
   promoted accessor, not its storage. The setter checks before narrowing.
4. The harness tests null and overlapping arguments, busy preflight, clearing
   after success and fault, a direct run with no live borrow, and a valid v1
   package compiled with a fictitious source writer. The verifier rejects
   that import with `BVM_PACKAGE_INTERFACE`. The old program still updates
   a different destination. Finally [inspect](inspect.lizp) replaces it and
   reads the current destination without modifying it.

## Observed

Both sanitized host execution and SDK 1.0.1 Cortex-M3 QEMU passed. The host
and Arm packages matched byte for byte. `41 + 1` stored 42; `65535 + 1`
faulted without changing the destination or publishing a result; `65535 + 0`
then succeeded.

| Behavior | Package / code bytes | Stack / data cells | Imports | Scratch bytes | Fuel |
|---|---:|---:|---:|---:|---:|
| Transfer | 113 / 16 | 2 / 1 | 3 | 70 | 6 |
| Inspect | 85 / 7 | 1 / 1 | 1 | 30 | 3 |

Two borrowed pointers occupy 8 bytes on Arm and 16 on the host. The Arm
authority array occupies 552 bytes for the three accessors and full `std`.
The complete test ELF at `-Os` used 19,024 bytes of flash (`.init + .text +
.rodata + .data`) and 1,304 bytes of `.data + .bss`, with a separate 4,096-byte
stack reservation. The harness places the VM, authority array and backing
buffers on the stack. These totals include tests and semihosting; they are
not incremental runtime costs or stack high-water measurements. No latency
or physical board measurements.

## Limits

This is a baseline for the future typed verifier, **not** object support
in released v1/v2. Only the scalar grant signatures reach the stock verifier.
Firmware enforces role-specific access; the manifest's argument annotation
is not a target permission. The fixed caller assumes two disjoint initialized
objects, one serialized instance and synchronous non-retaining wrappers.
The busy test simulates an already bound frame, not concurrent threads.
This trial is restricted to one field, one scalar argument/result, alias
`let`, `setf` and checked `+`. It does not implement general imports, `f32`
syntax, copying, persistent references or direct mapped field instructions.
