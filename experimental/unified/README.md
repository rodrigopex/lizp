# Unified scalar and borrowed-field slots

The [transfer behavior](transfer.lizp) runs unchanged when both the top-level
`id` and the nested `calibration.scale` move in C. The target resolves field
identities during admission. Each call binds new objects; neither addresses
nor C offsets are serialized. There are no native getter/setter imports.
This is a closed experiment, **not** a change to production `BVMP` v1/v2.

## Reproduce

From the repository root with Python 3.10+, `patch` and a C11 compiler with
ASan/UBSan:

```sh
python3 -B experimental/unified/test_places.py -v
python3 -B experimental/unified/experiment.py
```

For real header discovery and bare-metal M3/M4F QEMU use the
[discovery environment](../native_discovery/README.md) with pyelftools and
Zephyr SDK 1.x. The Python environment name is local; use your equivalent.

```sh
PYENV_VERSION=zephyr python3 -B experimental/unified/experiment.py --sdk ~/.local/zephyr-sdk-1.0.1
```

The runner prints a fresh `build/unified/…` directory. It contains the
application `lizp.lock`, `original/` and `revised/` builds, `consumer/`,
`negative.txt` and a test mailbox. From that directory:

```sh
cd consumer
python3 -I -S -B compile_places.py --manifest transfer.manifest transfer.lizp -o manual.bvm
cmp manual.bvm transfer.bvm
```

## What is integrated

1. The runner checks the [transfer trait](../integrated/trait.lizp) against
   the fixed C caller. The revised header adds a `uint32_t sequence` before
   `id` and enables humidity. SDK Clang AST and Arm GCC DWARF must agree on
   the selected sensor declarations and layout with `-fshort-enums`. The
   host-only run uses the existing discovery golden plus the same edits.
   Both builds compile independent C type witnesses for the exposed fields.
2. The [ledger](../lockfile/README.md) allocates scoped identities and
   preserves them on the second build. Discovery sees the entire struct;
   the exported S-expression grants only `id` and `calibration.scale`.
   The firmware uses the maintained macro provisioning layer. The C compiler
   supplies `offsetof` for the two allowed paths, never the package.
3. The [direct-slot trial](../typed/README.md) prepares a build-only copy
   of the core. [places.patch](places.patch) adds logical slot resolution
   and dispatch to that copy. The original `LOAD` and `STORE` opcodes serve
   both scalar data and object members. Only the logical `u32` increment
   needs a physical data cell; the two `u16` fields stay in caller storage.
4. All ELFs are linked before behavior compilation. An isolated Python
   process with an empty environment and the staged compiler, manifest and
   behavior source emits the three packages. The same bytes are replayed
   on both revisions. The length-prefixed test stream goes to stdin on host
   or QEMU's loader at `0x20300000` outside linker RAM. The 4 KiB mailbox,
   vector counts and expected failure classes are harness data, not a
   deployment protocol.

## Wire and execution rules

The `BVMU` trial uses revision 1, the typed scalar framing and fingerprint
domain `BVM-IFACE-u1` plus a zero byte. The single body has scalar projection
`u32 → u32`; the two borrowed positions are specified separately. Logical
slots replace the scalar initializer records with **seven-byte** records:

| Row | Bytes in order |
|---|---|
| 0 | Scalar type, source type ID, source rights, destination type ID, destination rights, 0, 0 |
| 1–4 | Computation type, argument position, member ID, nested type ID or 0, leaf ID or 0, storage type, rights |

Rights are read = 1, write = 2. Field rows are sorted and unique by
argument and path. The signature record fixes argument 0 as read-only and
argument 1 as read/write. `delta` (argument 2) is implicitly data slot 0.
The verifier checks every requested path, type, width and access against
the [firmware catalog](places.c) and every instruction against the requested
rights, including the reload required by `setf`. The fingerprint includes
the complete slot records following the native descriptors. It is a
compatibility check, not authentication.

The inactive view gets a bounded plan of `(argument, member index, rights)`
triples. Only successful admission switches plans. Invocation requires two
non-null, disjoint sample objects and a result pointer. The caller owns
alignment, lifetime, exclusive access and serialization. The VM clears
borrowed pointers after success or fault. Reads zero-extend to `u32`;
stores check `UINT16_MAX` before writing. A failed store does not undo
earlier successful side effects.

