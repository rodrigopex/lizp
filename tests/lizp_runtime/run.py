#!/usr/bin/env python3
"""Emit the host fixture and compare the C runtime with its source-level model."""

from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from frontends.lizp.ir import Effects, Native, Scalar
from frontends.lizp.lower import lower_sources
from frontends.lizp.package import emit_package
from frontends.lizp.resolve import EntryBinding, FixtureExports, FixtureInterface, intrinsic_binding
from tests.lizp_runtime.reference import Invocation, NativeCall, Reference

SOURCE = Path(__file__).with_name("counter.lizp")
ENTRY_IDS = (0, 10, 11, 12, 13)
RESOURCE_NAMES = ("stack_cells", "data_cells", "binding_slots",
                  "verifier_scratch_bytes", "package_bytes")
CAPACITY_REJECTIONS = (9, 7, 8, 12, 2)


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise AssertionError(detail)


def compile_fixture(source: str):
    u32, boolean = Scalar.U32, Scalar.BOOL
    safe = Effects.INLINE_SAFE
    fixture_exports = FixtureExports(
        natives=(
            Native("app.add", 300, (u32, u32), u32, safe),
            Native("app.record", 301, (u32,), None, safe),
            Native("app.predicate", 302, (u32,), boolean, safe),
            Native("app.fail", 303, (), u32, safe),
        ),
        intrinsics=(intrinsic_binding("+", u32, 100, safe),),
    )
    interface = FixtureInterface("counter", 0x3C01, (
        EntryBinding(None, 0),
        EntryBinding("update", 10),
        EntryBinding("choose", 11),
        EntryBinding("short-circuit", 12),
        EntryBinding("checked-fault", 13),
    ))
    behavior = lower_sources(
        {SOURCE.name: source}, fixtures=fixture_exports,
        interfaces=(interface,), tier="templates",
    ).behaviors[0]
    return emit_package(behavior)


def spelling_regressions(source: str, canonical) -> None:
    alias = source.replace("(import app)", "(import app as hardware)")
    alias = alias.replace("app.", "hardware.")
    exposed = source.replace("(import app)", "(import app)\n(use app)")
    for short, qualified in (
        ("add", "app.add"),
        ("record", "app.record"),
        ("predicate", "app.predicate"),
        ("fail", "app.fail"),
    ):
        exposed = exposed.replace(qualified, short)
    for spelling, variant in (("alias", alias), ("exposed", exposed)):
        compiled = compile_fixture(variant)
        require(compiled.data == canonical.data,
                f"{spelling} source spelling changed complete package bytes")
        require(compiled.report == canonical.report,
                f"{spelling} source spelling changed resource report")


def reference_calls() -> list[Invocation]:
    outcomes: list[Invocation] = []
    normal = Reference()
    outcomes.extend((
        normal.invoke("default", "default"),
        normal.invoke("update", "update", 4),
        normal.invoke("choose-true", "choose", 1),
        normal.invoke("choose-false", "choose", 0),
        normal.invoke("short", "short"),
        normal.invoke("fault", "fault"),
        normal.invoke("after-fault", "default"),
    ))

    boundary = Reference()
    outcomes.extend((
        boundary.invoke("update", "update", 0x7FFFFFFE),
        boundary.invoke("after-update", "default"),
        boundary.invoke("choose-false", "choose", 0),
    ))

    outer = Reference()
    outcomes.extend((
        outer.invoke("update", "update", 0x7FFFFFFF),
        outer.invoke("after-update", "default"),
        outer.invoke("choose-false", "choose", 0),
    ))

    inner = Reference()
    outcomes.extend((
        inner.invoke("update", "update", 0x80000000),
        inner.invoke("after-update", "default"),
        inner.invoke("choose-false", "choose", 0),
    ))
    return outcomes


def expected_records(calls: list[Invocation]) -> list[dict[str, object]]:
    result = []
    for call in calls:
        result.append({
            "case": (
                "normal" if call.label in {
                    "default", "update", "choose-true", "choose-false", "short",
                    "fault", "after-fault",
                } else ""
            ),
            "call": call.label,
            "status": call.status,
            "results": [] if call.results is None else list(call.results),
            "state": call.state,
            "trace": [
                {"id": event.native_id, "args": list(event.args)}
                for event in call.trace
            ],
        })
    scenario_groups = (
        (0, 7, "normal"),
        (7, 10, "boundary-success"),
        (10, 13, "outer-overflow"),
        (13, 16, "inner-overflow"),
    )
    for start, end, case in scenario_groups:
        for item in result[start:end]:
            item["case"] = case
    return result


