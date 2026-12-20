"""Flash the probe builds and report p99 DWT costs from repeated boots."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import subprocess
import time


CASES = ("empty", "taken0", "taken8", "taken32", "taken128", "untaken0", "drop", "add")
NATIVE_CASES = CASES + ("noop", "pass")
HEAVY_CASES = NATIVE_CASES + ("load_store", "mul_pass", "mul")
TRIALS = 21
INVOCATIONS = 128
SCALARS = 32


def parse_boot(text):
    lines = text.splitlines()
    base = f"COST PROBE Hz=64000000 trials={TRIALS} invocations={INVOCATIONS}"
    suites = {base: CASES, f"{base} suite=native": NATIVE_CASES, f"{base} suite=heavy": HEAVY_CASES}
    headers = [line for line in lines if line.startswith("COST PROBE Hz=")]
    if (len(headers) != 1 or headers[0] not in suites
            or lines.count("COST PROBE DONE") != 1 or lines[-1] != "COST PROBE DONE"
            or any("FAILED" in line or "ZEPHYR FATAL" in line for line in lines)):
        raise ValueError("incomplete or failed probe run")
    header, = headers
    cases = suites[header]
    rows = [line.split() for line in lines if line.startswith("COST ") and
            line not in (header, "COST PROBE DONE")]
    if len(rows) != TRIALS * len(cases):
        raise ValueError("wrong sample count")
    counts = {name: [] for name in cases}
    for i, (_, trial, name, count) in enumerate(rows):
        if int(trial) != i // len(cases) or name != cases[i % len(cases)] or not 0 < int(count) < 2**32:
            raise ValueError(f"invalid sample: {trial} {name} {count}")
        counts[name].append(int(count))

    return counts


def analyze(boots):
    cases = tuple(boots[0])
    if any(tuple(boot) != cases for boot in boots):
        raise ValueError("probe suite changed between boots")
    counts = {name: [count for boot in boots for count in boot[name]] for name in cases}

    def p99(samples):
        ordered = sorted(samples)
        return ordered[((len(ordered) * 99 + 99) // 100) - 1] if len(ordered) >= 100 else None

    def per_sample(samples, divisor):
        tail = p99(samples)
        return None if tail is None else tail / divisor

    def paired(high, low):
        return [a - b for a, b in zip(counts[high], counts[low], strict=True)]

    def distribution(high, low):
        samples = paired(high, low)
        divisor = INVOCATIONS * SCALARS
        return {"min": min(samples) / divisor, "median": median(samples) / divisor,
                "p99": per_sample(samples, divisor), "max": max(samples) / divisor}

    report = {
        "boots": len(boots), "samples_per_case": len(counts["empty"]),
        "cycles_per_invocation": {
            name: {"min": min(samples) / INVOCATIONS, "p99": per_sample(samples, INVOCATIONS),
                   "max": max(samples) / INVOCATIONS} for name, samples in counts.items()
        },
        "p99_extra_cycles_per_taken_branch": {
            name: per_sample(paired(name, "taken0"), INVOCATIONS)
            for name in ("taken8", "taken32", "taken128")
        },
        "p99_extra_cycles_per_checked_add_vs_drop": distribution("add", "drop")["p99"],
    }
    if cases in (NATIVE_CASES, HEAVY_CASES):
        report["paired_cycles_per_native_operation"] = {
            "noop_vs_empty": distribution("noop", "empty"),
            "pass_vs_drop": distribution("pass", "drop"),
            "checked_add_vs_pass": distribution("add", "pass"),
        }
    if cases == HEAVY_CASES:
        report["paired_cycles_per_heavy_operation"] = {
            "load_store_vs_empty": distribution("load_store", "empty"),
            "load_drop_vs_load_store": distribution("drop", "load_store"),
            "checked_mul_vs_pass": distribution("mul", "mul_pass"),
        }
    return report


def capture_console(port, command, workspace, destination, done, failed):
    port.reset_input_buffer()
    with destination.with_suffix(".command.log").open("w", encoding="utf-8") as log:
        log.write(f"{command!r}\n")
        log.flush()
        subprocess.run(command, cwd=workspace, stdout=log, stderr=subprocess.STDOUT,
                       timeout=60, check=True)
    deadline = time.monotonic() + 15
    capture = bytearray()
    while time.monotonic() < deadline:
        capture.extend(port.read(512))
        if any(word in capture for word in (done, failed, b"ZEPHYR FATAL")) and capture.endswith(b"\n"):
            break
    destination.write_bytes(capture)
    return capture.decode(errors="replace")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="contains verified/ and normally trusted/")
    parser.add_argument("output", type=Path, help="a fresh directory for the captures")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--port", required=True)
    parser.add_argument("--dev-id", required=True)
    parser.add_argument("--boots", type=int, default=5)
    comparison = parser.add_mutually_exclusive_group()
    comparison.add_argument("--trusted-baseline-hex", type=Path)
    comparison.add_argument("--verified-candidate", type=Path,
                            help="compare two verified builds instead of verified and trusted")
    args = parser.parse_args()
    if args.boots < 1:
        parser.error("--boots must be positive")

    import serial

    builds = {"verified": (args.build / "verified").resolve()}
    if args.verified_candidate is None:
        builds["trusted"] = (args.build / "trusted").resolve()
    else:
        builds["verified-candidate"] = args.verified_candidate.resolve()
        if len({(build / "zephyr/.config").read_bytes() for build in builds.values()}) != 1:
            raise ValueError("verified builds have different Kconfig")
    if len({(build / "fixture/package.bvmp").read_bytes() for build in builds.values()}) != 1:
        raise ValueError("package differs across modes")
    hex_files = {name: build / "zephyr/zephyr.hex" for name, build in builds.items()}
    if args.trusted_baseline_hex is not None:
        builds["trusted-baseline"] = builds["trusted"]
        hex_files["trusted-baseline"] = args.trusted_baseline_hex.resolve()
    args.output.mkdir()
    (args.output / "images.json").write_text(json.dumps({
        name: {"image": str(image), "sha256": sha256(image.read_bytes()).hexdigest()}
        for name, image in hex_files.items()
    }, indent=2) + "\n", encoding="utf-8")
    results = {}
    with serial.Serial(args.port, 115200, timeout=0.2) as port:
        for mode, build in builds.items():
            boots = []
            for boot in range(args.boots):
                command = (["west", "flash", "--no-rebuild", "--build-dir", str(build),
                            "--hex-file", str(hex_files[mode]), "--dev-id", args.dev_id]
                           if boot == 0 else
                           ["nrfutil", "device", "reset", "--serial-number", args.dev_id])
                stem = f"{mode}-{boot + 1:02d}"
                text = capture_console(port, command, args.workspace, args.output / f"{stem}.txt",
                                       b"COST PROBE DONE", b"COST PROBE FAILED")
                boots.append(parse_boot(text))
            results[mode] = analyze(boots)
    report = json.dumps(results, indent=2) + "\n"
    (args.output / "summary.json").write_text(report, encoding="utf-8")
    print(report, end="")


if __name__ == "__main__":
    main()