Both the direct and [nested](nested.lizp) transfers emit the same 16 bytes
of instructions. Only their field records and fingerprints differ:

```text
LOAD   1   ; source field
LOAD   0   ; increment
NATIVE 0   ; checked std u32.add
STORE  2   ; checked destination field
LOAD   2   ; setf result
HALT
```

## Observations

Host ASan/UBSan and both Arm targets passed on both layouts. All three
packages and both manifests were byte-identical across the builds.

| Member offset (bytes) | Host original → revised | M3 and M4F original → revised |
|---|---:|---:|
| `id` | 0 → 4 | 0 → 4 |
| `calibration.scale` | 18 → 26 | 12 → 20 |

`41 + 1` wrote 42 to the destination only. `65535 + 1` faulted without
modifying the output; `65535 + 0` succeeded on a different destination.
The nested alias updated only `calibration.scale`. After **each** of 20
rejections the prior nested package still ran with a new increment. Cases
include a forged mutable source, a conditional write through a const slot,
an undeclared reload, scalar writes, missing or malformed paths, duplicate
rows, incompatible widths, a stale fingerprint and invalid framing. The
final [inspect](inspect.lizp) replacement reads without writing.

| Behavior | Package / code bytes | Native imports | Stack / data cells | Scratch bytes | Fuel |
|---|---:|---:|---:|---:|---:|
| [Accessor control](../integrated/README.md), transfer | 113 / 16 | 3 | 2 / 1 | 70 | 6 |
| Unified transfer or nested transfer | 112 / 16 | 1 | 2 / 1 | 70 | 6 |
| Accessor control, inspect | 85 / 7 | 1 | 1 / 1 | 30 | 3 |
| Unified inspect | 83 / 4 | 0 | 1 / 1 | 19 | 2 |

The transfer saves two imports, not instructions: `STORE` needs a reload
where the control's setter returned a value. On Arm, each four-place plan
costs 12 bytes. The VM grows from 116 bytes in the scalar trial to 148
(two plans plus eight bytes of borrowed pointers). Fewer binding slots
alone do not offset that cost for this tiny machine.

SDK 1.0.1 Arm GCC 14.3.0 `-Os` test images: M3 17,664 B flash on both
layouts; M4F 17,712 / 17,728 B. Static RAM was 1,608 B on all four.
Flash sums `.init + .text + .rodata + .data`; RAM sums `.data + .bss`,
excluding linker stack and external mailbox. GCC reported M3 local frames
of 40 B for resolution, 8 B for a read and 12 B for a write. These are not
stack high-water or incremental cost measurements. The control has different
grants and a different harness; whole-image flash is not comparable. No
latency, physical board or Zephyr OS measurements.

This trial supports one fixed signature, one scalar slot, two approved
paths with byte-sized member/type IDs, and `u16` storage only. It is not a
general import parser or a production ABI. The host uses typed code analysis
and a restricted source compiler; the C target checks the complete serialized
plan. The default build grants no local objects or whole-object calls.

## Typed local construction and copying

```sh
python3 -B experimental/unified/experiment.py --locals --pooled
PYENV_VERSION=zephyr python3 -B experimental/unified/experiment.py --locals --pooled --sdk ~/.local/zephyr-sdk-1.0.1
```

`--locals` selects a reviewed fixture grant, not a developer-facing
register count. [copy.lizp](copy.lizp) copies `src.calibration`, adjusts
its scale and passes the local to `sensor.publish`. [make.lizp](make.lizp)
starts from a typed zero initializer instead. The synchronous C test
publisher copies the value into `dst.calibration` and returns its scale;
it does not retain a pointer or use Zbus. The source remains unchanged.
The offset is copied even though it is not exported for scalar access.
The whole-object grant therefore requires the exact reviewed `i16, u16`
value type, not just a matching scale field. The containing sample has a
union without an active-member contract and cannot be copied.

