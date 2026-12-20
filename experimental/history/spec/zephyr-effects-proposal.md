# Proposal: bounded direct `zephyr.msleep` for trait-backed machines

Status: checkpoint **#4A contract proposal**, documentation only. This selects
a concrete design for later approval and implementation; it does not freeze
a new format, change admission, or ship a Zephyr library. The frozen
[package v1](../../../spec/package-v1.md) and ISA v0 remain unchanged.

## 1. Scope and selected direction

The user-selected API is optional, direct `zephyr.msleep`. Users choose
whether firmware exposes it. It suspends the **calling Zephyr thread**, not
a VM continuation. Compilation gives an advisory, nonfatal emitted-call
warning. No busy-wait, generic `MAY_BLOCK` permission, scheduler, cancellation,
asynchronous invocation or new opcode is added. Yield, printk, format
catalogs and runtime pairs are deferred, not prerequisites or approved exports.

`zephyr` is the public library name. Importing it establishes source scope,
never authority. Core BVM and verification stay OS-independent. The initial
extension supports only the existing trait-backed fixed machine: one entry,
ID `1`, `THREAD`, one `u32` input and one `u32` result. The general package
API does not gain blocking support.

## 2. Encoding decision grounded in current bytes

V1 has a 50-byte header: `BVMP` at offsets 0–3, package version at 4,
ISA version at 5, counts/lengths at 6–13, interface ID at 14–17 and digest
at 18–49. Records immediately follow; there are no flags, extension records,
padding or trailing data. Effects are exactly `00`, `01` (`MAY_BLOCK`),
`02` (`INLINE_SAFE`); other values are malformed. Profiles are `00`
(`THREAD`) and `01` (`INLINE`).

Inspected implementation sources:

- [`frontends/lizp/package.py`](../../../frontends/lizp/package.py) and
  [`tools/bvm_package.py`](../../../tools/bvm_package.py): v1 emission, analysis,
  fingerprint projection and parsing.
- [`core/bvm_package.c`](../../../core/bvm_package.c): `frame_package` checks
  version before records and requires exact metadata extent; descriptor
  matching and fingerprint checks precede code/profile analysis.
- [`core/bvm_package_flow.c`](../../../core/bvm_package_flow.c): `valid_profiles`
  rejects every imported `MAY_BLOCK`, even unused, after code/CFG validation.
- [`package-v1-counter.hex`](../../../spec/package-v1-counter.hex) begins
  `42 56 4d 50 01 00`; its first entry starts at byte 50, not after flags.

| Approach | Actual encoding consequence | Choice |
|---|---|---|
| Feature field/trailer in v1 | No reserved space; changes offsets or violates exact metadata extent. | Reject. |
| New effect/profile byte as required feature | Old parser rejects FORMAT, but overloads effects/context and still needs distinct compatibility/authority rules. Existing `01` alone silently reinterprets v1. | Reject. |
| Narrow version bump, same record sizes | Old verifier rejects VERSION at byte 4. Reuses scalar records and ISA v0 without overloading effects. | **Choose package 2, ISA 0.** |

### Proposed v2 bytes and fingerprint

Only header byte 4 changes to `02`; offsets, sizes, type IDs, records, code
rules and effect bytes retain v1 encodings. No resource claim or extension
record is added. V2 is supported only by the opted-in fixed-machine verifier.
The general package API, old verifiers and non-opted fixed machines return
`VERSION` for v2. Unsupported package/ISA pairs return `VERSION`. Never retry
as v1, raw execution or trusted embedded execution.

V2 SHA-256 hashes the exact v1 §3 sequence with two changes:

1. Replace ASCII `BVM-IFACE-v1` plus NUL with `BVM-IFACE-v2` plus NUL.
2. After the complete import projection append `sleep_native_id:u32`,
   `max_call_ms:u32`, `max_invocation_ms:u32`, little-endian, without padding.

The producer uses trait values; the independent verifier uses trusted,
immutable machine values. The package carries only the digest, not selectable
limits. Include all three fields even if there is no sleep import. Exact
descriptor comparison is still mandatory. Changed limits change the digest
and require recompilation, not reinterpretation of existing packages. V1
always uses its original domain/sequence with no appended fields.
The fingerprint matches compatibility; it does **not authenticate** an update.
Deployment/transport authentication and permission remain separate gates.

