# Lizp static prelude, declaration macros and host structures

**Historical plan.** Checkpoint identifiers here refer to the prelude work,
not to the separate static configuration roadmap.

**CP5B outcome:** the Lizp-written `deffeature` experiment was reviewed
and rejected for production. [Decision and evidence](lizp-prelude-cp5b-decision.md).
The integrated production path stops at CP5A.

**CP0–CP5A implemented; later checkpoints remain proposals.**
Refines `LIZP_PRELUDE_DEFSTRUCT_IMPLEMENTATION_PLAN.md`.
The inspected checkout (`a07969c`) predates the reviewed Kconfig integration.
Use the landed revision for the baseline, not the review's test counts.
The [static language](../../../spec/lizp-static.md), [evaluation rules](../../../spec/lizp-static-evaluation.md)
and [C API](../../../spec/lizp-static-c-api.md) remain authoritative until explicitly amended.
The [compile-time contract](../../../spec/lizp-static-metaprogramming.md) defines
the language subset, bootstrap, permission and resource rules for CP2–CP5.

**First deliverable:** write `defproperties` in Lizp and prove that grouped
properties behave like direct `defprop` declarations in a real Kconfig build.
**Decision milestone:** implement `deffeature` in Lizp using host-only
`defstruct`, then decide whether to keep that implementation. Do not make
structure support a prerequisite for grouped properties.

## Acceptance example

Proposed static source, using the incoming Kconfig and string support:

```lisp
(deffeature network.interface
  (defproperties
    (rx-buffer-size u32 :default 2048 :min 16)
    (tx-buffer-size u32 :default 2048))
  (defconst total-buffer-size (+ rx-buffer-size tx-buffer-size)))

(deffeature network.ethernet
  :include (network.interface
             (rx-buffer-size u32 :default 4096 :min 64))
  (defproperties
    (mtu u32 :default 1500)
    (diagnostics bool :default kconfig.LOG)))

(feature ethernet :compatible network.ethernet :label eth :enabled t
  :tx-buffer-size 1024)
(assert (= feat.eth.total-buffer-size 5120)
  :message (format "Unexpected buffer total on {}" kconfig.BOARD))
```

Pair this with a baseline file using a literal `:include`, a direct refinement and
individual properties. For the same snapshot require byte-identical headers,
including with logging off. The inherited calculation must observe both the
refined default and the instance override. Changing `LOG` changes the
diagnostics property, not the buffer total. Kconfig supplies platform facts;
Lizp owns sizes and policy. Native C still owns storage.

## Compiler contract

1. Read the ordered composition once, preserving original file spans. Load
   the compiler-owned prelude separately; never prepend it to user text.
2. Expand syntax in its declaration or expression context. Process top-level
   macro definitions in source order, not by a global pre-scan. Revisit macro
   output in the caller's context. Only unconditional declaration sequences
   splice `progn`; register schemas after expansion so forward includes work.
3. Resolve surviving `kconfig.NAME` reads as immutable typed values **before
   static semantics**, including reads introduced by macros. Reuse the landed
   resolver, provenance and snapshot; do not parse `.config`, interpolate
   source text or expose a snapshot lookup to macro code. Macro arguments are
   syntax, not resolved platform values. Preserve original symbol spelling
   metadata through copying and quasiquote. Never substitute in strings,
   quoted data, names, types, option keys or assignment targets.
4. Run the existing static checks, schema resolution, instance elaboration
   and C emission once. Expansion must not evaluate property expressions,
   capture globals early, change selected-path evaluation or turn a deferred
   assertion message into an eager calculation. Keep existing restrictions
   on behavior inputs sharing scalar constants.

**Check at baseline:** verify the landed resolver's ordering, including
diagnostics in unselected branches. Explicitly test a macro discarding an
argument containing an unknown Kconfig name. Proposed rule: discarded syntax
is not a read; surviving reads follow the landed rules. Do not change the
behavior of macro-free sources to achieve this.

## Phased delivery

Each row ends in a usable result. Stop at a phase boundary if the next
capability is not yet justified. Assignments below are recommendations,
not authorization to start work.

