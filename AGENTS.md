# AGENTS.md — BVM / Lizp

## Mission
Build a minimal, deterministic, heap-free embedded behavior engine (BVM) and a Lisp-inspired host-compiled frontend (Lizp). Compile the components. Program the application. Static firmware, dynamic behavior.

Read [PROJECT.md](PROJECT.md) for implemented behavior and [tests/README.md](tests/README.md) for validation. Raw ISA v0 streams are for trusted fixtures, not deployment. Do not silently reinterpret the language or expand the instruction set.

## Experimental decisions and production conformance

Before changing an experimental capability or its production counterpart:

1. Read the [production design](spec/lizp-production-design.md), [decision register](spec/lizp-design-decisions.md) and [roadmap](spec/lizp-production-roadmap.md). Identify the applicable IDs, status, acceptance checks and exclusions. Consult the referenced evidence in the Git checkout.
2. Compare the proposed change and current code with the **approved** decisions. Existing code, a prototype or the latest experiment alone cannot override a decision. Reuse the agreed behavior, not a study's shortcuts. If the evidence is missing, contradictory or insufficient, report the gap and pause the affected work.
3. **Announce any necessary change to the agreed design before implementing it.** State the decision ID, original rule, reason and evidence, alternatives, effects on application code, compatibility, dependencies, memory, performance and maintainability, and your recommendation. Request explicit maintainer agreement on the specific change. This includes changes to syntax, API, ownership, provisioning, code generation, runtime responsibilities or scope.
4. Wait for that agreement. Silence, passing tests, a reviewer verdict or “continue” is not approval. Record the decision, approval reference, scope, rationale and revised checks in the register before relying on it. Do not implement open, deferred or superseded alternatives.
5. Preserve the experiments, measurements and historical reports. `experimental/` is evidence, never a production build, test or runtime dependency. Keep it excluded from source archives. Do not delete or overwrite evidence without explicit approval.

For delegated work, the coordinator passes the decision IDs, evidence paths, scope, exclusions, unresolved choices and acceptance checks to every implementer and reviewer. Workers stop and escalate proposed deviations; the coordinator obtains maintainer agreement. No agent can approve an exception on the maintainer's behalf.

Review **functional correctness and design conformance separately**. Report per-ID evidence or blockers, compatibility, resource costs, test effectiveness and unverified assumptions in handoffs and PRs. An unapproved deviation blocks integration even if all tests pass. Follow the [contribution process](CONTRIBUTING.md#design-conformance).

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
- Interpreter names: BVM (Behavior Virtual Machine), `bvm.c`, `bvm.h`, `bvm_` prefix, `struct bvm`, `.bvm` bytecode, `.lizp` source, `lizpc` compiler. Do not infer the Lizp application API from interpreter names. Avoid `bmv`, `LizpVM`, `BehaviorVM` or `Lizplet`.
- Use project formatting/build conventions if present; otherwise portable C with explicit-width types and Python with typed dataclasses/enums, clear diagnostics and standard library. Use static assertions for layout and range assumptions. Avoid undefined behavior and unchecked narrowing.
- On target, avoid hidden global state, unbounded recursion, dynamic containers, and symbol lookup where numeric bindings suffice. Keep native wrappers small and explicit.
- Namespace library operations. `zephyr.msleep` is a narrowly qualified opt-in, not general blocking permission. Do not introduce a special `await` or `configure` keyword.
- Behavior names (`setup`, `policies`, `application`) are ordinary identifiers. For new trait-backed integrations, invoke the installed behavior without an entry selector. Preserve the existing instance API: direct expressions form an implicit default entry; `defentry-default` is explicit; `defentry` defines named entries. Named-only behaviors need no default. Reject mixed implicit and explicit defaults.

## Definition of done
Code compiles and applicable tests pass; new negative cases exercise failure paths; resource requirements and limits are explicit; documented interface changes are reflected in C/Python and samples; no new heap or platform coupling in core; claims distinguish measured results from estimates. For target changes, report flash/RAM/stack/latency if measured, not merely bytecode size. If blocked, leave an actionable reproducible report rather than inventing results.
