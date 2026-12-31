# Lizp compiler

`python3 -B tools/lizpc --help` lists the compiler options. Run the
examples from the repository root with Python 3.10 or newer. Use a
separate output directory for each instance, package or machine.

| `--emit` | Output |
|---|---|
| `instance` (default) | Firmware-linked behavior, C manifest and package artifacts |
| `package` | `package.bvmp`, `package.inc`, `resources.json`; non-trait builds also emit a C manifest |
| `vm` | Fixed machine definitions in C and `vm_resources.json`; optionally `machine-contract.lizp` |
| `vm-access` | `lz_vms.h` for the listed machines |
| `raw` | Trusted host fixtures only: `.bvm`, byte initializer and layout header |
| `static` | Standalone `lizp_generated.h` with exported top-level constants |

## Compile a verified package or embedded instance

The [setup behavior](../../samples/host/setup/setup.lizp) sets a sampling
period using one C function. Generate the instance and grant native ID 1:

```sh
python3 -B tools/lizpc samples/host/setup/setup.lizp \
  --declarations setup_native.h --embedded-instance bvm_behavior_setup \
  --grant 1 --out-dir build/setup
```

Compile the generated `bvm_manifest.c` with the application's C definitions.
Include `bvm_behavior_setup.h` and pass `&bvm_behavior_setup` to
`bvm_exec_inst()`. Use the generated selector with `bvm_exec_inst_entry()`
for a named entry. Both calls take no behavior arguments.

- `--declarations` names a trusted, relative C include, not a file to
  discover bindings in. See [native declarations](../../spec/native-manifest-v1.md).
- For a standalone package with a C manifest, use `--emit package` with
  `--declarations`, explicit entry signatures and no `--embedded-instance`.
- `--trusted-embedded` requires an embedded instance and a matching
  `BVM_TRUSTED_EMBEDDED` firmware build. The host verifies the package
  and links its code directly. Use only for immutable firmware.
- `--trim-discarded-reloads` removes `LOAD x; DROP` immediately after
  `STORE x` when no label intervenes. It preserves the producer and store,
  validates the original IR and recomputes the resource bounds. It is
  off by default and available only for non-trait v1 packages and instances.

## Portable behavior package without a VM

The trait fixes a nonzero interface ID, a `u32` input and result, and
the allowed native catalog. The behavior names the required trait and
binds the input. These are the two files from the [counter](../../samples/host/std/README.md):

```lisp
;; trait.lizp
(vm-trait counter :id 9100 :input u32 :result u32 :libraries (std))

;; policy.lizp
(import std)
(behavior next-count :requires counter :input n
  (+ n 1))
```

```sh
sample=samples/host/std
python3 -B tools/lizpc "$sample/policy.lizp" --emit package \
  --trait "$sample/trait.lizp" --out-dir build/counter-package
```

Use `--behavior NAME` if the file contains multiple named behaviors.
No C header or machine is needed. The resource report describes the
selected behavior; admission checks it against actual firmware capacity.

## Trait-backed machine generation

The [machine](../../samples/host/std/machine.lizp) selects a preload:

```lisp
(vm counter :implements counter :preload next-count)
```

```sh
sample=samples/host/std
python3 -B tools/lizpc "$sample/machine.lizp" --emit vm \
  --trait "$sample/trait.lizp" --behavior-source "$sample/policy.lizp" \
  --declarations bvm.h --out-dir build/counter
python3 -B tools/lizpc "$sample/machine.lizp" --emit vm-access \
  --out-dir build/counter
```

Compile `bvm_machine_counter.c` with the generated headers, `core/` and
`libraries/std/` on the include path. Include `lz_vms.h` to use
`LZ_VM_GET(counter)`. Repeat `--vm-source FILE` on the access command for
additional machines. There is no runtime name lookup.

