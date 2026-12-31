# Integrated monitoring baseline

One machine runs a [factory behavior](factory.lizp) and accepts an
[independently built update](update.lizp) without relinking. Both use one
monitoring manifest, the same experimental `BVMF` format and the same ten
trial instructions. This is a closed profile, not production `lizpc`, a
device driver or Zbus integration.

## Run

From the repository root with Python 3.10+, `patch` and a C11 compiler with
ASan/UBSan. The optional Arm run uses the [discovery](../native_discovery/README.md)
environment with pyelftools, Zephyr SDK 1.0.1 and bare-metal QEMU.

```sh
python3 -B experimental/monitor/test_monitor.py -v
python3 -B experimental/monitor/run.py
PYENV_VERSION=zephyr python3 -B experimental/monitor/run.py --sdk ~/.local/zephyr-sdk-1.0.1
```

The runner prints a fresh `build/monitor/…` directory. It stages the generic
scope, text, monitor and memory patches in a private core copy. It checks
the selected C fields on both layouts (host golden or SDK Clang and DWARF),
allocates ledger IDs, and emits `monitor.manifest` and `factory.bvm`. The
second build must export the same contract and factory bytes. Only after
all firmware images link does a separate Python process compile the update
with an empty environment, no C headers, ledger, generated C or factory
source. To repeat that compilation inside the printed directory:

```sh
cd consumer
python3 -I -S -B policy.py --manifest monitor.manifest update.lizp -o manual.bvm
cmp manual.bvm update.bvm
```

The 2 KiB length-prefixed mailbox is test transport, not an update protocol.
Package bytes must stay immutable and live throughout their loan. Neither
the fingerprint nor the manifest authenticates a sender.

## What runs

`run(sample, result)` binds one read-only native sample for the duration of
one synchronous call. The existing scalar ABI has a reserved zero argument;
the verifier forbids bytecode from accessing it. Three mapped locations
expose `valid` as bool, `temperature` as signed i32, and a writable u32
counter. The counter's four-byte initializer is committed only on successful
activation. `incf` uses checked standard addition, not an extra opcode.

`ENTER 1` copies just the reviewed calibration into the VM. The test
calibrator increments its scale; it never changes the source. `ENTER 5`
inside that scope creates a bounded ASCII buffer. The verifier tracks
outside → calibration → empty buffer → formatting attempted, requiring
matching states at joins. `LEAVE` clears the buffer before exposing the
calibration again. Only a live copy may be calibrated or sent to the alarm
adapter. Faults unwind both scopes. The [display adapter](../unified/text.c)
refuses incomplete output. The alarm and display are synchronous test
sinks, not real hardware. A failed invocation does not undo earlier stores
or external effects.

| Scenario | Observed result |
|---|---|
| Invalid sample | No calibration, display or alarm |
| Valid at 80 C | Factory calibrates the copy but does not alarm |
| Valid at 91 C | `Alarm 1: temperature 91 C`; scale 7 becomes 8 on the copy only |
| Scale 65535 | Native fault, locals cleared, count remains 1 |
| Busy workspace | Replacement returns busy without eviction |
| High-bit message, call before copy, wrong fuel claim | All rejected; subsequent factory runs advance the count to 4 |
| Successful update | Counter starts at 10, threshold moves to 60 C, calibration moves inside the hot branch |
| 61 C | `Early 11: 61 C` |
| `INT32_MAX` | The 16-byte message overflows; no new display, but count advances and alarm still fires |
| Restore preload | Counter starts at zero; 61 C no longer triggers the alarm |

## Resource accounting

[machine.lizp](machine.lizp) supplies the fuel ceiling. The compiler infers
stack peak and verification workspace from the preload. An optional trailing
`:memory N` caps private RAM via a C static assertion; it does not expand the
closed profile's limits. The profile grants six operations, one calibration
register and one 64-byte text register. A smaller buffer uses that storage
with its own checked bound. The [transition layer](../memory/transition.h)
owns a separate nonblocking workspace loan. This test uses safe replacement
and restore; it does not exercise destructive replacement or concurrent
invocations. Calls on a given VM must be serialized.

| Measurement | Factory | Update |
|---|---:|---:|
| Image | 249 B | 237 B |
| Instructions / longest path fuel | 24 / 24 | 24 / 24 |
| Peak stack | 2 cells | 2 cells |
| Verification workspace | 282 B | 282 B |

On M3 and M4F the machine reserves 288 B privately (228 B VM, 48 B binding
banks and 12 B execution array) plus 283 B for scratch and its flag once.
Host private storage was 456 B. Linked Arm static RAM was 1,960 B; flash
was 19,472 B on M3 and 19,520 B on M4F for both layouts, including the
factory and test harness. The update is external. Host and Arm manifests,
factory bytes, update bytes and mailbox streams matched. M3 GCC local frames
were 40 B for `run`, 64 B for `bvm_run`, 72 B for formatting, 152 B for
admission and 320 B for package verification. These are not stack high-water
measurements. Native work is not included in instruction fuel. No physical
board timing was measured.

The compiler supports the forms in these two fixtures, one constant u32
initializer, one format site and a fixed nesting order. ADC conversion,
arbitrary native signatures, record arrays, persistent aggregate storage
and plugin generation are not part of this profile.
