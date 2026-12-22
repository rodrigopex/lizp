# Lizp static C API

**Status:** the Milestone 1 API and CP2 string values below are implemented;
this is not a claim that static support shipped in v0.1.0. The
[static language specification](lizp-static.md) defines what is evaluated,
what exists, and which values are public. This document defines how C reads
those results; it does not add language forms or evaluation rules.

The only target artifact from `lizpc --emit static` is the standalone,
include-guarded `lizp_generated.h`. The header contains only preprocessor
definitions and needs no other headers, BVM, Zephyr, or Kconfig. It neither
creates objects nor initializes or enables anything. Include one generated
configuration per translation unit. Only the documented macros are public;
`LZ_STATIC_` is reserved for generated implementation names.

## Names and node handles

C arguments for names are single, case-sensitive preprocessing identifier
tokens in their **normalized** spelling: start from the case-insensitive
Lizp name's lowercase spelling and replace `-` with `_`. For a schema
selector (`compat`), also replace `.` with `_`: `messaging.queue` becomes
`messaging_queue`. For example, `application-memory` becomes
`application_memory`. Pass neither strings nor Lizp source punctuation.

A key must match `[a-z_][a-z0-9_]*` after normalization. An unrepresentable
name or two distinct identities mapping to the same key is a static-output
error, with the original names and their scope reported. Check keys
separately for global constants, labels across existing nodes, sibling names
(including roots), public members within each existing node, and declared
schema names. Check all declared public members in an existing node, even
if a property is absent or a schema constant is unavailable. For example,
sibling names `rx-queue` and `rx_queue` collide, as do schema names `a.b` and
`a_b`. Identical keys in different scopes are fine. Do not reserve keys
for unselected node declarations or export private `defvar` bindings.

A `node` is an opaque single token from a path lookup, label lookup, or
iteration callback. Different routes to the same node yield the same token
within one header. Neither the token's spelling nor its stability across
headers is public. A failed lookup yields a missing-node token which is
valid input to node queries. It is not a C value, pointer, string or index.

## Lookups and values

| Macro | Result |
|---|---|
| `LZ_FEAT_LABEL(label)` | The node with the explicit global label, or the missing-node token. |
| `LZ_FEAT_PATH(...)` | The node at a path of 1–16 keys, from root name through successive child names. A missing step yields the missing-node token. |
| `LZ_FEAT_EXISTS(node)` | `1` for an existing feature or group, including disabled ones; otherwise `0`. |
| `LZ_FEAT_IS_ENABLED(node)` | `1` for an effectively enabled feature or group (including ancestor enablement); otherwise `0`, including for a missing node. |
| `LZ_CONST(name)` | The value of a global `defconst`; requires a present constant. |
| `LZ_CONST_EXISTS(name)` | `1` if that global constant is present; otherwise `0`. |
| `LZ_FEAT_CONST(node, name)` | The value of a node's public `defconst`; requires an available value. |
| `LZ_FEAT_CONST_EXISTS(node, name)` | `1` if that node constant has an available value; otherwise `0`. |
| `LZ_FEAT_PROP(node, name)` | The value of a feature's present property (explicit or defaulted); requires a present property. |
| `LZ_FEAT_PROP_EXISTS(node, name)` | `1` if that property is present; otherwise `0`. |
| `LZ_FEAT_PROP_OR(node, name, fallback)` | The property value if present; otherwise the caller's `fallback` expression. No implicit type conversion. |

`LZ_FEAT_PATH` uses names, not labels or schema names, and resolves one
sibling set at a time. A node handle may replace the first key and act as
the starting node for any remaining keys. This permits continuing a longer
path with another call without imposing a depth limit on the Lizp tree.
Starting from the missing-node token always yields that token.

Follow the language's [existence and enablement rules](lizp-static.md#5-existence-and-enablement):
features and groups default to disabled, and disabled nodes still exist.
A complete disabled feature keeps its schema constants. An incomplete
disabled feature keeps its present properties and instance-body constants,
but its inactive schema constants and omitted required properties have no
value export. The corresponding existence tests return `0`. An effectively
enabled incomplete feature is a source error, not a C fallback case.

