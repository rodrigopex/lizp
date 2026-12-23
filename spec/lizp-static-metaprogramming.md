# Static Lizp metaprogramming contract

This document describes the implemented static macro language. Public
`deffeature` is a Lizp macro that lowers to the existing schema validator.
Static calculation functions and mutable slots are not supported.
This is a Common Lisp-inspired subset, not a Common Lisp implementation.
All examples below are static inputs. No behavior-language, package, C API
or BVM changes are implied.

## Who may define what?

| Static source | Call exported prelude macros | Define `defmacro` | Define `defun` / `defstruct` |
|---|---|---|---|
| `builtins` (default) | Yes | No | No |
| `templates` | Yes | One quasiquoted template | No |
| `programmable` | Yes | Restricted evaluator | Yes |
| Compiler prelude | Earlier exports | Restricted evaluator | Yes |

The tier is a compiler input, not a source declaration. `--no-prelude`
omits convenience macros such as `defproperties` without changing core
syntax (`deffeature`) or application macro permissions.
The static CLI and composition driver accept `--tier` and `--no-prelude`;
`bvm_lizp_static` accepts `TIER` and `NO_PRELUDE`.
In `templates`, only parameter references may be unquoted or spliced;
calling a helper in an unquote is not a template. A template may emit a
call to an exported macro. Recheck emitted definitions under the **caller's**
tier and declaration context, regardless of which macro emitted them.
Neither quoted syntax, a filename nor a generated name grants privileges.

Static `defun` is not a new way to compute a `defconst`. It defines a
helper callable **during macro evaluation only**. Likewise, constructors
and accessors are not static scalar operators. Reject their use directly
in a property default, guard, assertion or initializer. Behavior `defun`
retains its existing inlining and recursion restrictions.

## Bootstrap and visibility

1. Create fresh definition tables and counters for each analysis. Use a
   versioned compiler-owned list of paths relative to the distribution.
   The compiler loads `stdlib/schema.lizp` in every static mode and loads
   `stdlib/prelude.lizp` when the convenience prelude is enabled. No directory
   scan, application search path, environment override or native import.
2. Accept only literal compile-time definitions in these files, not
   application declarations or top-level evaluations. Bootstrap with the
   reader and evaluator primitives alone. A missing, malformed or duplicate
   definition shape or parameter list fails during bootstrap; never fall back
   to an older parser. Macro bodies are interpreted only when called, and
   evaluator errors are diagnosed at that invocation.
3. Core macros export `deffeature`; the convenience prelude exports
   `defproperties`. Exported macros
   close over private helpers and structure operations; application definitions
   cannot call or replace those bindings. Private names do not occupy the
   application namespace. Public macros and primitive operators cannot be
   shadowed. Keep the same reserved public names in primitive test mode.
4. Process the ordered application composition once. `defmacro`, `defun`
   and `defstruct` are legal only at static top level, including spliced
   declaration `progn`. Install each definition before processing the next
   form. Do not hoist definitions, even across files. Macro expansion results
   are reprocessed at the call site. Forward **schema** references are
   still resolved after expansion.

`$deffeature` and `$refineprop` are reserved static operators:
the [reader](../frontends/lizp/reader.py) accepts `$` but not `%`. They
are internal, not privileged: direct and generated forms undergo identical
validation:

```lisp
($deffeature child :include base
  ($refineprop inherited-size u32 :default 4096 :min 64)
  (defprop new-size u32 :default 16))
```

`$deffeature` is a direct top-level declaration; `:include` takes one
literal parent name, not a list. Both schema forms reject `:extends`.
`$refineprop` has the same type/option
syntax as `defprop` and is legal only in a direct schema member sequence.
It must match a property in the parent chain, never a constant, private
variable or new property. Both spellings use the same member index,
inheritance checks and body ordering. The explicit refinement marker and
written spans are retained in the parsed property declaration; resolution
retains links to the previous refinement and original property. The public
macro accepts grouped includes and lowers each row to `$refineprop` before
validation. Both schema forms are available with `--no-prelude`.

