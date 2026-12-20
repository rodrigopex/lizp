# Lizp compiler

`python3 -B tools/lizpc --help` lists the compiler options. Run the
examples from the repository root with Python 3.10 or newer. Use a
separate output directory for each instance, package or machine.

| `--emit` | Output |
|---|---|
| `instance` (default) | Firmware-linked behavior, C manifest and package artifacts |
| `package` | `package.bvmp`, `package.inc`, `resources.json`; non-trait builds also emit a C manifest |
| `vm` | Fixed machine definitions in C and `vm_resources.json` |
| `vm-access` | `lz_vms.h` for the listed machines |
| `raw` | Trusted host fixtures only: `.bvm`, byte initializer and layout header |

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

An empty machine needs explicit `:stack-cells`, `:data-cells`,
`:binding-slots` (per bank), `:scratch-bytes`, `:package-bytes` and
`:fuel`. A preload supplies omitted minima. Reserve extra capacity for
larger replacement behaviors. `:sealed t` requires a preload and prevents
replacement. See [machine lifetimes](../../PROJECT.md#trait-backed-machine).

`std` supplies checked integer arithmetic and comparisons. A trait
selects the library; `(import std)` makes it available in the source.
The [Zephyr sleep binding](../../samples/zephyr/msleep/README.md) requires
an explicit sleep contract, package v2 and dedicated init/run functions.

## Editor checks and language server

`tools/lizp-lsp` serves editor requests over stdio. It uses the compiler's
scanner and the [build commands](../../spec/lizp-commands-v1.md) recorded by
`bvm_lizpc()`. Only the server needs `pygls`; see [Zed setup](../../editors/zed/README.md).

`frontends.lizp.analysis.check(arguments, directory=..., overrides=...)`
checks a `lizpc` invocation without writing files. Overrides supply unsaved
text by path. It reports warnings and at most the first error, with source
locations and macro expansion frames. `inspect()` also returns an index of
the declarations, scopes and references resolved during that check.

## Evaluation and typing

- Identifiers are case-insensitive. `(import device as d)` makes qualified
  names available; `(use d)` also exposes unqualified direct exports.
  Imports do not grant native permissions.
- Values are `bool` (`t`, `nil`), `i32` and `u32`. `void` means no result.
  Integer literals are decimal or use `#x`, `#b` or `#o`. A literal takes
  the expected integer type if given; otherwise it must fit `i32`.
  Explicit integer casts retain the low 32 bits and warn on potential loss.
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
