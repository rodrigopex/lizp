# Lizp macro expansion: Python vs. SBCL

This records the original two-lane experiment. Only the Python implementation
is now maintained in this checkout. The SBCL source and paired runner below
describe the measured snapshot, not commands available in the current tree.
See the [Python quick start](README.md) for current commands.

**Recommendation:** use Python for the first release with built-ins and templates. Keep Python for a release requiring the **bounded programmable subset measured here**, too. Reconsider SBCL if Lizp commits to a substantially broader compile-time Lisp and can accept a dedicated host dependency and trusted execution. In this run, SBCL reused native evaluation but saved only **3 incremental nonblank lines** in the programmable tier. The entire SBCL implementation was **75 nonblank lines larger**, including the reader, wire format, and adapters.

Both lanes passed **39/39 fixture-tier cases** independently. All 39 paired outcomes matched, including **18 byte-identical canonical outputs** (one deliberately rejected by the core validator). These are local host results, not BVM execution or Zephyr integration results.

## Original environment and commands

- `uname -sm`: `Darwin arm64`; macOS 26.7.1, build `25G241`.
- Python 3.15.2: `/Users/rodrigopeixoto/.pyenv/shims/python3`, resolved by `pyenv which python3` to `/opt/homebrew/bin/python3`. Python standard library only, including for testing and counting; the sources use Python 3.10 syntax or earlier.
- SBCL 2.6.11: stock SBCL from the Homebrew arm64 Tahoe bottle. The measured binary was `$DELTA_SCRATCH_DIR/sbcl-runtime/sbcl/2.6.11/libexec/bin/sbcl`, with `SBCL_HOME` at `…/2.6.11/lib/sbcl`. No Quicklisp or third-party Lisp code. This bottle links to the local Homebrew `/opt/homebrew/opt/zstd/lib/libzstd.1.dylib` (the installed Zstandard CLI reported 1.5.7). The only host-side utilities used to provision it were `curl`, Python, `shasum`, `tar`, Apple's Command Line Tools `install_name_tool`, and `codesign`.
- The experiment was run before it was committed, on base revision `adfa187713f416b4cf030154a6c7105f99543bd2`. The original tested two-lane snapshot, printed then by `tests/count_loc.py`, was `5d1b42127dbc3433ce849ab2de7bc3e8637e194d6bceaad72937d32c69af660a`. It hashes sorted relative paths and individual file hashes for all counted sources and fixtures, excluding this report and generated files. The current Python-only counter fingerprints a different set of inputs.

The original commands ran from the experiment root with `python3` and `sbcl` on `PATH`:

```sh
export PYTHONDONTWRITEBYTECODE=1
# Stock SBCL 2.6.11 prints a banner with --script after these init flags.
# Put --noinform first without changing the requested invocation below.
sbcl() { command sbcl --noinform "$@"; }

python3 --version
sbcl --version
uname -sm
python3 python/expand.py --tier builtins fixtures/when.lizp
sbcl --no-sysinit --no-userinit --script sbcl/expand.lisp --tier builtins fixtures/when.lizp
python3 tests/run.py --impl python
python3 tests/run.py --impl sbcl
python3 tests/run.py --impl both
python3 tests/count_loc.py
```

The function is only a convenience for the exact shell spelling above. Without it, call `sbcl --noinform --no-sysinit --no-userinit --script sbcl/expand.lisp …` for canonical stdout; the driver does this directly. The raw requested flag sequence was also tested against stock SBCL without the function: it exited 0, but printed eight stdout lines (banner and output) instead of one, so it does not meet the wire contract without `--noinform`.