## 3. Stable identity and explicit authority

The following is proposed syntax for later implementation, **not supported
by today's parser**:

```lisp
(vm-trait sleepy :id 9200 :input u32 :result u32
  :libraries (std zephyr)
  :msleep (:id 1514995713 :max-call-ms 1000 :max-invocation-ms 3000))

(vm sleeping_vm :implements sleepy :allow-msleep t :preload policy)
```

The catalog exports only `zephyr.msleep`, ID `0x5A4D0001` (`1514995713`)
within each interface's native namespace, signature `(i32) -> i32`,
effect `MAY_BLOCK` (`01`), frame binding, reviewed wrapper
`bvm_zephyr_msleep`. The declared ID must equal this catalog ID, not an
arbitrary source-selected ID. Apply existing combined library/application
ID, name and C-symbol collision checks. An alias, name hash, address,
source-order ID or arbitrary metadata cannot confer the sleep role.
Changed units, result meaning or accounting semantics require a new ID.
Changing only configured limits retains the ID but changes the v2 digest.
This is a proposed reservation, not a change to the current catalog.

- `:libraries (zephyr)` and the complete `:msleep` tuple must occur together.
  Reject missing/duplicate/unknown fields, wrong ID and collisions.
  Set `L = max_call_ms` in `1..INT32_MAX`, `B = max_invocation_ms` in
  `L..UINT32_MAX`. Validate exact host integers before checked narrowing.
  Zero capacity is not an alternative disable mechanism.
- The implementing machine must explicitly specify `:allow-msleep t`,
  using the existing Boolean literals `t`/`nil`, not symbols `true`/`false`.
  Require a Boolean literal, not an integer or truthy symbol. Even if empty
  or sealed, missing/nil with that trait is an error;
  t without that trait is also an error. Users avoiding exposure select
  a trait without `zephyr`; a preload cannot create authority.
- The future fixed-machine C config has one optional dedicated immutable
  sleep-contract object containing exactly ID, L and B; NULL disables it.
  No extensible per-native metadata table is introduced. Validate its fields
  and resolve the ID to the exact signature/effect and reviewed wrapper
  function, not merely a non-NULL function or matching source name.
  The Zephyr adapter's trusted provisioning validator establishes the
  expected wrapper function identity; portable core need not link or name
  a Zephyr symbol. Firmware must route all opted-in provisioning through
  this validator, including an empty machine with no initial package.
  Firmware is trusted to bind that function truthfully. Config is live,
  immutable and disjoint from mutable backing for the machine lifetime.
- A registry descriptor alone is insufficient without the dedicated config
  and machine opt-in. The registry remains the machine's entire exposed set:
  an unexposed ID fails `INTERFACE`. Do not add a fixed-machine grant list;
  general v1 API grants and `CAPABILITY` behavior are unchanged.
- Behaviors default to v1 regardless of available libraries. V2 requires
  explicit `:package-version 2` on the existing `behavior` declaration,
  alongside its existing `:requires` and `:input`. Accept only exact
  non-Boolean integer literals 1 or 2 (Python bool is not an integer here);
  reject duplicates/other values. V2 requires a sleep-enabled trait even
  when it emits no sleep import. Never automatically upgrade on a call.

An explicit source import, such as `(import zephyr as z)`, is required before
using any selected library export. Trait exposure does not synthesize library
imports. Later trait compilation must distinguish library rows from legacy
application rows when synthesizing the latter's existing namespace imports.
Without library selection, preserve legacy application-owned names/IDs,
including an application native named `zephyr.msleep` or using the same numeric
ID: do not reinterpret it, warn about it as this catalog binding, or prohibit
it globally. The special role requires the complete opted-in catalog/config
identity, not name/ID alone. Collision validation applies when selecting the
library. Explicit library import resolves aliases without granting authority.
Standalone/preload compilation share trait/version/lowering/emission paths;
empty machines can load the same bytes without preload-generated authority.
Only target-verified fixed machines are in scope. Legacy instance generation,
trusted embedded instances and raw/direct C calls do not gain this library
or provide alternative package admission routes.

## 4. Admission matrix and error ordering

Rows assume earlier applicable stages pass. S is the exact sleep import,
including an unused import; N is only v1-compatible nonblocking imports,
possibly none. A source library declaration need not create a wire import.

