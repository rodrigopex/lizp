"""Compile the closed transfer trait with the staged direct-slot tools."""
import argparse
from dataclasses import dataclass
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reader import ListNode, Literal, Symbol, read
from tools import bvm_asm as isa, bvm_package as pkg

READ, WRITE = 1, 2
WORD, SHORT = pkg.Type.U32, pkg.Type.U16
LIMITS = dict(PACKAGE_BYTES=192, STACK_CELLS=2, DATA_CELLS=1, BINDING_SLOTS=1,
              SCRATCH_BYTES=128, FUEL=16)
ENTRY = pkg.EntryContract(1, pkg.Profile.THREAD, pkg.Signature((WORD,), (WORD,)), LIMITS["FUEL"])
ADD = pkg.NativeContract(0x53544411, pkg.Effect.INLINE_SAFE, pkg.Signature((WORD, WORD), (WORD,)))
PUBLISH = pkg.NativeContract(0x53544412, pkg.Effect.INLINE_SAFE, pkg.Signature((), (WORD,)))
MAKE, COPY = 1, 2
ENTER = pkg.NativeContract(PUBLISH.id + 1, pkg.Effect.INLINE_SAFE, pkg.Signature())
CLONE = pkg.NativeContract(PUBLISH.id + 2, pkg.Effect.INLINE_SAFE, pkg.Signature())
LEAVE = pkg.NativeContract(PUBLISH.id + 3, pkg.Effect.INLINE_SAFE, pkg.Signature())
ZERO = pkg.NativeContract(PUBLISH.id + 4, pkg.Effect.INLINE_SAFE, pkg.Signature((WORD,), (pkg.Type.BOOL,)))
PROBE = pkg.NativeContract(ZERO.id + 2, pkg.Effect.INLINE_SAFE, pkg.Signature((WORD,), (WORD,)))
READ_SRC = pkg.NativeContract(PROBE.id + 1, pkg.Effect.INLINE_SAFE, PROBE.signature)
READ_DST = pkg.NativeContract(PROBE.id + 2, pkg.Effect.INLINE_SAFE, PROBE.signature)
WRITE_DST = pkg.NativeContract(PROBE.id + 3, pkg.Effect.INLINE_SAFE, ADD.signature)
MINIMUM = pkg.NativeContract(PROBE.id + 4, pkg.Effect.INLINE_SAFE, ADD.signature)
APPLY = pkg.NativeContract(PROBE.id + 5, pkg.Effect.INLINE_SAFE, PUBLISH.signature)
CHANNEL_FIELDS = ("duty", "limit", "enabled")
CHANNEL_COUNT = 8
HISTORY_COUNT = 8
SCOPED = 0x80
PLANS = "ENTER" in isa.BY_NAME
DIRECT = PLANS or "ENTER_CAL" in isa.BY_NAME
PERSIST = 0x40
STATE_ROOT = 4
ALARM_PATH = (0, 0, 1)
# Ordered firmware catalog: these indices are part of the BVMG contract.
PLAN_NAMES = ("make-calibration", "copy-source-calibration", "make-alarm :code u16")
MAKE_PLAN, COPY_PLAN, ALARM_PLAN = range(len(PLAN_NAMES))
SCOPE_OPS = {ENTER: "ENTER_CAL", CLONE: "CLONE_CAL", LEAVE: "LEAVE_CAL"}
SCOPED_LIMITS = dict(LIMITS, PACKAGE_BYTES=320, BINDING_SLOTS=3 if DIRECT else 6,
                     SCRATCH_BYTES=274, FUEL=32)


