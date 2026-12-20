import unittest

from frontends.lizp.ir import Behavior, Cell, Effects, Entry, Instruction, Native, Op, Profile, Scalar, Slot
from frontends.lizp.package import emit_package
from frontends.lizp.private_slots import prune_unread_private_slots
from frontends.lizp.reader import Span


SPAN = Span("private slot test", 0, 0, 1, 1)


def ins(op, operand=None):
    return Instruction(op, operand, SPAN)


class PrivateSlotsTest(unittest.TestCase):
    def test_keeps_effects_cross_entry_reads_and_persistent_ordinals(self):
        i32 = Scalar.I32
        literal = Cell(i32, 1)
        capture = Native("test.read", 1, (), i32, Effects.INLINE_SAFE)
        slots = tuple(Slot(Cell(i32, 0), name, SPAN) for name in ("state", None, None, None))
        update = Entry(None, 0, Profile.THREAD, (), None, (
            ins(Op.PUSH, literal), ins(Op.STORE, 1),
            ins(Op.NATIVE, capture), ins(Op.STORE, 2),
            ins(Op.PUSH, literal), ins(Op.STORE, 3),
            ins(Op.PUSH, literal), ins(Op.STORE, 0), ins(Op.HALT),
        ))
        read = Entry("read", 1, Profile.THREAD, (), i32, (ins(Op.LOAD, 3), ins(Op.HALT)))
        original = Behavior("example", 91, (update, read), slots, (capture,))
        after = prune_unread_private_slots(original)
        self.assertEqual(after.slots, (slots[0], slots[3]))
        self.assertEqual(after.entries[0].code, (
            ins(Op.NATIVE, capture), ins(Op.DROP), ins(Op.PUSH, literal), ins(Op.STORE, 1),
            ins(Op.PUSH, literal), ins(Op.STORE, 0), ins(Op.HALT),
        ))
        self.assertEqual(after.entries[1].code, (ins(Op.LOAD, 1), ins(Op.HALT)))
        normal = emit_package(original)
        optimized = emit_package(original, optimize_private_slots=True)
        self.assertEqual(normal.data[4:6], optimized.data[4:6])
        self.assertEqual(optimized.report.entries[0].fuel, normal.report.entries[0].fuel - 2)
        self.assertEqual(optimized.report.data_cells, 2)
        self.assertEqual(optimized.report.binding_slots, 1)

    def test_label_prevents_removing_literal_and_retains_native_effects(self):
        i32 = Scalar.I32
        code = (
            ins(Op.PUSH, Cell(i32, 4)), ins(Op.JMP, 0), ins(Op.LABEL, 0),
            ins(Op.STORE, 0), ins(Op.HALT),
        )
        entry = Entry(None, 0, Profile.THREAD, (), None, code)
        original = Behavior("example", 91, (entry,), (Slot(Cell(i32, 0), None, SPAN),), ())
        after = prune_unread_private_slots(original)
        self.assertEqual(after.entries[0].code, (*code[:3], ins(Op.DROP), ins(Op.HALT)))
        emit_package(original, optimize_private_slots=True)

    def test_optimizer_does_not_hide_invalid_input(self):
        i32 = Scalar.I32
        entry = Entry(None, 0, Profile.THREAD, (), None, (
            ins(Op.PUSH, Cell(Scalar.BOOL, 0)), ins(Op.STORE, 0), ins(Op.HALT),
        ))
        original = Behavior("example", 91, (entry,), (Slot(Cell(i32, 0), None, SPAN),), ())
        with self.assertRaisesRegex(ValueError, "STORE underflow or type mismatch"):
            emit_package(original, optimize_private_slots=True)


if __name__ == "__main__":
    unittest.main()
