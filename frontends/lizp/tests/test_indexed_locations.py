import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from frontends.lizp.machine_contract import analyze_contract, read_contract
from frontends.lizp.reader import Diagnostic
from frontends.lizp.trait_build import compile_trait_behavior, read_trait
from frontends.lizp.vm_build import analyze_vm
from samples.host.indexed_locations.run import boundaries, indexed_policy, provisioning
from tools import bvm_package as p


ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "samples/host/indexed_locations"
ARGS = "((src (const sensor)) (dst sensor) (from u32) (to u32) (value u32) (apply bool))"


class IndexedLocationsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.source = self.directory / "behavior.lizp"
        self.trait_path = self.directory / "trait.lizp"
        self.trait_text = (SAMPLE / "trait.lizp").read_text()
        self.trait_path.write_text(self.trait_text)

    def compile(self, body, *, prelude="", **options):
        self.source.write_text(f"{prelude}\n(behavior run :requires indexed-board :args {ARGS} {body})")
        return compile_trait_behavior(self.source, read_trait(self.trait_path), **options)[0]

    def test_source_is_typed_and_does_not_escape(self):
        for body, error in (
            ("(aref (field dst history) apply)", "requires.*u32|expected.*u32"),
            ("(aref (field dst history) (i32 1))", "requires.*u32|expected.*u32"),
            ("(aref dst to)", "aref requires a declared native array"),
            ("(field (field dst channels) duty)", "requires aref"),
            ("(field dst history)", "not scalar values"),
            ("(aref (field dst commands) to)", "write-only"),
            ("(setf (aref (field src history) to) value)", "read-only"),
            ("(setf (aref (field dst channels) to) value)", "borrowed aggregate"),
            ("(let ((item (aref (field dst channels) to))) item)", "not scalar values"),
            ("(with-slots ((x duty) (x limit)) (aref (field dst channels) to) x)", "duplicate"),
            ("(with-slots ((x limit)) (aref (field dst channels) to) (setf x value))", "read-only"),
            ("(with-slots ((x duty)) (aref (field src channels) to) (setf x value))", "read-only"),
            ("(board.apply (aref (field src channels) from) value (aref (field src channels) to))",
             "wrong type or rights"),
            ("(board.apply (aref (field dst channels) from) value (aref (field dst channels) to))",
             "overlap"),
            ("(progn (let ((item (aref (field dst channels) to))) (field item duty)) (field item duty))",
             "binding or lexical alias"),
        ):
            with self.subTest(body=body), self.assertRaisesRegex(Diagnostic, error):
                self.compile(body)

    def test_write_only_setf_keeps_the_result_without_reading_the_place(self):
        for body in ("(setf (aref (field dst commands) to) value)",
                     "(progn (setf (aref (field dst commands) to) value) value)"):
            with self.subTest(body=body):
                compiled = self.compile(body)
                _, _, section, code = boundaries(compiled.data)
                _, places, _ = p.location_records(compiled.data[section:code], compiled.report.data_cells,
                                                    4, indexed=True)
                self.assertEqual(list(places.values()), [p.WRITE])
                self.assertEqual(compiled.report.selection_slots, 1)
                self.assertEqual(compiled.report.private_cells, int(not body.startswith("(progn")))

    def test_unused_record_still_enters_a_checked_selection(self):
        compiled = self.compile("(let ((unused (aref (field dst channels) to))) value)")
        _, _, section, code = boundaries(compiled.data)
        _, places, plans = p.location_records(compiled.data[section:code], compiled.report.data_cells,
                                               4, indexed=True)
        self.assertEqual(list(places.values()), [0])
        self.assertEqual(plans.enters, ((0, 65535),))
        # LOAD index argument, ENTER, LOAD result argument, LEAVE, HALT.
        self.assertEqual(compiled.data[code:], b"\x02\x01\0\x08\0\0\x02\x02\0\x09\0")

    def test_slots_skip_binding_metadata_during_macro_expansion(self):
        compiled = self.compile(
            "(with-slots ((alias duty)) (aref (field dst channels) to) (setf alias value))",
            prelude="(defmacro alias () `0)", tier="templates")
        self.assertEqual(compiled.report.selection_slots, 1)

    def test_setf_expands_index_expressions(self):
        for target in ("(aref (field dst history) INDEX)",
                       "(field (aref (field dst channels) INDEX) duty)"):
            with self.subTest(target=target):
                body = f"(setf {target} value)"
                expanded = self.compile(body.replace("INDEX", "(board.index to)"))
                macro = self.compile(body.replace("INDEX", "(fetch-index)"),
                                     prelude="(defmacro fetch-index () `(board.index to))", tier="templates")
                self.assertEqual(macro, expanded)

    def test_bad_slot_bindings_retain_macro_trace(self):
        for slots in ("(duty duty)", "((x duty enabled))"):
            macro = f"(defmacro bad () `(with-slots {slots} (aref (field dst channels) to) value))"
            with self.subTest(slots=slots), self.assertRaisesRegex(Diagnostic, "with-slots") as caught:
                self.compile("(bad)", prelude=macro, tier="templates")
            self.assertTrue(caught.exception.trace)

    def test_provisioning_infers_sibling_reuse_and_nested_peak(self):
        self.compile(
            "(progn (aref (field src history) from) "
            " (let ((a (aref (field src channels) from))) "
            "   (board.apply a value (aref (field dst channels) to))))")
        source = self.source
        vm = self.directory / "machine.lizp"
        consumer = self.directory / "contract.lizp"

        def analyze(extra=""):
            vm.write_text(f"(vm test :implements indexed-board {extra})")
            outputs, _ = analyze_vm(vm, declarations="board_api.h", trait_path=self.trait_path,
                                    known_behavior_sources=[source], export_machine_contract=True)
            return {name: data for name, data, _ in outputs}

        outputs = analyze()
        report = json.loads(outputs["vm_resources.json"])
        self.assertEqual(report["capacities"][":selection-slots"], 2)
        self.assertEqual(report["native_lifetimes"]["scope_slots"], 2)
        self.assertEqual(report["memory"]["private_components"]["selection_uint16_cells"], 2)
        consumer.write_bytes(outputs["machine-contract.lizp"])
        files, _ = analyze_contract(source, contract_path=consumer)
        contract = read_contract(consumer)
        p.analyze_fixed(dict((name, data) for name, data, _ in files)["package.bvmp"],
                        provisioning(contract), locations=indexed_policy(contract))
        with self.assertRaisesRegex(Diagnostic, "does not fit known workload requirement 2"):
            analyze(":selection-slots 1")
        consumer.write_bytes(outputs["machine-contract.lizp"].replace(b":selection-slots 2", b":selection-slots 1"))
        with self.assertRaisesRegex(Diagnostic, "behavior requires 2, machine limit is 1"):
            analyze_contract(source, contract_path=consumer)
        consumer.write_bytes(outputs["machine-contract.lizp"].replace(b":selection-slots 2", b""))
        with self.assertRaisesRegex(Diagnostic, "requires :selection-slots"):
            read_contract(consumer)

    def test_schema_rejects_non_arrays_and_earlier_profiles(self):
        for text, error in (
            (self.trait_text.replace(":extent 4", ":extent 0", 1), "array extent must be"),
            (self.trait_text.replace(":extent 4", ":extent 65536", 1), "array extent must be"),
            (self.trait_text.replace(":extent 4", ":extent t", 1), "array extent must be"),
            (self.trait_text.replace(":package-version 6", ":package-version 5"), "unknown.*:extent"),
            (self.trait_text.replace(":package-version 6", ":package-version 5")
             .replace(":extent 4 ", "").replace(":extent 3 ", ""), "read or read-write"),
        ):
            self.trait_path.write_text(text)
            with self.subTest(error=error), self.assertRaisesRegex(Diagnostic, error):
                read_trait(self.trait_path)
        self.trait_path.write_text(self.trait_text.replace(":extent 4 ", "", 1))
        with self.assertRaisesRegex(Diagnostic, "aref requires a declared native array"):
            self.compile("(aref (field dst history) to)")

    @unittest.skipUnless(shutil.which("cc"), "requires a C11 compiler")
    def test_generated_witness_checks_array_shape_type_and_alignment(self):
        outputs, _ = analyze_vm(SAMPLE / "machine.lizp", declarations="board_api.h",
                                trait_path=self.trait_path, behavior_source=SAMPLE / "initial.lizp")
        for name, data, _ in outputs:
            (self.directory / name).write_text(data)
        text = (SAMPLE / "board_api.h").read_text()
        history = "uint16_t history[4]"
        flexible = text.replace(f"    {history};\n", "").replace(
            "    struct channel spares[3];", "    struct channel spares[3];\n    uint16_t history[];")
        cases = [(text.replace(history, decl), error) for decl, error in (
            (history, None), ("uint16_t history[5]", "type mismatch"),
            ("uint32_t history[4]", "type mismatch"), ("uint16_t *history", "type mismatch"),
            ("const uint16_t history[4]", "must be writable"),
            ("uint8_t byte; __attribute__((packed)) uint16_t history[4]", "alignment mismatch"))]
        cases.append((flexible, "incomplete type"))
        for header, error in cases:
            with self.subTest(error=error):
                (self.directory / "board_api.h").write_text(header)
                result = subprocess.run(
                    ["cc", "-std=c11", "-pedantic-errors", "-fsyntax-only", "-I", ROOT / "core",
                     "-I", ROOT / "libraries/std", self.directory / "bvm_machine_indexed_sample.c"],
                    capture_output=True, text=True)
                if error is None:
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(error, result.stderr)


if __name__ == "__main__":
    unittest.main()