| Package | Target sleep opt-in | Imports/profile | Required outcome |
|---|---|---|---|
| v1 | off or on | N, fixed THREAD | Original acceptance and bytes unchanged. |
| v1 | off or on | S or any matched MAY_BLOCK, THREAD | PROFILE, even unused. |
| v1 | off or on | INLINE | Original general API rules; fixed machine rejects as today. |
| v2 | old verifier, general API, or fixed target off | any | VERSION. |
| v2 | on | N or S, fixed THREAD, reservation fits | Accept if all other original checks pass. |
| v2 | on | any other matched MAY_BLOCK | PROFILE, even unused. |
| v2 | on | INLINE | PROFILE in fixed-machine path; unknown profile bytes are FORMAT. |
| v2 | on | missing/unexposed ID, wrong signature/effect, interface or digest | INTERFACE. |
| v2 | on | malformed effects/types/counts/trailing data | FORMAT. |
| v2 | on | sleep reservation exceeds B | PROFILE in reservation subcheck. |

Trusted configuration validation precedes parsing. At the public fixed-machine
initialization boundary, invalid trusted config returns `BVM_ERR_ARGUMENT`
without initializing the VM, including when there is no preload. At the
lower-level verifier boundary invalid authority/config returns
`BVM_PACKAGE_CONFIGURATION`. Do not conflate these layers with an initial
package's admission rejection, which returns `BVM_ERR_ADMISSION` and its
admission reason while leaving an initialized empty machine.
Retain framing precedence: package byte capacity, minimum header/magic,
supported package/ISA version, record format. For supported v2 retain
interface/fingerprint, capacities, code decode/scratch, CFG edges and
reachability ordering. In the profile stage check blocking import identities,
then entry eligibility, then reservation; stack/type and exact stack/fuel
analysis follow as in v1. Thus malformed CFG wins over reservation errors;
an interface mismatch wins over profile errors. No new admission enum is
needed. V2 permits only S in addition to v1-compatible imports; it never
generically authorizes `MAY_BLOCK`.

As in current machine matching, the fingerprint uses the wire entry ID/profile
with the trusted fixed signature. V2's profile stage additionally requires
entry ID 1 and THREAD (a different ID or INLINE is PROFILE). An INLINE record
with a correctly recomputed digest therefore reaches PROFILE; a mismatching
digest fails earlier. This new ID restriction applies only to v2, not v1.
Preloads, first initialization and replacements use the same independent
version-aware verifier. Sealing restricts replacement, not initial checks.

## 5. Aggregate requested-ms accounting without mutable counters

Choose a **conservative static reservation**, not runtime cumulative state.
After decode/forward-only reachability, count every decoded NATIVE selecting
the resolved sleep import in the sole body. Let that count be N. Count both
sides of branches even if mutually exclusive; an unused import gives N=0.
Admit only if `N <= B / L`. Report `R = N * L` milliseconds only after that
check and checked representability. Use a checked `uint32_t` accumulator
(N cannot exceed the 65535-byte code bound). Division avoids overflow for
maximum limits; do not compute an unchecked product to test admission.

Each such instruction executes at most once in the forward-only body. For
valid requests `d_i`, `0 <= d_i <= L`, so per invocation:

`sum(d_i) <= executed_calls * L <= N * L <= B`.

This is a bound on **requested milliseconds**, not elapsed sleep, actual
suspension, total native work or a deadline. Early wake refunds nothing.
Every invocation automatically has the same fresh static bound; no mutable
counter exists to reset, refund, overflow or retain after a fault. No global,
thread-local, wrapper-static or shared mutable user-object accounting state
is permitted.

Tradeoff: L=1000, B=1000 rejects two 1-ms calls, including mutually exclusive
ones. Longest-path sleep counts could accept exclusive branches but add
analysis/workspace; runtime charging accepts small requests but requires
lifecycle-safe dispatch counter plumbing. Prefer the simpler conservative
bound for this extension. If this restriction becomes a product problem,
request a separately reviewed contract change, not an implicit relaxation.

### Typed frame and duration semantics

Use the existing bounded frame ABI. Pop one cell, decode two's-complement
i32 with the existing helper, reject d<0 or d>L **before effects**, call
`k_msleep(d)` exactly once without scaling/clamping/sentinels, push the
i32 remaining-ms result and return logical result count 1. Zero is forwarded
as zero, not skipped or interpreted as indefinite. Dynamic and literal values
use the same runtime check; no new constant-folding/range-rejection policy
is required. No minimum delay is promised, including for early wake.

