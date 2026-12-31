# Native interface discovery with the Zephyr SDK

This isolated experiment compares two independent descriptions of the same
[sensor header](sensor.h), then runs a [Lizp behavior](policy.lizp) through
generated bindings on an emulated Arm Cortex-M3. No release compiler, ISA,
package format or runtime changes. This is **bare-metal QEMU**, not a Zephyr
application build or a general-purpose header importer.

The [configured Zephyr follow-up](zephyr_app/README.md) exercises selective
`import` keyword groups, compiler flags from `compile_commands.json`, Kconfig and
devicetree, with a real `qemu_cortex_m3` Zephyr image.

## Reproduce

From the repository root, use a Python 3.10+ environment with `pyelftools`
(tested with the existing `zephyr` pyenv, Python 3.12.2, pyelftools 0.33).
The benchmark uses Unix `resource` statistics. The SDK needs its LLVM, Arm
GNU and QEMU components. No west workspace or project-specific SDK download
is required.

```sh
export PYENV_VERSION=zephyr
export ZEPHYR_SDK_INSTALL_DIR="$HOME/.local/zephyr-sdk-1.0.1"
python -B experimental/native_discovery/test_discovery.py -v
python -B experimental/native_discovery/run.py
```

`run.py --sdk PATH` overrides the environment. The runner requires a Zephyr
SDK 1.x installation and resolves `llvm/bin/clang`, Arm GCC and QEMU inside
it, including symlink targets. It never searches `PATH` for host Clang.
The SDK Clang driver is given an explicit `--target=arm-none-eabi`; both
compilers use `-mcpu=cortex-m3 -mthumb -ffreestanding -std=c11`.

## What is generated

The two configurations write to `build/native_discovery/humidity-1/` and
`build/native_discovery/humidity-0/`.

1. [discover.py](discover.py) parses Clang's JSON AST. Independently it
   compiles a GCC `-gdwarf-4` object with one `__typeof__(&name)` probe per
   selected symbol, and follows the type references with pyelftools. Neither
   probe object nor debug metadata is linked. Both use enum expressions to
   evaluate two explicitly selected integer macros and four ABI witnesses.
2. Each extractor resolves typedefs, named records, the opaque device,
   anonymous nested aggregates, enumeration values, fixed arrays, qualifiers
   and function types. The runner requires agreement on all members and
   signatures, checks the independent [golden fixture](expected.json), and
   compares layout witnesses before generating bindings.
3. [generate.py](generate.py) emits `sensor.lizp` (experimental declaration
   catalog, reader-checked only), `sensor.manifest.json` (logical catalog,
   layout and grants), `sensor_bindings.h` (C11 assertions and prototypes),
   `sensor_bindings.c` (adapters) and `trait.lizp` (the executable scalar ABI).
   Both paths must generate byte-identical artifacts in the parity test.
4. The stock compiler builds the machine from that trait. Both SDK compilers
   check the generated C. SDK GCC links it with the original header, the
   [firmware fixture](main.c), BVM and picolibc. SDK QEMU runs `mps2-an385`
   with semihosting. The fixture verifies the original C object's address,
   the behavior result and the actual alarm side effect.

Discovery alone grants nothing. The firmware selects five nonblocking
operations in addition to `std`. `sensor.read` binds the first parameter
to `&current_sample`, taking only `raw` from the VM. Two adapters read
`valid` and `temperature`, one reads `SENSOR_LIMIT`, and one calls
`alarm_activate`. `sensor_ready` and `sensor_calibrate` have prototypes
but no implementation and are never called. `sensor_reset` is not exported.
Parameter names are positional because the GCC probe describes function
types, not source parameter names. No pointer is passed in bytecode.

## Observations

Zephyr SDK 1.0.1, Clang 19.1.7, Arm GCC 14.3.0 and QEMU 10.0.2 on arm64
macOS. Including the header without probes found **6/6** selected symbols
in the AST and **0/6** in this GCC debug object. Targeted probes recovered
all six. This does not imply that every GCC build drops unused declarations.

| Humidity enabled | Enum bytes | Sample bytes | Payload offset |
|---|---:|---:|---:|
| SDK Clang defaults for Cortex-M3 | 4 | 44 | 40 |
| SDK GCC defaults for Cortex-M3 | 1 | 40 | 36 |
| Both with explicit `-fshort-enums` | 1 | 40 | 36 |

With humidity disabled and the same explicit enum policy, both report
36 bytes and payload offset 32. Sample alignment is 4 in both builds.
Use the **firmware's** enum policy for real projects; do not add short
enums unconditionally. Logical agreement alone missed the default ABI drift.

Five runs per matched configuration, median elapsed time including compiler
launch, intermediate I/O and normalization. RSS is the worker's child-process
high-water mark and the Python worker's own high-water mark, not their sum.

| Tool | Humidity | ms | AST JSON or probe ELF bytes | Child / worker peak KiB |
|---|---|---:|---:|---:|
| Clang | on | 9.64 | 132,213 | 26,400 / 33,856 |
| GCC DWARF | on | 27.52 | 4,464 | 17,776 / 34,304 |
| Clang | off | 11.04 | 131,054 | 26,384 / 33,824 |
| GCC DWARF | off | 27.46 | 4,416 | 17,776 / 34,368 |

Both images printed:

```text
raw=80 alarm=0
raw=81 alarm=81
raw=126 alarm=0
raw=99 alarm=0
PASS: monitoring
```

The cases cover equality, above threshold, failed read (old sample still
hot), and an invalid sample. `arm-zephyr-eabi-size` reported text 18,192,
data 200, BSS 5,760 bytes for each whole demo ELF including runtime and
semihosted I/O. No stack high-water or hardware latency measurements.

## Limits and recommendation

Prefer SDK Clang for discovery and the actual target compiler for validation.
The fixture uses a fixed selection of names, C spellings and calling policies;
it does not infer lifetimes, effects or permissions. Only ordinary fields
are supported. Bit-fields fail the tests deliberately. The golden model
detects missing/extra fields; `_Generic` alone cannot enumerate a header.
The layout witnesses are not an exhaustive ABI comparison. `f32` and the
union are described but not evaluated by the VM. Raw compiler dumps are not
stable distribution artifacts. Next test actual Zephyr compilation commands,
generated headers and configuration-dependent driver declarations before
choosing whether DWARF should be a required cross-check.