| Phase | Checkpoints | Decision at exit |
|---|---|---|
| A. Compatibility | CP0 → CP1 | Can existing applications adopt `:include` without changing output? |
| B. Declaration macros | CP2 → CP3 | Can we ship `defproperties` with the default tier, without structures? |
| C. Host metaprogramming | CP4A → CP4B | Can programmable macros parse declarations with bounded, immutable records? |
| D. Feature migration | CP5A → CP5B | Is the Lizp implementation worth keeping over the Python parser? |

Each checkpoint requires the preceding checkpoint's reviewed, integrated
result. CP0 requires the landed Kconfig revision. Fixture design and contract
review can proceed before it lands. After CP1, prepare independent golden
outputs and editor cases alongside CP2. After CP3, prepare CP5 comparison
inputs alongside CP4A–B. Keep changes to the shared evaluator sequential.

**Before CP2**, confirm the permission matrix and Kconfig ordering in the
[contract](../../../spec/lizp-static-metaprogramming.md). **Before CP4A**, confirm that
`defun` is macro-only. **Before CP4B**, confirm immutable slots. **Before
CP5A**, confirm `$` operators rather than changing reader syntax for `%`.
These are proposed defaults, not requirements to implement both alternatives.

## Phase A — Compatibility

### #0 GPT-6-Luna medium: Pin the integration baseline

Use the existing validation procedure; this is evidence collection, not a
compiler change.

See the [CP0 baseline evidence](lizp-prelude-baseline.md) for the pinned
commands, direct fixture, and expected outputs.

- Record the merged SHA, Python and Zephyr versions, enabled optional tests
  and known failures. Reconcile the actual static CLI, command records,
  `app.lizp` discovery, snapshot invalidation, reader and LSP with this plan.
- Capture the acceptance pair's **direct** variant, portable queue sample,
  Zephyr reference app with logging on/off, representative behavior packages
  and resource reports. Keep generated files under the build directory.
- Inventory `:extends`, existing `include` members and direct refinements in
  source, editor tooling and tests. Record the current macro limits and
  measure clean compile time for later comparison.

**Exit:** reproducible commands and expected bytes or diagnostics on the
landed revision. No source migration in this checkpoint.

### #1 GPT-6.2-Sol high: Declaration sequences and `:include`

The change is bounded by existing scope and inheritance rules.

- Normalize `:include name` to one schema edge. The initial checkpoint
  accepted `:extends` as an alias; that alias was subsequently removed.
  Reject repeated options. Recognize `:include` contextually in schema
  headers so an existing property named `include` still works.
  Keep node ancestry distinct from schema inclusion.
- Splice nested and empty declaration `progn` in top-level, schema and node
  sequences in place. Preserve expression `progn` and its value rules.
  Under `if`, `when`, `let` or `dotimes`, retain all enclosing restrictions,
  including in unselected branches and zero-trip bodies.
- Update grammar, editor completions, samples and diagnostics together.

**Exit:** grouped and direct declarations match. Test forward references,
unused cycles, duplicate spans across files, lexical capture, a property
named `include`, and illegal declarations inside controls.

## Phase B — Declaration macros

### #2 GPT-6.2-Sol xhigh: Static expansion without behavior rewrites

Expansion order affects static legality, Kconfig reads and macro permissions.

- Reuse the [bounded macro evaluator](../../../frontends/lizp/macros.py), syntax
  nodes and traces, **not** the behavior walker's `when` or `dotimes`
  rewrites. Define positions for schema bodies, instance options, bindings,
  assertion messages and scalar operands. Do not walk literal positions as
  calls. Diagnose malformed macro output at the use site with its expansion
  trace. Keep call-site identifiers distinct from generated identities.
- Use one source-ordered sequence processor for handwritten and generated
  declarations. Permit source macro definitions only at static top level
  under the selected tier. Preserve `builtins` as default; explicitly opt
  into `templates` or `programmable` through static CLI and recorded builds.
  CLI checks, compilation and LSP analysis must use the same options.
- Charge nested rewrites, splicing, recursion, work, value size and output
  nodes across the composition. A new group must not reset the counters.

