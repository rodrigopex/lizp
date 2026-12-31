"""Replay one trusted Zephyr compilation database entry, not a shell script."""
import json
from pathlib import Path
import re
import shlex
import subprocess
import time

from elftools.elf.elffile import ELFFile
from imports import HERE
from discover import clang_model, dwarf_model


def arguments(build, sdk):
    rows = json.loads((build / "compile_commands.json").read_text())
    row, = [r for r in rows if Path(r["file"]).resolve() == HERE / "probe.c"]
    command = row.get("arguments") or shlex.split(row["command"])
    if Path(command[0]).resolve() != sdk.gcc or Path(row["directory"]).resolve() != build:
        raise ValueError("expected the selected SDK's Arm GCC in the Zephyr build directory")
    if len(command) < 5 or command[-4] != "-o" or command[-2:] != ["-c", row["file"]]:
        raise ValueError("unexpected compiler invocation")
    gcc = command[1:-4]
    if "-mcpu=cortex-m3" not in gcc or "-mthumb" not in gcc or "-imacros" not in gcc:
        raise ValueError("expected configured Cortex-M3 and Zephyr macros")
    # Keep includes, target, defines and generated configuration. Drop only
    # known GCC code-generation, diagnostics and specs switches for Clang.
    omit = {"-fno-printf-return-value", "-mfp16-format=ieee", "-fno-reorder-functions",
            "--param=min-pagesize=0", "-fno-defer-pop", "-specs=picolibc.specs",
            "-fdiagnostics-color=always", "-fshort-enums", "-fno-short-enums"}
    sysroot, = [Path(s.split("=", 1)[1]) for s in gcc if s.startswith("--sysroot=")]
    clang = ["--target=arm-none-eabi", *(s for s in gcc if s not in omit),
             "-isystem", sysroot / "sys-include"]
    return gcc, clang


WITNESSES = {
    "device_size": "sizeof(struct device)",
    "gpio_size": "sizeof(struct gpio_dt_spec)",
    "gpio_flags": "__builtin_offsetof(struct gpio_dt_spec, dt_flags)",
    "channel_size": "sizeof(struct zbus_channel)",
    "message_offset": "__builtin_offsetof(struct zbus_channel, message_size)",
    "name_enabled": "IS_ENABLED(CONFIG_ZBUS_CHANNEL_NAME)",
}


def source(items, gcc):
    # Probe names immediately after their include. A declaration may also be
    # visible through a preceding or transitive include in this one C unit.
    lines = []
    values = {}
    for header in dict.fromkeys(item.header for item in items.values()):
        lines.append(f'#include "{header}"')
        for item in items.values():
            if item.header != header:
                continue
            name = item.original
            if item.kind == "constant":
                values[name] = name
            elif item.kind in ("function", "variable"):
                lines.append(f"__typeof__(&{name}) expose_{name};" if gcc else
                             f"typedef __typeof__({name}) probe_{name};")
    lines.append("enum tiny { TINY_ZERO, TINY_ONE };")
    values.update(enum_bytes="sizeof(enum tiny)", **WITNESSES)
    expressions = ", ".join(f"probe_{k} = {v}" for k, v in values.items())
    lines.append(f"enum probe_values {{ {expressions} }} probe_values;")
    return "\n".join(lines) + "\n"


def selected(items):
    return {
        "selected": [k for k, v in items.items() if v.kind in ("function", "variable")],
        "opaque": [k for k, v in items.items() if v.kind == "opaque"],
        "constants": [k for k, v in items.items() if v.kind == "constant"],
    }


def probe_declaration(node):
    """Normalize filtered typeof probes to the same inputs as a full AST."""
    name = node["name"].removeprefix("probe_")
    typ = node["inner"][0]["inner"][-1]
    if typ["kind"] != "FunctionProtoType":
        return {"kind": "VarDecl", "name": name, "type": typ["type"]}
    return {"kind": "FunctionDecl", "name": name, "type": typ["type"],
            "variadic": typ.get("variadic", False),
            "inner": [{"kind": "ParmVarDecl", "type": child["type"]}
                      for child in typ["inner"][1:]]}


def scan(sdk, build, items, mode, enum_bytes=None, *, measurement=False):
    out = build / ("measurement" if measurement else "interface")
    out.mkdir(exist_ok=True)
    gcc, clang = arguments(build, sdk)
    args = selected(items)
    unit = out / f"{mode}.c"
    unit.write_text(source(items, mode == "dwarf"))
    start = time.perf_counter()
    if mode == "dwarf":
        artifact = unit.with_suffix(".o")
        subprocess.run([sdk.gcc, *gcc, "-gdwarf-4", "-MD", "-MF", out / "headers.d",
                        "-MT", out / "bindings.c", "-c", unit, "-o", artifact],
                       cwd=build, check=True)
        with artifact.open("rb") as stream:
            cu, = ELFFile(stream).get_dwarf_info().iter_CUs()
            api, layout = dwarf_model(cu, **args)
        size = artifact.stat().st_size
        count = None
    else:
        if enum_bytes not in (1, 4):
            raise ValueError("unrecognized target enum policy")
        clang.append("-fshort-enums" if enum_bytes == 1 else "-fno-short-enums")
        command = [sdk.clang, *clang, "-fsyntax-only", "-Xclang", "-ast-dump=json"]
        nodes, size = [], 0
        filters = [None] if mode == "full" else ["probe_"] + [
            i.original for i in items.values() if i.kind == "struct"]
        for query in filters:
            flags = [] if query is None else ["-Xclang", f"-ast-dump-filter={query}"]
            result = subprocess.check_output([*command, *flags, unit], cwd=build)
            size += len(result)
            if query is None:
                nodes = json.loads(result)["inner"]
                del result
                continue
            # Clang returns a sequence of standalone JSON documents for a filter.
            text = result.decode()
            next_object = re.compile(r"\S")
            decoder = json.JSONDecoder()
            probes = {"probe_" + name for name in args["selected"]}
            pos = 0
            while match := next_object.search(text, pos):
                node, pos = decoder.raw_decode(text, match.start())
                if node.get("name") == query and node["kind"] == "RecordDecl":
                    nodes.append(node)
                elif node.get("name") == "probe_values" and node["kind"] == "EnumDecl":
                    nodes.append(node)
                elif node["kind"] == "TypedefDecl" and node["name"] in probes:
                    nodes.append(probe_declaration(node))
        count = len(nodes)
        api, layout = clang_model({"inner": nodes}, **args)
    elapsed = round((time.perf_counter() - start) * 1000, 2)
    for key, item in items.items():
        if item.kind in ("opaque", "struct"):
            if api["types"].get(key, [None])[0] != item.kind:
                raise ValueError(f"missing or incompatible type {key}")
        elif item.kind in ("variable", "function"):
            value = api["symbols"][key]
            if (isinstance(value, list) and value[0] == "function") != (item.kind == "function"):
                raise ValueError(f"wrong import kind for {key}")
    return api, layout, {"ms": elapsed, "bytes": size, "nodes": count}
