"""Stage ordered Lizp fragments and generate a standalone static C header."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from frontends.lizp.static_compose import build, configure_output_dir
from frontends.lizp.macros import MACRO_TIERS
from frontends.lizp.static_prelude import PreludeOptions, add_prelude_options, revision_valid


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--kconfig", type=Path, action="append", default=[],
                        help="resolved Kconfig snapshot for this composition")
    parser.add_argument("--tier", choices=MACRO_TIERS, default="builtins",
                        help="macro tier for this composition")
    add_prelude_options(parser)
    parser.add_argument("--check-paths", action="store_true",
                        help="print the physical output directory as JSON without building")
    parser.add_argument("--previous", action="append", default=[], type=json.loads,
                        help="registered composition record for configure-time path checking")
    parser.add_argument("--zephyr-entry", action="store_true",
                        help="preflight a Zephyr-produced snapshot and the final source as entry")
    parser.add_argument("--protect", type=Path, action="append", default=[],
                        help="declared ordinary Lizp command input or output to protect")
    parser.add_argument("sources", nargs="+", metavar="SOURCE")
    args = parser.parse_args(argv)
    if len(args.kconfig) > 1:
        parser.error("--kconfig may be given only once")
    if args.prelude_revision is not None and not revision_valid(args.prelude_revision):
        parser.error("--prelude-revision requires a lowercase SHA-256 digest")
    kconfig = next(iter(args.kconfig), None)
    if args.zephyr_entry and (not args.check_paths or kconfig is None):
        parser.error("--zephyr-entry requires --check-paths and --kconfig")
    if args.protect and not args.zephyr_entry:
        parser.error("--protect requires --zephyr-entry")
    try:
        if args.check_paths:
            used_dirs = [Path(record["out_dir"]) for record in args.previous]
            used_sources = [source for record in args.previous for source in record["sources"]]
            used_kconfigs = [record["kconfig"] for record in args.previous if "kconfig" in record]
            resolved = configure_output_dir(args.sources, args.out_dir, used_dirs, used_sources,
                                            kconfig=kconfig, used_kconfigs=used_kconfigs,
                                            zephyr_entry=args.zephyr_entry,
                                            protected_paths=args.protect)
            print(json.dumps(str(resolved)))
            return 0
        warnings = build(args.sources, args.out_dir, kconfig=kconfig, tier=args.tier,
                         prelude=PreludeOptions(not args.no_prelude, args.prelude_revision))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
