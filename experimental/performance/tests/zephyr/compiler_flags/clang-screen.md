# Second-toolchain screen: Zephyr SDK Clang

Compare C, ordinary independently verified BVM, and Lua on the same
`nrf52833dk/nrf52833` used for the GCC baselines. Use the same controller,
heavy, and synthetic sampling inputs and golden checks. All three timed
images in a workload use Zephyr SDK Clang 19.1.7 at `-Os` without LTO;
no private opcodes or Lizp optimization options are enabled. This is
a whole-toolchain comparison, not an isolated comparison of compilers:
the LLVM SDK selection also uses LLD and its compiler runtime.

## Reproduce

Use Zephyr 4.5.0 and SDK 1.0.1 with its `llvm` component, along with the
[pinned Lua module](../../../samples/zephyr/heavy/README.md#reproduce-on-nrf52833dknrf52833).
Use the original per-mode build commands, app configuration overlays,
and module lists for [controller](../../../samples/zephyr/controller/README.md),
[heavy](../../../samples/zephyr/heavy/README.md), and
[sampling](../../benchmarks/sampling/README.md), adding these CMake options
to **every timed image**:

```sh
-DZEPHYR_TOOLCHAIN_VARIANT=zephyr -DTOOLCHAIN_VARIANT_COMPILER=llvm \
-DCMAKE_EXPORT_COMPILE_COMMANDS=ON
```

Keep the GCC builds in separate directories. Check the actual compiler,
target, optimization level and absence of LTO in `compile_commands.json`
and the final link command. Before flashing, compare each workload's
BVM packages and generated Lua bytecode headers with the GCC builds.
For controller and heavy, retain the ordinary trusted build as the
collector's package-identity control. It is not timed or used as a Clang
data point. Sampling uses the same standalone verified path as before.

From the repository root, run one screen per workload with the existing
collector. For example, with `workspace`, `port`, and `dev_id` set:

```sh
python3 -B tests/zephyr/controller/timing.py \
  build/clang-screen/controller build/clang-screen/controller-capture \
  --workspace "$workspace" --port "$port" --dev-id "$dev_id" \
  --workload controller --with-lua --screen --variants c verified lua
```

The screens use three boots and two checked passes per image. They show
observed ranges, not p99. Repeating the benchmark with another toolchain
on the same board is not a second hardware target or a replacement for
physical holdout traces.

## Measured results

All 54 passes across 27 boots matched the golden traces, including the
sampling error, recovery and native-call counts. All BVM packages and
Lua bytecode headers matched the GCC builds byte for byte. The table
reports Clang medians from three boots, not p99, on the 64 MHz DWT.
Flash and RAM are whole-image link results and stack figures are
observed watermarks.

| Workload | Mode | First-use cycles | Steady cycles | Flash | Static RAM | Stack, first / steady |
|---|---|---:|---:|---:|---:|---:|
| Controller | C | 5,810 | 5,810 | 26,976 B | 7,104 B | 200 / 200 B |
| Controller | Verified BVM | 313,599 | 193,470 | 36,304 B | 8,640 B | 724 / 400 B |
| Controller | Lua | 222,536 | 146,438 | 83,636 B | 15,456 B | 848 / 628 B |
| Heavy | C | 76,907 | 76,899 | 27,408 B | 7,040 B | 200 / 200 B |
| Heavy | Verified BVM | 8,603,659 | 8,159,686 | 37,936 B | 16,960 B | 732 / 472 B |
| Heavy | Lua | 3,051,045 | 2,958,130 | 83,488 B | 17,440 B | 824 / 664 B |
| Sampling | C | 801 | 801 | 27,112 B | 7,232 B | 200 / 200 B |
| Sampling | Verified BVM | 62,171 | 8,787 | 35,404 B | 7,744 B | 780 / 512 B |
| Sampling | Lua | 80,033 | 7,800 | 83,236 B | 17,632 B | 824 / 636 B |

Compared with medians from the earlier ordinary GCC `-Os` builds
without LTO, Clang reduced verified steady cycles by 10.1% on
controller and 6.6% on sampling, but increased them by 4.8% on heavy.
Within each toolchain, the ratio of BVM to Lua steady cycles was:

| Workload | GCC 14.3.0 | Clang 19.1.7 |
|---|---:|---:|
| Controller | 1.50× | 1.32× |
| Heavy | 2.60× | 2.76× |
| Sampling | 1.15× | 1.13× |

Lua stayed faster in steady state on all three workloads. Clang
does not replace GCC as a default: its verified builds used more
flash and its latency advantage did not generalize across workloads.
No runtime, compiler, or board configuration defaults changed.
Raw captures and firmware hashes are in `build/clang-screen/`.
