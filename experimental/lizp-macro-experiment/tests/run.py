#!/usr/bin/env python3
"""Run each checked-in source twice in fresh processes against expectations."""

from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys

from core import Host, InvalidCore, MockZbus, decode, validate


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
TIERS = ("builtins", "templates", "programmable")
TIMEOUT = 10
GOLDEN = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Case:
    tier: str
    fixture: str
    diagnostic: str | None = None
    core_error: str | None = None


CASES = [
    *(Case("builtins", fixture) for fixture in
      ("when", "nested-loops", "bound-0", "bound-1", "bound-3", "bound-16",
       "machine", "machine-order", "sensor", "bt")),
    *(Case("builtins", fixture, "dotimes-bound") for fixture in
      ("bound-negative", "bound-dynamic", "bound-over-limit", "bound-boolean")),
    *(Case("builtins", f"machine-{kind}", f"machine-{kind}")
      for kind in ("initial", "destination", "duplicate")),
    Case("builtins", "bt-invalid", "bt-node"),
    Case("builtins", "invalid-core", core_error="unsupported core form: unresolved-macro"),
    Case("builtins", "invalid-reader", "reader"),
    Case("builtins", "templates", "macro-tier"),
    Case("templates", "templates"),
    Case("templates", "composition"),
    Case("templates", "template-arity", "macro-arity"),
    Case("templates", "template-unbound", "template-unbound"),
    Case("templates", "template-splice", "splice-position"),
    Case("templates", "template-splice-value", "splice-value"),
    Case("templates", "template-nested", "nested-quasiquote"),
    Case("templates", "template-computed", "computed-template"),
    Case("templates", "programmable", "computed-template"),
    Case("templates", "programmable-lists", "computed-template"),
    Case("templates", "macro-parameters", "macro-definition"),
    Case("templates", "macro-budget", "expansion-budget"),
    Case("programmable", "programmable"),
    Case("programmable", "programmable-lists"),
    Case("programmable", "template-computed"),
    Case("programmable", "templates"),
    Case("programmable", "composition"),
    Case("programmable", "macro-budget", "expansion-budget"),
]


def check_equal(actual, expected):
    # JSON equality is type-sensitive (Python bools otherwise compare equal to ints).
    actual_text = json.dumps(actual, sort_keys=True)
    expected_text = json.dumps(expected, sort_keys=True)
    if actual_text != expected_text:
        raise AssertionError(f"expected {expected_text}; got {actual_text}")


def rejection(text, expected):
    try:
        validate(decode(text))
    except InvalidCore as problem:
        if expected in str(problem):
            return
        raise
    raise AssertionError("invalid core was accepted")


def core_nodes(node):
    """Count each list and each leaf as one, excluding the outer program list."""
    return 1 + (sum(map(core_nodes, node)) if isinstance(node, list) else 0)


