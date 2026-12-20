# Zephyr sleep qualification and verification records

The trait, behavior and machine here exercise optional direct `zephyr.msleep`.
`main.c` demonstrates a **private, application-owned main-thread calling path**,
not a callback or workqueue. It intentionally refuses provisioning until the
target qualification below exists. It is not a claim of Zephyr execution.

## Implemented boundary

`lizpc --emit vm` emits a dedicated immutable three-u32 sleep config, binds the
reviewed wrapper's `.user` to that exact object, and sets `.msleep`. All bindings
and both application adapters are generated into the machine's translation unit.
The dedicated `bvm_machine_sleeper_init(policy)` checks the wrapper identity and
user-pointer identity before calling the independent core initializer, including
for empty machines. Invalid qualification returns `BVM_ERR_ARGUMENT`; an initial
package rejection remains `BVM_ERR_ADMISSION` with an initialized empty machine.
No generic `private_provision` is emitted for opted-in machines: `bvm_init` cannot
bypass the validator. V1 machine generation keeps its original path and bytes.

The policy and its thread must stay live and immutable through deinit. Dedicated
`bvm_machine_sleeper_run()` accepts **no context enum**. It checks current thread,
ISR/pre-kernel/kernel yield eligibility, and the private application's caller
approval before consuming staged input. The wrapper repeats kernel eligibility
checks at each kernel call; it cannot rediscover application locks.
Same-instance reentry through generated init or run returns `BVM_ERR_BUSY`
before either policy hook runs, matching the core's own reentry rule. This
holds during native execution and when a policy hook itself re-enters init or
run: a per-machine entry flag covers hook evaluation, which happens before the
core marks the VM busy. Hooks must be pure and call no VM API; core calls made
from a hook cannot be detected. The flag is a same-thread guard, not a lock.
Generated run rejects a deinitialized machine before reading the saved policy
pointer. A failed re-init does not revive that policy loan. The host lifetime
regression uses a stack-local policy that expires after successful deinit,
including subsequent re-inits rejected for a missing policy and for failed
qualification; sanitized tests explicitly enable ASan stack-use-after-return
detection.

Trusted C can bypass any C API, including calling `bvm_vm_run` or the wrapper
directly. Those are not authorized package/application paths. The policy is a
trusted firmware boundary, not authentication of hostile native C.

`qualify(config)` is a mandatory, application-owned, **fail-closed** gate.
There is deliberately no permissive default or generic target certificate.
Before replacing this sample's `return false`, review and record:

1. The exact Zephyr Git revision, board, toolchain, generated `.config` digest,
   tick rate, timeout width, tickless configuration and scheduler options.
2. Source evidence for `k_msleep` argument/result types, timeout conversion and
   all of `0..1000` as finite representable non-spinning sleeps, including zero
   and sentinel exclusion. Check conversions before claiming qualification.
3. The dedicated thread's identity, priority, stack and locking policy.
   ISR probes/thread identity cannot distinguish a synchronous listener,
   driver/timer/application callback on that same thread, unknown callback
   provenance, application locks, or arbitrary co-exposed native behavior.
4. The **entire** immutable registry and every possible native sequence:
   here `app.duration`, sleep, `app.remaining`. The two application bindings
   perform only scalar conversion/store, take no locks, invoke no callbacks,
   change no scheduler/IRQ state and preserve eligibility on every normal return.
   New bindings require a new audit; a NONBLOCKING effects byte is not proof.
5. Caller serialization of push/run/load/pop/deinit for the whole sleeping
   invocation, no locks needed by the VM held while asleep, and package/config
   lifetimes. The busy flag protects same-thread reentry, not data races.

No scheduling or locking abstraction is introduced. There are no pairs, printk
or yield exports, busy waits, heap allocations or mutable sleep budgets.

## Reproducible host evidence

Follow the [host test instructions](../../tests/README.md). To run just
the sleep checks after building:

```sh
ctest --test-dir build/host -R msleep --output-on-failure
```

