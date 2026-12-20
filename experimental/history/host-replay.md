# Archived Lizp-to-C execution regression

These commands refer to the original tree. For the current tests see
[validation](../../tests/README.md).

`phase3c.lizp` is a host test fixture. `run.py` lowers it,
calls `emit_package(behavior)`, writes the standalone v1 bytes
only under the selected build directory, and passes those bytes to
`runner.c`. The C runner independently declares the interface, entry and
native authorities and capacity buffers; it does not derive these authorities
from package claims. It performs `bvm_package_verify`, `bvm_package_init`, and
real entry invocations.

`reference.py` models only this sample's fixed-width source behavior. Every
invocation's status, result cells, persistent state, and ordered native IDs and
arguments are compared with the C runner's JSON-lines records. Checked
`u32` addition is exercised at the inner and outer operations: the adjacent
success `0x7ffffffe`, outer overflow `0x7fffffff`, and inner overflow
`0x80000000` each run in a fresh instance. The normal sequence also checks
state recovery after an unconditional native fault, both branch outcomes,
nested branch execution, composed macros, and short-circuit omission of the
predicate call. Qualified, aliased, and exposed source spellings must produce
identical complete package bytes and reports.

Each reported stack, data, binding, verifier-scratch, package-size, and
per-entry fuel limit is admitted at the reported capacity and independently
reduced by one to check rejection. The executable and generated package are
host-test artifacts, not a deployment interface, external loading path, or
optional C-embedding mechanism.

## Reproduction

From the repository root:

```sh
cmake -S . -B build/host-proof-release -DCMAKE_BUILD_TYPE=Release
cmake --build build/host-proof-release
ctest --test-dir build/host-proof-release --output-on-failure
```

For AddressSanitizer and UndefinedBehaviorSanitizer:

```sh
cmake -S . -B build/host-proof-sanitize -DCMAKE_BUILD_TYPE=Debug -DBVM_SANITIZERS=ON
cmake --build build/host-proof-sanitize
ctest --test-dir build/host-proof-sanitize --output-on-failure
```

Standalone reproduction after building the C target:

```sh
python3 -B tests/host_proof/run.py \
  --runner build/host-proof-release/bvm_host_proof_runner \
  --output build/host-proof-release/generated/phase3c-proof.bvmp
```

The optimized-Python path uses the same checks without relying on Python
`assert` statements:

```sh
python3 -B -O tests/host_proof/run.py \
  --runner build/host-proof-release/bvm_host_proof_runner \
  --output build/host-proof-release/generated/phase3c-proof-opt.bvmp
```

The runner accepts only a
package path created by this test orchestration and is not a production loader.
