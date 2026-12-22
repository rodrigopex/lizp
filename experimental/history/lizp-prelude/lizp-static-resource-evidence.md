# Layered static macro resource accounting: validation

This validates static macro accounting on the retained CP0–CP5A frontend,
not the rejected CP5B parser. The `probe-schema` macro below constructs a
record and assembles already-normalized syntax. It does not parse schema
headers, includes or refinements.

## Measurements

Darwin arm64, Python 3.15.2. Each case ran in a fresh `lizpc` interpreter
with `/usr/bin/time -lp`, once for warm-up and five times for measurement.
Wall time is the median measured `real`; RSS is the maximum measured
process peak RSS (converted from bytes). Results include startup, reading,
compilation and any output or diagnostic. These are observed costs, not
upper bounds inferred from the budget units.

| Case | Result | Median wall (s) | Peak RSS (MiB) |
|---|---|---:|---:|
| Normal prelude network fixture | Header | 0.14 | 31.31 |
| 12,000 schemas, direct primitive | Header | 0.41 | 68.05 |
| 12,000 schemas, record/assembly macro | Identical header | 0.76 | 72.84 |
| 2,000 properties, direct primitive | Header | 0.22 | 39.66 |
| 2,000 properties, single record/assembly macro | Identical header | 0.25 | 39.59 |
| 2,000 properties, 2,000 shipped `defproperties` roots | Identical header | 0.35 | 42.84 |
| Self-rewriting macro | Local rewrite limit | 0.12 | 29.53 |
| Repeated `cons`/`cdr` over 2,200 slots | Local value size limit | 0.13 | 30.86 |
| Repeated discarded 20,000-node rewrites | Aggregate work limit | 3.35 | 67.70 |

The wide and many-schema probes include an enabled instance of `s0`; the
wide header contains its property values. The aggregate negative has
about 70,000 written nodes and reaches the 2,000,000 hard work ceiling
with individually valid roots. It takes substantially longer than the
ordinary fixtures; the cap limits work, not interactive latency.
All three negative cases exit 1 and produce no header.

The same benchmark on the review-fix snapshot, while host tests were
running, passed all status and header comparisons again. It observed
0.19 s/32.08 MiB for the normal fixture, 1.02 s/73.50 MiB for 12,000
macro-produced schemas, 0.33 s/40.53 MiB for the single wide macro,
and 4.12 s/68.39 MiB for aggregate work exhaustion. Do not interpret
the wall-time differences as a performance regression or speedup:
host load was not controlled across the runs.

### Diagnostic review follow-up

Static warning rendering now has a separate 4,096-frame presentation
limit across one evaluation. Warning count, order, primary and related
locations, and acceptance do not change. A test injects a three-frame
limit and checks both rendered warnings and editor issues.

In the review workload, one macro makes 128 rewrites and emits a cast
inside three nested 16-iteration loops. Astra observed 4,096 warnings
with 256 frames each before this change (292.2 MiB peak RSS in the
reviewer's in-memory harness). With the fix, the CLI reports all 4,096
warnings, 4,096 total frames and omitted-frame counts; it ran in 0.44 s
at 38.41 MiB peak RSS on the first fix and in 0.92 s at 38.61 MiB with
the final fix while running host tests. The final fix also keeps
speculative warnings out of the presentation budget, preserves full
semantic budget error traces, and does not restore omitted frames when
relocating a warning to the macro invocation. The harnesses and host
loads are different; these are not a controlled before/after comparison.

```sh
out=build/static-budget-warning-probe
mkdir -p "$out"
cat > "$out/source.lizp" <<'EOF'
(defmacro walk (n) (if (= n 0) '(dotimes (i 16) (dotimes (i 16) (dotimes (i 16) (u32 -1)))) `(walk ,(- n 1))))
(walk 127)
EOF
/usr/bin/time -lp python3 -B tools/lizpc "$PWD/$out/source.lizp" --emit static \
    --tier programmable --out-dir "$out/header" > "$out/diagnostics.log" 2>&1
