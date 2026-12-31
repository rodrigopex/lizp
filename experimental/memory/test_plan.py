from pathlib import Path
import json
import subprocess
import tempfile
import unittest

from plan import HERE, ROOT, Needs, generate, packages, peak, plan, read_trait, read


class Planning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trait = read_trait(HERE / "trait.lizp")
        cls.known = {name: Needs.of(pkg) for name, pkg in packages(cls.trait).items()}

    def machine(self, options, known=None):
        node, = read(f"(vm app :implements arithmetic {options})")
        return plan(node, self.known if known is None else known, self.trait)

    def test_auto_sealed_infers_both_limits(self):
        m = self.machine(":preload accumulate :sealed t")
        self.assertEqual((m.memory, m.fuel, m.bindings, m.fixed, m.pool), (None, 7, 1, 25, 21))
        self.assertEqual(m.pool, peak(None, self.known["accumulate"]))

    def test_cover_all_transitions_not_just_each_preload(self):
        m = self.machine(":preload accumulate :fuel 64")
        self.assertEqual((m.fixed, m.pool), (56, 52))
        requirements = [peak(a, b) for a in self.known.values() for b in self.known.values()]
        self.assertEqual(m.pool, max(requirements))
        self.assertGreater(m.pool, max(peak(None, n) for n in self.known.values()))
        self.assertEqual(self.machine(":fuel 7").pool, 31)

    def test_manual_and_unknown_packages(self):
        m = self.machine(":memory 512 :fuel 64", {})
        self.assertEqual((m.memory, m.pool), (512, 2))
        with self.assertRaisesRegex(ValueError, ":memory"):
            self.machine(":fuel 64", {})
        # On a fresh machine data and scratch need not coexist.
        large = Needs(stack=5, data=100, scratch=83, bindings=1, fuel=5)
        self.assertEqual(peak(None, large), 105)
        self.assertEqual(peak(large, large), 122)

    def test_shared_sizing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            plans = generate(out)
            report = json.loads((out / "plan.json").read_text())
            self.assertEqual(report["shared_scratch_bytes"], 166)
            self.assertEqual([m.execution for m in plans], [11, 4, 4, 1])
            # Preloads and all known automatic transitions fit independently
            # of which machine used the shared area most recently.
            for m in plans:
                if m.preload:
                    needs = self.known[m.preload]
                    self.assertLessEqual(needs.scratch, report["shared_scratch_bytes"])
                    self.assertLessEqual(needs.run, m.execution)
            self.assertEqual(self.machine(":fuel 7").scratch, 82)
            # The held-out programs must not inflate the automatic reserve.
            self.assertEqual(report["held_out"]["deep"]["scratch"], 210)
            self.assertEqual(report["held_out"]["large"]["data"], 54)
            self.assertGreater(report["held_out"]["huge"]["scratch"], 512)

    def test_invalid_configuration(self):
        for text in (":memory 0 :fuel 64", ":memory -1 :fuel 64", ":memory t :fuel 64",
                     ":memory 512 :memory 32 :fuel 64", ":memory 512", ":sealed t",
                     ":sealed 1 :fuel 64", ":preload unknown :fuel 64",
                     ":preload compute :fuel 10", ":place-slots 3 :fuel 64", ":fuel 1"):
            with self.subTest(options=text), self.assertRaises(ValueError):
                self.machine(text)

    def test_target_layout_enforces_total_cap(self):
        # Query the actual host C layout instead of assuming a pointer width.
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            cmd = ["cc", "-std=c11", "-DPOOLED", "-I", HERE, "-I", out, "-I", ROOT / "core",
                   "-I", ROOT / "libraries/std", "-x", "c", "-", "-o", out / "size"]
            c = ('#include "storage.h"\n#include <stdio.h>\n'
                 'int main(void) { printf("%zu", sizeof(app)); return 0; }\n')

            def compile_size(budget):
                generate(out, f"(vm app :implements arithmetic :preload accumulate :sealed t {budget})")
                return subprocess.run(cmd, input=c, capture_output=True, text=True)

            result = compile_size("")
            self.assertEqual(result.returncode, 0, result.stderr)
            minimum = int(subprocess.check_output([out / "size"]))
            for budget in (minimum, minimum + 1):
                result = compile_size(f":memory {budget}")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(int(subprocess.check_output([out / "size"])), minimum)
            for budget in (minimum - 1, 1):
                result = compile_size(f":memory {budget}")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("insufficient memory", result.stderr)


if __name__ == "__main__":
    unittest.main()
