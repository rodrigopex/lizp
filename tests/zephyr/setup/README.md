# Scalar setup on Cortex-M3

This Ztest runs the [sampling policy](../../fixtures/native_setup/setup.lizp)
and checks default and named entries, application errors, native faults,
result lifetimes, and rejection of incompatible or underprovisioned packages.

From the [Zephyr workspace](../../../README.md#set-up-the-zephyr-test-workspace)
`ws/`, run:

```sh
PYENV_VERSION=zephyr west twister -T ../tests/zephyr/setup \
  -p qemu_cortex_m3 --inline-logs -O ../build/twister-setup
```

Alternatively, build and run the ELF directly:

```sh
PYENV_VERSION=zephyr west build -b qemu_cortex_m3 \
  -d ../build/zephyr-setup ../tests/zephyr/setup
qemu=$(sed -n 's/^QEMU:FILEPATH=//p' ../build/zephyr-setup/CMakeCache.txt)
python3 ../tests/zephyr/setup/run_qemu.py --qemu "$qemu" \
  --elf ../build/zephyr-setup/zephyr/zephyr.elf
```

The runner requires both `BVM_SETUP_ZTEST_SUCCESS` and Ztest's success
summary. It stops QEMU after a verdict or a 30-second timeout.
