import unittest
from dataclasses import replace

from frontends.lizp.ir import Cell, Effects, Instruction, Native, ObjectCall, Op, Profile, Scalar, TextCall
from frontends.lizp.lower import lower_sources
from frontends.lizp.package import emit_package
from frontends.lizp.reloads import drop_discarded_reloads
from frontends.lizp.resolve import EntryBinding, FixtureExports, FixtureInterface
from tools.bvm_package import (
    AnalysisError, Effect, EntryContract, NativeContract,
    Profile as ContractProfile, Provisioning, Signature, Type,
    analyze, analyze_code_resources, interface_fingerprint, Outcome,
)


def compile_one(source):
    result = lower_sources(
        {"test.lizp": source}, fixtures=FixtureExports(),
        interfaces=(FixtureInterface("demo", 7, (EntryBinding(None, 0),)),))
    return result.behaviors[0]


class PackageEmitterTests(unittest.TestCase):
    def test_discards_only_unused_assignment_value(self):
        behavior = compile_one("(behavior demo (defvar n 0) (setf n 2) (setf n 3))")
        code = behavior.entries[0].code
        self.assertEqual([ins.op for ins in code], [
            Op.PUSH, Op.STORE, Op.LOAD, Op.DROP, Op.PUSH, Op.STORE, Op.LOAD, Op.HALT,
        ])
        self.assertEqual(drop_discarded_reloads(code), code[:2] + code[4:])
        reference = emit_package(behavior)
        candidate = emit_package(behavior, trim_discarded_reloads=True)
        self.assertEqual(candidate.report.package_bytes, reference.report.package_bytes - 4)
        self.assertEqual(candidate.report.entries[0].fuel, reference.report.entries[0].fuel - 2)
        self.assertEqual(candidate.report.data_cells, reference.report.data_cells)

    def test_discarded_reload_keeps_producer_and_control_flow(self):
        span = compile_one("(behavior demo 1)").entries[0].code[0].span
        producer = Instruction(Op.NATIVE, Native("test.read", 20, (), Scalar.U32,
                                                 Effects.INLINE_SAFE), span)
        store = Instruction(Op.STORE, 0, span)
        load = Instruction(Op.LOAD, 0, span)
        drop = Instruction(Op.DROP, None, span)
        self.assertEqual(drop_discarded_reloads((producer, store, load, drop)),
                         (producer, store))
        for code in ((store, Instruction(Op.LABEL, 0, span), load, drop),
                     (store, replace(load, operand=1), drop), (store, load)):
            with self.subTest(code=code):
                self.assertEqual(drop_discarded_reloads(code), code)

    def test_deterministic_bytes_across_type_spellings_and_exact_analysis(self):
        first = emit_package(compile_one("(behavior demo (defvar n 2 :type u32) n)"))
        second = emit_package(compile_one("(behavior demo (defvar n 2 :type type.u32) n)"))
        self.assertEqual(first.data, second.data)
        self.assertEqual(first.report.package_bytes, len(first.data))
        self.assertEqual(first.report.data_cells, 1)
        self.assertEqual(first.report.persistent_cells, 1)
        self.assertEqual(first.report.private_cells, 0)
        entry = first.report.entries[0]
        fixture = Provisioning(
            7, (EntryContract(0, ContractProfile.THREAD,
                              Signature(results=(Type.U32,)), entry.fuel),), {},
            frozenset(), len(first.data), first.report.stack_cells, 1, 0,
            first.report.verifier_scratch_bytes)
        accepted = analyze(first.data, fixture)
        self.assertEqual(accepted.entries[0].stack_cells, entry.stack_cells)
        with self.assertRaises(AnalysisError) as error:
            analyze(first.data, Provisioning(
                7, fixture.entries, {}, frozenset(), len(first.data),
                max(0, first.report.stack_cells - 1), 1, 0,
                first.report.verifier_scratch_bytes))
        self.assertEqual(error.exception.outcome, Outcome.STACK_CAPACITY)
        with self.assertRaises(AnalysisError) as error:
            analyze(first.data, Provisioning(
                7, (EntryContract(0, ContractProfile.THREAD,
                                  Signature(results=(Type.U32,)), entry.fuel - 1),),
                {}, frozenset(), len(first.data), first.report.stack_cells, 1, 0,
                first.report.verifier_scratch_bytes))
        self.assertEqual(error.exception.outcome, Outcome.FUEL_CAPACITY)

    def test_labeled_entry_slices_are_entry_local(self):
        behavior = compile_one("""(behavior demo
          (defvar flag t :type bool)
          (if flag 1 2))""")
        duplicate = replace(behavior.entries[0], id=9, name="named")
        packaged = emit_package(replace(behavior, entries=(duplicate, behavior.entries[0])))
        self.assertTrue(any(ins.op is Op.LABEL for ins in behavior.entries[0].code))
        self.assertEqual([entry.id for entry in packaged.report.entries], [0, 9])
        self.assertEqual(packaged.report.entries[0].code_bytes,
                         packaged.report.entries[1].code_bytes)
        self.assertIn(6, packaged.data[-sum(e.code_bytes for e in packaged.report.entries):])

    def test_rejects_invalid_wire_properties_before_narrowing(self):
        behavior = compile_one("(behavior demo 1)")
        bad = type(behavior)(
            behavior.name, 1 << 32, behavior.entries, behavior.slots, behavior.imports)
        with self.assertRaisesRegex(ValueError, "interface ID"):
            emit_package(bad)

    def test_rejects_mismatched_native_operands_and_disallowed_effects(self):
        behavior = compile_one("(behavior demo 1)")
        span = behavior.entries[0].code[0].span
        native = Native("native.original", 21, (), None, Effects.NONBLOCKING)
        mismatched = Native("native.renamed", 21, (), None, Effects.NONBLOCKING)
        call = Instruction(Op.NATIVE, mismatched, span)
        entry = replace(behavior.entries[0],
                        code=(call, behavior.entries[0].code[-1]))
        with self.assertRaisesRegex(ValueError, "not a declared import"):
            emit_package(replace(behavior, entries=(entry,), imports=(native,)))

        blocking = replace(native, effects=Effects.MAY_BLOCK)
        with self.assertRaisesRegex(ValueError, "MAY_BLOCK"):
            emit_package(replace(behavior, imports=(blocking,)))

        inline_entry = replace(
            behavior.entries[0], profile=Profile.INLINE,
            code=(Instruction(Op.NATIVE, native, span), behavior.entries[0].code[-1]))
        with self.assertRaisesRegex(ValueError, "INLINE"):
            emit_package(replace(behavior, entries=(inline_entry,), imports=(native,)))

    def test_rejects_malformed_ir_types_before_sorting_or_encoding(self):
        behavior = compile_one("(behavior demo 1)")
        valid = Native("native.valid", 21, (), None, Effects.NONBLOCKING)
        for bad_native in (
                replace(valid, id=True), replace(valid, id=1.0),
                replace(valid, effects=0), replace(valid, effects=Profile.THREAD),
                replace(valid, args=(True,)), replace(valid, result=True)):
            with self.subTest(native=bad_native):
                with self.assertRaises(ValueError):
                    emit_package(replace(behavior, imports=(bad_native,)))

        push = behavior.entries[0].code[0]
        bad_literal = replace(push, operand=Cell(Scalar.I32, True))
        with self.assertRaisesRegex(ValueError, "literal"):
            emit_package(replace(behavior, entries=(replace(
                behavior.entries[0], code=(bad_literal,) + behavior.entries[0].code[1:]),)))

        bad_operation = replace(push, op="PUSH")
        with self.assertRaisesRegex(ValueError, "instruction or operation"):
            emit_package(replace(behavior, entries=(replace(
                behavior.entries[0], code=(bad_operation,) + behavior.entries[0].code[1:]),)))
        with self.assertRaisesRegex(ValueError, "entry ID"):
            emit_package(replace(behavior, entries=(replace(behavior.entries[0], id=True),)))

    def test_rejects_ungranted_native_operand_projections(self):
        behavior = compile_one("(behavior demo 1)")
        entry = behavior.entries[0]
        native = Native("native.sink", 21, (), None, Effects.NONBLOCKING)
        for version, text in ((1, False), (5, False), (6, True)):
            for call in (TextCall(native, b"not an ordinary argument"), ObjectCall(native, ())):
                with self.subTest(version=version, call=call), self.assertRaisesRegex(ValueError, "no .* grant"):
                    body = replace(entry, id=0 if version == 1 else 1,
                                   code=(Instruction(Op.NATIVE, call, entry.code[0].span), *entry.code))
                    emit_package(replace(behavior, entries=(body,), imports=(native,)),
                                 package_version=version, text=text)

    def test_public_analysis_helpers_validate_canonical_inputs_and_lengths(self):
        entry0 = EntryContract(0, ContractProfile.THREAD, Signature(), 10)
        entry2 = EntryContract(2, ContractProfile.INLINE, Signature(), 10)
        native4 = NativeContract(4, Effect.INLINE_SAFE, Signature())
        native3 = NativeContract(3, Effect.NONBLOCKING, Signature())
        self.assertEqual(
            interface_fingerprint(7, (entry2, entry0), (native4, native3)),
            interface_fingerprint(7, (entry0, entry2), (native3, native4)))
        with self.assertRaisesRegex(ValueError, "duplicate entry"):
            interface_fingerprint(7, (entry0, entry0), ())
        with self.assertRaisesRegex(ValueError, "interface ID"):
            interface_fingerprint(True, (entry0,), ())

        empty = analyze_code_resources(b"\x00", (), (), 0,
                                       ContractProfile.THREAD, Signature())
        self.assertEqual((empty.instruction_count, empty.stack_cells, empty.fuel), (1, 0, 1))
        with self.assertRaisesRegex(ValueError, "1..65535"):
            analyze_code_resources(b"", (), (), 0, ContractProfile.THREAD, Signature())
        maximum_stream = b"\x01\x01\x00\x00\x00\x00\x04" * 9362 + b"\x00"
        max_result = analyze_code_resources(
            maximum_stream, (), (), 0, ContractProfile.THREAD, Signature())
        self.assertEqual(len(maximum_stream), 65535)
        self.assertEqual(max_result.instruction_count, 18725)
        with self.assertRaisesRegex(ValueError, "1..65535"):
            analyze_code_resources(b"\x00" * 65536, (), (), 0,
                                   ContractProfile.THREAD, Signature())


if __name__ == "__main__":
    unittest.main()
