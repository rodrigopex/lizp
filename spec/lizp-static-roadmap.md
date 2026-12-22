# Lizp static configuration roadmap

These checkpoints describe the implemented configuration pipeline, not a
release version. The portable compiler reads a snapshot without importing
Zephyr. The Zephyr module produces that snapshot automatically, and the
editor uses the same inputs as the compiler.

| Checkpoint | Depends on | Contract and validation |
|---|---|---|
| CP1: Configuration contracts | — | [Static language](lizp-static.md), [C API](lizp-static-c-api.md) and [build metadata](lizp-commands-v1.md) |
| CP2: Static strings | CP1 | [Typed string expressions](lizp-static.md#static-strings-cp2), [portable C11 byte representation](lizp-static-c-api.md#string-values-cp2) and rejection by behavior backends |
| CP3: Formatting and assertions | CP2 | [Python formatting subset](lizp-static.md#format-cp3), [lazy assertion messages](lizp-static.md#assertion-messages-cp3) and bounded diagnostics |
| CP4: Typed Kconfig references | CP2 | [Snapshot v1](lizp-zephyr-static.md#snapshot-v1-cp4-and-cp5), [substitution](lizp-static.md#resolved-kconfig-expressions-cp4), structural selection and original source locations |
| CP5: Zephyr adapter | CP1 | [Resolved model extraction](lizp-zephyr-static.md#resolved-zephyr-adapter-cp5), deterministic publication and redaction |
| CP6: Module and build | CP3–5 | [Discovery and ordered composition](lizp-zephyr-static.md#zephyr-module-and-build-composition-cp6), incremental rebuilds and byte-identical replay |
| CP7: Editor support | CP6 | [Protocol checks](lizp-commands-v1.md#editor-analysis) for hover, completion, diagnostics, refresh, multiple builds and unsaved text |
| CP8: Reference application | CP7 | [Sample and qualification](../samples/zephyr/static/README.md) on Cortex-M3 QEMU and the nRF52833 DK |

See the [test guide](../tests/README.md) for the host, language server and
Zephyr checks. The [portable sample](../samples/host/static/README.md) and
[Zephyr Ztest](../tests/zephyr/lizp_static_config/README.md) remain independent
of the automatic module.

The integration reads Kconfig, not Devicetree, and never changes platform
configuration. It adds no behavior types, VM instructions or target runtime.
