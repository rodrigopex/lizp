# Replace a monitoring policy on linked firmware

Two host executables model firmware with compatible but different C layouts.
They share one [machine](machine.lizp), [trait](trait.lizp), embedded
[factory policy](factory.lizp), and generated public contract. The C program
passes a `const struct sensor_sample *` to a generated thread invocation. Lizp
checks validity and signed temperature, updates a persistent alarm counter
and calibrates a private copy, leaving the original sample unchanged. The
display native receives a complete ASCII string only if `format` succeeds;
the alarm call does not depend on formatting success. Both policies stop
incrementing at `u32.max` and continue to activate the alarm. This is a
policy choice, not a change to checked arithmetic in the standard library.

## Run

From the repository root with [host build prerequisites](../../../README.md#build-and-run-on-a-host):

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host --target bvm_monitoring_0 bvm_monitoring_1
./build/host/samples/host/monitoring/bvm_monitoring_0
ctest --test-dir build/host --output-on-failure -V -R '^monitoring_replacement$'
```

Running the binary without arguments demonstrates the factory policy. The
CTest replay compiles the [update](update.lizp) **after both binaries link**.
It stages the unmodified production compiler separately, starts Python in
isolated mode, and audits file reads. The consumer receives only
`machine-contract.lizp` and `update.lizp`. It does not have the firmware
tree, C headers, trait, generated C, factory behavior or linker outputs.
The audit checks accidental dependencies, not malicious compiler code.
In that consumer directory, the equivalent package command is:

```sh
python3 -I -S -B ../compiler/tools/lizpc update.lizp --emit package \
  --machine-contract machine-contract.lizp --out-dir manual-update
cmp manual-update/package.bvmp update/package.bvmp
```

The driver gives the same `update/package.bvmp` to both already-linked layouts.
It also compiles a same-size candidate against a deliberately stale alarm grant
and expects target admission to reject it. For a direct replay, pass the
retained `update/package.bvmp` and `rejected/package.bvmp` files, in that order,
to either binary. The replay prints its `build/host/samples/host/monitoring/replay/run-*`
directory and retains compiler outputs, the negative diagnostic, and both
execution logs there.

| Step | Counter and effects |
|---|---|
| Invalid sample; valid `INT32_MIN` and 80 °C | Count stays zero. Factory calibrates valid readings without alarming or changing the display. |
| Valid 91 °C | Count becomes 1. Alarm receives the calibrated copy (gain 8); the source still has gain 7. Display shows `Alarm 1: 91 C`. |
| Reject stale grant | No alarm, calibration or display change. The next 91 °C reading advances the live factory count to 2 and displays `Alarm 2: 91 C`. |
| Accept update; valid 60 °C | Fresh count 10, no alarm at the new threshold. No automatic display change. |
| Valid 61 °C | Count becomes 11 and display shows `Early 11: 61 C`. The update calibrates only above threshold. |
| Valid `INT32_MAX` | Count becomes 12 and the alarm still fires. The message does not fit, so the last complete display is unchanged. |
| Restore preload; valid 61 °C, then 81 °C and 100 °C | Count is zero at 61 °C. At 81 °C the restored factory policy alarms and displays `Alarm 1: 81 C`. At 100 °C it alarms again without changing the display. |
| Near-maximum counters, both policies | Separate test packages start at `u32.max` minus one. Two hot readings both alarm and return `u32.max`; neither publishes partial text. |

## Storage and update boundary

The CMake build passes `--known-behavior-source update.lizp` to the compact
machine generator. That input is for sizing; the update is not linked into
firmware. For example, the factory needs 14 private text bytes (including
NUL), while the known update raises the inferred ceiling to 16. The replay
checks that the consumer compiler rejects a 17-byte request even when using
the current export. See `machine/vm_resources.json` in the build output for
per-workload requirements and private components. The generated scratch
minimum is 504 bytes, separate from private VM memory; the caller provides
one workspace with a descriptor, scratch array and nonblocking lock.

The application serializes initialization, invocation, load, restore and
deinitialization. It uses ordinary verified `bvm_vm_load()` and keeps the
installed package bytes live and immutable until `bvm_vm_restore()` replaces
them or `bvm_vm_deinit()` releases them. The 1024-byte host file buffer is
test transport, not the machine's package limit. The display sink copies its
view synchronously into application-owned storage; replacing or restoring VM
state does not undo native effects. No update transport, authentication,
durable rollback, or state migration is provided.

## Cortex-M3 measurements

The [release checks](../../../tests/README.md) describe the `--monitoring`
probe. It embeds the compiled update for measurement, unlike the post-link
host replay. It measures initialization and update admission, then invokes
the update and separately verifies restored factory behavior. Arm GCC
14.3.0 `-Os`, QEMU `mps2-an385`, whole probe images, bytes:

| Layout / span check | ELF text | Data | BSS | Private VM | Shared group | Admission stack | Invoke stack |
|---|---:|---:|---:|---:|---:|---:|---:|
| A before review (`57286f1`) | 24564 | 152 | 676 | 388 | 437 | 1184 | 472 |
| A portable | 24708 | 152 | 776 | 396 | 529 | 1176 | 536 |
| A flat | 24692 | 152 | 776 | 396 | 529 | 1176 | 520 |
| B portable | 24728 | 152 | 780 | 400 | 529 | 1176 | 544 |
| B flat | 24712 | 152 | 780 | 400 | 529 | 1176 | 528 |

Private VM and group storage are included in static RAM. The baseline
predates the saturation guard and uses different packages; the four new
images use identical update bytes. Stack canaries measure the paths run,
not worst-case bounds. QEMU is not a physical timing measurement.

## nRF52833 DK timing

The [board test](../../../tests/monitoring/main.c) uses Zephyr's DWT timing
API on a PCA10100 (Cortex-M4, 64 MHz), layout A, flat addresses, size
optimization, Zephyr `f6d6c71e94a`. One run of 100 trials reported:

| Operation | Min cycles | Mean cycles | Max cycles | Mean µs |
|---|---:|---:|---:|---:|
| Initialize with factory | 147143 | 147427 | 149689 | 2303.5 |
| Load update | 100513 | 100698 | 103069 | 1573.4 |
| At threshold | 6681 | 6681 | 6681 | 104.4 |
| Alarm with display | 13161 | 13184 | 15471 | 206.0 |
| Alarm with text overflow | 12709 | 12755 | 15037 | 199.3 |

The complete Zephyr image used 44,688 B flash and 8,576 B RAM. Each
trial reinstalls both policies, verifies effects and restores the preload.
Invocation intervals include the sample helper and native in-memory sinks,
not UART printing or physical sensor/display I/O. Interrupts remain enabled;
observed extrema are not worst-case guarantees.

See the [public contract](../../../spec/lizp-machine-contract-v5.md).