Before exposure, the pinned Zephyr revision/configuration must support every
argument in the configured `0..L` range as a representable, finite,
non-spinning kernel sleep operation, including its zero-duration semantics.
C i32 representability alone does not establish timeout/tick conversion,
sentinel exclusion or scheduler eligibility. Unsupported configurations must
fail trusted provisioning before exposure, not clamp or substitute a busy-wait.
Record the kernel/configuration qualification separately from measurements.
Establish pinned argument/result semantics and checked representable C
conversions in implementation. An unrepresentable backend result faults
without publishing a result; the completed sleep cannot be rolled back.
No unchecked narrowing or errno reinterpretation is permitted.
Bad arguments/helper failures return negative and become `NATIVE_FAULT`;
nonnegative wrong result count/frame effects remain `NATIVE_EFFECT`.
Preserve the lower stack prefix; frame references cannot escape.

Supply L by setting the reviewed descriptor's `.user` directly to that
machine's dedicated immutable sleep config object. Trusted provisioning
compares pointer equality against its expected config object before any
dereference; NULL or another machine's object is invalid. Do not dereference
arbitrary user metadata to discover a role. Apply config lifetime/disjointness
requirements to this object. B is admission-only.
The wrapper receives no whole-VM pointer, package pointer or mutable budget.

## 6. Invocation, replacement and actual caller classification

An invocation remains synchronous, active and busy through sleep, including
zero/early wake, until wrapper and entry return. All operations remain
caller-serialized; the existing busy flag defends reentry, not cross-thread
data races. Serialize run/load/staging/result access/deinit for the whole
invocation. Native reentry returns BUSY before mutation/effects. Competing
threads must serialize externally or use an explicit firmware nonblocking
guard reporting busy, not race the flag. No hidden queue, cancellation,
silent event loss, replacing sleeping code or locks needed by the VM held
while waiting.

Failed replacement preserves image/state/staged input/results; successful
serialized replacement retains existing reset behavior. Bytes/bindings/config
stay live until safe release. Initial package admission rejection retains
initialized-empty behavior; invalid trusted config instead fails initialization
without creating an initialized empty VM. Execution fault publishes no results and rolls back neither earlier
native effects nor persistent writes. Later invocations have no stale budget.

Trusted firmware classifies the **actual** call site before consuming input
or executing natives, not from an entry profile or supplied BVM_CALL_THREAD.
Only ordinary sleep-eligible Zephyr thread sites qualify. ISR, timer/driver
callbacks, synchronous Zbus listeners, other callbacks even on threads,
unknown sites, scheduler-locked/non-sleepable sites and incompatible held locks
are refused as CONTEXT by the trusted boundary. A dedicated application
thread with approved priority/stack/locking policy is the first sample choice.
Workqueues are not implicitly safe: sleeping delays unrelated work.
Portable C cannot infer all of this; the adapter/application policy requires
audit. A thread classification is permission, not a completion-time proof.

Sleep eligibility must still hold **at each kernel call**, not merely at
invocation preflight. Trusted firmware review must establish that every
co-exposed binding preserves the caller's sleep eligibility on every normal
return: no leaked incompatible lock, changed interrupt/scheduler-lock state
or other non-sleepable condition. This applies to every possible native call
sequence, not just the sample. A native fault aborts execution before later
sleep. If this preservation argument cannot be established, the firmware
must not expose this contract. No generic per-native effects byte can prove
it, and a wrapper-only context probe cannot detect all application locks.

## 7. Exact advisory warning

After resolution/inlining and any dead-form elimination, warn once **per
emitted sleep NATIVE instruction**, by resolved catalog identity, not callee
spelling. Code: `W_ZEPHYR_MSLEEP`. Exact text:

> `zephyr.msleep` suspends the calling thread; the VM remains busy until the
> invocation returns. The caller must serialize VM use.

Locate it at the originating call expression's source span, including aliases.
For macro-created calls use expansion invocation location, with expansion-origin
note where available. Inlined copies each warn at their retained origin;
do not deduplicate emitted calls sharing a span. Order by emitted instruction
order. Imports, unused function definitions and forms removed before emission
do not warn; do not add optimization solely to suppress warnings.