grep -c '^warning:' "$out/diagnostics.log"
grep -c '^  expanded from' "$out/diagnostics.log"
grep -E '^real |maximum resident set size' "$out/diagnostics.log"
```

The retained-definition table is distinct from the final output AST:
the reviewer measured six generated helpers retaining 180,018 body nodes
at 81.1 MiB process peak RSS, and 176,853 generated structure operations
adding about 75.7 MiB above the post-read process peak. These are covered
by cumulative value/work, not claimed as bounded by the final AST cap.
Revisit a separate storage ceiling if a future workload or target host
requires a tighter memory envelope.

### Benchmark commands

Reproduce from the repository root with a fresh ignored output directory:

```sh
out=build/static-budget-probe
mkdir -p "$out"
python3 -B - "$out" <<'PY'
from pathlib import Path
import sys

out = Path(sys.argv[1])
probe = """(defstruct probe-shape (name nil :type symbol) (body nil :type list))
(defun probe-lower (d)
  (cons '$deffeature (cons (probe-shape-name d) (probe-shape-body d))))
(defmacro probe-schema (name &body forms)
  (probe-lower (make-probe-shape :name name :body forms)))
"""
rows = "".join(f" (defprop p{i} u32 :default {i})\n" for i in range(2000))
instance = "(feature inst :compatible s0 :label instance :enabled t)\n"
for kind, prefix, head in (("direct", "", "$deffeature"), ("macro", probe, "probe-schema")):
    (out / f"many-{kind}.lizp").write_text(prefix + "".join(
        f"({head} s{i})\n" for i in range(12000)) + instance)
    (out / f"wide-{kind}.lizp").write_text(prefix + f"({head} s0\n" + rows + ")\n" + instance)
(out / "wide-prelude.lizp").write_text("(deffeature s0\n" + "".join(
    f" (defproperties (p{i} u32 :default {i}))\n" for i in range(2000)) + ")\n" + instance)
(out / "runaway-rewrite.lizp").write_text("(defmacro spin () `(spin))\n(spin)\n")
(out / "runaway-values.lizp").write_text("""(defun churn (xs n)
  (if (= n 0) t (let ((y (cons 't xs))) (churn (cdr y) (- n 1)))))
(defmacro waste (&rest xs) (churn xs 20))
(assert (waste """ + "t "*2200 + "))\n")
(out / "runaway-aggregate.lizp").write_text(
    "(defmacro ignore (x) '(assert t))\n(defmacro m () '(ignore ("
    + "t "*20000 + ")))\n(progn " + "(progn) "*25000 + ")\n" + "(m)\n"*120)
(out / "snapshot.json").write_text(
    '{"version":1,"symbols":{"LOG":{"type":"bool","state":"resolved","value":true},'
    '"BOARD":{"type":"string","state":"resolved","value":"qemu_cortex_m3"}}}')
PY
for name in many-direct many-macro normal runaway-aggregate runaway-rewrite runaway-values \
            wide-direct wide-macro wide-prelude; do
    set -- "$out/$name.lizp"
    case "$name" in
        normal) set -- spec/fixtures/lizp-prelude-properties.lizp --kconfig "$out/snapshot.json";;
    esac
    for i in 0 1 2 3 4 5; do
        status=0
        /usr/bin/time -lp python3 -B tools/lizpc "$@" --emit static --tier programmable \
            --out-dir "$out/$name" >"$out/$name-$i.log" 2>&1 || status=$?
        case "$name" in
            runaway-aggregate) test "$status" -eq 1 && grep -q 'aggregate work limit' "$out/$name-$i.log";;
            runaway-rewrite) test "$status" -eq 1 && grep -q 'local rewrite limit' "$out/$name-$i.log";;
            runaway-values) test "$status" -eq 1 && grep -q 'local value size limit' "$out/$name-$i.log";;
            *) test "$status" -eq 0;;
        esac || exit 1
    done
done
cmp "$out/many-direct/lizp_generated.h" "$out/many-macro/lizp_generated.h"
cmp "$out/wide-direct/lizp_generated.h" "$out/wide-macro/lizp_generated.h"
cmp "$out/wide-direct/lizp_generated.h" "$out/wide-prelude/lizp_generated.h"
```

## Remaining parser migration gates

Re-measure the actual parser on compatible direct declarations, wide
schemas and grouped refinements. In particular, `cdr` still copies tail
slots and recursive traversal still runs under the unchanged recursion
bound. Independent roots and shallow value accounting do not make a
recursive parser accept wide bodies. Fix and test completion for malformed
include headers and per-row diagnostic attribution before reconsidering a
switch. A new list primitive or parser extension is outside this change.
