# CP5B decision: retain the Python `deffeature` parser

Keep CP5A's public Python parser and shared schema validation. The prelude,
`defproperties`, compile-time `defun` and immutable host `defstruct` remain
in scope. Do not integrate the CP5B trial, increase the evaluator limits,
or expose grouped `:include` refinements as production syntax.

The later [layered static macro accounting](../../../spec/lizp-static-metaprogramming.md#limits-and-compatibility-gates)
change is separate from this trial. It leaves the Python parser in place.

## Evidence

The worker tested the trial on `7bb915c` plus CP0–CP5A. Astra reviewed the
exact trial digest
`101bb1c1de1712ba1e9cdd0d6c83a161492d3d5254610140b3180ff8e26edfff`
and did not clear it for integration. The trial and full command evidence
remain in the CP5B worker thread.

| Case | CP5A | CP5B trial |
|---|---|---|
| Empty written schemas | Accepts at least 12,000 | Accepts 294; rejects 295 on evaluator work |
| One written schema with 2,000 properties | Accepted | Rejected on macro value quota |
| Positive Kconfig, header and behavior parity fixtures | Reference | Matched |

Additional trial findings: malformed inclusion headers offered inappropriate
editor completions, multiple grouped refinement rows shared the wrong
generated diagnostic anchor, and the recursive parser rejected 11 simple
refinement rows. The syntax benefit did not justify these regressions or
the additional compiler complexity (+186/−52 production frontend lines
reported by the worker).

The worker's positive checks included 497 Python tests with LSP, 45
LSP-enabled CTest cases, the Kconfig production module suite (5/5), both
QEMU logging variants, and an nRF52833 DK build. Those results are evidence
about the experiment, not a substitute for validation of the retained
integration. The DK was not flashed.