Standalone/preload builds give identical bytes and equivalent diagnostic
code/text/location/count/order for the same source/trait/version, not generated
C locations. A legal v2 call emits output with success. No default warnings-as-
errors policy is added. Warnings grant no authority and suppress no errors.
A lowered call subsequently rejected by v1/profile checks may warn alongside
the error; failure before emission need not warn.

## 8. Resource implications

BVM allocates no per-call timer, queue, continuation, heap or thread. Same
records/code mean unchanged wire size but different v2 digest. Report N/L/B/R
alongside code/stack/data/bindings/fuel. Counting needs one bounded accumulator
and code scan, not variable per-instruction workspace.
Dedicated config contains three u32 fields plus actual C padding/alignment;
wrapper context can reference it instead of copying L. Report target sizes,
pointers and VM/config padding later, not a claimed 12-byte whole-feature RAM
cost. No mutable execution accounting state is added.

The calling thread's C stack, VM backing and image loan remain live while
asleep. Account separately for wrapper/kernel C stack, thread stack,
priority/workqueue effects, kernel timer/scheduler resources, flash and
verifier/config growth. Kernel timing mechanisms remain Zephyr-owned; no claim
of zero kernel resources follows. Fuel is an instruction bound, B a requested-
ms bound, neither a scheduler/wakeup/deadline/total-blocking bound. No live
Zephyr evidence or target measurements are claimed here.

## 9. Later acceptance vectors (specified, not executed here)

Use independent hand-built C verifier packages, not just compiler output.
Use native counters to prove rejection precedes effects at its responsible
boundary. Keep v1 fixtures, std behavior and existing native tests unchanged.

| Layer | Required checks |
|---|---|
| Compiler/config | Default exact v1 bytes with opt-in absent and present. Reject inconsistent/duplicate opt-ins, non-Boolean t/nil alternatives, Boolean/noninteger versions, wrong ID/collisions, L=0, L>INT32_MAX, B<L, B>UINT32_MAX and unsupported version. Missing source library import errors even with trait exposure; preserve legacy application-owned names/IDs/import synthesis without selection. V1 catalog sleep errors; legal v2 warns and emits. Aliases retain ID. Standalone/preload bytes and diagnostics match, including macro/inlined copies and unused/eliminated forms. Empty machine loads same bytes. |
| Trusted provisioning | Independently reject absent/wrong wrapper, NULL or wrong-machine `.user`, invalid limits, overlapping mutable storage/config and unsupported pinned timeout range/configuration before any package is parsed. Public init returns ARGUMENT without initializing, also with no preload; distinguish lower-level CONFIGURATION and rejected initial package admission leaving initialized-empty. |
| Independent verifier | Use the compatible echo fixture below to isolate version/digest checks; old typed fixture is only an old-verifier rejection probe. Test unsupported ISA/version, truncation, inserted flags/trailer, malformed types/effects/profile, wrong ID/signature/effect/interface/digest and ordering. General API/non-opted target VERSION. Matched other MAY_BLOCK PROFILE even unused; forged nonblocking INTERFACE. Preserve code/CFG/stack/fuel/capacity negatives. |
| Reservation | L=1000,B=3000: N=0,1,3 accept, N=4 PROFILE. L=1000,B=1000: two 1-ms instructions and exclusive branches reject. L=1,B=UINT32_MAX accepts every encodable N subject to other resources. L=INT32_MAX,B=UINT32_MAX: N=2 accepts R=4294967294; N=3 rejects without overflow. Resolve sorted import ordinals correctly; do not count all native calls or trust host N. |
| Host stub/frame | Forward d=0,1,L once exactly in ms; return zero/positive early-wake remainder. Negative and L+1 if representable fault before stub; test INT32_MIN/MAX with relevant L. Check prefix, helper failures, malformed result/frame and backend range handling. Repeated dynamic calls obey reservation without counters; faults/next invocation have no residual state. Two instances with different L/B do not interact. |
| Lifecycle/context | Stub attempts same-instance run/load/staging/deinit reentry: BUSY without mutation. Test external serialization without racing busy. Failed/successful replacement and sealed preload retain semantics. Trusted adapter rejects ISR/callback/scheduler-locked/held-lock/unknown sites before execution, preserving staged input on CONTEXT; supplied thread enum cannot bypass adapter. Separately demonstrate that an initially eligible site followed by a stub native leaking scheduler-lock/held-lock state disqualifies that firmware binding set at review/provisioning; preflight success must not certify that sequence. Do not actually call kernel sleep from the invalid state. |
| Zephyr sample | Later pin revision/Kconfig/toolchain; use audited dedicated thread, static storage and bounded input. Direct aliased sleep in typed u32-in/out body, zero/positive/max requests, reproducible early wake where supported, warning capture and standalone/preload parity. Check k_msleep routing, not busy wait; serialized reload after completion and refusal of forbidden sites. Record stack/flash/RAM and observed times separately: QEMU order/output is neither deadline proof nor hardware evidence. |

