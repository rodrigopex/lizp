# Lizp static language — Milestone 1 contract

**Status:** implemented in the current checkout. This contract describes the
`static` backend and is not a claim that static support shipped in project
release v0.1.0. The current CLI and user-facing boundaries are summarized in
the [frontend reference](../frontends/lizp/README.md).
See the [evaluation schedule](lizp-static-evaluation.md) and the
[generated C API](lizp-static-c-api.md) for the other parts of the contract.

## 1. Scope and decision status

Agreed direction:

- `lizpc --emit static` is a standalone host-only backend, independent of BVM,
  Zephyr and Zephlets. Its target output is `lizp_generated.h`: preprocessor
  macros only, no runtime objects, storage, initialization or enablement.
- Scalars retain maintained Lizp `bool`, `i32`, `u32` semantics.
- Top-level static `defvar` is mutable compilation-only state. Behavior
  `defvar` retains its existing persistent-state meaning.
- `defconst` is immutable and automatically exported by scope. Top-level
  constants use `LZ_CONST` / `LZ_CONST_EXISTS`; feature and group constants
  use `LZ_FEAT_CONST` / `LZ_FEAT_CONST_EXISTS`, with `LZ_FEAT_LABEL` lookup.
- `feat.label.member` reads public properties **and** constants.
  `:enabled` takes a Boolean expression and defaults to `nil` on features
  and groups; the implicit root has no switch. `:status` is not supported.
- Schemas support single inheritance. Only `deffeature` takes `:extends`.
  A `feature` selects its schema with `:compatible`, never another instance.
- [C counts and iteration](lizp-static-c-api.md#count-and-iteration-by-schema)
  match only the exact `:compatible` schema, not its ancestors.
- Mandatory properties are required only on effectively enabled features.
- Behaviors may consume global scalar constants through a narrow explicit
  route, not through general mixed-source backend routing.

The rules below are the implemented static-language contract. Historical
documents under `experimental/history/` are background only and are not
authoritative for the current backend.

Excluded: strings, arrays, user enums, typed references or `&` syntax, overlays,
multiple or instance inheritance, schema-generated children, general source
inclusion, runtime toggles, native calls, platform integration and automatic
C instantiation.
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
schema     := (deffeature qualified-name [:extends qualified-name] schema-form*)
instance   := (feature name :compatible qualified-name
                [:label label] [:enabled expr] (:property expr)* node-form*)
group      := (feature-group name [:label label] [:enabled expr] node-form*)
assertion  := (assert expr)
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
`deffeature` itself must occur literally at top level, not under control.

| Form | Static top level | Schema body | Feature/group body | Control body |
|---|---|---|---|---|
| `deffeature` | Yes | No | No | No |
| `defprop` | No | Literal direct form only | No | No |
| `feature`, `feature-group` | Yes | No | Yes | In top/node contexts only |
| `defvar`, `defconst` | Yes | Yes | Yes | No |
| `assert`, `setf`, scalar/control expressions | Yes | Yes | Yes | Yes |
| Behavior, VM, native/import declarations | No | No | No | No |

Controls preserve their enclosing context restrictions. In particular, a
`let`, conditional or loop cannot hide a schema, property or binding
declaration. Node declarations under a control belong to the surrounding
tree parent, not to an extra synthetic node. A loop emitting the same
feature name more than once is a duplicate-name error; there are no
computed declaration names. Behaviors continue to use their existing
grammar, not this matrix.

## 3. Schemas, instances and visibility

`deffeature` defines a literal schema template, not an instance or export.
Schemas may be named before their definition by `:compatible`; undefined
schemas are errors. A feature must select a schema. A `feature-group` is an
untyped hierarchy container: no `:compatible` or property assignments.
Features and groups may contain explicitly written features/groups.

Each `defprop` declares or refines an immutable typed public member. The
option names `compatible`, `extends`, `label`, `enabled` and `status` are
reserved and cannot be public member names. With neither `:required t`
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

`:extends` names one literal parent schema before the body. The parent may
be declared later or itself extend a schema. Reject unknown parents, repeated
`:extends` and inheritance cycles, even for unused schemas. A schema chain
describes **one** feature, not a parent node or a set of extra instances.
It has no effect on labels, tree ancestry or `:enabled`.

```lisp
(deffeature network.interface
  (defprop rx-buffer-size u32 :default 2048 :min 16)
  (defprop tx-buffer-size u32 :default 2048)
  (defconst total-buffer-size (+ rx-buffer-size tx-buffer-size)))

(deffeature network.ethernet :extends network.interface
  (defprop rx-buffer-size u32 :default 4096 :min 64)
  (defprop mtu u32 :default 1500))

(feature ethernet :compatible network.ethernet :label eth :enabled t
  :tx-buffer-size 1024)
(assert (= feat.eth.total-buffer-size 5120))
```

The inherited calculation sees the derived default `4096` and the instance
assignment `1024`. Instantiating `network.interface` directly still uses its
own defaults. The implemented refinement rules are:

- A derived schema can add properties and constants. It can refine an
  inherited property once per level with a same-type `defprop`. It cannot
  remove a property, replace a constant or change a member's kind.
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
| `(feature copy :compatible network.ethernet :extends ethernet)` or `(feature-group copy :extends ethernet)` | Error: only `deffeature` accepts `:extends` |
| `(deffeature a :extends b)` and `(deffeature b :extends a)` | Error: inheritance cycle `a -> b -> a` |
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
