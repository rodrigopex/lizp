# Lizp host macro expander

This Python prototype expands `.lizp` source into canonical JSON core syntax.
It does not perform full type checking or resource analysis, generate `.bvm`
bytecode, or run on the target. The test harness validates the core subset
before interpreting it with mock native calls and a mock Zbus adapter.

Run from this directory with Python 3.10 or newer. No third-party packages or
Lisp runtime are required.

```sh
python3 python/expand.py --tier builtins fixtures/when.lizp
python3 python/expand.py --tier templates fixtures/templates.lizp
python3 python/expand.py --tier programmable fixtures/programmable.lizp
python3 tests/run.py
python3 tests/count_loc.py
```

- `builtins`: host-defined `when`, `dotimes`, `machine`, and `bt`.
- `templates`: adds source-defined `defmacro` with positional parameters,
  optional `&body`, and quasiquote interpolation. Computed unquotes are rejected.
- `programmable`: adds a restricted compile-time evaluator with local recursion
  and `gensym` for explicit capture avoidance. This is not full macro hygiene.

Run only trusted inputs. The macro rewrite limit is not an execution or memory
limit for programmable bodies. Reader and expansion diagnostics go to stderr;
canonical core goes to stdout. The test runner checks the wire output and
determinism in fresh, timed processes.

See [the archived experiment report](REPORT.md) for the rationale for choosing
Python, the syntax and wire contract, and the untested build integration sketch.
