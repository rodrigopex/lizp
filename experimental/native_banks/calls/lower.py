"""Restricted object-place lowering for one typed C prototype, not a Lizp extension."""
from dataclasses import dataclass, replace
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "arrays"))
from places import Diagnostic, Lower, ROOT, Symbol, name, parts, read


@dataclass(frozen=True)
class ObjectPlace:
    kind: str
    source: str
    writable: bool
    index: str = ""


class Calls(Lower):
    """Two approved pairings: register + local config, or vector + factory."""

    def __init__(self, slots, length, indexed):
        super().__init__({"samples": ("sample", length)})
        self.slots = slots
        self.indexed = indexed

    def expr(self, node, env):
        if isinstance(node, Symbol) and isinstance(env.get(node.name), ObjectPlace):
            raise Diagnostic("object is not a scalar", node.span)
        return super().expr(node, env)

    def object(self, node, env):
        if isinstance(node, Symbol):
            obj = env.get(node.name)
            if not isinstance(obj, ObjectPlace):
                raise Diagnostic("expected a bound object", node.span)
            return obj
        element, index = self.element(node, env)
        return ObjectPlace(element, "array", True, index)

    def call(self, node, env):
        match parts(node):
            case (Symbol("sensor.calibrate"), dest, config, offset):
                sample, cal = self.object(dest, env), self.object(config, env)
                if sample.kind != "sample" or not sample.writable:
                    raise Diagnostic("expected writable sample", dest.span)
                if cal.kind != "calibration":
                    raise Diagnostic("expected calibration", config.span)
                value = self.expr(offset, env)
                if sample.source == "array" and cal.source == "factory":
                    return f"(call.vector {sample.index} {value})"
                if sample.source == cal.source == "register":
                    if self.indexed:
                        return f"(call.bank {sample.index} {value})"
                    return f"(call.slot{sample.index} {value})"
                raise Diagnostic("ungranted object pairing", node.span)
        raise Diagnostic("expected sensor.calibrate", node.span)

    def body(self, node):
        env = {"input": "input",
               "factory-calibration": ObjectPlace("calibration", "factory", False),
               "reference-sample": ObjectPlace("sample", "firmware", False)}
        match parts(node):
            case (Symbol("let"), bindings, *calls) if calls:
                code, local = [], {}
                samples = configs = 0
                for binding in parts(bindings):
                    var, initializer = parts(binding)
                    key = name(var)
                    if key in local or key in env:
                        raise Diagnostic("duplicate binding", var.span)
                    match parts(initializer):
                        case (Symbol("make-sample"), argument):
                            if samples >= self.slots:
                                raise Diagnostic("sample bank exhausted", initializer.span)
                            local[key] = ObjectPlace("sample", "register", True, str(samples))
                            code.append(f"(reg.sample {samples} {self.expr(argument, env)})")
                            samples += 1
                        case (Symbol("make-calibration"), argument):
                            if configs:
                                raise Diagnostic("calibration bank exhausted", initializer.span)
                            local[key] = ObjectPlace("calibration", "register", True)
                            code.append(f"(reg.config {self.expr(argument, env)})")
                            configs += 1
                        case _:
                            # Capture the selected index once, not the aggregate.
                            obj = self.object(initializer, env)
                            saved = f"selected-{len(local)}"
                            code.append(f"(let (({saved} (reg.check {obj.index})))")
                            local[key] = replace(obj, index=saved)
                env.update(local)
                code.extend(self.call(call, env) for call in calls)
                return " ".join(code) + ")" * sum(p.source == "array" for p in local.values())
            case _:
                return self.call(node, env)


def policies(slots, length, indexed):
    lower = Calls(slots, length, indexed)
    path = HERE / "workload.lizp"
    for form in read(path.read_text(), str(path), allow_strings=False):
        _, symbol, body = parts(form)
        yield name(symbol), lower.body(body)

    # Hold the number of calls constant while varying the number of destinations.
    for label, count in (("same", 1), ("distinct", slots)):
        bindings = " ".join(f"(s{i} (make-sample 0))" for i in range(slots))
        calls = " ".join(f"(sensor.calibrate s{i % count} config 1)" for i in range(16))
        form, = read(f"(let ({bindings} (config (make-calibration 0))) {calls})")
        yield label, lower.body(form)
