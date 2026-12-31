import unittest

from lower import Diagnostic, LABEL, SIGNED, UNSIGNED, parse_format, read, workload


def parse(source, capacity=24):
    fmt, *args = read(source)
    return parse_format(fmt, args, capacity)


class FormatTests(unittest.TestCase):
    def test_static_fit_includes_nul(self):
        self.assertEqual(parse('"abc"', 4).literals, (b"abc",))
        self.assertEqual(parse('""', 1).literals, ())
        for source, size in (('"abc"', 3), ('"%u" input', 1),
                             ('"%d" -10', 3), ('"%s" "Test"', 4)):
            with self.subTest(source=source), self.assertRaisesRegex(Diagnostic, "including NUL"):
                parse(source, size)

    def test_byte_strings(self):
        with self.assertRaisesRegex(Diagnostic, "ASCII"):
            parse('"Ol\xe1"', 5)
        self.assertEqual(parse('"%%"', 2).literals, (b"%",))
        with self.assertRaisesRegex(Diagnostic, "NUL"):
            parse(r'"bad\u{0}end"')

    def test_dedup_and_dynamic_size(self):
        fmt = parse('"%s:%s" "OK" "OK"')
        self.assertEqual(fmt.literals, (b"OK", b":"))
        self.assertEqual(fmt.operations, (0, 1, 0))
        self.assertEqual(parse('"%u" input', 2).operations, (UNSIGNED,))
        self.assertEqual(parse('"%s%d" label (i32 input)').operations, (LABEL, SIGNED))

    def test_format_diagnostics(self):
        for source in ('input', '"%"', '"%n" input', '"%p" input', '"%*d" 1 2',
                       '"%u" "hi"', '"%d" input', '"%s" input', '"%u" -1',
                       '"%d" 2147483648', '"%u" 4294967296', '"%s"', '"hi" 1',
                       '"' + '%%' * 17 + '"'):
            with self.subTest(source=source), self.assertRaises(Diagnostic):
                parse(source)

    def test_different_lowerings_share_literals(self):
        cap, programs = workload()
        for fmt in programs.values():
            append = fmt.envelope(False, cap)
            plan = fmt.envelope(True, cap)
            self.assertEqual(append[7:], plan[7:len(append)])
            self.assertEqual(plan[len(append):], bytes(fmt.operations))
            self.assertIn("fmt.begin", fmt.lower(False))
            self.assertEqual(fmt.lower(True), "(fmt.execute input)")


if __name__ == "__main__":
    unittest.main()
