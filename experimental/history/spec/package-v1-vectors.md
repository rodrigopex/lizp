# BVM package v1 — hand-authored conformance vectors

These are byte vectors and expected outcomes for the
[frozen package v1 contract](../../../spec/package-v1.md), not executable tests or generated output.
The `.hex` files contain literal bytes in hexadecimal, separated by whitespace
only. File offsets below refer to decoded package bytes (zero-based decimal),
not positions in the text files. The provisioning described here is trusted
fixture data, not a proposed manifest source format.

## Valid: counter with two entries

[`package-v1-counter.hex`](../../../spec/package-v1-counter.hex) is 129 bytes:

| Package offsets `[start,end)` | Contents |
|---|---|
| `[0,50)` | Header: package v1, ISA v0, 2 entries, 1 slot, 1 import, 35 code bytes, interface `0x1001` |
| `[50,64)` | Entry `0`: `INLINE`, `() -> (u32)`, 19 bytes, peak 2 cells, 6 fuel |
| `[64,79)` | Entry `7`: `THREAD`, `(bool) -> (u32)`, 16 bytes, peak 1 cell, 4 fuel |
| `[79,84)` | Slot ordinal `0`: `u32`, initially `41` |
| `[84,94)` | Import ordinal `0`: native ID `300`, `INLINE_SAFE`, `(u32,u32) -> (u32)` |
| `[94,113)` | Entry `0` code |
| `[113,129)` | Entry `7` code |

Provision interface `0x1001` with exactly these entry signatures/profiles and
the indicated fuel ceilings. Registry native `300` is a nonblocking,
inline-certified checked addition wrapper matching the import, with a grant
for this instance. It faults on unsigned overflow. Provision exactly 129
package bytes, 2 operand cells, 1 data cell, 1 resolved reference slot and 76
verifier scratch bytes. For entry `0`, `(L,I,S)=(19,6,2)` yields `W=76`; for
entry `7`, `(16,5,1)` yields `W=58`. The operand stack (8 bytes), state (4
bytes) and scratch (76 bytes) do not include VM metadata, binding slot size or
native C stack.

The byte offsets within each slice and the v0 instructions are:

| Entry `0` PC | Instruction | Entry `7` PC | Instruction |
|---:|---|---:|---|
| 0 | `LOAD 0` | 0 | `JZ 9` (slice offset) |
| 3 | `PUSH u32 1` | 3 | `LOAD 0` |
| 9 | `NATIVE 0` (ordinal for ID `300`) | 6 | `JMP 15` (slice offset) |
| 12 | `STORE 0` | 9 | `PUSH u32 0` |
| 15 | `LOAD 0` | 15 | `HALT` |
| 18 | `HALT` | | |

Expect `ACCEPT`. A default invocation in the allowed inline context returns
`(u32 42)` and stores `42`; the last instruction consumes the last fuel unit.
Entry `7` then returns `(u32 42)` for `true` (four instructions) and `(u32 0)`
for `false` (three instructions), without changing the slot. Both paths have
the same shape at `HALT`. Constructing the instance alone leaves the slot
at `41` and runs neither entry.

The canonical fingerprint preimage, by field group, is 49 bytes:

```text
42 56 4d 2d 49 46 41 43 45 2d 76 31 00
00 01 10 00 00 02 00
00 00 00 00 01 00 01 02
07 00 00 00 00 01 01 00 02
01 00
2c 01 00 00 02 02 01 02 02 02
```

Its SHA-256 is `09dd59b57aaf0ab4c2e49036c6b99b7fffb526489b6390d88967f9720dc2db22`.

## Valid: named-only, zero operand and data capacity

[`package-v1-named-only.hex`](../../../spec/package-v1-named-only.hex) is 64 bytes. Its
header `[0,50)` names interface `0x1002`, 1 entry, 0 slots, 0 imports and 1
code byte. Entry record `[50,63)` is ID `42`, `THREAD`, `() -> ()`,
`code_len=1`, `stack_cells=0`, `fuel=1`. Byte `63` is `HALT`. Provision just
that entry with a fuel ceiling of 1, no registry or grants, and exactly 64
package bytes, 0 operand/data cells, 0 resolved reference slots, and 6
verifier scratch bytes (`L=I=1`, `S=0`). Supply null pointers for the zero-count
operand, data and resolved reference buffers. Expect `ACCEPT` and explicit
invocation of `42` from `THREAD` with null arguments and count zero to succeed
with no results. An omitted selector (or explicit ID `0`) returns `NO_ENTRY`,
not success or the first named entry. With the same provisioned capacities
but an empty input span `(null, 0)`, admission is `FORMAT`, not a provisioning
error.

