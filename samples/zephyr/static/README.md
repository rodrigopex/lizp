# Static Lizp configuration on Zephyr

This reference application uses the production BVM repository Zephyr module
with `CONFIG_LIZP_STATIC=y`. It keeps the standard `${APPLICATION_SOURCE_DIR}/app.lizp`
entry point and registers `schema.lizp` explicitly before that entry. The
module resolves the image's final Kconfig model, feeds a private snapshot to
the Lizp static compiler, and generates `lizp_generated.h`. The generated
header is only configuration macros: this sample does not link or execute
BVM, a format library, or a runtime Kconfig reader.

Lizp requires Zephyr's resolved `SERIAL` capability and adds a diagnostics
feature only when the resolved `LOG` capability is enabled. Both settings are
enabled by the supplied `prj.conf`; the `SERIAL` assertion does not enable a
Zephyr subsystem. The `telemetry.ring` schema computes each buffer's byte
requirement. C owns distinct, static arrays and independently compares the
sum of their `sizeof` values with Lizp's aggregate. These are application
buffers, not total image RAM.

## Prerequisites

Use the repository's pinned workspace setup and toolchain documented in the
[workspace setup guide](../../../README.md#set-up-the-zephyr-test-workspace).
The sample's reproducible run commands assume the pinned Zephyr checkout,
west, the `zephyr` pyenv environment, the Zephyr SDK, and `qemu-system-arm`.
No board is flashed.

From the repository root, set the absolute repository path and the path to
the prepared Zephyr workspace:

```sh
export repo="$(pwd -P)"
export ws="${ZEPHYR_WORKSPACE:?set this to the prepared Zephyr workspace path}"
export PYENV_VERSION=zephyr
export CCACHE_DISABLE=1
export ZEPHYR_BASE="$ws/zephyr"
```

Run every `west` command below from the parent workspace directory (`ws`),
not from the Zephyr checkout. Give each build its own absolute output path and
cache directory:

```sh
cd "$ws"
west build --cmake -b qemu_cortex_m3 \
  -d "$repo/build/cp8-qemu" "$repo/samples/zephyr/static" \
  -- -DZEPHYR_EXTRA_MODULES="$repo" \
     -DUSER_CACHE_DIR="$repo/build/cp8-cache-qemu"
```

The repository is explicitly named as an extra module because the pinned
workspace does not otherwise discover this checkout. Do not put redaction
selectors in the CMake cache; the sample has no sensitive configuration
values.

## Run and replay the QEMU image

The firmware reports one `LIZP_STATIC_SAMPLE_SUCCESS` line and then returns
from `main`. It writes through the resolved UART console directly, avoiding
target-side formatted printing. Zephyr continues running, so the helper
captures the output and stops QEMU immediately after the success marker:

```sh
cd "$repo"
PYENV_VERSION=zephyr python3 -B samples/zephyr/static/tests/run_qemu.py \
  --elf "$repo/build/cp8-qemu/zephyr/zephyr.elf"
PYENV_VERSION=zephyr python3 -B samples/zephyr/static/tests/replay_and_negative.py \
  --repo "$repo" --build-dir "$repo/build/cp8-qemu"
PYENV_VERSION=zephyr python3 -B samples/zephyr/static/tests/test_run_qemu.py
```

Replay compiles the module's exact ordered `lizp_combined.lizp` with the same
resolved snapshot into a separate output directory and compares header bytes.
The negative cases verify that an absent Kconfig snapshot is an error and
that a failed static assertion keeps its operands and formatted message.
Their input files are in `tests/`; they are intentionally not registered as
application fragments.

With the supplied configuration, the calculated and actual storage are both
304 bytes (256 telemetry bytes plus 48 diagnostic bytes). If `LOG` is
disabled in a separate image, static composition omits the diagnostic feature
and C omits that array.

## Build for nRF52833 DK (no flashing)

Use a second build and cache directory. This command only builds the image:

```sh
cd "$ws"
west build --cmake -b nrf52833dk/nrf52833 \
  -d "$repo/build/cp8-nrf52833" "$repo/samples/zephyr/static" \
  -- -DZEPHYR_EXTRA_MODULES="$repo" \
     -DUSER_CACHE_DIR="$repo/build/cp8-cache-nrf52833"
```

## Regression and resource evidence

Run the Python/C host and language-server checks listed in the root
[test guide](../../../tests/README.md), including its `BVM_LSP_PYTHON`
configuration for both LSP tests. The sample's replay and negative checks are
separate from the existing [portable C11 sample](../../host/static/README.md)
and the [static configuration Ztest](../../../tests/zephyr/lizp_static_config/README.md).

For a target image, inspect the exact linked ELF rather than treating the
Lizp buffer total as total RAM:

```sh
sdk="${ZEPHYR_SDK_INSTALL_DIR:-$HOME/.local/zephyr-sdk-1.0.1}"
toolbin="$sdk/gnu/arm-zephyr-eabi/bin"
for board in cp8-qemu cp8-nrf52833; do
  elf="$repo/build/$board/zephyr/zephyr.elf"
  "$toolbin/arm-zephyr-eabi-size" "$elf"
  "$toolbin/arm-zephyr-eabi-nm" -u "$elf"
  "$toolbin/arm-zephyr-eabi-nm" -S --size-sort "$elf" |
    grep -E 'telemetry_storage|diagnostics_storage'
  "$toolbin/arm-zephyr-eabi-nm" "$elf" |
    grep -E 'bvm_(exec|init|vm_)|lizp_format|bvm_format|lz_format' || true
done
```

On the pinned Zephyr v4.5.0 toolchain, this sample measured 19,628 bytes of
flash and 6,624 bytes of RAM on `qemu_cortex_m3`, and 29,328 bytes of flash
and 7,104 bytes of RAM on `nrf52833dk/nrf52833`. These are the Zephyr linker
region totals emitted by each successful build, not the app-buffer-only
number. `arm-zephyr-eabi-size` reported `text+data` of 19,628/29,316 bytes
and `data+bss` of 6,628/7,103 bytes, respectively. The QEMU FLASH region
agrees with `text+data`; the DK FLASH region is 12 bytes larger. RAM region
accounting differs from `data+bss` by −4 bytes for QEMU and +1 byte for the
DK.
The inspected ELF has no undefined symbols and no BVM or Lizp format/runtime
symbols. `format_set`/`format_table` names, if present, belong to Zephyr's
logging implementation intentionally selected by `CONFIG_LOG=y`; Lizp's
static `format` and assertion messages are compile-time only. Stack size is
not inferred from the two arrays. Use Zephyr's stack analysis or linker map
and report the method if giving a stack measurement.

The `nm -S` output confirms both application arrays survived `-Os` in each
linked image: `telemetry_storage` is 256 bytes (`0x100`) and
`diagnostics_storage` is 48 bytes (`0x30`). Their total matches the
304-byte Lizp calculation; neither storage object is optimized away.

## Troubleshooting

- **`CONFIG_LIZP_STATIC` is undefined or `app.lizp` is ignored:** confirm the
  BVM repository is discovered as a Zephyr module and that
  `CONFIG_LIZP_STATIC=y` is in `prj.conf`. The module is disabled by default.
- **Snapshot generation or composition fails:** check that `ZEPHYR_BASE`
  points to the pinned Zephyr checkout, run west from its parent workspace,
  and use a private, fresh build directory. The module intentionally fails
  rather than using an old snapshot after configuration errors.
- **`kconfig.SERIAL` or `kconfig.UART_CONSOLE` is false:** these are real
  application capability requirements, not values Lizp can enable. Check the
  board configuration and the `CONFIG_SERIAL=y` and `CONFIG_UART_CONSOLE=y`
  settings in this sample's `prj.conf`.
- **Replay reports different bytes:** use the `lizp_kconfig.json` and
  `lizp_combined.lizp` from the same image build. Do not edit either generated
  file; inspect source registration order and rebuild the image.
- **QEMU does not start:** verify `qemu-system-arm` is on `PATH` and that the
  ELF was built for `qemu_cortex_m3`. The helper exits with captured emulator
  output if the marker is not reached.
- **A build fails with a socket path error:** Twister may exceed macOS socket
  path limits. This standalone flow does not use Twister; keep the workspace
  and build paths short if another Zephyr tool reports that limit.
