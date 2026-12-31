"""Render the discovered interface and bind only firmware-approved operations."""
import json
import sys
from discover import ROOT, HERE

sys.path.insert(0, str(ROOT))
from frontends.lizp.reader import read
from frontends.lizp.vm_build import build_access, build_vm


SCALARS = {"u8": "uint8_t", "u16": "uint16_t", "i16": "int16_t", "u32": "uint32_t", "i32": "int32_t",
           "f32": "float", "bool": "bool", "void": "void"}


def lizp_name(s):
    return s.split()[-1].replace("_", "-").lower()


def lizp_type(t, external=None, indent=4, aliases=None):
    if isinstance(t, str):
        return (aliases or {}).get(t, lizp_name(t))
    kind, *args = t
    if kind == "array":
        return f"(array {lizp_type(args[0], aliases=aliases)} ({args[1]}))"
    if kind in ("*", "const"):
        return f"({kind} {lizp_type(args[0], aliases=aliases)})"
    if kind == "function":
        params, result = args
        signature = " ".join(f"(arg{i} {lizp_type(p, aliases=aliases)})" for i, p in enumerate(params))
        return f'(function ({signature}) {lizp_type(result, aliases=aliases)} :c-name "{external}")'
    members = []
    for field, value in args:
        name = lizp_name(field)
        mapping = f' :c-name "{field}"' if name != field else ""
        typ = "" if kind == "enum" else " " + lizp_type(value, indent=indent + 2, aliases=aliases)
        members.append(f"({name}{typ}{mapping})")
    mapping = f' :c-name "{external}"' if external else ""
    return f"({kind}{mapping}" + "".join("\n" + " " * indent + m for m in members) + ")"


def declarations(api, aliases=None):
    def local(name):
        return (aliases or {}).get(name, lizp_name(name))

    rows = [";; Discovery catalog only. See trait.lizp for the approved scalar ABI."]
    for name, description in sorted(api["types"].items()):
        rows.append(f"(defctype {local(name)}\n  {lizp_type(description, name, aliases=aliases)})")
    for name, desc in sorted(api["symbols"].items()):
        if isinstance(desc, list) and desc[0] == "function":
            binding = lizp_type(desc, name, aliases=aliases)
        elif isinstance(desc, list) and desc[0] == "const":
            binding = f'(constant {lizp_type(desc[1], aliases=aliases)} :c-name "{name}")'
        else:
            binding = f'(variable {lizp_type(desc, aliases=aliases)} :c-name "{name}")'
        rows.append(f"(defextern {local(name)}\n  {binding})")
    for name in sorted(api["constants"]):
        rows.append(f'(defextern {local(name)} (constant i32 :c-name "{name}"))')
    return "\n\n".join(rows) + "\n"


def c_type(t):
    if isinstance(t, str):
        return SCALARS.get(t, t)
    if t[0] == "const":
        return "const " + c_type(t[1])
    if t[0] == "*":
        return c_type(t[1]) + " *"
    raise ValueError(f"unsupported C type {t}")


def checks(api):
    """Independently compile type witnesses for the extracted fixture."""
    def check(expr, typ):
        return f'_Static_assert(_Generic(&({expr}), {typ}: 1, default: 0), "{expr}");'

    def members(base, desc):
        for name, t in desc[1:]:
            path = f"{base}.{name}"
            if isinstance(t, list) and t[0] in ("struct", "union"):
                yield from members(path, t)
            elif isinstance(t, list) and t[0] == "array":
                yield check(path, f"{c_type(t[1])} (*)[{t[2]}]")
            else:
                yield check(path, c_type(t) + " *")

    for name, desc in sorted(api["types"].items()):
        if desc[0] == "enum":
            for label, value in desc[1:]:
                yield f'_Static_assert({label} == {value}, "{label}");'
        elif desc[0] == "struct":
            yield from members(f"(*({name} *)0)", desc)
    for name, t in sorted(api["symbols"].items()):
        if isinstance(t, list) and t[0] == "function":
            params = ", ".join(map(c_type, t[1])) or "void"
            yield check(name, f"{c_type(t[2])} (*)({params})")
        else:
            yield check(name, c_type(t) + " *")
    for name, value in sorted(api["constants"].items()):
        yield f'_Static_assert({name} == {value}, "{name}");'