**Exit:** an opted-in user macro emits several properties. Test malformed
output, recursive expansion, exact limits and one over, quoted data,
macro-generated Kconfig reads, disabled vs unknown symbols, typed integers,
strings resembling code, invalid writes and source-mapped CLI/LSP errors.
Existing static controls and behavior package bytes remain unchanged.

### #3 GPT-6.2-Sol xhigh: Load the smallest useful prelude

Bootstrap must isolate compiler privileges from application code across
CLI, build replay and editor analysis.

Start with one compiler-relative file, `frontends/lizp/stdlib/prelude.lizp`,
and no import system. The first macro needs neither structures nor global
helpers:

```lisp
(defmacro defproperties (&rest properties)
  (labels ((expand (slots)
             (if (null slots)
                 nil
                 (cons (cons 'defprop (car slots))
                       (expand (cdr slots))))))
    (cons 'progn (expand properties))))
```

- Execute distributed definitions with bounded programmable facilities,
  not by raising the application's tier. Keep helpers private; prevent
  shadowing primitives or prelude definitions. User-generated definitions
  never inherit prelude privileges. No per-user paths or runtime imports.
- Add static `--no-prelude` for primitive tests. Record mode and tier for
  replay. Track ordered prelude inputs in distribution, static build
  dependencies and editor invalidation. The current
  [dependency list](../../../cmake/bvm_lizpc_depends.cmake) only globs Python
  frontend modules. Missing prelude files must fail clearly.

**Exit:** default-tier applications can mix multiple groups and direct
properties but cannot define programmable macros. Check empty and malformed
groups, ordering, largest supported group, unrelated working directories,
prelude edits without a clean build, and snapshot refresh without restarting
the LSP. Compare the example using direct inheritance refinements for now.

## Phase C — Host metaprogramming

### #4A GPT-6.2-Sol xhigh: Compile-time `defun` and syntax helpers

Lexical visibility and recursion limits define the evaluator boundary.
Add compile-time `defun` for the prelude and programmable static sources
only, without reinterpreting behavior `defun`. Add `symbolp`,
`keywordp`, `consp`, symbol `eq` and located `error` as exercised by the parser.

**Exit:** the contract's `one-property` example expands without structures.
Check call arity, evaluation order, self-recursion at and beyond the limit,
later definitions, caller-local capture, private helper isolation and tier
rejection. A helper call in a `defconst` must still fail.

### #4B GPT-6.2-Sol xhigh: Immutable host `defstruct`

Generated names, inherited defaults and bounded allocation must agree.
Expose structures only to the prelude and programmable static sources.
See the [CP4B validation](lizp-prelude-cp4b.md) for the compatibility gates.

```lisp
(defstruct declaration (name nil :type symbol))
(defstruct (feature-definition (:include declaration))
  (included-schema nil)
  (refinements nil :type list)
  (body nil :type list))
```

- Use Common Lisp positional initforms, `:type`, `:read-only` and single
  `:include` with inherited initform overrides. Document the supported type
  subset, including `nil` as a valid symbol/list default in this host model.
  Do not change static Boolean semantics. Reject unsupported options.
- Require a previously defined included structure, unlike forward schema
  references. Reject duplicate types, slots, generated operation collisions,
  invalid overrides and unknown/duplicate constructor keys. Evaluate omitted
  defaults per construction in slot order and check resulting slot types.
- Generate `make-name`, `name-slot`, `name-p` and `copy-name`. Parent
  predicates and accessors accept descendants. Start with immutable values
  and shallow copies; defer generalized `setf` and writable accessors.
  Charge construction and copying before allocation. Keep type identity
  local to one compilation. Structures cannot escape as source syntax,
  static scalars, generated C objects or BVM values.

**Exit:** exercise operations through actual macros, including wrong
receivers, inherited defaults, invalid types, attempted writes, exhausted
budgets and repeated independent compilations. No unrestricted host eval.

## Phase D — Feature migration

### #5A GPT-6.2-Sol xhigh: Establish primitive schema lowering

Refinement provenance determines whether a typo silently creates a property.
Keep the existing public parser for this checkpoint only. Route direct
schemas and the proposed primitive forms to the same normalized schema.