@dataclass(frozen=True)
class Schema:
    interface: int
    sample: int
    identifier: int
    calibration: int
    nested: int
    scale: int
    locals_enabled: bool = False
    scoped: bool = False
    state: bool = False
    history: int = 0
    arrays: str = ""
    channel: tuple[int, ...] = ()  # channels, record type, duty, limit, enabled
    temperature: int = 0

    @property
    def limits(self):
        if self.arrays:
            return dict(SCOPED_LIMITS, STACK_CELLS=3, BINDING_SLOTS=4 if self.arrays == "native" else 3)
        if self.scoped:
            return SCOPED_LIMITS
        return dict(LIMITS, BINDING_SLOTS=2) if self.locals_enabled else LIMITS

    def render(self):
        grant = (f"\n    (local calibration :make :copy-from source.calibration"
                 f" :publish {PUBLISH.id})" if self.locals_enabled else "")
        if self.scoped:
            operations = ":direct" if DIRECT else f":make {ENTER.id} :copy {CLONE.id} :leave {LEAVE.id}"
            if PLANS:
                plans = PLAN_NAMES if self.state else PLAN_NAMES[:2]
                operations = ":plans (" + " ".join(f"({i} {name})" for i, name in enumerate(plans)) + ")"
            grant += f"\n    (scopes 2 {operations} :zerop {ZERO.id})"
            if self.state:
                grant += "\n    (persistent calibration :scale u16)"
            if self.temperature:
                from text_plan import BUFFER_PLAN, CAPACITY, CONSTANT, DISPLAY, FORMAT, MAX_TOKENS
                grant += (f"\n    (text (temperature {self.temperature} i32) (buffer {BUFFER_PLAN} {CAPACITY})"
                          f" (format {FORMAT.id} u32 i32 bool {MAX_TOKENS})"
                          f" (display {DISPLAY.id} {CONSTANT.id}))")
            if self.arrays:
                adapters = (f" :operations ({READ_SRC.id} {READ_DST.id} {WRITE_DST.id})"
                            if self.arrays == "native" else "")
                grant += f"\n    (history {self.history} u16 {HISTORY_COUNT} {self.arrays} :probe {PROBE.id}{adapters})"
            if self.channel:
                member, record, duty, limit, enabled = self.channel
                src, dst = isa.SPEC["record_plans"]
                grant += f"""
    (channels {member} {record} {CHANNEL_COUNT} :source {src} :destination {dst}
      (duty {duty} u16 writable) (limit {limit} u16 readonly) (enabled {enabled} bool readonly)
      :min {MINIMUM.id} :apply {APPLY.id})"""
        return f"""(unified-manifest 1
  (trait transfer :id {self.interface}
    :args ((const sensor-sample) sensor-sample u32) :returns u32
    (type sensor-sample {self.sample}
      (field id {self.identifier} u16)
      (field calibration {self.calibration} calibration))
    (type calibration {self.nested} (field scale {self.scale} u16))
    (function + {ADD.id} (u32 u32) u32 inline-safe){grant})
  (vm transfer-vm :limits ({" ".join(map(str, self.limits.values()))})))
"""

    @classmethod
    def parse(cls, text):
        # Only the ledger IDs vary in this single-trait experiment. Compare
        # parsed forms, so comments and whitespace do not affect the contract.
        def values(text):
            def unpack(node):
                if isinstance(node, ListNode):
                    return tuple(map(unpack, node.items))
                if isinstance(node, Symbol):
                    return node.name
                if type(node.value) is not int:
                    raise ValueError("expected integer ID")
                return node.value
            return tuple(map(unpack, read(text, "transfer.manifest", allow_strings=False)))

        forms = values(text)
        match forms:
            case (("unified-manifest", 1,
                   ("trait", "transfer", ":id", interface, ":args", _, ":returns", _,
                    ("type", "sensor-sample", sample, ("field", "id", identifier, _),
                     ("field", "calibration", calibration, _)),
                    ("type", "calibration", nested, ("field", "scale", scale, _)), _, *grants), _),):
                history, arrays, temperature = 0, "", 0
                channel = ()
                if len(grants) in (3, 4):
                    match grants[2]:
                        case ("text", ("temperature", temp, "i32"), *_):
                            if (not PLANS or type(temp) is not int or not 1 <= temp <= 255
                                    or temp in (identifier, calibration)):
                                raise ValueError("invalid temperature grant")
                            temperature = temp
                        case ("history", field, _, _, mode, *_) if mode in ("native", "indexed", "places", "records"):
                            if (type(field) is not int or not 1 <= field <= 255 or
                                    field in (identifier, calibration) or not PLANS or
                                    (mode == "indexed") != ("ALOAD" in isa.BY_NAME)):
                                raise ValueError("invalid history grant")
                            history, arrays = field, mode
                if arrays == "records":
                    match grants[-1]:
                        case ("channels", parent, record, _, _, _, _, _,
                              ("duty", duty, _, _), ("limit", limit, _, _), ("enabled", enabled, _, _), *_):
                            channel = (parent, record, duty, limit, enabled)
                        case _:
                            raise ValueError("missing channel contract")
                    if ("record_plans" not in isa.SPEC or
                            any(type(i) is not int or not 1 <= i <= 255 for i in channel) or
                            parent in (history, identifier, calibration) or record in (sample, nested)
                            or len(set(channel[2:])) != 3):
                        raise ValueError("invalid channel contract")
                schema = cls(interface, sample, identifier, calibration, nested, scale,
                             bool(grants), len(grants) >= 2, len(grants) == 3 and not (arrays or temperature),
                             history, arrays, channel, temperature)
            case _:
                raise ValueError("invalid transfer manifest")
        if (type(interface) is not int or not 1 <= interface <= 0xffffffff
                or any(type(n) is not int or not 1 <= n <= 255
                       for n in (sample, identifier, calibration, nested, scale))
                or schema.sample == schema.nested or schema.identifier == schema.calibration
                or (schema.state and not PLANS)
                or forms != values(schema.render())):
            raise ValueError("unsupported transfer contract")
        return schema


