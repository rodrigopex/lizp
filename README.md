# LIZP — Lifecycle Integration for Zephyr Products

With **LIZP v0.1.0**, write embedded policies in Lizp, compile them on a
host with `lizpc`, and run them in the Behavior Virtual Machine (BVM).
Keep drivers, scheduling and resource limits in C. The portable C11 runtime
uses fixed storage and needs neither a heap nor a compiler on the device.

## Build and run on a host

Use CMake 3.20+, a C11 compiler and Python 3.10+ (standard library only).
From the repository root:

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host
ctest --test-dir build/host --output-on-failure
./build/host/bvm_setup_sample
./build/host/bvm_std_sample
```

The [setup sample](samples/host/setup/README.md) prints `Sampling period: 1000 ms`.
It uses a generated, firmware-linked instance and explicitly grants one
C function. The [counter sample](samples/host/std/README.md) prints `42`
and checks that adding one to `UINT32_MAX` faults. Its entire policy is:

```lisp
(import std)
(behavior next-count :requires counter :input n
  (+ n 1))
```

The [trait](samples/host/std/trait.lizp) specifies what the policy can call.
The [machine](samples/host/std/machine.lizp) selects the initial behavior.
The [C caller](samples/host/std/main.c) supplies `41` and reads the result.

To build just the C library, without Python:

```sh
cmake -S . -B build/core -DBUILD_TESTING=OFF
cmake --build build/core
```

## Choose an integration

| Need | Start here |
|---|---|
| Run default or named entries in firmware | [Generated instances](frontends/lizp/README.md#compile-a-verified-package-or-embedded-instance) |
| Run a single `u32` → `u32` policy against a fixed contract | [Trait-backed machines](samples/host/std/README.md) |
| Compile a replacement without sharing the original trait or firmware inputs | [Public machine contracts](samples/host/machine_contract/README.md) |
| Call a thread machine with typed scalar arguments and independently replace its policy | [Typed machines](samples/host/typed_machine/README.md) |
| Borrow C struct fields through verified locations and run one policy on two prebuilt layouts | [Native locations](samples/host/native_locations/README.md) |
| Construct and copy reviewed C values with checked lexical lifetimes | [Native object lifetimes](samples/host/native_lifetimes/README.md) |
| Run a monitoring policy with planned memory, bounded text, and separate update compilation and restore | [Integrated monitoring](samples/host/monitoring/README.md) |
| Generate standalone static configuration macros for C | [Static provisioning sample](samples/host/static/README.md) |
| Connect typed C functions or handwritten wrappers | [Native declarations](spec/native-manifest-v1.md) |
| Understand admission, memory and lifetime rules | [v0.1.0 architecture](PROJECT.md) |

Target verification is the default. Trusted embedding is an explicit
build-time choice for immutable firmware only. The host tests demonstrate
replacement of an idle machine's behavior, **not** authenticated loading or
over-the-air deployment.

## Set up the Zephyr test workspace

Zephyr is optional. With Git and `west` available in the `zephyr` pyenv
environment, run from the repository root, outside any other west workspace:

```sh
sh tests/zephyr/workspace/setup.sh
```

The [manifest](tests/zephyr/workspace/west.yml) selects Zephyr v4.5.0 and
its `cmsis_6` and `hal_nordic` revisions. The script creates `ws/`, checks
for depth-one checkouts and refuses to overwrite an existing workspace.
Install Zephyr's Python requirements, SDK and QEMU separately for `qemu_cortex_m3`.

- [Static Lizp configuration](tests/zephyr/lizp_static_config/README.md)
  tests native queue storage on QEMU and `nrf52833dk/nrf52833` without BVM.
- [Static Lizp on Zephyr](samples/zephyr/static/README.md) combines resolved
  platform capabilities with application-owned static buffers, runs on QEMU,
  and builds for `nrf52833dk/nrf52833` without flashing.
- [Hello World](samples/zephyr/hello/README.md) and the
  [calculator](samples/zephyr/calculator/README.md) opt into trusted embedding.
- [Counters](samples/zephyr/counters/README.md) uses target verification
  and compares shared and independent state.
- [Bounded sleep](samples/zephyr/msleep/README.md) illustrates the optional
  sleep contract. It refuses to run until the application qualifies its
  target and calling context.

## Editor support

The [Zed extension](editors/zed/README.md) highlights `.lizp` files and
starts `tools/lizp-lsp`. The server checks syntax as you type and uses
the Zephyr build's `lizp_commands.json` for compiler diagnostics on save.

See the [Lizp compiler reference](frontends/lizp/README.md) and
[test commands](tests/README.md).
