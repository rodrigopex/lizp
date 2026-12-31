"""Compile a portable behavior using only an exported scalar manifest."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from contract import load


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("source", type=Path)
    parser.add_argument("-o", type=Path, required=True)
    parser.add_argument("--json", type=Path, help="optional inspection copy of the manifest")
    args = parser.parse_args()
    try:
        paths = [args.manifest, args.source, args.o] + ([args.json] if args.json else [])
        if len({p.resolve() for p in paths}) != len(paths):
            raise ValueError("use distinct inputs and outputs")
        contract = load(args.manifest)
        package, warnings = contract.compile(args.source)
        for warning in warnings:
            print(warning, file=sys.stderr)
        if args.json:
            args.json.write_text(json.dumps(asdict(contract), indent=2, sort_keys=True) + "\n")
        args.o.write_bytes(package.data)
        print(json.dumps(asdict(package.report), sort_keys=True))
    except (ValueError, OSError) as exc:
        parser.exit(1, f"error: {exc}\n")


if __name__ == "__main__":
    main()
