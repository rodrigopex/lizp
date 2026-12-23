# Lizp static language

**Status:** sections 1–7 describe the implemented Milestone 1 backend,
extended by [static strings (CP2)](#static-strings-cp2),
[format](#format-cp3), [assertion messages (CP3)](#assertion-messages-cp3)
and [resolved Kconfig expressions (CP4)](#resolved-kconfig-expressions-cp4).
This is not a claim that static support shipped in v0.1.0.
See the [frontend reference](../frontends/lizp/README.md) for the current CLI and the
[roadmap](lizp-static-roadmap.md) for checkpoint gates.
The [editor checks](lizp-commands-v1.md#editor-analysis) use these same
static rules without generating artifacts.
See the [evaluation schedule](lizp-static-evaluation.md) and the
[generated C API](lizp-static-c-api.md) for the other parts of the contract.

## 1. Scope and decision status

Agreed direction:

- `lizpc --emit static` is a standalone host-only backend, independent of BVM,
  Zephyr and Zephlets. Its target output is `lizp_generated.h`: preprocessor
  macros only, no runtime objects, storage, initialization or enablement.
- Scalars retain maintained Lizp `bool`, `i32`, `u32` semantics. `string`
  is a static-only value type.
- Top-level static `defvar` is mutable compilation-only state. Behavior
  `defvar` retains its existing persistent-state meaning.
- `defconst` is immutable and automatically exported by scope. Top-level
  constants use `LZ_CONST` / `LZ_CONST_EXISTS`; feature and group constants
  use `LZ_FEAT_CONST` / `LZ_FEAT_CONST_EXISTS`, with `LZ_FEAT_LABEL` lookup.
- `feat.label.member` reads public properties **and** constants.
  `:enabled` takes a Boolean expression and defaults to `nil` on features
  and groups; the implicit root has no switch. `:status` is not supported.
- Schemas support single inheritance through `:include`.
  A `feature` selects its schema with `:compatible`, never another instance.
- [C counts and iteration](lizp-static-c-api.md#count-and-iteration-by-schema)
  match only the exact `:compatible` schema, not its ancestors.
- Mandatory properties are required only on effectively enabled features.
- Behaviors may consume global scalar constants through a narrow explicit
  route, not through general mixed-source backend routing.

The rules below are the implemented static-language contract. Historical
documents under `experimental/history/` are background only and are not
authoritative for the current backend.

Excluded from Milestone 1: strings, arrays, user enums, typed references or
`&` syntax, overlays, multiple or instance inheritance, schema-generated
children, general source inclusion, runtime toggles, native calls, platform
integration and automatic C instantiation.
No graph-query language, user functions or user-defined macros are added here.

## 2. Forms and declaration contexts

Identifiers are case-insensitive, as in maintained Lizp. Schema names may be
qualified (`messaging.queue`). Feature/group names, labels, local bindings and
public member names are single identifiers without dots or a leading colon.
`feat` is reserved for public access only in static contexts; existing
behavior names and locals named `feat` remain legal. Declaration keywords are contextual:
ordinary behavior identifiers such as `setup`, `policies` and `application`
do not become special forms.

Practical grammar (`*` means repetition, `?` optional; square brackets below
are grammar notation, not source syntax):

```text
type       := bool | i32 | u32
binding    := (defvar name expr [:type type])
constant   := (defconst name expr [:type type])
property   := (defprop name type
                [:required t | :default expr] [:min expr] [:max expr])
refinement := (name type [:required t | :default expr] [:min expr] [:max expr])
parent     := qualified-name | (qualified-name refinement*)
schema     := (deffeature qualified-name [:include parent] schema-form*)
instance   := (feature name :compatible qualified-name
                [:label label] [:enabled expr] (:property expr)* node-form*)
group      := (feature-group name [:label label] [:enabled expr] node-form*)
assertion  := (assert expr)
decl-group := (progn declaration-sequence-form*)
control    := (progn form*) | (when expr form*)
            | (if expr form [form]) | (let ((name expr)*) form*)
            | (dotimes (name integer-literal) form*)
```

The `(:property expr)*` notation means keyword/value pairs such as
`:capacity 16`, **without** parentheses around each pair. Options precede
body forms; order among options is immaterial. Duplicate/unknown options
are errors. `:compatible` is exactly one literal schema name, never an
expression; labels and declaration names are literal identifiers.
Omitting `:enabled` on either node form is equivalent to `:enabled nil`.

At static top level and in schema and node bodies, a direct `(progn ...)`
splices its contents in place: no new scope, node, or value is introduced.
Groups may be nested or empty. The resulting forms must be legal in the
same sequence; a group cannot supply header options or make `deffeature`
legal outside the top level. Elsewhere, including operands and the bodies
of `if`, `when`, `let` and `dotimes`, `progn` remains a control form and
keeps the ordinary expression and placement rules.

The static prelude's `(defproperties (name type options...) ...)` expands
into a `progn` of `defprop` forms in written order. Use it in schema bodies;
groups may be empty or mixed with direct declarations. Expansion adds no
scope and cannot put a property where `defprop` is illegal.

| Form | Static top level | Schema body | Feature/group body | Control body |
|---|---|---|---|---|
| `deffeature` | Yes | No | No | No |
| `defprop` | No | Yes | No | No |
| `feature`, `feature-group` | Yes | No | Yes | In top/node contexts only |
| `defvar`, `defconst` | Yes | Yes | Yes | No |
| `defmacro` (opt-in macro tier) | Yes | No | No | No |
| `assert`, `setf`, scalar/control expressions | Yes | Yes | Yes | Yes |
| Behavior, VM, native/import declarations | No | No | No | No |

Controls preserve their enclosing context restrictions. In particular, a
`let`, conditional or loop cannot hide a schema, property or binding
declaration. Node declarations under a control belong to the surrounding
tree parent, not to an extra synthetic node. A loop emitting the same
feature name more than once is a duplicate-name error; there are no
computed declaration names. Behaviors continue to use their existing
grammar, not this matrix.

For source-defined static macros, the [tier and expansion contract](lizp-static-metaprogramming.md)
applies before this grammar. It does not introduce definitions in control
bodies or turn literal positions into expressions.

## 3. Schemas, instances and visibility

`deffeature` defines a literal schema template, not an instance or export.
Schemas may be named before their definition by `:compatible`; undefined
schemas are errors. A feature must select a schema. A `feature-group` is an
untyped hierarchy container: no `:compatible` or property assignments.
Features and groups may contain explicitly written features/groups.

Each `defprop` declares or refines an immutable typed public member. The
option names `compatible`, `label`, `enabled` and `status` are
reserved and cannot be public member names. `include` is not reserved:
if the selected schema defines a property named `include`, a feature
can assign it with `:include expr`. With neither `:required t`
nor `:default` after inheritance, the property is optional and remains **absent**
if not supplied; it does not become zero or `nil`. The two options are
mutually exclusive; `:required nil` is not an alternative spelling.
Instance assignments override defaults, not other assignments.
Unknown properties and repeated assignments are errors. Required-property
omissions are checked against effective enablement (section 5).
`:min` and `:max` are inclusive, same-type integer bounds;
Boolean bounds and `min > max` are errors. Defaults, assignments and
constraints must type-check; present values must satisfy both bounds. An
absent property has a declared type but no readable value: reading it is an
error. No optional-value expression type is introduced.

Properties and constants share one public namespace per instance; a schema
property, schema constant and instance constant cannot reuse a name.
Schema bodies may declare private `defvar` bindings and exported `defconst`
bindings; each active schema calculation (section 5) has independent
bindings and evaluation.
An instance body may add constants and private variables, not properties.
Groups may declare constants and private variables. Private variables
cannot conflict with public names in the same node and are never dotted
members or C exports.

Lexical reads resolve innermost `let`/loop bindings, then earlier bindings
in the current body, then enclosing lexical bindings. A schema body also
sees all its property bindings, irrespective of `defprop` order, and
captures the top-level environment at `deffeature`. It does not see the
instantiation site's private variables. Instance option expressions and
instance bodies capture their enclosing lexical environment at `feature`;
the body additionally sees its resolved properties and schema constants,
but not schema private variables. Child declarations capture their
enclosing body's environment at their declaration. Inner locals may shadow
outer names; duplicate bindings within one lexical scope are errors.
`setf` may update only mutable bindings owned by the current evaluation
scope: top-level variables at top level, node-private variables within
that node, and active `let`/loop locals. Enclosing captured bindings are
read-only. One instance or child must never mutate another's state.

Names are unique among existing siblings, across features and groups.
Every public label is explicit (`:label`); there is no implicit label from
the feature name. Labels are globally unique among existing nodes,
including disabled nodes. Unlabeled nodes still exist in the tree and
affect descendant enablement, but have no label lookup. A member read
`feat.events.storage-size` requires the label `events` and a present public
member. There is no implicit hierarchical path traversal or private access.
Reads of present public members on disabled nodes are allowed.

### Single schema inheritance

`:include` selects one literal parent schema immediately after the schema
name. Write the parent name alone, or use a list whose first item is the
parent name and whose remaining items are explicit refinement rows. The
parent may be declared later or itself include a schema.
Old `:extends` headers are rejected; replace them with `:include`.
Repeating `:include` is an error. Reject unknown parents and inheritance
cycles, even for unused schemas. A schema chain
describes **one** feature, not a parent node or a set of extra instances.
It has no effect on labels, tree ancestry or `:enabled`.

```lisp
(deffeature network.interface
  (defprop rx-buffer-size u32 :default 2048 :min 16)
  (defprop tx-buffer-size u32 :default 2048)
  (defconst total-buffer-size (+ rx-buffer-size tx-buffer-size)))

(deffeature network.ethernet
  :include (network.interface (rx-buffer-size u32 :default 4096 :min 64))
  (defprop mtu u32 :default 1500))

(feature ethernet :compatible network.ethernet :label eth :enabled t
  :tx-buffer-size 1024)
(assert (= feat.eth.total-buffer-size 5120))
```

The inherited calculation sees the derived default `4096` and the instance
assignment `1024`. Instantiating `network.interface` directly still uses its
own defaults. The implemented refinement rules are:

- A derived schema can add properties and constants. It can refine an
  inherited property once per level with a same-type `defprop` or an
  explicit row inside `:include`. An explicit row cannot introduce a new
  property. It cannot remove a property, replace a constant or change a
  member's kind.
- Omitted attributes carry forward. The nearest default wins unless the
  instance supplies a value. `:required t` makes an optional or defaulted
  input mandatory and removes any inherited default. A required input
  cannot acquire a default or become optional again.
- Bounds may only tighten. A new minimum must be at least the inherited
  minimum and a new maximum at most the inherited maximum. Validate each
  refinement and reject an empty range, even if the property is absent.
- Each level sees inherited properties and constants plus its own lexical
  scope. Private `defvar` bindings stay local to the declaring schema.
  Derived names cannot change the meaning of an ancestor's expressions.
  An inherited property read always uses the final instance value.

Section 5 applies to the **whole** resolved schema. A disabled instance
missing a required input from any level skips all levels' schema calculations.
Its instance body and children still follow the ordinary rules.

## 4. Expressions, captures and determinism

Available scalar operations are literals, lexical/public member reads,
`bool` operations `and`, `or`, `not`, binary integer `+`, `-`, `*`, `/`,
integer comparisons `=`, `/=`, `<`, `<=`, `>`, `>=`, integer casts
`i32`/`u32`, and the controls above. `setf` returns the assigned scalar.
`assert` requires `bool`, returns no value and fails compilation on `nil`.
It is a static assertion, not a generated runtime check.

The maintained [scalar rules](../frontends/lizp/README.md#evaluation-and-typing)
apply: literals take an expected integer type or default to `i32`; typed
integer operands must match, Booleans are strict, arithmetic is checked,
division truncates toward zero, explicit integer casts retain low 32 bits
and warn on potential loss. No implicit `i32`/`u32` or Boolean conversion.
Overflow, zero division and failed assertions during static evaluation are
compilation errors. Host integer width must not affect results.

`let` evaluates initializers left to right in the outer environment before
introducing all bindings together. `progn` sequences forms. `if` and `when`
require `bool`; value-producing `if` branches have the same type; a missing
else is effects-only. `and`/`or` short-circuit. `dotimes` retains the
maintained literal bound 0–16, binding an `i32` index from zero to bound
minus one; it returns no value. Pure value-producing `if`, `let` and
`progn` may serve as scalar initializers. A pure expression must contain
no `setf`, assertion or node/binding declaration anywhere, including inside
an unselected branch; `let` bindings are the exception. Effects-only forms
(`when`, `dotimes`, two-arm `if`, assertions and declarations) cannot
provide scalar values. Structural guards and `:enabled` must be pure.
No unbounded loops or recursion exist.

To separate mutable source order from forward public dependencies:

1. Ordinary lexical names must already be bound, except the schema property
   bindings described above. An earlier constant is visible even if its
   value depends on a forward dotted read.
2. Every deferred expression, including assertions and declaration
   operands, captures immutable value snapshots of visible mutable
   bindings at that source position, not live cells. A snapshot may retain
   unresolved pure dependencies; later writes cannot change it. Schema
   captures happen at schema definition, not instantiation. Constants never
   change after declaration.
3. Property defaults/assignments, bounds, `defconst` initializers and
   assertions may read forward dotted members. Their expressions are pure:
   no `setf` anywhere inside them. An earlier constant can carry the same
   dependency transitively. Cycles among actually selected value reads are
   errors even if no C consumer requests the values. Unselected branches,
   short-circuited operands and overridden defaults create no value edges.
4. Structural conditions (controls containing node declarations) and
   `:enabled` must resolve without dotted dependencies. This restriction
   covers their complete value and control dependencies: constants, local
   aliases, property values, previous writes and guards deciding whether
   those writes occur. This also forbids a cycle in which a dotted target
   would be created by the very decision that reads it. A dependency
   violation is an error, not a reason to reorder mutation or guess a value.
   Private calculations may depend on dotted values, including through
   properties, provided they do not influence structure or enablement.
   `defvar` initializers are pure. `setf` may occur in ordinary scalar
   controls, not inside deferred pure expressions; its result and subsequent
   snapshots retain all such dependencies.
5. Active schema calculations evaluate independently; their constants
   become available before that instance's body. Body effects run in
   source order. Captured values and public dependency results must be
   identical under any internal evaluation schedule. No time, randomness,
   environment lookup, file access or arbitrary host evaluation is exposed.

All branches, including unselected ones, are checked for syntax, allowed
declaration context, lexical names and locally decidable scalar types.
Dotted lookup and target-dependent type checks apply only on selected
paths. Only selected paths perform effects or raise evaluation errors
such as division by zero. An unused constant in an active body is still
evaluated and validated. Uninstantiated schemas and inactive schema
calculations receive the same locally decidable checks. Instance-dependent
checks follow the evaluation rules in section 5; these checks must not
invent instances.
These selected-path rules apply to static evaluation only, not existing
behavior checking, which can diagnose constant arithmetic in unreachable
behavior expressions.

## 5. Existence and enablement

`:enabled` defaults to `nil` on features and groups. A node's effective
enablement is Boolean AND of its own value and every enclosing feature or
group's value. The implicit root has no switch and adds no condition.
Every existing node's own `:enabled` is evaluated and validated even under
a disabled parent; ancestor AND must not suppress an error in that expression.
There is no runtime enablement or permission implied by this value.

An existing feature is *incomplete* if at least one `:required t` property
has no assignment. This is a check on the options, not their values: an
invalid supplied expression is not an omission. An effectively enabled
incomplete feature is an error. An effectively disabled incomplete feature
keeps its identity, properties, instance body and children, but its schema's
non-`defprop` forms (private state, constants, assertions and other scalar
forms) do not evaluate. They still receive local static checks, including
declaration and name checks; their declared bindings keep the normal
conflict rules.
Their schema constants have no value: an instance-body lexical read or an
outside dotted read of such a constant is an error when evaluated. A complete
feature evaluates its schema calculation even when disabled. Instance and
group bodies evaluate normally regardless of effective enablement.

All existing features validate property declarations and evaluate supplied
assignments, defaults for unassigned properties, and all declared bounds,
even for absent properties. Value-to-bound comparisons apply only to present
values; bound types and `min <= max` (when both are declared) still apply.
Overridden defaults receive local checks but are not evaluated. An evaluated
property expression that reads an absent property or unavailable constant is
an error, including when an input depends on an omitted mandatory property.
No value is substituted. Incompleteness does not suspend these property checks
or the structural checks.

An unselected conditional node declaration creates **no node**, label or
exports. It does not trigger required-property or instance-value validation.
An ordinary dotted read of an absent node/member is an error; disabling a
node does not make such a read valid. A conditionally absent node does not
participate in sibling or label uniqueness. There are no language-level
existence predicates in this milestone.

Exports must preserve presence separately from enablement: a disabled
existing node exports present properties and available public constants.
Omitted properties and inactive schema constants have no value export;
`LZ_FEAT_CONST_EXISTS` is false for an inactive schema constant. Constant
existence means an available value, not truthiness (`nil` and zero are present).
C identifier encoding, collision rejection, property/enablement query
macros and deterministic iteration order are part of the implemented C
contract. They do not merge distinct source identities or discard disabled
nodes.

## 6. Narrow behavior constant sharing

The implemented route allows a behavior input to contain direct top-level scalar
`defconst` declarations before its behavior declarations. These constants
must depend only on earlier such constants, scalar literals and pure scalar
operations, including pure value-producing controls; no features, dotted
reads, top-level `defvar` or structural/effects-only controls. Shared
constant evaluation uses the selected-path static rules above; behavior
expressions retain their existing checking rules.
They are visible by ordinary lexical name in behavior expressions and
constant persistent-state initializers, without allocating runtime slots.
They cannot be assigned by `setf` or redeclared in the same scope.
Existing behavior-local names retain their lexical precedence.

This is the only supported mixed input exception. `--emit static` rejects
behavior/VM declarations rather than ignoring them; behavior modes reject
static schemas, nodes and mutable top-level configuration. Selecting the
behavior backend does not implicitly generate `lizp_generated.h`.
General source routing and inclusion remain later work.

## 7. Examples and required outcomes

Complete static input (no `import std` or native binding required):

```lisp
(deffeature messaging.queue
  (defprop capacity u32 :required t :min 1)
  (defprop item-size u32 :required t :min 1)
  (defprop double-buffer bool :default nil)
  (defprop watermark u32)
  (defvar size (* capacity item-size) :type u32)
  (when double-buffer
    (setf size (* size 2)))
  (defconst storage-size size :type u32))

(feature events :compatible messaging.queue :label events :enabled t
  :capacity 16 :item-size 32 :double-buffer t)
(feature commands :compatible messaging.queue :label commands :enabled t
  :capacity 8 :item-size 16)
(defconst application-memory
  (+ feat.events.storage-size feat.commands.storage-size) :type u32)
(assert (= application-memory 1152))

(feature-group diagnostics
  (feature debug :compatible messaging.queue :label debug :enabled t
    :capacity 1 :item-size 4))
(feature spare :compatible messaging.queue :label spare :capacity 2
  (defconst slot-count capacity :type u32))
(when nil
  (feature trace :compatible messaging.queue :label trace))
```

Outcomes: `events` and `commands` are enabled, with storage sizes 1024 and 128;
global `application-memory = 1152`, all `u32`. Each instance has its own
private `size` when its schema calculation runs; no C export or storage is
created for it. `watermark` is absent, not zero. `debug` exists with storage
size 4 but is effectively disabled by its group, whose switch defaults to
`nil`. `spare` exists and is disabled by default; it omits `item-size`, so
the schema calculation that would use it does not run. `spare.capacity`
and `spare.slot-count` are both 2, but `spare.storage-size` has no export.
`trace` is absent entirely. Schema constants export per instance when
available, not as schema-global constants.

Additional independent fragments (schema prerequisites stated explicitly):

```lisp
(defvar count 1)
(defconst first count)
(setf count 2)
(defconst second count)
(let ((total 0))
  (dotimes (i 3) (setf total (+ total i)))
  (assert (= total 3)))
;; first = 1, second = 2; count and total have no C exports.
```

Assertions also capture source-position values: `(defvar x 1)`,
`(assert (= x feat.g.v))`, `(setf x 2)`, then
`(feature-group g :label g (defconst v 1))` passes; the assertion observes
`x = 1`, not its later value.

```lisp
(defconst total (+ feat.later.storage-size (u32 1)) :type u32)
;; With messaging.queue defined as above:
(feature later :compatible messaging.queue :label later
  :capacity feat.upstream.capacity :item-size 4)
(feature upstream :compatible messaging.queue :label upstream
  :capacity 2 :item-size 1)
;; Forward property input and private size calculation are valid: total = 9.
```

An indirect structural dependency is also invalid:

```lisp
(defvar gate nil)
(when feat.future.flag (setf gate t))
(when gate (feature-group selected))
(feature-group future :label future (defconst flag t))
;; Error: structure depends on a dotted guard through a previous write,
;; not on a missing target or a type error.
```

| Invalid input or change | Required outcome |
|---|---|
| `(setf first 7)` after the capture example | Error: immutable constant |
| `(defconst n (+ (u32 1) (i32 2)))` | Error: mixed operand types |
| `(assert 1)` or `:enabled 1` | Error: expected `bool` |
| `(defconst n (+ u32.max 1))` | Error: checked overflow |
| `(defconst n (/ 1 0))` | Error: division by zero |
| `(defconst n (setf count 3))` | Error: impure initializer |
| `events` above with `:capacity 0` or no `:capacity` | Error: bound or required property |
| `spare` above with `:enabled t` | Error: required `item-size` omitted |
| `spare` above with `:capacity 0` | Error: supplied `capacity` violates its bound even when disabled and incomplete |
| Add `(defprop limit u32 :default item-size)` or give `capacity` a `:max item-size` bound | Error: the default or bound reads an omitted property on `spare` |
| `(defconst n feat.events.watermark)` | Error: absent optional value |
| `(defconst n feat.events.size)` | Error: private member |
| A second label `events`, or instance constant `capacity` | Error: duplicate public identity/member |
| A feature without `:compatible`, or with `:status nil` | Error: missing schema or unsupported option |
| `(deffeature copy :extends network.ethernet)` | Error: unknown schema option `:extends`; use `:include` |
| `(deffeature a :include b)` and `(deffeature b :include a)` | Error: inheritance cycle `a -> b -> a` |
| Refine `rx-buffer-size` in `network.ethernet` with `i32` or `:min 8` | Error: changed type or weakened minimum |
| Redeclare `total-buffer-size` in `network.ethernet` | Error: inherited constant cannot be overridden |
| `(when t (defconst n 1))` | Error: forbidden declaration context |
| `(when (> feat.events.capacity 0) (feature-group x))` | Error: dotted structural dependency |
| Move the `future` declaration in the indirect example inside `(when gate ...)` | Error: dotted dependency through the write guard would determine its target's existence |
| Replace `debug`'s `:enabled t` with `:enabled feat.events.double-buffer` | Error: dotted enablement dependency, even under a disabled parent |
| `(defconst a b)` then `(defconst b 1)` | Error: forward lexical name |
| Two instance constants reading each other through their labels | Error: value cycle |
| `(defconst n feat.trace.storage-size)` after the full example | Error: absent target |
| `(defconst n feat.spare.storage-size)` after the full example | Error: existing feature, unavailable schema constant |

The arithmetic and assertion examples are contract cases; the static backend
accepts the supported forms described here, not the broader historical
configuration proposals under `experimental/`.

## 8. Static extensions

The following rules amend sections 1–7 only as their respective checkpoints
are implemented. No new form or type applies to behaviors, their shared
constant route in section 6, traits, machines, packages, native declarations
or the VM. Keep the same forms, scopes, purity rules and scalar results for
existing valid input.

### Static strings (CP2)

**Status:** implemented for the static backend only.

- `string` joins the static value types in `:type` and `defprop`. A literal
  starts and ends with `"`. Source and values use strict UTF-8; decoded values
  are sequences of Unicode scalar values without U+0000, with no
  normalization, case folding or implicit conversion. `""` is a present
  zero-length string.
- Between the quotes, raw scalars are allowed except `"`, `\`, U+0000–001F
  and U+007F–009F. The only escapes are `\"`, `\\`, `\n`, `\r`, `\t` and
  `\u{H}` (one to six ASCII hex digits, either case, leading zeroes allowed).
  A Unicode escape must denote a nonzero scalar at most U+10FFFF, not a
  surrogate. No line continuation, multiline literal, octal/byte escapes or
  adjacent-token concatenation. Quotes delimit tokens; `;`, parentheses and
  reader prefixes inside a literal are data. Comments outside literals keep
  their current meaning.
- One quoted token may use at most **4,096 source UTF-8 bytes**, including
  quotes; every string value may use at most **768 decoded UTF-8 bytes**
  before any C terminator. The ordinary token cap applies to other tokens;
  existing aggregate source/AST limits still apply. A literal counts as one
  syntax node. Check limits before storing or extending an over-limit token
  or value. A composition fragment cannot end inside a literal.
- Infer `string` from a string initializer. Bindings have a fixed type;
  `setf` returns the same-type assigned value and respects scope ownership.
  Captures, `let`, value-producing `if`/`progn`, public properties/constants,
  `feat.label.member`, defaults, requiredness and same-type inheritance
  follow the existing rules. `:min` and `:max` remain integer-only.
- Binary `=` and `/=` also accept two strings. Compare exact UTF-8 contents,
  returning `bool`; canonically equivalent but differently encoded text is
  not equal. No ordering, numeric casts, Boolean truthiness, indexing or
  general string manipulation is introduced in CP2.
- Locate malformed escapes at the escape, unterminated or oversized literals
  at the opening quote, malformed UTF-8 at its first invalid sequence, and
  type errors at the operand/use (with the expected type and its origin when
  available). Keep normal local validation of unselected forms. Only public
  values reach the [C export](lizp-static-c-api.md#string-values-cp2).

```lisp
(defvar profile "normal")
(defconst previous profile)
(setf profile (if t "café" "quiet"))
(deffeature service
  (defprop title string :default "")
  (defconst public-title title))
(deffeature named-service :include service
  (defprop title string :default previous))
(feature station :compatible named-service :label station :title profile)
(feature fallback :compatible named-service :label fallback)
(assert (= feat.station.public-title "caf\u{E9}"))
(assert (/= feat.station.title "cafe\u{301}"))
(assert (= feat.fallback.public-title "normal"))
(defconst wire "é\"\n")
(defconst empty "")
```

The two features are complete and disabled by default; both have present
string properties and constants. Private `profile` has no C export.

| Invalid independent case | Required diagnostic |
|---|---|
| `"unfinished`, `"bad\q"`, `"\u{0}"`, `"\u{D800}"` | Unterminated literal, unknown escape, NUL, or non-scalar, respectively |
| Literal containing 384 `é` scalars versus 385 | 768 bytes is valid; 770 exceeds the decoded limit |
| Five hundred repetitions of `\u{000041}` within one token | Source token too long despite its 500-byte decoded value |
| `(defvar x "")` followed by `(setf x 1)` | Fixed binding expects `string` |
| `(= "" nil)`, `(< "a" "b")`, `(defconst x (if t "" 1))` | Mixed types, unordered type, mismatched value branches, respectively |
| `(deffeature s (defprop title string :min 1))` | Bounds require integer property, even for unused schema |
| `(defconst title "a")` in a behavior input | Strings are static-backend-only, including in direct shared constants |

### Format (CP3)

**Status:** implemented for the static backend only.

`(format "template" arg...)` is a pure, general static expression returning
`string`. The first operand must be a **written string literal**; an alias,
expression or substituted platform literal is not a template. All arguments
are pure static value expressions of type `bool`, `i32`, `u32` or `string`.
For a selected call, evaluate them once, in source order, before rendering
fields in template order. Repeating or reordering fields does not repeat or
reorder argument evaluation. As a pure expression, `format` may occur in
initializers, properties, `setf` values, comparisons, messages and other value
positions without bypassing the structural dependency rules in section 4.

Use the following subset of the
[Python format mini-language](https://docs.python.org/3/library/string.html#format-specification-mini-language).
The template is the **decoded** text. Outside fields, `{{` and `}}` produce
one literal brace each; unmatched braces are errors. A field is `{index[:spec]}`
with an empty index for automatic numbering, or an ASCII decimal index
`0`–`63` without leading zeroes. Automatic fields consume exactly one argument
each. Explicit indices are zero-based, may repeat or appear out of order, and
must be in range; each supplied argument must be referenced at least once.
Do not mix the two styles. A template with no fields takes no arguments.

The spec can be empty. These are the only allowed components, in the given
order (`[]` denotes optional parts):

| Argument type | Spec | Details |
|---|---|---|
| `i32`, `u32` | `[[fill]align][sign][#][0][width][group][type]` | Align `<`, `>`, `^`, `=`; sign `+`, `-`, space; type `d`, `b`, `o`, `x`, `X` (default `d`). `#` is allowed for `b`, `o`, `x`, `X` only. Group `,` for decimal only; `_` for all supported bases. `0` is Python's integer zero-padding flag. Negative numbers use Python's sign and magnitude, not a bit-pattern reinterpretation. |
| `string`, `bool` | `[[fill]align][width][.precision][s]` | Align `<`, `>`, `^`; no sign, grouping, `#`, `=` or `0` flag. Render `bool` as `t` or `nil` **before** applying string formatting. |

`fill` is one Unicode scalar allowed as raw literal content, or a decoded
quote or backslash, excluding braces. Width is an ASCII decimal integer
1–768, precision is 0–768; neither has leading zeroes. Width is a minimum
field size and precision a maximum string prefix length, both in Unicode
scalars, not UTF-8 bytes, graphemes or screen columns. Follow Python for
alignment (including odd padding), sign/prefix placement and grouping; no
locale. No named or dynamic/nested fields, Python conversions (`!r`, `!s`,
`!a`), attribute/item access, floating point or other specifiers. A host
implementation may use Python's scalar `format` only after validating the
field; never pass the template to unrestricted interpolation.

At most **64 fields** and **64 arguments** per call. Enforce template and
field limits even on unselected paths. Check each field against the
argument's static type, using existing pending type resolution if the type
depends on a dotted read; do not force dormant dotted values to obtain a type.
On selected paths, check the **768-byte** result limit on the sum of literals
and formatted fields before growing the result; an individual candidate field
must be bounded in advance by the width and input limits. Charge parsing and
rendering to the existing aggregate work budget, including one step per
template scalar parsed and per UTF-8 byte appended to a result. Diagnostics
identify the original template field (whole literal if no finer span is
available), any incompatible argument and their types; a missing/unused
argument or exceeded limit identifies the call and the relevant field or
argument when available.

| Expression | Result or error |
|---|---|
| `(format "{{{1}}} {0} {1}" "bytes" 3)` | `"{3} bytes 3"` |
| `(format "{:#010x} {:+d} {:,} {:#_b}" (u32 255) 4 1048576 31)` | `"0x000000ff +4 1,048,576 0b1_1111"` |
| `(format "[{:.1s}] [{:*^4}] {}" "éλ" t nil)` | `"[é] [*t**] nil"` |
| `(format "{:o}/{:X}/{:x}" 15 255 -1)` | `"17/FF/-1"` |
| `(format "{} {}" 1)`, `(format "{1}" 1 2)`, `(format "{} {0}" 1)` | Missing argument, unused argument 0, mixed numbering, respectively |
| `(format "{name}" 1)`, `(format "{0:{1}}" 1 2)`, `(format "{0.x}" 1)`, `(format "{0[0]}" 1)` | Unsupported fields |
| `(format "{!r}" 1)`, `(format "{:n}" 1)`, `(format "{:.2f}" 1)` | Unsupported conversions or specifiers |
| `(format "{:d}" nil)`, `(format "{:,x}" 1)`, `(format "{:769}" "x")` | Incompatible type, grouping/base combination, width limit |
| `(format "{:768}x" "")` | Result exceeds 768 UTF-8 bytes when evaluated |

### Assertion messages (CP3)

**Status:** implemented for the static backend only.

Add `(assert condition :message pure-string-expr)` alongside `(assert
condition)`. `:message` is the only option; exactly one value is required
when supplied. Check the condition as `bool` and the optional message
as `string`, with the ordinary local syntax, name, purity and type rules,
even for unselected assertions and messages. Preserve the existing condition
rules and evaluation order. Capture message inputs at the
assertion's source position; evaluate the condition once and demand the
message **only** if it returns `nil`. No message value edges, arithmetic,
formatting, or dotted lookups are forced on success or when the assertion
is unselected. CP4 Kconfig substitution, including reference errors in a
message, is still an eager pre-analysis step. A condition evaluation error
is the original evaluation error, not a false assertion.

For a false condition, report `static assertion failed` at the condition
span, with its `nil` result and the evaluated direct operands of the
outermost operation (if any), including original spans, values, types and
available binding, member or Kconfig provenance. Report only operands
actually evaluated, in evaluation order; do not rerun evaluation or force
short-circuited operands. Keep the first **8** evaluated direct operands and
report the omitted count. Include the instance origin when an assertion is
in a schema. The condition span also applies to the no-message form: move
the existing whole-form regression expectations to the exact condition
range, including original fragment offsets in composition tests.
Add the message when computed, or a related diagnostic with
its cause/location when computing it fails (including a limit or value
cycle). The original assertion, operands and instance context stay primary.
Escape control characters in diagnostic values/messages rather than writing
them literally. Cap each rendered operand value or source excerpt at
**256 UTF-8 bytes** and message or secondary cause detail at **1,024 UTF-8
bytes**, including an explicit truncation marker when needed. Do not split
a UTF-8 scalar or escape on truncation or omit the primary diagnostic or
the secondary cause's location. An assertion introduces no C artifact or
target code.

| Case | Outcome |
|---|---|
| `(assert t :message (format "{}" (/ 1 0)))` | Pass; no division |
| `(assert t :message (format "{:x}" "bad"))` | Static type error despite success path |
| `(when nil (assert nil :message (format "{" 1)))` | Invalid template despite unselected assertion |
| `(assert (<= 12 10) :message (format "{} exceeds {}" 12 10))` | Assertion failure at `<=` expression, evaluated `12` and `10` (`i32`), message `12 exceeds 10` |
| `(assert nil :message (format "{}" (/ 1 0)))` | Assertion failure remains primary, with secondary division error |
| `(assert (= (/ 1 0) 1) :message "unused")` | Division error only; no message evaluation |
| `(assert t :message 1)`, `(assert t "note")`, repeated `:message`, or a `setf` in a message | Wrong type, unsupported syntax, duplicate option or impurity |

### Resolved Kconfig expressions (CP4)

**Status:** implemented in the host compiler and ordered static composition.

`lizpc SOURCE --emit static [--kconfig PATH] [--tier TIER] --out-dir DIR` accepts at most
one snapshot, relative to the invocation directory if not absolute. Other
backends reject this option. Validate the [snapshot v1 wire
contract](lizp-zephyr-static.md#snapshot-v1-cp4-and-cp5) in full if supplied,
including unused entries. Missing/unreadable/malformed supplied files fail
without replacing the header. The snapshot is an input for path-alias
protection, including in compositions. Compilation without it is unchanged
unless a Kconfig reference is written.

`kconfig.NAME` is a reserved qualified reference in static expressions. The
namespace prefix follows Lizp case folding; the suffix uses the **exact**
snapshot key spelling (retain original token spelling for this purpose).
Do not include `CONFIG_`. Name positions keep the existing grammar and
never substitute: `(deffeature kconfig.device)` is still a declaration
with a literal qualified schema name, which `:compatible kconfig.device`
can select without a snapshot. The spelling cannot be used to assign
back to Kconfig, call a Kconfig value as an operator or supply a written
literal such as a `dotimes` bound or format template. These position
errors do not depend on snapshot contents. All non-static name rules
remain unchanged.

After reading and static macro expansion, walk syntax in its grammatical context and replace references
only in expression positions with typed literal nodes (not text, source
casts or context-inferred numerals). Do this **before** static semantic
analysis and structural selection, even in unselected expressions and unused
schemas. Keep the original use span and typed origin (snapshot path, exact
symbol key, declared type, optional board) for diagnostics and tooling. Do
not touch comments or literal strings, execute imported strings, or modify
the staged source. Snapshot facts are not dotted feature dependencies and
introduce no new C exports; application `defconst` can opt in to export.
Only the local binding changes in `(setf local kconfig.NAME)`.

For the [snapshot fixture](lizp-zephyr-static.md#snapshot-v1-cp4-and-cp5):

```lisp
;; This comment and the first literal are not references: kconfig.UNLISTED
(defconst text "kconfig.UNLISTED")
(defvar delta 0)
(setf delta kconfig.DELTA)
(assert (= delta -2))
(assert (= kconfig.MASK u32.max))
(assert (= kconfig.TITLE "(setf delta 999)"))
(when kconfig.SERIAL (feature-group serial :label serial :enabled t))
```

This passes and creates `serial`; changing `SERIAL` to a resolved `false`
removes it. Existing `LOG: false` is `nil`, never absent.

| Case | Outcome |
|---|---|
| `kconfig.LOG` without `--kconfig` | Configuration unavailable, at the reference |
| `(if nil kconfig.UNLISTED t)` | Unknown symbol, even in unselected expression |
| `kconfig.SPEED` / `kconfig.MODULE` in the fixture | Known but unavailable (`inactive`) / unsupported (`tristate`), respectively |
| `kconfig.SIGNING_KEY` in the fixture | Known but unavailable (`redacted`); no value shown |
| `kconfig.CONFIG_LOG`, `kconfig.LOG.extra`, `kconfig.log` in the fixture | Invalid prefix, invalid key syntax, unknown exact key, respectively |
| `(setf kconfig.DELTA 1)` / `(dotimes (i kconfig.DELTA) (assert t))` | Immutable input / bound requires a written integer literal |
| `(defconst n kconfig.DELTA :type u32)` | Required `u32`, got Kconfig `int` mapped to `i32`; point to original reference |

Snapshot input errors name the path, and the key or JSON location when
available, without printing raw snapshot text. Use-site errors distinguish
missing input, invalid reference syntax/position, unknown key, unavailable
value and unsupported type. None supplies a default or turns into `nil`.
