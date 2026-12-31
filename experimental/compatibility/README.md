# Can a released behavior survive a firmware rebuild?

Yes, if its imported operations still mean the same thing, their descriptors
match and the machine still has the required resources. A stable C layout
is not required. A stable scalar signature alone is **not sufficient**.

Run from the repository root (Python 3.10+, C11, optional Zephyr SDK 1.x):

```sh
python3 -B experimental/compatibility/run.py
python3 -B experimental/compatibility/run.py --sdk ~/.local/zephyr-sdk-1.0.1
```

The first uses host ASan and UBSan. The second uses Arm GCC and picolibc on
bare-metal Cortex-M3 QEMU `mps2-an385`, not a Zephyr application. Look in
`build/compatibility/{host,m3}` for frozen `.bvm` packages and in
`firmware/VARIANT` below it for the generated trait, machine, C adapters,
sensor header, `manifest.json` and executable.

## Method

`run.py` compiles three behaviors against the original trait, one against
the expanded trait and one against a dual-unit trait. The same bytes go to
every separately built firmware. Recompiling the original sources against
the reordered and expanded trait must also yield byte-identical packages.
The packages are frozen within each run, not compiler-version goldens.

Each firmware uses the production generated VM, verifier and interpreter.
Before testing each candidate, a fallback identity behavior has input 93
staged. On rejection we check the precise admission reason, then run without
pushing another input and require 93. On acceptance we check the result and
the real C history field, including that only an authorized write changes it.
The fallback is built for the current interface, not part of the five probes.

## Results

`yes` means admitted with the expected behavior. `no` is a missing or
mismatched interface (`BVM_PACKAGE_INTERFACE`). `slots` is insufficient
binding capacity. The last three builds intentionally bypass the historical
registry error to test the target independently.

| Firmware | Monitor °C | Read history | Write first | Read ID | Convert °F |
|---|---|---|---|---|---|
| Original | yes | yes | yes | no | no |
| Added humidity, added ID reader, reordered declarations | yes | yes | yes | yes | no |
| Removed write grant | yes | yes | no | yes | no |
| History shortened from 8 to 4, new reader ID | yes | no | yes | yes | no |
| Removed `valid` and its reader | no | yes | yes | yes | no |
| Replaced Celsius with Fahrenheit under a new ID | no | yes | yes | yes | yes |
| Kept Celsius alongside Fahrenheit | yes | yes | yes | yes | yes |
| One binding slot | slots | yes | yes | yes | no |
| New interface ID | no | no | no | no | no |
| Invalid: reused ID, changed result type | no | yes | yes | yes | no |
| Invalid: reused ID, changed effect | no | yes | yes | yes | no |
| Invalid: reused Celsius ID for Fahrenheit | **77 instead of 25** | yes | yes | yes | no |

Adding humidity moved `valid` from byte 8 to 12 on both targets and
`history` from 20 to 24 on the host and 14 to 18 on Arm. No package contains
these offsets. The current firmware accesses the current C fields.

The monitor needs both `valid` and the Celsius operation. The history reader
promises eight elements, so its ID changes even though the test reads index
zero. The writer only promises the first element; that contract survives.
The verifier does **not** infer shapes, rights or units. Here they are modeled
as distinct approved operations, not direct object slots.

## Implications for the firmware manifest

- Keep explicit interface-scoped operation IDs. Check them against cumulative
  release history, including retired IDs, not just the last firmware image.
  [released.json](released.json) is a fixture ledger for interface 9801,
  not a production schema. It compares declared meaning, arguments, result
  and effect independently of aliases, implementation names and offsets.
- The [package v1 verifier](../../spec/package-v1.md) already compares the
  imported subset. Do not require equality of the whole discovery catalog.
  Changing an incompatible operation requires a new ID. Keep the old
  operation only if the firmware can still honor its original semantics.
- A declared change of units trips the host check. An implementation that
  silently changes behavior without changing the declaration cannot be
  detected this way. Keep conformance tests for released semantics.
- Future direct field access needs equally precise identities and target
  checks. This experiment does not validate the experimental slot prefix,
  whole-object layout compatibility, state migration, update transport or
  authenticity. It measures compatibility, not timing or firmware overhead.
