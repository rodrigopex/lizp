#!/usr/bin/env python3
"""Count physical and nonblank lines and fingerprint the measured inputs."""

from collections import Counter
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TIERS = ("builtins", "templates", "programmable")
FILES = {
    "python/expand.py": "python general",
    "python/syntax.py": "python general",
    "python/builtins_tier.py": "python builtins",
    "python/templates.py": "python templates",
    "python/programmable.py": "python programmable",
    "tests/core.py": "shared evaluator/validator",
    "tests/run.py": "tests/expectations",
    "tests/count_loc.py": "shared measurement",
}


def classify(path, lines, category):
    buckets = [category] * len(lines)
    if path.startswith("fixtures/") and path.endswith(".lizp"):
        in_example = False
        for i, line in enumerate(lines):
            if line == "; example-definitions begin":
                in_example = True
            elif line == "; example-definitions end":
                in_example = False
            elif in_example:
                buckets[i] = "example macro definitions"
        if in_example:
            raise ValueError(f"unterminated example block: {path}")
    return buckets


def show(label, physical, nonblank):
    print(f"{physical:4} physical  {nonblank:4} nonblank  {label}")


def main():
    files = FILES | {path.relative_to(ROOT).as_posix(): "tests/expectations"
                     for path in (ROOT / "fixtures").iterdir() if path.is_file()}
    physical, nonblank = Counter(), Counter()
    snapshot = sha256()
    print("Per file (mixed files list their category slices):")
    for path, category in sorted(files.items()):
        data = (ROOT / path).read_bytes()
        snapshot.update(path.encode("utf-8") + b"\0" + sha256(data).digest())
        lines = data.decode("utf-8").splitlines()
        buckets = classify(path, lines, category)
        all_lines = Counter(buckets)
        filled = Counter(bucket for line, bucket in zip(lines, buckets) if line.strip())
        show(path, len(lines), sum(filled.values()))
        if len(all_lines) > 1:
            for bucket in sorted(all_lines):
                show(f"  {bucket}", all_lines[bucket], filled[bucket])
        physical.update(all_lines)
        nonblank.update(filled)

    print("\nCategory totals:")
    for category in sorted(physical):
        show(category, physical[category], nonblank[category])

    print("\nCumulative tier and implementation totals:")
    cumulative_p = cumulative_n = 0
    for tier in TIERS:
        cumulative_p += physical[f"python {tier}"]
        cumulative_n += nonblank[f"python {tier}"]
        show(f"python through {tier}", cumulative_p, cumulative_n)
    show("python all implementation", cumulative_p + physical["python general"],
         cumulative_n + nonblank["python general"])
    print(f"\nMeasured input SHA-256: {snapshot.hexdigest()}")


if __name__ == "__main__":
    main()
