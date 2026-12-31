# Cost of granting scalar operations to a replaceable machine

Granting the 13-operation float trial costs 2,632 bytes on Cortex-M3 and
1,048 on Cortex-M4F **before any float behavior is installed**. Keep it
opt-in. A smaller grant for unsigned ADC conversion, multiply and add saves
1,528 and 824 bytes respectively. Support selecting a subset at provisioning
when flash matters; do not infer grants from the initial behavior.

## Reproduce from the repository root

```sh
python3 -B experimental/scalars/run.py
python3 -B experimental/scalars/run.py --sdk ~/.local/zephyr-sdk-1.0.1
```

The first runs the combined and finite-checked suites with host `cc`, ASan,
UBSan and float-cast-overflow checks. The second uses Zephyr SDK 1.0.1 Arm
GCC 14.3.0, C11 `-Os`, section GC, picolibc semihosting and bare-metal SDK
QEMU (`mps2-an385` soft ABI and `mps2-an386` hard ABI, FPv4-SP-D16).
The M4F baseline already enables the FPU. These are not Zephyr OS images.
Inspect `build/scalars/{m3,m4f}/PROFILE/` for generated traits, Lizp,
`report.txt`, `grant.asm`, GCC `.su` files, `sections.txt` and both ELFs.

## Grant images

Every `grant` runs just `(+ (* input 10) 3)` with the same storage limits.
Only the sorted authority and the code it retains vary within each target.
Baseline includes all 20 stock `std` operations and two fixture bridges
between signed and unsigned cells. Flash counts `.init + .text + .rodata +
.data` including the harness. Deltas include the authority array (24 bytes
per operation on Arm), signature bytes, alignment and any newly linked helpers.

| Profile | Extra grants | Authority bytes total | M3 flash (delta) | M4F flash (delta) |
|---|---:|---:|---:|---:|
| base | 0 | 528 | 17,888 | 17,952 |
| narrow | 6 | 672 | 18,280 (+392) | 18,344 (+392) |
| bit | 6 | 672 | 18,288 (+400) | 18,352 (+400) |
| scale | 3 | 600 | 18,992 (+1,104) | 18,176 (+224) |
| float | 13 | 840 | 20,520 (+2,632) | 19,000 (+1,048) |
| checked | 13 | 840 | 20,568 (+2,680) | 19,016 (+1,064) |
| combined | 25 | 1,128 | 21,288 (+3,400) | 19,784 (+1,832) |

Static RAM (`.data + .bss`) was 1,744 bytes throughout, excluding the
linker's 4,096-byte stack reservation. All builds provision four stack and
four data cells, two banks of four binding pointers, 256 bytes of verifier
scratch, a 512-byte package limit and 32 fuel. No binding RAM is allocated
per unused grant. GCC reports 16-byte local frames for the four arithmetic
wrappers on both targets; float-to-integer wrappers use 24 bytes on M3 and
16 on M4F. These are not call-chain or high-water measurements.

M3 links `__aeabi_fadd`, `__aeabi_fsub`, `__aeabi_fmul`, `__aeabi_fdiv`,
comparison and conversion helpers. M4F emits `vadd.f32`, `vsub.f32`,
`vmul.f32`, `vdiv.f32` and `vcvt` instructions. Check incremental costs
again if firmware already uses software float. QEMU validates execution,
not target latency. Interrupt/thread FP preservation, physical board timing
and float formatting are not measured.

## Replacement images and limits of the result

Separate `test` ELFs load the integer package first, then replacements on
the same VM. Both targets passed all seven profiles, including 37 combined
cases and 21 finite-checked cases. Repeating admission without experimental
bindings rejected every replacement (`BVM_PACKAGE_INTERFACE`) and left the
integer program runnable. Test images are excluded from the size comparison.

| Example | Package / code bytes | Fuel | Stack cells | Bindings | Scratch bytes |
|---|---:|---:|---:|---:|---:|
| Integer multiply/add | 115 / 25 | 7 | 2 | 2 | 94 |
| Checked byte store after increment | 108 / 19 | 6 | 2 | 2 | 76 |
| Mask, shift and OR | 134 / 34 | 9 | 3 | 3 | 134 |
| ADC `float(input) * 0.000805664f` | 108 / 19 | 6 | 2 | 2 | 76 |
| Calibration `input * 1.25f + 0.5f` | 115 / 25 | 7 | 2 | 2 | 94 |

All use one data cell. Equal fuel is not equal execution time.

- `narrow` samples signed and unsigned byte wrapping and saturation,
  unsigned checked conversion and a checked `uint8_t` field store. Failed
  stores leave the field unchanged. Saturation cannot undo prior overflow.
  This is not an exhaustive width or signedness matrix.
- `bit` implements AND, OR, XOR, complement and two shifts. Trial rule:
  discard high bits on left shift, sign-fill signed right shifts, zero-fill
  unsigned ones and fault outside −31 through 31, including `INT32_MIN`.
- `float` includes four arithmetic operations, equality and less-than,
  four integer conversions and three classification predicates. The tested
  environments support non-trapping IEEE division. NaN and infinity remain
  inspectable; conversion guards reject invalid inputs before C casts.
  `checked` is a comparison only: rejecting non-finite arithmetic results
  added 48/16 bytes. `combined` uses ordinary C float semantics.

This probes the [scalar design](../native_banks/PLAN.md#scalar-contracts)
without changing production Lizp, the verifier or the eight instructions.
`run.py` emits already-lowered native calls and binary32 literal bits. The
stock package verifier sees `u32` carriers, **not** a distinct `f32` type:
it checks declared wire signatures but cannot prevent integer/float mixing.
These fixtures do not establish production type safety, decimal parsing,
or the final cost of typed package admission.