Before linking, the runner analyzes the two known sources for their peak
register count (one, not two). C supplies the layout of the typed array in
each instance. After linking, the isolated consumer recompiles all five
packages using only the exported manifest and source with the staged tools.
The borrowed-only packages remain byte-identical. The last two bytes of
row 0 now hold `(calibration type ID, initializer)` or `(0, 0)` for none.
Initializer 1 constructs and 2 copies from the fixed source subobject.
Object root 2 identifies the local, distinct from scalar data slot 0.
Only its scale path is allowed. No address enters the package or stack.

Only an unconditional outer `let` may construct. This makes initialization
before the first instruction valid on every path; nested aliases reuse that
register. The wrapper reinitializes the object on every invocation and
clears its binding on return or fault. `LOAD` and `STORE` use checked places;
a discarded assignment needs no reload. The single-VM publisher adapter
binds its implicit local via native `user`; admission rejects the import
without initialization even if no field is accessed. This is not a general
native object calling convention. A shared native table across multiple
instances would need invocation-specific context instead.

| Package | Bytes | Instructions / fuel | Stack cells | Scratch |
|---|---:|---:|---:|---:|
| Copy, adjust, publish | 113 | 6 | 2 | 70 B |
| Construct, set, publish | 97 | 4 | 1 | 41 B |

Both layouts passed sanitized host and M3/M4F QEMU runs. All 26 invalid
candidates left the active copy behavior usable. The six additional cases
cover absent and malformed initializers, wrong type, a second register,
an invalid local field and publishing without a local. Overflow faults
before publication. A later call uses the new source, not the old register.

| Pooled Arm build | Borrowed only | With local |
|---|---:|---:|
| VM object | 148 B | 156 B |
| Binding banks | 8 B | 16 B |
| Execution/admission pool | 136 B | 136 B |
| Total machine | 292 B | 308 B |
| Linked static RAM | 1,600 B | 1,616 B |
| M3 flash, original / revised | 17,792 / 17,792 B | 18,320 / 18,304 B |
| M4F flash, original / revised | 17,856 / 17,856 B | 18,368 / 18,368 B |

The register is four bytes, aligned to two; the VM also gains one pointer.
M3 GCC local frames were 48 B for resolution and 8 B each for read, write
and publish. Flash includes different test paths. Fuel counts bytecode,
not wrapper initialization or native work. No stack high-water or hardware
latency measurement. Multiple concurrent locals, conditional construction,
persistent registers and cross-machine shared-scratch/force integration
are outside this entry-only control.

## Lexical registers

Run either lowering of [scoped.lizp](scoped.lizp) from the project root:

```sh
python3 -B experimental/unified/test_places.py -v
python3 -B experimental/unified/experiment.py --scoped --pooled
python3 -B experimental/unified/experiment.py --direct-scopes --pooled
PYENV_VERSION=zephyr python3 -B experimental/unified/experiment.py --scoped --pooled --sdk ~/.local/zephyr-sdk-1.0.1
PYENV_VERSION=zephyr python3 -B experimental/unified/experiment.py --direct-scopes --pooled --sdk ~/.local/zephyr-sdk-1.0.1
```

The two modes share the compiler's lexical allocation and the C
[scope operations and verifier](scopes.c). `--scoped` uses three zero-argument,
zero-result native imports. `--direct-scopes` instead stages three one-byte
instructions (`ENTER_CAL`, `CLONE_CAL`, `LEAVE_CAL`) in the build tree only.
Their manifests and packages are experimental alternatives, not a production
ISA or interchangeable local encodings. The scoped mailbox is 8 KiB for
the extra test vectors, outside machine RAM.

* **Commit:** activation already initializes the complete instance with a C
  aggregate initializer. The harness fills every register with nonzero values
  before replacement and checks that all members are zero immediately after
  success, before running. A rejected load must preserve the previous bank.
* **Entry:** each executed owning `let` starts from `(struct calibration){0}`.
  A copy then assigns the reviewed source value. A `:scale` expression is
  evaluated in the enclosing environment and stored with checked narrowing
  into the newly reset object. A plain constructor leaves all members zero.
  Aliases retain their original permissions and never reset their referent.
