"""Public contract schema, portable compilation and capacity boundaries."""

import contextlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import unittest

from frontends.lizp.analysis import check
from frontends.lizp.cli import main
from frontends.lizp.machine_contract import CONTRACT_FILE, read_contract
from frontends.lizp.reader import Diagnostic


ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "samples/host/machine_contract"
SLEEP = ROOT / "samples/zephyr/msleep"


class MachineContractTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.machine, self.trait, self.preload, self.behavior = (
            self.root / name for name in ("machine.lizp", "trait.lizp", "initial.lizp",
                                          "replacement.lizp"))
        for path in (self.machine, self.trait, self.preload, self.behavior):
            path.write_bytes((SAMPLE / path.name).read_bytes())
        self.declarations = "board_api.h"
        self.contract = self.root / CONTRACT_FILE

    def generate(self, directory, *, export=True, preload=True):
        command = [str(self.machine), "--emit", "vm", "--trait", str(self.trait),
                   "--declarations", self.declarations, "--out-dir", str(directory)]
        if preload:
            command.extend(("--behavior-source", str(self.preload)))
        if export:
            command.append("--export-machine-contract")
        return main(command)

    def install_contract(self):
        output = self.root / "generated"
        self.assertEqual(self.generate(output), 0)
        self.contract.write_bytes((output / CONTRACT_FILE).read_bytes())
        return self.contract.read_text(encoding="ascii"), output

    def compile(self, output, *options, trait=False):
        flag, path = ("--trait", self.trait) if trait else ("--machine-contract", self.contract)
        return main([str(self.behavior), "--emit", "package", flag, str(path), "--out-dir",
                     str(output), *options])

    def test_export_is_opt_in_and_public_only(self):
        first, exported = self.install_contract()
        plain = self.root / "plain"
        self.assertEqual(self.generate(plain, export=False), 0)
        artifacts = set(p.name for p in plain.iterdir())
        self.assertEqual(set(p.name for p in exported.iterdir()), artifacts | {CONTRACT_FILE})
        for artifact in artifacts:
            self.assertEqual((plain / artifact).read_bytes(), (exported / artifact).read_bytes())
        self.assertIn("(machine-contract monitor :version 1 :package-version 1", first)
        self.assertIn(":trait monitoring :interface-id 9300 :entry-id 1", first)
        self.assertIn(":profile thread :input type.u32 :result type.u32", first)
        self.assertIn("(native sensor.adjust :id 17 :args (type.u32) "
                      ":returns type.u32 :effects nonblocking)", first)
        self.assertIn("(library std", first)
        self.assertEqual(first.count("(native "), 21)
        for private in ("board_adjust_reading", "board_api.h", ":c-function", ":binding adapter",
                        "preload", "initial", "lz_vm_object", str(self.root)):
            self.assertNotIn(private, first)

        # Renamed private inputs and C bindings, and different preload state,
        # change the C artifact but not the public contract.
        renamed = self.root / "renamed"
        renamed.mkdir()
        self.trait = renamed / "trait.lizp"
        self.trait.write_text((SAMPLE / "trait.lizp").read_text().replace(
            "board_adjust_reading", "other_adjust_reading").replace(":binding adapter", ":binding frame"))
        self.machine = renamed / "machine.lizp"
        self.machine.write_bytes((SAMPLE / "machine.lizp").read_bytes())
        self.preload = renamed / "policy.lizp"
        self.preload.write_text((SAMPLE / "initial.lizp").read_text().replace("total 10", "total 99"))
        self.declarations = "private/new_api.h"
        self.assertEqual(self.generate(renamed / "out"), 0)
        self.assertEqual((renamed / "out" / CONTRACT_FILE).read_bytes(), first.encode("ascii"))
        self.assertNotEqual((renamed / "out/bvm_machine_monitor.c").read_bytes(),
                            (exported / "bvm_machine_monitor.c").read_bytes())

    def test_canonical_native_order_and_empty_machine_with_no_import_slots(self):
        base = self.trait.read_text().rstrip()[:-1]
        custom = ("  (defnative other.op :id 3 :args (bool i32) :returns void "
                  ":effects inline-safe :binding frame :c-function private_frame)")
        bounds = (":stack-cells 1 :data-cells 1 :binding-slots 0 "
                  ":scratch-bytes 30 :package-bytes 77 :fuel 3")
        self.machine.write_text(f"(vm monitor :implements monitoring {bounds})")
        self.trait.write_text(base + "\n" + custom + ")")
        a, b = self.root / "a", self.root / "b"
        self.assertEqual(self.generate(a, preload=False), 0)
        self.trait.write_text(base.replace("  (defnative sensor.adjust", custom +
                                          "\n  (defnative sensor.adjust") + ")")
        self.assertEqual(self.generate(b, preload=False), 0)
        contract = (a / CONTRACT_FILE).read_bytes()
        self.assertEqual(contract, (b / CONTRACT_FILE).read_bytes())
        self.assertLess(contract.index(b"(native other.op"), contract.index(b"(native sensor.adjust"))
        self.assertIn(b":args (type.bool type.i32) :returns void :effects inline-safe", contract)
        self.contract.write_bytes(contract)
        self.behavior.write_text("(behavior echo :requires monitoring :input value value)")
        out = self.root / "echo"
        self.assertEqual(self.compile(out), 0)
        self.assertEqual((out / "package.bvmp").stat().st_size, 77)
        self.assertEqual(json.loads((out / "resources.json").read_bytes())["binding_slots"], 0)

    def test_parity_with_trait_path_and_inclusive_machine_limits(self):
        original, generated = self.install_contract()
        trait, contract = self.root / "trait-build", self.root / "contract-build"
        self.assertEqual(self.compile(trait, "--behavior", "replacement", trait=True), 0)
        self.assertEqual(self.compile(contract, "--behavior", "REPLACEMENT"), 0)
        expected = {p.name: p.read_bytes() for p in trait.iterdir()}
        self.assertEqual({p.name: p.read_bytes() for p in contract.iterdir()}, expected)
        report = json.loads(expected["resources.json"])
        requirements = {
            ":stack-cells": report["stack_cells"],
            ":data-cells": report["data_cells"],
            ":binding-slots": report["binding_slots"],
            ":scratch-bytes": report["verifier_scratch_bytes"],
            ":package-bytes": report["package_bytes"],
            ":fuel": report["entries"][0]["fuel"],
        }
        self.assertEqual(report["binding_slots"], 2)
        self.assertEqual(report["entries"][0]["id"], 1)
        vm_report = json.loads((generated / "vm_resources.json").read_bytes())
        self.assertEqual(vm_report["capacities"], requirements)
        self.assertEqual(vm_report["preload_requirements"], requirements)
        self.assertEqual({key: value for key, (value, _) in read_contract(self.contract).limits.items()},
                         requirements)
        for key, limit in requirements.items():
            with self.subTest(limit=key):
                # Keep this limit itself valid; only the compiled requirement is one over.
                self.contract.write_text(original.replace(f"{key} {limit}\n", f"{key} {limit - 1}\n"))
                out = self.root / "rejected"
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                    self.compile(out)
                self.assertEqual(raised.exception.code, 1)
                self.assertRegex(stderr.getvalue(), rf"machine-contract\.lizp:\d+:\d+: {key}: "
                                 rf"behavior requires {limit}, machine limit is {limit - 1}")
                self.assertFalse(out.exists())

    def test_incompatible_or_malformed_contracts_are_located(self):
        original, _ = self.install_contract()
        row = next(line for line in original.splitlines() if "(native sensor.adjust " in line)
        std = next(line for line in original.splitlines() if "(native lizp.scalar.i32.add " in line)
        cases = (
            ("", "expected one"),
            (original + "(defmacro data () 1)", "only one"),
            (original.replace("  :fuel", "  :bogus 0 :fuel"), "unknown or duplicate"),
            (re.sub(r"  :fuel \d+\n", "", original), "requires :fuel"),
            (re.sub(r":fuel \d+", ":fuel t", original), ":fuel must be in"),
            (original.replace(":version 1", ":version 3"), ":version must be in"),
            (original.replace(":version 1", ":version 2"), ":package-version must be in"),
            (original.replace(":package-version 1", ":package-version 2"), ":package-version must be in"),
            (original.replace(":profile thread", ":profile inline"), "requires the thread profile"),
            (original.replace(":result type.u32", ":result type.i32"), "only u32"),
            (original.replace(":entry-id 1", ":entry-id 0"), ":entry-id must be in"),
            (original.replace(":interface-id 9300", ":interface-id 0"), "interface ID"),
            (original.replace(row, row + "\n" + row), "duplicate native ID"),
            (original.replace(row, row + "\n" + row.replace(":id 17", ":id 4")), "duplicate native name"),
            (original.replace(row, row + "\n" + row.replace(".adjust ", ".adjust.other ").replace(
                ":id 17", ":id 4")), "conflicts with namespace"),
            (original.replace(row, row.replace("sensor.adjust", "if.adjust")), "reserved root"),
            (original.replace(row, row.replace(":args (type.u32)", ":args (u64)")), "native type"),
            (original.replace(row, row.replace("nonblocking", "maybe")), "native effects"),
            (original.replace(row, row.replace(":id 17", ":c-function not_permitted :id 17")),
             "unknown or duplicate"),
            (original.replace(row, row.replace(":id 17", ":id 1398031361")), "library native ID"),
            (original.replace(row, row.replace("sensor.adjust", "std.adjust")), "library namespace"),
            (original.replace(row, "(defmacro sensor.adjust () 1)"), "expected \\(native"),
            (original.replace(row, "'(native sensor.adjust)"), "expected \\(native"),
            (original.replace("(library std", "(library zephyr"), "does not support"),
            (original.replace("(library std", "(library absent"), "unknown or duplicate library"),
            (original.replace("(library std", "(library std)\n  (library std"),
             "unknown or duplicate library"),
            (original.replace(std, std.replace("inline-safe", "nonblocking")), "incompatible std"),
            (original.replace(std, std.replace(":id 1398031361", ":id 5")), "incompatible std"),
            (original.replace(std, std.replace(":returns type.i32", ":returns u32")),
             "intrinsic signature mismatch"),
            (original.replace(std, ""), "incomplete std"),
        )
        for text, message in cases:
            with self.subTest(message=message):
                self.assertNotEqual(text, original)
                self.contract.write_text(text)
                with self.assertRaisesRegex(Diagnostic, message) as raised:
                    read_contract(self.contract)
                self.assertEqual(raised.exception.span.source, str(self.contract))

    def test_behavior_cannot_expand_grants_or_opt_in_to_v2(self):
        original, _ = self.install_contract()
        replacement = self.behavior.read_text()
        no_library = original[:original.index("  (library std\n")] + ")\n"
        for source, contract, expected in (
            (replacement.replace("sensor.adjust", "sensor.absent"), original, "unknown"),
            (replacement, no_library, "unknown"),
            (replacement.replace(":input reading", ":input reading :package-version 2"),
             original, "machine contract requires package v1"),
            (replacement.replace("(defvar", "(defnative sensor.absent)\n  (defvar"), original,
             "cannot redeclare"),
            (replacement.replace("requires monitoring", "requires another"), original,
             "supplied trait"),
        ):
            with self.subTest(expected=expected):
                self.behavior.write_text(source)
                self.contract.write_text(contract)
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                    self.compile(self.root / "rejected")
                self.assertEqual(raised.exception.code, 1)
                self.assertRegex(stderr.getvalue(), rf"replacement\.lizp:\d+:\d+: .*{expected}")
                self.assertFalse((self.root / "rejected").exists())

    def test_conflicts_are_usage_errors(self):
        common = ["--out-dir", str(self.root / "out")]
        flag = ["--machine-contract", str(self.contract)]
        cases = [
            ["--emit", "package", *flag, *conflict] for conflict in (
                flag, ["--trait", str(self.trait)], ["--declarations", "api.h"],
                ["--grant", "17"], ["--embedded-instance", "name"], ["--trusted-embedded"],
                ["--trim-discarded-reloads"], ["--behavior-source", str(self.preload)],
                ["--vm-source", str(self.machine)], ["--kconfig", "config.json"],
            )
        ]
        cases += [["--emit", mode, *flag] for mode in ("instance", "vm", "vm-access", "raw", "static")]
        cases.append(["--emit", "package", "--export-machine-contract"])
        for options in cases:
            with self.subTest(options=options), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    main([str(self.behavior), *common, *options])
                self.assertEqual(raised.exception.code, 2)
        self.assertFalse((self.root / "out").exists())

    def test_export_does_not_overwrite_its_machine_trait_or_preload(self):
        for role in ("machine", "trait", "preload"):
            with self.subTest(role=role):
                output = self.root / role
                output.mkdir()
                destination = output / CONTRACT_FILE
                source = getattr(self, role)
                before = source.read_bytes()
                destination.write_bytes(before)
                setattr(self, role, destination)
                try:
                    stderr = io.StringIO()
                    with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                        self.generate(output)
                    self.assertEqual(raised.exception.code, 1)
                    self.assertRegex(stderr.getvalue(),
                                     r"machine-contract\.lizp:1:1: output .* would replace its input")
                    self.assertEqual(destination.read_bytes(), before)
                    self.assertEqual(list(output.iterdir()), [destination])
                finally:
                    setattr(self, role, source)

    def test_export_checks_symlink_and_hard_link_aliases_before_writing(self):
        for kind in ("symlink", "hardlink"):
            with self.subTest(kind=kind):
                output = self.root / kind
                output.mkdir()
                destination = output / CONTRACT_FILE
                before = self.trait.read_bytes()
                try:
                    if kind == "symlink":
                        destination.symlink_to(self.trait)
                    else:
                        os.link(self.trait, destination)
                except OSError as exc:
                    self.skipTest(f"{kind} unavailable: {exc}")
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                    self.generate(output)
                self.assertEqual(raised.exception.code, 1)
                self.assertRegex(stderr.getvalue(),
                                 r"trait\.lizp:1:1: output .* would replace its input")
                self.assertEqual(self.trait.read_bytes(), before)
                self.assertEqual(list(output.iterdir()), [destination])

    def test_package_does_not_overwrite_its_contract(self):
        original, _ = self.install_contract()
        self.contract = self.root / "package.bvmp"
        self.contract.write_text(original, encoding="ascii")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            self.compile(self.root)
        self.assertEqual(raised.exception.code, 1)
        self.assertRegex(stderr.getvalue(), r"package\.bvmp:1:1: output .* would replace its input")
        self.assertEqual(self.contract.read_bytes(), original.encode("ascii"))
        self.assertFalse((self.root / "resources.json").exists())
        self.assertFalse((self.root / "package.inc").exists())

    def test_export_does_not_write_to_two_names_for_one_output(self):
        target = self.root / "bvm_machine_monitor.c"
        target.write_bytes(b"previous output")
        try:
            self.contract.symlink_to(target)
        except OSError as exc:
            self.skipTest(f"symlink unavailable: {exc}")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            self.generate(self.root)
        self.assertEqual(raised.exception.code, 1)
        self.assertIn("outputs alias one another:", stderr.getvalue())
        self.assertEqual(target.read_bytes(), b"previous output")
        self.assertFalse((self.root / "vm_resources.json").exists())

    def test_export_rejects_sealed_and_sleep_enabled_machines(self):
        for sample, sealed, header in ((SAMPLE, True, "board_api.h"), (SLEEP, False, "app.h")):
            with self.subTest(sample=sample.name):
                self.machine.write_text((sample / "machine.lizp").read_text().rstrip().removesuffix(")")
                                        + (" :sealed t)" if sealed else ")"))
                self.trait.write_bytes((sample / ("trait.lizp" if sealed else "sleepy.lizp")).read_bytes())
                self.preload.write_bytes((sample / ("initial.lizp" if sealed else "policy.lizp")).read_bytes())
                self.declarations = header
                out = self.root / "rejected"
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                    self.generate(out)
                self.assertEqual(raised.exception.code, 1)
                self.assertRegex(stderr.getvalue(), r"machine\.lizp:1:1: .*requires a replaceable machine")
                self.assertFalse(out.exists())

    def test_analysis_resolves_relative_contract_and_checks_overrides(self):
        original, _ = self.install_contract()
        arguments = [self.behavior.name, "--emit", "package", "--machine-contract",
                     self.contract.name, "--out-dir", "editor-output"]
        self.assertEqual(check(arguments, directory=self.root), ())
        issue, = check(arguments, directory=self.root, overrides={
            self.contract.name: original.replace(":profile thread", ":profile inline")})
        self.assertEqual(issue.location.file, str(self.contract))
        self.assertIn("thread profile", issue.message)
        self.assertFalse((self.root / "editor-output").exists())

    def test_analysis_detects_conflict_with_unsaved_trait(self):
        arguments = [self.machine.name, "--emit", "vm", "--trait", CONTRACT_FILE,
                     "--declarations", self.declarations, "--behavior-source", self.preload.name,
                     "--export-machine-contract", "--out-dir", "."]
        self.assertFalse(self.contract.exists())
        issue, = check(arguments, directory=self.root,
                       overrides={CONTRACT_FILE: self.trait.read_text()})
        self.assertEqual(issue.location.file, str(self.contract))
        self.assertIn("would replace its input", issue.message)
        self.assertFalse(self.contract.exists())
        self.assertFalse((self.root / "vm_resources.json").exists())
