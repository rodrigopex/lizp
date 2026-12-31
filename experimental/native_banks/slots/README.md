# Can ordinary LOAD and STORE address C fields?

Yes, in a build-only fork with an explicit field map. No opcodes changed.
This is **not** a compatible package change or a release feature.

Run from the repository root (Python 3.10+, C11 compiler and `patch`):

```sh
python3 -B experimental/native_banks/test_banks.py
python3 -B experimental/native_banks/slots/compare.py
python3 -B experimental/native_banks/slots/compare.py --sanitize
```

The driver copies `core/` into `build/slots/{native,unified}/core/` and applies
[runtime.patch](runtime.patch) to the unified copy only. Sanitized builds use
`build/slots-san/`. Each directory contains generated Lizp, `workload.h`,
individual binary images and the `compare` executable.

## How the comparison works

* Both versions use the [bank experiment's lexical allocator](../run.py).
  The machine override `(vm reserved :registers ((sample 3)))` raises the
  inferred two samples to three. Both versions infer two calibrations.
  Only single-field `u32` objects participate. Storing that field fully
  initializes the object. `transmit` is excluded: writing a packet's
  sequence alone would not initialize its byte array.
* [compare.py](compare.py) compiles identical policy bodies. For the unified
  build a scoped test hook at the typed IR boundary substitutes `LOAD` for
  selected 0→1 native reads and `STORE` for 1→0 writes. Both are three-byte
  instructions with the same stack effects as the respective calls. Arithmetic
  and comparison still use `NATIVE`. This is not a general `defextern` parser.
* The experimental image is `LS1`, a one-byte field count (0–8), that many
  sorted unique one-byte firmware IDs, then a scalar package with a distinct
  interface ID. The last *count* logical slots are zero-initialized typed
  placeholders. The VM still reserves those data cells and initializes
  **only the backing cells**, never the C objects, during package activation.
* After normal verification and before committing the inactive view,
  [resolve.h](resolve.h) checks the IDs, types, initializers and write
  permissions. Each verified view holds its own compact map of slot to
  descriptor index. A rejected candidate cannot overwrite the active map.
  The prefix is outside the scalar interface fingerprint. A production
  design needs a versioned contract covering field identities, storage
  types and rights, not this experimental envelope.
* [slots.h](slots.h) accesses only fixed, typed firmware locations from the
  trusted catalog. `limit` is readable only, `alarm` is Boolean, `duty`
  is range-checked on narrowing to `uint8_t`. Per-register initialization
  flags are reset by the serialized host before every invocation. The
  runtime faults on uninitialized reads; admission doesn't prove lifetimes.
  The harness assumes a single VM and disjoint, long-lived, nonvolatile
  firmware storage. No dynamic pointers, packed members or alias analysis.

For example, `control` has two ordinary slots followed by four mapped slots:

| Slot | Source | Operation |
|---|---|---|
| 0–1 | input spill and `high` | ordinary VM data |
| 2 | firmware limit | `LOAD` |
| 3 | firmware alarm | `STORE` |
| 4 | firmware fan duty | `STORE`, `LOAD` |
| 5 | sample 0 humidity | `STORE`, `LOAD` |

The host checks the outputs and C side effects across both sides of a
changing threshold. It loads a three-sample replacement, rejects four,
then reruns the prior image. It checks stale reads, overflow without
writeback, read-only stores, malformed headers, duplicate IDs and mismatched
slot types. A bad data access faults without producing a result.

## Observed on arm64 macOS, Apple Clang 21, `-Os`

Median CPU ns, with min–max over 11 alternating executions. Each run loop
checks 300,000 results including tag reset, push, run and pop. Replacement
times average 20,000 verified loads alternating `measure` and `tune`.

| Workload | Native | Unified |
|---|---:|---:|
| measure: three object stores, three loads, two adds | 69.6 (66.0–100.3) | 48.7 (47.6–84.8) |
| control: mixed C and VM data plus a branch | 68.5 (65.7–78.2) | 50.4 (48.6–65.3) |
| scalar: no mapped slots | 32.6 (31.2–36.1) | 31.9 (30.6–35.6) |
| replacement | 2847.7 (2834.1–2864.6) | 1498.0 (1490.3–1593.5) |

| Bytes | Native | Unified |
|---|---:|---:|
| measure / control / scalar images, including prefix if present | 171 / 188 / 108 | 145 / 168 / 112 |
| Fixed authority tables, including fields | 640 | 272 |
| VM including two verified views | 208 | 256 |
| VM config | 136 | 144 |
| Two native binding banks | 144 | 16 |
| Host Mach-O `__text` (`size -m build/slots/*/compare`) | 16688 | 17000 |

The smaller binding banks reflect the largest candidate's native imports
(nine vs one), not a smaller pointer size. The VM itself grows by 48 bytes.
Both have the same eight data cells, eight stack cells, 1 KiB verification
scratch and 20 bytes of typed storage plus five flags. Host code size
includes the harness and extra unified failure checks. These are not
embedded flash, stack high-water or target latency measurements.

**Interpretation:** worth testing on target before adopting. The field-heavy
policies avoid six native calls each. Scalar timings overlap. Replacement
checks fewer native imports and hashes less contract data; the speedup
cannot be assumed once a production field contract is included.
