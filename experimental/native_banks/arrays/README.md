# Fixed array places: native helpers vs indexed instructions

Run from the repository root with Python 3.10+, a C11 compiler and `patch`:

```sh
python3 -B experimental/native_banks/arrays/test_places.py
python3 -B experimental/native_banks/arrays/compare.py
python3 -B experimental/native_banks/arrays/compare.py --sanitize
```

This is a **fixture dialect**, not new release syntax. [places.py](places.py)
uses the Lizp reader and writes scalar policies to `build/arrays/` (or
`build/arrays-san/`). Inspect `adjust.lizp` and `copy.lizp` there. The ordinary
trait compiler produces a real verified machine package for each policy.
No release file is patched. The two binaries use separate build-tree copies
of the runtime.

The [native call follow-up](../calls/README.md) passes a selected element
directly to C, without copying the aggregate or extending the ISA.

## One place, two paths

```lisp
(with-slots (duty (maximum limit)) (aref channels (probe.index input))
  (setf duty maximum)
  duty)
```

The index expression runs once. `channel.check` validates it before the body
and a private `let` saves it. Each alias is a `Place` with that index, a read
binding and an optional write binding, not a copy of a C field. `duty` writes
the original channel, while a store to `maximum` is rejected. Scalar
`(aref samples i)` uses the same place representation. `setf` evaluates its
index before the value and returns the value without reading the target
again. Multiple assignments run sequentially.

Both paths use the same fixed trusted [C descriptors](bench.c) and [checked
accessors](array_ops.h). They describe whole C arrays of bytes or individual
byte fields of records. Counts come from C array extents, checked against
the fixture; offsets and strides come from C. The program supplies only the
index and value. Bounds and narrowing are checked before addressing/writing.
No dynamic allocation, general pointers, concurrent mutation or whole-object
assignment. This fixture does not extract arbitrary C declarations.

* **Native**: the existing `NATIVE` frame ABI and verifier, with one import
  per authorized vector operation, not per element.
* **Indexed**: [compare.py](compare.py) replaces only those calls with
  same-width `ALOAD` (index → value) and `ASTORE` (index, value → value).
  Private `BVMA` magic keeps the experiment distinct from `BVMP`. The
  [patched verifier](indexed.patch) checks import bounds, thread context,
  exact operation identity, scalar signature and write access before reusing
  the native stack-effect analysis. This preserves package sizes, instruction
  boundaries and fuel. The operations bypass native frame dispatch at runtime.

The tests check index 0, the last element, an index equal to the length,
negative literals, `UINT32_MAX`, byte overflow, read-only places, failed
stores, evaluation order, preserved results, and bounded expansion. The
indexed binary also rejects forged operations and reruns the prior behavior.
Runtime bounds/narrowing faults are `BVM_ERR_NATIVE_FAULT` on the native
path and `BVM_ERR_DATA` on the indexed one; neither publishes a result.

Only fixed rank-one arrays, `u32` dynamic indices and the two known element
shapes are covered. `length`, `array-dimension` (axis 0), `array-rank` and
`array-total-size` fold for named vectors. `array-in-bounds-p` can guard a
read. The fixture unrolls static `dotimes` with literal indices within the
reader's limits; it does not accept arbitrary runtime counts. `copy` fills
eight elements and reads the last. Its 213-byte package needs 38 fuel and
478 bytes of verification scratch. Both builds reject it at 37 fuel and
admit it at 38. A different opcode alone does not reduce expansion cost.

## Observed on arm64 macOS, Apple Clang 21, `-Os`

Median CPU ns per invocation (min–max), 11 alternating runs of 200,000
invocations per workload. Includes push, run, pop, and result checks, not
admission. The sanitizer run is for correctness only.

| Workload | Native | Indexed | Package bytes | Fuel |
|---|---:|---:|---:|---:|
| Dynamic read | 21.4 (20.7–42.6) | 18.5 (17.7–42.0) | 89 | 4 |
| Dynamic store returning value | 25.4 (24.6–43.0) | 21.4 (20.2–39.8) | 96 | 5 |
| Channel `with-slots` | 59.7 (56.2–86.2) | 46.0 (44.0–69.9) | 156 | 13 |
| Eight stores + one read | 125.6 (121.2–153.8) | 88.0 (86.1–114.6) | 213 | 38 |
| Scalar control | 25.1 (24.5–27.3) | 26.1 (25.2–31.2) | 96 | 5 |

The harness provisions four stack cells, four data cells, two banks of five
native bindings, and 512 bytes of verifier scratch in either build. Host
`__text` for `bvm.o` grew from 1,816 to 2,052 bytes and `bvm_package_flow.o`
from 2,636 to 2,912 (+512 bytes combined). To reproduce on macOS:

```sh
for variant in native indexed; do
  dir=build/arrays/$variant
  for mod in bvm bvm_package_flow; do
    cc -std=c11 -Os -I"$dir/core" -Iexperimental/native_banks/arrays \
      -c "$dir/core/$mod.c" -o "$dir/$mod.o"
  done
done
size -m build/arrays/*/*.o
```

Keep checked helpers as the first implementation. Short-operation timings
overlap; the strongest result is the unrolled fill, which is also a candidate
for one bounded native `fill`. Measure that alternative and real target
flash, stack and latency before proposing a production ISA change.
