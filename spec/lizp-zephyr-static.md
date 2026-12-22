# Lizp static configuration with Zephyr

**Status:** the host compiler consumes snapshot v1 (CP4), the CP5 producer
extracts it on the pinned Zephyr v4.5.0 revision, and the production module
composes static configuration for `app` (CP6). The language server reads
these snapshots for [configuration-aware editor checks](lizp-commands-v1.md#editor-analysis)
(CP7), without running a Zephyr build. The existing
[Zephyr static Ztest](../tests/zephyr/lizp_static_config/README.md) uses
explicit `bvm_lizp_static()` composition without Kconfig imports or automatic
entry discovery. See the [roadmap](lizp-static-roadmap.md) for dependencies
and validation gates.

Lizp owns application settings, composition, constraints and resource
calculations. Zephyr supplies resolved platform capabilities; it is not a
second source for queue sizes, application names or application policies.
C owns objects, storage, initialization and lifecycle. The flow is one way:
Zephyr's resolved Kconfig → portable typed snapshot → static Lizp → C macros.
No Devicetree access, Kconfig writes, runtime lookup, behavior input or BVM
dependency is introduced by this integration.

## Snapshot v1 (CP4 and CP5)

CP4 consumes this format and CP5 produces it independently. No Zephyr
installation, Kconfig parser or Kconfiglib dependency is needed to consume
the snapshot. The file describes **one resolved image** and is not a
Kconfig input or an editable symbol mapping.

```json
{
  "version": 1,
  "configuration": { "board": "qemu_cortex_m3" },
  "symbols": {
    "DELTA": { "type": "int", "state": "resolved", "value": -2 },
    "LOG": { "type": "bool", "state": "resolved", "value": false },
    "MASK": { "type": "hex", "state": "resolved", "value": 4294967295 },
    "MODULE": { "type": "tristate", "state": "unsupported" },
    "SERIAL": { "type": "bool", "state": "resolved", "value": true },
    "SIGNING_KEY": { "type": "string", "state": "unavailable", "reason": "redacted" },
    "SPEED": { "type": "int", "state": "unavailable", "reason": "inactive" },
    "TITLE": { "type": "string", "state": "resolved", "value": "(setf delta 999)" }
  }
}
```

`DELTA`, `MASK`, `MODULE`, `SIGNING_KEY`, `SPEED` and `TITLE` are synthetic
fixture symbols, not claims about upstream Zephyr.

- Top-level fields: required `version` (JSON integer `1`) and `symbols`
  (object); optional `configuration` (object with exactly one `board`
  field, a nonempty string of at most 256 UTF-8 bytes following the string
  value rules below). The Zephyr producer supplies `board`, the configured
  board target including qualifiers when present, e.g.
  `nrf52833dk/nrf52833`. It is descriptive, not a unique configuration ID;
  the resolved snapshot path and composition identify a local build context.
- `symbols` keys are case-sensitive ASCII `[A-Za-z0-9_]{1,248}`, with no
  `CONFIG_` prefix. Leading digits are allowed (e.g. `64BIT`). Each value
  is an object of exactly one shape from the table. An absent key is
  **unknown** in this snapshot, not a known disabled or unavailable symbol.
- Strict UTF-8 JSON without BOM; no duplicate keys at any level, unknown
  fields, arrays, extensions, trailing data, unpaired surrogates or NUL
  in strings. Formatting/whitespace and order are not significant to
  consumers. A numeric value must be a JSON integer token (not a Boolean,
  fraction, exponent or quoted number); JSON integers use decimal even
  when the Kconfig type is `hex`. Type and state names are exact.

| `state` | `type` | Other required field | Meaning |
|---|---|---|---|
| `resolved` | `bool` | `value`: JSON `true` or `false` | Lizp `bool`; `false` is known, disabled and available |
| `resolved` | `int` | `value`: integer −2147483648…2147483647 | Lizp `i32`, never contextually retyped |
| `resolved` | `hex` | `value`: integer 0…4294967295 | Lizp `u32` |
| `resolved` | `string` | `value`: string, 0…768 UTF-8 bytes | Lizp `string`; no U+0000 and no normalization, using JSON escaping on the wire |
| `unavailable` | `int`, `hex`, `string` | `reason`: `inactive` | Defined non-Boolean symbol with no effective exportable value; not a present empty string or zero |
| `unavailable` | `int`, `hex` | `reason`: `out-of-range` | Effective integer outside the Lizp range; no wrapping and no value in snapshot |
| `unavailable` | `string` | `reason`: `invalid-string` | Effective string violates the scalar, NUL or size rules |
| `unavailable` | `bool`, `int`, `hex`, `string` | `reason`: `redacted` | Value deliberately not recorded |
| `unsupported` | `tristate`, `other` | None | Declared type unsupported, even for an effective tristate `y` or `n` |

All entries include `type` and `state`. The fields `value` and `reason`
are mutually exclusive; never include the underlying value in an
unavailable or unsupported entry. For example, `"value":null`, `int` with
`4294967295`, `hex` with `"0xff"`, `bool` with `1`, `tristate` with state
`resolved`, and any `CONFIG_LOG` key are malformed snapshots, not defaults.
Referencing a well-formed unavailable or unsupported entry fails at the
Lizp use; unrelated entries of these kinds do not prevent compilation.

Cap the file at **8,388,608 bytes**, with at most **32,768** symbol records
and at most **three** nested objects (root counts as one). Accept only
readable regular files, checking the opened file and rejecting special files
such as FIFOs without blocking. Check size,
structure and depth before unbounded allocation or recursive parsing;
reject an overlong integer token before host numeric conversion (no valid
v1 integer needs more than 11 characters including sign). Reject an invalid
snapshot as a unit, naming the path and key/location if known, without
echoing raw JSON or offending values. Test the limits, integer endpoints,
`false` versus missing, a present `""`, Unicode and all non-resolved states.

### Resolved Zephyr adapter (CP5)

Target Zephyr v4.5.0 from the [test workspace manifest](../tests/zephyr/workspace/west.yml).
Take declarations and final values from Zephyr's Kconfiglib model for the
image **after** Zephyr applies defaults, dependencies, choices and all
configuration fragments. Use declared type (`orig_type`, not an effective
Boolean type that a tristate might acquire), defined named symbols only,
and the resolved values and export eligibility of that model. Do not infer
types or absence by parsing `.config`, `autoconf.h`, CMake `CONFIG_*`
variables or `prj.conf`, or use prompt visibility as a substitute for
resolution.

The producer contract is the resolved model plus the configured board
target, exact redaction names (possibly none) and an output path for
`lizp_kconfig.json`. CP5 must identify and qualify the Zephyr v4.5.0 hook
and how it makes that model available on both fresh and cached configures;
this spec does not assert an upstream hook exists. Prefer extraction from
the same resolved Kconfiglib object. If a hook only provides the finalized
configuration, reusing Zephyr's Kconfiglib with the same root, environment
and finalized configuration is acceptable only with evidence of equivalent
resolved types, states and values, including hidden and inactive symbols.
Do not merge the fragments a second time, implement a second resolver or
change Zephyr outputs. If these requirements cannot be met on the pinned
version, report the integration blocker rather than adding a lossy fallback.

| Resolved model case | Producer output |
|---|---|
| Defined `bool` | `resolved`: `y` → `true`, `n` → `false`, even when the prompt is hidden |
| Defined `int`, `hex`, `string` not eligible for Zephyr configuration output | `unavailable` / `inactive`; use model metadata (e.g. whether `config_string` would emit a record), not the serialized text |
| Eligible `int`/`hex` with no resolved numeral (empty value) | `unavailable` / `inactive`; do not invent 0 |
| Eligible `int`/`hex` with resolved numeral | Convert the Kconfiglib value by declared base (decimal/hexadecimal); range-check and emit JSON integer or `unavailable` / `out-of-range` |
| Eligible `string` | Emit the Kconfiglib string value, including empty or hidden defaults, or `unavailable` / `invalid-string` |
| Defined `tristate` or another unsupported declared type | `unsupported` (`tristate` or `other`) |
| Unnamed, referenced but undefined, or not expressible as a v1 key | Omit; never fabricate a known false value |

Redaction overrides availability for supported declared types. An invalid
redaction selector (not an exact known v1 key) fails generation so a typo
cannot silently disclose a value. An unexpected resolved representation
outside the specified cases (e.g. a nonempty nonnumeric `int` value) fails
generation with type and key, not value. Do not omit unrelated known
symbols simply because Lizp source did not read them. No import allowlist,
type map or manual snapshot-generation step is required.

Emit canonical ASCII JSON using lexically sorted keys at every level,
JSON ASCII escaping (including `\u` escapes for non-ASCII), no indentation
or spaces between members, and one final LF. Use the spelling produced by
Python `json.dumps(data, ensure_ascii=True, sort_keys=True,
separators=(",", ":"))` plus LF as the byte reference. Do not embed absolute
paths, timestamps, environment data or Kconfig source text as generator
metadata. A resolved string that contains such text is still a value;
redact its key if it must not be recorded. Equal resolved records and board
identity produce equal bytes. Validate before atomic
publication; keep an unchanged valid snapshot byte-for-byte and do not update
its modification time unnecessarily. A failed producer fails the consuming
configure/build; it must not fall back to an older snapshot. In CP6, if
resolution or production fails for a previously configured image, make its
old snapshot unavailable at the recorded path or withdraw the composition
record. Do not leave a valid old snapshot and live record advertising it as
current. Other images' records and snapshots are unaffected.

#### CP5 implementation and qualified extraction seam

Zephyr has no public resolved-model callback. Standard module discovery loads
`modules/modules.cmake` from `build.settings.module_ext_root` before
Kconfig, so the module can call `bvm_zephyr_kconfig_prepare_snapshot()` there.
This inserts an include shim for the pinned `kconfig.cmake`. The shim scopes
the environment needed to load the Python `KCONFIG_FUNCTIONS` bridge to
that include and restores CMake's previous environment before returning.
It does not add environment assignments to the generated Kconfig tool
commands. The Python bridge removes the request from its own environment
and restores the original settings before Kconfig evaluation. It retains
the user's original Kconfig function mapping, or Zephyr's default mapping
when none was specified. Only the pinned configure frontend installs the
writer hook.

The bridge checks the entry path and exact source bytes of `kconfig.py` and
its adjacent `kconfiglib.py` at the pinned revision. It observes the final
`Kconfig.write_config()` call from the frontend's `main()` for the prepared
image. Auxiliary model calls and the frontend's evaluation pass to
`os.devnull` are unchanged. Zephyr has already loaded its inputs and validated
the resolution. Staging before the original `.config` write prevents
adapter failures from leaving new configuration bytes with an old fragment
checksum. Both fresh and cached configures use the same resolved instance.
There is no second parse, merge, inferred type, or assumption about source
timestamps.

Standard discovery plus `CONFIG_LIZP_STATIC=y` is enough; the test application
does not call the adapter. An absent or disabled option stages nothing. The
bridge checks for Kconfig inputs and Zephyr Kconfig outputs (including the
fragment checksum) aliasing the destination, then stages the canonical
bytes and their digest in a private, nonce-named
directory in the image build tree. The module calls
`bvm_zephyr_kconfig_verify_snapshot()` after Zephyr successfully configures.
It verifies the stage's board and digest and rechecks the complete fragment
list, including original inputs Zephyr omits from cached frontend arguments.
It publishes only `lizp_kconfig.json`, with a single rename if bytes or
permissions changed. There is no public marker or two-file transaction.
Cleanup of private staging files is best effort after publication. The
image build tree must be private, with no concurrent configure or
filesystem mutation by other writers.

The production module calls the finalizer after its Lizp source and composition
output preflight and withdraws the old record before Kconfig. The CP5
fixture uses `ZEPHYR_EXTRA_MODULES` solely to exercise standard discovery;
it does not implement deployment, source registration or C header generation.

### Handling sensitive data

A snapshot may contain private values **of any supported type**. The
producer cannot infer which ones are sensitive. Write it only in the
selected image's build directory using owner-only file access where supported
(including temporary files); keep the build tree private on other platforms.
Do not commit, publish, package or print snapshots, pass values on command
lines, or log their contents on errors. Build metadata records only their
paths. Keep replay pairs and CI artifacts private unless inspected and
approved for release.

Use explicit redaction for known sensitive keys, or disable integration if
a private snapshot cannot be used. Redaction does not protect Zephyr's own
outputs. Resolved values used by Lizp can intentionally appear in headers,
editor hover or assertion diagnostics (including derived values); only use
non-sensitive facts in such expressions. No automatic C export, telemetry,
or data transmission by the compiler/editor is part of this feature.

## Zephyr module and build composition (CP6)

- Make the repository available as an explicit Zephyr module. The module
  defines `CONFIG_LIZP_STATIC` (Boolean, default `n`). Disabled means no
  automatic discovery, adapter output, generation rule or new include
  directory. Defining `app.lizp` alone does not enable the module.
- When enabled, generate one snapshot per image and one automatic static
  composition for its `app` target. The entry point is exactly
  `${APPLICATION_SOURCE_DIR}/app.lizp` unless
  `lizp_static_entry(<file>)` is called once, after `find_package(Zephyr)`
  and before end of application configuration. This replaces the default,
  with no fallback. A missing/unreadable selected file is an error;
  additional `.lizp` files are never scanned or included implicitly.
- `lizp_static_sources(<file>...)` appends one or more literal paths per
  call, preserving call and argument order and repeats. Call it after
  `find_package(Zephyr)` and before end of application configuration,
  including from application subdirectories. Relative paths for both APIs
  resolve in the calling source directory; no globbing, generator
  expressions or runtime discovery. Register only valid readable files;
  append the selected entry once, last. Do not also register the same file
  as a fragment (including a path alias). Registrations have no automatic
  effect with the module disabled.
- Before `find_package(Zephyr)`, an app may set the normal CMake value or
  environment variable `LIZP_KCONFIG_REDACT` to a semicolon-separated list
  of exact keys (no `CONFIG_`), passed to the CP5 producer. It does not
  change Zephyr configuration. In the pinned v4.5.0 configure, passing
  keyword-like symbol names through a raw `-D` cache list can break Zephyr's
  CMake build-info processing; keep raw selector text out of the CMake cache.
- The automatic output directory is `${APPLICATION_BINARY_DIR}/lizp-static`
  for that image. Produce `lizp_kconfig.json` there during successful
  configuration so it is available to the editor before the first build;
  stage `lizp_combined.lizp` and generate `lizp_generated.h` with the existing
  helper on build. Register after collecting application declarations; add
  the generated include directory and build prerequisite privately to `app`.
  Do not link BVM or install a target platform library.
- Keep `bvm_lizp_static(target OUT_DIR dir SOURCES file...)` usable without
  Zephyr, and extend it with optional single `KCONFIG path` (relative to the
  calling binary directory unless absolute). It passes the same snapshot to
  the composition analysis and records its absolute path in
  [`lizp_commands.json`](lizp-commands-v1.md#kconfig-compositions-cp6-and-cp7).
  Request a separate target for an independent explicit composition; an
  explicit helper call for `app` alongside automatic generation is an
  error, not a precedence rule. Neither generated output may alias any
  source or snapshot, or another composition's output. The module's snapshot
  is itself a generated output; its producer may not overwrite existing
  source inputs or another artifact. Reserve the three automatic artifact
  paths for the module, including when declaring ordinary `bvm_lizpc()`
  inputs, outputs, byproducts and file dependencies. Their literal paths are
  checked during configuration; do not use generator expressions to refer
  to those reserved paths indirectly.

Add the BVM repository root to `ZEPHYR_EXTRA_MODULES` (for example, pass
`-- -DZEPHYR_EXTRA_MODULES=/absolute/path/to/bvm` to `west build`) if west
does not already discover it as a module. No BVM CMake target or link
library is needed. Set the following in `prj.conf`:

```ini
CONFIG_LIZP_STATIC=y
CONFIG_SERIAL=y
```

```cmake
cmake_minimum_required(VERSION 3.28)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(telemetry)
lizp_static_sources(lizp/base.lizp lizp/service.lizp)
# Omit this call to use the application root's app.lizp:
lizp_static_entry(config/telemetry.lizp)
target_sources(app PRIVATE src/main.c)
```

Build order is `lizp/base.lizp`, `lizp/service.lizp`, then
`config/telemetry.lizp`. A misspelled override, an empty registration or an
explicit helper invocation for `app` in this example fails configuration.
In the automatic composition, a source may assert `kconfig.SERIAL` as a
platform requirement; it does not thereby enable the subsystem.
If the only Lizp source is `app.lizp`, omit both registration calls.
After changing `LIZP_KCONFIG_REDACT` in the environment, force configuration
with `west build --cmake`; Ninja cannot observe environment-only changes.

### Incremental builds and replay

Track Kconfig definitions, configuration fragments, board settings and
the resolution inputs through Zephyr; also track changes to the adapter
and its options. Regenerate the snapshot from current resolution, rather
than reusing one from another image or an earlier failed configure. Track
the snapshot, the full ordered source list and each source's contents,
the host tools and missing generated outputs in the normal build
dependency graph. Kconfig-only changes that alter snapshot bytes must
invalidate static analysis before C compilation. Reordering registration
must invalidate staging even with unchanged source timestamps. A source-only
edit does not need to rerun Kconfig. With no changes, the normal build must
not unnecessarily rewrite the snapshot or rerun static generation.
Verify fresh and incremental builds, missing output recovery, failure
without stale-header fallback, and isolation of separate build directories
and images. A disabled/reconfigured image must stop advertising its old
composition to editors; old unreferenced artifacts need not be deleted.
When the module runs its pre-Kconfig hook, it withdraws the image's previous
command database until configuration reaches the end of application CMake.
It writes only the current declarations, or restores the unchanged database
without changing its modification time. A failed Kconfig or composition
preflight therefore leaves no live record for that image. Disabling the
option while keeping the module available omits the automatic record and
rules. Use a new build directory when removing the module itself.

Keep [Milestone 1 staging and origin mapping](lizp-static-evaluation.md#compose-static-source-in-the-build)
unchanged. `lizp_combined.lizp` is the original ordered source with LF
separators, **not** the substituted text. Replay with the **same** snapshot
and a separate output directory on a host with no Zephyr dependencies:

```sh
python3 -B tools/lizpc build/lizp-static/lizp_combined.lizp \
  --emit static --kconfig build/lizp-static/lizp_kconfig.json \
  --out-dir build/replay
cmp build/lizp-static/lizp_generated.h build/replay/lizp_generated.h
```

For valid identical inputs the header bytes must match. For invalid inputs
with successful staging and the same current snapshot, the corresponding
diagnostic points to original fragments in the build and combined-file
positions in standalone replay. Failed staging leaves any prior combined
file untouched; that file is not replay input for the failed invocation.