def verify_reference() -> None:
    calls = reference_calls()
    expected_results: tuple[tuple[int, ...] | None, ...] = (
        (3,), (11,), (11,), (0,), (0,), None, (11,),
        (0xFFFFFFFF,), (0xFFFFFFFF,), (0,),
        None, (3,), (0,),
        None, (3,), (0,),
    )
    require(tuple(call.results for call in calls) == expected_results,
            "reference results/fault outcomes differ from the fixture cases")
    require(tuple(call.state for call in calls) == (
        3, 11, 11, 11, 11, 11, 11,
        0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF,
        3, 3, 3,
        3, 3, 3,
    ), "reference persistent-state results differ from the fixture cases")
    require(calls[7].trace == (
        NativeCall(100, (0x7FFFFFFE, 0x7FFFFFFE)),
        NativeCall(300, (3, 0xFFFFFFFC)),
    ),
            "boundary success did not execute both distinct checked additions")
    require(calls[10].trace == (
        NativeCall(100, (0x7FFFFFFF, 0x7FFFFFFF)),
        NativeCall(300, (3, 0xFFFFFFFE)),
    ) and calls[13].trace == (
        NativeCall(100, (0x80000000, 0x80000000)),
    ),
            "overflow cases did not fault at the expected addition")


def check_mutation_sensitivity(actual: list[dict[str, object]],
                               expected: list[dict[str, object]]) -> None:
    swapped = copy.deepcopy(actual)
    update = next(row for row in swapped
                  if row["case"] == "normal" and row["call"] == "update")
    trace = update["trace"]
    trace[0]["id"], trace[1]["id"] = trace[1]["id"], trace[0]["id"]
    require(swapped != expected,
            "comparison did not detect swapping intrinsic/application add IDs")

    false_branch = copy.deepcopy(actual)
    choose_false = next(row for row in false_branch
                        if row["case"] == "normal" and row["call"] == "choose-false")
    choose_false["state"] = 0
    require(false_branch != expected,
            "comparison did not detect a false-branch persistent-state write")


def runner_call(runner: Path, package: Path, capacities: tuple[int, ...],
                fuels: tuple[int, ...]) -> str:
    completed = subprocess.run(
        [str(runner), str(package), *(str(value) for value in capacities),
         *(str(value) for value in fuels)],
        check=True, capture_output=True, text=True,
    )
    return completed.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runner", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    source = SOURCE.read_text(encoding="utf-8")
    compiled = compile_fixture(source)
    spelling_regressions(source, compiled)
    report = compiled.report
    capacities = tuple(getattr(report, name) for name in RESOURCE_NAMES)
    require(all(type(value) is int and value > 0 for value in capacities),
            f"invalid emitter resource report: {capacities!r}")
    require(tuple(entry.id for entry in report.entries) == ENTRY_IDS,
            f"unexpected per-entry report order: {report.entries!r}")
    fuels = tuple(entry.fuel for entry in report.entries)
    require(all(type(value) is int and 1 <= value <= 65535 for value in fuels),
            f"invalid entry fuel report: {fuels!r}")
    require(max(entry.stack_cells for entry in report.entries) == report.stack_cells,
            "aggregate stack report differs from per-entry stack requirements")
    package = bytes(compiled.data)
    require(len(package) == report.package_bytes,
            "emitter package_bytes does not match emitted v1 bytes")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(package)

    output = runner_call(args.runner, args.output, capacities, fuels)
    if output.startswith("REJECT"):
        raise AssertionError(f"exact report capacities rejected package: {output}")
    require(bool(output), "C runner produced no invocation records")
    actual = [json.loads(line) for line in output.splitlines() if line.strip()]
    expected = expected_records(reference_calls())
    require(actual == expected,
            "C runtime result/state/trace differs from independent source evaluator:\n"
            f"actual: {json.dumps(actual, sort_keys=True)}\n"
            f"expected: {json.dumps(expected, sort_keys=True)}")
    check_mutation_sensitivity(actual, expected)

    for index, code in enumerate(CAPACITY_REJECTIONS):
        short = list(capacities)
        short[index] -= 1
        require(short[index] >= 0, f"cannot test one-short {RESOURCE_NAMES[index]}")
        rejected = runner_call(args.runner, args.output, tuple(short), fuels)
        require(rejected == f"REJECT {code}",
                f"{RESOURCE_NAMES[index]} one-short expected rejection {code}, got {rejected!r}")
    for index, fuel in enumerate(fuels):
        short_fuels = list(fuels)
        short_fuels[index] -= 1
        rejected = runner_call(args.runner, args.output, capacities, tuple(short_fuels))
        require(rejected == "REJECT 10",
                f"entry {ENTRY_IDS[index]} fuel one-short did not reject: {rejected!r}")

    print(
        f"Lizp runtime test passed: {len(package)} package bytes; "
        f"capacities={capacities}; fuel={fuels}; invocation records={len(actual)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