The canonical fingerprint preimage is 29 bytes:

```text
42 56 4d 2d 49 46 41 43 45 2d 76 31 00
00 02 10 00 00 01 00
2a 00 00 00 00 00 00
00 00
```

Its SHA-256 is `06adf16ac6f3cd5fec8f1b9f8ee72074d95a2da48c3170f229c8afa0ca7a5811`.

## Admission rejections

Each row starts with the unmodified counter bytes and exact provisioning above,
unless stated otherwise. Changes are independent, not cumulative. Byte
replacements are hexadecimal; capacity changes are decimal. Every rejection
means no executable view and no invocation.

| Variation | Outcome | Rule |
|---|---|---|
| Append one `00`, keeping the 129-byte limit | `PACKAGE_CAPACITY` | Byte capacity is checked before framing. |
| Append one `00`, raising the limit to 130 | `FORMAT` | Fixed records no longer consume the entire metadata extent. |
| Remove the last byte | `FORMAT` | The declared code length leaves too little metadata for the records. |
| Set byte 4 to `02` (or, independently, byte 5 to `01`) | `VERSION` | Only package v1 and ISA v0 are defined. |
| Set byte 64 to `00` | `FORMAT` | Entry ID duplicates the default. |
| Set byte 79 to `00` | `FORMAT` | The slot is now `bool` with noncanonical initial bits `41`. |
| Set byte 88 to `03` (or, independently, `04`), leaving the digest intact | `FORMAT` | Neither effect byte is defined; effect framing precedes digest checking. |
| Set byte 18 to `08` | `INTERFACE` | Canonical descriptor hash does not match. |
| Leave bytes intact, but change the firmware signature of native `300` to `(i32,u32) -> (u32)` | `INTERFACE` | A matching arity is not a matching signature. |
| Remove the grant for native `300` only | `CAPABILITY` | Matching metadata cannot grant a binding. |
| Provision 0 data cells | `DATA_CAPACITY` | The slot needs one cell. |
| Provision 0 resolved reference slots | `BINDING_CAPACITY` | The one import needs a slot. |
| Provision 1 operand cell | `STACK_CAPACITY` | Entry `0` needs two. |
| Set the firmware entry `0` fuel ceiling to 5 | `FUEL_CAPACITY` | Entry `0` needs six. |
| Provision 75 verifier scratch bytes | `VERIFY_SCRATCH` | The supplied workspace is one byte below the portable quota. |
| Set byte 95 to `01` | `CODE` | `LOAD` refers to nonexistent slot ordinal `1`. |
| Set byte 104 to `01` | `CODE` | `NATIVE` refers to nonexistent import ordinal `1`. |
| Set byte 114 to `0a` | `CONTROL_FLOW` | Entry `7`'s false branch targets an operand byte, even if a caller would only supply `true`. |
| Set byte 114 to `00` | `CONTROL_FLOW` | Entry `7` branches backward to its first instruction. |
| Set byte 128 to `04` | `CONTROL_FLOW` | `DROP` cannot fall through beyond the slice. |
| Set byte 94 to `03` | `STACK_SHAPE` | `STORE 0` underflows the initial empty stack of entry `0`. |
| Replace `[94,97)` with `05 03 00` | `STACK_SHAPE` | `JMP 3` preserves the empty stack in place of the first `LOAD 0`; `NATIVE 0` has only one of its two arguments. |
| Set byte 98 to `01` | `STACK_SHAPE` | The native input suffix is now `(u32,i32)` instead of `(u32,u32)`, although it still has two cells and the value `1` fits either type. |
| Set byte 56 to `01` | `STACK_CLAIM` | The stack claim omits the peak of two cells. |
| Set byte 56 to `03` and provision 3 operand cells and 83 scratch bytes | `STACK_CLAIM` | The claim overstates the actual peak even though it fits storage. |
| Set byte 58 to `05` | `FUEL_CLAIM` | The independently computed path includes `HALT` and costs six. |
| Set byte 88 and firmware native `300` effects to `00`; use the matching digest below | `PROFILE` | The matching native is nonblocking but not approved for inline use. |
| Set byte 88 and firmware native `300` effects to `01`; use the matching digest below | `PROFILE` | `MAY_BLOCK` frames and binds normally but is disallowed by v1. |
| Apply the `00` effects/digest variation and set byte 114 to `0a` | `CONTROL_FLOW` | The later entry's invalid target wins over the earlier entry's disallowed effect. |

