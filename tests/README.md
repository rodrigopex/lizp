# v0.1.0 validation

Run from the project root using the [host prerequisites](../README.md#build-and-run-on-a-host).
Normal regression tests require neither a Zephyr checkout nor Lua.

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host
ctest --test-dir build/host --output-on-failure
python3 -B -m unittest discover -s frontends/lizp/tests
```

`ctest` exercises the C runtime, ISA header and assembler, independent
package admission, native adapter prototypes and faults, generated
machines, replacements, the scalar library and Zephyr **host stubs**.
The [source-model replay](lizp_runtime/run.py) checks independent C
execution against Lizp effects and state. Python discovery also runs
compiler cases outside the CMake targets. Generated packages and C files
belong in the build tree; `fixtures/` contains source inputs and negative
cases, not programs to deploy.

The optional `lizp_lsp` protocol test skips if `pygls` is unavailable.
To include it, add `-DBVM_LSP_PYTHON=/path/to/venv/bin/python3` when
configuring CMake, using an environment with the
[server dependencies](../frontends/lizp/lsp/requirements.txt).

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

Follow the [workspace setup](../README.md#set-up-the-zephyr-test-workspace)
and the [setup Ztest](zephyr/setup/README.md) for actual Cortex-M3 QEMU
execution. The [sleep checklist](../samples/zephyr/msleep/README.md)
explains the separate application and target qualification requirement.
An emulator pass is not a board timing or stack bound.
