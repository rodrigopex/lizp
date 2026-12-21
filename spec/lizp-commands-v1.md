# `lizp_commands.json` v1 — Lizp build context

The `bvm_lizpc()` CMake helper records each `lizpc`
invocation so editor tooling can check a `.lizp` file with the same inputs
and options as the real build, like `compile_commands.json` for C. It does
not change `lizpc` output, the ISA or any package format, and nothing on the
target reads it. See [editor checks](../frontends/lizp/README.md#editor-checks-and-language-server).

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
| `inputs` | Absolute paths of every `.lizp` file the invocation reads: the positional source plus any `--trait`, `--behavior-source` and `--vm-source`. Unique, in argument order. |

`--declarations` names a C header that generated code includes; `lizpc` does
not read it, so it is not an input.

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
      "out_dir": "/abs/build/generated"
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
