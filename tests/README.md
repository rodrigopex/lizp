# v0.1.0 validation

Run from the project root using the [host prerequisites](../README.md#build-and-run-on-a-host).
Normal regression tests require neither a Zephyr checkout nor Lua. Configure
with `BVM_LSP_PYTHON` pointing to a Python environment with the optional
`pygls` dependency to run the language-server protocol tests, including the
static-composition editor test.

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host
ctest --test-dir build/host --output-on-failure
python3 -B -m unittest discover -s frontends/lizp/tests
```

`ctest` exercises the C runtime, ISA header and assembler, independent
package admission, native adapter prototypes and faults, generated
machines, replacements, the Lizp scalar and static evaluators/build helper,
the scalar library and Zephyr **host stubs**.
The [source-model replay](lizp_runtime/run.py) checks independent C
execution against Lizp effects and state. Python discovery also runs
compiler cases outside the CMake targets. Generated packages and C files
belong in the build tree; `fixtures/` contains source inputs and negative
cases, not programs to deploy.

The [machine contract sample](../samples/host/machine_contract/README.md)
links the host machine first. The CTest driver then invokes the isolated
compiler, compares package bytes and resource requirements to the trait
path, and checks replacement and rejection on that binary. To run only
the machine contract checks after configuring `build/host`:

```sh
cmake --build build/host --target bvm_machine_contract_sample
ctest --test-dir build/host --output-on-failure -R 'machine_contract'
```

The [typed machine sample](../samples/host/typed_machine/README.md) repeats
independent replacement for package v3. It compares Python and C admission
on packages with invalid types, arity, argument locations, flow and capacities,
and checks preflight, runtime faults and state retention.

```sh
cmake --build build/host --target bvm_typed_machine_sample bvm_typed_tick_test
ctest --test-dir build/host --output-on-failure -R 'typed_machine'
```

The [native location sample](../samples/host/native_locations/README.md)
compiles one independent package v4 replacement and runs it on two C
layouts with different offsets. It tests C/Python admission parity,
permission and type mismatches, failed replacement preserving live state,
borrow preflight, fault recovery, and C witness type/alignment diagnostics:

```sh
cmake --build build/host --target bvm_native_locations_0 bvm_native_locations_1
ctest --test-dir build/host --output-on-failure -R 'native_location'
```

The [native lifetime sample](../samples/host/native_lifetimes/README.md)
checks package v5 with independently compiled replacement bytes, raw v5
vectors against both readers, compile-time diagnostics, and caller-owned
C provisioning witnesses for activation, rejection, exit and unwind:

```sh
cmake --build build/host --target bvm_native_lifetimes_sample
ctest --test-dir build/host --output-on-failure -R 'native_lifetime'
```

The [indexed location sample](../samples/host/indexed_locations/README.md)
replays one independently compiled v6 replacement on two C layouts and
a planned machine. It checks scalar and record selections, inherited
rights, assignment results, bounds and narrowing faults, state on
rejection, and independent C/Python admission on malformed metadata and
bytecode. The compiler tests also check the generated C array witnesses:

```sh
cmake --build build/host --target bvm_indexed_fixed_0 bvm_indexed_fixed_1 bvm_indexed_planned_0 bvm_indexed_witness
ctest --test-dir build/host --output-on-failure -R 'indexed_locations'
```

The [bounded ASCII sample](../samples/host/ascii_text/README.md) checks
exact-fit signed/unsigned formats, empty overflow even without a guard,
fault unwind with a live owning copy and text buffer, and state across
rejection and replacement. It compiles replacement bytes against only the
public contracts and compares C/Python admission of independent v6 vectors.
Python discovery also checks compiler limits and pre-ASCII package bytes.

```sh
cmake --build build/host --target bvm_ascii_fixed bvm_ascii_planned
ctest --test-dir build/host --output-on-failure -R 'ascii_text'
```

The [integrated monitoring sample](../samples/host/monitoring/README.md) links
two layouts before separately compiling one update against the shared export.
It checks signed thresholds, calibration on a private copy, display overflow
without loss of the alarm, compiler rejection at one byte over the text limit,
and preservation of live state and display after a rejected load. It then
accepts the update with fresh state and restores the immutable factory policy.
Both policies also run from one count below `u32.max` through saturation.

```sh
cmake --build build/host --target bvm_monitoring_0 bvm_monitoring_1
ctest --test-dir build/host --output-on-failure -R '^monitoring_replacement$'
```

The [planned memory sample](../samples/host/memory/README.md) checks the public
transition API, shared scratch ownership, safe rejection, destructive
admission and preload recovery. The focused tests also run a typed v5
replacement built against the exported contract and check the generated C
budget assertion.

```sh
cmake --build build/host --target bvm_memory_sample bvm_planned_lifetimes_test
ctest --test-dir build/host --output-on-failure -R 'planned_memory|lizp_vm_memory'
```

With a Zephyr SDK Arm compiler prefix and `qemu-system-arm`, the freestanding
probe compares the same v5 preload, replacement and invocation before and
after planning. It also links a fixed v1 machine for Cortex-M0 without an
atomic adapter. Give it an extracted source tree before planned memory, and
a new output directory:

```sh
python3 -B tests/cortex_m3_lifetimes/run.py build/baseline build/memory-m3 \
  --memory --prefix "$HOME/.local/zephyr-sdk-1.0.1/gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-"
```

Use `--indexed` instead of `--memory` with the extracted pre-v6 baseline
to compare matched fixed v5 images, then run the v6 replacement in fixed
original/revised layouts and with planned backing. The output retains
ELFs, maps, stack-usage files, packages and canary measurements.

Use `--ascii` with an extracted #18 source tree to run the same array-only
v6 probe before and after the ASCII extension. It also exercises the ASCII
sample as fixed and planned v6 images. Compare the first pair for the cost
on an unchanged workload; the ASCII images execute different behavior.

The four monitoring images cover both C layouts with portable and
flat-address span comparisons. Use a fresh output directory. To include
a baseline, replace `-` with the path to an earlier monitoring source tree.

```sh
python3 -B tests/cortex_m3_lifetimes/run.py - build/monitor-m3 \
  --monitoring --prefix "$HOME/.local/zephyr-sdk-1.0.1/gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-"
```

For the physical timing replay use a configured Zephyr workspace, its
Python environment and a dedicated nRF52833 DK. Set `ZEPHYR_BASE` to the
workspace's Zephyr checkout and run from this repository. Building does not
program the device:

```sh
west build -b nrf52833dk/nrf52833 -d build/monitor-dk tests/monitoring
```

Only if replacing the existing application is intended, open the board's
115200 8N1 serial console and flash the selected J-Link:

```sh
west flash -d build/monitor-dk -r jlink --dev-id "$SERIAL" --no-erase --reset \
  --file "$PWD/build/monitor-dk/zephyr/zephyr.bin" --file-type bin
```

Expect the DWT frequency, 100-trial min/mean/max cycles and `monitor PASS`.
See the [measurements and scope](../samples/host/monitoring/README.md#nrf52833-dk-timing).

For `lizp_lsp` and `lizp_lsp_composition`, configure with
`-DBVM_LSP_PYTHON=/path/to/venv/bin/python3`, using an environment with the
[server dependencies](../frontends/lizp/lsp/requirements.txt). Without
`pygls`, those optional protocol checks are skipped; core-only and static C
sample builds do not require that dependency. The composition protocol test
uses synthetic snapshots to test multiple configurations, source-position
hover, completion, diagnostics and refresh; no Zephyr checkout is required.

The independent [static C sample](../samples/host/static/README.md) can be
built directly without configuring BVM tests or requiring Ninja:

```sh
cmake -S samples/host/static -B build/static-sample -DCMAKE_BUILD_TYPE=Release
cmake --build build/static-sample
ctest --test-dir build/static-sample --output-on-failure
./build/static-sample/lizp_static_provisioning_sample
```

For ASan and UBSan with Clang or GCC:

```sh
cmake -S . -B build/san -DCMAKE_BUILD_TYPE=Debug -DBVM_SANITIZERS=ON
cmake --build build/san
ctest --test-dir build/san --output-on-failure
```

For release validation, repeat the Release, sanitizer and Python discovery
checks from an extracted `git archive` of the candidate tree. The source
archive must build and test without Git metadata or `experimental/`.

## Optional Zephyr checks

`PYENV_VERSION=zephyr python3 -B tests/zephyr/workspace/test_setup.py`
tests workspace creation offline using Git, west and PyYAML in temporary
directories. It does not install an SDK or change `ws/`.

The CP5 focused tests exercise the [live-model adapter](../spec/lizp-zephyr-static.md#cp5-implementation-and-qualified-extraction-seam)
with the pinned workspace's Kconfiglib, including source replacement, path
aliases, redaction and publication failure. Run from the BVM root:

```sh
export PYENV_VERSION=zephyr CCACHE_DISABLE=1 ZEPHYR_BASE=/path/to/ws/zephyr
python3 -B tests/zephyr/workspace/test_lizp_zephyr_kconfig.py
```

Add `--build-dir build/cp5-configure-checks` (a new directory) to also
exercise Zephyr's real configure transaction. These checks cover reverting
configuration after an invalid redaction, fragment checksum aliases, and
separator-bearing caller environment on both enabled and disabled images.
They also exercise single-key redactions that have special meaning in CMake.

The separate `tests/zephyr/lizp_kconfig_snapshot` application discovers a
test-only Zephyr module and enables it with `CONFIG_LIZP_STATIC=y`. The
app's Kconfig and a user function exercise original environment handling
and auxiliary model isolation. For example, build from the pinned workspace
root, with `repo` set to the absolute BVM checkout:

```sh
CFLAGS=-DCP5_TEST_Q=1 LIZP_KCONFIG_REDACT='OFF;CACHE' west build --cmake \
  -b qemu_cortex_m3 -d "$repo/build/cp5-qemu" \
  "$repo/tests/zephyr/lizp_kconfig_snapshot" \
  -- -DUSER_CACHE_DIR="$repo/build/cp5-cache"
```

Repeat the command for a cached configure. Use a separate build directory
for `nrf52833dk/nrf52833`; optionally pass
`'-DSHIELD=max7219_8x8;x_nucleo_iks01a3'` to exercise multiple shields.
Do not print the generated `lizp-static/lizp_kconfig.json` or flash hardware.

The production module suite is independent of the CP5 fixture. It invokes
`west` from the pinned workspace and puts all outputs under a new, private
build directory:

```sh
python3 -B tests/zephyr/workspace/test_lizp_zephyr_static.py \
  --build-dir build/cp6-module -v
```

With the environment above, it builds QEMU and DK images, checks ordered
discovery and command records, exercises incremental changes, missing
output recovery and configure failures, and compares the generated headers
with standalone replay. It does not run QEMU or flash the DK. The host
static composition tests separately exercise the optional `KCONFIG` argument
without Zephyr.

After [workspace setup](../README.md#set-up-the-zephyr-test-workspace):

- The [static configuration Ztest](zephyr/lizp_static_config/README.md)
  runs the portable queue checks on Cortex-M3 QEMU or an nRF52833 DK.
  Building for the DK and flashing it are separate options.
- The [setup Ztest](zephyr/setup/README.md) exercises BVM admission and
  execution on Cortex-M3 QEMU.
- The [sleep checklist](../samples/zephyr/msleep/README.md) explains the
  separate application and target qualification requirement. An emulator
  pass is not a board timing or stack bound.
