"""Generate this board's reviewed adapters from verified Zephyr imports."""
import argparse
import json
from pathlib import Path
import resource
import statistics
import subprocess
import sys

from imports import HERE, parse
from scan import WITNESSES, scan
from discover import SDK
from generate import checks, declarations
from frontends.lizp.reader import read
from frontends.lizp.vm_build import build_access, build_vm


def require_match(left, right):
    if left != right:
        raise ValueError(f"refusing to generate: interface or layout mismatch\n{left}\n{right}")


def render(out, items, api, layout):
    aliases = {key: item.local for key, item in items.items()}
    catalog = declarations(api, aliases)
    read(catalog, "board.lizp")
    # No dynamic calls or automatic grants. The application chooses the exact
    # function/object pairs and context, not the import file or package.
    grants = [
        (1, "device_is_ready", "bool", "device_is_ready(board_pin.port)"),
        (2, "gpio_is_ready_dt", "bool", "gpio_is_ready_dt(&board_pin)"),
        (3, "zbus_chan_msg_size", "u32", "zbus_chan_msg_size(&event_chan)"),
        (4, "BOARD_BAUD", "u32", "BOARD_BAUD"),
    ]
    header = ['#pragma once', '#include <stddef.h>', '#include "board_api.h"', *checks(api)]
    for key, expression in WITNESSES.items():
        header.append(f'_Static_assert({expression} == {layout[key]}, "{key}");')
    source = ['#include "bindings.h"']
    trait = ["(vm-trait board :id 9801 :input u32 :result u32 :libraries (std)"]
    exports = []
    for number, symbol, result, expr in grants:
        name = aliases[symbol]
        c_result = "uint32_t" if result == "u32" else "bool"
        prototype = f"{c_result} board_call_{number}(void *user)"
        header.append(prototype + ";")
        source.extend([prototype, "{", "    (void)user;", f"    return {expr};", "}"])
        trait.append(f"  (defnative {name} :id {number} :args () :returns {result} "
                     f":effects nonblocking :binding adapter :c-function board_call_{number})")
        exports.append({"id": number, "name": name, "returns": result, "expression": expr,
                        "effects": "nonblocking"})
    manifest = {"format": "zephyr-discovery-1", "interface": 9801, "libraries": ["std"],
                "catalog": api, "layout": layout, "aliases": aliases, "grants": exports}
    (out / "board.manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    (out / "board.lizp").write_text(catalog)
    (out / "bindings.h").write_text("\n".join(header) + "\n")
    (out / "bindings.c").write_text("\n".join(source) + "\n")
    (out / "trait.lizp").write_text("\n".join(trait) + ")\n")
    machine = HERE / "machine.lizp"
    build_vm(machine, out, declarations="bindings.h", trait_path=out / "trait.lizp",
             behavior_source=HERE / "policy.lizp")
    build_access([machine], out)


def benchmark(sdk, build, items, mode, enum_bytes):
    times = []
    previous = None
    for _ in range(3):
        api, layout, stats = scan(sdk, build, items, mode, enum_bytes, measurement=True)
        if previous:
            require_match(previous, (api, layout))
        previous = api, layout
        times.append(stats["ms"])
    unit = 1024 if sys.platform == "darwin" else 1
    stats.update(ms=statistics.median(times),
                 worker_KiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // unit,
                 child_KiB=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss // unit)
    print(json.dumps([api, layout, stats]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--worker", choices=("dwarf", "filtered", "full"), help=argparse.SUPPRESS)
    parser.add_argument("--enum-bytes", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    sdk = SDK(args.sdk)
    build = args.build.resolve()
    path = HERE / "imports.lizp"
    items = parse(path.read_text(), path)
    if args.worker:
        benchmark(sdk, build, items, args.worker, args.enum_bytes)
    elif args.compare:
        reference = None
        for mode in ("dwarf", "filtered", "full"):
            cmd = [sys.executable, "-B", __file__, build, "--sdk", sdk.root, "--worker", mode]
            if reference:
                cmd.extend(["--enum-bytes", str(reference[1]["enum_bytes"])])
            api, layout, stats = json.loads(subprocess.check_output(cmd))
            if reference:
                require_match(reference, (api, layout))
            reference = api, layout
            print(mode, stats)
        print("matched:", layout)
    else:
        target, abi, _ = scan(sdk, build, items, "dwarf")
        api, layout, stats = scan(sdk, build, items, "filtered", abi["enum_bytes"])
        require_match((target, abi), (api, layout))
        render(build / "interface", items, api, layout)
        print(f"SDK {sdk.version}: verified {len(items)} imports, {stats['bytes']} AST bytes")


if __name__ == "__main__":
    main()
