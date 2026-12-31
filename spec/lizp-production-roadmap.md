# Lizp production conformance roadmap

**Current gate: 0 — maintainer design review.** This is a sequence of
proposed checkpoints, not approval to implement, publish or merge them.
No release number, PR allocation or package version is assigned here.
Use the [design](lizp-production-design.md) and
[decision register](lizp-design-decisions.md) together.

## Checkpoints

| Checkpoint | Depends on | Decisions | Evidence required to finish |
|---|---|---|---|
| 0. Reconcile the design | Experimental and draft baselines | All | Explicit maintainer disposition for each in-scope choice, including migration policy, release scope and any deviations. Record deferred work separately. |
| 1. Public Lizp API | 0 | LZ-API-001, LZ-API-002, LZ-API-003, LZ-LIFE-001 | Compile an application without BVM calls or generated helper names. Test signatures, single evaluation, invalid pointers, zero arguments, void results and readiness states. |
| 2. Provisioning | 1 | LZ-GEN-001, LZ-GEN-002 | Link multiple machines and callers. Inspect immutable table and payload counts, independent state, duplicate definitions and matched build/resource costs. |
| 3. Memory and transitions | 2 | LZ-MEM-001, LZ-MEM-002, LZ-MEM-003, LZ-LIFE-002 | Verify exact-fit and insufficient budgets, workspace contention, failed preload, reinitialization, safe rejection, forced recovery and empty outcomes. |
| 4. Native discovery | 0 | LZ-NATIVE-001, LZ-NATIVE-003 | Use selected declarations and real target headers; test configuration changes, permission failures and C type mismatches without adding core dependencies. |
| 5. Identity and compatibility | 4 | LZ-ID-001, LZ-ID-002, LZ-PKG-001 | Rebuild after reorder, rename, retirement and semantic changes. Check frozen and failed builds leave history untouched. Compile independently with no ledger. |
| 6. Source language | 3, 5 | LZ-LANG-001, LZ-LANG-002, LZ-LANG-003, LZ-PKG-002 | Compile agreed examples; check name collisions, old inputs, source traces, evaluation order, known-invalid indices and runtime bounds. |
| 7. Selected data capabilities | 6, separate scope agreement | LZ-TYPE-001, LZ-NATIVE-004, LZ-LANG-004 | For each selected capability check host/target parity, boundary values, grants, lifetime, fault handling and measured cost. Skip only with recorded deferral. |
| 8. Zephyr lifecycle | 3 | LZ-ZEPHYR-001, LZ-LIFE-001, LZ-LIFE-002 | Verify manual, automatic and deferred paths as agreed, ordering, failures, context rejection and absence of implicit behavior execution. |
| 9. Integrated qualification | 6, 8 and selected work from 7 | LZ-ISA-001, LZ-NATIVE-001, LZ-NATIVE-002, LZ-PKG-001, LZ-PERF-001 and all adopted decisions | Run the monitoring workflow below, review the complete stack and obtain separate functional and architectural verdicts. |

## Checkpoint 0 review agenda

- Confirm the public handle, behavior lookup and transition API; resolve
  initial rejection and recovery **without reopening readiness terminology**.
- Decide metadata vs generated implementation, shared definitions,
  default memory sizing, `:compact`, workspace ownership and legacy support.
- Confirm header discovery dependencies, explicit permissions, identity
  allocation, compatibility history and package profile selection.
- Agree on source syntax and migration diagnostics. Decide separately
  which extended types, libraries, firmware objects and text operations
  belong in this milestone. A separate decision is not approval to add them.
- Confirm the Zephyr lifecycle and scope boundaries. LZ-SCOPE-001 remains
  deferred. Decide which existing draft PRs should be amended and which
  changes warrant new independent PRs before altering the stack.

## Cross-checkpoint acceptance

For each checkpoint, record the revision, applicable IDs, expected behavior,
positive and negative tests, actual commands, outcomes and limitations.
Review compatibility and resource costs separately from correctness.
Preserve old wire fixtures. Where a change affects a stack, retest the
affected descendants. No review or passing suite waives an open decision.

At integration, link two compatible native layouts, then independently
compile **one** update with only the public export, behavior and compiler.
Use the approved Lizp API for the ordinary application. Check const input,
private calibration copy, signed thresholds, persistent count, saturation,
bounded display and continued alarm on overflow. Reject a stale grant
without changing count or display. Accept the update with a new threshold
and fresh state. Restore factory policy without undoing native effects.

Run the [validation suite](../tests/README.md) in the worktree and an
extracted `git archive` without research files. Compare matched flash,
private and shared RAM, stack and hardware timing with the draft baseline;
label simulator evidence separately. Report missing hardware rather than
substituting simulator elapsed time. The final review must identify any
unapproved deviation as a blocker.
