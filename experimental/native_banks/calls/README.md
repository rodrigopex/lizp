# Native objects as arguments, without pointers in bytecode

This isolated host experiment calls one C function with two typed object
arguments and a scalar. It uses the unmodified eight-opcode BVM, package
verifier and scalar Lizp compiler. The [source](workload.lizp) is a small
experimental dialect, **not** new production syntax.

```sh
python3 -B experimental/native_banks/calls/test_calls.py
python3 -B experimental/native_banks/calls/compare.py
python3 -B experimental/native_banks/calls/compare.py --sanitize
```

Use `--stack-usage` on compilers supporting `-fstack-usage` to also produce
`bench.su` for each configuration. Inspect `build/calls/records-16-4/pair.lizp`
and `alias.lizp` for the actual scalar code, or `build/calls-san/` for ASan/UBSan.

## What happens at a call

```lisp
(let ((chosen (aref samples (probe.index input))))
  (sensor.calibrate chosen factory-calibration 1)
  (sensor.calibrate chosen factory-calibration 2))
```

The host [lowering pass](lower.py) tracks the type, source, access rights and
index of an object place. It reuses the [array experiment](../arrays/places.py)
for index expressions and constant bounds checks. No Python place or general
object handle exists on the target. The alias above becomes:

```lisp
(let ((selected-0 (reg.check (probe.index input))))
  (call.vector selected-0 1)
  (call.vector selected-0 2))
```

`selected-0` costs one private 32-bit cell beyond the input spill. The C
adapter checks the index again on every call, independently of the frontend,
then invokes `sensor_calibrate(&samples[index], &factory, offset)`. Repeated
calls share the same import. The `select` behavior passes an index directly
without the extra cell. The fixed C array and factory object belong to the
application. No binding is created per array element.

The other authorized pairing is a writable sample register with the machine's
one calibration register, passed as `const`. `pair` calls the same C function
on two different registers. `mixed` exercises both pairings in one behavior.
Experiment-only constructors initialize the one-field objects at execution.
The register readiness flags are reset before every serialized invocation.
No pointer is retained by the native operation. The fixture returns `1` when
the last C status is zero, `0` otherwise; earlier statuses are discarded.
Negative C statuses are ordinary `i32` results, distinct from a wrapper fault.

## What varies

| Mode | Register selection | Cost that scales |
|---|---|---|
| `specialized` | One C wrapper for each authorized register, fixed at compile time | Wrapper code and native authority rows |
| `records` | One wrapper, one immutable `(bank, slot)` context per authorized register | Contexts and native authority rows |
| `indexed` | One bank grant, pass a checked scalar index before the offset | More bytecode and verifier scratch per call |

The first two modes use identical packages. The stock verifier resolves
imports against prebuilt firmware descriptors, **not** a new object-aware
admission format. The third mode grants access to the entire sample bank,
so is appropriate only when that is intended. Array selection is checked
and identical in all three modes. The C harness models one machine, not
multiple VMs sharing a mutable bank. IDs and pairings are fixture-specific;
there is no general C header importer or support for arbitrary combinations.

`same` and `distinct` initialize the same registers and make 16 calls. With
16 slots, `same` always selects sample 0 while `distinct` selects all 16.
The fixed modes need 4 vs 19 imports (545 vs 680 package bytes); the indexed
mode uses 4 in both (642 bytes). Metadata grows with distinct grants, not
each repeated occurrence. The code for the calls still occupies package space.

## Measurements

Apple Clang 21, arm64 macOS, `-Os`, 16 sample registers and 4 array elements.
Bytes below are measured `sizeof` values, except `__text` from the whole
host harness (`size -m build/calls/*/bench`). The two binding banks and
verifier scratch are provisioned for the most demanding measured behavior.

| Resource (bytes) | Specialized | Records | Indexed |
|---|---:|---:|---:|
| Host `__text` | 18,756 | 17,508 | 17,612 |
| Immutable authority | 880 | 880 | 280 |
| Additional immutable contexts | 0 | 256 | 0 |
| Register storage including readiness | 88 | 88 | 88 |
| Native binding banks | 304 | 304 | 96 |
| VM operand + data cells | 16 | 16 | 16 |
| Verifier scratch | 1,510 | 1,510 | 1,798 |
| Sum of last four working buffers | 1,918 | 1,918 | 1,998 |

Indexed saves 208 binding bytes but adds 288 scratch bytes here. This is
not total VM RAM: it excludes the VM/config, actual firmware array, test
probes, alignment between buffers and other C frames. With 2 registers,
the equivalent totals are 966, 966 and 1,254 bytes. Moving from 4 to 256
array elements increases only the array itself from 16 to 1,024 bytes in
these storage measurements. The `select` package stays at 133 bytes.

Median CPU ns per invocation, 11 rotated runs with 100,000 invocations for
`pair`/`select` and 30,000 for `distinct`. Includes readiness reset, scalar
push, execution and result check, not package loading.

| Workload | Specialized | Records | Indexed |
|---|---:|---:|---:|
| Two register calls (`pair`) | 79.6 | 79.5 | 83.7 |
| One array call (`select`) | 41.2 | 42.5 | 41.1 |
| Sixteen different register calls (`distinct`) | 374.4 | 375.2 | 408.2 |

Timing ranges overlap; avoid inferring a general speed ranking. The compiler
reported 48-byte individual adapter frames in this build, not the peak stack
of the whole invocation. These are not target flash, stack or latency results.

## Checks

The harness checks actual pointer identity inside the C function, distinct
register mutations, alias single evaluation, first and last array elements,
out-of-bounds and stale reads, missing initialization, numeric overflow,
busy reentry and rejected replacement preserving the active image. The
frontend tests reject a read-only destination, wrong type, bad literal index,
ungranted pairing, object-as-scalar use and exhausting the register bank.
