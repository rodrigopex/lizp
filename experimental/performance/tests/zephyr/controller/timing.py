#!/usr/bin/env python3
"""Flash prebuilt benchmark variants and collect checked full-pass DWT samples."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import time

from compare import build_tool, check_packages, check_stacks, check_symbols, check_trace


VARIANTS = ("c", "trusted", "verified")
PASSES = ("first", "steady")
FREQUENCY = 64_000_000
CYCLES = re.compile(r"CYCLES (first|steady) ([1-9]\d*)")
JOB = re.compile(r"JOB (first|steady) (\d+) (\d+) (\d+) (\d+)")
HEAVY_RESULTS = (838332356, 4212457, 838372558, 4212659, 838412760,
                 4212861, 838452962, 4213063, 838493164, 4213265)
# Device call arguments/results and the snapshot after each sampling-policy entry.
# -34 is Picolibc's -ERANGE on the pinned board build.
SAMPLING_TRACE = (
    ("CALL", 0, 11, 1000, 0), ("CALL", 0, 12, 101, -34),
    ("STEP", 0, -34, 1000, 0, 0, 0),
    ("CALL", 1, 11, 1000, 0), ("CALL", 1, 12, 35, 0), ("CALL", 1, 13, 0, 0),
    ("STEP", 1, 0, 1000, 35, 1, 1),
    ("CALL", 2, 11, 10000, 0), ("STEP", 2, 0, 10000, 35, 1, 1),
    ("CALL", 3, 11, 1000, 0), ("STEP", 3, 0, 1000, 35, 1, 1),
)


def check_sampling(lines: list[str], source: str) -> dict[str, tuple[int, int]]:
    traces = {label: [] for label in PASSES}
    counts = {}
    for line in lines:
        fields = line.split()
        if not fields or fields[0] not in ("CALL", "STEP", "NATIVES"):
            continue
        kind, label, *values = fields
        if label not in PASSES:
            raise ValueError(f"{source}: invalid sampling pass {label}")
        row = tuple(map(int, values))
        if label in counts:
            raise ValueError(f"{source}: sampling trace after final count: {line}")
        if kind == "NATIVES":
            if row not in ((7, 0), (7, 4)):
                raise ValueError(f"{source}: invalid sampling native count: {line}")
            counts[label] = row
        else:
            traces[label].append((kind, *row))
    for label, trace in traces.items():
        if tuple(trace) != SAMPLING_TRACE or label not in counts:
            raise ValueError(f"{source}: {label} sampling trace or count mismatch")
    return counts


def check_jobs(lines: list[str], source: str) -> dict[str, tuple[int, int]]:
    jobs = {label: [] for label in PASSES}
    for line in lines:
        if line.startswith("JOB "):
            match = JOB.fullmatch(line)
            if match is None:
                raise ValueError(f"{source}: malformed job: {line}")
            label, *fields = match.groups()
            jobs[label].append(tuple(map(int, fields)))
    expected = [(job, 25 * (job + 1), result, 3875)
                for job, result in enumerate(HEAVY_RESULTS)]
    for label, observed in jobs.items():
        if observed != expected:
            raise ValueError(f"{source}: {label} heavy job results or completion ticks differ")
    return check_stacks(lines, source)


def check_capture(lines: list[str], source: str, workload: str = "controller") -> dict:
    done = f"{workload.upper()} DONE"
    failed = f"{workload.upper()} FAILED"
    if (lines.count(done) != 1 or lines[-1] != done
            or any(failed in line or "ZEPHYR FATAL" in line
                   for line in lines)):
        raise ValueError(f"{source}: incomplete or failed run")
    if [line for line in lines if line.startswith("DWT HZ ")] != [f"DWT HZ {FREQUENCY}"]:
        raise ValueError(f"{source}: missing, duplicate or incorrect DWT frequency")
    cycles = {}
    for line in lines:
        if not line.startswith("CYCLES "):
            continue
        match = CYCLES.fullmatch(line)
        if match is None:
            raise ValueError(f"{source}: malformed timing: {line}")
        label, count = match.groups()
        if label in cycles or int(count) >= 2**32:
            raise ValueError(f"{source}: invalid or repeated timing: {line}")
        cycles[label] = int(count)
    if tuple(cycles) != PASSES:
        raise ValueError(f"{source}: missing or out-of-order pass timings")

    if workload == "debounce":
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmarks/debounce"))
        try:
            from check import TRACES, oracle
        finally:
            sys.path.pop(0)
        expected = [f"DEBOUNCE {label} {i} {oracle(trace).strip()}"
                    for label in PASSES for i, trace in enumerate(TRACES.values())]
        if [line for line in lines if line.startswith("DEBOUNCE ") and line != done] != expected:
            raise ValueError(f"{source}: debounce outputs do not match the golden traces")
        stacks = check_stacks(lines, source)
    elif workload == "sampling":
        natives = check_sampling(lines, source)
        stacks = check_stacks(lines, source)
    else:
        stacks = check_jobs(lines, source) if workload == "heavy" else check_trace(lines, source)
    samples = {label: {"cycles": cycles[label], "stack_used": stacks[label][0],
                       "stack_capacity": stacks[label][1]} for label in PASSES}
    if workload == "sampling":
        for label in PASSES:
            samples[label]["device_calls"], samples[label]["scalar_native_calls"] = natives[label]
    return samples


def capture(port, command: list[str], workspace: Path, destination: Path, workload: str) -> dict:
    port.reset_input_buffer()
    with destination.with_suffix(".command.log").open("w", encoding="utf-8") as log:
        log.write(f"{command!r}\n")
        log.flush()
        subprocess.run(command, cwd=workspace, stdout=log, stderr=subprocess.STDOUT,
                       timeout=60, check=True)

    deadline = time.monotonic() + 10
    console = bytearray()
    markers = (f"{workload.upper()} DONE".encode(), f"{workload.upper()} FAILED".encode(),
               b"ZEPHYR FATAL")
    while time.monotonic() < deadline:
        console.extend(port.read(512))
        if any(marker in console for marker in markers) and console.endswith(b"\n"):
            break
    destination.write_bytes(console)
    return check_capture(console.decode(errors="replace").splitlines(), str(destination), workload)


def summarize(samples: list[dict], *, screen: bool = False) -> dict:
    result = {}
    for variant in dict.fromkeys(sample["variant"] for sample in samples):
        boots = [sample for sample in samples if sample["variant"] == variant]
        result[variant] = {}
        for label in PASSES:
            cycles = sorted(boot[label]["cycles"] for boot in boots)
            result[variant][label] = {
                "boots": len(cycles), "minimum": cycles[0],
                # Nearest rank: the 99th ordered sample when n == 100.
                "p99": (cycles[((len(cycles) * 99 + 99) // 100) - 1]
                        if not screen and len(cycles) >= 100 else None),
                "maximum": cycles[-1],
                "stack_used_max": max(boot[label]["stack_used"] for boot in boots),
            }
    return result


def select_variants(available, requested, *, screen: bool = False) -> tuple[str, ...]:
    if requested is None:
        if screen:
            raise ValueError("--screen requires --variants to name the reference, candidate and Lua")
        return tuple(available)
    selected = tuple(requested)
    if len(set(selected)) != len(selected):
        raise ValueError("--variants cannot repeat a variant")
    unknown = set(selected) - set(available)
    if unknown:
        raise ValueError(f"unknown variant(s): {', '.join(sorted(unknown))}; "
                         f"available: {', '.join(available)}")
    if screen:
        lua_count = sum(name == "lua" or name.startswith("lua-") for name in selected)
        if not lua_count or len(selected) - lua_count < 2:
            raise ValueError("--screen requires a reference and candidate plus at least one Lua variant")
    return selected


def positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return value


def compiler_options(build: Path) -> dict[str, bool]:
    enabled = set((build / "zephyr/.config").read_text(encoding="utf-8").splitlines())
    return {name: f"CONFIG_{name}=y" in enabled for name in (
        "SIZE_OPTIMIZATIONS", "SPEED_OPTIMIZATIONS", "LTO",
        "ISR_TABLES_LOCAL_DECLARATION",
    )}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_root", type=Path, help="contains the workload's firmware build directories")
    parser.add_argument("output", type=Path, help="new directory for logs and results")
    parser.add_argument("--workspace", type=Path, required=True, help="Zephyr west workspace")
    parser.add_argument("--port", required=True)
    parser.add_argument("--dev-id", required=True, help="J-Link serial number")
    parser.add_argument("--rounds", type=positive, help="confirmation rounds (default: 4)")
    parser.add_argument("--boots-per-round", type=positive, help="confirmation boots per round (default: 25)")
    parser.add_argument("--screen", action="store_true",
                        help="three boots per selected variant; report ranges, not p99")
    parser.add_argument("--variants", nargs="+", metavar="NAME",
                        help="flash only these configured variant labels, in this order")
    parser.add_argument("--trusted-baseline-hex", type=Path,
                        help="also measure this saved pre-change firmware image")
    parser.add_argument("--with-lua", action="store_true", help="also measure build_root/lua/")
    parser.add_argument("--workload", choices=("controller", "heavy", "sampling", "debounce"),
                        default="controller")
    parser.add_argument("--verified-add-op-build", type=Path,
                        help="include a separately built private ADD experiment (heavy only)")
    parser.add_argument("--verified-add-native-build", type=Path,
                        help="include a v0 package on the same experimental executor")
    parser.add_argument("--verified-add-mul-build", type=Path,
                        help="include the private ADD+MUL package (requires --verified-add-op-build)")
    parser.add_argument("--verified-scalar-builtins-build", type=Path,
                        help="include the ADD+MUL package using compiler overflow builtins")
    parser.add_argument("--verified-inc-build", type=Path,
                        help="include fused increment (heavy only)")
    parser.add_argument("--verified-trim-build", type=Path,
                        help="include discarded reload cleanup (requires --verified-inc-build)")
    parser.add_argument("--verified-prune-build", type=Path,
                        help="include unread private-slot pruning (requires --verified-trim-build)")
    parser.add_argument("--flag-pair", nargs=3, action="append", default=[],
                        metavar=("LABEL", "VERIFIED_BUILD", "LUA_BUILD"),
                        help="include the same compiler configuration in verified BVM and Lua")
    parser.add_argument("--hybrid-pair", nargs=2, metavar=("STACK_BUILD", "MIXED_BUILD"),
                        help="include stack-only and slot/stack Phase 1C builds of the heavy workload")
    args = parser.parse_args()
    if args.verified_add_op_build is not None and args.workload != "heavy":
        parser.error("--verified-add-op-build requires --workload heavy")
    if args.verified_add_native_build is not None and args.verified_add_op_build is None:
        parser.error("--verified-add-native-build requires --verified-add-op-build")
    if args.verified_add_mul_build is not None and args.verified_add_op_build is None:
        parser.error("--verified-add-mul-build requires --verified-add-op-build")
    if args.verified_scalar_builtins_build is not None and args.verified_add_mul_build is None:
        parser.error("--verified-scalar-builtins-build requires --verified-add-mul-build")
    if args.verified_inc_build is not None and args.workload != "heavy":
        parser.error("--verified-inc-build requires --workload heavy")
    if args.verified_trim_build is not None and args.verified_inc_build is None:
        parser.error("--verified-trim-build requires --verified-inc-build")
    if args.verified_prune_build is not None and args.verified_trim_build is None:
        parser.error("--verified-prune-build requires --verified-trim-build")
    if args.flag_pair and not args.with_lua:
        parser.error("--flag-pair requires --with-lua")
    if args.hybrid_pair is not None and (args.workload != "heavy" or not args.with_lua):
        parser.error("--hybrid-pair requires --workload heavy and --with-lua")
    if args.workload == "sampling" and (args.flag_pair or args.trusted_baseline_hex):
        parser.error("sampling uses only the standalone verified, C and Lua builds")
    if args.workload == "debounce" and (not args.with_lua or args.flag_pair or args.trusted_baseline_hex):
        parser.error("debounce requires its fixed verified, verified-inline and Lua matrix")
    if args.screen and (args.rounds is not None or args.boots_per_round is not None):
        parser.error("--screen fixes the boot count; omit --rounds and --boots-per-round")
    rounds = 1 if args.screen else (args.rounds or 4)
    boots_per_round = 3 if args.screen else (args.boots_per_round or 25)

    import serial

    root = args.build_root.resolve()
    workspace = args.workspace.resolve()
    behaviors = ("heavy",) if args.workload == "heavy" else ("climate", "fault", "report")
    base_variants = VARIANTS
    if args.workload == "debounce":
        base_variants = ("verified", "verified-inline")
        baseline, candidate = (root / mode for mode in base_variants)
        for path in ("generated/bvm_machine_debounce.c", "generated/traces.inc", "zephyr/.config"):
            if (baseline / path).read_bytes() != (candidate / path).read_bytes():
                raise ValueError(f"debounce build mismatch: {path}")
        if compiler_options(baseline) != compiler_options(root / "lua"):
            raise ValueError("debounce compiler options differ between BVM and Lua")
    elif args.workload == "sampling":
        base_variants = ("c", "verified")
    else:
        check_packages(root / "verified", root / "trusted", behaviors)
    current_variants = base_variants + (("lua",) if args.with_lua else ())
    builds = {variant: root / variant for variant in current_variants}
    if args.workload == "sampling" and args.with_lua:
        if compiler_options(builds["verified"]) != compiler_options(builds["lua"]):
            raise ValueError("sampling compiler options differ between BVM and Lua")
    if args.verified_add_op_build is not None:
        builds["verified-add-op"] = args.verified_add_op_build.resolve()
        check_symbols(builds["verified-add-op"], bvm=True, verified=True)
    if args.verified_add_mul_build is not None:
        builds["verified-add-mul"] = args.verified_add_mul_build.resolve()
        check_symbols(builds["verified-add-mul"], bvm=True, verified=True)
    if args.verified_scalar_builtins_build is not None:
        builds["verified-scalar-builtins"] = args.verified_scalar_builtins_build.resolve()
        check_symbols(builds["verified-scalar-builtins"], bvm=True, verified=True)
        check_packages(builds["verified-scalar-builtins"], builds["verified-add-mul"], ("heavy",))
    if args.verified_inc_build is not None:
        builds["verified-inc"] = args.verified_inc_build.resolve()
        check_symbols(builds["verified-inc"], bvm=True, verified=True)
    if args.verified_trim_build is not None:
        builds["verified-trim"] = args.verified_trim_build.resolve()
        check_symbols(builds["verified-trim"], bvm=True, verified=True)
    if args.verified_prune_build is not None:
        builds["verified-prune"] = args.verified_prune_build.resolve()
        check_symbols(builds["verified-prune"], bvm=True, verified=True)
    if args.verified_add_native_build is not None:
        builds["verified-add-native"] = args.verified_add_native_build.resolve()
        check_symbols(builds["verified-add-native"], bvm=True, verified=True)
        check_packages(builds["verified-add-native"], builds["verified"], ("heavy",))
    if args.hybrid_pair is not None:
        for name, path in zip(("verified-hybrid-stack", "verified-hybrid-mixed"), args.hybrid_pair, strict=True):
            builds[name] = Path(path).resolve()
            check_symbols(builds[name], bvm=True, verified=True)
        stack, mixed = (json.loads((builds[name] / "generated/heavy/resources.json").read_text(encoding="utf-8"))
                        for name in ("verified-hybrid-stack", "verified-hybrid-mixed"))
        if ([(e["id"], e["fuel"]) for e in stack["entries"]] !=
                [(e["id"], e["fuel"]) for e in mixed["entries"]] or
                stack["package_bytes"] <= mixed["package_bytes"] or
                stack["binding_slots"] != mixed["binding_slots"] or
                stack["data_cells"] != mixed["data_cells"]):
            raise ValueError("hybrid pair does not retain entry fuel and native/data provisioning")
    hex_files = {variant: build / "zephyr/zephyr.hex" for variant, build in builds.items()}
    if args.trusted_baseline_hex is not None:
        builds["trusted-baseline"] = builds["trusted"]
        hex_files["trusted-baseline"] = args.trusted_baseline_hex.resolve()
    images = {}
    flag_options = {}
    for variant in current_variants:
        if args.workload != "debounce":
            check_symbols(builds[variant], bvm=variant in ("trusted", "verified"),
                          verified=variant == "verified", lua=variant == "lua",
                          lto=compiler_options(builds[variant])["LTO"],
                          standalone=args.workload == "sampling")
        elif variant == "lua":
            check_symbols(builds[variant], bvm=False, verified=False, lua=True,
                          lto=compiler_options(builds[variant])["LTO"])
        else:
            build = builds[variant]
            linked = subprocess.check_output(
                [build_tool(build, "CMAKE_NM"), "--defined-only", str(build / "zephyr/zephyr.elf")],
                text=True)
            if (not all(re.search(rf"\b{symbol}\b", linked) for symbol in (
                    "bvm_machine_debounce_package", "bvm_machine_debounce_scratch", "bvm_sha256_update"))
                    or re.search(r"\blua_newstate\b|\bluaV_execute\b", linked)):
                raise ValueError(f"{build}: expected an independently verified debounce machine")
    for label, verified_build, lua_build in args.flag_pair:
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", label):
            parser.error(f"invalid flag-pair label: {label!r}")
        verified = Path(verified_build).resolve()
        lua = Path(lua_build).resolve()
        verified_name, lua_name = f"verified-{label}", f"lua-{label}"
        if verified_name in builds or lua_name in builds:
            parser.error(f"duplicate flag-pair label: {label}")
        check_packages(verified, builds["verified"], behaviors)
        lua_header = Path("lua", f"{args.workload}_lua_bytecode.h")
        if (lua / lua_header).read_bytes() != (builds["lua"] / lua_header).read_bytes():
            raise ValueError(f"{label}: compiler configuration changed Lua bytecode")
        options = compiler_options(verified)
        if options != compiler_options(lua):
            raise ValueError(f"{label}: verified and Lua compiler options differ")
        check_symbols(verified, bvm=True, verified=True, lto=options["LTO"])
        check_symbols(lua, bvm=False, verified=False, lua=True, lto=options["LTO"])
        builds[verified_name] = verified
        builds[lua_name] = lua
        hex_files[verified_name] = verified / "zephyr/zephyr.hex"
        hex_files[lua_name] = lua / "zephyr/zephyr.hex"
        flag_options[label] = options
    try:
        variants = select_variants(builds, args.variants, screen=args.screen)
    except ValueError as error:
        parser.error(str(error))
    for variant in variants:
        image = hex_files[variant]
        images[variant] = {"image": str(image), "sha256": sha256(image.read_bytes()).hexdigest()}

    args.output.mkdir()
    samples = []
    purpose = "screen" if args.screen else "benchmark"
    (args.output / "manifest.json").write_text(json.dumps({
        "images": images, "device_id": args.dev_id, "port": args.port, "workload": args.workload,
        "frequency_hz": FREQUENCY, "rounds": rounds, "purpose": purpose,
        "boots_per_round": boots_per_round, "flag_options": flag_options,
    }, indent=2) + "\n", encoding="utf-8")
    with serial.Serial(args.port, 115200, timeout=0.2) as port:
        for round_number in range(rounds):
            shift = round_number % len(variants)
            for variant in variants[shift:] + variants[:shift]:
                for boot in range(boots_per_round):
                    if boot == 0:
                        command = ["west", "flash", "--no-rebuild",
                                   "--build-dir", str(builds[variant]),
                                   "--hex-file", str(hex_files[variant]), "--dev-id", args.dev_id]
                    else:
                        command = ["nrfutil", "device", "reset", "--serial-number", args.dev_id]
                    stem = f"round-{round_number + 1:02d}-{variant}-boot-{boot + 1:02d}"
                    sample = capture(port, command, workspace, args.output / f"{stem}.txt",
                                     args.workload)
                    if args.workload == "sampling":
                        expected = 4 if variant == "verified" else 0
                        if any(sample[label]["scalar_native_calls"] != expected for label in PASSES):
                            raise ValueError(f"{stem}: unexpected scalar native call count")
                    samples.append({"round": round_number + 1, "boot": boot + 1,
                                    "variant": variant, **sample})
    result = {"purpose": purpose, "samples": samples, "summary": summarize(samples, screen=args.screen)}
    (args.output / "results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if args.screen:
        print("Screen only: observed ranges over three boots per image; no p99 claim.",
              file=sys.stderr)
    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()
