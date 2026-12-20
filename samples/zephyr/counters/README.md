# Shared and separate counters

The caller adds one, then two, and repeats. Both builds verify the
embedded behaviors on first use.

| `BVM_SEPARATE_COUNTERS` | State | Console values |
|---|---|---|
| `OFF` (default) | Two entries in [one behavior](shared.lizp) share `total`. | `1, 3, 4, 6` |
| `ON` | [Add one](plus_one.lizp) and [add two](plus_two.lizp) each own a counter. | `1, 2, 2, 4` |

From the [Zephyr workspace](../../../README.md#set-up-the-zephyr-test-workspace)
`ws/`, set `separate` to `OFF` or `ON`:

```sh
separate=OFF
out=../build/counters-$separate
PYENV_VERSION=zephyr west build -b qemu_cortex_m3 -d "$out" \
  ../samples/zephyr/counters -- -DBVM_SEPARATE_COUNTERS="$separate"
PYENV_VERSION=zephyr west build -d "$out" -t run
```

Exit QEMU with `Ctrl+A`, then `X`.
