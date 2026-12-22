# Research and historical material — not part of v0.1.0

Start with the [implemented architecture](../PROJECT.md) for current behavior.
The build, compiler, libraries, examples and release tests do not import
anything here. `git archive` omits this directory. Paths in research
commands refer to the reconstructed study tree, not the v0.1.0 checkout.

| Archive | What it preserves |
|---|---|
| [Performance](performance/README.md) | [Board comparison and JIT findings](performance/tests/benchmarks/RESULTS.md), workloads, Lua controls, timing tools, private ISA and compiler experiments. |
| [Macro prototype](lizp-macro-experiment/README.md) | The original Python expander, 39 migration fixtures and [Python/SBCL comparison](lizp-macro-experiment/REPORT.md). The production compiler does not import it. |
| [History](history/PLAN.md) | The former [architecture](history/PROJECT.md), phase records, [type design](history/TYPE_SYSTEM.md), [static configuration](history/STATIC_CONFIGURATION.md) and [proposals](history/spec/). Historical statements of status or priority are not release commitments. |
| [Lizp static prelude](history/lizp-prelude/lizp-prelude-roadmap.md) | Implementation checkpoints, [resource measurements](history/lizp-prelude/lizp-static-resource-evidence.md), and the [schema parser trial decision](history/lizp-prelude/lizp-prelude-cp5b-decision.md). |
| Compiler and verification notes | [Compiler internals](history/lizp-compiler.md), [C binding cases](history/spec/native-manifest-v1.md), [wire vectors](history/spec/package-v1-vectors.md) and [host replay](history/host-replay.md). |
| Zephyr records | [Setup test](history/zephyr-setup.md), [counter memory comparison](history/zephyr-counters.md) and [sleep qualification](history/zephyr-msleep.md). |

## Decisions for v0.1.0

| Disposition | Reason |
|---|---|
| Retain pointer decoding and avoid repeat branch scans on validated code | No encoding or ABI change. Heavy steady p99 fell 3.26%; the LTO controller did not improve. Raw execution still checks taken branch boundaries. |
| Keep discarded assignment reload trimming and GCC `-Os` + LTO opt-in | Useful on the measured images; neither is a universal target default. |
| Defer superinstructions and the hybrid slot ISA | Heavy improved only 3.14% net in the hybrid comparison after accounting for the extra handler. Not enough evidence across ordinary policies to revise the ISA, verifier or fuel contract. |
| Exclude private arithmetic, overflow-builtin profiles and private-slot pruning | The arithmetic work needs private encodings. Pruning helped heavy but left controller and debounce bytes unchanged. Neither is a supported compiler mode. |
| Drop forced native-frame inlining from the shipping path | Debounce gained 0.52% steady, cost 1.07% on first use and added 272 B flash. Use the checked public frame helpers. |
| Defer copy-and-patch JIT | A separate controller trial saved 8.26% steady but increased startup cost and flash. Different cache, LTO and memory settings prevent a direct Lua comparison. Only the findings are included here. |
| Retire the old phase checklist, provisional machine syntax and mock services as product guidance | Current syntax uses named behaviors, traits and explicit machine declarations. The macro prototype's mock Zbus is not an integration. |

Removed redundant compiler dependency lists, the temporary missing-emitter
fallback and obsolete review instructions from the active project. Generated
firmware, local workspaces, raw captures and build logs are not release
inputs. Keep the [live regression suite](../tests/README.md) independent
of this archive. Reopen performance work only with an application budget,
representative traces and matched comparison builds.
