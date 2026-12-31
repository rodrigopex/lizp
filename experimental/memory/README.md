# One RAM budget, two ways to size it

Omitting `:memory` asks the build to infer storage; `:memory N` gives the
machine a hard private RAM ceiling in bytes. Both use the same target-side
checks. The third comparison shares a single transition workspace across
all machines and offers safe and explicit force replacement.
This is an experiment, not new production `lizpc` syntax.

```lisp
;; Only this behavior can ever run. Infer RAM and fuel.
(vm permanent :implements arithmetic :preload accumulate :sealed t)

;; Fit all known fuel-compatible behaviors, including replacement peaks.
(vm automatic :implements arithmetic :preload accumulate :fuel 64)

;; Reserve additional space for packages not known at build time.
(vm manual :implements arithmetic :preload accumulate :memory 512 :fuel 64)
(vm waiting :implements arithmetic :memory 512 :fuel 64)
```

In the trial, "known" means the compatible packages in
[behaviors.lizp](behaviors.lizp). With no known package, automatic sizing
fails and requires an explicit budget. A sealed machine needs a preload.
Replaceable machines have an independent fuel ceiling. A manual budget
must fit the initial image, not every future behavior. A target C static
assertion rejects a too-small declaration; the build never rounds it up.

## Reproduce

From the repository root with Python 3.10+, `patch` and a C11 compiler with
ASan/UBSan. The Arm comparison uses Zephyr SDK 1.0.1, Arm GCC 14.3.0,
`-Os`, picolibc and bare-metal Cortex-M3 QEMU, not Zephyr OS.

```sh
python3 -B experimental/memory/test_plan.py -v
python3 -B experimental/memory/run.py
python3 -B experimental/memory/run.py --sdk ~/.local/zephyr-sdk-1.0.1
```

Inspect `build/memory/{host,arm}/plan.json` for compiler requirements and
the transition matrix (word counts), `properties.h` for generated inputs,
`measurements.txt` for C sizes in bytes, and `fixed/`, `pooled/` and `shared/`
for the executables and build-only copies of the core. The comparison uses
immutable v1 packages. It does not change the package ABI. The shared host
test also requires POSIX threads.

## Allocation and replacement

[plan.py](plan.py) reads compiler resource reports, not estimates from
source length. [storage.h](storage.h) adds the real target `sizeof` of the
VM and two typed binding banks, including padding. A replaceable machine
reserves one pointer per granted operation per bank. The sealed control
uses the imported count, retaining two banks for the existing loader.
The remaining budget is a statically declared `uint32_t` array. This
avoids constructing pointers or arbitrary C objects inside a byte buffer.
The fixed control partitions the array into maximum stack, maximum data
and scratch, assigning surplus to scratch. The pooled variant uses:

```text
Execution:   [ operand stack → | unused space | active data ]
Replacement: [ keep cell 0 | verifier scratch | active data ]
First load:  [          whole array available for scratch    ]
```

The machine is idle throughout admission. Preserve the entire old data
suffix (including private slots) and the first stack cell for a possible
staged input or unread result. The verifier writes only the remaining
scratch bytes, the inactive view and its binding bank. The normal verifier
checks the candidate and its actual code; the wire slot count is only a
bounded hint for planning. Logical bounds must still fit the physical pool.
Only after verification succeeds may activation initialize new data and
discard the old state. No save/restore copy or heap is needed.

The internal scratch loan is specific to [arena.patch](arena.patch) and
[arena.h](arena.h). Do **not** overlap storage passed to the production
verification API. This prototype requires `uint8_t` to be `unsigned char`
for byte access and relies on the verifier not touching future execution
storage before commit.

For a package with `S` stack cells, `D` data cells and `V` scratch bytes,
the pooled workspace in four-byte words is:

```text
first load:       max(S + D, ceil(V / 4))
old → candidate:  max(S + D, D_old + 1 + ceil(V / 4))
```

The automatic replaceable size covers the maximum over **all ordered
pairs**, including reload. The fixed control uses `max(S) + max(D) +
ceil(max(V)/4)`. Neither formula includes the separately counted VM and
binding banks. Shared immutable descriptors and package storage, caller
stack, borrowed C objects and firmware code are not per-machine RAM.
This fixture uses an independent 1,024-byte package framing limit.

## Shared workspace and replacement policy

In `shared`, [plan.py](plan.py) reserves the maximum known verifier scratch
requirement **once**, not the sum. The four VMs share 166 bytes plus one
byte for the C11 atomic flag on the tested targets. This is separate from
each machine's `:memory`. The two automatic machines need only the maximum
of `stack + data` over their eligible behaviors, plus private metadata and
binding banks. No execution stack, active data or binding bank is shared.

The [transition API](transition.h) takes a nonblocking loan for initialization,
replacement and recovery. Contention returns `BVM_ERR_BUSY` without changing
the VM. Execution does not take this lock. As before, the caller must
serialize operations on **the same** VM; safe does not mean simultaneous
execution and admission on one instance. The host test holds the loan in
one thread while a second thread tries transitions and runs another machine.
The bare-metal test simulates a held loan. The fixture instantiates the
workspace once in one translation unit. Do not bypass its wrappers.

```c
struct lz_transition update = LZ_VM_LOAD(manual, &candidate);
/* Only when loss of old state is explicitly acceptable: */
struct lz_transition forced = LZ_VM_FORCE_LOAD(manual, &candidate);
/* Independently request the immutable firmware preload: */
struct lz_transition restore = LZ_VM_RESTORE(manual);
```

These are alternative operations, not an automatic retry sequence. The
result contains the candidate's `load.status` and `load.admission` as well
as an `outcome`. Inspect both: recovery does not make a failed update succeed.