* **Exit:** clear and release the most recent register. Faults skip bytecode
  exits, so the caller unwinds any remaining live locals before releasing
  borrowed references. This is typed member initialization, not secure erasure
  of padding, stack memory, package bytes or caller-owned objects.

The zero-delta path returns the source ID without touching seeded registers.
Otherwise the outer `let` copies `{-12, 7}`. The first inner `let` adds
its default scale (4); the second reuses that same physical register and
adds its fresh scale (0). Publication yields `{-12, 11}`, not `{-12, 15}`.
Three bindings need only two live registers (8 bytes). Faults from overflow
in the inner body and from an out-of-range initializer both clear the two
live objects without publishing.

The final two bytes of row 0 are `(calibration type ID, 0x80 | peak)` for
scoped locals, or zero for no locals. After scalar verification the target
reuses scratch to track live depth at each instruction. Only forward edges
exist; incoming depths must match. The stack is a prefix of one homogeneous
bank, not a general reference stack. Field roots 2 and 3 require the
corresponding live register. Publication takes the innermost live object.
The verifier checks the peak against the header and bank, and requires
depth zero at every halt. Eight additional malformed programs cover early
reads/writes, expired publication, exit underflow, unclosed scopes,
inconsistent joins, false peaks and excessive nesting. After each of 34
rejections the prior copy program still ran.

| Scoped workload / pooled Arm builds | Native operations | Dedicated instructions |
|---|---:|---:|
| Package / instruction bytes | 208 / 67 | 175 / 55 |
| Instructions / longest path fuel | 23 / 21 | 23 / 21 |
| Native imports | 6 | 3 |
| Required verifier scratch | 274 B | 250 B |
| VM / two binding banks / pool | 164 / 48 / 284 B | 164 / 24 / 284 B |
| Private machine total | 496 B | 472 B |
| Linked static RAM | 1,808 B | 1,784 B |
| M3 flash, original / revised | 19,328 / 19,328 B | 19,288 / 19,288 B |
| M4F flash, original / revised | 19,392 / 19,392 B | 19,352 / 19,352 B |

Both variants reserve the same 274-byte verifier ceiling, so the measured
24-byte RAM reduction comes from binding banks, not scratch. GCC M3 local
frames: 40 B for `verify_scopes`, 12 B for `scope_step` in both. These are
whole harnesses, not latency or stack high-water measurements. Both C layouts
passed host ASan/UBSan and M3/M4F QEMU. Mailboxes matched between host and
Arm within each lowering.

Keep native operations as the baseline: the smaller direct encoding is
specialized to one C type. A production design must cover multiple types
without adding three opcodes per type. This trial uses one binding per
`let`, at most two live calibrations, `if` with `zerop`, and one authorized
copy source. It does not implement persistent native registers or general
object arguments.

## Generic scope instructions and persistent state

Use `--plans` for the same calibration workload with generic instructions.
`--state` adds a second typed local (a fixture `struct alarm` with a `u16`
code), a persistent calibration and [state.lizp](state.lizp). These modes
stage [plans.patch](plans.patch) instead of `direct.patch`. Nothing changes
the release ISA, package format or installed compiler.

```sh
python3 -B experimental/unified/test_plans.py -v
python3 -B experimental/unified/experiment.py --plans --pooled
python3 -B experimental/unified/experiment.py --state --pooled
PYENV_VERSION=zephyr python3 -B experimental/unified/experiment.py --plans --pooled --sdk ~/.local/zephyr-sdk-1.0.1
PYENV_VERSION=zephyr python3 -B experimental/unified/experiment.py --state --pooled --sdk ~/.local/zephyr-sdk-1.0.1
```

**Encoding.** The staged assembler and target use a separate `BVMG` magic
so a `BVMU` decoder cannot misinterpret the reused opcode numbers. `ENTER`
is `08` followed by one unsigned byte selecting an immutable firmware plan.
`LEAVE` is `09` with no operand. The manifest and firmware agree on plan 0
(zero calibration), 1 (copy from the authorized source calibration), and
optionally 2 (zero alarm). Unknown indices fail admission. Defaults supplied
by expressions are checked stores after entry. No object addresses, offsets
or function pointers are serialized. The manifest catalog is fixed in this
trial; changing the meaning of an existing index is not compatible.

