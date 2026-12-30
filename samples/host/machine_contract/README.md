# Replace a policy using only a public machine contract

This host sample first links a replaceable machine with an initial policy.
It grants the custom `sensor.adjust` native and the scalar `std` library.
All six limits are inferred from the initial package. A replacement uses
the same grants and capacities but a different initial value for its
persistent counter.

From the repository root:

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host --target bvm_machine_contract_sample
ctest --test-dir build/host --output-on-failure -V -R '^machine_contract_replacement$'
```

The build runs the usual `lizpc --emit vm` command with the additional
`--export-machine-contract` flag. The distributable file is
`build/host/generated/machine_contract/machine-contract.lizp`. The generated
C, C header, `vm_resources.json`, trait, initial behavior and linked binary
stay with the machine builder.

Give the replacement author the public contract and a compatible `lizpc`
distribution. The author only needs that compiler, the contract file and
behavior source:

```sh
python3 -I -S -B /path/to/compiler/tools/lizpc replacement.lizp \
  --emit package --machine-contract machine-contract.lizp --out-dir replacement
```

The test driver copies the production compiler and only those two inputs
to a consumer directory, with Python isolated from site packages. It checks
that the compiler does not read the firmware project, trait, SDK, ledger,
binary or generated C in the surrounding workspace. It compares the
resulting package bytes, C initializer and resource report to the regular
trait build, then runs the already-linked executable. The test prints the
retained artifact directory under `build/host/machine-contract-sample/`.

Expected executable output:

```text
preload: 15, 20; replacement: 105; rejected ungranted native; continued: 110
```

The first two calls accumulate from the preload's initial value of 10.
Loading the replacement starts fresh state at 100. The driver also supplies
a well-formed candidate compiled against a deliberately incorrect native
ID. The linked machine rejects it as an interface mismatch, and the next
call uses the accepted replacement's state and already staged input.
No relink, update transport, or authentication is involved. See the
[contract specification](../../../spec/lizp-machine-contract-v1.md).
