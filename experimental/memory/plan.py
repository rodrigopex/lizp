"""Compute word requirements from actual packages. Let C size ABI-dependent storage."""
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from frontends.lizp.native_build import _uint, source_overrides
from frontends.lizp.reader import Literal, ListNode, Symbol, read
from frontends.lizp.trait_build import _name, _options, compile_trait_behavior, read_trait


@dataclass(frozen=True)
class Needs:
    stack: int
    data: int
    scratch: int
    bindings: int
    fuel: int

    @classmethod
    def of(cls, package):
        r = package.report
        return cls(r.stack_cells, r.data_cells, r.verifier_scratch_bytes,
                   r.binding_slots, r.entries[0].fuel)

    @property
    def run(self):
        return self.stack + self.data

    @property
    def verify(self):
        return (self.scratch + 3) // 4


def peak(old, new):
    """Words for a single transition, including live scalar input or result."""
    live = old.data + 1 if old else 0
    return max(new.run, live + new.verify)


@dataclass(frozen=True)
class Plan:
    name: str
    preload: str | None
    sealed: bool
    memory: int | None
    fuel: int
    bindings: int
    stack: int
    data: int
    scratch: int
    pool: int
    execution: int

    @property
    def fixed(self):
        return self.stack + self.data + (self.scratch + 3) // 4


def plan(node, known, trait):
    match node:
        case ListNode((Symbol("vm"), Symbol(name), *items)) if re.fullmatch("[a-z][a-z0-9_]*", name):
            pass
        case _:
            raise ValueError("expected a named vm")
    fields, children = _options(items, {":implements", ":preload", ":memory", ":fuel", ":sealed"},
                                {":implements"}, node)
    if children or _name(fields[":implements"], "trait") != trait.name:
        raise ValueError("expected the supplied trait and VM options only")
    sealed = False
    if ":sealed" in fields:
        flag = fields[":sealed"]
        if not isinstance(flag, Literal) or type(flag.value) is not bool:
            raise ValueError("expected :sealed t or nil")
        sealed = flag.value
    memory = _uint(fields[":memory"], 0x7fffffff, ":memory", 1) if ":memory" in fields else None
    preload = _name(fields[":preload"], "preload") if ":preload" in fields else None
    if preload and preload not in known:
        raise ValueError("unknown preload")
    if sealed and not preload:
        raise ValueError("sealed machine requires a preload")
    if not known and memory is None:
        raise ValueError("no known behavior: supply :memory")
    if not sealed and ":fuel" not in fields:
        raise ValueError("replaceable machine requires :fuel")
    fuel = _uint(fields[":fuel"], 65535, ":fuel", 1) if ":fuel" in fields else known[preload].fuel
    if preload and known[preload].fuel > fuel:
        raise ValueError("preload exceeds fuel")

    # An explicit budget promises the preload, not every embedded alternative.
    # For automatic sizing, cover the full set of fuel-compatible transitions.
    scope = [known[preload]] if sealed else [n for n in known.values() if n.fuel <= fuel]
    if not scope and memory is None:
        raise ValueError("no known behavior fits :fuel")
    stack = max((n.stack for n in scope), default=1)
    data = max((n.data for n in scope), default=0)
    scratch = max((n.scratch for n in scope), default=8)
    bindings = known[preload].bindings if sealed else len(trait.manifest.natives)
    if memory is None:
        live = 0 if sealed else data + 1
        pool = max(max(n.run for n in scope), live + (scratch + 3) // 4)
    else:
        pool = peak(None, known[preload]) if preload else 2
    # A common verifier scratch region removes verification from private RAM.
    # The maximum of the sums can be smaller than max(stack) + max(data).
    execution = (max(n.run for n in scope) if memory is None else
                 known[preload].run if preload else 1)
    return Plan(name, preload, sealed, memory, fuel, bindings, stack, data, scratch, pool, execution)


def packages(trait):
    path = HERE / "behaviors.lizp"
    embedded = {}
    for form in read(path.read_text(), str(path)):
        label = _name(form.items[1], "behavior")
        embedded[label] = compile_trait_behavior(path, trait, behavior_name=label)[0]
    return embedded


def external(trait, count):
    # Reserve additional persistent cells without increasing expression depth.
    state = " ".join(f"(defvar item{i} {i} :type u32)" for i in range(count))
    text = f"(behavior future :requires arithmetic :input n {state} (setf item0 (math.add item0 n)))"
    with source_overrides({"future.lizp": text}):
        return compile_trait_behavior("future.lizp", trait)[0]


def deep(trait, depth):
    expr = "n"
    for _ in range(depth - 1):
        expr = f"(math.add n {expr})"
    text = f"(behavior deep :requires arithmetic :input n {expr})"
    with source_overrides({"deep.lizp": text}):
        return compile_trait_behavior("deep.lizp", trait)[0]


def generate(out, source=None):
    trait = read_trait(HERE / "trait.lizp")
    images = packages(trait)
    known = {key: Needs.of(pkg) for key, pkg in images.items()}
    path = HERE / "machines.lizp"
    plans = [plan(node, known, trait) for node in read(path.read_text() if source is None else source, str(path))]
    if len({m.name for m in plans}) != len(plans):
        raise ValueError("duplicate machine")
    shared = max(m.scratch for m in plans)
    report = {"shared_scratch_bytes": shared,
              "machines": [dict(asdict(m), fixed=m.fixed) for m in plans],
              "packages": {key: asdict(n) for key, n in known.items()},
              "transitions": {a: {b: peak(old, new) for b, new in known.items()}
                              for a, old in known.items()}}
    lines = [f"#define TRAIT_ID {trait.manifest.interface_id}u", f"#define LZ_SHARED_BYTES {shared}u"]
    for row in trait.manifest.natives:
        if (row.native.name, row.symbol) not in (("math.add", "bvm_std_u32_add"),
                                                 ("math.mul", "bvm_std_u32_mul")):
            raise ValueError("unsupported fixture native")
        lines.append(f"#define {row.symbol.upper()}_ID {row.native.id}u")
    # Images below are held out of automatic sizing.
    images.update(future=external(trait, 23), excessive=external(trait, 100))
    held_out = dict(large=external(trait, 53), deep=deep(trait, 6), huge=deep(trait, 14))
    report["held_out"] = {k: asdict(Needs.of(pkg)) for k, pkg in (images | held_out).items() if k not in known}
    (out / "plan.json").write_text(json.dumps(report, indent=2) + "\n")
    for key, pkg in held_out.items():
        (out / f"{key}.bvm").write_bytes(pkg.data)
        lines.append(f"#define LZ_BYTES_{key} " + ",".join(map(str, pkg.data)))
    for key, pkg in images.items():
        (out / f"{key}.bvm").write_bytes(pkg.data)
        lines.append(f"#define LZ_BYTES_{key} " + ",".join(map(str, pkg.data)))
    lines.append("#define LZ_IMAGES(X) " + " ".join(f"X({k})" for k in images))
    rows = []
    for m in plans:
        initial = f"&{m.preload}_image" if m.preload else "NULL"
        lines.append(f"#define LZ_EXEC_{m.name} {m.execution}u")
        rows.append(f"X({m.name}, {initial}, {int(m.sealed)}, {m.memory or 0}u, {m.fuel}u, "
                    f"{m.bindings}u, {m.stack}u, {m.data}u, {m.scratch}u, {m.pool}u)")
    lines.append("#define LZ_MACHINES(X) " + " \\\n    ".join(rows))
    (out / "properties.h").write_text("\n".join(lines) + "\n")
    return plans
