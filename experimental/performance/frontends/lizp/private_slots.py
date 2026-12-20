"""Prune unobservable writes to compiler-owned storage in validated IR."""

from dataclasses import replace

from .ir import Behavior, Instruction, Op


def prune_unread_private_slots(behavior: Behavior) -> Behavior:
    """Preserve every persistent slot and any private slot read by any entry.

    Inputs have already passed package analysis. Native wrappers cannot read
    slots and have no access to execution storage. Preserve their evaluation,
    along with other potential faults, even if their results are unused.
    """
    reads = {ins.operand for entry in behavior.entries for ins in entry.code
             if ins.op in (Op.LOAD, Op.INC_I32_SLOT)}
    reads.update(slot for entry in behavior.entries for ins in entry.code
                 if ins.op is Op.MUL_PUSH_I32 for slot in ins.operand)
    dead = {i for i, slot in enumerate(behavior.slots)
            if slot.persistent_name is None and i not in reads}
    if not dead:
        return behavior

    slots = []
    remap = {}
    for i, slot in enumerate(behavior.slots):
        if i not in dead:
            # Persistent cells occupy the prefix in compiler-generated IR.
            if slot.persistent_name is not None and len(slots) != i:
                return behavior
            remap[i] = len(slots)
            slots.append(slot)

    def rewrite(code: tuple[Instruction, ...]) -> tuple[Instruction, ...]:
        out: list[Instruction] = []
        for i, ins in enumerate(code):
            if ins.op is Op.STORE and ins.operand in dead:
                # An intervening label would be an instruction boundary and
                # would prevent removal of the producer.
                if i > 0 and code[i - 1].op is Op.PUSH:
                    out.pop()
                else:
                    out.append(replace(ins, op=Op.DROP, operand=None))
            elif ins.op in (Op.LOAD, Op.STORE, Op.INC_I32_SLOT):
                out.append(replace(ins, operand=remap[ins.operand]))
            elif ins.op is Op.MUL_PUSH_I32:
                left, right = ins.operand
                out.append(replace(ins, operand=(remap[left], remap[right])))
            else:
                out.append(ins)
        return tuple(out)

    return replace(behavior, slots=tuple(slots),
                   entries=tuple(replace(entry, code=rewrite(entry.code))
                                 for entry in behavior.entries))