The local stack remains bounded at two. For mixed scopes the verification
pass tracks both live depth and the position of the one possible alarm.
Joins must agree on both, so equal depths with incompatible types fail.
An alarm field uses path `(0, 0, 1)` on a local root; calibration fields
keep their existing paths. The publisher requires a calibration on top.
The two types use separate C storage; clearing an alarm cannot clear an
outer calibration. The extra type needs no opcode or additional verification
scratch. This is not a general type system or a dynamic allocator.

**Persistent initialization.** A top-level `(defvar config (make-calibration
:scale 10))` sets bit `0x40` alongside `0x80` and the local peak in root
byte 6. Its final seven-byte record is `(u32, 4, scale field ID, low byte,
high byte, u16, rights)`. The field is distinct from the scalar argument
and local roots. The default is a checked constant in 0–65535, zero if
omitted. No borrowed source or invocation argument may initialize state.
Admission validates and fingerprints the descriptor. Only activation clears
the instance and applies its initial scale. Neither invocation nor `LEAVE`
reapplies it. Reinstalling even the same program starts fresh state.

In the mixed test, the initial scale 10 advanced to 14 and then 17 across
two calls using different borrowed samples. An overflowing store left 17
unchanged and unwound both locals. A missing state record and a late fuel
failure with a different valid default (65535) left the active state alone.
The next increment returned 18. Reinstalling reset to 10; loading `inspect`
cleared the entire persistent register. A fault does not roll back earlier
successful stores. This is RAM state, not durable storage.

### Matched pooled Arm comparison

| `scoped.lizp` | Native calls | Specialized | Generic plans |
|---|---:|---:|---:|
| Package / code bytes | 208 / 67 | 175 / 55 | 178 / 58 |
| Imports | 6 | 3 | 3 |
| Instructions / longest path fuel | 23 / 21 | 23 / 21 | 23 / 21 |
| Required verifier scratch | 274 B | 250 B | 256 B |
| VM + banks + pool | 496 B | 472 B | 472 B |
| Linked static RAM | 1,808 B | 1,784 B | 1,784 B |
| M3 / M4F flash | 19,328 / 19,392 B | 19,288 / 19,352 B | 19,336 / 19,400 B |

The generic encoding costs one extra byte per entry versus specialized
instructions. It keeps the same private RAM and avoids per-type opcodes.
All builds use the same 284-byte pool. The generic test harness includes
two extra negative cases; flash is not isolated interpreter cost.

The separate mixed build ran the same `scoped` bytes and added the 145-byte
state package (14 instructions, 154 B scratch). Arm machine storage was
488 B: 180 B VM, 24 B banks, 284 B pool. Linked RAM was 1,800 B; flash was
20,200 B on M3 and 20,280 B on M4F. M3 local frames for plan lookup, scope
step, scope verification and activation were 0 / 12 / 48 / 16 B; verification
was 40 B in the calibration-only build. Both layouts passed host sanitizers
and QEMU. The generic run rejected 36 vectors and the mixed run rejected
39 plus the two state-specific failures. No hardware latency or stack
high-water measurements. Prefer the generic pair for further experiments;
stable cross-version plan identities and a scalable type representation
remain open before production adoption.

## Indexed history places

`--arrays` adds the discovered `uint16_t history[8]` to the generic-plan
transfer fixture. The three modes compile the same [read](read.lizp),
[write](write.lizp) and [adjust](history.lizp) sources. As in the
[earlier array trial](../native_banks/arrays/README.md), `setf` evaluates
the index once before the value and returns the stored value. Unlike that
trial, the two non-native modes use verified field rows, not native import
ordinals. This is still a build-tree experiment, not production syntax.

```sh
python3 -B experimental/unified/test_arrays.py -v
for mode in native indexed places; do
  python3 -B experimental/unified/experiment.py --arrays "$mode" --pooled
  PYENV_VERSION=zephyr python3 -B experimental/unified/experiment.py \
    --arrays "$mode" --pooled --sdk ~/.local/zephyr-sdk-1.0.1
done
```

