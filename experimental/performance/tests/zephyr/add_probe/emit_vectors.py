"""Build deterministic private ADD differential vectors for C admission tests."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from frontends.lizp.ir import Behavior, Cell, Effects, Entry, Instruction, Native, Op, Profile, Scalar, Slot
from frontends.lizp.package import emit_package
from frontends.lizp.reader import Span
from tools import bvm_asm, bvm_package
from emit_heavy import drop_discarded_reloads, fuse_increments, fuse_slot_products


def main():
    span = Span("ADD conformance", 0, 0, 1, 1)
    i32 = Scalar.I32
    add = Native("test.add", 1, (i32, i32), i32, Effects.INLINE_SAFE)
    slots = (Slot(Cell(i32, 0), "prior", span), Slot(Cell(i32, 99), "result", span))

    def entry(args, result, operations):
        return Entry("test", 1, Profile.THREAD, args, result,
                     tuple(Instruction(op, arg, span) for op, arg in operations))

    def pair(op, operand, imports):
        test = entry((i32, i32), i32, (
            (Op.PUSH, Cell(i32, 13)), (Op.STORE, 0), (op, operand),
            (Op.STORE, 1), (Op.LOAD, 1), (Op.HALT, None),
        ))
        return Behavior("add", 145, (test,), slots, imports)

    legacy = emit_package(pair(Op.NATIVE, add, (add,))).data
    experiment = emit_package(pair(Op.ADD_I32, None, ()), scalar_experiment="add").data
    product = emit_package(pair(Op.MUL_I32, None, ()), scalar_experiment="add-mul").data
    inc_slots = slots + (Slot(Cell(Scalar.U32, 0), "not-signed", span),)
    prefix = ((Op.PUSH, Cell(i32, 13)), (Op.STORE, 0))
    tail = ((Op.LOAD, 1), (Op.HALT, None))
    unfused = prefix + (
        (Op.LOAD, 1), (Op.PUSH, Cell(i32, 1)), (Op.ADD_I32, None), (Op.STORE, 1),
    ) + tail
    fused = prefix + ((Op.INC_I32_SLOT, 1),) + tail
    inc_control = emit_package(Behavior("inc", 147, (entry((), i32, unfused),), inc_slots, ()),
                               scalar_experiment="add-mul")
    inc = emit_package(Behavior("inc", 147, (entry((), i32, fused),), inc_slots, ()),
                       scalar_experiment="add-mul-inc")
    assert inc_control.report.entries[0].fuel == inc.report.entries[0].fuel == 8
    observe = Native("test.observe", 1, (i32, i32), i32, Effects.INLINE_SAFE)
    mul_slots = (Slot(Cell(i32, 0), "left", span), Slot(Cell(i32, 0), "right", span),
                 Slot(Cell(i32, 99), "result", span), Slot(Cell(Scalar.U32, 0), "wrong", span))

    def hybrid(product):
        code = ((Op.PUSH, Cell(i32, 37)),) + product + (
            (Op.NATIVE, observe), (Op.STORE, 2), (Op.LOAD, 2), (Op.HALT, None),
        )
        return emit_package(Behavior("hybrid", 148, (entry((), i32, code),), mul_slots, (observe,)),
                            scalar_experiment="hybrid")

    slot_stack = hybrid(((Op.LOAD, 0), (Op.LOAD, 1), (Op.MUL_I32, None)))
    slot_mixed = hybrid(((Op.MUL_PUSH_I32, (0, 1)),))
    assert slot_stack.report.entries[0].fuel == slot_mixed.report.entries[0].fuel == 8
    loads = (Instruction(Op.LOAD, 0, span), Instruction(Op.LOAD, 1, span),
             Instruction(Op.MUL_I32, None, span))
    assert fuse_slot_products(loads, mul_slots) == (Instruction(Op.MUL_PUSH_I32, (0, 1), span),)
    split = loads[:1] + (Instruction(Op.LABEL, 0, span),) + loads[1:]
    assert fuse_slot_products(split, mul_slots) == split
    candidate = entry((), i32, unfused).code[2:6]
    assert len(fuse_increments(candidate, inc_slots)) == 1
    with_label = candidate[:2] + (Instruction(Op.LABEL, 0, span),) + candidate[2:]
    assert fuse_increments(with_label, inc_slots) == with_label
    different_slot = candidate[:-1] + (Instruction(Op.STORE, 0, span),)
    assert fuse_increments(different_slot, inc_slots) == different_slot
    store, load, drop = (Instruction(Op.STORE, 0, span), Instruction(Op.LOAD, 0, span),
                         Instruction(Op.DROP, None, span))
    assert drop_discarded_reloads((store, load, drop)) == (store,)
    for retained in ((store, load), (store, Instruction(Op.LOAD, 1, span), drop),
                     (store, Instruction(Op.LABEL, 0, span), load, drop)):
        assert drop_discarded_reloads(retained) == retained
    template = emit_package(Behavior("bad", 146, (entry((), None, (
        (Op.PUSH, Cell(Scalar.BOOL, 1)), (Op.PUSH, Cell(i32, 0)),
        (Op.DROP, None), (Op.DROP, None), (Op.HALT, None),
    )),), (), ())).data
    root = Path(__file__).resolve().parents[3]
    assert (root / "core/bvm_isa_add_experiment.h").read_text() == bvm_asm.add_experiment_c_header()
    text = "ADD_I32\nHALT\n"
    encoded = bvm_asm.assemble(text, scalar_experiment="add")
    assert bvm_asm.disassemble(encoded, scalar_experiment="add") == text
    mul_text = "MUL_I32\nHALT\n"
    mul_code = bvm_asm.assemble(mul_text, scalar_experiment="add-mul")
    assert bvm_asm.disassemble(mul_code, scalar_experiment="add-mul") == mul_text
    hybrid_text = "MUL_PUSH_I32 0 256\nHALT\n"
    hybrid_code = bvm_asm.assemble(hybrid_text, scalar_experiment="hybrid")
    assert bvm_asm.disassemble(hybrid_code, scalar_experiment="hybrid") == hybrid_text
    try:
        bvm_asm.disassemble(mul_code, scalar_experiment="add")
    except bvm_asm.FormatError:
        pass
    else:
        raise AssertionError("ADD-only tooling accepted private multiplication")
    for call, argument in ((bvm_asm.assemble, text), (bvm_asm.disassemble, encoded)):
        try:
            call(argument)
        except bvm_asm.FormatError:
            pass
        else:
            raise AssertionError("ordinary ISA tooling accepted a private opcode")
    signature = bvm_package.Signature((bvm_package.Type.I32, bvm_package.Type.I32),
                                      (bvm_package.Type.I32,))
    provisioning = bvm_package.Provisioning(
        145, (bvm_package.EntryContract(1, bvm_package.Profile.THREAD, signature, 6),),
        {}, frozenset(), 256, 3, 2, 0, 256)
    for package in (experiment, product):
        bvm_package.analyze(package, provisioning, allow_scalar_experiment=True)
    try:
        bvm_package.analyze(experiment, provisioning)
    except bvm_package.AnalysisError as error:
        assert error.outcome == bvm_package.Outcome.VERSION
    else:
        raise AssertionError("ordinary host analysis accepted a private package")
    source = "".join(f"static const uint8_t {name}[] = {{"
                     + ", ".join(f"0x{x:02x}" for x in data) + "};\n"
                     for name, data in (("legacy", legacy), ("experiment", experiment), ("product", product),
                                        ("inc_control", inc_control.data), ("inc", inc.data),
                                        ("slot_stack", slot_stack.data), ("slot_mixed", slot_mixed.data),
                                        ("template", template)))
    Path(sys.argv[1]).write_text(source, encoding="ascii")


if __name__ == "__main__":
    main()