@dataclass(frozen=True)
class Program:
    interface: int
    rows: tuple[bytes, ...]
    imports: tuple[pkg.NativeContract, ...]
    code: bytes
    resources: pkg.CodeResources
    text: bytes = b""

    @property
    def local_count(self):
        if self.rows[0][6] & SCOPED:
            return self.rows[0][6] & ~(SCOPED | PERSIST)
        return int(bool(self.rows[0][5]))

    def encode(self):
        slots = b"".join(self.rows)
        digest = pkg.interface_fingerprint(self.interface, (ENTRY,), self.imports, places=slots + self.text)
        magic = b"BVMF" if self.text else (b"BVMG" if PLANS else b"BVMU")
        header = struct.pack("<4sBBHHHHI", magic,
                             1, 0, 1, len(self.rows), len(self.imports),
                             len(self.code), self.interface)
        body = struct.pack("<IHHHB", ENTRY.id, len(self.code), self.resources.stack_cells,
                           self.resources.fuel, ENTRY.profile) + pkg._signature_bytes(ENTRY.signature)
        natives = b"".join(struct.pack("<IB", n.id, n.effects) + pkg._signature_bytes(n.signature)
                           for n in self.imports)
        return header + digest + body + slots + self.text + natives + self.code


def compile_body(schema, text):
    match read(text, "policy.lizp", allow_strings=bool(schema.temperature)):
        case [ListNode((Symbol("behavior"), Symbol(_), ListNode((
                ListNode((Symbol(src), ListNode((Symbol("const"), Symbol("sensor-sample"))))),
                ListNode((Symbol(dst), Symbol("sensor-sample"))),
                ListNode((Symbol(delta), Symbol("u32"))))),
                Symbol(":requires"), Symbol("transfer"), *declarations, body))] if len({src, dst, delta}) == 3:
            pass
        case _:
            raise ValueError("expected transfer signature: (const sensor-sample), sensor-sample, u32")

    def object_path(node, env):
        match node:
            case Symbol(name) if name in env and isinstance(env[name][1], str):
                return env[name]
            case ListNode((Symbol("sensor-sample-calibration"), owner)):
                arg, kind = object_path(owner, env)
                if kind == "sample":
                    return arg, "calibration"
        raise ValueError("not an authorized object")

    def channel_field(lane, kind, member, write):
        if kind not in ("channel-src", "channel-dst") or member not in CHANNEL_FIELDS:
            raise ValueError("unavailable channel member")
        if write and (kind != "channel-dst" or member != "duty"):
            raise ValueError("read-only channel member")
        return lane, *schema.channel[:2], schema.channel[2 + CHANNEL_FIELDS.index(member)]

    def field(node, env, write=False):
        match node:
            case Symbol(name) if name in env and isinstance(env[name][1], tuple):
                lane, (kind, member) = env[name]
                return channel_field(lane, kind, member, write)
            case ListNode((Symbol(accessor), owner)):
                arg, kind = object_path(owner, env)
                if schema.channel and accessor.startswith("channel-"):
                    return channel_field(arg, kind, accessor[8:], write)
                if (kind, accessor) == ("sample", "sensor-sample-id"):
                    return arg, schema.identifier, 0, 0
                if schema.temperature and accessor == "sensor-sample-temperature" and (arg, kind) == (0, "sample"):
                    return arg, schema.temperature, 0, 0
                if (kind, accessor) == ("calibration", "calibration-scale"):
                    if arg == STATE_ROOT:
                        return persistent_key
                    return arg, schema.calibration, schema.nested, schema.scale
                if (kind, accessor) == ("alarm", "alarm-code"):
                    return arg, *ALARM_PATH
        raise ValueError("unavailable field")

    instructions, rights = [], {}
    indexed_keys = set()
    init = 0
    prefix = []
    bindings = {src: (0, "sample"), dst: (1, "sample")}
    persistent_key = None
    if declarations:
        match declarations:
            case [ListNode((Symbol("defvar"), Symbol(name), ListNode(
                    (Symbol("make-calibration"), *defaults))))] if schema.state:
                if name in bindings or name == delta:
                    raise ValueError("duplicate persistent binding")
                match defaults:
                    case []:
                        initial = 0
                    case [Symbol(":scale"), Literal(value)] if type(value) is int and 0 <= value <= 65535:
                        initial = value
                    case _:
                        raise ValueError("persistent scale requires a constant u16")
                persistent_key = (STATE_ROOT, schema.scale, initial & 255, initial >> 8)
                bindings[name] = (STATE_ROOT, "calibration")
            case _:
                raise ValueError("unsupported persistent declaration")
    # Keep the entry-only lowering as a measurement control.
    match None if schema.scoped else body:
        case ListNode((Symbol("let"), ListNode((ListNode((Symbol(name), ListNode(
                (Symbol(op), *args)))),)), *forms)) if op in ("make-calibration", "copy-structure"):
            if not schema.locals_enabled or name in bindings or name == delta:
                raise ValueError("unavailable local binding")
            if op == "make-calibration" and not args:
                init = MAKE
            elif op == "copy-structure" and len(args) == 1 and object_path(args[0], bindings) == (0, "calibration"):
                init = COPY
            else:
                raise ValueError("unauthorized initializer")
            bindings[name] = (2, "calibration")
            if not forms:
                raise ValueError("empty local body")
            body = forms[-1]
            prefix = forms[:-1]

    def access(op, key):
        if op == "STORE" and key[0] == 0:
            raise ValueError("write through const argument")
        rights[key] = rights.get(key, 0) | (WRITE if op == "STORE" else READ)
        instructions.append((op, key))

    def array_access(owner, index, env, value=None):
        origin, kind = object_path(owner, env)
        store = value is not None
        if not schema.arrays or kind != "sample" or origin not in (0, 1):
            raise ValueError("unavailable array")
        if store and origin == 0:
            raise ValueError("write through const array")
        # Keep the index below the value, including while compiling nested reads.
        expression(index, env)
        if store:
            expression(value, env)
        if schema.arrays == "native":
            native = WRITE_DST if store else (READ_DST if origin else READ_SRC)
            instructions.append(("NATIVE", native))
        else:
            key = (origin, schema.history, HISTORY_COUNT, 0)
            indexed_keys.add(key)
            access("STORE" if store else "LOAD", key)

    peak = 0
    branches = 0

    def innermost(env):
        return max(origin for origin, _ in env.values() if origin != STATE_ROOT)

    def sequence(forms, env, discard):
        if not forms:
            raise ValueError("empty body")
        for form in forms[:-1]:
            expression(form, env, discard=True)
        expression(forms[-1], env, discard=discard)

    def expression(node, env, *, discard=False):
        nonlocal peak, branches
        match node:
            case Symbol(name) if name == delta:
                instructions.append(("LOAD", 0))
            case ListNode((Symbol("probe.index"), arg)) if schema.arrays:
                expression(arg, env)
                instructions.append(("NATIVE", PROBE))
            case ListNode((Symbol("aref"), ListNode((Symbol("sensor-sample-history"), owner)), index)):
                array_access(owner, index, env)
            case ListNode((Symbol("setf"), ListNode((Symbol("aref"), ListNode((
                    Symbol("sensor-sample-history"), owner)), index)), value)):
                array_access(owner, index, env, value)
            case ListNode((Symbol("let"), ListNode((ListNode((Symbol(name), ListNode((
                    Symbol("aref"), ListNode((Symbol("sensor-sample-channels"), owner)), index)))),)),
                    *forms)) if schema.channel:
                origin, kind = object_path(owner, env)
                lane = innermost(env) + 1
                if kind != "sample" or name in env or name == delta or lane > 3:
                    raise ValueError("invalid record binding")
                expression(index, env)
                instructions.append(("ENTER", isa.SPEC["record_plans"][origin]))
                peak = max(peak, lane - 1)
                binding = (lane, "channel-src" if origin == 0 else "channel-dst")
                sequence(forms, {**env, name: binding}, discard)
                instructions.append(("NATIVE", LEAVE))
                return
            case ListNode((Symbol("with-slots"), ListNode(names), owner, *forms)) if schema.channel:
                lane, kind = object_path(owner, env)
                local = dict(env)
                for item in names:
                    match item:
                        case Symbol(member):
                            name = member
                        case ListNode((Symbol(name), Symbol(member))):
                            pass
                        case _:
                            raise ValueError("invalid slot binding")
                    if name in local or name == delta:
                        raise ValueError("duplicate slot binding")
                    channel_field(lane, kind, member, False)
                    local[name] = (lane, (kind, member))
                return sequence(forms, local, discard)
            case ListNode((Symbol("progn"), *forms)) if schema.channel:
                return sequence(forms, env, discard)
            case ListNode((Symbol("channel.apply"), arg)) if schema.channel:
                if object_path(arg, env) != (innermost(env), "channel-dst"):
                    raise ValueError("apply requires innermost writable channel")
                instructions.append(("NATIVE", APPLY))
            case ListNode((Symbol("min"), a, b)) if schema.channel:
                expression(a, env)
                expression(b, env)
                instructions.append(("NATIVE", MINIMUM))
            case ListNode((Symbol("if"), test, yes, no)) if schema.scoped:
                label = branches
                branches += 1
                match test:
                    case ListNode((Symbol("zerop"), value)):
                        expression(value, env)
                        instructions.append(("NATIVE", ZERO))
                    case _ if schema.channel:
                        expression(test, env)
                    case _:
                        raise ValueError("expected zerop condition")
                instructions.append(("JZ", f"else{label}"))
                expression(yes, env, discard=discard)
                instructions.extend([("JMP", f"end{label}"), (f"else{label}:", None)])
                expression(no, env, discard=discard)
                instructions.append((f"end{label}:", None))
                return
            case ListNode((Symbol("let"), ListNode((ListNode((Symbol(name), ListNode(
                    (Symbol(op), *args)))),)), *forms)) if schema.scoped and op in ("make-calibration", "copy-structure", "make-alarm"):
                if name in env or name == delta or not forms:
                    raise ValueError("invalid local binding")
                # Aliases share their origin. Only owning bindings increase depth.
                lane = innermost(env) + 1
                if lane > 3:
                    raise ValueError("calibration register capacity exceeded")
                peak = max(peak, lane - 1)
                alarm = op == "make-alarm"
                if alarm and (not schema.state or any(kind == "alarm" for _, kind in env.values())):
                    raise ValueError("alarm register unavailable")
                local = {**env, name: (lane, "alarm" if alarm else "calibration")}
                if op in ("make-calibration", "make-alarm"):
                    if args:
                        match args:
                            case [Symbol(key), value] if key == (":code" if alarm else ":scale"):
                                expression(value, env)
                            case _:
                                raise ValueError("invalid constructor defaults")
                    instructions.append(("ENTER", ALARM_PLAN) if alarm else ("NATIVE", ENTER))
                    if args:
                        path = ALARM_PATH if alarm else (schema.calibration, schema.nested, schema.scale)
                        access("STORE", (lane, *path))
                elif len(args) == 1 and object_path(args[0], env) == (0, "calibration"):
                    instructions.append(("NATIVE", CLONE))
                else:
                    raise ValueError("unauthorized initializer")
                sequence(forms, local, discard)
                instructions.append(("NATIVE", LEAVE))
                return
            case ListNode((Symbol("let"), ListNode((ListNode((Symbol(alias), obj)),)), inner)):
                if alias in env or alias == delta:
                    raise ValueError("duplicate binding")
                return expression(inner, {**env, alias: object_path(obj, env)}, discard=discard)
            case ListNode((Symbol("setf"), target, value)):
                key = field(target, env, write=True)
                expression(value, env)
                access("STORE", key)
                if discard:
                    return
                access("LOAD", key)
            case ListNode((Symbol("+"), a, b)):
                expression(a, env)
                expression(b, env)
                instructions.append(("NATIVE", ADD))
            case ListNode((Symbol("sensor.publish"), obj)):
                top = innermost(env)
                if top < 2 or object_path(obj, env) != (top, "calibration"):
                    raise ValueError("publish requires the innermost local calibration")
                instructions.append(("NATIVE", PUBLISH))
            case _:
                access("LOAD", field(node, env))
        if discard:
            instructions.append(("DROP", None))

    for form in prefix:
        expression(form, bindings, discard=True)
    section = b""
    if schema.temperature:
        from text_plan import lower
        section, text_peak = lower(body, bindings, delta, expression, instructions)
        peak = max(peak, text_peak)
    if section in (b"", b"\0"):
        expression(body, bindings)
    if peak:
        init = SCOPED | peak
    if persistent_key is not None:
        init |= SCOPED | PERSIST
        rights.setdefault(persistent_key, 0)
    rows = [bytes((WORD, schema.sample, READ, schema.sample, READ | WRITE,
                   schema.nested if init else 0, init))]
    slot = {}
    types = [WORD]
    for key in sorted(rights):
        slot[key] = len(rows)
        boolean = schema.channel and key[1:] == (*schema.channel[:2], schema.channel[-1])
        signed = schema.temperature and key[1] == schema.temperature
        types.append(pkg.Type.I32 if signed else pkg.Type.BOOL if boolean else WORD)
        storage = types[-1] if signed or boolean else SHORT
        rows.append(bytes((types[-1], *key, storage, rights[key])))
    if PLANS:
        lowering = {ENTER: ("ENTER", MAKE_PLAN), CLONE: ("ENTER", COPY_PLAN), LEAVE: ("LEAVE", None)}
        instructions = [lowering.get(key, (op, key)) if op == "NATIVE" else (op, key)
                        for op, key in instructions]
    elif DIRECT:
        instructions = [(SCOPE_OPS[key], None) if op == "NATIVE" and key in SCOPE_OPS else (op, key)
                        for op, key in instructions]
    imports = tuple(sorted({key for op, key in instructions if op == "NATIVE"}, key=lambda n: n.id))
    lines = []
    for op, key in instructions:
        operand = imports.index(key) if op == "NATIVE" else slot.get(key, key)
        if schema.arrays == "indexed" and key in indexed_keys:
            op = "A" + op
        lines.append(op if operand is None else f"{op} {operand}")
    code = isa.assemble("\n".join([*lines, "HALT"]))
    options = {"indexed": {slot[key] for key in indexed_keys}} if indexed_keys else {}
    report = pkg.analyze_code_resources(code, tuple(types), imports, ENTRY.id,
                                        ENTRY.profile, ENTRY.signature, **options)
    program = Program(schema.interface, tuple(rows), imports, code, report, section)
    limits = schema.limits
    if (len(rows) > 5 or len(program.encode()) > limits["PACKAGE_BYTES"] or report.stack_cells > limits["STACK_CELLS"]
            or report.scratch_bytes > limits["SCRATCH_BYTES"] or len(imports) > limits["BINDING_SLOTS"]
            or report.fuel > limits["FUEL"]):
        raise ValueError("machine capacity exceeded")
    return program


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("-o", type=Path, required=True)
    args = parser.parse_args()
    if args.o.resolve() in (args.source.resolve(), args.manifest.resolve()):
        parser.error("output must not replace an input")
    try:
        program = compile_body(Schema.parse(args.manifest.read_text()), args.source.read_text())
        args.o.write_bytes(program.encode())
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(args.source, len(program.encode()), program.resources)
