# Lizp-only application API and automatic machine instantiation

This experiment compares the stock generated machine C with three generated
metadata headers and one maintained instantiation translation unit. Both
variants run the same [application](main.c) against the unchanged BVM. The
Zephyr trial uses the macro variant. No public production API change.

```c
#include "lizp.h"

lz_vm *vm = LZ_VM_GET(primary);
if (lz_vm_is_ready(vm)) {
    uint32_t result;
    lz_status status = LZ_VM_RUN(primary, 3, &result);
    /* Consume result only if status == LZ_OK. */
}
```

The application names only `LZ_` macros/constants and `lz_` types/functions.
`lz_vm` is opaque; load results, status codes and behavior images alias the
existing BVM types rather than translating errors. `lz_vm_init`,
`lz_vm_load`, `lz_vm_deinit`, `lz_vm_init_result`, `lz_vm_is_initialized`
and `lz_vm_is_ready` operate on the handle. Use only this facade for a given
machine; mixing raw lifecycle calls with the facade would bypass its state.
The caller serializes access. Readiness does not imply exclusive access.

## What is generated

[provision.py](provision.py) reads [machines.lizp](machines.lizp), handles
the two experimental lifecycle options and delegates all ordinary VM,
trait, capacity and behavior checks to the production frontend.

- `lz_properties.h`: machine properties and iteration lists. The public
  [lizp.h](lizp.h) uses `LZ_VM_DECLARE` and `LZ_BEHAVIOR_DECLARE`. No
  definition or declaration macro appears in application C.
- `lz_tables.h`: typed frame-binding rows per trait. [instantiate.h](instantiate.h)
  owns the C structure initializers, shares immutable native authority per
  trait, and allocates private stack, data, scratch and two binding banks per
  VM. Zero data or binding capacity uses `NULL`, not a zero-length C array.
- `lz_payload.h`: compiled bytes per selected embedded behavior, not per VM.
  [instances.c](instances.c) instantiates each image and machine once.

The six machines include three counters sharing the same trait, an empty
machine that later receives a behavior, a sealed echo preload, an empty
deferred echo with zero data and binding capacity, and a borrowed sample
reader. The second counter also defers initialization. The test checks
separate counter state, replacement, a rejected load preserving state,
single evaluation, null input, deinitialization and references from [another
translation unit](peer.c). A native call counter checks that initialization
and replacement never execute the instrumented behaviors.

The trial uses the existing scalar `u32 → u32` package ABI. `LZ_VM_RUN`
dispatches to two typed functions, not arbitrary generated prototypes.
The reading adapter binds a pointer only during the serialized call on
the single `probe` machine, as in the [borrow experiment](../integrated/README.md).
The behavior gets a scalar field via a native wrapper, not a pointer cell.
The singleton bridge and test counter are fixture-specific, not a general
borrowed argument implementation. The generator supports the listed traits,
explicit v1 fixture IDs and single-result frame bindings only.

## Reproduce the portable comparison

From the project root with Python 3.10+, C11, ASan/UBSan and optionally
Zephyr SDK 1.x Arm GCC and QEMU:

```sh
python3 -B experimental/provisioning/compare.py
python3 -B experimental/provisioning/compare.py --sdk ~/.local/zephyr-sdk-1.0.1
```

Outputs are under `build/provision/{host,arm}/{stock,macros}`. Without the
Zephyr hooks the harness explicitly initializes the non-deferred set in
`main`; priority ordering is tested only in the real Zephyr builds.

| Cortex-M3, GCC 14.3.0 `-Os`, SDK 1.0.1 | Generated C control | Shared macros |
|---|---:|---:|
| Generated compilation inputs | 14 files / 39,179 B | 3 files / 7,103 B |
| Preprocessed non-core C (`-E -P`) | 160,878 B | 65,070 B |
| Compile + link median on this Mac | 337.5 ms | 150.0 ms |
| Flash | 24,176 B | 20,464 B |
| Static RAM | 2,824 B | 2,824 B |
| Native authority arrays | 4 / 1,536 B | 2 / 528 B |
| GCC local frame: `invoke` / `main` | 16 / 104 B | 16 / 104 B |

Five alternating builds per variant, excluding Python generation, common
core compilation and QEMU. Timings are local observations, not guarantees.
Both ELFs include semihosting and the harness; flash sums `.init`, `.text`,
`.rodata` and `.data`, RAM sums `.data` and `.bss`. Frame sizes are not
call-chain or stack high-water measurements. Both controls use the same
Lizp facade, properties, behavior definitions and package bytes. The stock
control **also** emits private C preloads and per-machine authority tables.
Thus the delta includes sharing and fewer translation units, not just
preprocessor syntax. No hardware latency measurements.

## Reproduce the Zephyr lifecycle tests

Use a local Zephyr workspace with `modules/hal/cmsis_6`, SDK 1.0.1 and
the [discovery Python environment](../native_discovery/zephyr_app/README.md).
Tested at Zephyr `v4.5.0-5778-gf6d6c71e94a3` on `qemu_cortex_m3`.

```sh
export PYENV_VERSION=zephyr CCACHE_DISABLE=1
export ZEPHYR_BASE=/path/to/zephyrproject/zephyr
export ZEPHYR_SDK_INSTALL_DIR="$HOME/.local/zephyr-sdk-1.0.1"
configure() {
  cmake -GNinja -S experimental/provisioning -DBOARD=qemu_cortex_m3 \
    -DUSER_CACHE_DIR="$PWD/build/provision-cache" \
    -DZEPHYR_MODULES="$ZEPHYR_BASE/../modules/hal/cmsis_6" \
    -DZEPHYR_TOOLCHAIN_VARIANT=zephyr "$@"
}
configure -B build/provision-zephyr
configure -B build/provision-bad -DEXTRA_CONF_FILE=bad.conf
cmake --build build/provision-zephyr -j 6
cmake --build build/provision-bad -j 6
python3 -B experimental/provisioning/test_provision.py -v
```

With `CONFIG_LIZP_AUTO_INIT=y`, [startup.c](startup.c) uses `SYS_INIT` at
`APPLICATION`. The actual order was `empty` (60), `probe` (Kconfig default
70), `primary` (80), `fixed` (90). Neither deferred VM ran an init hook.
When automatic initialization is unavailable, explicit priorities are
rejected; omit them for a manual Zephyr configuration. No `:auto-run` option.

The normal image used 23,608 B flash and 8,760 B RAM in the Zephyr linker
report. The negative control substituted an incompatible preload on `probe`
(23,652 B flash, 8,760 B RAM). Zephyr ignores hook return values, so the
facade retains the initial admission result. The application checked that
`probe` was initialized but not ready, loaded a compatible image and ran it.
Later hooks still succeeded. Both boots printed `PASS: provisioning calls=8`.

The tests also require compiler rejection of wrong pointer types, excess
arguments and missing names, and linker rejection of duplicate instantiation.
Without `ZEPHYR_SDK_INSTALL_DIR` the boot test skips; the other tests run on
the host independently.
