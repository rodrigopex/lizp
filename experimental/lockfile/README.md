# When does Lizp need identity history?

Use `dev` before publication. It supports hot replacement without creating
or consulting an application lockfile. `scratch` remains a comparison here,
not a recommended fourth user-facing mode. Its only additional property is
zero ledger writes. Sealing a VM is a separate provisioning decision.
This is an isolated host experiment, not new `lizpc` flags.

| Mode | `lizp.lock` | Replacement |
|---|---|---|
| `dev` | Disposable file in the build directory | Yes, within a session |
| `scratch` | Never read or written; assign from current declarations only | Sealed preload only; rebuild firmware to change behavior |
| `auto` | Create or update after success; keep across builds | Yes |
| `frozen` | Require an existing, up-to-date file; never write | Yes |

Use `auto` once packages must survive a clean build. Establish the tracked
contract from source and recompile behaviors; do not copy the dev ledger or
ship temporary binaries. This runner starts tracked history from the original
source before applying the rename. A standalone first publication with
historical rename annotations is not implemented.
Never delete a published ledger to work around a conflict. A missing ledger
looks like a new project to `auto`; use `frozen` in CI and release builds.

## Reproduce

From the project root, run the host tests with Python 3.10+. The integration
run requires `pyelftools` (imported by the existing [discovery
tools](../native_discovery/README.md)), Zephyr SDK 1.x with Clang, Arm GCC
and QEMU. Replace `PYENV_VERSION=zephyr` with your environment if needed.

```sh
python3 -B experimental/lockfile/test_ledger.py -v
PYENV_VERSION=zephyr python3 -B experimental/lockfile/run.py --sdk ~/.local/zephyr-sdk-1.0.1
```

The runner prints a fresh directory under `build/lockfile/` representing one
application. Compare its `lizp.lock` with `build/lizp.lock` (clean session),
`prior-build/lizp.lock` (before clean) and `other-build/lizp.lock` (independent).
Inspect each trial's `trait.lizp`,
`machine.lizp`, `vm_resources.json` and `monitor.elf`. It never modifies a
real application lockfile. The host tests use temporary directories.

## Observed on bare-metal Cortex-M3 QEMU, SDK 1.0.1

The trial runs the production generated VM and checks both valid and invalid
sensor inputs before and after each load attempt.

### Development session

The preloaded behavior uses threshold 20. The independently compiled
[replacement](hot.lizp) uses 30. The C harness embeds both packages as
fixtures and calls `bvm_vm_load()` on the running VM; no transport or
physical board flashing is involved. A valid reading of 25 changes from
result 1 to 0 after a successful hot swap. After a failed load it stays 1.

| Trial | Session | Result |
|---|---|---|
| Hot swap on original interface | A | Stricter policy ran |
| Added humidity and an operation, renamed `sensor.read` | A | Same stricter package ran unchanged |
| Independent directory, original operations | B | Rejected A's package |
| Changed history from 8 to 4 elements | C | Automatic restart; rejected A's package |
| Incremental rebuild with 4 elements | C | Accepted C's package |
| Clean build of the same source at the same path | D | Rejected C's package despite identical operation IDs |
| Tracked firmware vs dev package, and vice versa | Tracked / B | Both rejected |

`dev` keeps one trait's session ID and its assignments in one atomic
`lizp-dev` file. A compatible edit preserves the session. A conflict with
history retries allocation from current declarations, without requiring a
migration. This is intentionally conservative: even a shape change to an
unused discovered field restarts the entire session. Rebuild the firmware
and recompile packages for the new session. Invalid declarations, corrupt
ledgers and generation failures do not publish a reset.

The experiment uses a random interface ID from `0x80000002..0xffffffff`
for a fresh session. A reset excludes the immediately previous ID when
known. Independent or clean builds can collide; copying a build directory
also copies its identity. This is an accidental-mismatch check, not global
uniqueness, reproducible clean-build bytes or authentication.

### Tracked and scratch controls

| Step | `sample.valid` | Read operation | `alarm.activate` | Candidate result |
|---|---:|---:|---:|---|
| Scratch [original](original.lizp) | 1 | 2 | — | Sealed; no lock created |
| Auto original | 1 | 2 | — | Rejected scratch image despite identical operation numbers |
| Auto [expanded](expanded.lizp), humidity enabled | 1 | 2 | 3 | Original tracked image ran |
| Scratch expanded | 2 | 3 | 1 | Sealed; tracked file unchanged |
| Frozen expanded, humidity disabled | 1 | 2 | 3 | Original tracked image ran |

The tracked packages were byte-identical (149 bytes), including after
`sensor.read` became `sensor.fetch` via `:renamed-from`. Missing humidity on
the last build did not retire its field ID. Scratch uses `0x80000001`
**in this one-trait fixture only** and sets `:sealed t`. A
different interface prevents mixing with tracked images here; it is neither
authentication nor a unique per-build identifier.

## Scope and limitations

- [ledger.py](ledger.py) assigns IDs in sorted order within each scope,
  retaining prior assignments, previous names and explicit reservations.
  Rows contain state, scope, number, logical name, contract and any old names.
  Tracked IDs are never recycled. A tracked rename must reference the previous
  name and preserve the contract. Scratch has no history to validate.
- Validation and generation precede same-directory atomic replacement. A
  no-op does not rewrite the file. One writer at a time; no concurrent build
  coordination, crash durability guarantee or cross-branch merge algorithm.
- [run.py](run.py) handles only the sensor fixture, two reviewed functions
  and a fixed validity accessor. SDK Clang discovers the current C declarations.
  Top-level sample fields get historical IDs, but only trait and operation
  IDs reach the scalar VM. No automatic semantic inference, general import
  parser, direct field-slot verifier or production migration tooling.
- The current model conservatively retains even unpublished tracked
  assignments. Retirement is explicit in the host API, not inferred from a
  missing declaration. The host tests also cover malformed history, conflicts,
  failed generation and failed publication. No timing or size benchmark.
