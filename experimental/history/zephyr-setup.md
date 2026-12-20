# Archived setup and admission test configuration

This Ztest application reuses the [host conformance fixture](../../tests/fixtures/native_setup/):
the Lizp source, sampling component and runtime invocation helper.
CMake runs `lizpc` in standalone package mode on the Lizp
source, including its native declarations, and embeds the resulting package
initializer. There is no JSON manifest or external loading path. Firmware C
provisions authority from the generated descriptors and supplies its own
grant IDs, VM storage and verifier scratch.

The test verifies and runs the default setup plus `low-power` and `normal`,
checks the actual sampling fields, and distinguishes an ordinary `i32`
application error (`-ERANGE` from an independently embedded test behavior)
from a VM native fault. The application-error case retains the applied
period and skips start. The test also checks result invalidation
after a real invocation fault, preservation after a null-output preflight,
and rejection of an incompatible interface, a one-cell-short stack, and
a missing grant. Rejection leaves native calls and component state unchanged.
No Zbus, scheduler integration, external loader, or rollback is involved.

With the pinned workspace created at `BVM_ROOT/ws` and its Python requirements
already available, run from `BVM_ROOT/ws`:

```sh
PYENV_VERSION=zephyr west build -b qemu_cortex_m3 -d ../build/phase4-zephyr -p always ../tests/zephyr/setup
PYENV_VERSION=zephyr west twister -T ../tests/zephyr/setup -p qemu_cortex_m3 --inline-logs -O ../build/twister-phase4
```

If Twister reports `AF_UNIX path too long`, use a short writable `TMPDIR`
or the fallback below. The app provisions package capacity as
the exact embedded package length (228 bytes), stack 2 `uint32_t` cells, data 2 cells,
four binding slots, and 262 verifier scratch bytes. These are generated portable
package requirements, not total target RAM. Zephyr static RAM additionally
includes authority/view/instance objects, native state, test/runtime globals
and RTOS stacks; flash includes the embedded package and code. QEMU is execution
evidence, not hardware timing or a stack high-water measurement.

If Twister cannot create its temporary Unix socket because of a host path
length limit, run the built ELF directly with the Zephyr SDK QEMU executable
recorded in `../build/phase4-zephyr/CMakeCache.txt`:

```sh
qemu=$(sed -n 's/^QEMU:FILEPATH=//p' ../build/phase4-zephyr/CMakeCache.txt)
python3 ../tests/zephyr/setup/run_qemu.py \
  --qemu "$qemu" \
  --elf ../build/phase4-zephyr/zephyr/zephyr.elf
```

The runner uses the `qemu_cortex_m3` machine arguments, waits at most
30 seconds for both `BVM_PHASE4_ZTEST_SUCCESS` and Ztest's success summary,
rejects Ztest failure markers, and stops QEMU after the verdict. The BVM
marker is printed only after all assertions in the single test case pass.