### Independent compatible echo vector

Construct a 66-byte package independently: interface 9200; one entry ID 1,
THREAD, signature u32 -> u32, stack/fuel 1, one-byte HALT code; no slots or
imports. Its v1 bytes are the following concatenation (digest on middle lines):

```text
42 56 4d 50 01 00 01 00 00 00 00 00 01 00 f0 23 00 00
a2 c6 9d e4 dc c5 b0 12 61 77 98 e7 de a5 f5 e5
cc 0f 1f 94 77 f5 a1 64 65 da 4b c7 7e c7 4b f8
01 00 00 00 01 00 01 00 01 00 00 01 01 02 02 00
```

Require v1 acceptance under matching fixed-machine authority. Change only
byte 4 to 02: old verifier VERSION, new opted-in verifier INTERFACE. Replace
the digest with the proposed v2 projection for ID `0x5A4D0001`, L=1000,
B=3000:
`61bb11cf90cc1ab8d81801d69d595bee8009857d2cd88805a875fc2d00686e37`.
The future opted-in verifier must then accept. Independently vary L and B
one at a time in authority without changing bytes: INTERFACE even though
there is no sleep import. Recompute each matching digest to restore acceptance.
These are independently calculated projection/test specifications, not
implemented v2 admission results.

## 10. Approval and implementation boundary

The version, identity, opt-in syntax, fingerprint and conservative reservation
are proposed together for review/approval, not enacted wire/admission changes.
Implement coherently later or return a contract change for review. No product
question here reopens optional direct msleep, user-controlled exposure, no
busy-wait, or the advisory nonfatal warning.

### #4A validation record

Executed from the repository root; generated build output was confined to
the turn's scratch directory:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest frontends.lizp.tests.test_package
cmake -S . -B "$DELTA_SCRATCH_DIR/build" -DCMAKE_BUILD_TYPE=Release
cmake --build "$DELTA_SCRATCH_DIR/build" --target bvm_package_test bvm_admission_adapter -j2
ctest --test-dir "$DELTA_SCRATCH_DIR/build" -R '^package$' --output-on-failure
git diff --check
```

Results: Python 6/6; configure/build passed with AppleClang 21; CTest package
1/1; whitespace passed. An initial direct executable run from the repository
root failed to locate its relative fixture; rerunning through the configured
CTest working directory passed. The following exact byte-discriminant probe
passed against both current implementations:

```sh
python3 -B - <<'PY'
from pathlib import Path
import subprocess, os
from tools.bvm_package import *
b = bytearray.fromhex(Path('tests/fixtures/package-v1-typed.hex').read_text())
b[4] = 2
out = subprocess.check_output(
    [os.environ['DELTA_SCRATCH_DIR'] + '/build/bvm_admission_adapter',
     'typed', b.hex()], text=True).strip()
assert out == '4'  # BVM_PACKAGE_VERSION in core/bvm_package.h
p = Provisioning(1, (EntryContract(1, Profile.THREAD, Signature(), 1),),
                 {}, frozenset(), 256, 0, 0, 0, 100)
try:
    analyze(bytes(b), p)
except AnalysisError as e:
    assert e.outcome == Outcome.VERSION
else:
    raise AssertionError('accepted')
