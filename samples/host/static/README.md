# Portable static provisioning

This C11 example uses Lizp's static configuration output to provision two
independent, fixed-size software queue buffers. The Lizp inputs are separate
and ordered: `schema.lizp` defines `messaging.queue`, then `application.lizp`
declares the application instances. The files use `progn` to group
declarations without adding a schema scope or changing the node tree.
No BVM or Zephyr headers, libraries, or
runtime are used. C owns both arrays; the generated header contains only
configuration macros and does not allocate or initialize storage.

## Build and run

From the repository root, build the sample directly:

```sh
cmake -S samples/host/static -B build/static-sample -DCMAKE_BUILD_TYPE=Release
cmake --build build/static-sample
ctest --test-dir build/static-sample --output-on-failure
./build/static-sample/lizp_static_provisioning_sample
```

Or include it in the regular testing build:

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host --target lizp_static_provisioning_sample
ctest --test-dir build/host -R lizp_static_provisioning_sample --output-on-failure
./build/host/samples/host/static/lizp_static_provisioning_sample
```

Expected output:

```text
Lizp configured application-memory: 1152 bytes
C fixed queue storage (sizeof): 1152 bytes
Provisioned queues: 16/1024 bytes, 8/128 bytes
```

The first number is the configuration calculation: 16 double-buffered items
of 32 bytes plus 8 items of 16 bytes. The second sums the actual per-queue
C array sizes with `sizeof`; in this example those objects total 1152 bytes.
Each enabled-iteration expansion creates its own file-scope C11 compound
literal array, sized directly from that node's public `storage_size` constant.
Equal capacities do not select or share a buffer. These are application
queue buffers only, not a total firmware RAM measurement (they exclude
descriptors, stacks, alignment and other program state).

The `debug` queue is enabled locally but disabled by its `diagnostics`
ancestor. `spare` is disabled and omits required `item-size`; `trace` is
absent. `LZ_FEAT_FOREACH_ENABLED` supplies only `events` and `commands` to the
descriptor initializer, so the disabled and absent nodes create no storage
objects. Runtime checks confirm queue order, configured sizes, actual array
sizes, independent addresses and use. All access uses the public `LZ_`
macros; no generated private identifiers are referenced.

The host entry point and the [Zephyr Ztest](../../../tests/zephyr/lizp_static_config/README.md)
both run `check_queue_provisioning()` from `provisioning.c`.

## Generated artifacts and replay

Generated files are kept under the binary directory only:

- `generated/lizp_combined.lizp` — schema followed by application source,
  suitable for an ordinary `lizpc --emit static` replay.
- `generated/lizp_generated.h` — standalone static C API header included by
  `provisioning.c`.

To replay and compare the generated header:

```sh
python3 -B tools/lizpc build/static-sample/generated/lizp_combined.lizp \
  --emit static --out-dir build/static-sample/replay
cmp build/static-sample/generated/lizp_generated.h \
  build/static-sample/replay/lizp_generated.h
```

The comparison succeeds with no output when replay is identical.
