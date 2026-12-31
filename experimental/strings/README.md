# Bounded formatting: append calls vs a compact plan

This experiment uses the existing reader, scalar package compiler, verifier
and eight-opcode runtime. It does **not** add runtime strings to `lizpc`.
Run from the repository root with Python 3.10+ and a C11 compiler:

```sh
python3 -B experimental/strings/test_format.py -v
python3 -B experimental/strings/compare.py
python3 -B experimental/strings/compare.py --sanitize
python3 -B experimental/strings/compare.py --sdk ~/.local/zephyr-sdk-1.0.1
```

`--sanitize` uses host ASan/UBSan. `--sdk` cross-compiles with the supplied
Zephyr SDK's Arm GCC, picolibc and semihosting, then runs bare-metal QEMU
`mps2-an385`, not the Zephyr kernel. Inspect `build/strings{,-san,-arm}/`
for lowered `.lizp`, `trait.lizp`, combined `.bin` images and executables.

## Contract

The [fixture](workload.lizp) provisions one 24-byte buffer in `:registers`.
Its restricted grammar accepts one destination, a literal format and a
guarded synchronous display per behavior. No general string values, logging,
runtime format parser, heap or variadic ABI. All runtime data comes from a
single `u32` input and an optional borrowed eight-byte C label.

| Directive | Accepted input |
|---|---|
| `%d` | `(i32 input)` interpreted as signed 32-bit bits, or an in-range literal |
| `%u`, `%x` | `input` or an unsigned 32-bit literal |
| `%s` | A literal or `label`, terminated within its eight-byte extent |
| `%%` | No argument |

[lower.py](lower.py) folds numeric constants, pools repeated byte strings
and rejects unsupported directives, wrong types, argument counts and a
minimum output length that cannot fit with NUL. Literals and borrowed labels
use single-byte ASCII. Empty text succeeds. An absent, non-ASCII or
unterminated borrowed label violates the binding contract and faults.
Truncation is an ordinary Boolean `nil`, not a VM fault. It leaves the
longest fitting NUL-terminated prefix; the guard skips `display.text`.
The scalar machine reports 1 for a successful display and 0 otherwise.

The two backends share [the same bounded formatting code](format.c):

* **C — append:** short-circuit `and` over a reset and individual typed
  operations. Literal IDs are range-checked on each call.
* **B — plan:** one native invocation reads a validated sequence of at
  most 16 one-byte tokens. Literal indices select immutable package bytes;
  the other tokens select the label or format the scalar input. The VM's
  fuel counter does not count each token. No call performs an unbounded scan.

The experimental `ST1` envelope contains a mode byte, capacity, literal
count, token count, up to eight `(length byte, data, NUL)` records, optional
tokens and a stock package. The caller supplies an immutable image of at
most 512 bytes, live through replacement or deinit, disjoint from writable
backing. The loader derives offsets, checks lengths, termination, mode,
capacity and tokens, then publishes the pool only if BVM accepts the inner
package. All loads and calls are serialized. The envelope is not a production
package format; its bytes are outside the stock interface fingerprint.
The harness links four candidate images into one executable and switches
between them without relinking. It does not implement an update transport.

## Results

Both paths matched `snprintf` output and the complete/truncated decision
for 12,288 host cases each, including a label containing `%n` as data.
The [harness](bench.c) also checks exact fit, one-byte overflow, `INT32_MIN`,
`UINT32_MAX`, empty output, deduplication, expired/malformed label handling,
and rejection of corrupt replacements without losing the prior image.

| Combined image bytes / VM fuel | Append | Plan |
|---|---:|---:|
| `report` | 194 / 16 | 141 / 7 |
| `replacement` | 196 / 18 | 130 / 7 |
| `repeated` | 210 / 22 | 135 / 7 |
| `empty` | 115 / 6 | 119 / 7 |

ARM Cortex-M3, Zephyr SDK 1.0.1 GCC 14.3.0 `-Os`:

| Bytes | Append | Plan |
|---|---:|---:|
| Formatter context including writable buffer | 56 | 64 |
| Both native binding banks | 40 | 16 |
| Verifier scratch for largest requirement | 297 | 91 |
| Operand and scalar data cells | 8 | 8 |
| Sum of these four buffers | 401 | 179 |
| Native authority table | 168 | 48 |
| Whole demo ELF text / data / BSS | 18616 / 80 / 5560 | 18200 / 80 / 5568 |

The context and binding arrays have different lifetimes and locations.
The buffer sum is **not** total RAM. `-fstack-usage` reported 656 vs 376 bytes
for the respective test `main` frames including local buffers, and 72 vs 80
bytes for `install`, not whole-call-chain high-water marks. ELF text includes
four images and the test harness; the 416-byte difference is not isolated
formatter flash cost.

Before the ASCII-only checks, on arm64 macOS, Apple Clang `-Os`, 11 alternating trials of 200,000
`replacement` invocations each: median 90.6 ns (88.4–168.4) append and
55.7 ns (52.0–122.3) plan. Includes input, mock display and result checks,
not loading. These ranges overlap; no hardware latency was measured.

Prefer the plan for further testing. Before production, test several
independent typed arguments, multiple buffers and format sites, explicitly
budget native work, and integrate literal validation into package admission.
The [unified text follow-up](../unified/README.md#scoped-ascii-text) tests two
independent typed values and validates literals and plans inside admission.