print('C/Python byte-4 v2 rejection PASS')
PY
```

The first probe mistakenly compared C's enum integer to Python's different
enum integer; it failed its harness assertion, not admission. The corrected
probe above checks C's documented value and Python's named outcome separately.
No v2 success, wrapper/runtime/Zephyr sample, sanitizer, full regression,
hardware, latency or memory-measurement tests were run. Section 9 lists future
checks, not present evidence.

Local Markdown links and whitespace were checked with:

```sh
python3 -B - <<'PY'
import pathlib, re
p = pathlib.Path('spec/zephyr-effects-proposal.md')
t = p.read_text()
for link in re.findall(r'\]\(([^)]+)\)', t):
    assert (p.parent / link.split('#')[0]).exists(), link
assert all(line.rstrip() == line for line in t.splitlines())
assert t.endswith('\n')
print('links/whitespace PASS')
PY
```

The exact initial HEAD and 226-path manifest matched the assigned snapshot.
To distinguish this change from pre-existing integrated uncommitted work,
the current manifest with only this file's SHA256 replaced by the parent's
baseline `4542adda258851196b10e6476e62725ed4d4833d455c550217ed53c6d31c5390`
reproduced the original full-manifest SHA256
`ec8395190356ed9f49fa1f9a6ad4ed13e1a06a90bcf85fcb5ecad0ec2f1e4cd7`.
Thus only this scoped document changed relative to that snapshot; frozen v1
and all code remained byte-identical. No commits, pushes or landing occurred.

### Primary-review revision and retest

Addressed Astra's five findings: retained deferred decisions below; required
sleep-eligibility preservation across native sequences and full kernel-range
qualification; distinguished public invalid-config initialization from package
rejection; selected existing t/nil syntax and explicit imports with legacy
namespace preservation; replaced the future digest vector with a compatible
echo body. Also clarified the warning's full-invocation busy lifetime.

Reran the same Python 6/6, scratch Release configure/build, CTest package 1/1,
byte-4 C/Python rejection probe, links/whitespace and scoped-manifest checks.
All passed. Additionally ran this independent in-memory projection and v1
analysis (no generated package file or v2 execution):

```sh
python3 -B - <<'PY'
import hashlib, struct
from tools.bvm_package import *
projection = (bytes([0]) + struct.pack('<IH', 9200, 1)
              + struct.pack('<IBBB', 1, 0, 1, 1) + bytes([2, 2])
              + struct.pack('<H', 0))
h1 = hashlib.sha256(b'BVM-IFACE-v1\0' + projection).digest()
h2 = hashlib.sha256(b'BVM-IFACE-v2\0' + projection
                    + struct.pack('<III', 0x5A4D0001, 1000, 3000)).hexdigest()
assert h1.hex() == 'a2c69de4dcc5b012617798e7dea5f5e5cc0f1f9477f5a16465da4bc77ec74bf8'
assert h2 == '61bb11cf90cc1ab8d81801d69d595bee8009857d2cd88805a875fc2d00686e37'
b = (b'BVMP' + bytes([1, 0]) + struct.pack('<HHHHI', 1, 0, 0, 1, 9200)
     + h1 + struct.pack('<IHHHBBB', 1, 1, 1, 1, 0, 1, 1) + bytes([2, 2, 0]))
assert len(b) == 66
p = Provisioning(9200,
    (EntryContract(1, Profile.THREAD, Signature((Type.U32,), (Type.U32,)), 1),),
    {}, frozenset(), 256, 1, 0, 0, 100)
