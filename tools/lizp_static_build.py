"""Stage ordered Lizp fragments and generate a standalone static C header."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from frontends.lizp.static_compose import build, configure_output_dir


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--check-paths", action="store_true",
                        help="print the physical output directory as JSON without building")
    parser.add_argument("--previous", action="append", default=[], type=json.loads,
                        help="registered composition record for configure-time path checking")
    parser.add_argument("sources", nargs="+", metavar="SOURCE")
    args = parser.parse_args(argv)
    try:
        if args.check_paths:
            used_dirs = [Path(record["out_dir"]) for record in args.previous]
            used_sources = [source for record in args.previous for source in record["sources"]]
            print(json.dumps(str(configure_output_dir(args.sources, args.out_dir, used_dirs, used_sources))))
            return 0
        warnings = build(args.sources, args.out_dir)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
