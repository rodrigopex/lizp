# Indexed native locations on a host

This sample links one [package v6](../../../spec/package-v6.md) machine on
two different C layouts. Its public machine contract describes `u16`
history and write-only command arrays, and a fixed array of channel
records. A planned machine runs the same replacement with capacities
inferred from known sources. No C accessor native is needed for an array
read, checked write, or record selection.

From the repository root:

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host --target bvm_indexed_fixed_0 bvm_indexed_fixed_1 bvm_indexed_planned_0 bvm_indexed_witness
ctest --test-dir build/host --output-on-failure -R 'indexed_locations'
```

`replacement.lizp` checks each index once, saves a store's assigned value,
binds two live channel aliases, renames `limit` in `with-slots`, and
calls a synchronous C binding. The immutable preload has no selection
requirements; the planned machine infers two cells from the known
replacement. To compile the replacement against only the exported
contract after linking:

```sh
sample=samples/host/indexed_locations
generated=build/host/$sample
python3 -B tools/lizpc "$sample/replacement.lizp" --emit package \
  --machine-contract "$generated/fixed/machine-contract.lizp" --out-dir build/indexed-update
"$generated/bvm_indexed_fixed_0" build/indexed-update/package.bvmp
"$generated/bvm_indexed_fixed_1" build/indexed-update/package.bvmp
"$generated/bvm_indexed_planned_0" build/indexed-update/package.bvmp
```

CTest runs the compiler in an isolated consumer directory with only its
public contract and behavior source, compares the output to the normal
trait compilation, and replays the **same bytes** on both C layouts.
It checks bounds at selection, checked narrowing, once-only index
evaluation, no partial result, state after faults and rejections, and
re-binding to different caller objects. The driver leaves the artifacts
and negative vectors in the build tree.

## Cortex-M3 evidence

The [freestanding test guide](../../../tests/README.md) gives the `--indexed`
command. With Zephyr SDK 1.0.1 (Arm GCC 14.3.0, `-Os`) and QEMU 11.1.3
(`mps2-an385`), all five images completed admission and execution.
The v5 comparison used the same preload and byte-identical replacement in
each build, starting from the memory-planning layer (PR #17).
The v6 images used a different workload, with byte-identical updates
across those three builds (636 package bytes, 175 code bytes, fuel 34).

| Image | ELF text + data (B) | ELF data + bss (B) | Admit canary (B) | Invoke canary (B) |
|---|---:|---:|---:|---:|
| Fixed v5 baseline | 20,352 | 5,712 | 1,072 | 528 |
| Same fixed v5 workload with v6-capable core | 21,732 | 5,712 | 1,120 | 536 |
| Fixed v6 | 21,944 | 3,632 | 1,120 | 736 |
| Fixed v6, revised C layout | 21,940 | 3,632 | 1,120 | 792 |
| Planned v6 | 22,116 | 1,384 | 1,120 | 736 |

These are whole harness images; data + bss excludes the linker-reserved
stack. `sizeof(struct bvm_vm)` stayed 152 B and the v5 plan-row size and
private capacity did not grow. Changed support code and linked C metadata
still increase flash on the matched v5 probe. The planned v6 image used
600 B of private machine storage and an 805 B shared workspace including
its descriptor and lock. Canary results describe the paths actually run,
including harness and native frames; they are not stack bounds.
No hardware, Zephyr OS, or latency measurements were made.
