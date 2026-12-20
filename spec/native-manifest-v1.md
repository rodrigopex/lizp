# Lizp native declarations and C bindings

An application declares the C functions a behavior can call. `lizpc`
generates the manifest and checks the declared types; the C compiler checks
the prototypes against the supplied header. The [package verifier](package-v1.md)
checks the actual imports against firmware authority before execution.

## Declarations

```lisp
(interface 1)
(entry-abi :default 0 () void thread)
(defnative sampling.set-period
  :id 1 :args (u32) :returns void :effects nonblocking
  :binding adapter :c-function setup_set_period)
```

| Field | Contract |
|---|---|
| `interface` | One nonzero `u32` ID per interface. |
| `entry-abi` | Name, `u32` ID, ordered arguments, result, `thread` or `inline`, and optional fuel ceiling (1–65,535). ID 0 is the no-argument default. Without a ceiling the compiler uses the exact longest path. |
| `defnative` | Qualified name and unique keyword fields. `:id` is a nonzero `u32`. Optional `:kind` is `native.function`. |
| `:args`, `:returns` | Up to 255 `bool`, `i32` or `u32` arguments; one scalar result or `void` (no result cell). |
| `:effects` | `inline-safe`, `nonblocking` or `may-block`. Only `inline-safe` can run inline. Package v1 cannot import `may-block`. |
| `:binding`, `:c-function` | `adapter` or `frame` and a non-reserved C symbol with a full prototype. |

Declarations are literal, not macro-expanded. A firmware-linked instance
with only a default entry may omit `entry-abi` to infer a thread entry.
Otherwise declare the complete entry set. For portable behaviors the
`vm-trait` supplies the interface, input/result types and native catalog.

The positional form `(native name (args...) result symbol :id id
:effects effect :binding kind)` is also accepted for non-trait builds.
Keep IDs stable across compatible revisions. Do not reuse a retired ID
for a different contract. `NATIVE` encodes the ordinal in the sorted import
table, not a pointer or the native ID.

## Binding and permissions

- An `adapter` calls a typed function with `void *user` first and the
  declared arguments in order. The example binds
  `void setup_set_period(void *user, uint32_t period_ms)`. Use `bool`,
  `int32_t`, `uint32_t` and `void` as appropriate. Do not use varargs.
- A `frame` implements `int fn(struct bvm_native_stack *frame, void *user)`.
  Pop all arguments in reverse order with `bvm_native_pop`, then push
  results with `bvm_native_push`. Check each operation. Never retain the
  frame. Return the logical result count or a negative value for a VM
  fault. An application error such as `-ERANGE` is a declared `i32` result,
  not a negative wrapper return. Faults do not undo C side effects.
- C owns `user`, backing storage, descriptors and caller classification.
  Keep them valid for the lifetime of the verified view. Do not share
  writable instance storage. A grant authorizes a binding, not a context.
- Target-verified instances require explicit grants for all imports,
  including arithmetic helpers. In a fixed machine the exposed catalog is
  the allowed set. Source imports never add permissions.
- `--trusted-embedded` without grants authorizes the used declarations
  and can assign missing native IDs in qualified-name order, skipping
  explicit IDs. These IDs are local to the build. With explicit grants
  every ID must be declared. Never use this mode for external bytes.

See the [compiler guide](../frontends/lizp/README.md) and
[setup example](../samples/host/setup/README.md).