`msleep_cli_parity` invokes the actual CLI standalone and preloaded, for L=1000
and for L=INT32_MAX, and checks exact stderr and bytes. It writes its own
build-tree directory, never the fixtures the stub tests compile.
`msleep_generated_stub` builds that generated machine, independently verifies
the same package, and checks zero, L, L+1, negative, remaining-ms/early result
propagation, backend results exactly at and just outside both i32 bounds
(including negative results), fresh later calls, busy run/load/staging/deinit
reentry (including the generated entry points with rejecting hooks, which are
not called, and re-entry from inside each hook), mismatched wrapper or `.user`
and missing policy members rejected before qualification, and context rejection
with preserved staged input. `msleep_empty_stub` repeats this after loading the
package into an empty machine. `msleep_admission_stub` embeds a preload with one
corrupted byte: initial admission fails, the machine stays initialized and keeps
its policy, and a later valid load runs the same checks. `msleep_wide_stub`
repeats them with L=INT32_MAX and B=UINT32_MAX.
`msleep_sample_qualified_admission` builds a build-tree copy of `main.c` whose
qualify accepts, against the corrupted preload: the sample must deinitialize,
releasing its policy, before returning `BVM_ERR_ADMISSION`. All generator
inputs, including `spec/isa-v0.json`, are listed once in
`cmake/bvm_lizpc_depends.cmake`, shared by the host tests and this sample.
Host stubs are **not real Zephyr execution**, timing or timeout qualification.
For this package N=1, L=1000, B=3000, R=1000 requested milliseconds. B is not a
deadline. Actual target flash, RAM, wrapper/kernel stack and latency are unmeasured.

## QEMU validation of the reviewed implementation

The stock sample built for `qemu_cortex_m3`; it still refuses to
qualify by default. A separate test copy of the same sample replaced only the
application qualification hook and added test checks and console output.
The Lizp policy, generated machine path, verifier and sleep wrapper were
unchanged. In the scratch firmware the qualification accepted only the
reviewed sleep ID with `L=1000` and `B=3000`, on the main-thread path.

- Zephyr `41d10b59730406bbab4ca9f1fbbe9e96aafb4966`, CMSIS `1c1840af7a7e757d6e2fec3ddb0e5ce0dfcc93c8`, Zephyr SDK 1.0.1 (GNU 14.3.0).
- Board `qemu_cortex_m3/ti_lm3s6965`: 100 Hz, tickless, 64-bit timeouts,
  single CPU, multithreading and `SCHED_MULTIQ`, main priority 0 and stack
  capacity 2,048 B. Harness `.config` SHA-256:
  `863ae1d709b13d633ce727378bcb93ff23da40962b75c409011714733db22342`.
- At this revision, `include/zephyr/sleep.h` converts the `int32_t` milliseconds
  through `Z_TIMEOUT_MS`; `include/zephyr/sys/clock.h` yields 0–100 relative
  ticks for 0–1,000 ms with this configuration, excluding the `-1` forever
  sentinel. `kernel/sleep.c` explicitly yields for zero, otherwise schedules
  a timeout, reports zero on normal expiry and reports remaining ticks on
  early wake. The harness's timer callback only wakes the main thread; it
  never calls BVM. Only the main thread accesses the machine.

Observed in `west build -t run` (the test runner stopped QEMU after `PASS`):

```text
MSLEEP zero OK
MSLEEP ordinary OK ticks=5
MSLEEP early wake OK remaining=960
MSLEEP over-limit fault OK
MSLEEP QEMU PASS
```

The ordinary request was 40 ms; the early wake interrupted a 1,000 ms request.
A 1,001 ms request returned a native fault without a result. The QEMU harness
linked 20,732 B flash and 5,496 B RAM; these are whole-image sizes, not the
cost of the library. Stack use, wall-clock bounds and hardware were not
measured. This validates the tested configuration, not other targets or an
unqualified build of the stock sample.

## Build the stock sample

From the [pinned workspace](../../README.md#set-up-the-zephyr-test-workspace)
`ws/` directory:

```sh
PYENV_VERSION=zephyr west build -b qemu_cortex_m3 \
  -d ../build/zephyr-msleep ../samples/zephyr/msleep
```

Inspect the generated `.config` and pinned source, complete the reviewed
qualification above, rebuild, then run:

```sh
PYENV_VERSION=zephyr west build -d ../build/zephyr-msleep -t run
```

As shipped, the sample still fails closed before effects. Do not count a run
of the unqualified sample as sleep execution.