For the matching `00` and `01` variations, the only fingerprint preimage
change is the effect byte at offset 43. Replace `[18,50)` with the raw bytes
of the corresponding digest:

| Effects | SHA-256 |
|---|---|
| `00` | `c6b40c07e6c7684ede82c871c3ea3d7dd8363fa41d112be801a4143c9c59066c` |
| `01` | `23bee9f2bc63f40e70f1ca2455e3e9881363378d644d373ce66d0501f8376bb4` |

### Isolated structural and type-flow cases

- **Unreachable instruction:** In the named-only example, set bytes 12 and
  54 to `02` and append `00`. Provision 65 package bytes and 12 scratch
  bytes (`L=I=2`, `S=0`). The second `HALT` is structurally unreachable:
  `CONTROL_FLOW`.
- **Incompatible join without a bad `HALT` shape:** In the counter example,
  set byte 12 to `27` (39 total code bytes), byte 68 to `14` (20 bytes for
  entry `7`) and byte 72 to `06` (six fuel for entry `7`). Replace byte
  128 with the five bytes `04 02 00 00 00` (`DROP; LOAD 0; HALT`).
  Provision 133 package bytes and six fuel for entry `7`; the 76-byte
  scratch quota still fits (`L=20, I=7, S=1`). This control variant is
  `ACCEPT`. Then also set byte 123 to `01`; now the two incoming shapes
  at `DROP` differ (`u32` versus `i32`), but either path considered alone
  would drop its cell and leave the required `u32` from `LOAD 0`.
  Expect `STACK_SHAPE` specifically at the join.
- **Bad `HALT` shape without a join:** In the named-only example, set bytes
  12 and 54 to `07`, byte 56 to `01`, byte 58 to `02`, and replace byte 63
  with `01 02 00 00 00 00 00` (`PUSH u32 0; HALT`). Provision 70 package
  bytes, one stack cell, two fuel and 25 scratch bytes (`L=7, I=2, S=1`).
  The entry declares no results and now halts with one `u32`: `STACK_SHAPE`.

Keep separate join and `HALT` cases. A test that fails both
cannot detect a missing join check if the verifier still checks `HALT`.
None of these edits changes the fingerprint.

For an arithmetic boundary (not an additional wire package), `L=65535`,
`I=65535`, `S=65534` gives `W=4,295,229,434` bytes. With a 32-bit scratch
capacity, even `UINT32_MAX` is too small: `VERIFY_SCRATCH` if those values
reach the quota check. This example only exercises quota arithmetic; it does
not assert a valid stack flow for those values.

## Invocation rejections and fault behavior

With an accepted counter instance, ID `99` returns `NO_ENTRY`, not default.
With other inputs valid, entry `0` from `THREAD` (or `OTHER`) and entry `7`
from `INLINE` (or `OTHER`) each returns `CONTEXT`. From `THREAD`, entry `7`
with zero arguments, a null argument pointer with count one, or a `bool`
cell of `2` returns `ARGUMENT`. None executes bytecode.

For a wrapper-fault example, first replace `[80,84)` with `ff ff ff ff` in
a copy of the counter, then verify the copy and construct a new instance.
The fingerprint is unchanged and admission is `ACCEPT`. Invocation of entry
`0` in its approved context gets `NATIVE_FAULT` from checked addition. No
result is published, the instance is idle again, and state remains
`UINT32_MAX` because the fault happened before `STORE`. A subsequent `THREAD`
invocation of entry `7` with `true` can read that value. No verified bytes
are edited.

## Reproducing the fixture checks

From the repository root, this checks the full fixture bytes against the
stated fields, checks the fingerprint preimages and digests, and cross-checks
the raw instruction slices with the existing v0 assembler. It is not a
package parser or verifier, and does not run the rejection cases.

