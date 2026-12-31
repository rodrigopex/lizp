"""Two independent extractors for the sensor fixture's restricted C subset."""
import json
import re
import subprocess
from pathlib import Path

from elftools.elf.elffile import ELFFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SYMBOLS = ("sensor_read", "alarm_activate", "current_sample", "factory_calibration",
           "sensor_ready", "sensor_calibrate")
CONSTANTS = ("SENSOR_COUNT", "SENSOR_LIMIT")
TARGET = ["-mcpu=cortex-m3", "-mthumb", "-ffreestanding", "-std=c11", "-Werror"]


class SDK:
    """No PATH search or fallback to Apple Clang. Support the SDK 1.x layout."""

    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        if not (self.root / "cmake/Zephyr-sdkConfig.cmake").is_file():
            raise ValueError(f"not a Zephyr SDK: {self.root}")
        self.version = (self.root / "sdk_version").read_text().strip()
        if not self.version.startswith("1."):
            raise ValueError(f"expected Zephyr SDK 1.x, got {self.version}")
        self.clang = self.tool("llvm/bin/clang")
        self.gcc = self.tool("gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gcc")

    def tool(self, relative):
        p = (self.root / relative).resolve()
        if not p.is_relative_to(self.root) or not p.is_file():
            raise ValueError(f"required Zephyr SDK tool missing or outside SDK: {relative}")
        return p


def probe_source(targeted):
    lines = ['#include "sensor.h"']
    # Request constant-expression evaluation, not textual macro substitution.
    values = {c: c for c in CONSTANTS}
    values.update(enum_bytes="sizeof(enum sensor_status)", sample_bytes="sizeof(struct sensor_sample)",
                  alignment="_Alignof(struct sensor_sample)",
                  payload_offset="__builtin_offsetof(struct sensor_sample, payload)")
    entries = ", ".join(f"probe_{k} = {v}" for k, v in values.items())
    lines.append(f"enum probe_values {{ {entries} }} probe_values;")
    if targeted:
        lines.extend(f"__typeof__(&{name}) expose_{name};" for name in SYMBOLS)
    return "\n".join(lines) + "\n"


def model(types, symbols, values, selected, constants):
    if set(symbols) != set(selected):
        raise ValueError(f"unexpected or missing declarations: {set(selected) ^ set(symbols)}")
    return ({"types": types, "symbols": symbols,
             "constants": {key: values[key] for key in constants}},
            {key: value for key, value in values.items() if key not in constants})


def clang_model(tree, *, selected=SYMBOLS, constants=CONSTANTS, opaque=()):
    nodes = tree["inner"]
    aliases = {n["name"]: n["type"]["qualType"] for n in nodes if n["kind"] == "TypedefDecl"}
    records = {n["tagUsed"] + " " + n["name"]: n for n in nodes
               if n["kind"] == "RecordDecl" and n.get("name")}
    enums = {"enum " + n["name"]: n for n in nodes if n["kind"] == "EnumDecl" and n.get("name")}
    types = {}

    def enumeration(node):
        members = {}
        value = -1
        for child in node["inner"]:
            if child["kind"] != "EnumConstantDecl":
                raise ValueError("unsupported enum attribute")
            if child.get("inner"):
                expr, = child["inner"]
                if expr["kind"] == "ImplicitCastExpr":
                    expr, = expr["inner"]
                if expr["kind"] != "ConstantExpr":
                    raise ValueError("expected a compiler-evaluated integer")
                value = int(expr["value"])
            else:
                value += 1
            members[child["name"]] = value
        return members

    def record(node):
        if not node.get("completeDefinition"):
            return ["opaque"]
        fields = [node["tagUsed"]]
        nested = None
        for child in node["inner"]:
            if child["kind"] == "FullComment":
                continue
            if child["kind"] == "RecordDecl" and not child.get("name") and nested is None:
                nested = record(child)
                continue
            if child["kind"] != "FieldDecl" or child.get("isBitfield") or not child.get("name"):
                raise ValueError("unsupported C field or attribute")
            spelling = child["type"]["qualType"]
            if spelling not in aliases and spelling.isidentifier():
                spelling = child["type"].get("desugaredQualType", spelling)
            if nested is not None and not spelling.startswith(nested[0] + " (unnamed "):
                raise ValueError("unsupported nested declarator")
            fields.append([child["name"], nested or resolve(spelling)])
            nested = None
        if nested is not None:
            raise ValueError("unbound anonymous type")
        return fields

    def resolve(t):
        if t.endswith("*"):
            return ["*", resolve(t[:-1].strip())]
        if t.startswith("const "):
            return ["const", resolve(t[6:])]
        if m := re.fullmatch(r"(\w+)\[(\d+)\]", t):
            return ["array", resolve(m[1]), int(m[2])]
        if m := re.fullmatch(r"(u?)int(8|16|32)_t", t):
            return ("u" if m[1] else "i") + m[2]
        scalar = {"_Bool": "bool", "bool": "bool", "float": "f32", "void": "void",
                  "unsigned char": "u8", "unsigned short": "u16"}
        if t in scalar:
            return scalar[t]
        if t in aliases:
            return resolve(aliases[t])
        if t in opaque:
            types[t] = ["opaque"]
        if t in records and t not in types:
            types[t] = None  # reserve name before following a recursive pointer
            types[t] = record(records[t])
        if t in enums:
            types[t] = ["enum", *map(list, enumeration(enums[t]).items())]
        if t not in types:
            raise ValueError(f"unsupported Clang type: {t}")
        return t

    symbols = {}
    for node in nodes:
        name = node.get("name")
        if name not in selected:
            continue
        spelling = node["type"]["qualType"]
        if node["kind"] == "FunctionDecl" and not node.get("variadic"):
            args = [resolve(c["type"]["qualType"]) for c in node.get("inner", [])
                    if c["kind"] == "ParmVarDecl"]
            symbols[name] = ["function", args, resolve(spelling.split(" (")[0])]
        elif node["kind"] == "VarDecl":
            symbols[name] = resolve(spelling)
        else:
            raise ValueError(f"unsupported declaration: {name}")
    values = enumeration(enums["enum probe_values"])
    return model(types, symbols, {k.removeprefix("probe_"): v for k, v in values.items()},
                 selected, constants)


