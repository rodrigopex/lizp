import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from frontends.lizp.machine_contract import analyze_contract
from frontends.lizp.reader import Diagnostic
from frontends.lizp.vm_build import analyze_vm


ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "samples/host/memory"


class MemoryPlanningTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.vm = self.directory / "machine.lizp"
        self.known = self.directory / "known.lizp"

    def analyze(self, fields="", **options):
        self.vm.write_text(f"(vm test :implements arithmetic {fields})", encoding="ascii")
        files, _ = analyze_vm(self.vm, declarations="board_api.h",
                              trait_path=SAMPLE / "trait.lizp", **options)
        return {name: data for name, data, _ in files}

    def test_automatic_only_uses_compatible_workloads(self):
        self.known.write_text(
            "(behavior foreign :requires other :input x (invalid-name x))\n"
            "(behavior typed :requires arithmetic :args ((x u32)) x)\n"
            "(behavior simple :requires arithmetic :input x (math.add x (u32 1)))\n"
            "(behavior expensive :requires arithmetic :input x (math.add x (math.scale x)))",
            encoding="ascii")
        files = self.analyze(":fuel 5", known_behavior_sources=[self.known, self.known])
        report = json.loads(files["vm_resources.json"])
        plan = report["memory"]
        self.assertEqual([row["behavior"] for row in plan["known_workloads"]], ["simple"])
        self.assertIsNone(plan["private_cap_bytes"])
        caps = report["capacities"]
        self.assertEqual(plan["private_components"]["arena_minimum_uint32_cells"],
                         caps[":stack-cells"] + caps[":data-cells"])
        self.assertEqual(plan["shared_minimum_bytes"], caps[":scratch-bytes"])
        self.assertNotIn("static uint8_t bvm_machine_test_scratch", files["bvm_machine_test.c"])
        with self.assertRaisesRegex(Diagnostic, "package v3 requires :args"):
            self.analyze(":preload typed", plan_memory=True, behavior_source=self.known)

    def test_typed_zero_cell_report_matches_physical_layout(self):
        self.vm.write_text("(vm test :implements no-op :preload idle :memory 512)", encoding="ascii")
        self.known.write_text("(behavior idle :requires no-op :args () (progn))", encoding="ascii")
        trait = self.directory / "trait.lizp"
        trait.write_text("(vm-trait no-op :id 9602 :args () :result void)", encoding="ascii")
        outputs, _ = analyze_vm(self.vm, declarations="bvm.h", trait_path=trait,
                                behavior_source=self.known)
        files = {name: contents for name, contents, _ in outputs}
        report = json.loads(files["vm_resources.json"])
        self.assertEqual(report["capacities"][":stack-cells"], 0)
        self.assertEqual(report["capacities"][":data-cells"], 0)
        self.assertEqual(report["memory"]["private_components"]["arena_minimum_uint32_cells"], 1)
        self.assertIn('BVM_MACHINE_TEST_CELLS >= 1u', files["bvm_machine_test.c"])

    def test_capped_held_out_headroom_is_not_part_of_export(self):
        files = self.analyze(":memory 568 :preload accumulate :fuel 160",
                             behavior_source=SAMPLE / "known.lizp", export_machine_contract=True)
        report = json.loads(files["vm_resources.json"])
        self.assertEqual(report["memory"]["private_cap_bytes"], 568)
        self.assertEqual(report["memory"]["runtime_ceilings"][":data-cells"], 65535)
        contract = self.directory / "machine-contract.lizp"
        contract.write_bytes(files["machine-contract.lizp"])
        self.assertNotIn(b":memory", files["machine-contract.lizp"])
        with self.assertRaisesRegex(Diagnostic, "machine.*(data|binding|package|scratch|stack)"):
            analyze_contract(SAMPLE / "updates.lizp", contract_path=contract, behavior_name="dense")

    def test_require_preload_compatible_workload_or_cap(self):
        with self.assertRaisesRegex(Diagnostic, ":compact requires a compatible"):
            self.analyze(":compact t :memory 568 :fuel 160")
        with self.assertRaisesRegex(Diagnostic, ":compact requires t or nil"):
            self.analyze(":compact 1")
        with self.assertRaisesRegex(Diagnostic, "requires a compatible known workload"):
            self.analyze(plan_memory=True)
        with self.assertRaisesRegex(Diagnostic, "explicit :fuel"):
            self.analyze(":memory 568")
        with self.assertRaisesRegex(Diagnostic, ":memory must be"):
            self.analyze(":memory 0 :fuel 160")

    def test_compact_caps_simultaneous_cells_without_spending_spare_budget(self):
        updates = SAMPLE / "updates.lizp"
        files = self.analyze(":compact t :memory 1024", known_behavior_sources=[updates],
                             export_machine_contract=True)
        report = json.loads(files["vm_resources.json"])
        limits = report["capacities"]
        self.assertEqual((limits[":stack-cells"], limits[":data-cells"], limits[":arena-cells"]),
                         (8, 50, 52))
        for key in (":stack-cells", ":data-cells", ":package-bytes"):
            self.assertEqual(report["memory"]["runtime_ceilings"][key], limits[key])
        self.assertIn("uint32_t cells[52];", files["bvm_machine_test.c"])
        contract = self.directory / "machine-contract.lizp"
        contract.write_bytes(files["machine-contract.lizp"])
        for name in ("dense", "deep", "huge"):
            analyze_contract(updates, contract_path=contract, behavior_name=name)
        # Each separate limit still fits. Only the joint ceiling is too small.
        contract.write_bytes(files["machine-contract.lizp"].replace(b":arena-cells 52", b":arena-cells 51"))
        with self.assertRaisesRegex(Diagnostic, ":arena-cells: behavior requires 52"):
            analyze_contract(updates, contract_path=contract, behavior_name="dense")

    def test_compact_scopes_use_live_depth_not_sum_of_sibling_kinds(self):
        self.vm.write_text("(vm test :implements ascii-display :compact t :preload siblings)")
        owned = "(copy-structure (field input calibration))"
        text = "(make-string-buffer 12)"
        declaration = "(behavior siblings :requires ascii-display :args ((input (const reading)) (fail bool))"
        self.known.write_text(f"{declaration} (let ((c {owned})) (sample.adjust c)) "
                              f"(let ((b {text})) (display.text b)) (u32 0))")
        outputs, _ = analyze_vm(self.vm, declarations="board_api.h",
                                trait_path=SAMPLE.parent / "ascii_text/trait.lizp",
                                behavior_source=self.known, export_machine_contract=True)
        files = {name: data for name, data, _ in outputs}
        self.assertIn(".scope_capacity = 1,", files["bvm_machine_test.c"])
        self.assertEqual(json.loads(files["vm_resources.json"])["native_lifetimes"]["scope_slots"], 1)
        contract = self.directory / "machine-contract.lizp"
        contract.write_bytes(files["machine-contract.lizp"])
        analyze_contract(self.known, contract_path=contract)
        self.known.write_text(f"{declaration} (let ((c {owned}) (b {text})) "
                              "(sample.adjust c) (display.text b)) (u32 0))")
        with self.assertRaisesRegex(Diagnostic, ":scope-slots: behavior requires 2"):
            analyze_contract(self.known, contract_path=contract)

    @unittest.skipUnless(shutil.which("cc"), "requires a C11 compiler")
    def test_target_rejects_cap_that_cannot_fit_metadata(self):
        for cap in (1, 568):
            with self.subTest(cap=cap):
                files = self.analyze(f":memory {cap} :preload accumulate",
                                     behavior_source=SAMPLE / "known.lizp")
                for name, data in files.items():
                    (self.directory / name).write_text(data, encoding="ascii")
                result = subprocess.run(
                    ["cc", "-std=c11", "-pedantic-errors", "-fsyntax-only",
                     "-I", ROOT / "core", "-I", SAMPLE, self.directory / "bvm_machine_test.c"],
                    capture_output=True, text=True)
                if cap == 1:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(":memory cannot fit private storage", result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
