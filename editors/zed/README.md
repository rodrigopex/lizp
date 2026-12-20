# Lizp for Zed

This Zed extension adds Lizp (`.lizp`) syntax highlighting and starts the
in-tree Python language server, [`tools/lizp-lsp`](../../tools/lizp-lsp).

## Set up

1. Install the server's pinned dependencies into the environment you build
   Zephyr with. The server needs Python 3.11 or newer; Zephyr v4.5 already
   requires 3.12. Do not install them globally:

   ```sh
   python3 -m pip install --require-hashes -r frontends/lizp/lsp/requirements.txt
   ```

2. In Zed, run **zed: install dev extension** and select this `editors/zed`
   directory. Zed fetches the pinned Common Lisp grammar and compiles the
   extension. This requires Rust installed through `rustup`.

3. Build the application once, for example with `west build`. Zephyr builds
   that run `lizpc` through `bvm_lizpc()` (the BVM samples do) write
   `lizp_commands.json` to the build directory. The server uses it to check a
   file with the same inputs and options as the real build; see
   [the format](../../spec/lizp-commands-v1.md).

The extension finds the server in this order:
- `lsp.lizp-lsp.binary` in Zed settings;
- `tools/lizp-lsp` in the open worktree (the BVM repository);
- `lizp-lsp` on `PATH`.

The server runs under `python3` from the worktree's shell environment. It
looks for `build*/lizp_commands.json` and sysbuild's `build*/*/lizp_commands.json`,
starting next to the file and moving up to the worktree root. For a build
directory elsewhere, set `commandsDir`:

```json
{
  "lsp": {
    "lizp-lsp": {
      "binary": {
        "path": "/path/to/west-venv/bin/python3",
        "arguments": ["/path/to/bvm/tools/lizp-lsp"]
      },
      "initialization_options": { "commandsDir": "/path/to/app/build" }
    }
  }
}
```

## What it does

- **As you type:** reader errors, plus the outline and folding.
- **On open and save:** the server runs every recorded `lizpc` command that
  reads the file. The check uses open buffers rather than the files on disk, and
  writes nothing. Each error and warning, such as `W_ZEPHYR_MSLEEP`, appears in
  the file it names, so an error in a trait shows up in the trait file. Macro
  expansion frames appear as related information. The compiler stops at its
  first error, so a save reports at most one error.
- **With no recorded command for the file:** only syntax errors are shown,
  plus one notice explaining how to get a build context.

Highlighting comes from the Common Lisp tree-sitter grammar plus the queries
in `languages/lizp`. Known limits:
- `NIL` and `T` in capitals are not shown as constants;
- `defun` and `defmacro` use the grammar's Common Lisp function nodes.

The server also offers semantic tokens for clients that use them.
