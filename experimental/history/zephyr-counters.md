# Shared and separate counters: original footprint measurements

Both variants call “add one, add two” twice. They differ in **who owns the counter**:

- **One behavior, two entries** ([`shared.lizp`](../../samples/zephyr/counters/shared.lizp)): both entries
  update the same `total`. C calls the default entry with `bvm_exec_inst()`
  and `add-two` with `bvm_exec_inst_entry()` and its generated selector.
  The console prints `1, 3, 4, 6`.
- **Two behaviors, one entry each** ([`plus_one.lizp`](../../samples/zephyr/counters/plus_one.lizp) and
  [`plus_two.lizp`](../../samples/zephyr/counters/plus_two.lizp)): each behavior keeps its own `total`.
  C calls `bvm_exec_inst()` on each instance. The console prints `1, 2, 2, 4`.

Both builds link the VM once and verify each behavior on target before its
first execution. Sharing an instance is appropriate when the operations
should share state, not merely as a way to reduce RAM.

## Build, run, and measure

Run from `ws/` in the [pinned Zephyr workspace](../../README.md#set-up-the-zephyr-test-workspace).
Quit each QEMU run with `Ctrl+A`, then `X`.

```sh
PYENV_VERSION=zephyr west build -b qemu_cortex_m3 \
  -d ../build/zephyr-counters-shared ../samples/zephyr/counters \
  -- -DBVM_SEPARATE_COUNTERS=OFF
PYENV_VERSION=zephyr west build -d ../build/zephyr-counters-shared -t ram_report
PYENV_VERSION=zephyr west build -d ../build/zephyr-counters-shared -t run

PYENV_VERSION=zephyr west build -b qemu_cortex_m3 \
  -d ../build/zephyr-counters-separate ../samples/zephyr/counters \
  -- -DBVM_SEPARATE_COUNTERS=ON
PYENV_VERSION=zephyr west build -d ../build/zephyr-counters-separate -t ram_report
PYENV_VERSION=zephyr west build -d ../build/zephyr-counters-separate -t run
```

### Measured static RAM (`qemu_cortex_m3`)

| Allocation | One behavior, two entries | Two behaviors, one entry each |
|---|---:|---:|
| Instance objects | 60 B | 120 B |
| Persistent counter cells | 4 B | 8 B |
| Operand stack | 8 B | 16 B |
| Native binding slots | 8 B | 16 B |
| Verifier scratch | 88 B | 176 B |
| **BVM static RAM** | **168 B** | **336 B** |
| Whole firmware static RAM | 6,456 B | 6,624 B |

The BVM rows sum the symbols under `OUTPUT_DIR/generated` in `ram_report`.
Each separate instance reserves its own buffers, including verifier scratch.
These are linked allocations, not a runtime measurement of the Zephyr
thread stack used during verification or execution.

The linker reported whole-firmware flash usage of 26,100 B (shared)
and 26,456 B (separate).