- Introduce `$deffeature` and `$refineprop` with the contract's placement,
  validation and source-location rules. Test primitive inputs without the
  prelude. Do not add a Python parser for the new grouped refinement syntax.
- Preserve all existing semantic checks. Establish the bounded accounting
  policy for mandatory lowering before changing the default parser.

**Exit:** direct and primitive fixtures agree on headers and error sites.
Unknown, duplicate, weakened and type-changing refinements fail. Record
the 127/128/129-schema comparison and realistic resource baselines. See
[CP5A validation](lizp-prelude-cp5a.md) for the evidence and handoff to CP5B.

### #5B GPT-6.2-Sol high: Implement and assess Lizp-written `deffeature`

With primitive semantics fixed, the work is syntax lowering and parity.
Replace the public Python parser, not the semantic backend.

- Split declaration structures and feature helpers into ordered prelude
  files only now. Parse `:include name` and `:include (name refinements...)`.
  Keep one ordered body of syntax, not separate lists that reorder
  calculations. Accept only `:include` at the public boundary.
- Lower to the reserved `$deffeature` primitive and retain explicit refinement
  provenance in the normalized declaration. An explicit refinement must
  match an inherited property; a typo must never create a new property.
  Preserve direct same-name `defprop` refinement for compatibility. Reject
  duplicates across both spellings. Keep `defprop` primitive.
- Python remains responsible for graph resolution, required/default rules,
  type stability, tightening bounds, captures and disabled instances. The
  prelude must not look up parent schemas or duplicate validation. Primitive
  mode exercises the same backend, not a second public parser.

**Exit:** run the complete acceptance pair, including erroneous refinements,
forward includes, unused cycles, disabled instances missing required inputs,
schema-local variables and cross-file editor navigation. Compare diagnostics,
header and package bytes, compile time, limit headroom and code complexity.
Decide whether the Lizp parser simplifies maintenance enough to retain it.

## Review, validation and stopping rule

For each checkpoint record the exact snapshot, commands, results, skipped
checks and unresolved findings. For a separately authorized delegated run,
use a read-only GPT-6.3-Astra review per checkpoint (`xhigh` for contract
and permission changes, `high` otherwise). Integrate only cleared snapshots;
rerun affected checks after integration. Use one final Grok 4.7 `xhigh`
review of the combined, validated scope, not one per phase.

Run the [host regression and independent static sample commands](../../../tests/README.md)
at baseline and after each checkpoint. Enable the optional LSP protocol
suite explicitly. At CP3 and CP5B also repeat the landed Kconfig adapter,
Zephyr module, standalone replay, incremental rebuild, QEMU logging variants
and `nrf52833dk/nrf52833` build checks. Compare actual buffer presence with
the baseline; a successful board build is not a physical run. Record exact
commands, exit status, failures and skipped checks.

Stop at CP5B. Retain the migration only if parity holds and the Lizp layer
simplifies maintenance. Otherwise keep the CP3 prelude usable independently
and document which later pieces justify retention.

## Independent follow-ups, not prerequisites

### #6 GPT-6.2-Sol xhigh: Static calculation functions

After CP4A, separately design reusable calculations in defaults, assertions
and `defconst`. This is a new evaluation context, not permission to invoke
the macro evaluator from static expressions. Resolve name collisions and
define purity, typing, capture and call bounds before implementation.
**Exit:** a `queue-storage` function agrees with the equivalent inline
calculation on results, overflow, signedness errors and Kconfig inputs.

### #7 GPT-6.2-Sol xhigh: Mutable host slots, only if needed

After CP5B, require a concrete parser example that benefits from mutation.
Aliasing and copying change value semantics. Specify accessor-only `setf`,
read-only inheritance, single evaluation and cycle/resource handling first.
**Exit:** demonstrate the benefit against the immutable parser and test
aliases, copies, forbidden writes and isolation across compilations.

Neither follow-up depends on the other. Moving control forms, behavior declarations or additional DSLs
requires a separate decision based on the experiment. No general modules,
runtime structures, Devicetree integration, new ISA, ABI or target allocation.
