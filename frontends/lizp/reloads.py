"""Remove discarded readbacks from validated scalar IR."""

from .ir import Instruction, Op


def drop_discarded_reloads(code: tuple[Instruction, ...]) -> tuple[Instruction, ...]:
    """Preserve STORE and its producer; drop only a same-slot LOAD and DROP.

    An intervening LABEL prevents the match, so no branch can enter a removed
    instruction. The net stack effect and the store's span are unchanged.
    """
    out = []
    i = 0
    while i < len(code):
        store = code[i]
        out.append(store)
        if store.op is Op.STORE and i + 2 < len(code):
            load, drop = code[i + 1:i + 3]
            if load.op is Op.LOAD and load.operand == store.operand and drop.op is Op.DROP:
                i += 3
                continue
        i += 1
    return tuple(out)
