"""Command line and canonical wire format."""

import argparse
import json
from pathlib import Path
import sys

from builtins_tier import expand
from programmable import normalize_fresh, programmable
from syntax import PREFIXES, read
from templates import MACRO_PREFIXES, template


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tier", choices=("builtins", "templates", "programmable"),
                        required=True)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    define = {"builtins": None, "templates": template, "programmable": programmable}
    try:
        forms = read(args.file.read_text(encoding="utf-8"), PREFIXES | MACRO_PREFIXES)
        core = expand(forms, define[args.tier])
        print(json.dumps(normalize_fresh(core), separators=(",", ":"), ensure_ascii=True))
    except (OSError, ValueError, RecursionError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