No global SBCL installation was done. The temporary bottle's SHA-256
(`6c30caa5845495ff504772c986a0b5181e3523cd7c0e2c3c6557501bd5d5fa3d`) was checked
against [the Homebrew formula metadata](https://formulae.brew.sh/api/formula/sbcl.json).
The run used the unpacked executable directly, relinked it to the local
Zstandard dylib, and ad hoc signed that temporary copy. The bottle and its
setup are not needed by the retained Python implementation.

### Command results

| Command | Exit | Observed result |
|---|---:|---|
| `python3 --version`, `sbcl --version`, `uname -sm` | 0 each | Versions and architecture above |
| Both `--tier builtins fixtures/when.lizp` commands above | 0 each | Single canonical output line; empty stderr |
| `python3 tests/run.py --impl python` | 0 | 21 built-ins, 12 templates, 6 programmable passed |
| `python3 tests/run.py --impl sbcl` | 0 | 21 built-ins, 12 templates, 6 programmable passed |
| `python3 tests/run.py --impl both` | 0 | 78 lane passes, 39 paired matches |
| `python3 tests/count_loc.py` | 0 | File counts and snapshot above |
| `python3 tests/run.py --impl both` with no `sbcl` on `PATH` | 1 | Python passed 39; SBCL and all 39 paired checks blocked, not skipped as passes |
| Both CLIs with `--tier templates fixtures/programmable.lizp` | 1 each | `computed-template: expected one quasiquoted template` |
| Python CLI with `--tier builtins fixtures/bound-over-limit.lizp` | 1 | `dotimes-bound: expected integer literal in 0..16` |

All final available cases had **zero failures, skips, and timeouts**. Earlier development runs failed on the initial `nil` splice handling, SBCL setup, and incomplete Lisp forms; the final measurements are from the fixed snapshot. Each lane runs each fixture twice in fresh processes, with a 10-second timeout per invocation. It checks independent goldens, structural invariants, or diagnostic categories before comparing the two lanes. Diagnostic bytes must repeat within a lane; categories must match across lanes. The raw successful output must match byte-for-byte across lanes, and the host observations must also match.

## Measured source size

All sizes below are **physical/nonblank lines**. Every nonempty stripped line, including comments, counts as nonblank. The incremental columns exclude earlier tiers; cumulative columns exclude general reader/CLI/wire code. The older 39-nonblank-line Python figure was a historical self-report with a different scope; it is not a baseline or a result of this run. No old SBCL run was reported.

| Tier | Python incremental | Python cumulative | SBCL incremental | SBCL cumulative | Cases passed (Python / SBCL) | Paired matching outcomes (canonical outputs) |
|---|---:|---:|---:|---:|---:|---:|
| Built-ins | 136/114 | 136/114 | 139/129 | 139/129 | 21/21 | 21/21 (11) |
| Templates | 81/65 | 217/179 | 78/72 | 217/201 | 12/12 | 12/12 (2) |
| Programmable | 133/106 | 350/285 | 114/103 | 331/304 | 6/6 | 6/6 (5) |

| File | Physical | Nonblank | Assignment |
|---|---:|---:|---|
| `python/syntax.py` | 40 | 31 | General reader and syntax |
| `python/expand.py` | 32 | 26 | General CLI and wire glue |
| `python/builtins_tier.py` | 136 | 114 | Base dispatch and built-ins |
| `python/templates.py` | 81 | 65 | Template reader-prefix definitions, signatures, interpolation |
| `python/programmable.py` | 133 | 106 | Evaluator, fresh identifier AST and normalization |
| **Python implementation** | **422** | **342** | Includes **72/57** general |
| `sbcl/expand.lisp` | 136 | 120 | **129/113** general; **2/2** template comma-at lexer handling; **5/5** programmable wire identity normalization |
| `sbcl/builtins.lisp` | 139 | 129 | Base dispatch and built-ins |
| `sbcl/templates.lisp` | 76 | 70 | Template reader hooks, signatures, interpolation, native `defmacro` adapter |
| `sbcl/programmable.lisp` | 109 | 98 | Lowering to native forms and programmable value adapters |
| **SBCL implementation** | **460** | **417** | Includes **129/113** general |
| `tests/core.py` | 270 | 231 | Shared evaluator, validator, and mock Zbus |
| `tests/run.py` | 251 | 224 | Shared test driver and expectations |
| `tests/count_loc.py` | 97 | 82 | Shared measurement |
| `fixtures/` | 151 | 146 | Of these, **23/21** example definitions and **128/125** fixture inputs, expectations, and test vectors |

In total, shared Python harness and tooling (`tests/`) are **618/537** lines; shared fixtures are **151/146**, counted once. The counter prints every fixture's two counts and splits the files containing marked example definitions. Negative `defmacro` samples are diagnostic test vectors, not example macros. Shared helpers are assigned to their first use: the expression walker to built-ins, quasiquote and native macro invocation to templates, and fresh-name normalization to programmable. General reader, CLI selection, and basic symbol/Boolean wire encoding are counted separately in both lanes. Docs, ignored/generated files, and external runtime source are excluded.

## Implemented contract and example outputs

The shared reader subset is UTF-8 files containing ASCII identifiers (case-folded to lowercase), keyword symbols, decimal signed integers, proper lists, semicolon line comments, and quote, backquote, comma, and comma-at prefixes. Dotted native symbols (`zbus.publish`, `sampling.set-period`) and dotted field references are not dotted pairs. There are no source strings, floats, escaped symbols, package-qualified names, dotted pairs, or reader dispatch forms. JSON arrays encode lists, JSON strings encode only symbols (including `:keywords`), and integers and Booleans have distinct JSON types. `nil` is `false`, not `[]`; both are false in the compile-time conditional subset. In programmable list operations and splices, `nil` may stand for an empty list; in templates a splice must receive actual list syntax. The wire distinguishes user strings such as `$macro-0` from `{"fresh":0}`. Fresh IDs are assigned by identity and first appearance, then decoded as separate identifier objects, not renamed to user strings.

The expression walk expands emitted macros and preserves quoted data, binding slots, declaration names, and assignment targets. Macro declarations take effect in file order and do not appear in runtime core. Both lanes reject nested quasiquote in active templates, and each source file gets exactly 128 macro rewrites before `expansion-budget`. The budget bounds rewriting, not general host evaluation. `repeat-action` was run only with literal counts 0 and 3. The Python lane evaluates unevaluated syntax in its compile-time interpreter. The SBCL lane uses host quasiquote for AST constructors, a private package/readtable for Lizp, and translates source quasiquotes into native list-building expressions so it can first check splice position and enforce the template tier. It invokes generated native `defmacro` definitions via `macroexpand-1`, using native lexical binding, local recursion, arithmetic, lists, and `gensym`. It bridges `CL:NIL`, `CL:T`, and Lizp syntax constants explicitly. Programmable validation is eager in the SBCL translator and evaluation-driven in Python; this experiment does not assert error-timing parity for arbitrary malformed programmable bodies.

**Trust model.** Run only reviewed, checked-in fixtures. SBCL runs with init files skipped and `*read-eval*` bound to `nil` for Lizp reads. The lexer also rejects reader dispatch. Native macro execution and the allowlisted translation are not a security sandbox. A subprocess timeout catches hangs for this harness but is not a memory or CPU-use policy. The shared restricted-core validator checks generated shapes, scope, known native calls, and selected signatures **after expansion and before the evaluator runs**. It does not protect a host that executes untrusted macros.

The harness models `if` (only Boolean `nil` is false at runtime), `progn` (empty returns `nil`), `quote`, parallel `let` initializers, integer arithmetic/comparison, lexical and persistent `setf`, `behavior`, `defvar`, and `on`. `record`, `probe`, Boolean tree calls, sensor start/stop, configuration, and publication are mock natives. `machine` supplies a `state` variable and `ev` entry binder. The tests check `u32` initializers and persistent writes, a known event schema, and the `fan-chan :enabled` publication signature with a Boolean value. They do not implement a full static type checker, resource analyzer, or effect/lifetime analysis.

Representative canonical `when.lizp` output from both CLIs:

```json
[["if",["probe",true],["progn",["record",1],["record",2]],false],["if",["probe",false],["progn",["record",3]],false],["progn",["let",[["i",0]],["if",true,["progn",["record","i"]],false]],["let",[["i",1]],["if",true,["progn",["record","i"]],false]],["let",[["i",2]],["if",true,["progn",["record","i"]],false]],false],["progn",false],["if",true,["progn"],false]]
```

| Example | Independently checked expectation |
|---|---|
| `when` and `dotimes` | Trace `1, 2, 0, 1, 2`; probe arguments `t, nil` once each; values `2, nil, nil, nil, nil`. Nested loops keep caller bindings and trace `0, 1, 80, 10, 11, 80, 90`. |
| `machine` | One `toggle` entry and persistent `u32` state; actions trace `1, 2`; states `:active, :active, :idle` for `toggle`, unbound event, `toggle`. An additional fixture reads the old state inside the actions and checks grouping by event. |
| Typed event and composition | Explicit mock binding dispatches 34 and 36 to a persistent behavior instance and publishes once, only at 36. Boolean temperature is rejected. The composition fixture emits a `when` from a source macro; a behavior named `when` and a binding named `dotimes` survive expansion. |
| Boolean `bt` | Calls: `path-clear, move-forward` → `t`; `path-clear, avoid-obstacle` → `t`; `path-clear, move-forward, avoid-obstacle` → `nil`. Empty sequence → `t`; empty selector → `nil`. |
| Templates | `sensor.start, 7, 8, sensor.stop, sensor.start, sensor.stop`; quoted macro-looking forms, Boolean `nil`, and the empty list remain data. |
| Programmable | `4, 4, 4, 99, 77`; two probes; distinct generated binders `{"fresh":0}` and `{"fresh":1}`; caller references `temp` and `$macro-0` survive. This is explicit capture avoidance, not full hygiene. |

On both hosts, fixed `dotimes` bounds 0, 1, 3, and 16 produced **3, 12, 30, and 147** expanded core nodes respectively. This counts one per list and one per atom, excluding the program wrapper. It illustrates expansion growth, not BVM instruction count, cost in cycles, or memory. The fixed literal limit is 16; negative, dynamic, Boolean, and 17 are rejected. The validator separately rejected a wire fixture with an unbound fresh identifier and a normal expansion containing `unresolved-macro` in a dead branch.

## Release choice and integration

- **Built-ins and templates:** choose Python. The macro-only implementation through templates is 179 versus 201 nonblank lines, and Python is already available on this host. Both need a host code change plus a fixture to add a built-in, but adding a simple source template needs neither a host language change nor runtime code. Both have tested categories for wrong arity, unbound parameters, splices, and computed unquotes. Before release, add source locations and expansion context to diagnostics.
- **Source-defined programmable macros:** retain Python if this measured feature set is sufficient. Authors write Lizp source on either host; they do not register a host plugin. Adding compile-time language features means extending and testing Python's evaluator, whereas SBCL can reuse native semantics but still needs the Lizp adapter, diagnostics, and a distribution and trust policy. The incremental SBCL savings here are small in nonblank lines. If the release plans a much richer compile-time language, repeat this comparison using representative additional macros before taking on SBCL. Trusted host plugins are a possible intermediate extension for maintainers, not a substitute for source-defined macro support and **not measured** here.
- **Zbus-first Zephyr build sketch (untested):** under `west build`, a CMake custom command would run host `lizpc` on `.lizp` and expand macros before the normal type checker, resource analyzer, and bytecode generator. Successful compilation would produce `.bvm` and, if needed, generated C declarations or embedded bytecode for native linking. A frontend-independent C BVM would verify and run that bytecode through the `bvm_` API. The native application would bind each typed `(on source (ev) …)` entry explicitly to a Zbus channel and control invocation context and serialization. Synchronous entries may borrow typed event data for the invocation; deferred execution needs a copy in preallocated storage. The behavior owns its bounded persistent state. Zephlets can remain an optional plugin, with no dependency here.

No C, CMake, `west`, Zephyr, Zephlets, BVM verification, or bytecode generation was exercised. Before claiming the target guarantees, verify instruction and resource bounds after expansion, bytecode validation, fixed-capacity state/stack, absence of heap allocation or new opcodes, native event ABI and borrow lifetime, deferred queue capacity, and scheduling/serialization on target. Larger unrolled programs can increase target size and execution cost. Tree `RUNNING`, resumption, asynchronous actions, full hygiene, comparative throughput, and peak memory were not measured.

Retained sources: [Python CLI](python/expand.py), [fixtures and expected expansions](fixtures/), [test entry point](tests/run.py), [line counter](tests/count_loc.py).
