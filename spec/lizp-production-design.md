# Lizp production design

**Checkpoint 0: design review, not implementation authorization.**
This document describes the intended integration, not a shipped header or
a promise that a particular feature will ship. [PROJECT.md](../PROJECT.md)
describes the current implementation. The [decision register](lizp-design-decisions.md)
governs individual choices; only approved rows are requirements. Follow the
[roadmap](lizp-production-roadmap.md) for dependencies and acceptance gates.

## Who owns what

| Layer | Responsibility |
|---|---|
| Application | Own native objects and effects, serialize access, decide when to invoke and how to respond to errors. |
| Lizp integration | Present the application API, select typed calls, provide statically accounted machine storage and enforce platform context policy. |
| Host compiler | Check declarations, permissions and resource bounds, compile behaviors and export the public contract. No target compiler or runtime macro expansion. |
| BVM | Execute synchronously, verify packages independently and enforce bounds and lifetimes. No heap, platform hooks, application types, scheduler or subscription registry. |

## Application boundary

For new integrations, application code names a machine, not a generated
function, internal entry or package format. The machine's trait determines
the signature even after a behavior replacement. `LZ_VM_RUN` selects a
typed call helper using metadata. It is not a generic C variadic ABI.
Evaluate every argument once, preserve C type checks and check the actual
result destination before executing. Do not assume a safe thread context
merely because the application does not pass a context enum.

Illustrative target call for the monitoring trait (LZ-API-001/002):

```c
#include <lizp.h>
#include "sensor.h"

lz_status process_sample(const struct sensor_sample *sample, uint32_t *count)
{
    return LZ_VM_RUN(monitor, sample, count);
}
```

The returned status determines whether the result was published. Neither
initialization nor loading executes a behavior. Keep the existing BVM
interface available to its direct users until a migration policy is agreed.
The general helper strategy and lifecycle call spelling are open. The
experimental macro that inserts a comma before `__VA_ARGS__` is not proof
of portable zero-argument dispatch.

## Readiness

LZ-LIFE-001 distinguishes a usable machine from an installed behavior.

| Observable state | `lz_vm_is_ready(vm)` | `lz_vm_has_behavior(vm)` |
|---|---|---|
| Not initialized or deinitialized | false | false |
| Initialized, no behavior installed | true | false |
| Initialized, behavior installed | true | true |

The fourth combination is invalid. These queries are observations, not
locks. They do not promise a later invocation will succeed. The invocation
must handle empty, busy and invalid-context cases itself. A failed safe
replacement does not change the previous state. An installed preload is
not a record of prior native effects: restoring it starts fresh behavior
state and does not roll back application memory.

**Open (LZ-LIFE-002):** the provisioning trial retained an initialized,
empty machine and an admission diagnostic after a rejected preload. The
shared-memory trial deinitialized it to keep the recovery guarantee.
Before implementing either rule, specify what the caller can query,
whether a later load or reinitialization is required, what can be restored
and what happens when provisioning itself fails. Do not infer the answer
from the names of the two predicates.

## Build and replacement boundary

Keep the firmware build distinct from the independent behavior build:

1. The firmware build defines the allowed interface and the machine's
   guaranteed capacities. A preload is an initial installation, not part
   of the machine's identity. Do not infer a permission from a C prototype.
2. The consumer compiles using only public contracts, source and supported
   tools. Private C names, offsets, firmware headers, SDKs and identity
   history are not independent compiler inputs.
3. The target resolves only authorized imports against its current layout.
   It verifies framing, types, effects, permissions, lifetime, fuel and
   capacity before activation. Compatibility does not authenticate a sender.
4. Borrowed package bytes remain live and immutable while retained. Safe
   rejection preserves active state. Destructive replacement is explicit
   and reports candidate failure separately from fresh recovery or an
   empty machine. No replacement operation invokes the behavior.

**Open (LZ-GEN, LZ-ID, LZ-NATIVE-003/004, LZ-PKG-002):** determine
the generated metadata and instantiation boundary, discovery tooling,
identity history, firmware-owned origins and version selection. Measure
sharing with multiple machines using the same trait and image. The
provisioning trial reduced flash from 24,176 to 20,464 bytes in its
six-machine Cortex-M3 fixture, with 2,824 bytes static RAM in both builds.
That comparison varied table sharing and translation units as well as
macros. It is not a forecast for the generalized implementation.

## Execution and resource boundary

Scalar arguments are values. Aggregate arguments are synchronous borrows;
aliases preserve the original permissions and expiry. No address or opaque
object handle travels through a scalar cell. Check object disjointness,
including the true caller result, before side effects. A fault unwinds
locals and publishes no result; earlier native effects are not undone.
Permanent state belongs to the installed behavior, not the trait.

Private backing must not be shared across machines. Count private metadata,
typed arrays, binding and location banks, scopes, scalar cells, alignment
and padding. Account separately for any shared verifier workspace, lock,
borrowed package storage and caller stack. No implicit global allocation.
Fuel counts instructions; it is not a time bound for native code.

**Open (LZ-MEM-001/002):** agree on defaults and the legacy path. For a
shared workspace, the experimental scalar arena uses the maximum of each
workload's stack plus data, not the sum of independent maxima. For example,
an 8-cell stack peak and a 50-cell data peak can require only 52 cells
together. A compact export must communicate the joint bound. Apply the
same reasoning to simultaneous scopes. Distinguish a budget ceiling from
an instruction to reserve the entire budget.

## Evidence and change control

The experimental index is `experimental/README.md` in Git. The draft
implementation snapshot `f24103a` is a comparison point, not an approved
substitute for the programming model. Reproduce comparable workloads and
report differences in inputs, compiler, target and measurement method.
Keep test-only helpers out of application acceptance examples.

For a change to any approved rule, use the register's approval process;
do not change this document first and then cite the edit as authorization.
An unresolved language, tool or lifecycle choice stays open even if an
experimental implementation exists.
