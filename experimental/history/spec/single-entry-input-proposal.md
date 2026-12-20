# Proposal: run the machine with a fixed external contract

Status: checkpoints 7A.1 and 7A.2 implement provision-time scalar contract,
single-body admission and staged push/run/pop in the C host proof.
Checkpoint 7A.3 originally added build-time Lizp machine generation and
machine-bound standalone compilation; its primary Astra review is cleared.
The [portability follow-up](portable-behavior-proposal.md) supersedes that
compiler workflow with shared traits and named behaviors.
The API is not frozen. This follows the
[Phase 7A host activation proof](runtime-activation-proposal.md) and
replaces its proposed multi-entry VM API, not the earlier firmware-linked
APIs already used by existing samples.

## Ownership

| Owner | Responsibility |
|---|---|
| Machine | Fixes its external contract: input types, result types, exposed natives, and resource ceilings. |
| Behavior | Implements what happens on a run. Owns the logic and initial state. Can call private helpers and choose what to do based on input or state. |
| Application | Chooses when to invoke the behavior, prepares input, and interprets any results. Owns command values and their meaning, if it uses commands at all. |

The external contract stays fixed when the behavior changes. Admission
rejects a behavior with different input or result types, even if its code
would fit the VM. This is a check of representation, not meaning: if
`u32` contains a command, the application owns its command values and
semantics. A fixed contract does not seal the program. `:sealed t` still
means that the behavior itself cannot be replaced.

Do not add framework concepts such as `command`, `event type`, or
`subbehavior`. Those can be ordinary application values, macros, and
private functions. A C macro or typed helper can package input; a Lizp
macro can generate dispatch code at compile time. Neither is a runtime
input type. `BVM_CALL_THREAD` still describes the real execution context,
not application input.

## Scalar host proof

Prove one `u32` input and one `u32` result first. The first proof uses a
fixed C declaration and does not freeze Lisp syntax.

### Checkpoint boundaries

- **7A.1 — machine contract and admission (implemented, Astra-cleared).**
  `bvm_vm_config.signature` is mandatory even for an empty machine. This
  checkpoint accepts exactly `{1, 1, {u32, u32}}`; it does not expose a
  generalized scalar machine contract yet. The one wire body must match
  both counts and ordered types. Framing runs first, then interface
  comparison and fingerprint checking, then the existing independent
  resource/code/flow checks. Contract or body-count mismatches report
  `INTERFACE`, not an activation error after live state has changed.
  Preloaded and replacement images use the same admission path.
- **7A.2 — staged input and final invocation API (implemented).**
  Removes the Phase 7A named invocation and signature-query API. Typed
  push/run/pop follows the semantics below. The internal verified executor
  resolves the sole body without an application selector or argument copy.
  Failed loads preserve staged input or unread results, current image,
  active bindings and persistent state.
- **7A.3 frontend checkpoint (implemented; Astra-cleared; compiler workflow
  superseded by portability).** Originally generated machine configuration
  and compiled against it; now compile named behaviors against shared traits.
  Earlier firmware-linked APIs
  and package v1 exact-entry verification are unchanged throughout.

Steps 1–3 are implemented in the C host proof; step 4 adds frontend generation:

1. Change the Phase 7A VM configuration to declare its input and result
   types, including when it starts empty. Do not infer its external
   contract from whichever behavior happens to load first. Remove the
   Phase 7A named-entry invocation and entry-signature lookup APIs;
   callers run the machine, not an entry.
2. A runnable package must have one code body. Apply independent package
   v1 checks and compare both input and result types against the machine
   contract before activation. Compare types, not just cell counts. A
   rejected load must leave the previous behavior, persistent data,
   staged arguments, and unread results intact. The same signature rule
   applies to preloaded and replacement behaviors.
3. Add typed pushes before `run`, and keep typed pops after `run`.
   For example: `bvm_vm_push_u32(&vm, input)`,
   `bvm_vm_run(&vm, BVM_CALL_THREAD)`, then `bvm_vm_pop_u32(&vm, &result)`.
   Each push checks the next input type and stages the cell on the existing
   operand stack. `run` takes no application arguments; it checks that
   input is complete and starts the verified body with those cells already
   on the stack. Do not copy the cells into a second buffer. The call
   context remains a separate argument for execution safety.
4. Once the host proof passes, make `(vm …)` generate the machine config,
   native descriptors, and buffers. Compile the behavior against the
   machine's external contract rather than asking the application to
   hand-encode types or allocate buffers.

The first successful push for a new run discards unread results. A failed
push does not change staged input or results. `run` with incomplete input
does not execute code or consume the staged prefix. Once execution begins,
the input is consumed even if the behavior faults; faults publish no
results. Successful replacement resets persistent state and clears both
staged input and unread results. The existing busy and idle rules apply.

Rejected execution context is a preflight failure: it preserves the staged
argument (and any unread result when no argument is pending). Only
`BVM_CALL_THREAD` is accepted, supplied explicitly by the caller. Missing
or extra input reports `BVM_ERR_INPUT_COUNT`; `bool` and `i32` pushes report
`BVM_ERR_INPUT_TYPE` without changing anything. These diagnostic typed
pushes do not generalize the fixed `u32` machine contract. Wrong typed pops
remain non-consuming conveniences. There is no discard API in this proof.
With one input cell, an incomplete prefix is necessarily empty.

Package v1 still encodes its code body as an entry record. For a body with
input the compiler emits a nonzero ID, because v1 forbids arguments on ID
`0`. That ID is internal to the encoding. There is no selector, entry name,
or multi-entry compatibility mode in the new VM API. The wire encoding and
earlier firmware-linked APIs stay unchanged.

### Acceptance

- Run two behaviors with the same contract but different logic. Replace
  one with the other and verify that the same push, run, and pop calls work
  without recompiling the caller.
- Reject a different input or result type of the same cell width, wrong
  arity, and a package with multiple code bodies. Verify rejection preserves
  the active behavior, state, and staged arguments or unread results.
- Exercise missing input, a wrong typed push, an extra push, a behavior
  fault, preloaded admission, and busy replacement. Keep existing
  firmware-linked regressions passing.

## Structured input is a separate proof

The current host spelling and build commands are documented in
[`frontends/lizp/README.md`](../../../frontends/lizp/README.md#trait-backed-machine-generation).
It uses `(vm NAME :implements TRAIT …)` and a separately named
`(behavior NAME :requires TRAIT :input LOCAL …)`, with a shared `vm-trait`
owning keyword `defnative` declarations and typed adapters.
Resource dimensions are stack/data cells, per-bank binding slots, scratch
bytes, package bytes and fuel. All are explicit for empty machines; preloads
can infer unspecified bounds. This does not change package v1 or legacy APIs.

C may eventually pass a pointer to caller-owned input, including a
`const void *` if the C API needs type erasure. A bare pointer is not a
verified type contract: the machine and trusted C adapter must establish
the expected type/layout and required size and alignment. A borrowed
object must stay live through the synchronous call and must not escape
it. Do not encode C addresses as scalar cells or let bytecode cast or
dereference a pointer.

First prove the scalar path. Then define and test the borrowed-object
contract before admitting structured input. That work still needs the
typed-lifetime checks from Phase 5; changing the run API does not by itself
prove them or enable OTA.
