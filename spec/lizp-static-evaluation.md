# Lizp static frontend and evaluation — Milestone 1 implementation

**Status:** implemented in the current checkout. The
[static language contract](lizp-static.md) defines source semantics and the
[C API contract](lizp-static-c-api.md) defines emitted macros. This document
records frontend, build-composition, checking and evaluation boundaries.

## Route and check inputs

- Select the backend by command, not by filename, a scan for particular
  forms, or successful parsing in another mode. The invocation is
  `lizpc SOURCE --emit static --out-dir DIR`. It takes one explicit Lizp
  source, optional `--tier`, `--kconfig` and prelude mode/revision flags, and does not accept `--trait`, `--behavior`,
  `--behavior-source`, `--vm-source`, `--declarations`, `--embedded-instance`,
  `--grant`, `--trusted-embedded` or `--trim-discarded-reloads`. Reject
  incompatible options before reading source. There is no implicit input
  discovery, inclusion, or output from another backend.
- Keep existing behavior, trait, machine, VM-access and raw input roles.
  Reject declarations outside the selected role; do not silently skip them.
  The only bridge is [direct behavior constants](lizp-static.md#6-narrow-behavior-constant-sharing):
  evaluate the literal top-level `defconst` declarations in order, before
  behavior lowering, using the restricted static scalar evaluator. Reject
  dotted reads and other forbidden constructs even on unselected paths in
  this route. Supply only typed immediate values to behavior name
  resolution, below behavior-local bindings in precedence; allocate no slot
  and do not run feature elaboration or emit a static header. This applies
  to behavior inputs, including an explicit preload behavior source, not
  trait, machine, access or raw fixture inputs.
- Share the bounded source loader and reader, syntax nodes, spans and
  canonical symbol spelling, and backend-neutral scalar types and checked
  arithmetic where their contracts agree. Share the CLI/check analysis
  path, including editor text overrides; checking does not write files.
  Keep static context checking, name resolution and selected-path
  evaluation separate from behavior expansion, resolution and lowering.
  Static file preparation expands opt-in user macros before Kconfig
  substitution, with one source-order definition environment for the
  ordered composition. It shares the bounded macro evaluator but uses a
  static operand walk. See the [static macro contract](lizp-static-metaprogramming.md).
  In particular, the existing `when`/`dotimes` macro rewrites introduce
  result forms and can drop a zero-trip body; they are not the static
  controls. Check static controls in their original syntax or use a
  normalization that preserves context, effects-only status and spans.
  Interpret `feat.label.member` only in static mode without changing
  reader tokenization or reserving `feat` in behaviors. See the maintained
  [frontend reference](../frontends/lizp/README.md#evaluation-and-typing).

### Compose static source in the build

For multiple static inputs, the build takes an **explicitly ordered** file
list and stages one inspectable `lizp_combined.lizp` before semantic
processing. A handwritten single file is still a valid input. The
evaluator receives exactly one logical source: no file search, new CLI
syntax, language-level inclusion, modules, overlays or behavior mixing.

Read each fragment as bounded UTF-8 with the shared reader. A fragment
must end between complete top-level forms: an unclosed list or an
unfinished reader prefix is an error in that file, not a request to
continue into the next. Preserve fragment text and insert one LF between
adjacent fragments, so neither tokens nor an end-of-file comment can
consume the next fragment. Enforce the single-source byte and syntax
budgets across the whole composition, including separators in the byte
count; do not give each fragment a fresh aggregate budget.

When replayed as one ordinary source, `lizp_combined.lizp` must have the
same ordered forms, evaluation result and header bytes (or corresponding
error) as the build invocation. File boundaries add no scope and do not
reset mutation. The build analysis retains an origin map from combined
text intervals to original filenames and offsets. Translate primary and
related spans back to the original files when that map is available;
standalone replay without it uses combined-file locations. The staging
reader reports malformed fragments at their original locations.

The build tracks the full ordered input list and its contents as
dependencies. Publish the combined file only after staging succeeds, and
publish the header only after validation and rendering succeed. Replace
each artifact atomically. A failed invocation fails the consuming build;
it must not treat a prior header as current or fall back to it. The editor
check path composes in memory with the same order, bounds and origin
mapping (using unsaved text overrides) and writes neither artifact.

## Check syntax, then represent source order

Check all written forms, including unused schemas and unselected bodies,
for syntax, purity, declaration context, lexical names and locally
decidable types. Splice direct declaration `progn` groups in place at
static top level and in schema and node bodies. This preserves lexical
order, source spans, and the written depth used by static checks. Do not splice `progn` in
operand or control-body slots. Resolve [schema inheritance](lizp-static.md#single-schema-inheritance)
before checking `:compatible` and property names, without running a schema:

1. **S3.1 — Register schemas.** Index literal `deffeature` names, parent
   names and member declarations in source order. Reject duplicate schemas.
2. **S3.2 — Resolve single inheritance.** Follow each `:include` edge to
   its parent, reusing completed schemas. Report an unknown parent at its
   use or a cycle with the closing edge and the chain of declarations.
   Resolve even unused chains. This pass needs no feature tree or values.
   Keep inherited properties in their original positions; append new ones
   in declaration order. Retain each attribute's declaring scope and span.
3. **S3.3 — Validate properties and assertions.** Check member conflicts,
   refinement types, requiredness and locally decidable constraints against
   the resolved schema. Defer value-dependent checks to instance evaluation.

Distinguish declaration checks from instance checks such as required assignments.
Use locally known type constraints without evaluating branch values or
resolving dormant dotted reads. Give each binding a fixed type handle
from its declaration or initializer, shared by every version of the
binding. Later uses and writes check against that type; they do not infer
or replace it. Keep pending type obligations separate from value edges.
An overridden default still receives local checks, not value evaluation.

An implementable schedule uses a graph of once-computed expressions plus
immutable binding versions. The following describes the needed ordering
and dependencies, not a required in-memory layout:

1. Walk each body in source order; evaluate operands and `let` initializers
   left to right. A read captures the current version; `setf` produces a
   new version after its right-hand side and returns the assigned value.
   Replacing a value dependency does not erase its fixed type obligation.
   For `let`, earlier initializer effects are visible to later
   initializers in the outer environment; the new bindings enter scope
   together. Each `dotimes` iteration binds a new `i32` index and passes
   updated outer versions to the next iteration. Discarding a result
   does not discard its selected evaluation or errors.
2. A control that can write state returns both its result (if any) and
   updated binding versions. Represent a conditional update as a selector
   over the versions from the possible paths, starting with the versions
   *after* evaluating the test. Include the test as a control dependency
   even if the selected arm leaves the old version in place or the two
   values are equal. Only merge bindings the control can write, using
   binding identities, not names. Apply the same rule to short-circuit
   operands. An unconditional later write replaces the version but
   does not cancel validation of earlier selected effects. Retain ordered,
   branch-gated roots for selected effects, assertions and discarded
   expressions so unrelated effects need not be forced to compute a
   captured value.
3. At `deffeature`, fill the schema's capture with the current top-level
   versions, even if an earlier feature names that schema. Finish the
   top-level walk before processing node bodies; they cannot write back
   to the enclosing scope. For each existing feature, prepare all
   final property handles before walking any schema body. An assignment
   uses the site's capture; a default or bound uses the environment at
   its own `defprop`, including the properties visible at that level and
   earlier bindings. All levels share the same handle for a refined
   property. Select the assignment, surviving default or absence **once**.
   Validate inherited and refining bounds separately from the value so
   a bound that reads the property need not create a value cycle.
4. Classify completeness from the presence of mandatory assignments,
   without forcing their values or consulting enablement. In a complete
   feature, walk the chain once from base to derived, in source order
   within each level. Each level keeps its own definition-site capture and
   fresh private state. Pass public constant handles, not private bindings,
   to subsequent levels and the instance body. Do not force a base
   calculation using intermediate defaults. In an incomplete feature,
   keep all levels' declaration names for lexical and conflict checks,
   but make bindings from the non-`defprop`
   forms unavailable and create no evaluation roots for those forms.
   Property expressions and the instance body still receive their usual
   environments; a selected read of an unavailable binding is an error,
   not a request to run the inactive calculation. Schema-private bindings
   are never visible in the instance body.
5. Walk instance and group bodies regardless of enablement. Process parent
   bodies before child bodies, capturing each child's enclosing versions
   at its declaration, not at the end of the parent's body. Captures are
   read-only; graph handles may be shared, but no mutable state is shared
   across evaluation scopes.

## Build the tree, then force selected value reads

Use the [existence and enablement rules](lizp-static.md#5-existence-and-enablement)
with two kinds of demand on the same dependency representation:

1. **Restricted demand:** Force the tests that select node declarations,
   then each existing node's own `:enabled` from its declaration capture
   (omitted means `nil`). Combine own flags with ancestor flags; the
   implicit root has no switch. Do not short-circuit the validation of a
   child's own flag. Check guard purity even when unselected. Follow
   selected operand, value and control dependencies through versions,
   properties and constants. On reaching a dotted value read, report a
   forbidden dependency *without looking up the label*. This also rejects
   a guard that would create its own dotted target. A short-circuited
   operand adds no dependency, but discarding a result or folding a
   redundant test cannot erase a selected dependency. Neither unrelated
   scalar work nor dotted type lookup is needed at this stage.
2. **Ordinary demand:** Use the finished tree, label index and public
   member tables. Reject an incomplete feature if effectively enabled;
   otherwise leave the schema calculation inactive. Validate supplied
   values, unsuperseded defaults and every declared bound on **all**
   existing features. Check bound types and bound ordering even for
   absent properties; compare values to bounds only when present. Force
   all remaining selected validation roots, including unused constants,
   effects and assertions in active schema calculations and in every
   instance or group body, plus pending type obligations. Dotted reads
   can now reach forward members. Distinguish a missing label, an
   unknown/non-public member, an absent property and an unavailable
   schema constant. Unselected declarations have no node, table or roots.

When a value is available but its fixed type is pending, restricted demand
can compute a provisional Boolean or exact mathematical integer. For the
allowed operations the result, **if valid**, does not vary with the
unresolved integer type: use mathematical arithmetic without wrapping,
truncating division toward zero, and use the explicit destination for a
cast. Reject an intermediate arithmetic result that fits neither `i32`
nor `u32` before retaining it, so arithmetic does not accumulate unbounded
integers. A direct cast of an integer literal retains the reader's literal
bound. Check the actual type when known. Carry
pending literal range, operand/result type, overflow and cast-warning
checks into ordinary validation. In particular, neither default an
expected-but-pending type to `i32` nor force the old value to get its type.
Resolve a selected member's type from its declaration when available,
without demanding the member's value for that purpose. A type obligation
that cannot establish a fixed type is a type diagnostic, not a fabricated
value cycle. Build just one candidate tree, not one per possible type.
Provisional tree decisions and flags cannot suppress these checks or
reach emission until their obligations pass.

Use a memoizing depth-first demand stack, with unseen, active and completed
states. Add an edge when an operand is demanded, not by scanning for all
dotted references. Suspend at a dependency, then resume with its result;
reuse a completed result and never replay source effects. An edge to an
active value on the demand stack identifies a cycle; a completed value
shared by two consumers does not. For `if`, `and` and `or`, demand the test
or left operands first and then only the needed continuation. Run restricted
demand before ordinary demand, and retain pending checks even on memoized
provisional results. A forward dependency is not itself an error or a
reason to retry an entire body.

For reproducible diagnostics, index schemas and then check written forms,
using source order in each pass. Elaborate one scope's body to obtain its
children, then visit their bodies in depth-first preorder, siblings in
declaration encounter order. Once the tree exists, demand own flags in
that preorder (regardless of parent flags). Then demand outstanding
validation roots in source order within each scope, starting with top
level and then using that same tree order (schema before instance at
each feature). At each feature check enabled omissions before its ordinary
roots; use property declaration order for per-property checks regardless
of option order. Visit operands in evaluation order. This host schedule
cannot substitute a later mutable value or force an unselected path.

## Limits, diagnostics and output

Retain reader limits on source bytes, token length, syntax nodes and
nesting, and the language's literal `dotimes` bound of 16. Also bound
**aggregate** elaboration and evaluation across the whole invocation, not
per schema or per instance. The implemented limits are bounded host-tool
safeguards, not measured performance or target resource requirements:

Macro expansion precedes these checks. It has
[local and aggregate allowances](lizp-static-metaprogramming.md#limits-and-compatibility-gates)
separate from semantic evaluation. The static file and body evaluators still
account for declaration groups and their written depth; a non-macro schema
does not use a rewrite.

| Budget | Implemented cap | Charge before exceeding the cap |
|---|---:|---|
| Existing nodes | 4,096 | Each feature or group, including disabled nodes and loop occurrences |
| Graph storage | 250,000 records | Each handle, dependency edge, binding version, capture entry, type obligation and validation root, including per-instance schema copies |
| Evaluation work | 1,000,000 steps | Each visited form/operand, template use, loop iteration, dependency visit and entry copied or examined; count cache hits too |
| Demand depth | 1,024 frames | Each outstanding graph demand; use an explicit stack, not Python recursion |

Apply the work, storage and explicit stack limits to parent traversal,
inherited member processing and per-instance calculations across the full
chain. Reusing a base must not grant each derived schema a fresh budget.
Charge any materialized speculative branches and snapshot/map copies for
their actual work and storage, not just the final selected graph. Use
bounded lookups and bounded stack space during construction as well as
demand. A short file with nested bounded loops or many instances of a
large schema can still exceed a budget. Share unchanged captures where
possible; sharing does not exempt traversal or per-instance work from
accounting. Budget exhaustion is a located diagnostic, not a truncated
configuration.

Keep original spans on expressions, binding versions and declaration
occurrences. For a cycle, locate the closing read and show the active
chain with member/binding names and read/declaration sites. For a forbidden
structural dependency, locate the guard or `:enabled` operand and identify
the chain through aliases, writes or selecting tests to the dotted read.
When a template is used repeatedly, include the schema span and the
instance declaration (and loop iteration if needed to distinguish it).
For duplicates, show both occurrences; for a budget failure, name the
budget and the source construct that exhausted it.

Only a fully validated result crosses into code generation: typed final
values, public presence, original identities, hierarchy and effective
enablement, in deterministic order with diagnostic origins. An incomplete
disabled node is present; its unavailable schema constants and absent
properties have no value export. No evaluator handles, captures or private
state cross that boundary. There are no overlays or overlay inputs in
Milestone 1; a future overlay design would have to resolve and validate
final values **before** this same boundary, not edit an emitted header.
The static backend emits only
`lizp_generated.h` after successful validation and emission checks. It
does not use behavior IR, packages, native catalogs, or BVM at runtime
or during evaluation. The ISA, core, verifier and target integration
remain unchanged.

## Scheduling traces

The snippets illustrate the evaluation schedule; the maintained frontend
tests exercise the corresponding rules.

```lisp
(deffeature small :include medium
  (defprop capacity u32 :default 8))
(deffeature medium :include base
  (defprop capacity u32 :max 32)
  (defconst bytes (* slots 4)))
(deffeature base
  (defprop capacity u32 :default 16 :max 64)
  (defconst slots capacity))
(feature queue :compatible small :label q :enabled t)
(assert (= feat.q.bytes 32))
```

Resolve `base` before `medium` before `small`, despite the reverse source
order. The base reads `8` from the final `capacity`, so `slots = 8` and
`bytes = 32`. An instance assignment of `33` violates the inherited
maximum of `32`. Changing `base` to extend `small` fails in S3.2 even if
the feature and assertion are removed.

```lisp
(defvar stamp 1)
(feature a :compatible demo :label a :value feat.b.size
  (defconst captured stamp)
  (defconst seen size))
(setf stamp 2)
(deffeature demo
  (defprop value i32 :default 0)
  (defvar n (+ stamp value))
  (setf n (+ n 1))
  (defconst size n))
(setf stamp 4)
(feature b :compatible demo :label b)
```

`b.size = 3` uses the schema capture `stamp = 2`, not the instantiation
capture `stamp = 4`. The forward read supplies `a.value = 3`, so
`a.size = a.seen = 6` after `a`'s own mutation. `a.captured = 1` comes
from the feature site even though the same schema is used in both nodes.
Both features are complete and disabled by default, so both schema
calculations run.

```lisp
(deffeature queue
  (defprop count i32 :required t :min 1)
  (defprop stride i32 :default 2)
  (assert (> count 0))
  (defconst size (* count stride)))
(feature-group parked
  (feature spare :compatible queue :label spare :enabled t
    (defconst saved-stride stride)
    (feature-group child :label child :enabled t)))
(feature full :compatible queue :label full :count 3)
```

`spare` and `child` exist but are disabled by `parked`'s default switch.
`spare.count` is absent, its bound still validates, and `spare.stride`
and `spare.saved-stride` are both `2`. The schema assertion does not run
for `spare` and `spare.size` is unavailable; a selected lexical or dotted
read of that constant fails. Complete `full` is also disabled, but its
schema calculation runs and `full.size = 6`. Enabling `parked` makes the
omission an error. Leaving `parked` disabled and supplying
`:count (/ 1 0)` also fails: a supplied input is checked, not treated as
an omission.

```lisp
(feature-group a :label a :enabled nil
  (defconst n (if nil feat.b.n 7)))
(feature-group b :label b
  (defconst n feat.a.n))
```

Both constants are `7`: the selected graph has `b.n` reading `a.n`,
but no reverse edge. Change the `if` test to `t` and demand reaches
`a.n -> b.n -> a.n`: an actual cycle, even without a C consumer.
Put `a` under `(when nil ...)` instead and `b` reads a missing label,
not a disabled member.

```lisp
(defvar gate t)
(when feat.future.flag (setf gate nil))
(feature-group parent :enabled nil
  (feature-group child :enabled gate))
(feature-group future :label future
  (defconst flag nil))
```

Invalid: `child`'s own `:enabled` depends on the version of `gate`
selected by a dotted test, even though that test would leave the old
value in place. A disabled parent cannot suppress the error. Using
`(when gate (feature-group child))` instead of the parent declaration
fails for the same dependency in structure. An unconditional
`(setf gate t)` immediately before either use makes that use independent
of the dotted test; the earlier `when` is still a validation root.
Without that overwrite, wrapping `future` itself in `when gate` reports
the same forbidden dependency before label lookup, not an absent-target
error or an attempt to solve a cycle.

```lisp
(defvar n feat.src.v)
(setf n (+ 2147483647 1))
(feature-group child :enabled (> n 0))
(feature-group src :label src
  (defconst v 0 :type u32))
```

Valid: `child`'s flag follows the new mathematical value `2147483648`,
not the original dotted value. The fixed `u32` type is confirmed later.
With `:type i32` instead, the selected addition fails checked overflow;
neither case is a structural dotted dependency. With `u32` retained,
changing `v`'s initializer to `n` is also valid: validating the old
version reads `src.v`, which reads the new version. Its type comes from
`v`'s annotation without adding a read of `v`'s value to the new version.