analyze(b, p)
print('echo projection and v1 analysis PASS')
PY
```

## Appendix A. Retained checkpoint-3 deferred decisions

This appendix preserves the earlier scheduler/output analysis and format
design for existing architecture links. It is **not part of #4A's msleep
contract**, does not approve any export, and does not reopen implementation
scope. No scheduler/backend was certified in checkpoint 3 or here.

### Conditional v1 candidates and evidence

| Operation | Previously proposed contract | Package-v1 restriction |
|---|---|---|
| `zephyr.yield` | No arguments/results; `k_yield()` yields the calling Zephyr thread, not only the VM. | Explicit scheduling is not a timer/resource wait, but do not expose without a bounded-completion justification for the actual thread/priority/workload configuration. It promises neither fairness nor latency. |
| `zephyr.printk` | Compile-time literal, `%d` for i32, `%u` for u32, `%%`, no implicit newline; no result. | Output path, including locks/full-buffer handling, must meet v1 nonblocking and bounded-completion rules. A fixed format proves neither. Explicit deterministic drop-on-full is only a candidate. |

Neither is assumed inline-safe. Do not mark an unqualified implementation
NONBLOCKING. Certify the pinned Zephyr version/configuration/backend/caller
or leave it unavailable. For yield, review priorities, preemption/cooperative
settings and runnable workloads; THREAD forbids implicit scheduling. For
printk, audit Kconfig, output redirection/logging, backend locks, interrupt
behavior, polling and full-buffer paths. Waiting for I/O or a contested lock
disqualifies v1. Changed backend/loss semantics require new identity.
Emulator output or call order is not bounded-completion evidence.

### Decision: format literals and standalone package parity

Recommend **trait-declared format literals** as the first `printk` surface.
The behavior still writes `(z.printk "Input: %u\n" n)`. The host compiler
checks the literal and types, then selects a trait-declared fixed-signature
native by the decoded literal. The declaration owns a stable native ID, the
format text, types, and effects; distinct formats are distinct identities,
and a changed format gets a new ID. Machine generation produces the C
wrapper from that declaration, even for a machine with no preload. A
standalone behavior and a preload select the same ID; the package contains
no format pointer, runtime string, or C variadic call. Missing formats,
unsupported directives, invalid escapes or embedded NULs, and mismatched
argument count/types fail at compile time.

This permits source literals without letting an arbitrary package add new
firmware wrappers. If behaviors must use formats that were not in their
trait, a future contract must carry and independently verify bounded format
data. Generating a wrapper only for the current preload would not preserve
standalone package parity and is not a supported alternative. The
format catalog does not exempt the actual output backend from effects review.

Each format declaration must include the decoded literal bytes, an explicitly
assigned nonzero native ID, the ordered scalar argument vector, zero results,
effects and a deterministic C wrapper binding. `%d` consumes exactly `i32`,
`%u` exactly `u32`, and `%%` no cell. Reject all flags, widths, precision,
length modifiers, positional arguments, `%s`, `%p`, `%n`, trailing `%`, and
nonliteral formats. Define a bounded catalog size, decoded byte length and
argument count before implementation. Use one specified source encoding
(recommend UTF-8) with byte-exact matching, not locale-dependent normalization.
Newlines are literal bytes; none is appended implicitly.

The wrapper contains a trusted C literal and a fixed typed local for each
argument; any call to Zephyr's variadic C API is generated for that one
signature, with checked target-C integer conversions/format compatibility.
There is no bytecode-supplied format pointer or arbitrary C varargs bridge.
The independent verifier checks only the resulting scalar native import,
not the source literal; firmware is responsible for keeping that ID's text,
signature, output/drop semantics and effects immutable. Changed text or
semantics requires a new ID even when argument types stay the same.

**Alternative: package-owned formats.** This would let independently compiled
behaviors introduce new text without a firmware catalog update, but v1 has
no string table or format-data record. It needs a new bounded wire contract,
independent format parsing/type validation, storage/lifetime and output-work
limits, and a dispatch design that is not arbitrary varargs. It is not
achieved by generating preload-only C wrappers or hashing a format into an
unregistered ID. Recommend trait-owned formats first; package-owned formats
require separate user approval and are not a prerequisite for this checkpoint.

### Retained future acceptance partitions

- Yield: test explicit call routing and document a bounded-completion argument
  for the pinned scheduler/workload. Missing/changed evidence leaves it
  unavailable; reject callbacks/ISR and make no fairness claim.
- Output: test each certified bounded backend, selected full-buffer loss
  behavior and maximum-format/argument output. I/O/lock waits, missing
  certification or unspecified loss policy block release.
- Literal formats: positive cases include i32/u32 extrema, `%%`, empty/mixed
  literals, escapes/newlines, aliases and qualified calls selecting identical
  IDs. Unknown/runtime literals, NUL, bad escapes/directives, trailing `%`,
  type/count mismatch and ID/name collisions fail compilation without output.
  Forged/unexposed/mismatched imports fail INTERFACE; missing grants through
  the general API independently fail CAPABILITY.
- Standalone parity: identical bytes/IDs for standalone/preload; generate an
  empty machine solely from its trait and load the same package with identical
  output/results. Preload-only formats cannot silently create authority.
  Changed text requires new ID; package format data is not a v1 extension.

Catalog bounds/encoding and qualifying target scheduler/backend configurations
remain separate future approvals. None is required to implement the proposed
bounded-msleep contract after its own approval.
