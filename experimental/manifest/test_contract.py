"""Host-only checks; no SDK, discovery tools or generated files needed."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from contract import Contract, Operation, ReadField, STD, parse


LIMITS = {":stack-cells": 2, ":data-cells": 1, ":binding-slots": 3,
          ":scratch-bytes": 190, ":package-bytes": 149, ":fuel": 12}
MONITOR = Contract(
    "monitoring", 1, "monitor", LIMITS,
    ReadField("sample", 1, "valid", 7, "bool", "sample.valid"),
    (Operation("sample.valid", 1, (), "bool", "nonblocking"),
     Operation("sensor.read", 2, ("u32",), "i32", "nonblocking")), STD)
HOT = HERE.parent / "lockfile/hot.lizp"


class ContractTests(unittest.TestCase):
    def test_round_trip_and_boundary(self):
        text = MONITOR.render()
        self.assertEqual(parse(text), MONITOR)
        self.assertEqual(parse(text).render(), text)
        package, _ = parse(text).compile(HOT)
        self.assertEqual(len(package.data), 149)
        self.assertEqual(package.report.entries[0].code_bytes, 52)

    def test_each_capacity_one_short(self):
        for key, n in LIMITS.items():
            with self.subTest(limit=key), self.assertRaisesRegex(ValueError, key):
                text = MONITOR.render().replace(f"{key} {n}", f"{key} {n - 1}")
                parse(text).compile(HOT)

    def test_reject_malformed_or_unsupported(self):
        text = MONITOR.render()
        for before, after in (
            (":version 1", ":version 2"),
            (":package-version 1", ":package-version 2"),
            (":profile thread", ":profile inline"),
            (":implements monitoring", ":implements another"),
            (":stack-cells 2", ":data-cells 2"),
            (":fuel 12", ":fuel 0"),
            (":data-cells 1", ""),
            ("sensor.read :id 2", "sensor.read :id 1"),
            ("sensor.read :id 2", "sensor.read :id 1398031361"),
            ("sensor.read :id 2", "sample.valid :id 2"),
            ("sensor.read :id 2", "sensor.read :id 0"),
            (":type bool", ":type i32"),
            (":read sample.valid", ":write sample.valid"),
            (":read sample.valid", ":read sensor.read"),
            ("1398031361", "777"),
            ("nonblocking", "unreviewed"),
            ("(vm monitor", "(vm monitor :sealed t"),
        ):
            with self.subTest(change=after), self.assertRaises(ValueError):
                parse(text.replace(before, after))
        with self.assertRaises(ValueError):
            parse(text + text)

    def test_unauthorized_function_and_wrong_type(self):
        with self.assertRaisesRegex(ValueError, "alarm.activate"):
            MONITOR.compile(HERE / "alarm.lizp")
        with self.assertRaisesRegex(ValueError, "type mismatch"):
            MONITOR.compile(HERE / "wrong-type.lizp")


if __name__ == "__main__":
    unittest.main()