* `native`: three trusted adapters cover source read, destination read and
  destination write. No source writer is granted. Each used adapter takes
  a binding in both banks. Failed access reports `BVM_ERR_NATIVE_FAULT`.
* `indexed`: staged `ALOAD` and `ASTORE` require a verified history row;
  scalar operations cannot address that row. This makes 12 trial opcodes.
* `places`: use the existing 10 trial opcodes. The resolved member selects
  the stack effect of `LOAD` and `STORE`. Both non-native modes report
  `BVM_ERR_DATA` on failed access. [arrays.patch](arrays.patch) updates
  the build-tree interpreter, scalar verifier and host resource analyzer.

The field row is `(u32, origin, history ID, 8, 0, u16, rights)`, not one
row per element. Discovery, the exported manifest and a C type witness
must agree on shape. The target checks the descriptor against its catalog
and grants before accepting code. A history row is valid only for a sample
argument. No index, C offset or address is retained in a place plan.

| Operation | Before → after (top at right) |
|---|---|
| Scalar load | `[] → [value]` |
| Scalar store | `[value] → []` |
| History load | `[index] → [value]` |
| History store | `[index, value] → [value]` |

The host and target check `u32` index and value types. In the `places`
build the instruction alone no longer determines the stack effect; analysis
needs the package's verified slot map. The common [accessor](places.c)
checks the index before subscripting and the value before narrowing.
It checks a store when the instruction executes, after evaluating the
right-hand side. An unsuccessful store does not undo earlier side effects.

The monitored update uses `probe.index` (test instrumentation only) to
count evaluation of the destination index. Four calls produced four probes:
one successful update, one narrowing failure, one out-of-range read and one
success on a different destination. The independent write fixture checks
out-of-range stores without a preceding array read. Tests cover all valid
read indices, 8 and `UINT32_MAX`, values 65535 and 65536, unchanged
neighboring elements and unchanged results on faults. On Arm the array
moved from byte 14 to 22, and on host from 20 to 28. The same packages
ran on both layouts. Each mode's mailbox matched between host fixed,
host pooled and Arm pooled builds.

### Measurements

| Pooled Arm comparison | Native | Indexed | Places |
|---|---:|---:|---:|
| Read package | 88 B | 86 B | 86 B |
| Write package | 99 B | 96 B | 96 B |
| Monitored update package | 139 B | 134 B | 134 B |
| Update imports, including probe and add | 4 | 2 | 2 |
| Private machine (164 B VM + banks + 284 B pool) | 480 B | 472 B | 472 B |
| Linked static RAM | 1,792 B | 1,784 B | 1,784 B |
| M3 flash, original / revised | 20,432 / 20,400 B | 20,576 / 20,544 B | 20,416 / 20,384 B |
| M4F flash, original / revised | 20,496 / 20,464 B | 20,640 / 20,608 B | 20,480 / 20,448 B |
| GCC M3 `bvm_run` local frame | 64 B | 64 B | 72 B |
| Rejected candidates, including the 36 generic controls | 42 | 49 | 47 |

The three modes use identical resource counts for the update: 22 code
bytes, eight instructions, eight fuel, three stack cells and 103 B verifier
scratch. Read and write require 30 and 46 B scratch respectively. The two
non-native builds still reserve three bindings per bank for the other
known programs. The M3 accessor frame was 16 B in each build. Whole
harness images differ in tests and adapter tables; the figures do not
isolate dispatch cost. No board latency or stack high-water measurement.

Prefer `places` for further trials: dedicated instructions saved no package
bytes, fuel or static RAM. Keep the stack-frame difference visible and
measure the cost on scalar-heavy workloads before adopting this in production.
This fixture covers one fixed one-dimensional array of unsigned 16-bit
elements, not dynamic slices, retained element aliases or arrays of records.

## Borrowed channel elements

`--records` extends the descriptor-based history trial with a fixed array
of eight native channel records on each sample. It stages [records.patch](records.patch)
after the generic and array patches. No production opcode was changed.

```sh
python3 -B experimental/unified/test_arrays.py -v
python3 -B experimental/unified/experiment.py --records
python3 -B experimental/unified/experiment.py --records --pooled
PYENV_VERSION=zephyr python3 -B experimental/unified/experiment.py --records --pooled --sdk ~/.local/zephyr-sdk-1.0.1
```

