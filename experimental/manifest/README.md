# Independent behavior compilation from an S-expression manifest

The same independently compiled 149-byte behavior ran on **two already
linked Cortex-M3 firmware images**. The consumer needed a Python compiler
bundle, the exported manifest and Lizp source. It did not need the firmware
project, headers, SDK, lockfile, ELF or generated C. This is an experiment,
not a new production `lizpc` command or a stable file format.

## Reproduce

Run from the repository root. The first command needs only Python 3.10+.
The integration driver uses the [sensor discovery environment](../native_discovery/README.md)
with `pyelftools` and Zephyr SDK 1.0.1 (Clang, Arm GCC, picolibc and QEMU).

```sh
python3 -B experimental/manifest/test_contract.py -v
PYENV_VERSION=zephyr python3 -B experimental/manifest/experiment.py --sdk ~/.local/zephyr-sdk-1.0.1
```

The integration driver prints a fresh output directory. From that directory,
try a standalone build without JSON, or add `--json inspection.json`:

```sh
python3 -I -S -B compiler/standalone.py \
  --manifest original/firmware.manifest consumer/hot/policy.lizp -o manual.bvm
cmp manual.bvm consumer/hot/policy.bvm
```

To reproduce the consumer side elsewhere, copy only `compiler/`, the
`.manifest` and `.lizp` files. The compiler includes the ordinary Python
frontend, two BVM Python tools and `spec/isa-v0.json`. It prints a resource
report to stdout; the optional JSON file describes the interface, not the
package. JSON is never a compiler input.

## What crosses the boundary

The [exporter](experiment.py) uses the [lockfile fixture](../lockfile/README.md)
to discover C declarations, assign identities, provision the machine and
generate its native adapters. Only granted operations are exported, not
the entire sensor catalog. The canonical format starts like this:

```lisp
(firmware-manifest :version 1 :package-version 1
  (trait monitoring :id 1 :input u32 :result u32 :profile thread
    (type sample :id 1
      (field valid :id 7 :type bool :read sample.valid))
    (function sample.valid :id 1 :args () :returns bool :effects nonblocking)
    (function sensor.read :id 2 :args (u32) :returns i32 :effects nonblocking)
    ;; The actual manifest lists every granted std descriptor here.
    (library std ...))
  (vm monitor :implements monitoring
    :stack-cells 2 :data-cells 1 :binding-slots 3
    :scratch-bytes 190 :package-bytes 149 :fuel 12))
```

`original/firmware.manifest` and `expanded/firmware.manifest` contain the
complete forms. The [reader](contract.py) validates the version, machine,
field/getter agreement, capacities, descriptors and exact `std` catalog.
It reconstructs the scalar trait in memory using the existing trait validator.
The placeholder binding names are internal to the compiler; no C symbols,
offsets or addresses need to be exported. This trial rejects a different
`std` catalog rather than silently granting a different set of operations.

The driver starts each consumer in a new directory containing just the
manifest and source, with an empty environment, isolated Python and no site
packages. A Python audit hook checks file opens against the consumer,
compiler and standard library paths and rejects subprocess and connection
attempts. This checks for accidental dependencies, not hostile code.

## Observed results

The original behavior triggers above 20. The [new policy](../lockfile/hot.lizp)
triggers above 30. The updated firmware adds humidity, grants `alarm.activate`
and renames `sensor.read` to `sensor.fetch` while preserving its identity.
The old source name is not an alias on the new firmware.

| Package / input | Outcome |
|---|---|
| New policy compiled against original export | Byte-identical to in-project compilation; 149 package bytes, 52 code bytes, 12 fuel |
| Same bytes on both firmware images | Accepted; valid reading 25 changed from 1 to 0, invalid stayed 0 |
| Alarm behavior against original manifest | Unknown operation, no package |
| Alarm behavior against expanded manifest | 97 bytes, 5 fuel; accepted on expanded firmware, rejected by original |
| Integer used as Boolean | Type error, no package |
| Oversized behavior against original manifest | Needs four bindings; three available. No package |
| Same behavior against deliberately overstated capacities | Compiler emitted 174 bytes; actual target rejected it against its 149-byte limit |

The host tests also reduce each of the six capacities individually by one
and reject malformed or unsupported manifests. The target does not trust
the host checks. Both negative target cases preserve the installed behavior
and staged input. The alarm fixture is a no-op adapter; no hardware alarm
or external side effect is measured.

Both ELFs are built **before** the independent compilation. QEMU's generic
loader stages one package with a two-byte little-endian length in a 514-byte
mailbox at `0x20300000`, outside the first 3 MiB reserved for the linker.
Each boot runs the preload, then uses `bvm_vm_load()` on the staged bytes.
The envelope belongs only to this harness. No firmware relinking, new
opcodes, package changes or production update transport are involved.

## Limits

One replaceable `u32 → u32` machine, one thread-profile trait, package v1,
the current complete `std` and a single read-only scalar field through an
accessor. The field metadata is **not** direct object or slot verification.
Further work includes multiple machines, richer logical types and permissions,
and compatibility across library revisions. No authentication, board timing,
memory-overhead study, plugins or Zbus integration in this experiment.
