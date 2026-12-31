"""Emit fixture properties and lists, or the stock per-machine C control."""
import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from frontends.lizp.native_build import source_overrides
from frontends.lizp.reader import ListNode, Literal, Symbol, read
from frontends.lizp.trait_build import compile_trait_behavior, read_trait
from frontends.lizp.vm_build import analyze_vm, machine_symbol, read_machine


SOURCES = {"counter": "behaviors.lizp", "echo": "identity.lizp", "reading": "measure.lizp"}


def options(text, node, *, auto_init=True):
    """Strip only the trial lifecycle options; let lizpc validate everything else."""
    if not isinstance(node, ListNode) or len(node.items) < 4 or len(node.items) % 2:
        raise ValueError("expected vm with keyword options")
    fields, remove = {}, []
    for key, value in zip(node.items[2::2], node.items[3::2]):
        if not isinstance(key, Symbol) or key.name in fields:
            raise ValueError("invalid or duplicate VM option")
        fields[key.name] = value
        if key.name in (":deferred-init", ":init-priority"):
            remove.append((key.span.start, value.span.end))
    priority = fields.get(":init-priority")
    deferred = fields.get(":deferred-init")
    if deferred and not (isinstance(deferred, Literal) and type(deferred.value) is bool):
        raise ValueError(":deferred-init expects t or nil")
    manual = bool(deferred and deferred.value)
    if priority:
        if manual:
            raise ValueError("deferred machine cannot have an initialization priority")
        if not auto_init:
            raise ValueError(":init-priority needs platform auto-initialization")
        if not isinstance(priority, Literal) or type(priority.value) is not int or not 0 <= priority.value <= 999:
            raise ValueError(":init-priority expects an integer in 0..999")
    trait = fields.get(":implements")
    if not isinstance(trait, Symbol) or trait.name not in SOURCES:
        raise ValueError("unknown fixture trait")
    # Work backwards so the reader's original character positions remain valid.
    cleaned = text[:node.span.end]
    for start, end in reversed(remove):
        cleaned = cleaned[:start] + cleaned[end:]
    return (cleaned[node.span.start:], trait.name, fields.get(":preload"), manual,
            priority.value if priority else "CONFIG_LIZP_INIT_PRIORITY")


def generate(out, baseline=False, *, auto_init=True):
    out.mkdir(exist_ok=True, parents=True)
    vm_file = HERE / "machines.lizp"
    text = vm_file.read_text()
    machines, hooks, lines, behaviors = [], [], [], {}
    for form in read(text, str(vm_file)):
        cleaned, trait, preload, manual, priority = options(text, form, auto_init=auto_init)
        inputs = dict(trait_path=HERE / f"{trait}.lizp",
                      behavior_source=HERE / SOURCES[trait] if preload else None)
        with source_overrides({str(vm_file): cleaned}):
            machine = read_machine(vm_file, **inputs)
            n = machine.name
            if n in machines:
                raise ValueError(f"duplicate machine {n}")
            machines.append(n)
            if not manual:
                hooks.append(f"fn({n}, {priority})")
            if baseline:
                outputs, _ = analyze_vm(vm_file, declarations="natives.h", **inputs)
                for filename, content, encoding in outputs:
                    if filename.endswith((".c", ".h")):
                        (out / filename).write_text(content, encoding=encoding)
            prefix = f"#define LZ_VM_{n}_"
            lines.extend([f"{prefix}OBJECT {machine_symbol(n)}", f"{prefix}TRAIT {trait}",
                          f"{prefix}RUN lz_run_{'sample' if trait == 'reading' else 'u32'}",
                          f"{prefix}SEALED {int(machine.sealed)}",
                          f"{prefix}HAS_PRELOAD {int(machine.preload is not None)}"])
            if machine.preload:
                behaviors[preload.name] = machine.preload.data
                lines.append(f"{prefix}INITIAL LZ_BEHAVIOR_GET({preload.name})")
            else:
                lines.append(f"{prefix}INITIAL NULL")
            for key, size in machine.limits.items():
                prop = key[1:].upper().replace("-", "_")
                lines.append(f"{prefix}{prop} {size}")
                if prop in ("DATA_CELLS", "BINDING_SLOTS"):
                    lines.append(f"{prefix}HAS_{prop} {int(size != 0)}")

    counter = read_trait(HERE / "counter.lizp")
    behaviors["replace"] = compile_trait_behavior(HERE / "behaviors.lizp", counter,
                                                 behavior_name="replace")[0].data
    lines.append("#define LZ_FOREACH_VM(fn) " + " ".join(f"fn({n})" for n in machines))
    lines.append("#define LZ_FOREACH_AUTO_INIT_VM(fn) " + " ".join(hooks))
    lines.append("#define LZ_FOREACH_BEHAVIOR(fn) " + " ".join(f"fn({n})" for n in behaviors))
    payload = [f"#define LZ_BYTES_{n} " + ",".join(map(str, data)) for n, data in behaviors.items()]
    (out / "lz_payload.h").write_text("\n".join(payload) + "\n")
    (out / "lz_properties.h").write_text("\n".join(lines) + "\n")
    if not baseline:
        tables, populated = [], []
        for trait in SOURCES:
            manifest = read_trait(HERE / f"{trait}.lizp").manifest
            tables.append(f"#define LZ_ID_{trait} {manifest.interface_id}u")
            rows = []
            for desc in sorted(manifest.natives, key=lambda row: row.native.id):
                op = desc.native
                if desc.binding_kind != "frame" or not op.result:
                    raise ValueError("trial requires frame bindings with one result")
                types = ", ".join("BVM_LITERAL_" + t.name for t in (*op.args, op.result))
                rows.append(f"fn({op.id}u, {desc.symbol}, {op.effects.name}, {len(op.args)}, {types})")
            if rows:
                tables.append(f"#define LZ_ROWS_{trait}(fn) " + " \\\n    ".join(rows))
                populated.append(f"fn({trait})")
            tables.append(f"#define LZ_HAS_TABLE_{trait} {int(bool(rows))}")
        tables.append("#define LZ_FOREACH_TABLE(fn) " + " ".join(populated))
        (out / "lz_tables.h").write_text("\n".join(tables) + "\n")
    return machines


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--zephyr", choices=("auto", "manual"))
    args = parser.parse_args()
    generate(args.output, auto_init=args.zephyr != "manual")
