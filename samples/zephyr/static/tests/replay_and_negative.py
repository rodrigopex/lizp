#!/usr/bin/env python3
"""Replay the current Zephyr sample output and check static negative cases."""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys


def run(command: list[str], *, cwd: pathlib.Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, text=True, capture_output=True, check=False)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=pathlib.Path, required=True)
    parser.add_argument("--build-dir", type=pathlib.Path, required=True)
    args = parser.parse_args()
    repo = args.repo.resolve()
    build = args.build_dir.resolve()
    sample = repo / "samples/zephyr/static"
    generated = build / "lizp-static"
    snapshot = generated / "lizp_kconfig.json"
    combined = generated / "lizp_combined.lizp"
    header = generated / "lizp_generated.h"
    replay_dir = build / "standalone-replay"
    compiler = repo / "tools/lizpc"

    if not all(path.is_file() for path in (snapshot, combined, header)):
        print(f"required current build outputs missing under {generated}", file=sys.stderr)
        return 2
    try:
        database = json.loads((build / "lizp_commands.json").read_bytes())
        record, = (row for row in database["static_compositions"] if row["out_dir"] == str(generated))
        if record["kconfig"] != str(snapshot) or type(record["prelude"]) is not bool:
            raise ValueError("unexpected static composition context")
        macro_args = ["--tier", record["tier"]]
        macro_args += (["--prelude-revision", record["prelude_revision"]]
                       if record["prelude"] else ["--no-prelude"])
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"cannot replay static composition record: {exc}", file=sys.stderr)
        return 2
    replay = run(
        [sys.executable, "-B", str(compiler), str(combined), "--emit", "static",
         "--kconfig", str(snapshot), "--out-dir", str(replay_dir), *macro_args],
        cwd=repo,
    )
    if replay.returncode != 0:
        sys.stderr.write(replay.stderr or replay.stdout)
        return replay.returncode
    if header.read_bytes() != (replay_dir / "lizp_generated.h").read_bytes():
        print("standalone replay differs from the Zephyr-generated header", file=sys.stderr)
        return 1

    missing = run(
        [sys.executable, "-B", str(compiler),
         str(sample / "tests/negative-missing-capability.lizp"),
         "--emit", "static", "--out-dir", str(build / "negative-missing")],
        cwd=repo,
    )
    if missing.returncode == 0 or "configuration unavailable" not in missing.stderr.lower():
        print("missing-capability negative case did not fail as expected", file=sys.stderr)
        sys.stderr.write(missing.stderr or missing.stdout)
        return 1

    assertion = run(
        [sys.executable, "-B", str(compiler),
         str(sample / "tests/negative-assertion-message.lizp"),
         "--emit", "static", "--out-dir", str(build / "negative-assertion")],
        cwd=repo,
    )
    diagnostic = assertion.stderr.lower()
    expected_diagnostic = (
        "static assertion failed",
        "message: 12 exceeds 10 bytes",
    )
    if assertion.returncode == 0 or any(
        detail not in diagnostic for detail in expected_diagnostic
    ) or not all(re.search(
        rf"operand at [^\n]*: {value} \(type\.i32\)", diagnostic
    ) for value in (12, 10)):
        print("formatted assertion negative case did not report its message", file=sys.stderr)
        sys.stderr.write(assertion.stderr or assertion.stdout)
        return 1

    print("standalone replay matched; missing-capability and assertion negatives passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
