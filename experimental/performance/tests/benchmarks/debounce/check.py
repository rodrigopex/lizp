"""Compare the host C, ordinary verified BVM, and Lua debounce outputs."""

from itertools import groupby
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
TRACES = {
    "stable-low": "0" * 64,
    "initial-high": "1" * 64,
    "alternating-noise": "01" * 32,
    "bounce-then-hold": "000101101111111010010100000",
    "exact-thresholds": "0110111001000110000111000",
}


def oracle(levels):
    """An equal-level run can change the output only from its third sample."""
    stable = "0"
    out = []
    for level, samples in groupby(levels):
        count = sum(1 for _ in samples)
        delay = min(2, count)
        out.append(stable * delay)
        if count >= 3:
            stable = level
            out.append(stable * (count - delay))
    return "".join(out) + "\n"


def main():
    out = Path(sys.argv[1])
    commands = {
        "C": [str(out / "debounce-c")],
        "verified BVM": [str(out / "debounce-bvm")],
        "Lua": [sys.argv[2], str(ROOT / "host_driver.lua"), str(ROOT / "policy.lua")],
    }
    assert oracle("0111000") == "0001110\n"
    traces = list(TRACES.items())
    for name in sys.argv[3:]:
        path = Path(name)
        levels = "".join(path.read_text(encoding="ascii").splitlines())
        if not levels or set(levels) - {"0", "1"}:
            raise ValueError(f"{path}: expected a nonempty 0/1 sample sequence")
        traces.append((str(path), levels))
    for name, levels in traces:
        expected = oracle(levels)
        for mode, command in commands.items():
            result = subprocess.run(command, input=levels + "\n", text=True,
                                    capture_output=True, check=True, timeout=10).stdout
            if result != expected:
                raise ValueError(f"{mode}, {name}: expected {expected!r}, got {result!r}")
    print(f"All three modes matched every sample of {len(traces)} debounce traces.")


if __name__ == "__main__":
    main()
