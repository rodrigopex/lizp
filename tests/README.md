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

For `lizp_lsp` and `lizp_lsp_composition`, configure with
`-DBVM_LSP_PYTHON=/path/to/venv/bin/python3`, using an environment with the
[server dependencies](../frontends/lizp/lsp/requirements.txt). Without
`pygls`, those optional protocol checks are skipped; core-only and static C
sample builds do not require that dependency.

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

## Optional Zephyr checks

`PYENV_VERSION=zephyr python3 -B tests/zephyr/workspace/test_setup.py`
tests workspace creation offline using Git, west and PyYAML in temporary
directories. It does not install an SDK or change `ws/`.

After [workspace setup](../README.md#set-up-the-zephyr-test-workspace):

- The [static configuration Ztest](zephyr/lizp_static_config/README.md)
  runs the portable queue checks on Cortex-M3 QEMU or an nRF52833 DK.
  Building for the DK and flashing it are separate options.
- The [setup Ztest](zephyr/setup/README.md) exercises BVM admission and
  execution on Cortex-M3 QEMU.
- The [sleep checklist](../samples/zephyr/msleep/README.md) explains the
  separate application and target qualification requirement. An emulator
  pass is not a board timing or stack bound.
