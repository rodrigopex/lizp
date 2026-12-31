# `lizp_commands.json` v1 — Lizp build context

The `bvm_lizpc()` CMake helper records each `lizpc`
invocation so editor tooling can check a `.lizp` file with the same inputs
and options as the real build, like `compile_commands.json` for C. It does
not change `lizpc` output, the ISA or any package format, and nothing on the
target reads it. See [editor checks](../frontends/lizp/README.md#editor-checks-and-language-server).

**Status:** the v1 format, optional per-composition Kconfig path (CP6), and
configuration-aware static editor analysis (CP7) are implemented.

## Location

The build writes `${CMAKE_BINARY_DIR}/lizp_commands.json` at the end of
configuration. With sysbuild, each image has its own file in its own build
directory, for example `build/<app>/lizp_commands.json`. The file is
regenerated on every configure; it is not a source file.

## Format

UTF-8 JSON, one object:

```json
{
  "version": 1,
  "commands": [
    {
      "directory": "/abs/bvm",
      "arguments": ["/abs/app/machine.lizp", "--emit", "vm",
                    "--trait", "/abs/app/sleepy.lizp",
                    "--behavior-source", "/abs/app/policy.lizp",
                    "--declarations", "app.h", "--out-dir", "/abs/build/generated"],
      "inputs": ["/abs/app/machine.lizp", "/abs/app/sleepy.lizp",
                 "/abs/app/policy.lizp"]
    }
  ]
}
```

| Field | Meaning |
|---|---|
| `version` | Integer `1`. A consumer ignores a file with any other version and says so. |
| `commands` | Every `lizpc` invocation, in CMake call order. May be empty. |
| `directory` | Absolute working directory of the invocation. Relative paths in `arguments` resolve against it. |
| `arguments` | Exactly the argument list `lizpc` receives, without the interpreter or `tools/lizpc` path. |
| `inputs` | Absolute application `.lizp` paths: the positional source plus any `--trait`, `--machine-contract`, `--behavior-source`, `--known-behavior-source` and `--vm-source`. Unique, in argument order. |

`--declarations` names a C header that generated code includes; `lizpc` does
not read it, so it is not an input.
For static invocations, `arguments` includes the effective `--tier` and
either `--prelude-revision SHA256` or `--no-prelude`. The prelude is a
compiler dependency, not an application source listed in `inputs`.

## Build-side static compositions

The build helper `bvm_lizp_static()` can also record an optional top-level
`static_compositions` array in the same v1 file:

```json
{
  "version": 1,
  "commands": [],
  "static_compositions": [
    {
      "directory": "/abs/build",
      "sources": ["/abs/app/start.lizp", "/abs/app/add.lizp",
                  "/abs/app/add.lizp", "/abs/app/export.lizp"],
      "out_dir": "/abs/build/generated",
      "tier": "builtins",
      "prelude": false
    }
  ]
}
```

`directory` is the absolute working directory. `sources` is the nonempty
ordered list of absolute fragment paths, including repeated occurrences.
`out_dir` is the absolute directory for `lizp_combined.lizp` and
`lizp_generated.h`. Each entry describes one build-side composition, not a
`lizpc` invocation; `commands` and its unique `inputs` are unchanged.
Consumers without composition support can ignore the optional array.
The language server checks these sources in recorded order and uses unsaved
text overrides for every occurrence. Standalone CLI replay uses the staged
file as the single `lizpc` source; it does not preserve per-fragment editor
overrides.

A composition records its effective `tier`: `builtins`, `templates` or
`programmable`. Older records may omit the field (implicit `builtins`).
`prelude` is a Boolean. When true, it requires `prelude_revision`, a
lowercase 64-digit SHA-256 digest of the ordered compiler-owned input.
When false (`bvm_lizp_static(NO_PRELUDE ...)`), the revision must be absent.
Legacy compositions without either field are analyzed without convenience
prelude exports. Core syntax, including `deffeature`, remains available.
Neither field accepts a path. To replay with
`lizpc`, pass `--tier` and either `--prelude-revision` with the recorded
digest (true), or `--no-prelude` (false/legacy), along with the same snapshot.
Regenerate the build record if the digest does not match the installed
prelude. The editor rechecks the compiler input and never uses unsaved
buffers for its contents.

CMake registers the ordered files as configure and generation dependencies
and computes their content revision when it configures. A normal edit
triggers incremental regeneration. As with other CMake inputs, replacing
files while preserving their timestamps requires an explicit configure
(`cmake -S ... -B ...` or `west build --cmake`) before using generated
outputs. Editor analysis and pinned replay compare content and report a
mismatch even when timestamps are unchanged.

## Consumer rules

- A file belongs to every command whose `inputs` contain it. A consumer checks
  each such command and reports each diagnostic against the file it names.
- A fragment belongs to every static composition whose `sources` contain it.
  Check each such composition in memory in the recorded order, using any
  unsaved text for every occurrence of the corresponding file. Do not read the
  staged file instead: it lacks unsaved changes and original fragment locations.
- Checking must not write files. The recorded `--out-dir` is used for
  source/output path validation, but neither `lizp_combined.lizp` nor
  `lizp_generated.h` is created or replaced.
- Unknown fields are ignored. A malformed file or entry is reported once and
  skipped; it never disables syntax-only checking.
- The file grants no trust. It only reproduces build options; the build that
  produced it already chose them.

## Kconfig compositions (CP6 and CP7)

An entry in `static_compositions` may also carry `kconfig`, the absolute
path of the [snapshot v1](lizp-zephyr-static.md#snapshot-v1-cp4-and-cp5) used
for that composition. It is a path string, not embedded JSON or a
directory. Omit it for an ordinary static composition.
`null`, relative paths, empty paths and paths containing NUL are malformed
entries, not aliases for omission. The target file is validated separately;
an absolute path to a missing file is a valid record for a context with
unavailable configuration. Keep version `1`, the other fields, and source
order/repeats unchanged. Older consumers may ignore `kconfig` but cannot
resolve Kconfig references. No editor should run a build to obtain it.

`kconfig` is a composition-only JSON field. A direct static invocation
recorded in `commands` keeps `--kconfig` and its path in `arguments` exactly
as passed, with a relative path resolved against `directory`. Its snapshot
is a dependency (pass it in `DEPENDS` to `bvm_lizpc()`), not a `.lizp`
`inputs` entry. Direct-command checking honors the flag through the
ordinary compiler path; the new discovery, hover, completion and automatic
snapshot refresh below are specified for static compositions.

```json
{
  "version": 1,
  "commands": [],
  "static_compositions": [
    {
      "directory": "/abs/build/qemu",
      "sources": ["/abs/app/lizp/service.lizp", "/abs/app/app.lizp"],
      "out_dir": "/abs/build/qemu/lizp-static",
      "kconfig": "/abs/build/qemu/lizp-static/lizp_kconfig.json"
    },
    {
      "directory": "/abs/build/nrf52833",
      "sources": ["/abs/app/lizp/service.lizp", "/abs/app/app.lizp"],
      "out_dir": "/abs/build/nrf52833/lizp-static",
      "kconfig": "/abs/build/nrf52833/lizp-static/lizp_kconfig.json"
    }
  ]
}
```

### Editor analysis

- Use existing build database candidate discovery, but for static
  compositions use **all** matches across candidate databases, not only the
  nearest database. This does not change discovery for ordinary `commands`.
  Identify a context by canonical database path plus canonical `out_dir`.
  Identify it to the user by output directory, alongside snapshot `board` if
  known; two builds of the same board are distinct. Preserve candidate and
  composition order for deterministic reporting. Do not pick a winning
  context on the basis of a symbol value or diagnostic.
- Compose original fragments with the same unsaved text for every
  occurrence and relevant context. Load one coherent snapshot for each
  context analysis using the same compiler loader, typed substitution,
  validation and evaluation used by build/replay. Expose reference spans,
  types, selected values, diagnostics and related locations as read-only
  analysis results; do not implement a second resolver or debugger in the
  editor. Never use the staged source or evaluate an expression again just
  to inspect it.
- Hover at a `kconfig.NAME` occurrence shows its exact key, `CONFIG_NAME`,
  declared type, mapped type, resolved value or non-resolved state, and
  build identity. Static binding/member hover shows the type and value
  captured at that **occurrence** when evaluated, not the variable's last
  value. For a repeated fragment or schema instance, include the occurrence
  or instance origin with each distinct result. Show a known type or state
  without inventing a value for an unselected expression. Snapshot metadata
  may be shown for a known reference on an unselected path because it was
  loaded independently of evaluation. Message hover must not force lazy
  evaluation.
- Complete keys after `kconfig.` in expression positions only, never inside
  a comment or string, without `CONFIG_`. Offer `resolved` entries (including
  `false`, zero and `""`), filtered by exact suffix prefix and listed in
  lexical order. For several contexts offer the union and label which
  contexts supply each choice; inserting a completion does not certify
  it is valid in every build. Do not offer unknown, redacted, unavailable
  or unsupported keys.
- Publish compiler-equivalent diagnostics against original source spans
  with related locations, including format/condition operands, Kconfig
  origin and schema instance when available. Label context-specific results;
  identical diagnostics may be merged only if all contributing contexts
  stay visible. If there is no context, or one configured snapshot is
  missing/unreadable/malformed, report configuration unavailability with
  its context and path when known. Keep independent source syntax checks
  and valid sibling contexts, but suppress dependent type, value and
  assertion errors for that failed context. Do not substitute `nil`, pick a
  sibling snapshot, or keep stale values and completions. An ordinary
  composition with no `kconfig` uses existing static analysis if it contains
  no Kconfig references.
- Invalidate on content changes, atomic replacement, removal or creation of
  a known database or snapshot, and on source changes (including unsaved
  edits and closing a buffer with overrides). Reanalyze affected open
  documents without requiring source edits; refresh hover, completion and
  diagnostics and clear old results when a composition disappears. Watch
  relevant paths or provide a server-side refresh for clients that cannot
  watch them. Recheck file identity/content on analysis requests; mtime
  alone must not retain stale data after replacement. Never publish results
  from an older analysis over newer buffer or configuration state.
  The server checks dependencies periodically while Lizp buffers are open
  and again on hover and completion requests; it does not require client
  file watchers.
- Checking never writes artifacts or invokes CMake, Zephyr or the compiler
  subprocess. Treat hover text and values as data, not markup or commands;
  do not log raw snapshots. See
  [sensitive-data handling](lizp-zephyr-static.md#handling-sensitive-data).

For a protocol test, give the two contexts above resolved `LOG_DEFAULT_LEVEL`
values `3` and `4`. In an unsaved buffer, check the reads of `level` on
either side of `(setf level 8)` after
`(defvar level kconfig.LOG_DEFAULT_LEVEL)`: before the write hover shows
`3`/`4` by context; afterward both show `8`. Replace only the QEMU snapshot
with a new valid value and then remove it: results must refresh for that
context while the other build and unsaved sources are unaffected. A relative
`kconfig` field instead skips just that malformed composition.
