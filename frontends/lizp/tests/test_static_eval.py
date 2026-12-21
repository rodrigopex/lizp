from collections.abc import Mapping
from fractions import Fraction
from itertools import product
from types import SimpleNamespace
import unittest

from frontends.lizp.reader import Diagnostic, ListNode, Literal, Span, Symbol, read
from frontends.lizp.scalar import Cell, Scalar
from frontends.lizp.static_eval import Binding, EvalLimits, check, evaluate


BOOL, I32, U32 = Scalar.BOOL, Scalar.I32, Scalar.U32
IMIN, IMAX, UMAX = -2147483648, 2147483647, 4294967295


def form(source):
    node, = read(source, "static.lizp")
    return node


class StaticEvalTests(unittest.TestCase):
    def assert_value(self, source, typ, value, **options):
        result = evaluate(form(source), **options)
        self.assertEqual(result.value, Cell(typ, value))
        self.assertIs(type(result.value.value), int)
        self.assertEqual(result.warnings, ())

    def assert_error(self, source, message, highlight, **options):
        with self.assertRaisesRegex(Diagnostic, message) as caught:
            evaluate(form(source), **options)
        span = caught.exception.span
        self.assertEqual(span.source, "static.lizp")
        self.assertEqual(source[span.start:span.end], highlight)
        self.assertEqual(span.line, source.count("\n", 0, span.start) + 1)
        self.assertEqual(span.column, span.start - source.rfind("\n", 0, span.start))

    def test_literals_limits_and_context_propagate_in_either_order(self):
        for source, typ, value in (
            ("t", BOOL, 1), ("nil", BOOL, 0), ("#x7fffffff", I32, IMAX), ("i32.MIN", I32, IMIN),
            ("u32.min", U32, 0), ("u32.max", U32, UMAX), ("(+ 4 #o17)", I32, 19),
            ("(+ 4294967294 (u32 1))", U32, UMAX), ("(+ (u32 1) 4294967294)", U32, UMAX),
            ("(= 4294967295 u32.max)", BOOL, 1), ("(= u32.max 4294967295)", BOOL, 1),
            ("(if t (let ((b #b10)) (progn b (+ 4294967280 15))) u32.min)", U32, UMAX),
            ("(+ (if nil 4294967294 (progn 4294967294)) (u32 1))", U32, UMAX),
        ):
            with self.subTest(source=source):
                self.assert_value(source, typ, value)
        self.assert_value("(+ 2147483647 1)", U32, IMAX + 1, expected=U32)
        self.assert_value("(if nil 32 (progn 1 4294967295))", U32, UMAX, expected=U32)
        self.assert_error("2147483648", "literal out of range", "2147483648")
        self.assert_error("4294967296", "literal out of range", "4294967296", expected=U32)
        self.assert_error("-1", "literal out of range", "-1", expected=U32)
        self.assert_error("-2147483649", "literal out of range", "-2147483649")

    def test_checked_arithmetic_and_comparison_against_independent_calculation(self):
        for x, y in product((-17, -2, 0, 3, 17), repeat=2):
            expected = {
                "+": x + y, "-": x - y, "*": x * y, "=": x == y,
                "/=": x != y, "<": x < y, "<=": x <= y, ">": x > y, ">=": x >= y,
            }
            if y:
                expected["/"] = int(Fraction(x, y))
            for op, result in expected.items():
                with self.subTest(op=op, x=x, y=y):
                    self.assert_value(f"({op} {x} {y})", BOOL if type(result) is bool else I32, int(result))
        self.assert_value("(/ u32.max 2)", U32, IMAX)
        self.assert_value("(* 65535 65537)", U32, UMAX, expected=U32)
        for source in ("(+ i32.max 1)", "(- i32.min 1)", "(- u32.min 1)", "(+ u32.max 1)",
                       "(* 65536 (u32 65536))", "(/ i32.min -1)"):
            with self.subTest(source=source):
                self.assert_error(source, "checked arithmetic overflow", source)
        self.assert_error("(/ u32.max\n    0)", "division by zero", "0")

    def test_casts_use_32_bits_warn_at_cast_and_only_on_selected_path(self):
        for source, typ, value, lossy in (
            ("(u32 -1)", U32, UMAX, True),
            ("(i32 (u32 4294967295))", I32, -1, True),
            ("(u32 (- 1 2))", U32, UMAX, True),
            ("(u32 4294967295)", U32, UMAX, False),
            ("(i32 (u32 2147483647))", I32, IMAX, False),
            ("(u32 4294967297)", U32, 1, True),
            (f"(u32 {(1 << 255) + 3})", U32, 3, True),
        ):
            with self.subTest(source=source):
                node = form(source)
                result = evaluate(node)
                self.assertEqual(result.value, Cell(typ, value))
                self.assertEqual(len(result.warnings), int(lossy))
                if lossy:
                    self.assertIn("potentially lossy", result.warnings[0].message)
                    self.assertEqual(result.warnings[0].span, node.span)
        self.assert_value("(let () (when nil (u32 -1)) (if t 1 (i32 4294967296)))", I32, 1)
        source = "(progn\n  (u32 -1)\n  (i32 4294967295)\n  7)"
        result = evaluate(form(source))
        self.assertEqual(result.value, Cell(I32, 7))
        self.assertEqual([(w.span.line, w.span.column) for w in result.warnings], [(2, 3), (3, 3)])

    def test_type_errors_are_not_conversions(self):
        for source, highlight in (
            ("(+ 1 t)", "t"), ("(+ (u32 1) (i32 2))", "(i32 2)"),
            ("(= t nil)", "t"), ("(= -1 u32.min)", "-1"),
            ("(u32 (progn t))", "(progn t)"), ("(if 1 2 3)", "1"),
            ("(when 1)", "1"), ("(not 1)", "1"), ("(and nil 1)", "1"),
            ("(or t 1)", "1"), ("(if t 1 nil)", "nil"),
            ("(let ((n 1)) (setf n (u32 0)))", "(u32 0)"),
            ("(let ((n 1)) (+ n (u32 1)))", "(u32 1)"),
        ):
            with self.subTest(source=source):
                self.assert_error(source, "type mismatch|literal out of range", highlight)
        self.assert_error("t", "type mismatch", "t", expected=I32)
        self.assert_error("0", "type mismatch", "0", expected=BOOL)

    def test_let_visibility_shadowing_and_evaluation_order(self):
        source = """
        (let ((x 3))
          (let ((x (setf x 4))
                (seen (progn (setf x (+ x 5)) x)))
            (+ (* x 10) seen)))
        """
        self.assert_value(source, I32, 49)
        self.assert_value("(let ((x 2)) (progn (let ((x 8)) (setf x 9)) x))", I32, 2)
        self.assert_value("(let ((x 4)) (setf x (+ x 3)))", I32, 7)
        self.assert_value("(let ((x 0)) (- (setf x 10) (setf x (+ x 3))))", I32, -3)
        self.assert_value("(let ((x u32.min)) (setf x 4294967295))", U32, UMAX)
        self.assert_error("(let ((x 1) (y x)) y)", "unknown static name", "x")
        self.assert_error("(let ((First 1)\n       (FIRST 2)) first)",
                          r"duplicate let binding: first \(first at static\.lizp:1:8\)", "FIRST")
        self.assert_error("(progn (let ((x 1)) x) x)", "unknown static name", "x")
        self.assert_error("(let ((feat 1)) 2)", "binding name", "feat")
        self.assert_error("(setf absent 1)", "unknown assignment target", "absent")

    def test_effect_positions_and_pure_mode(self):
        for source in ("(when t)", "(dotimes (i 0))", "(if nil 1)", "(progn)", "(let ())"):
            with self.subTest(source=source):
                self.assertIsNone(evaluate(form(source), effects_only=True).value)
                self.assertIsNone(check(form(source), effects_only=True))
                self.assert_error(source, "effects-only form", source)
        self.assert_value("(progn (if t t 2) (if t (when t) 3) 4)", I32, 4)
        self.assert_error("(if t 1 (when t))", "effects-only form", "(when t)")
        self.assert_error("(if t 4 (+ nil 2))", "type mismatch", "nil", effects_only=True)
        self.assert_error("(progn (/ 1 0) nil)", "division by zero", "0", effects_only=True)
        self.assert_value("(let ((n 3)) (progn (when t (+ n 2)) (if t n 1)))", I32, 3, pure=True)
        self.assert_error("(let ((x 1)) (if t 2 (setf x 3)))", " pure static expression",
                          "(setf x 3)", pure=True)
        self.assert_error("(let ((x 1)) (dotimes (i 0) (setf x 3)) x)", " pure static expression",
                          "(setf x 3)", pure=True)

    def test_all_paths_check_but_only_selected_paths_evaluate(self):
        self.assert_value("(if t 2 (/ 1 0))", I32, 2)
        self.assert_value("(if nil (+ i32.max 1) 8)", I32, 8)
        self.assert_value("(progn (when nil (/ 1 0)) (dotimes (i 0) (/ 1 0)) 8)", I32, 8)
        self.assert_error("(if t 1\n      2147483648)", "literal out of range", "2147483648")
        self.assert_error("(when nil unknown)", "unknown static name", "unknown", effects_only=True)
        self.assert_error("(dotimes (i 0) (and t 2))", "type mismatch", "2", effects_only=True)
        self.assertIs(check(form("(/ 1 0)")), I32)
        with self.assertRaisesRegex(Diagnostic, "unknown static name"):
            check(form("(if t 1 missing)"))
        # A structural failure is diagnosed before any selected runtime fault.
        self.assert_error("(if (/= (/ 1 0) 1) t missing)", "unknown static name", "missing")

    def test_booleans_short_circuit_and_preserve_selected_effects(self):
        for a, b in product((False, True), repeat=2):
            x, y = ("t" if flag else "nil" for flag in (a, b))
            self.assert_value(f"(and {x} {y})", BOOL, int(a and b))
            self.assert_value(f"(or {x} {y})", BOOL, int(a or b))
            self.assert_value(f"(not {x})", BOOL, int(not a))
        self.assert_value("(and)", BOOL, 1)
        self.assert_value("(or)", BOOL, 0)
        self.assert_value("(and nil (= (/ 1 0) 1))", BOOL, 0)
        self.assert_value("(or t (= (/ 1 0) 1))", BOOL, 1)
        self.assert_value("""
            (let ((x 0) (flag nil))
              (if (= (setf x 1) 1) (setf x (+ x 1)))
              (when (= (setf x (+ x 2)) 4) (setf x (+ x 4)))
              (and (setf flag t) (= (setf x (+ x 8)) 16) nil (= (setf x 0) 0))
              (or (setf flag nil) (= (setf x (+ x 16)) 32) (= (setf x 0) 0))
              x)""", I32, 32)

    def test_dotimes_boundaries_nested_shadowing_and_fresh_iteration(self):
        for n in (0, 1, 15, 16):
            with self.subTest(n=n):
                self.assert_value(
                    f"(let ((sum 0) (i 100)) (dotimes (i {n}) (setf sum (+ sum i))"
                    f" (setf i 1000)) (+ sum i))", I32, 100 + sum(range(n)))
        self.assert_value("""
            (let ((total 0))
              (dotimes (i 4)
                (setf total (+ total (* 10 i)))
                (dotimes (i 3) (setf total (+ total i)))
                (setf total (+ total i)))
              total)""", I32, sum(11 * i + sum(range(3)) for i in range(4)))
        for bound in ("-1", "17", "t", "(+ 1 2)", "x"):
            with self.subTest(bound=bound):
                self.assert_error(f"(dotimes (i {bound}) i)", "dotimes bound", bound, effects_only=True)
        self.assert_error("(progn (dotimes (i 1) i) i)", "unknown static name", "i")

    def test_inputs_are_typed_isolated_and_never_written_back(self):
        bindings = {"n": Binding(Cell(U32, 1), writable=True), "limit": Binding(Cell(U32, 9))}
        original = dict(bindings)
        src = form("(progn (setf N (+ n LIMIT)) n)")
        self.assertIs(check(src, bindings=bindings), U32)
        for _ in range(2):
            result = evaluate(src, bindings=bindings)
            self.assertEqual(result.value, Cell(U32, 10))
            self.assertEqual(result.bindings, {"n": Cell(U32, 10)})
            self.assertEqual(bindings, original)
        self.assert_error("(progn (setf n 2) (/ n 0))", "division by zero", "0", bindings=bindings)
        self.assertEqual(bindings, original)
        self.assert_error("(if nil (setf limit 0) n)", "read-only assignment", "limit", bindings=bindings)
        result = evaluate(form("(let ((n 8)) (setf n 7))"), bindings=bindings)
        self.assertEqual(result.value, Cell(I32, 7))
        self.assertEqual(result.bindings, {"n": Cell(U32, 1)})
        for cell in (Cell(BOOL, True), Cell(BOOL, 2), Cell(U32, -1), Cell(I32, IMAX + 1),
                     Cell("i32", 1), Cell(I32, 1.0)):
            with self.subTest(cell=cell), self.assertRaisesRegex(ValueError, "invalid scalar cell"):
                evaluate(form("1"), bindings={"n": Binding(cell)})

    def test_caller_binding_names_must_be_canonical_reader_symbols(self):
        binding = Binding(Cell(I32, 42), writable=True)
        for name in ("-1", "+0", "-1e2", "+1e+3", "N", "nil", "feat", "a.b", ":k", "&ref"):
            for entry in (check, evaluate):
                with self.subTest(name=name, entry=entry), self.assertRaisesRegex(ValueError, "canonical"):
                    entry(form("1"), bindings={name: binding})
        self.assert_value("(+ -1x 1)", I32, 43, bindings={"-1x": binding})

    def test_unsupported_or_malformed_forms_are_checked_in_dead_code(self):
        for unsupported in ("defvar", "defconst", "deffeature", "defun", "defmacro", "feature", "import",
                            "std.add", "python", "quote"):
            with self.subTest(unsupported=unsupported):
                self.assert_error(f"(when nil ({unsupported} x))", "unsupported static form",
                                  unsupported, effects_only=True)
        self.assert_error("(if t 1 feat.x.y)", "unsupported static reference", "feat.x.y")
        self.assert_error("(if t 1 &value)", "unsupported static reference", "&value")
        for malformed, match, highlight in (
            ("()", "named static form", "()"), ("(1 2)", "named static form", "(1 2)"),
            ("(+ 1)", "expects 2", "(+ 1)"), ("(not nil t)", "expects 1", "(not nil t)"),
            ("(let ((x 1 2)) x)", "initializer", "(x 1 2)"),
            ("(setf)", "expects 2", "(setf)"), ("(if t)", "expects 2 or 3", "(if t)"),
            ("(when)", "expects a test", "(when)"), ("(dotimes (i))", "expected", "(dotimes (i))"),
        ):
            with self.subTest(malformed=malformed):
                self.assert_error(f"(when nil {malformed})", match, highlight, effects_only=True)

    def test_work_depth_and_storage_limits_charge_before_excess(self):
        self.assert_value("1", I32, 1, limits=EvalLimits(work=3, depth=1, storage=1))
        for limits, match in (
            (EvalLimits(work=2), "work limit"), (EvalLimits(depth=0), "depth limit"),
            (EvalLimits(storage=0), "storage limit"),
        ):
            with self.subTest(limits=limits):
                self.assert_error("1", match, "1", limits=limits)
        self.assert_error("(not (not t))", "depth limit", "t", limits=EvalLimits(depth=2))
        self.assert_value("(not (not t))", BOOL, 1, limits=EvalLimits(depth=3))
        self.assert_error("(progn 1 2 3)", "storage limit", "3", limits=EvalLimits(storage=3))
        self.assert_value("(progn 1 2 3)", I32, 3, limits=EvalLimits(storage=4))
        source = "(dotimes (i 16) (u32 -1))"
        self.assert_error(source, "storage limit", "(u32 -1)",
                          limits=EvalLimits(storage=19), effects_only=True)
        result = evaluate(form(source), limits=EvalLimits(storage=20), effects_only=True)
        self.assertEqual(len(result.warnings), 16)
        self.assertEqual({w.span.start for w in result.warnings}, {16})

    def test_nested_loops_share_work_but_dead_paths_do_not_execute(self):
        source = "(dotimes (i 16) (dotimes (j 16) (dotimes (k 16) (+ j k))))"
        limits = EvalLimits(work=100, storage=32)
        self.assertIsNone(check(form(source), limits=limits, effects_only=True))
        with self.assertRaisesRegex(Diagnostic, "work limit") as caught:
            evaluate(form(source), limits=limits, effects_only=True)
        self.assertEqual(caught.exception.span.source, "static.lizp")
        self.assert_value(f"(if nil (progn {source} 0) 3)", I32, 3, limits=limits)
        extreme = "(dotimes (i 16) " * 50 + "i" + ")" * 50
        with self.assertRaisesRegex(Diagnostic, "work limit"):
            evaluate(form(extreme), limits=EvalLimits(work=1000), effects_only=True)

    def test_adversarial_depth_width_and_input_copy_preflight(self):
        # The default reader stops before this depth. The AST entry point
        # still bounds its own traversal, including if a caller built it.
        span = Span("constructed.lizp", 0, 1, 1, 1)
        root = Literal(True, span)
        for _ in range(127):
            root = ListNode((Symbol("not", span), root), span)
        self.assertEqual(evaluate(root).value, Cell(BOOL, 0))
        for _ in range(2000):
            root = ListNode((Symbol("not", span), root), span)
        with self.assertRaisesRegex(Diagnostic, "depth limit") as caught:
            evaluate(root)
        self.assertEqual(caught.exception.span, span)
        wide = form("(progn " + "1 " * 2000 + ")")
        with self.assertRaisesRegex(Diagnostic, "storage limit"):
            evaluate(wide, limits=EvalLimits(storage=5))
        for kwargs in ({"work": 1_000_001}, {"depth": 129}, {"storage": 250_001},
                       {"depth": False}, {"work": -1}, {"storage": 0.5}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                EvalLimits(**kwargs)
        for entry in (check, evaluate):
            with self.subTest(entry=entry), self.assertRaisesRegex(ValueError, "EvalLimits instance"):
                entry(form("1"), limits=SimpleNamespace(work=1_000_001, depth=1000, storage=250_001))

        class OversizedInputs(Mapping):
            def __len__(self):
                return 1000

            def __iter__(self):
                raise AssertionError("inputs were traversed before charging their size")

            def __getitem__(self, key):
                raise AssertionError("inputs were accessed before charging their size")

        self.assert_error("0", "storage limit", "0", bindings=OversizedInputs(),
                          limits=EvalLimits(storage=10))


if __name__ == "__main__":
    unittest.main()
