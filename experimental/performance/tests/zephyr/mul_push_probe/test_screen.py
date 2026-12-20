import unittest

from screen import CASES, INVOCATIONS, REPEATS, TRIALS, parse


def capture():
    rows = [f"MUL PROBE Hz=64000000 trials={TRIALS} invocations={INVOCATIONS} repeats={REPEATS}"]
    rows += [f"MUL {trial} {case} {100 + trial}"
             for trial in range(TRIALS) for case in CASES]
    return rows + ["MUL PROBE DONE"]


class ScreenTest(unittest.TestCase):
    def test_valid(self):
        result = parse("\n".join(capture()))
        self.assertEqual(result["store"], list(range(100, 100 + TRIALS)))

    def test_rejects_bad_order_bad_values_and_incomplete_boot(self):
        rows = capture()
        for bad in (rows[:-1], [rows[0], rows[2], rows[1], *rows[3:]],
                    [rows[0], "MUL 0 store 4294967296", *rows[2:]],
                    rows + ["MUL PROBE FAILED"]):
            with self.subTest(bad=bad[:3]), self.assertRaises(ValueError):
                parse("\n".join(bad))


if __name__ == "__main__":
    unittest.main()
