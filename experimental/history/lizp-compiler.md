# Archived compiler internals and test scenarios

See the [current compiler guide](../../frontends/lizp/README.md) for v0.1.0.

Run `python3 -B tools/lizpc --help` from the repository root. Choose
[an embedded instance](#compile-a-verified-package-or-embedded-instance)
for default and named entries, or compile [a portable behavior](#portable-behavior-package-without-a-vm)
and [a machine](#trait-backed-machine-generation) against the same trait.

## Reading and expansion

The frontend reads syntax with half-open source spans, expands built-in,
template or restricted programmable macros, lowers scalar expressions to
typed stack IR and emits package v1 by default. It does not execute
behaviors or discover firmware exports.

Run from the repository root with
`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest frontends.lizp.tests.test_frontend frontends.lizp.tests.test_lower`
or `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest frontends.lizp.tests.test_package`
or `python3 -B -m frontends.lizp.expand --tier programmable input.lizp`.
Each source is limited to 1,000,000 bytes, 100,000 AST nodes, 128 macro
rewrites, depth 128, evaluator work 10,000, evaluator recursion 64, compile-time
value nodes 10,000, token length 256 characters, and 256-bit integers.
`dotimes` accepts literal bounds 0 through 16. AST nodes cache logical subtree
counts and heights; sharing a node in multiple positions counts once per
position. Rewrites, evaluator work, and value-node budgets are cumulative for
one source. Each CLI invocation creates a fresh reader and expander per input
file. A value budget counts newly constructed logical nodes once per value,
including collection roots and copied/shared child positions. Source syntax and
ordinary evaluator argument/variable references are borrowed and not charged
until copied into a constructed value. Depth is measured in parent-child edges:
the root occupies the current depth and a placed subtree must satisfy
`current_depth + subtree_height - 1 <= 128`. Programmable macros execute only in
the explicit interpreter. Configured reader, expansion, quotation, and evaluator
depths are clamped to 128 to stay below Python's recursion limit. Python
`eval`/`exec`, host imports and plugin loading are absent.

The reader supports ASCII identifiers, decimal and `#x`/`#b`/`#o` integers,
Booleans, proper lists, comments, and quote/quasiquote/unquote/splice. Radix
notations accept a sign after the prefix; they use the same token and integer
limits as decimal. Strings, dotted pairs, other reader dispatch, and nested
active quasiquote are deferred.
`&namespace.identifier` remains a symbolic identifier. `&rest` and `&body` are
parameter markers only and are not references during expansion. Scope-aware
walks preserve declaration and binder slots, initializer expressions before
`:type` metadata, quoted syntax, and executable `on`, entry, function, binding,
and assignment forms. Templates validate parameter references, splice position,
and nested quasiquotation at definition time. Template splicing requires list
syntax; programmable `nil` can represent an empty splice. `when` and literal
`dotimes` are production built-ins. `machine` and `bt` are not production
frontend macros. The programmable subset supports
quote/quasiquote, `if`, parallel `let`, lexically captured and mutually recursive
bounded `labels`, `gensym`, arithmetic/comparison, and syntax-list
`list`/`cons`/`car`/`cdr`/`null`.

Production diagnostics include source coordinates and nested macro call and
definition spans. Each generated identifier occurrence has its own source
span and expansion trace; copies of the same generated identifier share a
binding identity and a wire number.

## Portable behavior package without a VM

This host-only path reads one explicitly supplied trait file, not a machine
declaration or C header. The trait owns a stable, nonzero `u32` interface ID,
the fixed `u32` input/result contract, and ordinary keyword `defnative`
declarations with explicit native IDs, signatures, effects and C bindings:

```lisp
;; counter.lizp
(vm-trait counter :id 9100 :input u32 :result u32
  (defnative counter.step :id 17 :args (u32) :returns u32
    :effects nonblocking :c-function counter_step :binding adapter))
```

```lisp
;; policy.lizp
(behavior once :requires counter :input value
  (counter.step value))
(behavior twice :requires counter :input value
  (counter.step (counter.step value)))
```

```sh
python3 -B tools/lizpc policy.lizp --emit package --trait counter.lizp \
  --behavior once --out-dir build/portable-once
python3 -B tools/lizpc policy.lizp --emit package --trait counter.lizp \
  --behavior twice --out-dir build/portable-twice
```

Each command emits only `package.bvmp`, `package.inc`, and `resources.json`.
The normal frontend and package-v1 emitter calculate exact package, operand
stack, persistent/private data, binding-slot, fuel and verifier-scratch
requirements; no machine capacity is imposed. Only used native imports enter
the package. Valid C binding spelling or adapter/frame changes do not change
package bytes. C declarations are validated as trait metadata, but no C
prototype, header, implementation, wrapper or machine is read or emitted.

`--behavior` is optional with exactly one behavior and required with multiple
behaviors. Selection, like source identifiers, is case-insensitive. Duplicate
behavior names are rejected throughout the source. Every behavior header must
declare `:requires TRAIT :input LOCAL`; only the selected body is lowered and
its required trait must match the supplied trait. Distinct requirements may
coexist in one source. Requiring a trait imports its qualified native names
only for the selected behavior, without bare aliases. File-level `import`,
`use`, and `defmacro` retain existing rules: namespace directives are file-wide,
but only macros defined before the selected behavior are visible to its body.
The trait is the sole native
catalog, so these directives cannot obtain extra permissions. Private `defvar`
and `defun` declarations are supported in the selected body, with existing
initialization, typing and macro budgets. Original body, declaration, warning
and macro-expansion locations are preserved.

Trait files contain exactly one `vm-trait`; no composition or automatic file
discovery is supported. Options precede native declarations or body forms.
Native IDs/names, required options, signatures, effects and C binding metadata
are validated; behavior code cannot supply native declarations, interface
overrides, grants or public entries. For standalone output, `--trait` requires `--emit package` and
rejects `--declarations`, `--embedded-instance`, `--grant`, and
`--trusted-embedded`; `--behavior` requires `--trait`.

Standalone compilation does not generate machines or authorize deployment.

### Portable scalar `std`

Select `:libraries (std)` in a `vm-trait` and write `(import std)` in the
behavior source. The trait authorizes the bindings; a source import cannot
add authority. `std` supplies the checked `i32` and `u32` implementations of
the existing arithmetic and comparison operators. It exports no ordinary
function names, so `(use std)` is not needed. Literal folding and traits that
provide their own explicit bindings keep their existing rules.

Generated machines with `std` need `libraries/std` on the C include path.
Standalone packages do not read any C headers. See the
[host sample](../../samples/host/std/README.md) for a build and execution example.

## Trait-backed machine generation

This host-only path reuses the fixed-machine generator and current C API.
Supply the trait explicitly with `--trait`. `:implements` inherits its entire
native catalog, stable interface ID, and fixed `u32` input/result signature.
Do not repeat `defnative`, `:interface`, `:input`, or `:result` in the machine;
there is no per-native grant list.

```lisp
;; empty.lizp: all six capacity/fuel dimensions must be explicit.
(vm desk_counter :implements counter
  :stack-cells 4 :data-cells 8 :binding-slots 1
  :scratch-bytes 512 :package-bytes 512 :fuel 64)

;; preloaded.lizp: select a named behavior, not an inline body.
(vm loaded_counter :implements counter :preload once
  :package-bytes 512)
```

```sh
python3 -B tools/lizpc empty.lizp --emit vm --trait counter.lizp \
  --declarations api.h --out-dir build/trait-empty
python3 -B tools/lizpc preloaded.lizp --emit vm --trait counter.lizp \
  --behavior-source policy.lizp --declarations api.h --out-dir build/trait-loaded
```

`--behavior-source` is the explicit source containing the named `:preload`;
no file discovery occurs. It requires `:preload`, and `:preload` requires it.
Machine builds select with `:preload NAME`, not `--behavior`.
The selected behavior must require the supplied trait. Missing or incorrect
traits/preloads, mixed legacy/trait options, sealing without a preload,
and explicit capacities below any preload requirement fail before output.
Only omitted capacities are inferred from the real compiled preload.

Preload compilation uses exactly the standalone selection/lowering/emission
path above, preserving source locations, scope, macro order, and identical
package bytes. C header/prototype checks remain in machine C generation,
including adapters for unused inherited natives; standalone builds never read
the header. Ordinary generated native bindings use a `NULL` user context.
Outputs are `bvm_machine_NAME.c`, `bvm_machine_NAME.h`, and
`vm_resources.json`. The report includes the trait name, interface ID,
input/result types, complete native count and stable ID/type/effect contracts,
fixed capacities, and optional preload requirements, without source/build paths
or timestamps.

Compile the generated C and use the shared access header and generic initializer
described below. Initialization independently
verifies the embedded package with the ordinary admission path; there is no
trusted-preload bypass. Preloaded machines remain reloadable unless explicitly
`:sealed t`. Check init status and deinitialize before reinitializing.
This does not provide a target update service.

### Generated C entry point

The firmware build explicitly lists its trait-backed VM declaration files:

```sh
python3 -B tools/lizpc empty.lizp --emit vm-access \
  --vm-source preloaded.lizp --out-dir build/vm-access
```

This separate identity-only step emits `lz_vms.h`, without reading traits,
lowering behaviors, or discovering other files. Each input currently contains
exactly one VM. Repeat `--vm-source` for additional inputs. Run the per-VM
generation commands above once each, compile their `.c` files, and add their
output directories and `build/vm-access` to the include path. Build dependencies
must include every listed VM source and the generator Python modules.
Duplicate public names fail before writing the access header and name both
declaration locations. Input order and absolute paths do not affect linkage.
An undeclared name fails C compilation, not a runtime lookup.

```c
#include "lz_vms.h"

struct bvm_vm *vm = LZ_VM_GET(loaded_counter);
struct bvm_vm_load_result initialized = bvm_init(vm);
/* Check initialized.status; initialized.admission details verifier rejection. */
/* After BVM_OK, use bvm_vm_push_u32(vm, ...), run and pop as before. */
/* Call bvm_vm_deinit(vm) before reinitializing or releasing active bytes. */
```

`LZ_VM_GET` is a typed `struct bvm_vm *` expression, not an initializer.
For v1 machines use the generic initializer shown above.
Generated objects and their private backing have static storage; each carries
a reference to immutable config/optional preload provisioning. Deinit clears
runtime state but retains this reference, allowing generic reinitialization.
Objects are noncopyable, including before init; provisioning binds the runtime
to its original address. No allocation, registry, or execution is hidden in
access or init. An invalid preload returns the existing load result by value
and leaves an initialized empty VM that must be deinitialized before retry.
Native names beginning `lz_vm_` or `LZ_VM_` are reserved, as are the existing
generated machine prefixes.

### Optional fixed-machine sleep

The `zephyr.msleep` path requires a trait with `:libraries (zephyr)` and
`:msleep`, a machine with `:allow-msleep t` and a behavior explicitly
selecting `:package-version 2`. See the [sample and qualification
checklist](../../samples/zephyr/msleep/README.md). The generated binding
uses the exact immutable `.msleep` object as its user context.

Use `bvm_machine_NAME_init(policy)` and `bvm_machine_NAME_run()` instead
of generic `bvm_init` and `bvm_vm_run`. Application policy must qualify
the pinned target configuration and every co-exposed native sequence,
and authorize the caller. An import or context enum cannot authorize
sleep. The stock sample refuses qualification. QEMU evidence is limited
to the documented test configuration, not general blocking-native support.

## Host portability regression

The fixtures in `tests/fixtures/vm_generated/` use the
shared `trait.lizp` and named behaviors in `replacement.lizp`. No machine
declaration or C header is read when compiling the standalone behavior:

```sh
python3 -B tools/lizpc tests/fixtures/vm_generated/replacement.lizp \
  --emit package --behavior stateful \
  --trait tests/fixtures/vm_generated/trait.lizp --out-dir build/portable-stateful
```

The normal host CMake build wires this compilation once into
`generated/vm/stateful/`, and separately generates two initially empty VMs:
`demo` has 4 stack cells, 8 data cells, 1 binding slot per bank, 512 scratch
bytes, 512 package bytes and 64 fuel; `empty` has 8/32/2 cells or slots,
4096 scratch bytes, 2048 package bytes and 256 fuel.
Both implement the same `counter` trait and expose its entire native catalog.
`generated_vm_portability` initializes both via one `lz_vms.h` and
`bvm_init(LZ_VM_GET(name))`, loads the same immutable byte array into both,
and uses one push/run/pop helper. It compares the array with the actual
standalone `.bvmp` file, checks independent persistent counters and exact
native arguments/effects, and confirms preload byte parity on separate
reloadable and sealed VMs. Those preload builds recompile the same named
source for firmware embedding; the two empty portability VMs do not.

The separately compiled `larger` behavior fits `empty` but exceeds `demo`'s
data capacity. Rejection must report `BVM_PACKAGE_DATA_CAPACITY` and preserve
the old behavior, state and staged input, then (in a separate scenario) an
unread result. Hand-assembled negative packages independently exercise malformed
framing, wrong interface ID, wrong result signature, absent native ID, mismatched
native effects, and excess data. No native executes during admission.

```sh
cmake -S . -B build/portable-release -DCMAKE_BUILD_TYPE=Release
cmake --build build/portable-release
ctest --test-dir build/portable-release --output-on-failure
```

Machine limits remain fixed after generation. Stack/data units are 32-bit
cells; binding slots are per bank; scratch/package limits are bytes.
Empty VMs require all six explicit bounds (at least one stack cell, one fuel
unit, 66 package bytes and 8 scratch bytes). Data and binding capacity may
be zero: generation uses `NULL`, not zero-length arrays. Omitted preload
bounds are inferred; explicit bounds must fit. A minimal preload need not
leave capacity for a larger replacement. Keep machine and package outputs
in separate directories. Generated storage separates immutable preload bytes,
stack, data, two binding banks and reusable verifier scratch. The C caller
keeps loaded package bytes live and immutable until successful replacement
or deinit; the VM does not copy them.

This tests idle replacement on the host, not a target loader or OTA.

## Lowering API

Call `lower_sources({filename: text, ...}, fixtures=..., interfaces=..., tier=...)`
from `frontends.lizp.lower`. The result contains `Behavior` IR and source-located
cast warnings. A source error raises `Diagnostic`; invalid host descriptors
raise `ValueError`. For example:

```python
from frontends.lizp.lower import lower_sources
from frontends.lizp.ir import Effects, Scalar
from frontends.lizp.resolve import (
    EntryBinding, FixtureExports, FixtureInterface, intrinsic_binding,
)

result = lower_sources(
    {"counter.lizp": """
        (behavior counter
          (defvar n 0 :type u32)
          (defentry bump ((step type.u32)) :returns u32
            (setf n (+ n step)))
          (defentry-default () n))
    """},
    fixtures=FixtureExports(intrinsics=(
        intrinsic_binding("+", Scalar.U32, 51, Effects.INLINE_SAFE),
    )),
    interfaces=(FixtureInterface("counter", 7, (
        EntryBinding(None, 0), EntryBinding("bump", 20),
    )),),
)
```

## Compile a raw test fixture

`tools/lizpc fixture.lizp --emit raw --out-dir build/fixture` takes one
source file with one behavior and a default entry. Raw mode
supports scalar results but no named entries or data slots. Optional
top-level declarations give C natives a Lizp name and signature:

```lisp
(native calc.add (i32 i32) i32 native_add)
(import calc)
(behavior answer (calc.add 7 3))
```

Arguments are `bool`, `i32` or `u32`; the result can also be `void`.
`native_add` is a C function you supply with the `bvm_native_fn_t` stack-frame
signature; `lizpc` does not discover or generate implementations. The `.bvm`
file holds only instructions, the `.inc` file renders the same bytes for C,
and `_layout.h` declares the required stack capacity and native table. Include
the layout after the C native declarations in the translation unit that runs
the program. Only used natives appear in the table.

This is for trusted test fixtures used with the internal `bvm_exec_raw()`.
For application code, use [instance output](#compile-a-verified-package-or-embedded-instance) and run
the generated behavior with `bvm_exec_inst()`.

## Package emitter

Call `emit_package(behavior)` from `frontends.lizp.package` with one lowered
`ir.Behavior`. It returns an immutable `CompiledPackage`: `.data` is the
deterministic package-v1 byte sequence and `.report` is a frozen standard-library
dataclass resource report. The report gives total package bytes, maximum
per-entry operand stack cells, total data cells, import binding slots, maximum
portable verifier scratch quota, and the persistent/private cell breakdown.
Each entry report includes its stable ID, slice byte length, instruction count,
exact stack peak, and exact longest-path fuel claim.

Entries and imports are serialized in increasing stable ID order; import
operands use their resulting zero-based import ordinal. Forward branch targets
are absolute offsets within their own entry slice. The compatibility fingerprint
is the canonical package-v1 interface digest. Emission rejects values that do
not fit their specified wire widths and unsupported IR values rather than
truncating them. The resource report is a compiler claim, not an admission
decision: use the independent host analyzer in `tools.bvm_package` with explicit
firmware contracts and provisioning to validate emitted bytes. The emitter and
host analyzer share Python code-slice resource analysis and fingerprint
encoding; the C verifier remains independent.

## Compile a verified package or embedded instance

`--trim-discarded-reloads` is optional for v1 `--emit package`
and `--emit instance` builds without `--trait`. It removes `LOAD x; DROP`
immediately after `STORE x`, provided no label intervenes and both
instructions name the same slot. Value-producing assignments, the store,
and the expression that computes its value stay in place. The compiler
validates the original IR and recomputes the rewritten package's resource
claims. Verified and trusted embedded builds can use the flag; the
default output is unchanged.

Put the interface, entry ABI, and native declarations in the trusted `.lizp`
source. Use keyword-based `defnative` to expose a C function:

```lisp
(interface 4100)
(entry-abi :default 0 () i32 thread 8)
(defnative sampling.set-period
  :args (u32) :returns i32 :c-function sampling_set_period
  :id 11 :effects nonblocking :binding adapter)
(import sampling)
(behavior setup (sampling.set-period 1000))
```

Keywords can appear in any order; unknown and duplicate keywords are errors.
`:kind` defaults to `native.function`, the only supported kind. Variable,
constant, and structured bindings are deferred. `:returns` is `void` or
one scalar type. The older positional `native` form still works for migration;
`--emit raw` continues to use its existing positional form.

`entry-abi` gives the public entry name, stable ID, argument types, result type,
execution profile, and an optional fuel ceiling, in that order. Use `:default`
only with ID `0`. If the ceiling is omitted, the generated C authority uses
the compiler's exact longest-path instruction count. Specify a ceiling when
firmware intentionally limits the budget for separately built behaviors.
`:binding adapter` generates a wrapper for a typed C function;
`:binding frame` links a handwritten wrapper. The C compiler still checks
the prototype in the trusted declarations header.

```sh
tools/lizpc tests/fixtures/native_setup/setup.lizp \
  --declarations sampling.h --embedded-instance bvm_behavior_setup \
  --grant 11 --grant 12 --grant 13 --grant 21 --out-dir generated
```

Instance output is the default. It requires both `--embedded-instance NAME`
and `--declarations HEADER`; `--emit instance` selects it explicitly.
Legacy non-trait `--emit package` requires `--declarations`; portable
`--emit package --trait` instead uses the trait workflow above.
For compatibility, `--emit package --embedded-instance NAME`
continues to produce an embedded instance (including with
`--trusted-embedded`). `--emit raw` is an explicit test-fixture workflow and
does not accept package build options.

`--declarations` is a portable relative C include spelling; absolute paths,
backslashes, empty components, and `.`/`..` traversal components are rejected.
The output directory receives `package.bvmp`, initializer-only `package.inc`,
deterministic portable `resources.json`, and declaration-derived
`bvm_manifest.h`/`bvm_manifest.c`. Lowering warnings, including lossy explicit
casts, are printed to standard error with source spans and do not enter artifacts.
No JSON input is needed. For verified output, firmware must explicitly grant
native IDs; declarations in a package's source do not grant permissions at
runtime. Verified output continues to require explicit native IDs and grants.

For a behavior built into firmware, instance output requires
`--embedded-instance bvm_behavior_<name>` and `--declarations HEADER`; pass
`--grant <id>` for each granted native. A behavior with
no `entry-abi` declarations may infer its sole no-argument default entry as
ID `0` in thread context; its result type comes from typed lowering and its fuel is the emitter's
exact bound. This applies to verified and `--trusted-embedded` output. An
explicit `(defentry-default () ...)` is also supported. Legacy non-trait package
builds without `--embedded-instance` require explicit `entry-abi` declarations, and
named entries still require declarations. If any entry ABI is explicit,
declare all entries explicitly. Keep the interface and native declarations.
Include the generated instance
header and pass the generated `struct bvm_behavior` by address to
`bvm_exec_inst()`. See [Hello World on Zephyr](../../samples/zephyr/hello/README.md).
For a named entry with no arguments, pass the header's generated
`BVM_BEHAVIOR_<NAME>_ENTRY_<ENTRY>` selector to `bvm_exec_inst_entry()`.
Selectors uppercase the names and turn hyphens into underscores; colliding
entry names are rejected. To link multiple embedded behaviors, generate each
in its own output directory with a distinct instance name.

`--trusted-embedded` is an explicit opt-in and requires
`--embedded-instance`. It checks the serialized package on the build host and
emits directly linked C descriptors; the resulting firmware must define
`BVM_TRUSTED_EMBEDDED`. In this mode, native declarations may omit `:id`.
The compiler assigns deterministic numeric IDs by sorting qualified native
names and skipping IDs explicitly reserved by declarations. Do not pass any
`--grant` when using automatically assigned IDs. Firmware-linked declarations
are trusted: imports actually used by the behavior are authorized by those
declarations. Unused declarations are not linked as native descriptors.
Explicit IDs remain valid and are reserved while assigning missing IDs.
Every declaration must still include both `:effects` and `:binding`, and the
host build checks the package against the declared native interface. The
`.bvmp` remains a host artifact and is not linked into firmware.

The Hello World and calculator samples each opt into trusted embedded mode in
their own `prj.conf`; this does not change the project-wide default.
Do not use this mode for separately supplied behavior
bytes; those require verified package admission and firmware grants.

Generated adapter bindings call the declared symbol through a parenthesized
function designator, so a function-like macro cannot replace the checked call.
The declarations header must provide full prototypes and the implementation must
be linked. A C binding symbol may serve multiple native IDs only when every row
uses the same binding kind and compatible C prototype: frame rows all share
`int (*)(struct bvm_native_stack *, void *)`; adapter rows must have identical
ordered scalar argument and result types. Generated parameters, locals and
internal names use the reserved `bvm_manifest_` prefix. Binding symbols must
also avoid C keywords and the standard-header external identifiers reserved by
[C11 N1570 §7.1.3 and §7.31](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf).
This includes unsuffixed `<math.h>` names and their `f`/`l` precision variants,
the optional `<threads.h>` API, time functions, wide-character I/O, and future
`<complex.h>` names. C11 §7.31 future-library rules apply to the specified
families: `str`, `mem`, `wcs`, `is`, and `to` followed by a lowercase letter;
`atomic_` and `memory_` followed by a lowercase letter; and `cnd_`, `mtx_`,
`thrd_`, and `tss_` followed by a lowercase letter. `wmem` is not
blanket-reserved: only standard functions such as `wmemcpy` are rejected.
Unrelated application identifiers remain usable.

`FixtureExports` contains explicitly supplied scalar `Native` and
`ConstantExport` descriptors. The separate `intrinsics` are trusted fixture
wrapper descriptors for language operators, not source imports. An operation
that needs a runtime wrapper fails if the corresponding descriptor is absent
or its effects are incompatible with the entry profile. Fixture authors assign
all numeric IDs and effects. These Python objects do not provision wrappers,
grants or capacities and do not define or load a native manifest. Entry
bindings supply source names, stable IDs and profiles; argument/result types
in the IR come from the source. Each behavior in one `lower_sources()` call
must have a distinct interface ID. Compile compatible revisions of the same
interface in separate calls. The C test fixture must independently
declare the expected interface and native signatures.

Each file expands independently. File-level `(import namespace [as alias])`
and `(use namespace)` directives apply throughout that file. Importing exposes
qualified names in the namespace and its descendants. `use` exposes only the
direct exports of the selected namespace, with aliases supported for nested
qualifiers; repeated exposure of the same canonical export is not ambiguous.
An alias keeps the original qualifier available. Exposure that collides with a
reserved built-in or whose short name does not read as a symbol is rejected
(for example, `app.-1` is spellable only when qualified). Multiple non-reserved
candidates are diagnosed when the short name is used. Lexical variable and
private function bindings are resolved before unqualified fixture lookups in
their respective positions.
`type` is automatically available and exposed and cannot be aliased or
introduced as a short macro or export name; `app.type` remains accessible
qualified. The scalar compiler accepts only unqualified macro names and
rejects collisions with exposed exports, even if the exposure follows the
macro definition. These checks do not restrict the standalone expander.
`u32`, `type.u32`, `u32.max` and `type.u32.max` refer to the same respective
type and limit. Alias and type spelling differences survive only in debug
locations, not in numeric bindings or instruction operands.

### Evaluation and typing

- Arguments, `let` initializers, and sequenced expressions evaluate
  left-to-right. `let` introduces all bindings together for its body
  (initializers see the outer scope). `setf` updates an existing cell of the
  exact type and yields the assigned value. Shadowing a variable creates a
  separate binding. Private functions use declaration parameters and behavior
  state, never caller locals. Calls evaluate all arguments once, even unused
  ones, and are inlined without recursion.
- A number literal takes a representable contextual integer type when one is
  implied by the expression, binding annotation, or signature, otherwise it
  defaults to `i32`. A variable's declared or inferred type is fixed. A
  private function has one signature, checked at its declaration even if
  unused: parameter types must follow uniquely from declared types or body
  constraints, not from call-site specialization or selecting a default
  signedness for an ambiguous parameter. For example, `(< x -1)` implies
  `i32`, `(< x #x80000000)` implies `u32`, and `(< x 0)` by itself leaves
  `x` ambiguous. An integer literal with no type context still defaults to
  `i32` and errors if it cannot fit. Results infer from the body if
  `:returns` is absent. Entries use the same typed parameter and result syntax.
- `if` tests and `and`/`or`/`not` operands must be Boolean (`t`/`nil`).
  `and`/`or` short-circuit left-to-right, with empty identities `t` and `nil`.
  A known `nil` operand of `and`, or `t` operand of `or`, fixes the result
  without changing which operands are reached at runtime.
  An `if` with no else is for effects and returns no cells. When used for a
  result, the two branches of a three-arm `if` must have the same type or both
  return zero cells. In an effect position, each branch discards any result.
  Non-final sequence expressions and a `:returns void` body are effect
  positions. Empty bodies and `(progn)` produce zero cells. `nil` is not
  `void`. The built-in `when` expands to a three-arm `if` with a `nil`
  alternative; use it in an effect position when its body is not Boolean.
- `+`, `-`, `*`, `/`, `=`, `/=`, `<`, `<=`, `>`, `>=` are binary, on equal
  concrete integer types. Literal-only computations can fold; scalar
  arithmetic with known overflow or a known zero divisor fails even in a
  branch that need not execute. Equal known `if` branches also make the result
  known without suppressing any observable effects of evaluating the condition
  and selected branch. The compiler does not propagate values through
  mutable slots or calls. A fixture runtime wrapper must check overflow,
  signed `i32.min / -1`, and zero divisors; division truncates toward zero.
  Explicit cross-signedness integer casts preserve the low 32 bits and warn
  unless proven lossless. A direct integer literal inside a cast is a
  mathematical integer and may explicitly truncate to the destination;
  casts of other expressions do not change how those expressions are typed.
- `defvar` accepts a pure constant scalar initializer and optional suffix
  `:type`. Initializers may use type limits, fixture constants, and constant
  scalar operations, not reads of state, calls to functions or fixture
  natives, or assignment. They become slot records, not startup code.
  State initializes once per instance; a default entry is not a constructor.
  Direct expressions make an implicit default; `defentry-default ()`
  declares an explicit one. They cannot coexist. Named-only behaviors are
  valid; every behavior needs at least one entry and exact fixture entry-name
  bindings. The default must have ID 0 and zero arguments.

### IR and package invariants

- `Behavior.entries` and `Behavior.imports` are in increasing numeric ID order.
  A `NATIVE` instruction carries the canonical descriptor; its wire operand
  is that descriptor's **ordinal** in `Behavior.imports`. `Slot` order
  is the wire ordinal for `LOAD` and `STORE`. `PUSH` holds a typed `Cell`;
  use `Cell.bits` for the v1 bit encoding. `None` as a result type means
  **zero** result cells. It is never a wire type or a slot type.
- The initial stack is exactly the entry's arguments in declaration order
  (bottom first), and `HALT` sees exactly the entry's result vector. Every
  `JZ` consumes a Boolean; labels denote the next real instruction.
  Branches are forward only, both edges of a `JZ` are structurally
  possible, and all joins have equal ordered type vectors. There are no
  inter-entry calls. `Instruction.span.trace` records macro provenance;
  `inlined_from` records enclosing private call sites. Ignore these fields
  when encoding. The C verifier independently checks code lengths,
  offsets, exact stack/fuel claims and scratch capacity.
- User state slots come first in declaration order and have a
  `persistent_name`. All remaining slots have `persistent_name=None`: one
  typed, zero-initialized backing cell for each lowered `let` binding or
  parameter (including entry parameters), with no slot reuse. A
  private slot enters the emitter's lexical environment only after its
  initializing store; every path to a private load has such a store in the
  current invocation. Entry arguments are spilled in reverse stack order
  before the body. Inlined callees see only their own private cells and user
  state. A fault may leave old bits in a private cell, but a later
  invocation cannot read those bits before its own initialization.
  `persistent_cells + private_cells == len(slots)` is the v1 data capacity
  claim, **not** a separate local area. The package verifier enforces typed
  slots, not source-level privacy or definite initialization. Those
  guarantees apply to compiler output, not to an arbitrary admitted package.
- At most 128 nested scalar expression/declaration or inlined expression
  levels, 32 active inlined calls and 100,000 lowering visits/IR instructions
  (including label pseudo-instructions) per behavior are supported. Package
  v1 can impose smaller limits, including 65,535 total encoded code bytes.

Runtime handles, typed event entries and fields, arrays, floats, other
integer widths and static feature configuration are not supported.