| Outcome | What the caller can rely on |
|---|---|
| `LZ_UNCHANGED` | Rejected or busy before eviction; prior image, state and pending I/O survive. |
| `LZ_INSTALLED` | Accepted without eviction first, including a force request that fit safely. |
| `LZ_FORCED` | Old installation discarded to free space, new package fully verified and installed. |
| `LZ_RECOVERED` | Late failure after eviction; firmware preload reverified and installed with fresh state. |
| `LZ_EMPTY` | Late failure after eviction without a usable preload; must install before running. |

Safe admission uses the larger of shared scratch and the VM's idle gap.
They are separate spans and are **not** added together. Failure never
triggers eviction automatically. Force tries safe admission first. Only a
scratch shortage *after* framing, interface, capacity and instruction
decoding checks can trigger eviction. Recount instructions and check the
full private span before discarding the old installation. If even that is
too small, preserve the old installation. Otherwise deinitialize and retry
the complete verifier, holding the loan through any recovery. No policy
bypasses sealed, type, capability, fuel or bounds checks. No behavior runs
as part of the operation.

**Preload guarantee.** Successful initialization requires that the immutable
firmware preload fit private execution storage and shared scratch alone.
The test rejects an 81-byte reserve for an 82-byte preload, even though
the manual VM's empty private arena could admit it. These independent
capacities and fixed grants cannot shrink when the VM accepts a new package.
Reject other images overlapping the preload to avoid blocking its return.
After replacement the preload can therefore be restored safely once the
machine and workspace are available. Restoring resets state, not hardware
side effects. The original bytes, configuration and grants must remain
valid. No durable rollback, authenticity or power-loss recovery is implied.

### Reproduced on the host and M3

For the 512-byte `manual` VM, `large` occupies 54 data cells. The M3 private
workspace has 380 bytes, leaving 160 after protecting the state and I/O.
The host leaves 52. `compute` needs 166 bytes and fails in the private-pool
control but now fits the shared workspace exactly.

The held-out `deep` needs 210 bytes. Safe replacement fails while `large`
is active; its accumulator still advances from 7 to 11. Force frees the
private workspace, verifies `deep` and runs it on explicit invocation
(`2 → 12`). The 706-byte `huge` cannot fit even after eviction, so force
leaves the original state intact. With a false fuel claim on `deep`, only
the full verifier can detect the lie. After forced eviction the preloaded
machine recovers `accumulate` from zero; `waiting` has no preload and stays
empty until the next valid installation. See [shared.c](shared.c).

## Measurements

| Private machine RAM | Host fixed → pooled → shared | M3 fixed → pooled → shared |
|---|---:|---:|
| Automatic, replaceable | 464 → 448 → 288 B | 356 → 340 → 176 B |
| Automatic, sealed | 328 → 312 → 240 B | 224 → 208 → 140 B |
| Manual with preload | 512 → 512 → 512 B | 512 → 512 → 512 B |
| Manual, initially empty | 512 → 512 → 512 B | 512 → 512 → 512 B |
| Total including the shared area once | 1,816 → 1,784 → 1,719 B | 1,604 → 1,572 → 1,507 B |

The pooled automatic M3 machine uses 116 B for the VM, 16 B for two
binding banks and 208 B for workspace. Its 52-word peak occurs when
replacing `stateful` (nine data cells) with `compute` (166 scratch bytes).
All nine known transitions ran. A false fuel claim reached late verification
with different native bindings; rejection preserved a staged input, unread
result, accumulator state and the active multiplication binding. An excessive
data request was rejected too.

**Fitting individually does not imply that a replacement fits.** A held-out
package with 24 data cells ran on both pooled replaceable machines. The
fixed slice for data held only nine cells. Going from that package to
`compute` needs 67 words (268 B), not 52. The automatic VM rejected it,
continued returning correct accumulated results and could load the smaller
preload. The 512-byte VM took the transition directly. This private-pool
control does not guarantee a return from every future state. The shared
variant provides that guarantee but reserves less private RAM: its 44-byte
automatic workspace cannot itself execute the 24-cell package.

The four-machine M3 harness used 2,912 / 2,880 / 2,816 B static RAM
(`.data + .bss`) including linker alignment. Whole-image flash was
18,528 / 19,272 / 21,160 B. The harnesses include different test packages
and checks, so this is not an isolated cost for the planner or force API.
GCC local frames for `admit` were 144 / 160 / 160 B, `verify_package`
320 B throughout and `transition` 48 B in the shared build. No stack
high-water, hardware latency or power measurements.

## Borrowed fields

Run the [unified experiment](../unified/README.md) normally and with
`--pooled` to compare the same manifests and workloads. The SDK case also
requires the discovery Python environment with pyelftools:

```sh
python3 -B experimental/unified/experiment.py --pooled
PYENV_VERSION=zephyr python3 -B experimental/unified/experiment.py --sdk ~/.local/zephyr-sdk-1.0.1
PYENV_VERSION=zephyr python3 -B experimental/unified/experiment.py --pooled --sdk ~/.local/zephyr-sdk-1.0.1
```

Here the build derives the pool from the existing manifest ceilings. Only
one physical data cell backs `delta`; the logical fields are not additional
cells. Both place plans and the borrow context are included in the 148-byte
Arm VM. With two binding pointers (8 B), the declared workspace fell from
140 to 136 B, for 296 vs 292 B of machine storage before linker placement.
All 20 invalid candidates were rejected on both layouts on host, M3 and M4F.
The active nested-field plan continued working after each rejection. The
fixed four-place plan limit is still internal to that fixture. No dynamically
partitioned typed native register bank or general-purpose allocator is claimed.
