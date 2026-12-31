# Per-type native registers vs union banks

Standalone host experiment. No release compiler, package, verifier or ISA
changes. Run from the repository root with Python 3.10+ and a C11 compiler:

```sh
python3 -B experimental/native_banks/test_banks.py
python3 -B experimental/native_banks/run.py
python3 -B experimental/native_banks/run.py --sanitize
```

The last command needs ASan and UBSan. Inspect `build/banks/<layout>/layout.h`,
`trait.lizp`, `measure.lizp` and `measure/resources.json` to see the generated
C banks, scalar bindings, lowered behavior and compiler resource report.

## What was tested

[workload.lizp](workload.lizp) is a **fixture dialect**, not valid `lizpc`
input. [run.py](run.py) uses the Lizp reader, allocates slots in lexical
`let` scopes and emits ordinary scalar Lizp for the real package compiler.
Only the listed three types, first-field constructors, reads and addition
are modeled. C declarations are generated from this fixture, not extracted
from headers. There is no general `defctype` parser here.

| Behavior | Live samples | Live calibrations | Live packets |
|---|---:|---:|---:|
| measure | 2 | 1 | 0 |
| tune | 1 | 2 | 0 |
| transmit | 1 | 0 | 1 |
| reuse | 1 | 1 | 0 |

The two peaks in `reuse` do not overlap. For each bank, count all its
objects simultaneously in scope, then take the maximum across the known
behaviors. The two replacement fixtures never contribute to the maximum.
No last-use optimization, escape, aliases or concurrent execution.

* **Shared**: three unions of all types. Each slot must fit a 1 KiB packet.
* **Grouped**: three unions of the two 4-byte types, one separate packet.
* **Individual**: inferred arrays of two samples, two calibrations, one packet.
* **Reserved**: same, except `(vm reserved :registers ((sample 3)))` fixes the count at
  three. An explicit count below the known requirement is a build error.

[bench.c](bench.c) runs verified packages, replacing them on one VM per layout.
Each legal type/slot pair gets two native operations with stable fixture IDs:
initialize a typed C object and read its first field. No addresses or object
indices are taken from the operand stack. A tag per physical slot is cleared
before each invocation and set after a typed store. Two deliberately invalid
programs test reads before init and after initializing a different type.
These are **native faults at execution**, not static lifetime proofs.

A missing slot is an unavailable native import (`BVM_PACKAGE_INTERFACE`).
The three-sample replacement runs on shared, grouped and reserved. Individual
rejects it even though a calibration slot is idle. Four samples are rejected
everywhere. After each rejection the previous behavior still runs correctly.
The script checks that individual and reserved produce byte-identical packages.
Changing the grouping changes lane numbering and the experimental interface
ID, so the union builds recompile the same source, not the same bytes.

## Observed on arm64 macOS, Apple Clang 21, `-Os`

| Layout | Objects (B) | Objects + tags + padding (B) | Native table (B) | Host `__text` (B) | ns/run median (range) |
|---|---:|---:|---:|---:|---:|
| Shared | 3072 | 3076 | 760 | 16748 | 69.2 (66.0–70.6) |
| Grouped | 1036 | 1040 | 600 | 16452 | 68.5 (67.6–71.0) |
| Individual | 1040 | 1048 | 440 | 16196 | 70.1 (67.2–71.2) |
| Reserved | 1044 | 1052 | 520 | 16328 | 69.2 (67.8–70.7) |

`sizeof` including the tags matches `__bss`; the native table is in
`__DATA_CONST`, not part of the register RAM. `size -m build/banks/*/bench`
reports Mach-O sections for the whole harness, not embedded flash. CPU time
uses `clock()` over 200,000 `measure` runs including tag reset, push, run,
pop and result check, excluding admission. Eleven unsanitized executions per
layout, rotating the order. Timing ranges overlap. No target flash, stack,
admission timing or real-time latency measurements.

**Recommendation:** infer one array per type, with explicit capacity for
future packages. Here grouping saves eight bytes of tagged storage over
individual, but requires four more authority records. A reserve of one
sample costs four extra bytes of tagged storage and two more records. These
binding costs come from specializing each operation per slot; they are not
intrinsic to the layouts. With several VMs sharing a trait, prefer a
machine-level override so capacity doesn't become part of the C type.
The [resolved-slot follow-up](slots/README.md) compares native adapters
against mapped `LOAD`/`STORE` with the same individual banks.
See the [native data plan](PLAN.md) for the next experiments and open decisions.