def assess(fixture, raw, forms):
    if fixture in GOLDEN:
        check_equal(raw, GOLDEN[fixture])
    if fixture == "bt":
        tree = ["if",
                ["if", ["if", ["path-clear"], True, False],
                 ["if", ["if", ["move-forward"], True, False], True, False], False],
                True,
                ["if", ["if", ["avoid-obstacle"], True, False], True, False]]
        check_equal(raw, [tree, True, False])
        for answers, calls, result in (
            ((True, True, False), ["path-clear", "move-forward"], True),
            ((False, False, True), ["path-clear", "avoid-obstacle"], True),
            ((True, False, False), ["path-clear", "move-forward", "avoid-obstacle"], False),
        ):
            host = Host(dict(zip(("path-clear", "move-forward", "avoid-obstacle"), answers)))
            observed = (host.run(forms), host.tree_calls)
            check_equal(observed, ([result, True, False], calls))
        return

    host = Host()
    values = host.run(forms)
    if fixture in ("machine", "machine-order"):
        instance = next(iter(host.behaviors.values()))
        bus = MockZbus(host)
        bus.bind("toggle-wire", instance, "toggle")
        states = []
        names = {0: ":idle", 1: ":active"}
        for channel in ("toggle-wire", "unbound-wire", "toggle-wire"):
            bus.dispatch(channel, {})
            states.append(names[instance.state["state"].value])
        entries = list(instance.entries)
        observed = (host.trace, states, entries)
        trace, sources = ([1, 2], ["toggle"]) if fixture == "machine" else ([0, 1], ["toggle", "reset"])
        check_equal(observed, (trace, [":active", ":active", ":idle"], sources))
        return
    if fixture in ("sensor", "composition"):
        instance = next(iter(host.behaviors.values()))
        bus = MockZbus(host)
        bus.bind("temperature-input", instance, "sensor-chan")
        counts = []
        for temperature in (34, 36):
            bus.dispatch("temperature-input", {"temperature": temperature})
            counts.append(len(host.publications))
        try:
            bus.dispatch("temperature-input", {"temperature": True})
        except InvalidCore as problem:
            check_equal(str(problem), "event violates modeled schema")
        else:
            raise AssertionError("typed entry accepted a Boolean temperature")
        expect_config = [("sampling.set-period", 100)] if fixture == "sensor" else []
        observed = (host.configuration, counts, host.publications)
        check_equal(observed, (expect_config, [0, 1], [("fan-chan", ":enabled", True)]))
        return
    if fixture.startswith("bound-"):
        bound = int(fixture.split("-")[1])
        op, *parts = raw[0]
        check_equal((len(raw), op, len(parts), parts[-1]), (1, "progn", bound + 1, False))
        for index, form in enumerate(parts[:-1]):
            check_equal(form, ["let", [["i", index]], ["record", "i"]])
        nodes = core_nodes(raw[0])
        check_equal((host.trace, values, nodes), (list(range(bound)), [False], 3 + 9 * bound))
        print(f"{fixture}: {nodes} core nodes")
        return

    expectations = {
        "when": ([1, 2, 0, 1, 2], [True, False], [2, False, False, False, False]),
        "nested-loops": ([0, 1, 80, 10, 11, 80, 90], [], [90]),
        "templates": (["sensor.start", 7, 8, "sensor.stop", "sensor.start", "sensor.stop"],
                      [], [False, False, ["with-sensor", ["when", True, ["record", 999]], False, []]]),
        "programmable": ([4, 4, 4, 99, 77], [True, True], [False, 4, 77]),
        "programmable-lists": ([9], [], [9]),
        "template-computed": ([7], [], [7]),
    }
    observed = (host.trace, host.probes, values)
    check_equal(observed, expectations[fixture])


def run_case(case):
    path = f"fixtures/{case.fixture}.lizp"
    command = [sys.executable, "python/expand.py", "--tier", case.tier, path]

    def subprocess_run():
        result = subprocess.run(command, cwd=ROOT,
                                capture_output=True, text=True, timeout=TIMEOUT, check=False)
        return (result.returncode, result.stdout, result.stderr)

    first = subprocess_run()
    code, stdout, stderr = first
    if code < 0:
        raise AssertionError(f"terminated by signal {-code}: {stderr.splitlines()[:1]}")
    check_equal(subprocess_run(), first)
    if case.diagnostic:
        if (code <= 0 or stdout or stderr.partition(":")[0] != case.diagnostic):
            raise AssertionError(f"expected diagnostic {case.diagnostic}; got {first!r}")
        return
    if code != 0 or stderr:
        raise AssertionError(f"expected successful silent stderr; got {first!r}")
    raw = json.loads(stdout)
    check_equal(stdout, json.dumps(raw, separators=(",", ":")) + "\n")
    if case.core_error:
        rejection(stdout, case.core_error)
    else:
        assess(case.fixture, raw, decode(stdout))


def main():
    rejection((FIXTURES / "invalid-core.json").read_text(encoding="utf-8"), "unbound reference")
    print("core validator: unbound fresh reference rejected", flush=True)
    passed, failed = Counter(), Counter()
    for case in CASES:
        try:
            run_case(case)
            passed[case.tier] += 1
        except (AssertionError, ValueError, OSError, subprocess.TimeoutExpired) as problem:
            print(f"FAIL {case.tier}/{case.fixture}: {problem}", file=sys.stderr)
            failed[case.tier] += 1
    for tier in TIERS:
        print(f"{tier}: {passed[tier]} passed, {failed[tier]} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
