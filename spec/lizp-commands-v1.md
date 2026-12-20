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

## Consumer rules

- A file belongs to every command whose `inputs` contain it. A consumer checks
  each such command and reports each diagnostic against the file it names.
- Checking must not write files: `--out-dir` is accepted for argument
  compatibility and ignored.
- Unknown fields are ignored. A malformed file or entry is reported once and
  skipped; it never disables syntax-only checking.
- The file grants no trust. It only reproduces build options; the build that
  produced it already chose them.