An empty fixed machine needs explicit `:stack-cells`, `:data-cells`,
`:binding-slots` (per bank), `:scratch-bytes`, `:package-bytes` and
`:fuel`. A preload supplies omitted minima. Reserve extra capacity for
larger replacement behaviors. `:sealed t` requires a preload and prevents
replacement. See [machine lifetimes](../../PROJECT.md#trait-backed-machine).

`std` supplies checked integer arithmetic and comparisons. A trait
selects the library; `(import std)` makes it available in the source.
The [Zephyr sleep binding](../../samples/zephyr/msleep/README.md) requires
an explicit sleep contract, package v2 and dedicated init/run functions.

### Planned machine memory

Use `--plan-memory` for a preload-only plan. Repeat `--known-behavior-source FILE`
to include all matching declarations from explicit source files. This option
also selects planning. A separate `--behavior-source` is still required for
the selected `:preload`; list that same file as a known source if you want its
other behaviors considered. For a replaceable machine the compiler excludes
other traits, wire profiles and packages over the explicit fuel ceiling.
A sealed machine plans for its preload alone. Without an eligible workload or
preload, provide `:memory N` and a `:fuel` ceiling. The dedicated sleep
integration continues to use fixed provisioning.

```lisp
(vm automatic :implements arithmetic :preload accumulate)
(vm bounded :implements arithmetic :preload accumulate :memory 568 :fuel 160)
(vm vacant :implements arithmetic :memory 568 :fuel 160)
```

`N` caps **private** static RAM on the target. By default the plan uses the maximum
required stack and maximum required data together as its minimum arena,
so the unchanged public machine contract can describe a conservatively
guaranteed rectangle. Typed C storage, binding/plan banks, metadata, and
padding in the private allocation count against the cap. C checks the
actual ABI with `sizeof`, `offsetof`, `_Alignof` and `_Static_assert`;
a budget that cannot fit is not rounded up. A cap reserves at least one
scalar cell and spends remaining aligned space on that arena. Old resource
options still work as explicit bounds; none are required for a known
workload. Capped replaceable machines reserve binding slots for the trait's
grants unless explicitly limited. Place plans and owned registers are
inferred from known workloads unless explicitly provisioned.

Use `:compact t` on a `vm` to plan for simultaneous peaks instead. This
selects planning and requires a preload or eligible known workload. For
example, `(vm monitor :implements arithmetic :preload accumulate :compact t
:memory 1024)` treats 1024 bytes as a ceiling, not an allocation request.
It allocates the largest **per-behavior sum** of stack and data cells and
uses the deepest simultaneous lexical scope stack across the workloads.
The scope stack also accommodates any explicit `:text-scopes` reservation.
Binding, scalar and package limits do not grow to consume unused budget.
Individual limits still apply, but increasing one does not increase the
joint limit. Include future policies as known sources if they need more
combined space. Compact exports add `:arena-cells` and, for v5/v6 packages,
`:scope-slots`; older compilers reject these unknown fields. This changes
neither package bytes nor default machine declarations.

`vm_resources.json` lists the workload requirements, guaranteed capacities,
runtime ceilings and private components. The generated header exposes
`BVM_MACHINE_NAME_SHARED_SCRATCH_BYTES`; the generated size functions
report target private bytes and scalar arena cells. The group allocates
one verifier workspace sized to the maximum advertised minimum across its
machines. This includes enough scratch for the preload even when every private
cell is in use. The workspace descriptor, lock and scratch are separate from
each machine's cap. The cap does not include code, immutable descriptors and
package bytes (place in read-only memory for flash targets), unrelated linker
section gaps, caller/native stacks or caller-owned objects.

`--export-machine-contract` advertises the safe capacities
in `vm_resources.json`, not spare target-dependent scalar cells or unused
group scratch. Any package satisfying those resource limits can fully
verify using the shared reserve regardless of which package is active;
the target still checks code and grants independently. For a capped
noncompact replaceable VM with no explicit stack and data ceilings, a package built
against the trait can use the real combined arena up to wire limits.
Without explicit `:package-bytes`, the capped runtime also accepts framing
up to at least 65,535 bytes; this is a size check on borrowed bytes, not
private RAM provisioning. No build-time promise is made for held-out
packages outside the exported contract: private capacity, package framing,
grants or the currently available verifier span can limit them.

Use `bvm_init_with_workspace(LZ_VM_GET(name), &group)` with planned output;
the invocation interface does not change. See the
[C example](../../samples/host/memory/README.md) for group ownership and
transaction outcomes.

### Typed thread machine signatures

Use `:args` **instead of** `:input` in both declarations to opt into v3:

```lisp
(vm-trait selector :id 9303 :args (bool i32 i32) :result i32)

(behavior select-value :requires selector :args ((take-left bool) (left i32) (right i32))
  (if take-left left right))
```

Arguments are ordered `bool`, `i32` or `u32` scalars, 0..255. Use `:args ()`
for no arguments, `:result void` for no result, and ordinary nonempty body
syntax (for example `(progn)` for a no-op). A void body discards its last
value. The type annotation on each parameter must match the corresponding
trait type exactly; names are local and do not affect package identity.
Parameters are read-only, including in macro expansions. A `let` binding or
private function parameter with the same name is a different binding.
The VM supplies the arguments in data cells; the operand stack starts empty.
Sleep and blocking native grants are not supported in the typed profile.

Use the same `--emit vm` and `--emit package` commands as above. A typed
behavior defaults to package v3 and accepts `:package-version 3` explicitly.
The generated C header declares the signature and a function
`bvm_machine_NAME_invoke(context, args..., result_ptr)`, with the last
parameter omitted for `void`. Use `bvm_init()` on the generated machine.
The [host example](../../samples/host/typed_machine/README.md) covers this
API and package replacement.

### Borrow native fields

An explicitly declared `native-struct` trait selects
[package v4](../../spec/package-v4.md) for bounded native locations.
The trait assigns stable numeric IDs to the public types, their members
and the object parameters. In firmware declarations, include the C struct
tag (`:c-struct`) and direct member names (`:c-member`). Source parameters
use `(const TYPE)` for a read-only borrow and bare `TYPE` for a mutable one.

Use `(field object member)` to read a scalar or select a nested object;
e.g. `(setf (field (field dst current) count) value)`. Object aliases in
`let` retain the root and the permissions of the entire path. `u16` is a
field representation, not a separate operand type: reads widen to `u32`,
and writes fault on narrowing overflow. No objects can be created, copied,
stored, returned or passed to native calls.

The generated C caller uses typed pointer parameters, and the two
resolved plan banks use `:location-slots` (a per-bank count separate from
`:data-cells`). See the [two-layout sample](../../samples/host/native_locations/README.md)
and [contract v3](../../spec/lizp-machine-contract-v3.md) for complete
declarations, invocation and independent compilation.

### Construct, copy and pass native values

Select `:package-version 5` in a typed trait to use
[verified lifetime plans](../../spec/package-v5.md). A reviewed
`native-struct` opts into typed zero/constructor operations with
`:value zero`, or into construction and explicit `copy-structure` with
`:value copy`. A `vm` declares per-type static slots with
`:owned-registers ((TYPE LOCAL PERSISTENT) ...)`.

Use `(make-TYPE :member value ...)` or `(copy-structure object)` in an
owning `let`. A constructor in `defvar` initializes persistent native state
on successful load; the defaults must be constant scalars. A binding like
`(let ((alias (field source calibration))) ... )` is a non-owning alias.
Object native parameters are `(const TYPE)` or `(mut TYPE)`; an explicit
copy passed as a native operand is a temporary for that call. These forms
do not make objects stack values. See the
[language rules](../../spec/lizp-machine-contract-v4.md#behavior-rules)
and [replacement sample](../../samples/host/native_lifetimes/README.md).

### Indexed native arrays

On a `:package-version 6` trait, add `:extent N` to a native member to
describe a fixed embedded array of the declared scalar or record type.
Use `(aref (field sample history) index)` to read an element and `setf`
to write it. The `u32` index is evaluated once and checked before any
array access or assignment right-hand side. `u16` fields and elements
still check narrowing. A value-producing assignment does not reread its
destination, so a v6 `:rights write` member works as a destination.

A record element can be borrowed for a `let` body, selected directly for
a typed synchronous native call, or named via `with-slots`:

```lisp
(with-slots (duty (maximum limit)) (aref (field output channels) index)
  (if (> value maximum) (setf duty maximum) (setf duty value)))
```

The alias inherits rights and cannot escape. Binding checks bounds even if
the body never accesses the element. Planned machines infer selection
capacity from their known workload. The [public v5 contract](../../spec/lizp-machine-contract-v5.md)
and [runnable sample](../../samples/host/indexed_locations/README.md)
show fixed and inferred storage and separate replacement compilation.

### Bounded ASCII text

With `:text ascii` on a package v6 trait, a behavior can pass a literal to
a native declared with `:args (text)`, or own a buffer in a `let`:

```lisp
(let ((message (make-string-buffer 32)))
  (when (format message "Read ~a C" temperature)
    (display.text message)))
```

The capacity includes NUL. `format` compiles its literal template on the
host; `~a` emits a decimal `u32` or `i32`, and `~~` emits a tilde. It returns
true on completion and leaves an empty string on overflow, including when
the caller ignores the result. Literal and formatted text may not escape the
behavior as a value; the native consumes it synchronously. The sink is an
application grant, not a built-in output function. Binary array places do
not become text. See the [contract](../../spec/lizp-machine-contract-v5.md#optional-bounded-ascii)
and [runnable sample](../../samples/host/ascii_text/README.md).

## Compile a replacement against a public machine contract

The trait path already compiles without C headers, but it does not constrain
the package to a particular machine's limits and it uses the original trait
with its C bindings. To distribute only the public grants and the resolved
limits of one replaceable machine, add `--export-machine-contract` to its
normal `--emit vm` command:

```sh
sample=samples/host/machine_contract
python3 -B tools/lizpc "$sample/machine.lizp" --emit vm \
  --trait "$sample/trait.lizp" --behavior-source "$sample/initial.lizp" \
  --declarations board_api.h --export-machine-contract --out-dir build/monitor
```

Copy only `build/monitor/machine-contract.lizp` to the replacement author,
not the other machine outputs. Given a compatible compiler and behavior
source, the author runs:

```sh
python3 -B /path/to/compiler/tools/lizpc replacement.lizp --emit package \
  --machine-contract machine-contract.lizp --out-dir replacement
```

`--machine-contract` replaces `--trait`. The behavior still names the public
trait in `:requires`. The compiler checks the machine's stack, data,
per-bank bindings, scratch, package size and fuel limits. It writes the
same package and requirements as the trait path when all limits fit.
The generated file is data only; it does not contain C binding names,
declaration headers, paths, or the preload. Version 1 applies to replaceable
thread-mode `u32` to `u32` machines using package v1, not sealed or
sleep-enabled machines. Firmware still independently verifies replacements.
See the [specification](../../spec/lizp-machine-contract-v1.md) and
[runnable host sample](../../samples/host/machine_contract/README.md).
For a v3 typed machine the export is
[machine contract v2](../../spec/lizp-machine-contract-v2.md); the same
commands apply and the replacement specifies its `:args` bindings.
The same commands export [v3 for native locations](../../spec/lizp-machine-contract-v3.md)
or [v4 for native lifetimes](../../spec/lizp-machine-contract-v4.md).

## Static configuration header

The explicit `static` backend evaluates one Lizp source file and emits only
the standalone, macro-only `lizp_generated.h`. It does not emit a behavior,
BVM package, runtime objects, platform settings or initialization code.
Top-level `defconst` values are public; `defvar` state and other private
bindings are not exported. The compiler checks schema templates and
elaborates selected `feature` and `feature-group` declarations on the host.
This implementation is available in the current checkout; it is not a
statement that static support shipped in project release v0.1.0.

The behavior backends also accept direct top-level scalar `defconst`
declarations before behavior declarations. Those immutable values are
shared within that source file, including with behavior expressions and
persistent-state initializers, without runtime slots. This is a narrow
constant-sharing route; it does not route feature declarations into a
behavior build or behavior declarations into a static build.

```lisp
(defconst application-memory 1152 :type u32)
(deffeature memory.block
  (defprop size u32 :default application-memory :min 128))
(deffeature memory.large-block :include memory.block
  (defprop size u32 :min 1024))
(feature-group application :enabled t
  (feature buffers :compatible memory.large-block :label buffers :enabled t :size 2048
    (defconst payload (- size 128))
    (assert (> payload 1024))))
(defconst buffer-payload feat.buffers.payload)
```

`:include` selects a single parent schema, not a parent feature. Use
`:include parent` or `:include (parent (property type :default value) ...)`
for explicit inherited property refinements. The core `deffeature` macro
lowers both forms to the same schema validator, even with `--no-prelude`.
Replace old schema `:extends` headers with `:include`. `progn` groups declarations
without introducing a scope at static top level or directly in schema and
node bodies. Inside an expression or control body, `progn` keeps its usual
sequencing rules.

Use `(format "template" arg...)` to produce a string in a static expression.
The [bounded Python-style subset](../../spec/lizp-static.md#format-cp3) accepts
automatic or numbered positional fields and a written template. It does not
provide named fields or runtime interpolation.

Static `(assert test)` and `(assert test :message pure-string-expr)` require
a Boolean test. A false result reports the test span, evaluated operands and
optional message (which is evaluated only on failure). Assertions have no
value and cannot occur inside pure expressions. Unselected paths still check
syntax, names, locally decidable types and purity.

Schema templates support single inheritance, including a parent declared
later. All properties at a schema level are visible, even before their
`defprop`; other local declarations enter scope in source order. Derived
schemas see inherited public constants but not ancestor private variables.
Each level captures earlier global bindings at its own definition; those
bindings are read-only in the schema. Integer `:min` and `:max` bounds are
inclusive and cannot be weakened by refinements. A property assignment
selects the value in place of its default; a replaced default is checked
for local types, not evaluated. Unused templates still receive checks for
decidable bounds and defaults, without running schema calculations.

Both node kinds default to `:enabled nil`. Every existing node checks its
own Boolean flag; the effective flag also requires all ancestors to be
enabled. An unselected declaration creates no node. A disabled feature
missing a required input still validates its supplied properties, defaults
and bounds and runs its instance body and children, but does not run any
schema calculations. Complete features run them even if disabled.
Absent properties and inactive schema constants have no readable value.
Static-file expressions can read `feat.label.member`, including forward
references to public properties and constants on existing features or
groups, even when disabled. Use the explicit `:label`; neither node names
nor hierarchical paths are label lookups. Private bindings are not public.

Captures retain values at their source position, even when a forward read
delays calculation. Only selected reads form dependencies; a selected
cycle is an error. Structural guards and node options must be pure, and
neither node existence nor a node's own `:enabled` can depend on a dotted
value, including indirectly through a mutable value or the test that
selected it. An unconditional overwrite replaces the value dependency,
not the binding's fixed type or any earlier validation.

Instance values stay host-only; C owns all object storage and initialization.
The generated header provides presence-aware global constant macros and a
feature API for node lookup, existence, effective enablement, public
properties/constants and schema-filtered count/iteration. Missing values
must be guarded by presence checks; disabled and absent are distinct states.
See the [static language contract](../../spec/lizp-static.md) for source
rules, [C macro contract](../../spec/lizp-static-c-api.md) for the precise
API and limits, and [static sample](../../samples/host/static/README.md) for
a compiled C example.

For explicit ordered composition, use the CMake
[`bvm_lizp_static()` helper](../../cmake/bvm_lizp_static.cmake) with an
existing target and non-empty `SOURCES` list. Repeated paths are meaningful
and preserved. Relative sources are based on the calling source directory;
relative `OUT_DIR` and optional `KCONFIG <snapshot>` are based on the calling
binary directory. If supplied, the snapshot is a build dependency and its
absolute path is recorded for the composition. For example:

```cmake
include("/path/to/bvm/cmake/bvm_lizp_static.cmake")
add_executable(app main.c)
bvm_lizp_static(app OUT_DIR generated SOURCES schema.lizp application.lizp)
```

The helper stages `lizp_combined.lizp` for ordinary CLI replay and generates
the header as build outputs. Source paths and `OUT_DIR` must be concrete at
configure time; output paths must be unique after physical-path, case and
Unicode normalization checks. This is build-time composition, not language
inclusion or module lookup. The helper adds the generated directory as a
private include directory and makes the target depend on generation, but
adds no BVM targets, BVM include paths or BVM link libraries. CMake must
already know Python 3.10+ as an interpreter (or find it when invoked as a
standalone static build).

Editor checks compose unsaved fragment text in memory in the recorded order
and do not write either staged source or generated header. Repeated fragment
occurrences are retained. The staged file is for replay, not the editor's
source of truth. When a composition records `KCONFIG`, the editor reads its
snapshot; it does not run a build to create or replace one.

For automatic Zephyr builds, make the repository available as a Zephyr module
and set `CONFIG_LIZP_STATIC=y`. The default entry is `app.lizp` at the
application root. Use `lizp_static_sources()` for ordered fragments and
`lizp_static_entry()` to replace the default. See the
[Zephyr static build contract](../../spec/lizp-zephyr-static.md#zephyr-module-and-build-composition-cp6).

For diagnostics, the compiler indexes schema declarations and resolves
parents before checking scalar expressions. It then checks ordinary
top-level forms in source order (which establishes the captured global
types), followed by schema bodies in parent-first order, using source
order within each body. A top-level expression error can therefore be
reported before a schema body expression error on an earlier line.

```sh
python3 -B tools/lizpc config.lizp --emit static --out-dir build/config
```

Static mode accepts a single source, `--out-dir`, optional `--kconfig PATH`
and optional `--tier builtins|templates|programmable` and `--no-prelude`;
it rejects behavior, VM, trait, native-declaration, grant and optimization
options rather than ignoring them. Use the CMake helper for multiple
explicitly ordered files.

The compiler-owned static prelude exports `defproperties` even in the
default `builtins` tier:

```lisp
(deffeature queue
  (defproperties
    (capacity u32 :default 16)
    (active bool :default t))
  (defprop watermark u32))
```

Groups may be empty or mixed with direct properties; each row has the
same syntax and semantics as a `defprop` without its operator. With the
default recursion limit, a group accepts up to 19 simple rows. Split larger
groups or use direct `defprop` declarations. The default tier does not
allow user-defined macros. Opt in with `--tier templates`
to define source-order templates, for example:

```lisp
(defmacro properties (&body declarations) `(progn ,@declarations))
(deffeature queue
  (properties
    (defprop capacity u32 :default 16)
    (defprop active bool :default t)))
```

`templates` only permits parameter references in quasiquote escapes;
`programmable` uses the bounded host evaluator with static syntax helpers.
Static definitions are legal only at static top level, including direct
declaration groups. Macros do not rewrite static `when` or `dotimes`.

In `programmable` static sources, `defun` defines a helper for macro
evaluation, not static scalar evaluation. A helper takes required positional
parameters and one body expression. A macro or helper sees only previously
defined helpers; a helper also sees itself, subject to the evaluator limits.
Compiler-owned prelude helpers are private. Static defaults, guards,
initializers, assertions and `defconst` expressions cannot call these helpers
directly.

The compiler prelude and `programmable` static sources also support
`defstruct`. The generated constructor, predicate, accessors and shallow
copier operate only during macro evaluation. Records are immutable, can
include an earlier record type, and must not appear in emitted syntax.
For structure syntax, `symbolp`, `keywordp`, `consp`, symbol `eq` and
located `error`, see the
[static metaprogramming contract](../../spec/lizp-static-metaprogramming.md).

`--kconfig` reads one resolved [snapshot v1](../../spec/lizp-zephyr-static.md#snapshot-v1-cp4-and-cp5)
without a Zephyr installation. In static expressions, `kconfig.SERIAL` reads
the exact `SERIAL` key (omit `CONFIG_`). Its type comes from the snapshot:
`bool` → `bool`, `int` → `i32`, `hex` → `u32`, and `string` → `string`.
A missing, unavailable or unsupported reference is an error even on an
unselected branch. Literal names such as `:compatible kconfig.device`
are not imports. No snapshot values are exported to C automatically.
Snapshots can contain sensitive data; keep them private and use only
non-sensitive values in exported or diagnostic expressions.

For explicit host-side staging with the same snapshot, run:

```sh
python3 -B tools/lizp_static_build.py --out-dir build/config \
  --kconfig build/resolved.json defaults.lizp config.lizp
python3 -B tools/lizpc build/config/lizp_combined.lizp --emit static \
  --kconfig build/resolved.json --out-dir build/replay
```

The staged file retains the original source, not expanded forms or substituted
values. Use the same tier, prelude mode/revision and snapshot to reproduce the
header. `bvm_lizp_static()` accepts `TIER` and `NO_PRELUDE`; its
[command record](../../spec/lizp-commands-v1.md#build-side-static-compositions)
contains the flags for pinned `lizpc` replay. Automatic Zephyr static
registration uses the default tier and prelude. Keep `stdlib/prelude.lizp`
with the frontend when distributing the in-tree compiler. If installing a
replacement that preserves its file timestamps, explicitly reconfigure
the build; CMake uses timestamps to schedule its content check.

Include `build/config/lizp_generated.h` from C11 code. `LZ_CONST(name)`
expands to a present constant value and `LZ_CONST_EXISTS(name)` tests
presence, including for zero, `nil` and `""`. Guard a value use with the matching
presence test; an unavailable `LZ_CONST(name)` has no numeric fallback. C
keys use lowercase names with `-` normalized to `_`; distinct constants
that collide after normalization are rejected. Declared schema names are
validated in a separate C key scope, with `.` also normalized to `_`.
All access uses the documented C macros, not generated private identifiers.
Scalar values are C integer constant expressions, with `LL` for signed
`i32` and `UL` for `u32`. The static-only `string` type is available in
bindings and properties. `=` and `/=` compare exact UTF-8 contents without
normalization. Direct C accessors emit a single ordinary string literal
whose octal escapes preserve every byte. This static string type is not
available in behaviors or their shared constants; behaviors can opt into
[bounded ASCII text](#bounded-ascii-text) separately. See the [string syntax and
limits](../../spec/lizp-static.md#static-strings-cp2) and the
[static C API](../../spec/lizp-static-c-api.md#string-values-cp2).

## Editor checks and language server

`tools/lizp-lsp` serves editor requests over stdio. It uses the compiler's
scanner and the [build commands](../../spec/lizp-commands-v1.md) recorded by
`bvm_lizpc()`. Only the server needs `pygls`; see [Zed setup](../../editors/zed/README.md).

For static compositions, the server checks all matching build contexts.
Hover on a Kconfig reference for its declared and mapped types and its value
or state. Binding and `feat.label.member` hover shows values at the written
occurrence, not after subsequent assignment. Completion after `kconfig.`
lists resolved keys from the available snapshots and labels the supplying
builds. Missing or broken snapshots do not block syntax checks or other
build contexts. Updates to open fragments, databases and snapshots refresh
automatically. A snapshot may contain private values: review the
[redaction guidance](../../spec/lizp-zephyr-static.md#handling-sensitive-data)
before using them in source expressions.

`frontends.lizp.analysis.check(arguments, directory=..., overrides=...)`
checks a `lizpc` invocation without writing files. Overrides supply unsaved
text by path. It reports warnings and at most the first error, with source
locations and macro expansion frames. `inspect()` also returns an index of
the declarations, scopes and references resolved during that check.
`inspect_static()` checks an ordered composition and returns immutable
snapshot data and compiler observations for hover, without evaluating
unselected paths to obtain values.

## Evaluation and typing

- Identifiers are case-insensitive. `(import device as d)` makes qualified
  names available; `(use d)` also exposes unqualified direct exports.
  Imports do not grant native permissions.
- Values are `bool` (`t`, `nil`), `i32` and `u32`. `void` means no result.
  Integer literals are decimal or use `#x`, `#b` or `#o`. A literal takes
  the expected integer type if given; otherwise it must fit `i32`.
  Explicit integer casts retain the low 32 bits and warn on potential loss.
- In package or instance behavior sources (including explicit VM preload
  sources), write constants before the first `behavior`, for example
  `(defconst batch-size (* 4 8) :type u32)`. Initializers use pure scalar
  expressions and earlier constants, without macro expansion. Constants can
  be read as values in behavior expressions and persistent initializers.
  Locals, parameters and persistent names take precedence; a persistent
  initializer still cannot read a persistent name. Constants are immutable
  and take no runtime slots.
- `defvar` declares persistent state with a constant initializer.
  `let` evaluates initializers left to right in the outer scope, then
  introduces all bindings together. `setf` updates a cell of the same
  type and returns its value. `progn` sequences expressions.
- `if` requires a Boolean condition. `and` and `or` short-circuit.
  Value-producing branches must agree on type. A two-arm `if` is for
  effects. `nil` is not `void`.
- Arithmetic and comparisons take two operands of the same integer type.
  Constant arithmetic is checked on the host. Runtime checked operations
  fault on overflow or division by zero. Division truncates toward zero.
- Private `defun` calls inline without recursion and evaluate each
  argument once. Direct expressions form an implicit default entry.
  Do not mix them with `defentry-default`. `defentry` defines named entries.
- `--tier` selects `builtins`, `templates` or `programmable`. Expansion
  runs only on the host. Built-ins include `when` and literal `dotimes`
  with bounds 0–16. Each source is limited to 1,000,000 bytes, 100,000
  syntax nodes, depth 128 and 128 rewrites. Programmable macros run in a
  bounded interpreter without Python evaluation or plugin loading.

## Static expression evaluator (developer API)

`frontends.lizp.static_eval` implements the expression subset of the
[static language](../../spec/lizp-static.md#4-expressions-captures-and-determinism).
It takes one expression from the shared reader, and also provides the
ordered-file evaluator used by `lizpc --emit static`. Only `evaluate_file`
accepts schema and node declarations and dotted member reads. Its validated
`nodes` result is an immutable preorder sequence with parent indexes,
enablement and typed public values. An inactive, unannotated schema
constant can have neither a value nor a locally known type. File evaluation
shares work and storage limits across all instances, with a separate
explicit demand stack (at most 1,024 frames). Neither entry point accepts
behavior code. For example, from the repository root:

```python
from frontends.lizp.reader import read
from frontends.lizp.scalar import Scalar
from frontends.lizp.static_eval import evaluate

expr, = read("(let ((count 16)) (u32 (* count 32)))", "example.lizp")
result = evaluate(expr, expected=Scalar.U32, pure=True)
assert result.value.type is Scalar.U32 and result.value.value == 512
```

`check(expr, ...)` returns the static value type without evaluating any path.
`evaluate(expr, ...)` first performs that same check, then returns a typed
`Cell` (scalar) or `StringValue` and any selected cast warnings in evaluation order. Both raise a
located `reader.Diagnostic` on source errors. With `effects_only=True`,
the result type/value is `None`; discarded conditional branches need not
have matching result types. Otherwise a value is required, optionally
with an `expected` type. `pure=True` rejects `setf` and `assert` anywhere.
Dead paths still check names, types and literal representability, but do
not perform effects, arithmetic or casts.

To supply names, pass `bindings={"name": Binding(cell)}` with canonical
reader spellings and typed cells (Boolean payloads are integer 0 or 1).
`Binding(cell, writable=True)` allows `setf` on that input. The caller's
mapping and cells are never changed; `EvalResult.bindings` contains only
the final values of the writable inputs on success.

`EvalLimits` can lower the per-call ceilings of 1,000,000 work steps,
128 expression frames, and 250,000 storage records. Work includes local
checking, selected execution, slot setup, scope lookups and loop
iterations. Storage charges the checked plan, binding slots, input
bookkeeping and retained warnings. Loops reuse the checked body and slots,
including the index slot, which receives a fresh `i32` value each iteration.
Registration, inheritance and schema validation share the file evaluation
budget. The reader independently bounds source bytes, tokens, syntax nodes
and literal size.
