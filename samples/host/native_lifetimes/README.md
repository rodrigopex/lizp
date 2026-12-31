# Verified native object lifetimes

`native-values` is a package v5 trait. Firmware provisions three local and
two persistent `calibration` registers and one local `alarm`. The
replacement owns one persistent calibration, reuses one slot between sibling
scopes, and keeps four owners live at its deepest call. It explicitly copies
the caller's nested `calibration` into a writable temporary for
`board.adjust`; the same native can read the original through a read-only
argument. The caller and its object are not retained.

Run from the repository root:

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host --target bvm_native_lifetimes_sample
ctest --test-dir build/host --output-on-failure -R 'native_lifetime'
```

The binary is linked before the test builds `replacement.lizp` using only
an isolated compiler, that source and the exported `machine-contract.lizp`.
The C caller uses `bvm_init(LZ_VM_GET(owned_sample))`, `bvm_vm_load()` and
`bvm_machine_owned_sample_invoke()` with standard typed C arguments.
Keep successful load bytes live and immutable until replacement or deinit.
Both direct trait and public contract compilation must produce identical
package and resource files. The test retains those files and rejection
vectors in `build/host/native-lifetimes-sample/run-*`.

The sample exercises skipped constructors, narrow-store faults, sibling
reuse, four nested scopes and persistent replacement. The C witness
fixture observes all-register zeroing before defaults, no writes on late
rejection, typed-zero on each entry, reverse clearing on normal exit and
native fault, and deinit. The independent C/Python vectors include bad
plans, use before entry or after release, overlapping writable native
operands, and incompatible scalar or lifetime joins, including a join
past byte offset 255. There is no on-device allocation.

## Resources

The independent replacement reports 415 package bytes, 104 code bytes, 38
instructions, 37 units of fuel, 4 operand cells, 2 scalar argument cells,
4 binding slots per bank, 9 location slots per bank, and 516 verifier
scratch bytes. Its scope peak is 4, with 5 `ENTER` plans, one persistent
default and 2 object call sites. Per-type register requirements:
`calibration` 3 local and 1 persistent, `alarm` 1 local. The linked machine
reserves its declared capacities (including 4096 scratch bytes), not just
these package minima.

The matched freestanding Cortex-M3 probe uses QEMU `mps2-an385`, Zephyr SDK
1.0.1 `arm-zephyr-eabi-gcc` 14.3.0 at `-Os` with section GC and no LTO, and
QEMU 11.1.3. For each v1/v3/v4 row, the same sample machine source, probe,
build flags and successful call run at both the checkpoint #3 baseline and
the updated core. The v5 row runs preload, then independent replacement,
including a skipped branch, a fault and a successful object call. Its
numbers are **not** a same-workload comparison with v4.

| Package profile | Flash (`text + data`) B | Static RAM (`data + bss`) B | Admission stack high-water B | Invocation stack high-water B |
|---|---:|---:|---:|---:|
| v1 | 13,752 → 17,352 | 252 → 268 | 764 → 848 | 312 → 384 |
| v3 | 13,712 → 17,312 | 452 → 468 | 764 → 848 | 344 → 416 |
| v4 | 14,664 → 18,268 | 1,628 → 1,644 | 756 → 848 | 504 → 584 |
| v5 | 19,188 | 5,700 | 856 | 512 |

On this target the shared `struct bvm_vm` grew 124 → 140 bytes (two view
metadata pointers per bank). Prior profiles provision no owned objects or
scope stack; shared verifier/dispatch code accounts for the linked flash
increase. The stack probe paints below the measuring frame and reports the
observed deepest overwritten word for the executed paths. This is not
a worst-case stack analysis, a hardware latency measurement, or a
qualification of the separate v2 sleep/Zephyr profile.

Reproduce against checkpoint #3 with a new output directory:

```sh
mkdir -p build/c4-m3-baseline
git archive 7c1aaad42034628f2caa03a4e2f1b75150803d34 | tar -x -C build/c4-m3-baseline
python3 -B tests/cortex_m3_lifetimes/run.py build/c4-m3-baseline build/c4-m3-final \
  --prefix "$HOME/.local/zephyr-sdk-1.0.1/gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-"
```

The probe retains generated C, contracts, resource JSON, ELF/map files,
compiler stack usage and semihosting results in that output directory.
See [package v5](../../../spec/package-v5.md) and
[machine contract v4](../../../spec/lizp-machine-contract-v4.md) for the
wire and trusted C obligations.
