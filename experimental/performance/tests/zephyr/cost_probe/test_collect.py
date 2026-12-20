import unittest

from collect import CASES, HEAVY_CASES, INVOCATIONS, NATIVE_CASES, SCALARS, TRIALS, analyze, parse_boot


def capture(suite=None):
    cases = {None: CASES, "native": NATIVE_CASES, "heavy": HEAVY_CASES}[suite]
    suffix = "" if suite is None else f" suite={suite}"
    rows = [f"COST PROBE Hz=64000000 trials={TRIALS} invocations={INVOCATIONS}{suffix}"]
    for trial in range(TRIALS):
        for case in cases:
            cycles = 100 + trial
            if case == "add":
                cycles += 12 * SCALARS
            if case == "pass":
                cycles += 8 * SCALARS
            if case == "noop":
                cycles += (3 + trial) * SCALARS
            if case == "taken128":
                cycles += 800
            if case in ("load_store", "mul_pass", "mul"):
                cycles += {"load_store": 2, "mul_pass": 7, "mul": 10}[case] * SCALARS
            rows.append(f"COST {trial} {case} {cycles * INVOCATIONS}")
    return rows + ["COST PROBE DONE"]


class CaptureTest(unittest.TestCase):
    def test_complete_boot(self):
        boot = parse_boot("\n".join(capture()))
        self.assertIsNone(analyze([boot])["cycles_per_invocation"]["empty"]["p99"])
        report = analyze([boot] * 5)
        self.assertEqual(report["cycles_per_invocation"]["empty"],
                         {"min": 100, "p99": 120, "max": 120})
        self.assertEqual(report["p99_extra_cycles_per_taken_branch"]["taken128"], 800)
        self.assertEqual(report["p99_extra_cycles_per_checked_add_vs_drop"], 12)

    def test_native_deltas_are_paired_and_normalized(self):
        boot = parse_boot("\n".join(capture("native")))
        paired = analyze([boot] * 3)["paired_cycles_per_native_operation"]
        self.assertEqual(paired["noop_vs_empty"], {"min": 3, "median": 13, "p99": None, "max": 23})
        self.assertEqual(paired["pass_vs_drop"]["median"], 8)
        self.assertEqual(paired["checked_add_vs_pass"]["median"], 4)
        self.assertEqual(analyze([boot] * 5)["paired_cycles_per_native_operation"]
                         ["noop_vs_empty"]["p99"], 23)
        legacy = parse_boot("\n".join(capture()))
        with self.assertRaisesRegex(ValueError, "suite changed"):
            analyze([boot, legacy])

    def test_heavy_probe_uses_matched_multiplier_and_stack_controls(self):
        boot = parse_boot("\n".join(capture("heavy")))
        paired = analyze([boot])["paired_cycles_per_heavy_operation"]
        self.assertEqual(paired["load_store_vs_empty"]["median"], 2)
        self.assertEqual(paired["load_drop_vs_load_store"]["median"], -2)
        self.assertEqual(paired["checked_mul_vs_pass"]["median"], 3)

    def test_rejects_missing_out_of_order_and_bad_samples(self):
        rows = capture()
        for bad in (rows[:-1], rows[:1] + rows[2:], [rows[0], rows[2], rows[1], *rows[3:]],
                    [rows[0], "COST 0 empty 0", *rows[2:]], [rows[0], *rows]):
            with self.subTest(capture_start=bad[:3]), self.assertRaises(ValueError):
                parse_boot("\n".join(bad))


if __name__ == "__main__":
    unittest.main()
