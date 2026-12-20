"""Export the same fixed inputs used by the host replay."""

from pathlib import Path
import sys

from check import TRACES

out = Path(sys.argv[1])
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text("".join(f'    "{levels}",\n' for levels in TRACES.values()), encoding="ascii")
