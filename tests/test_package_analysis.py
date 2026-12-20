from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from bvm_package import (  # noqa: E402
    AnalysisError, ConfigurationError, Effect, EntryContract, NativeContract,
    Outcome, Profile, Provisioning, Signature, Type, analyze,
)


def fixture(name: str) -> bytes:
    return bytes.fromhex((ROOT / f"spec/package-v1-{name}.hex").read_text())


def counter_provision(**changes) -> Provisioning:
    values = dict(
        interface_id=0x1001,
        entries=(
            EntryContract(0, Profile.INLINE, Signature((), (Type.U32,)), 6),
            EntryContract(7, Profile.THREAD, Signature((Type.BOOL,), (Type.U32,)), 4),
        ),
        natives={300: NativeContract(
            300, Effect.INLINE_SAFE,
            Signature((Type.U32, Type.U32), (Type.U32,)))},
        grants=frozenset({300}), package_bytes=129, stack_cells=2,
        data_cells=1, binding_slots=1, verifier_scratch_bytes=76,
    )
    values.update(changes)
    return Provisioning(**values)


def named_provision(**changes) -> Provisioning:
    values = dict(
        interface_id=0x1002,
        entries=(EntryContract(42, Profile.THREAD, Signature(), 1),),
        natives={}, grants=frozenset(), package_bytes=64, stack_cells=0,
        data_cells=0, binding_slots=0, verifier_scratch_bytes=6,
    )
    values.update(changes)
    return Provisioning(**values)


