# Lizp Type System and Numeric Semantics

Archived design. See [current scalar semantics](../../frontends/lizp/README.md#evaluation-and-typing) for the implemented subset and [Type System Integration](PROJECT.md#13-type-system-integration) for the historical design.

**Status:** Language design, not implemented in full. The decisions below distinguish established semantics from [open details](#10-remaining-design-questions). This specification does not extend the frozen [ISA v0](../../spec/isa-v0.md) or change the [original plan](PLAN.md#current-phase). Zephyr remains the sole firmware target.

## 1. Static types and the built-in namespace

The host compiler resolves all types and infers them when unambiguous. Types have predictable representations and storage requirements for interoperability with C interfaces and structured messages. Runtime values need no type tags, boxing, garbage collection, or dynamic type inference. Numeric behavior must not depend on native C overflow, promotion, or conversion quirks.

The reserved `type` namespace contains built-in types, type constructors, conversion operations, and type-associated constants. It is automatically exposed in every file: `type.u32`, `type.array`, `type.ref`, and `type.u32.max` can also be written `u32`, `array`, `ref`, and `u32.max`. No `(import type)` or `(use type)` is required. Both spellings have the same canonical identity. Imported names must not silently replace built-ins; user-defined types belong to their declaring library or application namespace.

| Canonical type | Meaning | 32-bit BVM cells |
|---|---|---:|
| `type.bool` | Boolean | 1 |
| `type.i8`, `type.u8` | Signed and unsigned 8-bit integers | 1 |
| `type.i16`, `type.u16` | Signed and unsigned 16-bit integers | 1 |
| `type.i32`, `type.u32` | Signed and unsigned 32-bit integers | 1 |
| `type.i64`, `type.u64` | Signed and unsigned 64-bit integers | 2 |
| `type.f32` | 32-bit floating point | 1 |
| `type.f64` | 64-bit floating point | 2 |
| `type.void` | No returned value | 0 |

These are the designed stack widths, not a list of types supported by the current VM. A sub-cell value's declared type still determines its numeric range. Persistent state and native data may use their natural storage widths rather than the operand-stack representation. Integer limits such as `type.u8.max` (`u8.max`, 255) and `type.i32.min` (`i32.min`, −2147483648) have their associated type and require no dedicated runtime storage.

## 2. Inference, literals, and annotations

### Numeric literal notation

Integer literals use Common Lisp notation. All supported bases take the same contextual typing rules.

| Base | Example representing 255 |
|---|---|
| Decimal | `255` |
| Hexadecimal (`#x`) | `#xff` |
| Binary (`#b`) | `#b11111111` |
| Octal (`#o`) | `#o377` |

Numeric separators such as `1_000_000` and `#xffff_ffff`, and C-style notation such as `0xff`, are not supported as numeric literals. Floating-point literals use decimal or scientific notation, e.g. `3.14`, `-0.25`, or `1.0e3`. Other Common Lisp numeric formats are outside the initial specification.

### Inference and contextual typing

The compiler infers types from literals, variable initializers, function arguments and results, native signatures, schema properties, structured message descriptors, symbolic references, and expression operands. An inferred or declared variable type is fixed; reassignment cannot change it. Functions can omit annotations only when their types can be inferred unambiguously.

```lisp
(defvar count 0)                 ;; i32 by default
(defvar count-u 0 :type u32)
(defvar enabled t)               ;; bool
(defvar voltage 3.3)             ;; f32 by default
(defvar precise 3.3 :type f64)

(defun increment ((value u32))
  :returns u32
  (+ value 1))                   ;; 1 is u32 here
```

An integer literal starts as a compile-time integer. It takes the expected type when its value fits, including in native arguments, initializers, properties, and arithmetic. For example, `1000` in `(kernel.sleep 1000)` takes `u32` if the exported signature expects `u32`. Without context it defaults to `i32`; an out-of-range literal is an error, not a request for automatic widening. A floating-point literal takes an expected floating-point type or defaults to `f32`. Convert directly from the literal to the expected precision, including in an explicit form such as `(f64 3.14)`, without first rounding to `f32`.

`defvar` uses `:type`, function signatures can annotate parameters as `(name type)` and results with `:returns`, `let` can infer from each initializer, and `deffeature` declares property types explicitly. A typed event field such as `ev.temperature` can supply an inferred local or parameter type.

## 3. Conversions and mixed-type expressions

An implicit conversion between primitive numeric types is allowed in initialization, assignment, function arguments, and return values only if **every** source value can be represented exactly in the destination. For example, `u16` → `i32` is allowed; `u32` → `u16`, `i32` ↔ `u32`, and `u32` → `f32` are not. A shared representation does not permit implicit conversion between distinct types, between enum types, or between either and its underlying primitive type. Contextual typing of a literal is not a conversion from an already-typed value.

Explicit conversion uses `(type.u8 value)` or `(u8 value)`. Integer conversions preserve the low-order bits and use two's-complement interpretation for signed destinations: `(u8 1000)` is `232`, `(u8 -1)` is `255`, and `(i8 255)` is `-1`. Explicit integer narrowing does not cause an arithmetic overflow fault. The compiler warns about potentially lossy explicit conversions and may omit the warning when it proves the value is representable. Warnings do not add target logging.

Arithmetic and numeric comparisons require operands of the same concrete numeric type, even when one could otherwise widen losslessly. Lizp does not use C promotions. For `a : u16` and `b : u32`, `(+ a b)` is an error and `(+ (u32 a) b)` is valid. A literal in `(+ a 1)` can take the type of `a`; the result is `u16`, not `i32`.

## 4. Integer arithmetic and bitwise operations

Ordinary integer `+`, `-`, `*`, and `/` are **checked**. The result must fit the operand type. Reject statically known overflow or division by zero; otherwise report a controlled execution fault through the BVM execution interface. For example, `(+ (u8 255) 1)`, `(/ i32.min -1)`, and `(/ 100 0)` are compile-time errors. Incrementing a runtime `u8` value of 255 faults instead of wrapping. Integer division truncates toward zero (`(/ -7 3)` is `-2`). A proposed remainder operation, `rem`, follows that quotient rule: for a representable quotient `q`, `a = q * b + remainder`, so `(rem -7 3)` is `-1`. A separate mathematical modulo operation is not decided.

The `math.wrap` and `math.sat` subnamespaces provide explicit `add`, `sub`, and `mul` policies. Wrap reduces modulo $2^w$ for operand width $w$ and interprets signed results as two's-complement bit patterns. Saturation clamps to the type's minimum or maximum. Both follow `import`, `as`, and `use`; policy selection happens at compile time. Typed native functions can implement the operations without new BVM instructions.

| Operation on `u8` values 250 and 10 | Result |
|---|---|
| `(+ a b)` | Overflow |
| `(math.wrap.add a b)` | 4 |
| `(math.sat.add a b)` | 255 |

Integer bitwise operations use the `bitwise` namespace, with `bw` as the recommended alias. Non-shift binary operations require equal concrete integer types after contextual literal typing and preserve width and signedness: `(bitwise.xor (u8 10) 30)` is `u8` 20, and `(bitwise.not (u8 0))` is `u8` 255. Exposing `bitwise` cannot silently override Boolean `and`, `or`, or `not`. Symbolic bitwise forms such as `&`, `|`, `^`, `~`, `<<`, and `>>` are deferred; `&` remains the symbolic reference prefix.

| Operation | Behavior |
|---|---|
| `bitwise.and`, `bitwise.or`, `bitwise.xor` | AND, OR, and XOR on integer bit patterns |
| `bitwise.not` | Complement within the operand width |
| `bitwise.shl` | Left shift, discarding bits beyond the width |
| `bitwise.shr` | Logical right shift, zero filling |
| `bitwise.sar` | Arithmetic right shift, extending the sign bit |

Shifts preserve the type of the shifted operand. A count must be non-negative and less than the operand width. Invalid counts are compile-time errors when known and controlled faults otherwise. Discarded bits are not arithmetic overflow, and the implementation must not rely on undefined or implementation-dependent C shifts. For example, `(bitwise.shl (u8 1) 3)` is `8`, `(bitwise.shr (u8 128) 1)` is `64`, and `(bitwise.sar (i8 -8) 1)` is `-4`. The proposed count type is `u32` independently of the shifted type; allowed signedness for `bitwise.sar` remains open. Rotations, population count, and other specialized operations are later extensions.

## 5. Floating point and Booleans

Runtime floating point is optional. A Zephyr firmware build can export `f32` operations, `f64` operations, both, or neither. The compiler and independent verifier must check the firmware manifest; host support does not imply runtime support. Host evaluation and the deferred static backend may support floating-point computation independently.

| Explicit float-to-integer input | Result |
|---|---|
| In-range finite value | Truncate toward zero; preserve integral values |
| Finite value above or below the destination range | Clamp to the corresponding limit |
| Positive or negative infinity | Destination maximum or minimum, respectively |
| NaN | Zero |

Thus `(i32 -42.9)` is `-42`, `(u8 1000.5)` is `u8.max`, and `(u32 -100.5)` is `u32.min`. Potential information loss is a compile-time warning, including when the exact input is known only at runtime. Implement this deterministically without out-of-range native C casts. Other integer/float conversions follow the lossless implicit rule; exact rounding for integer-to-float and float-to-float, and special-value behavior for floating-point arithmetic, remain open.

`t` and `nil` are `bool` values. Conditions require `bool`, not Lisp truthiness or integer coercion: `(when counter ...)` is invalid when `counter` is numeric; `(when (/= counter 0) ...)` is valid. `and` and `or` short-circuit, and `and`, `or`, and `not` take and return Boolean values. Boolean operations are distinct from integer bitwise operations, and Boolean values do not implicitly convert to or from numeric types.

## 6. Compound types, references, and native channels

Static configuration and runtime behaviors share the type system, not necessarily the same storage representation or available operations.

| Capability | Deferred static configuration | Runtime behavior |
|---|---|---|
| Fixed-width integers and Booleans | Supported by design | Supported by design; widths staged |
| Floating point and bitwise operations | Host evaluation | When provided by the target |
| Strings and arrays | Schema-validated values | Bounded storage, when supported |
| Structured data | Typed configuration | Statically allocated or borrowed |
| Feature and native references | Symbolic identities | Typed handles or binding IDs, when exported |
| Enums and distinct types | Supported by design | Supported by design; representation follows the underlying type |
| Arbitrary lists and arbitrary-precision integers | Compile-time only | Not supported |
| Optional values | Deferred | Deferred |
| Nullable references | Not supported | Not supported |

### Arrays, strings, and structured data

`(type.array u32)` denotes a variable-length static array, and `(type.array u32 4)` fixes the length. Quoted lists remain the literal static-array syntax. Runtime arrays must have statically bounded storage; they do not grow dynamically. Structured fields such as `ev.temperature` have types supplied by native descriptors. Nested values, construction, mutation, and lifetimes need a separate design. Function values, if supported by host macros, are outside the initial runtime design.

Strings use C-compatible null termination. Runtime strings must have bounded storage. The proposed syntax is `string` for a static configuration string and `(string 32)` for a bounded string. The proposed capacity counts bytes and includes the terminator, so `(string 8)` would use eight bytes and hold at most seven non-null bytes, as in C `char value[8] = "hello";`. UTF-8, byte-based length, embedded-null rejection, bounds validation, mutation, copying, ownership, and borrow lifetimes remain proposed or open. A binary buffer such as `(array u8 32)` is separate and requires no terminator.

### Non-nullable references and native channels

`(type.ref network.interface)` (or `(ref network.interface)`) constrains a feature reference to a compatible schema. A feature whose schema extends `network.interface` satisfies the constraint, transitively. See [schema inheritance](STATIC_CONFIGURATION.md#4-schema-inheritance) for the configuration rules. References are opaque and statically typed. `&feat.eth` may have type `(ref network.interface)`, `&feat.cloud` type `(ref mqtt.client)`, `&dt.label.uart0` type `dt.node`, and `&zbus.obs.monitor` type `zbus.observer`. No reference grants raw memory access or pointer arithmetic. A usable static reference does not imply a corresponding runtime export.

References are non-nullable and must identify valid declared objects. `(defvar channel nil :type zbus.channel)` is a compilation error: `nil` is Boolean false, not an absent object. Native integrations must not expose unchecked null handles as valid references. Optional values are deferred; operations that can fail to supply a valid reference must use an explicit status or error contract, whose details belong to the native error-handling specification.

`(zbus.channel.declare sensor-data sensor-message)` associates `&zbus.chan.sensor-data` with the declared message type. The compiler validates the association against the target's exported interface. The declaration describes an existing native channel: it does not instantiate, allocate, initialize, or subscribe to it. C owns the actual channel and its storage. The compiler derives the type of `ev` in `(on &zbus.chan.sensor-data (ev) ...)` from the association. It checks field existence and types, numeric operands, native message arguments, and channel/message compatibility. The compiler may use parameterized native reference types internally without requiring developers to spell them out.

## 7. Enumerations and distinct user-defined types

### Enumerations

`defenum` introduces a distinct type with an underlying integer representation. The default is `i32`; `:type` selects another integer type. Bare members are numbered from zero, and an explicit `(member value)` sets the number for that member. The next bare member is numbered one higher than the preceding member's value. Reject any value, explicit or inferred, that does not fit.

```lisp
(defenum controller.state
  :type u8
  idle            ;; 0
  running         ;; 1
  (failed 10)
  recovering)     ;; 11
```

Members belong to the enum's namespace, e.g. `controller.state.running`. They follow ordinary `import`, `as`, and `use` rules and can infer a variable's enum type. Compare values of the same enum using `=`. Different enum types and raw integers are incompatible even when their storage matches; ordinary numeric operations are not implicitly available. An explicit conversion to the underlying integer may be supported. Conversion from an integer must not introduce an invalid member; validation and failure semantics are open.

For a native C enum, the manifest describes its identity, named numeric members, actual storage width and signedness, and associated native signatures and fields. Imported enums use the manifest representation, not the Lizp default. `:type u8` on a Lizp enum does not imply a matching C layout. The integration must validate binary compatibility or convert explicitly at the boundary. The compiler and verifier track enum identity without runtime tags or symbolic lookup.

### Distinct user-defined types

`deftype` introduces a distinct semantic type, not a transparent alias. Transparent aliases like C `typedef` are outside the initial design. Types in the same namespace or with the same underlying representation remain incompatible with one another and with their underlying primitive types.

```lisp
(deftype units.milliseconds u32)
(deftype units.millivolts u32)
(defvar timeout 1000 :type units.milliseconds)
(defvar voltage 3300 :type units.millivolts)

(setf timeout voltage)                       ;; Error: different types
(setf timeout (units.milliseconds voltage))  ;; Explicit cast, not a unit conversion
(k.sleep (u32 timeout))                      ;; Explicit cast to the primitive
```

The contextual literal takes the expected distinct type if it fits the underlying representation. Explicit casts may change semantic identity and representation; potentially lossy casts follow the normal warning rules. No cast automatically changes units. Declaring libraries and applications own their type names and can organize them in subnamespaces; these names follow the ordinary namespace rules.

The proposed arithmetic rule permits operands of the same distinct numeric type and preserves that type in the result, e.g. `(+ timeout 500)` with `500` contextually typed as `units.milliseconds`. Mixing semantic types requires an explicit cast. The exact permitted operation set remains open; Lizp does not perform dimensional analysis. Distinct types keep their underlying representation; the compiler and verifier keep their semantic identity without per-value tags.

## 8. Combined example

The firmware in this example exports the channels, message descriptors (`ev.temperature` is `i16`), and native operations used below. Native code provisions resources, binds event entries, and provides a context that permits blocking for `wait`. The example is illustrative, not a shipped interface or complete error-handling policy.

```lisp
(import kernel as k)
(import math as m)
(import bitwise as bw)
(import zbus)
(use zbus.chan)

(zbus.channel.declare sensor-data sensor-message)
(zbus.channel.declare alarm alarm-message)

(deftype units.milliseconds u32)
(defenum controller.state idle running failed)

(defconst temperature-limit (i16 50))
(defconst alarm-mask (u8 #b00000001))

(behavior controller
  (defvar state controller.state.idle)
  (defvar timeout 1000 :type units.milliseconds)
  (defvar samples 0 :type u32)
  (defvar alarms 0 :type u16)
  (defvar flags #x00 :type u8)
  (defvar enabled t)

  (defun critical-temperature-p ((temperature i16))
    :returns bool
    (> temperature temperature-limit))

  (on &sensor-data (ev)
    (setf samples (m.wrap.add samples 1))
    (when (and enabled (critical-temperature-p ev.temperature))
      (setf alarms (m.sat.add alarms 1))
      (setf flags (bw.or flags alarm-mask))
      (setf state controller.state.failed)
      (zbus.pub &alarm
        :active t
        :temperature ev.temperature
        :timestamp (k.uptime))))

  (defentry start ()
    (setf state controller.state.running)
    (setf enabled t))

  (defentry reset ()
    (setf state controller.state.idle)
    (setf samples 0)
    (setf alarms 0)
    (setf flags 0))

  (defentry wait ()
    (k.sleep (u32 timeout))))
```

For documentation examples, prefer `k` for `kernel`, `m` for `math`, and `bw` for `bitwise`; keep `zbus` qualified and expose `comp` or `zbus.chan` when references are frequent. These are conventions, not restrictions on valid aliases.

## 9. Verification and diagnostics

BVM uses untagged 32-bit cells. Compilation and independent verification need operand and stack types, function and native signatures, persistent state types and offsets, structured field descriptors, enum and distinct type identities and their underlying representations, reference compatibility, stack and memory requirements, and target numeric capabilities. Type information can live in bytecode metadata, manifests, and verifier descriptors; it need not accompany each value. The verifier must independently check types and capacities before execution. The core remains independent of Lizp syntax and library namespaces.

| Outcome | Examples |
|---|---|
| Compilation error | Implicit narrowing, mixed-type arithmetic, incompatible distinct or enum types, out-of-range enum members, non-Boolean conditions, known overflow, zero divisor or invalid shift count, null or incompatible references, nonexistent fields, unsupported target operations |
| Compilation warning | Potentially lossy explicit integer narrowing or float conversion |
| Controlled execution fault | Runtime checked overflow, integer division by zero, invalid shift count |

## 10. Remaining design questions

**Prefer C where Lizp has not yet specified a rule.** Use the closest well-defined C semantics and compatible representations when they preserve Lizp's static type guarantees, deterministic behavior, bounded storage, and independent verification. This is a default for resolving open questions, not a change to settled rules such as checked arithmetic, explicit narrowing, strict Booleans, or non-nullable references.

Where C leaves behavior undefined, unspecified, or implementation-defined, specify a deterministic Lizp rule instead of inheriting the behavior of a particular compiler or board. For native layout and ABI details that legitimately vary by target, validate the actual Zephyr build's representation through the native interface manifest or adapt it explicitly at the C boundary. Do not infer target layout from the host compiler.

| Area | Still to specify |
|---|---|
| Floating point | Rounding for integer-to-float and float-to-float; arithmetic semantics for NaN, infinity, overflow, and division by zero |
| Remainder and shifts | Remainder naming and modulo distinction; proposed `u32` shift count; permitted signedness for arithmetic right shift |
| Enums | Conversion validation and fault behavior; duplicate member values and aliases; flags and exhaustive branching; native manifest generation and ABI verification |
| Distinct types | Permitted arithmetic operations and supported underlying compound types |
| Strings, arrays, and structured values | String capacity, encoding, validation and ownership; array storage, indexing, bounds checks, and mutation; structured declarations, construction, ownership, and field access |
| Compiler types | Function inference and specialization boundaries; parameterized native type representation and syntax; additional constants such as `u32.bits` and `u32.size` |
| BVM representation and faults | Cell ordering, alignment, sign extension, and native ABI beyond v0; fault reporting, recovery, and side effects |

**Infer when possible. Require explicit intent when necessary. Never silently lose information.**

**Static types. Predictable resources. Dynamic behavior.**
