# Lizp machine contract v5: indexed native locations

This layout-free export describes a replaceable [package v6](package-v6.md)
thread machine. It inherits [contract v4](lizp-machine-contract-v4.md)
except for `:version 5 :package-version 6` and the declarations below.
The contract is compiler data, not authority to load an image.

Select the profile in a `vm-trait` with `:package-version 6` and typed
`:args`. A behavior inherits the version or explicitly selects `6`.
The following members illustrate the public declarations; the trait also
supplies the ordinary `:c-struct` and `:c-member` spellings:

```lisp
(native-struct board :id 10
  (member history :id 1 :type u16 :extent 4 :rights read-write)
  (member commands :id 2 :type u16 :extent 4 :rights write)
  (member channels :id 3 :type channel :extent 3 :rights read-write))
(native-struct channel :id 20
  (member duty :id 1 :type u16 :rights read-write)
  (member limit :id 2 :type u16 :rights read))
```

`:extent 1..65535` declares a one-dimensional embedded fixed array
with the exact given number of elements. Omit it to describe a direct
member. Elements are existing scalar representations (`bool`, `i32`,
`u32`, `u16`) or reviewed native structs. These arrays are not text,
pointer members, flexible arrays, or dynamically sized buffers.
`:rights write` permits writes but no reads through that member, including
when the member contributes an intermediate path step. Root loans
remain `const` or `mut`. Effective rights are the intersection along the
whole path.

The export includes `:selection-slots 0..65535`. A `vm` can declare
this bound explicitly. If omitted it is inferred from the preload and,
for planned storage, eligible explicit known workload sources. Without
either, the default is zero. Sibling scopes reuse cells, while nested
selections use separate cells. By default the sum of local register capacities and
selection slots must fit 65535; it provisions the private scope stack.
Selection cells are private typed backing, not part of the shared
scalar arena or verifier workspace. A behavior built against the export
must fit its exact selection limit as well as all earlier limits.

The v6 package-size floor is `83 + 10 * object_count`, before scalar type
and slot records, native imports, places and additional code. The export
does not disclose C offsets, strides or firmware header paths. Without
the explicit ASCII grant below it does not allow text forms or text natives.

## Behavior forms

```lisp
(setf (aref (field destination commands) index) value)

(let ((channel (aref (field destination channels) index)))
  (with-slots (duty (maximum limit)) channel
    (if (> value maximum)
        (setf duty maximum)
        (setf duty value))))
```

- `(aref array index)` takes a declared array member place and a `u32`
  index. It evaluates the index once, bounds-checks it, and then reads
  a scalar element or selects a record. Even an unused record alias must
  pass its binding-time check. A scalar `let` initializer reads a value;
  a record `let` initializer binds a lexical alias. Ordinary aliases of
  records and subrecords share the same selection until its owner leaves.
- `(setf (aref array index) rhs)` selects and checks the destination
  before `rhs` runs. It then evaluates `rhs` once and attempts the store.
  `u16` elements use the `u32` scalar type and a checked `0..65535` store.
  A successful value-producing assignment returns the assigned scalar
  without reading the destination. A discarded assignment does not
  save a result or reload the place. The same v6 assignment rule applies
  to native fields and slot aliases.
- `(with-slots (member (alias member) ...) record body ...)` selects
  `record` once. Names bind native places, not snapshots; scalar aliases
  read as values and are assignable with `setf` only with `write` authority.
  Record members, including renamed members, retain the full origin,
  lifetime and effective rights. The result is the last body expression,
  if any. The form can take a direct `aref` record or an existing alias.
- Typed synchronous native calls can take selected records, directly or
  through an alias. Direct selections are evaluated in operand order and
  remain live through the call. Mutable and read-only views must match the
  native's declared type and rights. Two selections of the same array
  with a writable operand are not treated as disjoint just because
  their indices differ. An explicit `copy-structure` accepts a readable
  selected record after lexical binding and still requires its type's
  reviewed copy grant. A copy is a separately owned value.

No result, scalar binding or persistent declaration can retain an object
alias or index cell. There is no array slice, second indexed edge in one
path or whole-array assignment. Runtime replacement uses the same
`lizpc --emit package --machine-contract FILE` command as before.

## Optional bounded ASCII

Select `:text ascii` in a package v6 `vm-trait`. The exported contract
includes the same flag and both `:text-bytes` and `:text-scopes`, each
in `0..65535`. Do not supply these bounds without the flag. The machine
may declare either bound or infer it from the preload and, for planned
machines, eligible explicit known workload sources. Unused bounds default
to zero. `:text-bytes` counts simultaneous buffer storage including all
terminators. `:text-scopes` counts simultaneously live text buffers.
Both are independent of place and selection slots; by default add the text scope
ceiling to local register counts and selection slots when sizing the shared
lexical scope stack (sum at most 65535). Planned private memory includes
the actual char array and scope indices, not shared scratch or scalar arena
cells. A text-enabled machine need not declare an unrelated native struct.
For [compact exports](lizp-machine-contract-v1.md#capacity-check-and-package-output)
the explicit joint `:scope-slots` ceiling replaces the sum in both cases.

An authorized synchronous sink declares exactly `:args (text)`.
A generated adapter accepts `void *user, const char *message`; a frame
binding calls `bvm_native_read_text(frame)` during the call. A text grant
may return an ordinary scalar or `void`, not text. No scalar or object
argument is mixed into this text grant. Native code may copy the view to
its own storage but must not retain the address, mutate the bytes or use
them asynchronously. The public contract exports the text argument grant
without its C binding or address. A text site is not authorized merely
because an ordinary zero-argument native with the same ID exists.

```lisp
(let ((message (make-string-buffer 64)))
  (when (format message "Reading ~a: ~a C" sequence temperature)
    (display.text message)))
(display.text "Ready")
```

- A runtime text literal is immutable ASCII without NUL; use it directly
  as a text native operand or bind it with `let`. This neither changes
  the static `string` type nor adds a scalar text type.
- `make-string-buffer` requires an owning `let` initializer and a literal
  capacity in `1..65535`, including NUL. The buffer begins empty and
  expires at scope exit. It cannot be assigned, passed as a scalar, used
  as a behavior parameter or result, or saved in `defvar`.
- `format` requires a bound writable buffer and a literal ASCII template.
  `~a` consumes one `u32` or `i32` operand and emits its decimal value;
  `~~` emits one tilde. Other directives, mismatched arities, and more
  than 255 conversions are errors. Arguments evaluate once, left to right.
  `format` returns `bool`, true only if all text and the terminator fit.
  Failure does not fault: it leaves a valid empty string, even if the
  caller discards the boolean. Ordinary reader token and literal limits
  still apply. There is no runtime template interpretation or implicit
  binary-array-to-text conversion.

See the [wire and lifetime rules](package-v6.md#bounded-ascii-extension)
and the [runnable sample](../samples/host/ascii_text/README.md).