The build stages the channel declaration in the experiment's `sensor.h`.
SDK Clang and DWARF discovery must agree; the host uses the corresponding
golden. The ledger assigns IDs to `channels`, its record type, and its
exported members. The manifest fixes the extent and grants: `duty` is
writable only on the destination, `limit` and `enabled` are read-only.
The two integer members are `u16` widened to `u32`; `enabled` remains
`bool` through stack verification. A changed element stride is compatible;
a changed logical type, extent or grant is not.

[channel.lizp](channel.lizp) selects one destination channel, uses
`with-slots` to bind its members (including a renamed limit), clamps the
duty and calls a synchronous, non-retaining `channel.apply` stand-in only
when enabled. `probe.index` counts evaluations. [pair.lizp](pair.lizp)
keeps a read-only source channel and a writable destination channel live
at different indices. [guard.lizp](guard.lizp) never dereferences its
alias: an invalid index must still fail before its body calls the probe.

**Selection is not construction.** `ENTER 3` (source) and `ENTER 4`
(destination) each consume a single `u32` index. The compiler and target
both check this stack effect. `ENTER` checks the complete index against the
extent before narrowing and saves only `(plan, index)` in the invocation.
`LOAD`/`STORE` use a `(lane, channels, channel type, field)` path. The C
adapter derives the element address from the current caller on demand.
`LEAVE` and fault cleanup discard the selection, never the selected object.
The ordinary owning plans still zero their own registers. No object address
enters the operand stack, package or verified field map.

The [record verifier](records.c) reuses the existing two scratch bytes per
code byte after scalar verification. Each byte records the `ENTER` operand
position for one live scope, zero for an empty lane. At joins both positions
must agree. Even two separate `ENTER` sites with identical permissions
cannot silently merge. Stores require a live writable origin and `duty`;
the native call requires the innermost live destination selection. A
calibration cannot be used as a channel or vice versa. This representation
is limited to two live scopes and code slices of at most 255 bytes. A
production design needs wider positions or a different representation for
larger programs. This is a separate configuration from `--state`.

### Results

| Behavior | Package | Instructions / fuel | Stack cells | Scratch |
|---|---:|---:|---:|---:|
| Guard | 94 B | 6 / 6 | 1 | 57 B |
| Configure | 164 B | 14 / 13 | 2 | 160 B |
| Pair | 143 B | 13 / 13 | 2 | 142 B |

An enabled destination received `min(41, 30) = 30`. A disabled destination
kept duty 19 and skipped the native call. Rebinding to another destination
returned 41. The two-selection test added source element 3 to destination
element 7 (`19 → 24`), then faulted on overflow and an invalid inner index
without losing that value; a subsequent call returned 29. All 58 invalid
candidates were rejected, including premature or expired access, wrong
types and permissions, invalid index operands and incompatible joins.
The original package still ran after each rejection.

| Layout | Host original → revised | Arm original → revised |
|---|---:|---:|
| `channels` offset | 36 → 44 B | 30 → 40 B |
| Element stride | 6 → 12 B | 6 → 12 B |
| `duty` offset within element | 0 → 4 B | 0 → 4 B |

The host fixed, host pooled and Arm pooled mailbox streams matched byte
for byte. Both Arm targets used 168 B for the VM (four more than the
history trial), 24 B for binding banks and 284 B for the private pool:
476 B total. The four selection bytes fit existing padding on the host.
Linked static RAM was 1,792 B. M3 flash was 22,096 / 22,080 B and M4F
flash 22,160 / 22,144 B, including the expanded harness. M3 GCC local
frames were 72 B for `bvm_run`, 56 B for scope verification, 8 B for
binding, 16 B each for reading/writing and 8 B for the native adapter.
These are not stack high-water or hardware latency measurements.

## Scoped ASCII text

`--text` uses the same ten trial instructions as `--plans`. It adds a
verified text section, a bounded `ENTER 5` plan and typed native adapters.
It does not change production `lizpc` or BVM.