Record the effective tier, prelude mode and prelude revision for replay.
Include ordered file contents in invalidation along with source and snapshot
changes. A record cannot select arbitrary prelude paths. A revision mismatch
requires regeneration, not silent analysis with different definitions.
CLI, editor and build must agree; checking does not write generated files.
See the [command record format](lizp-commands-v1.md#build-side-static-compositions).
The source distribution must ship both static macro files next to the
frontend code. The revision hashes length-framed raw bytes under the
`lizp-static-prelude-v1` manifest identifier. Prelude text is not part of
the staged application.

## Kconfig boundary

Apply expansion at the shared `prepare_static_forms` boundary for both
single files and ordered compositions, before `substitute_kconfig`. A macro
that discards an argument containing `kconfig.UNKNOWN` emits no reference.
In contrast, a macro that emits `(if nil kconfig.UNKNOWN t)` must report
the unknown symbol: static selection still follows substitution. Keep the
exact suffix spelling even when the macro body, not its caller, supplied it.

Treat `$deffeature` and `$refineprop` like their public schema and property
counterparts when identifying expression positions. In particular, substitute
in a refinement's `:default`, never in the included schema name. Test both
compiler entry points and the editor's separate incomplete-input completion
path; completion must not execute an unfinished macro call.

## Calls, names and syntax

Macro names are unqualified. Generated `gensym` identities can be used in local
bindings and assignments, but cannot be names of schemas, nodes, properties,
macros or exported bindings. Quoted syntax and literal slots are not visited
as calls. Generated definitions and declaration groups are reprocessed at
their use site; controls are not rewritten.

Programmable macros can call compile-time helpers and syntax operations:

```lisp
(defun property-form (slot)
  (cons 'defprop slot))

(defmacro one-property (slot)
  (property-form slot))
```

`(one-property (capacity u32 :default 8))` in a schema returns syntax
`(defprop capacity u32 :default 8)`. The helper never evaluates `capacity`.

- `defun` takes a name, distinct required positional parameters and one
  body expression. No optional arguments, rest parameters or first-class
  functions initially. `defmacro` retains `&rest` / `&body` and receives
  unevaluated syntax. Evaluate helper arguments once, left to right.
- Bind helper names lexically at definition, including self for bounded
  recursion. No caller locals, later definitions, static bindings, schema
  members or snapshot access. Use `labels` for local mutual recursion.
  An unresolved helper call cannot be repaired by a later declaration.
- Use reader-canonical identifiers. Reject duplicate definitions and
  collisions between macros, helpers, structure names and generated
  operations in the same definition table. Check the entire generated
  family before installing any of it. Value parameters are lexical and
  distinct from operator names. No new global behavior reservations.
- Preserve syntax objects and spans, not printed text. `gensym` creates
  fresh identity, not a guessed spelling. `symbolp` accepts ordinary,
  keyword and fresh symbols plus `t`, `nil` and the empty list. `keywordp`
  recognizes colon-prefixed symbols only; `consp` recognizes nonempty
  syntax lists. Symbol `eq` compares canonical names or fresh identity;
  `nil` and `()` compare equal. Reject nonsymbol operands. Do not equate
  integer zero with `nil`. These are evaluator rules, not static casts.
- `(error offending-syntax "literal message")` aborts expansion at the
  supplied syntax with the macro call trace. Escape control characters and
  bound the rendered message as for assertion messages. If the offending
  syntax is prelude-owned, report the application call and retain the
  original span as related information. Preserve both locations on duplicate
  definitions. No arbitrary host calls, I/O or source evaluation.

## Host structures

```lisp
(defstruct declaration
  (name nil :type symbol :read-only t))

(defstruct (feature-definition (:include declaration (name 'anonymous)))
  (body nil :type list))

(defun lower-feature (definition)
  (cons '$deffeature
        (cons (declaration-name definition)
              (feature-definition-body definition))))

(defmacro simple-feature (name &body forms)
  (lower-feature (make-feature-definition :name name :body forms)))
```

This example deliberately omits include parsing. It demonstrates that a
parent accessor accepts a descendant and that the macro returns only syntax.
The emitted `$deffeature` uses the internal schema primitive.

| Construct | Initial rule |
|---|---|
| Name | Bare name or `(name (:include earlier-type override*))`; one parent only |
| Slot | Bare name or `(name [initform [:type type] [:read-only boolean]])`; absent initform is `nil` |
| Override | `(inherited-slot initform)` only; no new slot, type change or duplicate |
| Types | Omitted means unrestricted evaluator value; `symbol` and `list` use the host rules above; `list` accepts `nil` and proper syntax lists |
| Constructor | `make-name` with literal keyword/value pairs for inherited and local slots |
| Predicate | `name-p` accepts any value, true for this type and descendants only |
| Accessors | `name-slot` for all visible slots; reject unrelated receivers |
| Copier | `copy-name` accepts this type or descendants; shallow copy preserves concrete type and slot values |

Reject unsupported options, duplicate slots (including inherited ones),
unknown parents and malformed declarations even when unused. Reject unknown,
odd or duplicate constructor arguments before evaluating values. Evaluate
supplied values once in written order, then omitted initforms once per
construction in inherited-first slot order. An override retains its slot's
position. Initforms use the definition environment, not other slots or the
caller's bindings. A default sees earlier definitions, not its own
structure's operation family; an inherited default retains its original
scope and an override uses the including definition's scope. Check the
selected value, not a skipped default. The second slot element is always a
positional initform: write `(slot nil :type list)` to attach options to the
`nil` default. Type and slot names are unqualified identifiers, and generated
operation names must fit the reader's token-length limit.

**Immutable first.** `:read-only` accepts literal `t` or `nil` and records
the declaration; neither spelling enables a writer in this subset. Reject
accessor `setf` even on a copy. This does not restrict static `setf` on
`defvar`.
Keep structure values in evaluator bindings, helper arguments/results and
unrestricted slots. Syntax-list operations, quasiquote insertion and macro
results must reject structure values rather than serialize them. No structure
identity or mutable state crosses compilations.

## Limits and compatibility gates

Static macro expansion has two cumulative budgets. A fresh **local** budget
starts when the syntax walker invokes a macro without an active expansion.
It stays active until the walker finishes that result, including generated
siblings, forwarded arguments, helper calls and subsequent rewrites.
No dispatch within that walk renews it. The next independent root receives
a fresh local budget. The **aggregate** budget covers the entire application
compilation, including ordered fragments.

| Resource | Local, with `S` = max(0, outermost call nodes − 256) | Aggregate for `N` written AST nodes |
|---|---:|---:|
| Rewrites | min(32,000, 128 + `S`) | min(32,000, 128 + `N`) |
| Work | min(2,000,000, 64,000 + 32 × `S`) | min(2,000,000, 64,000 + 32 × `N`) |
| Value allocation units | min(2,000,000, 64,000 + 32 × `S`) | min(2,000,000, 64,000 + 32 × `N`) |

Count `N` once before expansion, including all written definitions and
fragments but excluding comments, prelude and generated syntax. Determine
`S` once, before expanding the outermost written call. Generated syntax
never grows either allowance. Each dispatch, including core `deffeature`
and prelude calls, uses one rewrite. The `$deffeature` primitive does not
dispatch macros. There are no budget exceptions based on the macro name
or declaration. Core syntax lowering preserves written diagnostic locations
without adding a trace frame for the internal implementation.

Work includes evaluator and quasiquote steps, operand and scope processing,
generated-placement marking and structure-definition processing. A written
structure declaration charges only aggregate work; one processed inside an
expansion also charges that root. Value units count list shells and slots,
new atoms, records (one plus one per slot, including shallow copies),
materialized output placements and copied expansion trace entries. Sharing
an immutable subtree in the evaluator does not recursively re-charge its
payload. Emitting it twice creates two placed copies for source attribution;
both count. These are cumulative allocation units, not peak live objects
or bytes; finishing an expansion does not refund aggregate units.

The 100,000-node bounds on written input, each intermediate syntax tree,
and the combined final AST are independent. An intermediate rewrite that
is discarded does not use retained AST capacity. Generated syntax still
obeys depth 128; the evaluator still has recursion limit 64. Semantic graph
limits and all behavior macro limits are unchanged. When macro budgets run
out, the diagnostic identifies the local or aggregate resource at the
outermost application call, with the failing location if different.
Static evaluation preserves the warnings it would otherwise emit, but
renders only the first 4,096 expansion trace frames across all warnings in
one invocation and reports omitted frame counts. Errors retain full traces.

Bootstrap remains separate: at most 8,192 bytes, 512 nodes and depth 32,
one literal `deffeature` definition and, with the convenience prelude,
one literal `defproperties` definition. Private `defun` and `defstruct`
definitions are allowed. The shipped `defproperties` accepts 19 simple rows
per group under the default recursion limit. Use multiple groups or
primitive `defprop` forms for wider bodies.

`mapcar` applies a quoted, lexically visible unary `defun` to each element
of a syntax list in order. It charges work and output slots and does not
stack evaluator frames across elements. The ordinary local and aggregate
budgets apply to the core schema macro; there is no schema exception.
Regression tests exercise 12,000 independent schemas and 2,000 properties
and refinements against equivalent primitive forms.

Required paired CLI/editor cases: all tiers with prelude on/off; a template
attempting computed unquote; generated forbidden definitions; private-helper
name capture; malformed prelude; cross-file use before definition; recursive
exhaustion; duplicate generated names; overridden and skipped defaults;
structure escape; repeated analyses with different Kconfig snapshots.
Compare direct and expanded headers, diagnostic locations and unchanged
behavior bytes using the [host validation suite](../tests/README.md).
