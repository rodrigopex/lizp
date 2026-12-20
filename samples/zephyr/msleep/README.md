# Bounded sleep on Zephyr

**The sample refuses to sleep by default.** `qualify()` in [main.c](main.c)
returns `false`, so initialization returns `BVM_ERR_ARGUMENT` before any
behavior executes. Building the example does not qualify a target.

The [trait](sleepy.lizp) selects `zephyr.msleep`, with a maximum of
1,000 ms per call and 3,000 ms requested per invocation. The
[machine](machine.lizp) enables sleep and preloads the [policy](policy.lizp),
which explicitly selects package v2. Admission counts all emitted sleep
sites, including alternative branches. The wrapper rejects negative and
over-limit durations and returns the remaining milliseconds on early wake.
The calling thread sleeps; the budget is not a wall-clock deadline.

## Build

From the [pinned workspace](../../../README.md#set-up-the-zephyr-test-workspace)
`ws/`:

```sh
PYENV_VERSION=zephyr west build -b qemu_cortex_m3 \
  -d ../build/zephyr-msleep ../samples/zephyr/msleep
```

## Application qualification checklist

Before enabling sleep, the application must establish all of the following:

- Pin the kernel revision, board, toolchain and configuration. Check tick
  rate, tickless mode, timeout width and scheduler settings. Verify that
  `k_msleep()` represents every duration from zero through the configured
  maximum as a finite, non-spinning wait, never a forever sentinel.
- Use a dedicated, application-owned thread with known priority, sufficient
  stack and no locks needed during sleep. Reject ISR, pre-kernel, listener,
  callback and shared workqueue calls. Kernel checks and thread identity
  alone cannot establish the calling path.
- Audit **every** exposed native and every possible sequence for effects on
  locks, callbacks, interrupts and scheduling. A `nonblocking` declaration
  alone does not guarantee sleep eligibility.
- Serialize push, run, pop, load and deinit for the entire invocation.
  Keep package bytes, the policy and its thread live and unchanged until
  deinit. Qualification and caller hooks must be pure and cannot call VM APIs.

Use `bvm_machine_sleeper_init(policy)` and `bvm_machine_sleeper_run()`.
These check the binding, policy and caller; do not bypass them with generic
VM calls. If initial admission returns `BVM_ERR_ADMISSION`, deinitialize
the empty machine before releasing the policy.