```sh
python3 -B experimental/unified/test_text.py -v
python3 -B experimental/unified/experiment.py --text
python3 -B experimental/unified/experiment.py --text --pooled
PYENV_VERSION=zephyr python3 -B experimental/unified/experiment.py --text --pooled --sdk ~/.local/zephyr-sdk-1.0.1
```

[report.lizp](report.lizp) formats the source ID (`u16` widened to `u32`)
and signed `i32` temperature. [fit.lizp](fit.lizp) uses the scalar input
instead of the ID and requests eight bytes including NUL. [notice.lizp](notice.lizp)
displays an immutable literal directly from the active package. `%` and
`~a` in a display literal are data, not directives. A literal constructs
no writable object. The fixture retains the transfer signature and uses a
synchronous test display, not a hardware driver.

The [compiler](text_plan.py) accepts a literal format with exactly two
values, unsigned then signed, using `~a` or matching `%u` and `%d`.
`~~` and `%%` escape literal characters. No runtime format parser,
variadic C call, heap, byte-array conversion or pointer on the operand
stack. The formatter shares [bounded digit conversion](../strings/digits.h)
with the [earlier string trial](../strings/README.md). Formatting and
token processing are native work, not individual fuel charges.

### Wire and lifetime rules

`BVMF` is distinct from `BVMG`. [text.patch](text.patch) adds a length
byte and that many bytes between place rows and native imports. Zero
length means no text. The fingerprint covers the complete section, length
included; this checks compatibility, not authenticity. A nonempty section
starts with one-byte capacity and token count followed by up to 16 tokens.
Tag 0 carries a one-byte length, up to 127 ASCII bytes and a required NUL.
Tags 1 and 2 select unsigned and signed arguments. Capacity zero permits
exactly one immutable literal. Otherwise capacity is 1–64 bytes including
NUL. Firmware checks extents, minimum output, exact consumption, types,
token order and termination. Reject embedded NUL and high-bit bytes;
there is no multibyte decoder or character counting on the target.

`ENTER` clears the register. The [target verifier](text.c) checks that
format executes in an empty live scope, display follows a format attempt,
branches agree on readiness, and no buffer remains live at `HALT`. The
display adapter checks actual completion. Overflow returns false **and
empties the buffer**, rather than preserving the earlier trial's prefix.
This avoids exposing partial or stale output. `LEAVE` and fault
unwinding clear the register. Literals and plans stay in borrowed immutable
package storage until successful replacement or teardown.

### Results

| Behavior | Package | Instructions / fuel | Peak stack cells | Scratch |
|---|---:|---:|---:|---:|
| Report | 157 B | 10 / 9 | 2 | 118 B |
| Eight-byte fit | 134 B | 10 / 9 | 2 | 118 B |
| Literal notice | 107 B | 2 / 2 | 1 | 19 B |

Both layouts displayed `Sensor 65535: -2147483648 C`. The eight-byte
case accepted `123:-12` plus NUL. `1234:-12` and `UINT32_MAX` returned
zero without a display call. An unguarded call faulted on overflow and
a later call succeeded. Empty literal display succeeded. After each of
55 rejected packages, including a stale fingerprint and a late fuel failure
with different text, the prior report still ran. Host fixed and pooled
builds and Arm pooled builds used identical mailboxes.

On Arm the pooled machine used 536 B: 228 B VM, 24 B binding banks and
284 B pool, versus 472 B for `--plans`. The register is 64 data bytes
plus three bytes of state; existing padding absorbs three bytes. Smaller
requested capacities use this same register. Linked static RAM was 1,984 B
including the mock display capture. Whole-image flash was 21,632 / 21,648 B
on M3 and 21,712 / 21,712 B on M4F, original and revised respectively.
M3 GCC local frames: 28 B section validation, 40 B readiness verification,
72 B formatting, 8 B per display adapter and 64 B `bvm_run`. No measured
stack high-water or hardware latency.

The [monitor baseline](../monitor/README.md) combines a scoped buffer with a
live calibration copy and a persistent counter. This is one format site or
one literal per image. Multiple simultaneous
buffers, arbitrary signatures, float formatting, writable borrowed strings
and composition with the separate record/state configurations remain open.
