# Selective C imports in a configured Zephyr build

This is an **experiment**, not release `lizpc` syntax or a Zbus plugin.
It compiles a real Zephyr application and runs the unmodified BVM on the
SDK's Cortex-M3 QEMU. Start with [imports.lizp](imports.lizp):

```lisp
(import "zephyr/drivers/gpio.h"
  (:struct (pin-spec gpio_dt_spec))
  (:function (gpio.ready gpio_is_ready_dt))
  (:constant (active-low GPIO_ACTIVE_LOW)))
```

Header imports require a string and one or more nonempty keyword groups:
`:struct`, `:opaque`, `:function`, `:variable` or `:constant`. There is no
implicit kind inference. Ordinary `(import std)` in the behavior remains a
Lizp library import, handled by the stock compiler.

Within a group, a pair is `(local-name original_C_name)`, like `with-slots`. A bare
identifier keeps its name. The C spelling is case-sensitive; the Lizp name
is normalized by the reader. Duplicate aliases and duplicate C imports are
errors. `:opaque` deliberately hides the representation even when the C
definition is visible. `:struct` requires a complete mapping. Here the full
`gpio_dt_spec` includes its port pointer, pin and DT flags. The device and
Zbus channel are opaque. The imports form one ordered translation unit:
visibility through transitive or earlier includes is allowed, not proof of
the physical origin of a declaration.

## Reproduce

From the repository root, set `ZEPHYR_BASE` to a configured local Zephyr
checkout with its matching `modules/hal/cmsis_6` sibling in the workspace.
Use a Zephyr Python environment with pyelftools, CMake, Ninja, dtc and SDK
1.x with LLVM, Arm GNU and host QEMU. Tested on arm64 macOS with local
Zephyr `v4.5.0-5778-gf6d6c71e94a` (not the pinned v4.5.0 checkout), SDK
1.0.1, Clang 19.1.7, GCC 14.3.0, Python 3.12.2 and pyelftools 0.33.

```sh
export PYENV_VERSION=zephyr CCACHE_DISABLE=1
export ZEPHYR_SDK_INSTALL_DIR="$HOME/.local/zephyr-sdk-1.0.1"
export ZEPHYR_BASE=/path/to/zephyrproject/zephyr
app=experimental/native_discovery/zephyr_app
configure() {
  cmake -GNinja -S "$app" -DBOARD=qemu_cortex_m3 \
    -DUSER_CACHE_DIR="$PWD/build/discovery-cache" \
    -DZEPHYR_MODULES="$ZEPHYR_BASE/../modules/hal/cmsis_6" \
    -DZEPHYR_TOOLCHAIN_VARIANT=zephyr "$@"
}
configure -B build/discovery-zephyr
configure -B build/discovery-named -DEXTRA_CONF_FILE=named.conf
cmake --build build/discovery-zephyr -j 6
cmake --build build/discovery-named -j 6
python -B "$app/test_app.py" -v
```

`test_app.py` boots both images and stops each emulator after the serial
verdict. To compare all three extraction paths, including the memory-heavy
full AST, run these **sequentially**:

```sh
for build in build/discovery-zephyr build/discovery-named; do
  python -B "$app/build_interface.py" "$build" --sdk "$ZEPHYR_SDK_INSTALL_DIR" --compare
done
```

## Build path and authority

1. CMake waits for Zephyr's generated headers. [scan.py](scan.py) reads
   the GCC command for [probe.c](probe.c) from this trusted build's
   compilation database. It checks the SDK compiler, working directory,
   CPU, Thumb and forced macro inputs. The experiment supports this Ninja
   command shape, not arbitrary wrappers, response files or boards.
2. Arm GCC compiles the selected address probes with the actual application
   options and DWARF 4, producing an object and a header depfile. Neither
   the DWARF object nor an AST is linked. SDK Clang keeps the application
   includes, macros, target and sysroot, drops known GCC-only flags, uses
   the target's short-enum policy measured on a tiny enum and adds the GCC
   system include directory. No host compiler fallback.
3. Clang dumps only `probe_` declarations (including `__typeof__` aliases
   for selected variables and functions) plus a filtered record dump per
   requested complete struct. [build_interface.py](build_interface.py)
   requires exact agreement with GCC on logical declarations and layout
   witnesses. GCC rechecks the generated C types and assertions at build time.
4. See `interface/board.lizp`, `board.manifest.json`, `trait.lizp` and
   `bindings.c` under each build directory. The first is a reader-checked
   catalog; `trait.lizp` is the actual scalar contract. Ten imports do **not**
   grant ten operations. The fixture explicitly grants four adapters plus
   `std`. `device.ready` and `gpio.ready` use the GPIO0 port and spec,
   `bus.size` widens the static channel's message size to `u32`, and
   `board.baud` reads the devicetree console speed. `active-low` is imported
   but not granted. Effects and object choices are reviewed fixture code,
   not inferred from C signatures.
5. [policy.lizp](policy.lizp) returns the channel's four-byte message size
   only when the supplied baud matches and both readiness tests succeed.
   [main.c](main.c) checks 115200 → 4 and 115201 → 0. No publication,
   listener registration or hardware access beyond Zephyr's normal device
   initialization and readiness checks is needed.

## Measurements

Median of three scans per backend in separate Python workers. Includes
compiler execution, I/O and model normalization, not CMake, linking or Python
startup. RSS is each process's high-water mark, not their sum. Object
and JSON byte counts include build paths. The normal build runs targeted
DWARF **and** filtered Clang; full AST is comparison-only.

| `CONFIG_ZBUS_CHANNEL_NAME` | Extractor | ms | Intermediate bytes | Python peak KiB | Compiler child peak KiB |
|---|---|---:|---:|---:|---:|
| n | GCC DWARF | 80.22 | 7,588 | 34,768 | 39,552 |
| n | Filtered Clang | 93.58 | 106,983 | 34,336 | 52,608 |
| n | Full Clang | 474.80 | 140,505,886 | 728,016 | 53,392 |
| y | GCC DWARF | 83.27 | 7,604 | 34,816 | 39,568 |
| y | Filtered Clang | 95.80 | 106,830 | 34,400 | 52,576 |
| y | Full Clang | 469.77 | 140,582,168 | 728,848 | 53,408 |

All three agreed. Enabling names changed the channel size from 20 to 24
bytes and `message_size` offset from 4 to 8. The exposed catalog and
generated machine C stayed identical. The whole-image Zephyr link reports
were 22,520 vs 22,536 bytes flash and 7,736 bytes RAM each. Both policies
required 161 package bytes, 190 scratch bytes and 13 fuel. No physical
hardware, stack high-water or execution latency measurements.

Use filtered discovery for small explicit selections. It invokes Clang
once more per complete struct, so the break-even point for large catalogs
remains open. This fixture is not a general C parser: it checks selected
types, constants, functions and layout witnesses, not all macros or ABIs.
