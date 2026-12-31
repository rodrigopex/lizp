from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from ledger import Request, build, decode


READ = Request("ops", "read", "temperature:celsius")
FETCH = Request("ops", "fetch", "temperature:celsius", "read")
ALARM = Request("ops", "alarm", "alarm:activate")
TRAIT = Request("traits", "monitoring", "u32 -> u32")


class LedgerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "lizp.lock"

    def auto(self, *requests, retire=()):
        return build(self.path, "auto", requests, lambda ids, sealed: ids, retire=retire)

    def dev(self, *requests, directory="build"):
        def generate(ids, sealed):
            self.assertFalse(sealed)
            return ids["traits", "monitoring"], ids

        return build(self.path, "dev", [TRAIT, *requests], generate,
                     build_dir=self.path.parent / directory)

    def test_dev_stable_local_ids_without_published_history(self):
        self.path.write_bytes(b"not read by dev")
        first, ids = self.dev(READ)
        second, renamed = self.dev(ALARM, FETCH)
        self.assertEqual(first, second)
        self.assertGreater(first, 0x80000001)
        self.assertEqual(ids["ops", "read"], renamed["ops", "fetch"])
        with patch.object(Path, "replace", side_effect=AssertionError("unnecessary write")):
            self.assertEqual(self.dev(FETCH, ALARM), (second, renamed))
        self.assertEqual(self.path.read_bytes(), b"not read by dev")

    def test_dev_session_isolation_and_reset(self):
        with patch("ledger.secrets.randbelow", side_effect=[5, 6, 5, 9]):
            original, _ = self.dev(READ)
            other, _ = self.dev(READ, directory="other")
            self.assertNotEqual(original, other)
            # Even a repeated random draw must invalidate the prior session.
            changed = Request("ops", "read", "temperature:fahrenheit")
            after, _ = self.dev(changed)
            self.assertNotEqual(original, after)
            self.assertEqual(self.dev(changed)[0], after)
            (self.path.parent / "build/lizp.lock").unlink()
            self.assertNotEqual(self.dev(changed)[0], after)
        self.assertFalse(self.path.exists())

    def test_dev_clean_rename_and_invalid_declarations(self):
        first = self.dev(FETCH)
        self.assertEqual(self.dev(FETCH), first)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.dev(FETCH, Request("ops", "get", READ.contract, "read"))
        with self.assertRaisesRegex(ValueError, "still declared"):
            self.dev(READ, FETCH)
        self.assertEqual(self.dev(FETCH), first)

    def test_dev_no_reset_on_failed_build_or_bad_ledger(self):
        first = self.dev(READ)
        directory = self.path.parent / "build"
        with self.assertRaises(RuntimeError):
            build(self.path, "dev", [TRAIT, Request("ops", "read", "other")],
                  Mock(side_effect=RuntimeError("compile failed")), build_dir=directory)
        self.assertEqual(self.dev(READ), first)
        local = directory / "lizp.lock"
        with self.assertRaisesRegex(ValueError, "unsupported"):
            build(local, "frozen", [TRAIT, READ], Mock())
        local.write_bytes(b"broken")
        with self.assertRaises(ValueError):
            self.dev(READ)
        self.assertEqual(local.read_bytes(), b"broken")
        with self.assertRaisesRegex(ValueError, "application lock"):
            self.dev(READ, directory=".")

    def test_scratch_does_not_consult_or_replace_history(self):
        self.path.write_bytes(b"not even a ledger")
        self.assertEqual(build(self.path, "scratch", [FETCH], lambda ids, sealed: (ids, sealed)),
                         ({("ops", "fetch"): 1}, True))
        self.assertEqual(self.path.read_bytes(), b"not even a ledger")

    def test_sorting_and_namespaces(self):
        field = Request("fields", "read", "bool")
        ids = self.auto(READ, field, ALARM)
        self.assertEqual(ids, {("ops", "read"): 2, ("ops", "alarm"): 1, ("fields", "read"): 1})
        other = self.path.with_name("other.lock")
        build(other, "auto", [ALARM, READ, field], lambda *_: None)
        self.assertEqual(other.read_bytes(), self.path.read_bytes())

    def test_rename_addition_board_absence_and_noop(self):
        self.auto(READ)
        ids = self.auto(ALARM, FETCH)
        self.assertEqual(ids, {("ops", "fetch"): 1, ("ops", "alarm"): 2})
        with patch.object(Path, "replace", side_effect=AssertionError("unnecessary write")):
            self.auto(FETCH)
            self.auto(Request("ops", "fetch", READ.contract))
            self.assertEqual(build(self.path, "frozen", [FETCH, ALARM], lambda i, _: i), ids)
        with self.assertRaisesRegex(ValueError, "reserved"):
            self.auto(READ)

    def test_conflicts_do_not_partially_add(self):
        self.auto(READ)
        before = self.path.read_bytes()
        for requests in ([ALARM, Request("ops", "read", "temperature:fahrenheit")],
                         [READ, FETCH], [FETCH, Request("ops", "get", READ.contract, "read")],
                         [ALARM, ALARM], [Request("ops", "fetch", "other", "read")]):
            with self.subTest(requests=requests), self.assertRaises(ValueError):
                self.auto(*requests)
            self.assertEqual(self.path.read_bytes(), before)

    def test_retired_id_not_reallocated(self):
        self.auto(READ)
        self.auto(retire=[("ops", "read")])
        self.assertTrue(decode(self.path.read_bytes())[0].retired)
        self.assertEqual(self.auto(ALARM)[("ops", "alarm")], 2)
        with self.assertRaisesRegex(ValueError, "reserved"):
            self.auto(READ)
        with self.assertRaisesRegex(ValueError, "unknown rename"):
            self.auto(FETCH)

    def test_frozen_fails_before_generation(self):
        generate = Mock()
        with self.assertRaisesRegex(ValueError, "missing"):
            build(self.path, "frozen", [READ], generate)
        self.assertFalse(self.path.exists())
        self.auto(READ)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "stale"):
            build(self.path, "frozen", [FETCH], generate)
        generate.assert_not_called()
        self.assertEqual(self.path.read_bytes(), before)

    def test_failure_before_or_during_publication(self):
        self.auto(READ)
        before = self.path.read_bytes()
        with self.assertRaises(RuntimeError):
            build(self.path, "auto", [ALARM], Mock(side_effect=RuntimeError("compile failed")))
        with patch.object(Path, "replace", side_effect=OSError("rename failed")), self.assertRaises(OSError):
            self.auto(ALARM)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_malformed_history_not_reinitialized(self):
        for data in (b"", b"(lizp-lock 2)", b'(lizp-lock 1 (active "ops" 0 "x" "t"))',
                     b'(lizp-lock 1 (reserved "ops" 1 "x" "t") (active "ops" 1 "y" "t"))'):
            self.path.write_bytes(data)
            with self.assertRaises(ValueError):
                self.auto(READ)
            self.assertEqual(self.path.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
