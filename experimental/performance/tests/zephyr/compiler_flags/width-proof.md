# Operand-width proof screen

This Phase 2 experiment compares checked operand reads with reuse of the
independent verifier's width proof. It uses ordinary ISA v0 packages, not
the scalar, fusion, or hybrid experiments.

`decode_all` in `core/bvm_package_flow.c` rejects unknown opcodes and every
instruction whose full width does not fit in its entry slice. `valid_edges`
then checks that each branch lands at a decoded instruction boundary and
that fallthrough does not run off the entry. The package invocation uses
the same slice and width definitions. The proof requires the admitted
bytes and view to remain live and immutable through execution; C callers
and native code must honor the package API's existing lifetime contract.

Only independently verified package invocation sets the internal proof
flag. Raw execution and build-checked trusted embedding still check
operand widths. The option does not change admission, branch checks, fuel,
stack/data bounds, arithmetic or native faults, or the package format.
The activation regression rejects a structurally intact package with a
truncated final `PUSH` and checks that the active program, bindings,
data, staged input, and pending result are preserved on rejection.

## Result: retain the width checks

The candidate added one Boolean to the internal execution descriptor,
set only in `invoke_entry` in `core/bvm_package.c`. The candidate's
`advance` accepted the descriptor instead of `code_size` and rejected
the width only when `!vm->reuse_verified_widths && width >
vm->code_size - *pc`; otherwise it advanced the PC by the same width.
No other check was changed. The candidate and its temporary build
option were removed after the screen.

On the nRF52833 DK, the two verified builds used GCC 14.3.0 at `-Os`
without LTO, with byte-identical packages and identical Zephyr `.config`
files. Each image ran three boots, with 36 total first-use and steady
passes matching the golden outputs. These are observed cycle ranges,
**not p99**.

| Workload | Mode | First-use cycles | Steady cycles | Observed stack, first / steady |
|---|---|---:|---:|---:|
| Controller | Checked | 340,440 | 213,839 | 660 / 384 B |
| Controller | Proof reuse | 338,323 | 215,375 | 660 / 384 B |
| Controller | Lua 5.5.0 | 214,495 | 143,576 | 816 / 644 B |
| Heavy | Checked | 8,197,494–8,197,542 | 7,797,547–7,797,625 | 660 / 424 B |
| Heavy | Proof reuse | 8,579,477–8,683,830 | 8,196,566–8,248,960 | 660 / 412 B |
| Heavy | Lua 5.5.0 | 3,076,789–3,076,809 | 2,999,249–2,999,267 | 800 / 644 B |

Proof reuse increased steady cycles by 0.72% on the controller and
5.12–5.79% on heavy. It cost 32 B of flash in both builds and changed
neither static RAM total. The new runtime flag still needs a test in
operand-bearing handlers, so the experiment did not remove a conditional
from the hot path. Do not infer that a separate specialized executor has
the same cost; this screen did not test one. No p99 confirmation is
warranted for this candidate.

The two screens took 15.82 and 16.98 seconds, respectively. Firmware,
SHA-256 manifests, and per-boot logs were collected under
`build/width-proof/` with the standard three-boot screen protocol.
