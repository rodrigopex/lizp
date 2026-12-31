"""Closed monitoring profile of the unified BVMF compiler."""
import argparse
from dataclasses import dataclass
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compile_places import ADD, COPY_PLAN, ENTRY, READ, SCOPED, WORD, WRITE, Program, isa, pkg
from reader import ListNode, Literal, Symbol, read
from text_plan import BUFFER_PLAN, CAPACITY, DISPLAY, FORMAT, MAX_TOKENS, format_plan

BOOL, SIGNED = pkg.Type.BOOL, pkg.Type.I32
GT = pkg.NativeContract(0x53544430, pkg.Effect.INLINE_SAFE, pkg.Signature((SIGNED, SIGNED), (BOOL,)))
CALIBRATE = pkg.NativeContract(GT.id + 1, pkg.Effect.INLINE_SAFE, pkg.Signature((), ()))
ALARM = pkg.NativeContract(GT.id + 2, pkg.Effect.INLINE_SAFE, pkg.Signature((), ()))
GRANTS = (ADD, FORMAT, DISPLAY, GT, CALIBRATE, ALARM)
PACKAGE_LIMIT = 512


def forms(text):
    def unpack(node):
        match node:
            case ListNode(items):
                return tuple(map(unpack, items))
            case Symbol(name):
                return name
            case Literal(value) if type(value) is int:
                return value
            case Literal(str()):
                return node  # Keep quoted data distinct from names.
        raise ValueError("unsupported monitor literal")
    return tuple(map(unpack, read(text, "monitor")))


@dataclass(frozen=True)
class Contract:
    interface: int
    sample: int
    valid: int
    temperature: int
    calibration: int
    config: int
    fuel: int
    stack: int
    scratch: int

    def render(self):
        return f"""(monitor-manifest 1
  (monitoring {self.interface} (const sensor-sample) u32)
  (sensor-sample {self.sample} (valid {self.valid} bool) (temperature {self.temperature} i32)
    (calibration {self.calibration} {self.config} copy))
  (plans (copy {COPY_PLAN}) (ascii-buffer {BUFFER_PLAN} {CAPACITY} {MAX_TOKENS}))
  (persistent u32)
  (bindings (+ {ADD.id}) (format {FORMAT.id}) (display.text {DISPLAY.id})
    (> {GT.id}) (sensor.calibrate {CALIBRATE.id}) (alarm.activate {ALARM.id}))
  (limits {self.fuel} {self.stack} {self.scratch} {PACKAGE_LIMIT}))
"""

    @classmethod
    def parse(cls, text):
        parsed = forms(text)
        match parsed:
            case (("monitor-manifest", 1, ("monitoring", interface, _, _),
                   ("sensor-sample", sample, ("valid", valid, _), ("temperature", temp, _),
                    ("calibration", cal, config, _)), _, _, _, ("limits", fuel, stack, scratch, _)),):
                c = cls(interface, sample, valid, temp, cal, config, fuel, stack, scratch)
            case _:
                raise ValueError("invalid monitoring manifest")
        if (not all(type(n) is int and 1 <= n <= 255 for n in (sample, valid, temp, cal, config))
                or sample == config or len({valid, temp, cal}) != 3
                or not all(type(n) is int and 1 <= n <= 65535 for n in (fuel, stack, scratch))
                or type(interface) is not int or not 1 <= interface <= 0xffffffff
                or parsed != forms(c.render())):
            raise ValueError("unsupported monitoring contract")
        return c

    def rows(self, initial):
        # The internal u32 argument cell is reserved. No address enters bytecode.
        return (bytes((WORD, self.sample, READ, self.calibration, READ, self.config, SCOPED | 2)),
                bytes((BOOL, 0, self.valid, 0, 0, BOOL, READ)),
                bytes((SIGNED, 0, self.temperature, 0, 0, SIGNED, READ)),
                bytes((WORD, 4)) + struct.pack("<I", initial) + bytes((READ | WRITE,)))


def compile_policy(contract, source):
    match forms(source):
        case (("behavior", str(), ((str(sample), ("const", "sensor-sample")),), ":requires", "monitoring",
               ("defvar", str(counter), int(initial), ":type", "u32"), *body, result),) \
                if result == counter and sample != counter and 0 <= initial <= 0xffffffff:
            pass
        case _:
            raise ValueError("expected a read-only monitoring behavior returning its u32 counter")
    code = []
    plan = None

    def call(native):
        code.append(f"NATIVE {GRANTS.index(native)}")

    def statements(items, config=None, buffer=None):
        nonlocal plan
        for item in items:
            match item:
                case ("when", test, *actions) if actions:
                    end = f"end{len(code)}"
                    match test:
                        case ("sensor-sample-valid", name) if name == sample:
                            code.append("LOAD 1")
                        case (">", ("sensor-sample-temperature", name), ("i32", int(limit))) if name == sample:
                            code.extend(("LOAD 2", f"PUSH i32 {limit}"))
                            call(GT)
                        case ("format", target, Literal(str(fmt)), count, ("sensor-sample-temperature", name)) \
                                if buffer and target == buffer[0] and count == counter and name == sample and plan is None:
                            plan = format_plan(fmt, buffer[1])
                            code.extend(("LOAD 3", "LOAD 2"))
                            call(FORMAT)
                        case _:
                            raise ValueError("invalid condition or format arguments")
                    code.append(f"JZ {end}")
                    statements(actions, config, buffer)
                    code.append(f"{end}:")
                case ("let", ((str(name), initializer),), *actions) if actions and name not in (sample, counter, config):
                    match initializer:
                        case ("copy-structure", ("sensor-sample-calibration", owner)) if not config and owner == sample:
                            code.append(f"ENTER {COPY_PLAN}")
                            statements(actions, name)
                        case ("make-string-buffer", int(size)) if config and not buffer and 1 <= size <= CAPACITY:
                            code.append(f"ENTER {BUFFER_PLAN}")
                            statements(actions, config, (name, size))
                        case _:
                            raise ValueError("unavailable register or unauthorized initializer")
                    code.append("LEAVE")
                case ("incf", name) if name == counter:
                    code.extend(("LOAD 3", "PUSH u32 1"))
                    call(ADD)
                    code.append("STORE 3")
                case ("display.text", name) if buffer and name == buffer[0] and plan:
                    call(DISPLAY)
                    code.append("DROP")
                case ("sensor.calibrate" | "alarm.activate" as op, name) if config and name == config and not buffer:
                    call(CALIBRATE if op == "sensor.calibrate" else ALARM)
                case _:
                    raise ValueError("invalid monitor statement or object lifetime")

    statements(body)
    if not plan:
        raise ValueError("monitor requires one format plan")
    binary = isa.assemble("\n".join([*code, "LOAD 3", "HALT"]))
    report = pkg.analyze_code_resources(binary, (WORD, BOOL, SIGNED, WORD), GRANTS,
                                        ENTRY.id, ENTRY.profile, ENTRY.signature)
    program = Program(contract.interface, contract.rows(initial), GRANTS, binary, report, plan)
    if (len(program.encode()) > PACKAGE_LIMIT or report.fuel > contract.fuel or
            report.stack_cells > contract.stack or report.scratch_bytes > contract.scratch):
        raise ValueError("monitor capacity exceeded")
    return program


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("-o", required=True, type=Path)
    args = parser.parse_args()
    if args.o.resolve() in (args.manifest.resolve(), args.source.resolve()):
        parser.error("output must not replace an input")
    try:
        image = compile_policy(Contract.parse(args.manifest.read_text()), args.source.read_text())
        args.o.write_bytes(image.encode())
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
