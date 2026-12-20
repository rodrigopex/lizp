import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from compare import EXPECTED
from timing import SAMPLING_TRACE, HEAVY_RESULTS, check_capture, compiler_options, select_variants, summarize


def good_capture():
    lines = ["DWT HZ 64000000"]
    for label, cycles in (("first", 1000), ("steady", 900)):
        lines += [f"CYCLES {label} {cycles}", f"STACK {label} 240/2048"]
        lines += [f"TRACE {label} {i} {fan} {fault} {report}"
                  for i, (fan, fault, report) in enumerate(EXPECTED)]
    return lines + ["CONTROLLER DONE"]


class TimingCaptureTests(unittest.TestCase):
    def test_checked_capture(self):
        sample = check_capture(good_capture(), "test")
        self.assertEqual(sample["first"], {
            "cycles": 1000, "stack_used": 240, "stack_capacity": 2048,
        })
        self.assertEqual(sample["steady"]["cycles"], 900)

    def test_rejects_bad_capture(self):
        good = good_capture()
        for old, new in (
            ("DWT HZ 64000000", "DWT HZ 32768"),
            ("CYCLES first 1000", "CYCLES steady 1000"),
            ("CYCLES first 1000", "CYCLES first 0"),
            ("CYCLES first 1000", "CYCLES first 4294967296"),
            ("CYCLES steady 900", ""),
            ("TRACE first 0 0 0 0", "TRACE first 0 0 0 -1"),
            ("CONTROLLER DONE", "CONTROLLER FAILED"),
        ):
            with self.subTest(new=new), self.assertRaises(ValueError):
                check_capture([new if line == old else line for line in good], "test")

    def test_summary_defers_p99_until_enough_samples(self):
        sample = check_capture(good_capture(), "test")
        samples = [{"variant": "verified", **sample,
                    "first": {"cycles": cycles, "stack_used": 240}}
                   for cycles in range(101, 201)]
        self.assertIsNone(summarize(samples[:99])["verified"]["first"]["p99"])
        self.assertEqual(summarize(samples)["verified"]["first"]["p99"], 199)
        self.assertIsNone(summarize(samples, screen=True)["verified"]["first"]["p99"])

    def test_screen_requires_an_explicit_reference_candidate_and_lua(self):
        available = ("c", "trusted", "verified", "lua", "verified-lto", "lua-lto")
        selected = ["verified", "verified-lto", "lua-lto"]
        self.assertEqual(select_variants(available, selected, screen=True), tuple(selected))
        self.assertEqual(select_variants(available, None), available)
        for invalid in (None, ["verified", "lua"], ["verified", "verified-lto"],
                        ["verified", "verified", "lua"], ["verified", "missing", "lua"]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                select_variants(available, invalid, screen=True)

    def test_heavy_requires_exact_results_and_publication_ticks(self):
        lines = ["DWT HZ 64000000"]
        for label in ("first", "steady"):
            lines += [f"CYCLES {label} 1000", f"STACK {label} 240/2048"]
            lines += [f"JOB {label} {job} {25 * (job + 1)} {result} 3875"
                      for job, result in enumerate(HEAVY_RESULTS)]
        lines += ["HEAVY DONE"]
        self.assertEqual(check_capture(lines, "test", "heavy")["first"]["cycles"], 1000)
        correct = "JOB steady 0 25 838332356 3875"
        for wrong in ("JOB steady 0 24 838332356 3875", "JOB steady 0 25 838332357 3875",
                      "JOB steady 0 25 838332356 3874", ""):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                check_capture([wrong if line == correct else line for line in lines],
                              "test", "heavy")


    def test_sampling_rejects_wrong_callback_or_failed_state(self):
        lines = ["DWT HZ 64000000"]
        for label in ("first", "steady"):
            lines += [f"CYCLES {label} 1000", f"STACK {label} 240/2048"]
            lines += [f"{kind} {label} " + " ".join(map(str, row))
                      for kind, *row in SAMPLING_TRACE]
            lines.append(f"NATIVES {label} 7 4")
        lines.append("SAMPLING DONE")
        sample = check_capture(lines, "test", "sampling")["steady"]
        self.assertEqual((sample["device_calls"], sample["scalar_native_calls"]), (7, 4))
        for good, bad in (
            ("CALL steady 0 12 101 -34", "CALL steady 0 12 101 0"),
            ("CALL steady 1 13 0 0", ""),
            ("STEP steady 0 -34 1000 0 0 0", "STEP steady 0 -34 1000 0 0 1"),
            ("NATIVES steady 7 4", "NATIVES steady 8 4"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_capture([bad if line == good else line for line in lines], "test", "sampling")

    def test_debounce_checks_every_returned_sample(self):
        # Golden outputs for the five fixed input traces, in their replay order.
        expected = ("0" * 64, "00" + "1" * 62, "0" * 64,
                    "0" * 10 + "1" * 14 + "000", "0000001111110000000001110")
        lines = ["DWT HZ 64000000"]
        for label in ("first", "steady"):
            lines += [f"CYCLES {label} 1000", f"STACK {label} 240/2048"]
            lines += [f"DEBOUNCE {label} {i} {result}" for i, result in enumerate(expected)]
        lines.append("DEBOUNCE DONE")
        self.assertEqual(check_capture(lines, "test", "debounce")["steady"]["cycles"], 1000)
        lines[-2] += "0"
        with self.assertRaisesRegex(ValueError, "debounce outputs"):
            check_capture(lines, "test", "debounce")

    def test_flag_preflight_distinguishes_lto_from_local_isr(self):
        with TemporaryDirectory() as root:
            build = Path(root)
            (build / "zephyr").mkdir()
            config = build / "zephyr/.config"
            local = "CONFIG_SIZE_OPTIMIZATIONS=y\nCONFIG_ISR_TABLES_LOCAL_DECLARATION=y\n"
            config.write_text(local + "# CONFIG_LTO is not set\n", encoding="utf-8")
            expected = {"SIZE_OPTIMIZATIONS": True, "SPEED_OPTIMIZATIONS": False,
                        "LTO": False, "ISR_TABLES_LOCAL_DECLARATION": True}
            self.assertEqual(compiler_options(build), expected)
            config.write_text(local + "CONFIG_LTO=y\n", encoding="utf-8")
            self.assertEqual(compiler_options(build), {**expected, "LTO": True})


if __name__ == "__main__":
    unittest.main()