def dwarf_model(unit, *, selected=SYMBOLS, constants=CONSTANTS, opaque=()):
    types = {}
    symbols, values = {}, {}

    def name(die):
        attr = die.attributes.get("DW_AT_name")
        return attr.value.decode() if attr else ""

    def target(die):
        return resolve(die.get_DIE_from_attribute("DW_AT_type")) if "DW_AT_type" in die.attributes else "void"

    def resolve(die):
        tag = die.tag.removeprefix("DW_TAG_")
        if tag == "typedef":
            return target(die)
        if tag == "base_type":
            encoding = die.attributes["DW_AT_encoding"].value
            if encoding == 2:
                return "bool"
            prefix = {4: "f", 5: "i", 6: "i", 7: "u", 8: "u"}[encoding]
            return prefix + str(8 * die.attributes["DW_AT_byte_size"].value)
        if tag in ("const_type", "pointer_type"):
            return ["const" if tag == "const_type" else "*", target(die)]
        children = list(die.iter_children())
        if tag == "array_type":
            bound, = children
            return ["array", target(die), bound.attributes["DW_AT_upper_bound"].value + 1]
        if tag == "subroutine_type":
            if any(c.tag != "DW_TAG_formal_parameter" for c in children):
                raise ValueError("unsupported DWARF function")
            return ["function", [target(c) for c in children], target(die)]
        if tag == "enumeration_type":
            kind = "enum"
        elif tag in ("structure_type", "union_type"):
            kind = "struct" if tag == "structure_type" else "union"
        else:
            raise ValueError(f"unsupported DWARF type: {tag}")
        key = f"{kind} {name(die)}" if name(die) else None
        if key in opaque:
            types[key] = ["opaque"]
        if key in types:
            return key
        if key:
            types[key] = None
        description = ["opaque"] if "DW_AT_declaration" in die.attributes else [kind]
        for child in children:
            if "DW_AT_bit_size" in child.attributes or not name(child):
                raise ValueError("unsupported DWARF field")
            value = child.attributes["DW_AT_const_value"].value if kind == "enum" else target(child)
            description.append([name(child), value])
        if not key:
            return description
        types[key] = description
        return key

    for die in unit.iter_DIEs():
        if die.tag == "DW_TAG_variable" and name(die).startswith("expose_"):
            marker, typ = target(die)
            if marker != "*":
                raise ValueError("expected address probe")
            symbols[name(die)[7:]] = typ
        if die.tag == "DW_TAG_enumeration_type" and name(die) == "probe_values":
            values = {name(c).removeprefix("probe_"): c.attributes["DW_AT_const_value"].value
                      for c in die.iter_children()}
    return model(types, symbols, values, selected, constants)


def extract(sdk, backend, directory, flags, *, plain=False):
    source = '#include "sensor.h"\n' if plain else probe_source(backend == "dwarf")
    unit = directory / f"{backend}{'-plain' if plain else ''}.c"
    unit.write_text(source)
    options = [*TARGET, *flags, "-I", directory]
    if backend == "clang":
        artifact = unit.with_suffix(".json")
        with artifact.open("wb") as output:
            subprocess.run([sdk.clang, "--target=arm-none-eabi", *options, "-Xclang",
                            "-ast-dump=json", "-fsyntax-only", unit], stdout=output, check=True)
        tree = json.loads(artifact.read_bytes())
        if plain:
            return sorted(set(SYMBOLS) & {n.get("name") for n in tree["inner"]})
        return clang_model(tree)
    artifact = unit.with_suffix(".o")
    subprocess.run([sdk.gcc, *options, "-gdwarf-4", "-c", unit, "-o", artifact], check=True)
    with artifact.open("rb") as stream:
        elf = ELFFile(stream)
        if elf["e_machine"] != "EM_ARM":
            raise ValueError("expected ARM probe")
        cu, = elf.get_dwarf_info().iter_CUs()
        if plain:
            return sorted({attr.value.decode() for die in cu.iter_DIEs()
                           if (attr := die.attributes.get("DW_AT_name"))} & set(SYMBOLS))
        return dwarf_model(cu)