Group constants work like feature constants, but groups have no properties.
Property tests on groups and missing nodes return `0`, and `PROP_OR` uses
the fallback. Constant and property macros check only their own member kind.
A present zero or Boolean false does not select the fallback. Unknown
normalized keys are valid for lookups and presence tests, which need no
declaration for the missing name.

The three value macros without a fallback require presence: use the matching
`_EXISTS` test to guard them. A missing value does not mean zero. The header
must not supply a numeric default for a missing value, but neither it nor the
preprocessor is required to diagnose every invalid use. In `#if`, an
unexpanded identifier can become zero; do not test presence by reading a
value.

## Count and iteration by schema

All four count and iteration macros match only the **exact** `:compatible`
schema. The enabled variants apply the same match and then filter by
effective enablement. Iterating over a base schema therefore cannot
provision a derived instance a second time. Inherited members remain
accessible on the derived node; there is no separate base instance.

For the [inheritance example](lizp-static.md#single-schema-inheritance)
alone, `LZ_FEAT_COUNT(network_ethernet)` is `1` and
`LZ_FEAT_COUNT(network_interface)` is `0`. Both
`LZ_FEAT_PROP(LZ_FEAT_LABEL(eth), rx_buffer_size)` and
`LZ_FEAT_CONST(LZ_FEAT_LABEL(eth), total_buffer_size)` are available,
with values `4096UL` and `5120UL`, respectively.

| Macro | Result |
|---|---|
| `LZ_FEAT_COUNT(compat)` | Number of existing features whose schema key is `compat`, including complete and incomplete disabled features. |
| `LZ_FEAT_COUNT_ENABLED(compat)` | Number of effectively enabled features with that key. |
| `LZ_FEAT_FOREACH(compat, callback)` | Expands `callback(node)` once for each feature counted by `LZ_FEAT_COUNT`. |
| `LZ_FEAT_FOREACH_ENABLED(compat, callback)` | Expands `callback(node)` once for each feature counted by `LZ_FEAT_COUNT_ENABLED`. |

Walk the elaborated tree in depth-first preorder: visit the node before
its children, with roots and siblings in declaration order as selected by
static control. Filtering preserves this order. Groups are traversed but
not counted or passed to callbacks. For a schema key with no matches
(including an unknown schema), the count is zero and iteration emits no
tokens. No match can come from an absent node.

`callback` is a function-like macro of one argument. Iteration supplies no
commas, semicolons or braces between expansions; the callback supplies the
tokens and separators required by its C context. Iteration is not a C loop
or an expression API. Recursive iteration or re-entering an active
iteration macro through its callback is not supported.

## C11 use and limits

- Boolean values and predicates expand to `0` or `1` (`int`). `i32` values
  cover −2147483648 through 2147483647 using signed `long long` constant
  expressions; `u32` values and counts use `unsigned long` constant
  expressions covering 0 through 4294967295. Reject counts above this range
  rather than wrapping. The suffixes provide adequate range on any C11
  implementation; they do not require exact-width C typedefs or carry Lizp
  arithmetic rules into C. For example, the lower `i32` bound can be
  `(-2147483648LL)`, and the upper `u32` bound `4294967295UL`.
- Scalar values, counts and predicates work in `#if` and in C integer constant
  expressions, including `_Static_assert`, `case` labels and fixed array
  bounds, subject to the context's range and type constraints. In particular,
  a C11 enumerator's value must fit `int`, and an array bound must be
  positive. C conversions still apply; `#if` uses the preprocessor's
  `intmax_t`/`uintmax_t` rules, so mixed signed/unsigned expressions can
  differ from C.
- Name and node macros accept object-like aliases that expand to valid keys
  or handles, including composed lookups. Do not define a macro with the
  name of a literal key you intend to pass unchanged. Guard values with
  `#if LZ_..._EXISTS(...)`, not `#ifdef` on the accessor or `defined` on its
  expansion. The API does not depend on GNU comma swallowing, `__VA_OPT__`,
  or nonstandard empty arguments. Malformed tokens or wrong arity are outside
  the API; normal preprocessor translation limits still apply.
- `PROP_OR` inserts only the chosen expression, once and parenthesized.
  A fallback with a comma must be enclosed in parentheses if the comma
  would otherwise split macro arguments. The fallback need not be a C
  constant unless selected in a constant-expression context. Its macro
  arguments must still be valid preprocessing input even when not selected;
  this interface does not promise to suppress macro expansion diagnostics.

<a id="proposed-string-values-cp2"></a>

## String values (CP2)

The existing `LZ_CONST`, `LZ_FEAT_CONST` and `LZ_FEAT_PROP` accessors
return string values as **one ordinary unprefixed C11 string literal**.
Presence checks are type-independent, including for `""`; `PROP_OR`
preserves its existing expression form and works for string pointers with
a compatible fallback. Because it parenthesizes the chosen expression, do
not use `PROP_OR` to initialize a character array or concatenate literals.
Use the direct accessors for those cases. String values are not `#if`
operands, integer constant expressions, or suitable for equality by
pointer comparison.

Render each UTF-8 byte as a backslash and exactly three octal digits
(`\001` through `\377`) between `"` characters, including ASCII bytes. The
empty value renders as `""`. C adds exactly one zero terminator; no source
byte is NUL. The generated header remains ASCII with LF line endings;
numeric escapes specify byte values independently of the compiler's
execution character set and avoid quote, trigraph and escape-boundary
ambiguity. A string has `sizeof` equal to its UTF-8 byte length plus one.
On a C implementation with wider `char`, this is that many C `char` units
holding UTF-8 octet values, not a promise about physical 8-bit storage.
Inspect bytes through an `unsigned char` array or view, not by converting
possibly negative plain `char` values. Modifying a string literal is
undefined behavior. A compiler may merge identical literals; do not rely
on addresses.

The [768-byte string limit](lizp-static.md#static-strings-cp2) bounds the
literal to 3,074 source characters (including quotes). Existing preprocessor
limits still apply to the overall header and user expansions. Also bound
the sum of UTF-8 byte lengths over all present public string values in one
header to **1,000,000 bytes**, counting each exported occurrence even when
the value is shared. Charge in emission order: nodes in tree preorder,
each node's properties then constants in resolved member order, then
global constants in declaration order. Report exhaustion at the export
crossing the limit, before rendering it; do not publish a partial header.
The header declares no objects or backing storage. C chooses whether to use
a literal, point to it, or initialize an application-owned array.

For `wire` and `empty` in the [CP2 example](lizp-static.md#static-strings-cp2),
the direct accessors expand to `"\303\251\042\012"` and `""`, respectively.
For the same input, `title` is a present string property even on disabled
`station`.

```c
#include "lizp_generated.h"

static const unsigned char wire[] = LZ_CONST(wire);
static const unsigned char *const title =
    (const unsigned char *)LZ_FEAT_PROP_OR(LZ_FEAT_LABEL(station), title, "missing");
_Static_assert(sizeof wire == 5, "UTF-8 bytes plus terminator");
_Static_assert(LZ_CONST_EXISTS(empty) && sizeof LZ_CONST(empty) == 1,
               "empty is present");

int main(void)
{
    return !(wire[0] == 0xc3 && wire[1] == 0xa9 &&
             wire[2] == 0x22 && wire[3] == 0x0a &&
             wire[4] == 0 && title[0] == 0x63);
}
```

Neither later formatting nor importing Kconfig adds a C accessor. The same
public values expand to the same literals regardless of their origin.

## Example: `messaging.queue`

For the [complete static input](lizp-static.md#7-examples-and-required-outcomes),
the following is a standalone C11 translation unit once the header has been
generated. The arrays and indices are defined by the C caller,
not by Lizp.

```c
#include "lizp_generated.h"

#define EVENTS LZ_FEAT_LABEL(events)
#define COMMANDS LZ_FEAT_PATH(commands)
#define DIAGNOSTICS LZ_FEAT_PATH(diagnostics)
#define DEBUG_QUEUE LZ_FEAT_PATH(diagnostics, debug)
#define SPARE_QUEUE LZ_FEAT_LABEL(spare)
#define TRACE_QUEUE LZ_FEAT_LABEL(trace)

#if !LZ_CONST_EXISTS(application_memory)
#error "missing application-memory"
#elif LZ_CONST(application_memory) != 1152UL
#error "unexpected application-memory value"
#endif

_Static_assert(LZ_FEAT_CONST(EVENTS, storage_size) == 1024UL, "events size");
_Static_assert(LZ_FEAT_CONST(COMMANDS, storage_size) == 128UL, "commands size");
_Static_assert(LZ_FEAT_CONST(LZ_FEAT_LABEL(debug), storage_size) == 4UL, "debug size");
_Static_assert(LZ_FEAT_PROP(DEBUG_QUEUE, capacity) == 1UL, "disabled retains capacity");
_Static_assert(LZ_FEAT_EXISTS(DEBUG_QUEUE) && !LZ_FEAT_IS_ENABLED(DEBUG_QUEUE),
               "debug inherits disablement");
_Static_assert(LZ_FEAT_EXISTS(DIAGNOSTICS) && !LZ_FEAT_IS_ENABLED(DIAGNOSTICS),
               "the group is disabled by default");
_Static_assert(LZ_FEAT_EXISTS(SPARE_QUEUE) && !LZ_FEAT_IS_ENABLED(SPARE_QUEUE),
               "spare exists and is disabled by default");
_Static_assert(LZ_FEAT_PROP(SPARE_QUEUE, capacity) == 2UL, "spare retains capacity");
_Static_assert(!LZ_FEAT_PROP_EXISTS(SPARE_QUEUE, item_size), "required input omitted");
_Static_assert(LZ_FEAT_PROP_OR(SPARE_QUEUE, item_size, 7UL) == 7UL, "omitted input fallback");
_Static_assert(!LZ_FEAT_CONST_EXISTS(SPARE_QUEUE, storage_size), "inactive schema constant");
_Static_assert(LZ_FEAT_CONST_EXISTS(SPARE_QUEUE, slot_count), "instance constant available");
_Static_assert(LZ_FEAT_CONST(SPARE_QUEUE, slot_count) == 2UL, "spare retains slot count");
_Static_assert(!LZ_FEAT_EXISTS(TRACE_QUEUE) && !LZ_FEAT_EXISTS(LZ_FEAT_PATH(trace)),
               "trace was not declared");
_Static_assert(!LZ_FEAT_CONST_EXISTS(TRACE_QUEUE, storage_size), "trace has no exports");
_Static_assert(!LZ_FEAT_CONST_EXISTS(EVENTS, size), "size is private");
_Static_assert(!LZ_FEAT_PROP_EXISTS(EVENTS, watermark), "watermark is absent");
_Static_assert(LZ_FEAT_PROP_OR(EVENTS, watermark, 7UL) == 7UL, "absent fallback");
_Static_assert(LZ_FEAT_PROP_EXISTS(COMMANDS, double_buffer), "default is present");
_Static_assert(LZ_FEAT_PROP_OR(COMMANDS, double_buffer, 1) == 0, "false is present");

_Static_assert(LZ_FEAT_COUNT(messaging_queue) == 4UL, "all queues");
_Static_assert(LZ_FEAT_COUNT_ENABLED(messaging_queue) == 2UL, "enabled queues");

/* Every queue in this input supplies capacity, but spare has no storage_size. */
#define QUEUE_CAPACITY(node) LZ_FEAT_PROP(node, capacity),
#define QUEUE_STORAGE(node) LZ_FEAT_CONST(node, storage_size),
static const unsigned long all_capacities[] = {
    LZ_FEAT_FOREACH(messaging_queue, QUEUE_CAPACITY)         /* 16, 8, 1, 2 */
};
static const unsigned long enabled_storage[] = {
    LZ_FEAT_FOREACH_ENABLED(messaging_queue, QUEUE_STORAGE) /* 1024, 128 */
};
#undef QUEUE_CAPACITY
#undef QUEUE_STORAGE

_Static_assert(sizeof all_capacities / sizeof all_capacities[0] == 4, "all iterations");
_Static_assert(sizeof enabled_storage / sizeof enabled_storage[0] == 2, "enabled iterations");

int main(void)
{
    return !(all_capacities[0] == 16UL && all_capacities[1] == 8UL &&
             all_capacities[2] == 1UL && all_capacities[3] == 2UL &&
             enabled_storage[0] == 1024UL && enabled_storage[1] == 128UL);
}
```