```sh
python3 -B - <<'PY'
from hashlib import sha256
from pathlib import Path
from struct import pack
from tools.bvm_asm import assemble

domain = b'BVM-IFACE-v1\0'
counter_raw = (
    'LOAD 0\nPUSH u32 1\nNATIVE 0\nSTORE 0\nLOAD 0\nHALT',
    'JZ false\nLOAD 0\nJMP end\nfalse:\nPUSH u32 0\nend:\nHALT',
)
counter_code = tuple(map(assemble, counter_raw))
native = pack('<IBBBBBB', 300, 2, 2, 1, 2, 2, 2)
counter_entries = (
    pack('<IHHHBBBB', 0, 19, 2, 6, 1, 0, 1, 2)
    + pack('<IHHHBBBBB', 7, 16, 1, 4, 0, 1, 1, 0, 2)
)
counter_interface = (
    domain + pack('<BIH', 0, 0x1001, 2)
    + pack('<IBBBB', 0, 1, 0, 1, 2)
    + pack('<IBBBBB', 7, 0, 1, 1, 0, 2)
    + pack('<H', 1) + native
)
named_interface = (
    domain + pack('<BIH', 0, 0x1002, 1)
    + pack('<IBBBH', 42, 0, 0, 0, 0)
)
assert tuple(map(len, counter_code)) == (19, 16)
assert (len(counter_interface), len(named_interface)) == (49, 29)
assert [2*l + i*(4+s) + s for l, i, s in
        ((19, 6, 2), (16, 5, 1), (1, 1, 0), (2, 2, 0), (20, 7, 1),
         (7, 2, 1), (256, 100, 8), (1024, 400, 32), (65535, 65535, 65534))] == [
            76, 58, 6, 12, 76, 25, 1720, 16480, 4295229434]
assert counter_interface[43] == 2
for effect, fingerprint in (
    (0, 'c6b40c07e6c7684ede82c871c3ea3d7dd8363fa41d112be801a4143c9c59066c'),
    (1, '23bee9f2bc63f40e70f1ca2455e3e9881363378d644d373ce66d0501f8376bb4'),
):
    preimage = counter_interface[:43] + bytes([effect]) + counter_interface[44:]
    assert sha256(preimage).hexdigest() == fingerprint

assert bytes.fromhex('05 03 00') + counter_code[0][3:] == assemble(
    'JMP next\nnext:\nPUSH u32 1\nNATIVE 0\nSTORE 0\nLOAD 0\nHALT')
assert counter_code[0][4] == 2 and counter_code[1][10] == 2
assert assemble('HALT\nHALT') == bytes.fromhex('00 00')
join_code = counter_code[1][:-1] + bytes.fromhex('04 02 00 00 00')
assert len(join_code) == 20 and join_code == assemble(
    'JZ false\nLOAD 0\nJMP end\nfalse:\nPUSH u32 0\nend:\nDROP\nLOAD 0\nHALT')
assert assemble('PUSH u32 0\nHALT') == bytes.fromhex('01 02 00 00 00 00 00')

for name, size, header, preimage, fingerprint, records, code in (
    ('counter', 129, (2, 1, 1, 35, 0x1001), counter_interface,
     '09dd59b57aaf0ab4c2e49036c6b99b7fffb526489b6390d88967f9720dc2db22',
     counter_entries + pack('<BI', 2, 41) + native, b''.join(counter_code)),
    ('named-only', 64, (1, 0, 0, 1, 0x1002), named_interface,
     '06adf16ac6f3cd5fec8f1b9f8ee72074d95a2da48c3170f229c8afa0ca7a5811',
     pack('<IHHHBBB', 42, 1, 0, 1, 0, 0, 0), assemble('HALT')),
):
    wire = bytes.fromhex(Path(f'spec/package-v1-{name}.hex').read_text('ascii'))
    digest = sha256(preimage).digest()
    assert len(wire) == size and digest.hex() == fingerprint
    assert wire == pack('<4sBBHHHHI', b'BVMP', 1, 0, *header) + digest + records + code
    print(f'{name}: {len(wire)} bytes; interface SHA-256 {digest.hex()}')
print('effect variant digests, v0 code slices, mutation bytes and scratch quotas matched')
PY
```

The 129-byte counter and 64-byte named-only fixtures also exercise the
[C verifier](../../../tests/test_bvm_package.c) and
[Python analyzer](../../../tests/test_package_analysis.py) in the host suite.
