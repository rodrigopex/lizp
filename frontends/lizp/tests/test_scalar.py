"""Check scalar rules without a behavior, native catalog, or package."""
import unittest

from frontends.lizp.reader import Diagnostic, Span
from frontends.lizp.scalar import (
    LIMIT_VALUES, Cell, Scalar, integer_binary, integer_cast, literal, representable_integer_types,
)


BOOL, I32, U32 = Scalar.BOOL, Scalar.I32, Scalar.U32
IMIN, IMAX, UMAX = -2147483648, 2147483647, 4294967295
EXPR = Span("scalar.lizp", 0, 9, 1, 1)
RIGHT = Span("scalar.lizp", 7, 8, 1, 8)


class ScalarTests(unittest.TestCase):
    def binary(self, op, typ, left, right):
        return integer_binary(op, Cell(typ, left), Cell(typ, right), EXPR, right_span=RIGHT)

    def assert_diagnostic(self, caught, message, span):
        self.assertEqual(caught.exception.message, message)
        self.assertEqual(caught.exception.span, span)

    def test_contextual_literals_and_bounds(self):
        self.assertEqual(LIMIT_VALUES, {
            "i32.min": Cell(I32, IMIN), "i32.max": Cell(I32, IMAX),
            "u32.min": Cell(U32, 0), "u32.max": Cell(U32, UMAX),
        })
        self.assertEqual(literal(IMAX, EXPR), Cell(I32, IMAX))
        self.assertEqual(literal(IMIN, EXPR), Cell(I32, IMIN))
        self.assertEqual(literal(0, EXPR, expected=U32), Cell(U32, 0))
        self.assertEqual(literal(UMAX, EXPR, expected=U32), Cell(U32, UMAX))
        for value, expected in (
            (IMIN - 1, None), (IMAX + 1, None), (UMAX, None), (-1, U32), (UMAX + 1, U32),
        ):
            with self.subTest(value=value, expected=expected):
                with self.assertRaises(Diagnostic) as caught:
                    literal(value, RIGHT, expected=expected)
                self.assert_diagnostic(caught, f"integer literal out of range for {(expected or I32).value}",
                                       RIGHT)
        for value, types in (
            (IMIN - 1, set()), (-1, {I32}), (0, {I32, U32}), (IMAX, {I32, U32}),
            (IMAX + 1, {U32}), (UMAX, {U32}), (UMAX + 1, set()),
        ):
            with self.subTest(value=value):
                self.assertEqual(representable_integer_types(value), types)

    def test_checked_arithmetic(self):
        for typ, op, left, right, result in (
            (I32, "+", IMAX - 1, 1, IMAX), (I32, "+", IMIN + 1, -1, IMIN),
            (I32, "-", IMIN + 1, 1, IMIN), (I32, "-", 0, -IMAX, IMAX),
            (I32, "*", -1073741824, 2, IMIN), (I32, "*", IMIN, 0, 0),
            (U32, "+", UMAX - 1, 1, UMAX), (U32, "-", UMAX, UMAX, 0),
            (U32, "*", 65537, 65535, UMAX),
        ):
            with self.subTest(typ=typ, op=op, left=left, right=right):
                self.assertEqual(self.binary(op, typ, left, right), Cell(typ, result))
        for typ, op, left, right in (
            (I32, "+", IMAX, 1), (I32, "+", IMIN, -1), (I32, "-", IMIN, 1),
            (I32, "-", IMAX, -1), (I32, "*", IMIN, -1), (I32, "*", -1073741825, 2),
            (U32, "+", UMAX, 1), (U32, "-", 0, 1), (U32, "*", 65536, 65536),
        ):
            with self.subTest(typ=typ, op=op, left=left, right=right):
                with self.assertRaises(Diagnostic) as caught:
                    self.binary(op, typ, left, right)
                self.assert_diagnostic(caught, f"checked arithmetic overflow for {typ.value}", EXPR)

    def test_division_truncates_toward_zero_and_locates_failures(self):
        for typ, left, right, result in (
            (I32, 7, 3, 2), (I32, -7, 3, -2), (I32, 7, -3, -2), (I32, -7, -3, 2),
            (I32, -1, 2, 0), (I32, IMIN, 1, IMIN), (I32, IMIN, IMIN, 1),
            (U32, UMAX, 2, 2147483647), (U32, 1, UMAX, 0),
        ):
            with self.subTest(typ=typ, left=left, right=right):
                self.assertEqual(self.binary("/", typ, left, right), Cell(typ, result))
        for typ, left in ((I32, IMIN), (U32, UMAX), (U32, 0)):
            with self.subTest(typ=typ, left=left):
                with self.assertRaises(Diagnostic) as caught:
                    self.binary("/", typ, left, 0)
                self.assert_diagnostic(caught, "division by zero", RIGHT)
        with self.assertRaises(Diagnostic) as caught:
            self.binary("/", I32, IMIN, -1)
        self.assert_diagnostic(caught, "checked arithmetic overflow for type.i32", EXPR)

    def test_comparisons_at_signed_and_unsigned_boundaries(self):
        for typ, low, high in ((I32, IMIN, IMAX), (U32, 0, UMAX)):
            for op, results in (
                ("=", (0, 1, 0)), ("/=", (1, 0, 1)), ("<", (1, 0, 0)), ("<=", (1, 1, 0)),
                (">", (0, 0, 1)), (">=", (0, 1, 1)),
            ):
                for (left, right), result in zip(((low, high), (high, high), (high, low)), results):
                    with self.subTest(typ=typ, op=op, left=left, right=right):
                        actual = self.binary(op, typ, left, right)
                        self.assertEqual(actual, Cell(BOOL, result))
                        self.assertIs(type(actual.value), int)

    def test_explicit_casts_separate_loss_from_bit_conversion(self):
        for dest, value, source, expected, lossy in (
            (U32, UMAX, None, UMAX, False),
            (U32, -1, None, UMAX, True),
            (I32, 4294967297, None, 1, True),
            (I32, -4294967297, None, -1, True),
            (I32, 2147483648, U32, IMIN, True),
            (I32, UMAX, U32, -1, True),
            (I32, IMAX, U32, IMAX, False),
            (U32, IMIN, I32, 2147483648, True),
            (U32, 0, I32, 0, False),
            (I32, IMIN, I32, IMIN, False),
            (I32, None, U32, None, True),
            (U32, None, U32, None, False),
        ):
            with self.subTest(dest=dest, value=value, source=source):
                converted, warning = integer_cast(dest, value, EXPR, source=source)
                self.assertEqual(converted, None if expected is None else Cell(dest, expected))
                if lossy:
                    self.assertIsNotNone(warning)
                    self.assertEqual(warning.message, f"potentially lossy explicit cast to {dest.value}")
                    self.assertEqual(warning.span, EXPR)
                else:
                    self.assertIsNone(warning)
        self.assertEqual(Cell(I32, IMIN).bits, 2147483648)
        self.assertEqual(Cell(I32, -1).bits, UMAX)

    def test_no_implicit_boolean_or_integer_conversion(self):
        for value, result in ((True, 1), (False, 0)):
            actual = literal(value, EXPR)
            self.assertEqual(actual, Cell(BOOL, result))
            self.assertIs(type(actual.value), int)
        for call, message in (
            (lambda: literal(True, EXPR, expected=I32), "expected type.i32, got type.bool"),
            (lambda: literal(1, EXPR, expected=BOOL), "expected type.bool, got type.i32/type.u32"),
            (lambda: self.binary("=", BOOL, 1, 1), "expected type.i32/type.u32, got type.bool"),
            (lambda: integer_binary("<", Cell(U32, 1), Cell(I32, 0), EXPR),
             "expected type.u32, got type.i32"),
            (lambda: integer_cast(U32, True, EXPR), "expected type.i32/type.u32, got type.bool"),
            (lambda: integer_cast(I32, 1, EXPR, source=BOOL),
             "expected type.i32/type.u32, got type.bool"),
            (lambda: integer_cast(BOOL, 1, EXPR, source=I32),
             "expected type.i32/type.u32, got type.bool"),
        ):
            with self.subTest(message=message):
                with self.assertRaises(Diagnostic) as caught:
                    call()
                self.assert_diagnostic(caught, f"type mismatch: {message}", EXPR)
