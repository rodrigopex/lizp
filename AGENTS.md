# AGENTS.md — BVM / Lizp

## Mission
Build a minimal, deterministic, heap-free embedded behavior engine (BVM) and a Lisp-inspired host-compiled frontend (Lizp). Compile the components. Program the application. Static firmware, dynamic behavior.

Read [PROJECT.md](PROJECT.md) for the implemented architecture and [tests/README.md](tests/README.md) for validation. Legacy plans and research under `experimental/` are not release requirements or build inputs. Raw ISA v0 streams are for trusted fixtures, not deployment. Do not silently reinterpret the language or expand the instruction set.

## Architectural invariants
- BVM is portable C, frontend-independent and OS-independent. No Zephyr, Zbus, Zephlets, nanopb, Python or Lisp dependency in the core.
- No heap allocation, GC, runtime compiler, dynamic linking, arbitrary pointers in bytecode, or hidden allocation in VM infrastructure, verifier or target integration. All target buffers, stacks, state and queues have explicit capacity. Host tools may allocate normally.
- Execution is synchronous and caller-owned. BVM creates no threads, scheduler, subscriptions or continuations. A caller may invoke it inline, on work, or on a dedicated thread. Blocking native functions are allowed only in compatible contexts.
- One active invocation per instance; no same-instance reentrancy. Different instances must not share mutable execution state. Reject busy invocation or serialize explicitly; never silently lose an event.
- Native calls use explicit typed bindings, not generic C ABI/FFI or mandatory ELF/DWARF discovery. Lua-inspired stack ABI: wrapper returns number of logical results, negative value means VM fault; application errno is an ordinary result. Validate stack effects.
- Preserve the minimal instruction set unless evidence justifies change. Put arithmetic, structured messages and platform services in native libraries initially.
- Keep any future Zbus integration in the Zephyr port, not the core. Zephlets is not a prerequisite. Typed event entries and subscriptions are not part of v0.1.0.
- Lizp compiler is Python, preferably standard library. The optional language server (`frontends/lizp/lsp/`) may use pinned `pygls`; the compiler never imports it. Reuse validated experiment components after review. Macros expand on the host; no target macro runtime. No unrestricted host eval for source-defined macros.
- Independently verify packages on the target. Reject unsupported features, malformed programs, mismatched interfaces and insufficient capacity. The explicit trusted-embedded build is only for immutable, build-checked code linked into the firmware.

## Workflow
1. Inspect existing repository, instructions, build and experiment files before making changes. Preserve user changes; never overwrite uncommitted work or reset history.
2. Keep scope narrow. Record assumptions, unresolved choices and any deviation in the relevant design document.
3. Add focused tests before or alongside implementation. Run existing regression tests, then relevant new tests. Report exact commands, exit status, failures, skipped tests and environment limitations. Never claim execution or measurements that did not occur.
4. Use reproducible builds and deterministic artifacts. Keep instruction encoding, types and interface contracts synchronized across C and Python; prefer one machine-readable specification plus independent validation.
5. Review C integer arithmetic, alignment, effective type, bounds, lifetimes, concurrency, error paths and allocation. Check native context safety, including lock/reentrant publication risks; nonblocking alone is not sufficient.
6. Prefer simple implementations, small modules and clear interfaces; no speculative plugin manager, JIT, optimizer, generic FFI or scheduler. Avoid dependencies unless justified.
7. Keep tests independent where possible: AST goldens, reference evaluator, bytecode verifier negative tests, host execution and Zephyr integration. Do not weaken assertions to make tests pass.
8. Do not make commits, push, install global dependencies, or alter unrelated files without authorization. Keep the Python prototype, fixtures and comparison report available as the migration baseline. Do not make the archived SBCL comparison a build dependency.

## Coding conventions
- Names: BVM (Behavior Virtual Machine), `bvm.c`, `bvm.h`, `bvm_` prefix, `struct bvm`, `.bvm` bytecode, `.lizp` source, `lizpc` compiler. Avoid `bmv`, `LizpVM`, `BehaviorVM` or `Lizplet`.
- Use project formatting/build conventions if present; otherwise portable C with explicit-width types and Python with typed dataclasses/enums, clear diagnostics and standard library. Use static assertions for layout and range assumptions. Avoid undefined behavior and unchecked narrowing.
- On target, avoid hidden global state, unbounded recursion, dynamic containers, and symbol lookup where numeric bindings suffice. Keep native wrappers small and explicit.
- Namespace library operations. `zephyr.msleep` is a narrowly qualified opt-in, not general blocking permission. Do not introduce a special `await` or `configure` keyword.
- Behavior names (`setup`, `policies`, `application`) are ordinary identifiers. Direct expressions form an implicit default entry; `defentry-default` is explicit; `defentry` defines named entries. Named-only behaviors need no default. Reject mixed implicit and explicit defaults.

## Definition of done
Code compiles and applicable tests pass; new negative cases exercise failure paths; resource requirements and limits are explicit; documented interface changes are reflected in C/Python and samples; no new heap or platform coupling in core; claims distinguish measured results from estimates. For target changes, report flash/RAM/stack/latency if measured, not merely bytecode size. If blocked, leave an actionable reproducible report rather than inventing results.
