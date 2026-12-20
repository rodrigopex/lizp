"""Screen equivalent signed multiplication bytecode in three boots per image."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cost_probe"))
from collect import capture_console


TRIALS, INVOCATIONS, REPEATS = 9, 128, 32
CASES = ("store", "native")
SAMPLE = re.compile(r"MUL (\d+) (store|native) ([1-9]\d*)")


def parse(text):
    lines = text.splitlines()
    header = f"MUL PROBE Hz=64000000 trials={TRIALS} invocations={INVOCATIONS} repeats={REPEATS}"
    if (lines[-1:] != ["MUL PROBE DONE"] or lines.count("MUL PROBE DONE") != 1
            or lines.count(header) != 1 or any("FAILED" in line or "ZEPHYR FATAL" in line for line in lines)):
        raise ValueError("incomplete or failed multiplication probe")
    measured = [line for line in lines if line.startswith("MUL ") and
                line not in (header, "MUL PROBE DONE")]
    if len(measured) != TRIALS * len(CASES):
        raise ValueError("wrong multiplication sample count")
    result = {case: [] for case in CASES}
    for i, line in enumerate(measured):
        match = SAMPLE.fullmatch(line)
        if match is None:
            raise ValueError(f"malformed multiplication sample: {line}")
        trial, case, count = match.groups()
        if int(trial) != i // len(CASES) or case != CASES[i % len(CASES)] or int(count) >= 2**32:
            raise ValueError(f"unusable multiplication sample: {line}")
        result[case].append(int(count))
    return result


def check_pair(builds):
    """Fail before flashing if the two packages are not the intended pair."""
    root = Path(__file__).resolve().parents[3]
    hybrid = json.loads((root / "spec/isa-add-experiment.json").read_text())["hybrid"]
    pair = bytes((hybrid["package_version"], hybrid["isa_version"]))
    reports = {}
    for mode, build in builds.items():
        package = (build / "fixture/package.bvmp").read_bytes()
        if package[:6] != b"BVMP" + pair:
            raise ValueError(f"{mode}: expected the private hybrid package")
        reports[mode] = json.loads((build / "fixture/resources.json").read_text())
    stack, mixed = reports["stack"], reports["mixed"]
    for original, fused in zip(stack["entries"], mixed["entries"], strict=True):
        diff = 0 if original["id"] == 2 else 2 * REPEATS
        if (fused["id"] != original["id"] or fused["fuel"] != original["fuel"]
                or original["code_bytes"] - fused["code_bytes"] != diff
                or original["instruction_count"] - fused["instruction_count"] != diff):
            raise ValueError("fixture entries do not have the intended width, dispatch and fuel deltas")
    if stack["data_cells"] != mixed["data_cells"] or stack["binding_slots"] != mixed["binding_slots"]:
        raise ValueError("fixture changed data or native binding capacity")
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="contains stack/ and mixed/")
    parser.add_argument("output", type=Path)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--port", required=True)
    parser.add_argument("--dev-id", required=True)
    args = parser.parse_args()
    import serial

    builds = {mode: (args.build / mode).resolve() for mode in ("stack", "mixed")}
    reports = check_pair(builds)
    args.output.mkdir()
    results = {}
    with serial.Serial(args.port, 115200, timeout=0.2) as port:
        for mode, build in builds.items():
            image = build / "zephyr/zephyr.hex"
            boots = []
            for boot in range(3):
                command = (["west", "flash", "--no-rebuild", "--build-dir", str(build),
                            "--dev-id", args.dev_id] if boot == 0 else
                           ["nrfutil", "device", "reset", "--serial-number", args.dev_id])
                text = capture_console(port, command, args.workspace, args.output / f"{mode}-{boot + 1}.txt",
                                       b"MUL PROBE DONE", b"MUL PROBE FAILED")
                boots.append(parse(text))
            groups = {case: [sample for boot in boots for sample in boot[case]] for case in CASES}
            results[mode] = {
                "sha256": sha256(image.read_bytes()).hexdigest(),
                "resources": reports[mode],
                "boots": len(boots), "batches_per_case": len(boots) * TRIALS,
                "cycles_per_product_in_context": {
                    case: {"min": min(samples) / (INVOCATIONS * REPEATS),
                           "max": max(samples) / (INVOCATIONS * REPEATS)}
                    for case, samples in groups.items()
                },
            }
    result = json.dumps({"purpose": "screen", "summary": results}, indent=2) + "\n"
    (args.output / "summary.json").write_text(result, encoding="utf-8")
    print(result, end="")


if __name__ == "__main__":
    main()
