# Static Lizp configuration on Zephyr

This Ztest builds the [portable queue sample](../../../samples/host/static/README.md)
without linking BVM. `bvm_lizp_static` composes `schema.lizp` followed by
`application.lizp` and generates `lizp_generated.h` in the build directory.
The host and Zephyr entry points use the same C provisioning checks.

Only `events` and `commands` get buffers. The test checks their order,
capacities, sizes and independent writable storage. Compile-time checks
also cover the disabled `debug`, incomplete `spare` and absent `trace`.
The 1,152 bytes are queue storage, not total firmware RAM.

Run the commands below from the [Zephyr workspace](../../../README.md#set-up-the-zephyr-test-workspace)
`ws/`, with Zephyr's Python test requirements and SDK installed. QEMU needs
`qemu-system-arm`.

## Run on QEMU

```sh
PYENV_VERSION=zephyr west twister -T ../tests/zephyr/lizp_static_config \
  -p qemu_cortex_m3 --inline-logs -O ../build/twister-lizp-qemu
```

## Build for the nRF52833 DK without flashing

The DK also needs `modules/hal/nordic`. If you created `ws/` with the
older CMSIS-only manifest, add `hal_nordic` to the import allowlist in
`manifest/west.yml` as in the [current manifest](../workspace/west.yml)
and run `PYENV_VERSION=zephyr west update --narrow --fetch-opt=--depth=1`.

```sh
PYENV_VERSION=zephyr west twister -T ../tests/zephyr/lizp_static_config \
  -p nrf52833dk/nrf52833 --build-only --inline-logs -O ../build/twister-lizp-dk-build
```

## Flash and run on the nRF52833 DK

**This replaces the firmware on the selected board.** Install SEGGER J-Link,
connect the DK's debug USB port and close other serial monitors. Set `UART`
to its serial device and `PROBE` to the matching J-Link serial number.
Twister reads the console at 115200 baud.

```sh
PYENV_VERSION=zephyr west twister -T ../tests/zephyr/lizp_static_config \
  -p nrf52833dk/nrf52833 --device-testing --device-serial "${UART:?set UART}" \
  --west-runner=jlink --west-flash="--dev-id=${PROBE:?set PROBE},--no-erase" \
  --inline-logs -O ../build/twister-lizp-dk
```

`--no-erase` avoids requesting a mass erase; programming still overwrites
the application. For either execution, check that Twister reports one test
case passed, not just built. The per-platform `handler.log` includes
`LIZP_STATIC_CONFIG_ZTEST_SUCCESS` and `PROJECT EXECUTION SUCCESSFUL`.
