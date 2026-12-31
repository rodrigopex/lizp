# Bounded ASCII on a replaceable machine

This host sample displays an immutable literal and a message built from an
unsigned and a signed integer. The replacement uses a private calibration
copy, a persistent scalar counter and two simultaneous text buffers. It
deliberately displays a buffer after ignoring a failed format; that call
sees `""`, not a truncated message. Both adapter and frame natives consume
text synchronously, without retaining any address.

From the repository root:

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host --target bvm_ascii_fixed bvm_ascii_planned
./build/host/samples/host/ascii_text/bvm_ascii_fixed
python3 -B tools/lizpc samples/host/ascii_text/replacement.lizp --emit package \
  --machine-contract build/host/samples/host/ascii_text/fixed/machine-contract.lizp \
  --out-dir build/ascii-replacement
./build/host/samples/host/ascii_text/bvm_ascii_fixed build/ascii-replacement/package.bvmp
ctest --test-dir build/host --output-on-failure -R 'ascii_text'
```

The preload displays `Initial 1`. The independent replacement begins
with fresh scalar state and displays `4294967295:-2147483648~`, two empty
strings (an empty successful format and an overflowing format), and
`Done`. A later native fault leaves the result untouched, clears scoped
storage and preserves the preceding counter update. In the replay,
rejected images do not disturb the active replacement or the counter.

The fixed machine infers its 25 text bytes and two text scopes from the
preload. The planned machine also considers the explicitly listed
replacement and infers the owning register and larger code limits.
The generated contract names only public types, grants, and capacities;
the independent compile does not use the board header or generated C.

See [contract v5](../../../spec/lizp-machine-contract-v5.md#optional-bounded-ascii)
for behavior syntax, [package v6](../../../spec/package-v6.md#bounded-ascii-extension)
for wire details, and the [test guide](../../../tests/README.md) for the
Cortex-M3 comparison and retained evidence.