def sensor_checks(abi):
    yield f'_Static_assert(sizeof(struct sensor_sample) == {abi["sample_bytes"]}, "sample size");'
    yield f'_Static_assert(sizeof(enum sensor_status) == {abi["enum_bytes"]}, "enum size");'
    yield f'_Static_assert(_Alignof(struct sensor_sample) == {abi["alignment"]}, "sample alignment");'
    yield f'_Static_assert(offsetof(struct sensor_sample, payload) == {abi["payload_offset"]}, "payload");'


def generate(out, api, abi):
    # The allowlist, effects, stable IDs and pointer lifetime are firmware
    # decisions. No other discovered function receives an adapter.
    symbols = api["symbols"]
    fields = dict(api["types"][symbols["current_sample"]][1:])
    bindings = []

    def bind(identity, name, result, params, expr):
        if any(t not in ("u32", "i32", "bool") for t in params + [result] if t != "void"):
            raise ValueError("unsupported scalar ABI")
        args = ["void *user"] + [f"{c_type(t)} arg{i}" for i, t in enumerate(params)]
        bindings.append({"id": identity, "name": name, "args": params, "result": result,
                         "effects": "nonblocking", "expr": expr,
                         "prototype": f"{c_type(result)} lizp_op_{identity}({', '.join(args)})"})

    def function(identity, lizp, name, bound=None):
        _, args, result = symbols[name]
        actual = []
        if bound:
            if args[0] != ["*", symbols[bound]]:
                raise ValueError("incompatible object binding")
            actual.append("&" + bound)
            args = args[1:]
        actual.extend(f"arg{i}" for i in range(len(args)))
        bind(identity, lizp, result, args, f"{name}({', '.join(actual)})")

    function(1, "sensor.read", "sensor_read", "current_sample")
    bind(2, "sample.valid", fields["valid"], [], "current_sample.valid")
    bind(3, "sample.temperature", fields["temperature"], [], "current_sample.temperature")
    bind(4, "sensor.limit", "i32", [], "SENSOR_LIMIT")
    function(5, "alarm.activate", "alarm_activate")

    catalog = declarations(api)
    read(catalog, "sensor.lizp")  # syntax only; defctype is still experimental
    (out / "sensor.lizp").write_text(catalog)
    manifest = {"format": "sensor-experiment-1", "interface": 9701, "target": "cortex-m3",
                "libraries": ["std"], "catalog": api, "layout": abi, "grants": bindings}
    (out / "sensor.manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
    header = ['#pragma once', '#include <stddef.h>', '#include "sensor.h"', *checks(api), *sensor_checks(abi)]
    source = ['#include "sensor_bindings.h"']
    trait = [f"(vm-trait monitoring :id {manifest['interface']} :input u32 :result u32 "
             f":libraries ({' '.join(manifest['libraries'])})"]
    for b in bindings:
        header.append(b["prototype"] + ";")
        prefix = "" if b["result"] == "void" else "return "
        source.extend([b["prototype"], "{", "    (void)user;", f"    {prefix}{b['expr']};", "}"])
        trait.append(f'  (defnative {b["name"]} :id {b["id"]} :args ({" ".join(b["args"])}) '
                     f':returns {b["result"]} :effects {b["effects"]} '
                     f':binding adapter :c-function lizp_op_{b["id"]})')
    (out / "sensor_bindings.h").write_text("\n".join(header) + "\n")
    (out / "sensor_bindings.c").write_text("\n".join(source) + "\n")
    (out / "trait.lizp").write_text("\n".join(trait) + ")\n")
    machine = HERE / "machine.lizp"
    build_vm(machine, out, declarations="sensor_bindings.h", trait_path=out / "trait.lizp",
             behavior_source=HERE / "policy.lizp")
    build_access([machine], out)
