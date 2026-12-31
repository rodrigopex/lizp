# Replace a policy that borrows native fields

Build two executables first. They use the same public contract but link the
machine against different C layouts: both `measurement.current` and
`metrics.count` move. An independent replacement compiler then sees only
the contract and replacement source. The driver runs the **same**
`package.bvmp` file on both binaries.

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host --target bvm_native_locations_0 bvm_native_locations_1
python3 -B -m samples.host.native_locations.run \
  build/host/bvm_native_locations_0 build/host/bvm_native_locations_1 \
  build/host/generated/native_locations/machine-contract.lizp \
  build/host/native-locations-sample
```

The trait's explicit structure declarations in [`trait.lizp`](trait.lizp)
bind reviewed fields from [`board_api.h`](board_api.h) to public numeric
IDs. In C, initialize the generated machine, then call it in actual thread
context with ordinary typed values and pointers:

```c
uint32_t value;
enum bvm_status rc = bvm_machine_native_sample_invoke(
    BVM_CALL_THREAD, &source, 3u, &destination, &source.current, true, &value);
```

The source and its embedded `current` may be borrowed together because
both borrows are read-only. `destination` must be a disjoint writable
object. This call borrows; it does not hold any pointer after returning.
Only examine `value` on `BVM_OK`. Check `bvm_init`/`bvm_vm_load` status and
keep successfully loaded bytes live and immutable until replacement or
deinit. The caller serializes access to the VM and borrowed objects.

The sample reads a nested `uint16_t` as `u32`, assigns `bool`, `i32` and
`u32` fields, checks narrowing a `u32` into the `uint16_t`, and calls an
existing scalar native. On the first invocation the preload returns `27`;
the replacement returns `32` and starts its scalar visitation counter
from its own initializer. C sentinels show that the bytecode does not use
or modify unexposed fields. The driver checks null and overlapping loans,
faults, reentry, and malformed/unauthorized candidates on both layouts.
Each failed replacement is followed by another call to the unchanged
active program and plan; its scalar counter continues. Rerunning init
after deinit restores the preload.

The independently distributed input is `machine-contract.lizp`. With
the supported compiler and a replacement source, compile it using:

```sh
python3 -B /path/to/compiler/tools/lizpc replacement.lizp --emit package \
  --machine-contract machine-contract.lizp --out-dir replacement
```

`resources.json` separates scalar data cells, scalar argument cells,
native binding slots, object argument count and location plan slots.
`vm_resources.json` additionally reports the per-bank capacity, bank
count, maximum path depth and numbers of loan records and C type/member
descriptors. Actual byte sizes depend on the C target's pointer size and
alignment; the machine also uses the preexisting stack, scratch and package
capacities.

See [package v4](../../../spec/package-v4.md) and
[machine contract v3](../../../spec/lizp-machine-contract-v3.md) for the
wire, lifetime and source rules. This is not an update transport, a
generic C ABI, or board timing qualification.