class PackageAnalysisTest(unittest.TestCase):
    def test_private_version_pairs_are_not_v1(self):
        raw = fixture("counter")
        for version in range(128, 132):
            with self.subTest(version=version):
                with self.assertRaises(AnalysisError) as caught:
                    analyze(raw[:4] + bytes((version, version)) + raw[6:], counter_provision())
                self.assertEqual(caught.exception.outcome, Outcome.VERSION)

    def test_counter_fixture_analysis_is_exact_and_repeatable(self):
        raw = fixture("counter")
        result = analyze(raw, counter_provision())
        self.assertEqual(result.interface_id, 0x1001)
        self.assertEqual(result.slot_types, (Type.U32,))
        self.assertEqual(result.imports, (300,))
        self.assertEqual(
            [(e.id, e.code_offset, e.code_length, e.instruction_count,
              e.stack_cells, e.fuel, e.scratch_bytes) for e in result.entries],
            [(0, 94, 19, 6, 2, 6, 76), (7, 113, 16, 5, 1, 4, 58)],
        )
        self.assertEqual(result, analyze(raw, counter_provision()))

    def test_named_only_zero_resource_fixture(self):
        report = analyze(fixture("named-only"), named_provision())
        self.assertEqual(report.entries[0].scratch_bytes, 6)
        self.assertEqual(report.entries[0].stack_cells, 0)

    def test_valid_trusted_collections_need_not_be_sorted(self):
        base = counter_provision()
        native = base.natives[300]
        provision = counter_provision(
            entries=tuple(reversed(base.entries)),
            natives={301: NativeContract(301, Effect.NONBLOCKING, Signature()),
                     300: native},
        )
        self.assertEqual(analyze(fixture("counter"), provision).entries[0].id, 0)

    def test_invalid_trusted_provisioning_preempts_malformed_package(self):
        valid = counter_provision()
        invalid = (
            counter_provision(interface_id=0),
            counter_provision(entries=valid.entries + (valid.entries[0],)),
            counter_provision(grants=frozenset({300, 301})),
            counter_provision(package_bytes=-1),
        )
        for provision in invalid:
            with self.subTest(provision=provision):
                with self.assertRaises(ConfigurationError):
                    analyze(b"", provision)
                with self.assertRaises(AnalysisError) as caught:
                    analyze(b"", valid)
                self.assertEqual(caught.exception.outcome, Outcome.FORMAT)

    def test_registry_and_descriptor_ids_must_agree(self):
        invalid = counter_provision(natives={
            300: NativeContract(301, Effect.INLINE_SAFE,
                               Signature((Type.U32, Type.U32), (Type.U32,)))})
        with self.assertRaises(ConfigurationError):
            analyze(b"", invalid)

    def test_wire_and_trusted_admission_outcomes(self):
        raw = fixture("counter")
        cases = (
            (raw + b"\0", counter_provision(), Outcome.PACKAGE_CAPACITY),
            (raw[:-1], counter_provision(), Outcome.FORMAT),
            (raw[:4] + b"\x02" + raw[5:], counter_provision(), Outcome.VERSION),
            (raw, counter_provision(verifier_scratch_bytes=75), Outcome.VERIFY_SCRATCH),
            (raw, counter_provision(data_cells=0), Outcome.DATA_CAPACITY),
            (raw, counter_provision(binding_slots=0), Outcome.BINDING_CAPACITY),
            (raw, counter_provision(stack_cells=1), Outcome.STACK_CAPACITY),
            (raw, counter_provision(entries=(
                EntryContract(0, Profile.INLINE, Signature((), (Type.U32,)), 5),
                EntryContract(7, Profile.THREAD, Signature((Type.BOOL,), (Type.U32,)), 4),
            )), Outcome.FUEL_CAPACITY),
            (raw, counter_provision(grants=frozenset()), Outcome.CAPABILITY),
        )
        for data, provision, expected in cases:
            with self.subTest(outcome=expected):
                with self.assertRaises(AnalysisError) as caught:
                    analyze(data, provision)
                self.assertEqual(caught.exception.outcome, expected)

    def test_independent_hand_authored_code_and_flow_cases(self):
        raw = fixture("counter")
        mutations = (
            (114, 0x0A, Outcome.CONTROL_FLOW),  # branch into operand
            (114, 0x00, Outcome.CONTROL_FLOW),  # backward branch
            (128, 0x04, Outcome.CONTROL_FLOW),  # missing fallthrough
            (94, 0x03, Outcome.STACK_SHAPE),   # STORE underflow
            (98, 0x01, Outcome.STACK_SHAPE),   # native type order matters
            (56, 0x01, Outcome.STACK_CLAIM),
            (58, 0x05, Outcome.FUEL_CLAIM),
            (95, 0x01, Outcome.CODE),          # invalid slot ordinal
            (104, 0x01, Outcome.CODE),         # invalid import ordinal
        )
        for at, value, expected in mutations:
            changed = bytearray(raw)
            changed[at] = value
            with self.subTest(offset=at, outcome=expected):
                with self.assertRaises(AnalysisError) as caught:
                    analyze(bytes(changed), counter_provision())
                self.assertEqual(caught.exception.outcome, expected)

    def test_join_and_halt_shape_are_distinct(self):
        raw = bytearray(fixture("counter"))
        # Hand-authored vector's valid join shape, then make the false arm i32.
        raw[12] = 27
        raw[68] = 20
        raw[72] = 6
        raw[123] = 1
        # Increase total code size and package extent as prescribed by vector.
        changed = bytes(raw[:12] + (39).to_bytes(2, "little") + raw[14:])
        changed = changed[:68] + (20).to_bytes(2, "little") + changed[70:]
        changed = changed[:72] + (6).to_bytes(2, "little") + changed[74:]
        changed = changed[:128] + bytes.fromhex("04 02 00 00 00") + changed[129:]
        provision = counter_provision(package_bytes=133, stack_cells=2,
                                      entries=(
                                          EntryContract(0, Profile.INLINE,
                                                        Signature((), (Type.U32,)), 6),
                                          EntryContract(7, Profile.THREAD,
                                                        Signature((Type.BOOL,), (Type.U32,)), 6),
                                      ),
                                      verifier_scratch_bytes=76)
        with self.assertRaises(AnalysisError) as caught:
            analyze(changed, provision)
        self.assertEqual(caught.exception.outcome, Outcome.STACK_SHAPE)
        self.assertIn("incompatible incoming", str(caught.exception))

    def test_bad_halt_shape_without_join(self):
        raw = bytearray(fixture("named-only"))
        raw[12:14] = (7).to_bytes(2, "little")
        raw[54:56] = (7).to_bytes(2, "little")
        raw[56:58] = (1).to_bytes(2, "little")
        raw[58:60] = (2).to_bytes(2, "little")
        changed = bytes(raw[:63]) + bytes.fromhex("01 02 00 00 00 00 00")
        provision = named_provision(package_bytes=70, stack_cells=1,
                                    verifier_scratch_bytes=25,
                                    entries=(EntryContract(42, Profile.THREAD,
                                                           Signature(), 2),))
        with self.assertRaises(AnalysisError) as caught:
            analyze(changed, provision)
        self.assertEqual(caught.exception.outcome, Outcome.STACK_SHAPE)
        self.assertIn("HALT", str(caught.exception))

    def test_effect_and_structural_precedence(self):
        raw = bytearray(fixture("counter"))
        raw[88] = 0  # mismatch fingerprint, use the spec's matching digest
        raw[18:50] = bytes.fromhex(
            "c6 b4 0c 07 e6 c7 68 4e de 82 c8 71 c3 ea 3d 7d "
            "d8 36 3f a4 1d 11 2b e8 01 a4 14 3c 9c 59 06 6c"
        )
        provision = counter_provision(natives={
            300: NativeContract(300, Effect.NONBLOCKING,
                               Signature((Type.U32, Type.U32), (Type.U32,)))})
        with self.assertRaises(AnalysisError) as caught:
            analyze(bytes(raw), provision)
        self.assertEqual(caught.exception.outcome, Outcome.PROFILE)
        # Later entry's invalid edge has precedence over an earlier profile fault.
        raw[114] = 10
        with self.assertRaises(AnalysisError) as caught:
            analyze(bytes(raw), provision)
        self.assertEqual(caught.exception.outcome, Outcome.CONTROL_FLOW)

    def test_may_block_import_is_rejected_after_structure_checks(self):
        raw = bytearray(fixture("counter"))
        raw[88] = 1
        raw[18:50] = bytes.fromhex(
            "23 be e9 f2 bc 63 f4 0e 70 f1 ca 24 55 e3 e9 88 "
            "13 63 37 8d 64 4d 37 3c e6 6d 05 01 f8 37 6b b4"
        )
        provision = counter_provision(natives={
            300: NativeContract(300, Effect.MAY_BLOCK,
                               Signature((Type.U32, Type.U32), (Type.U32,)))})
        with self.assertRaises(AnalysisError) as caught:
            analyze(bytes(raw), provision)
        self.assertEqual(caught.exception.outcome, Outcome.PROFILE)


if __name__ == "__main__":
    unittest.main()
