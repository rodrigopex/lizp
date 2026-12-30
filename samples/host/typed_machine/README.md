# Typed thread machine and independent replacement

The trait fixes `(bool, i32, u32) → i32` and grants `sensor.adjust` and the
standard scalar library. The machine keeps a visit counter in its own state.
The generated C helper takes the actual call context and the declared scalar
values. For a void machine there is no result pointer; a zero-argument machine
takes only the context and, if needed, the result pointer.

```c
struct bvm_vm *vm = LZ_VM_GET(typed_monitor);
struct bvm_vm_load_result init = bvm_init(vm);
if (init.status == BVM_OK) {
    int32_t reading;
    enum bvm_status called = bvm_machine_typed_monitor_invoke(
        BVM_CALL_THREAD, true, -10, 4u, &reading);
    if (called == BVM_OK) {
        printf("%" PRId32 "\n", reading);
    }
}
```

The C app includes `bvm_machine_typed_monitor.h` and `lz_vms.h`. Keep one
serialized caller per instance and check the context against the actual
caller and bindings. The sample uses native fault/reentry controls for
validation; it does not implement sensor hardware or an update transport.

## Run the sample

From the repository root:

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host --target bvm_typed_machine_sample
python3 -B -m samples.host.typed_machine.run build/host/bvm_typed_machine_sample \
  build/host/generated/typed_machine/machine-contract.lizp build/host/typed-machine-sample
```

The runner starts after linking. It copies only the maintained compiler,
exported contract and replacement source into separate compiler and consumer
directories, then invokes `lizpc` in isolation with no original trait, firmware
C or SDK. The standalone package and resource report match trait compilation.
The same linked executable loads the result and independently rejects
bad candidates, checking that each rejection preserves live state. It also
checks context, preflight, native faults and recovery. The first factory call
returns `-4`; the first replacement call returns `96` after fresh state
initialization; deinit and init restore the factory preload.

Only `machine-contract.lizp` describes the public machine. A replacement
author with the supported compiler and their source can run:

```sh
python3 -B /path/to/compiler/tools/lizpc replacement.lizp --emit package \
  --machine-contract machine-contract.lizp --out-dir replacement
```

See [package v3](../../../spec/package-v3.md) for the execution and admission
rules, and [machine contract v2](../../../spec/lizp-machine-contract-v2.md)
for the independent build format.
