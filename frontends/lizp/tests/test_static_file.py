from dataclasses import FrozenInstanceError
import unittest

from frontends.lizp.reader import Diagnostic, read
from frontends.lizp.scalar import Cell, Scalar
from frontends.lizp.static_eval import ConstantExport, EvalLimits, evaluate_constants, evaluate_file


BOOL, I32, U32 = Scalar.BOOL, Scalar.I32, Scalar.U32
SOURCE = "static-file.lizp"


def forms(source):
    return read(source, SOURCE)


class StaticFileTests(unittest.TestCase):
    def assert_error(self, source, message, location, *, entry=evaluate_file, **options):
        line, column, highlight = location
        with self.assertRaises(Diagnostic) as caught:
            entry(forms(source), **options)
        error = caught.exception
        self.assertEqual(error.message, message)
        self.assertEqual(str(error), f"{SOURCE}:{line}:{column}: {message}")
        self.assertEqual((error.span.source, error.span.line, error.span.column), (SOURCE, line, column))
        start = sum(map(len, source.splitlines(keepends=True)[:line - 1])) + column - 1
        self.assertEqual((error.span.start, error.span.end), (start, start + len(highlight)))
        self.assertEqual(source[error.span.start:error.span.end], highlight)

    def test_ordered_captures_exports_and_isolated_state(self):
        syntax = forms(
            "(defvar Count 4294967295 :type U32)\n"
            "(DefConst Before-Loop count)\n"
            "(setf COUNT 0)\n"
            "(let ((seed 1) (first count))\n"
            "  (dotimes (i 4)\n"
            "    (when (>= i seed) (setf count (+ count (u32 i)))))\n"
            "  (if t (setf count (+ count (u32 first)))))\n"
            "(defconst After (+ count 1))\n"
            "(defconst Before_Loop before-loop)\n"
            "(setf count 100)\n"
            "(defconst Flag nil :type Bool)\n"
        )
        result = evaluate_file(syntax)
        self.assertEqual(result, evaluate_file(syntax))
        self.assertEqual(result.exports, (
            ConstantExport("before-loop", Cell(U32, 4294967295), syntax[1].span),
            ConstantExport("after", Cell(U32, 7), syntax[4].span),
            ConstantExport("before_loop", Cell(U32, 4294967295), syntax[5].span),
            ConstantExport("flag", Cell(BOOL, 0), syntax[7].span),
        ))
        self.assertEqual(result.warnings, ())
        with self.assertRaises(FrozenInstanceError):
            result.exports[0].name = "changed"
        with self.assertRaises(FrozenInstanceError):
            result.exports[0].cell.value = 0
        self.assert_error("count", "unknown static name: count", (1, 1, "count"))

    def test_control_order_and_only_selected_evaluation(self):
        result = evaluate_file(forms(
            "(defvar n 0)\n"
            "(if (= (setf n 1) 1) (setf n (+ n 2)) (/ 1 0))\n"
            "(when nil (setf n (/ 1 0)))\n"
            "(and nil (= (setf n 30) 30))\n"
            "(or t (= (setf n 100) 100))\n"
            "(let ((n (setf n (+ n 1))) (seen (setf n (+ n 2))))\n"
            "  (setf n (+ n seen)))\n"
            "(dotimes (i 0) (/ 1 0))\n"
            "(defconst value (progn (when nil (/ 1 0)) (if t n (+ i32.max 1))))"
        ))
        # The test sets n to 1, its selected arm adds 2, and the two let
        # initializers update the outer n before the body shadows it.
        self.assertEqual([export.cell for export in result.exports], [Cell(I32, 6)])
        self.assertEqual(result.warnings, ())
        self.assert_error("(defconst x 1)\n(progn (/ 1 0) 8)", "division by zero", (2, 13, "0"))
        self.assert_error("(defconst x (+ i32.max 1))", "checked arithmetic overflow for type.i32",
                          (1, 13, "(+ i32.max 1)"))

    def test_warnings_in_execution_order_and_located(self):
        source = (
            "(defvar n (u32 -1))\n"
            "(when nil (i32 4294967295))\n"
            "(dotimes (i 2) (setf n (u32 -2)))\n"
            "(defconst x (if t (i32 n) (i32 4294967295)))"
        )
        expected = [
            (1, 11, "(u32 -1)", "potentially lossy explicit cast to type.u32"),
            (3, 24, "(u32 -2)", "potentially lossy explicit cast to type.u32"),
            (3, 24, "(u32 -2)", "potentially lossy explicit cast to type.u32"),
            (4, 19, "(i32 n)", "potentially lossy explicit cast to type.i32"),
        ]
        for _ in range(2):
            result = evaluate_file(forms(source))
            self.assertEqual(result.exports[0].cell, Cell(I32, -2))
            self.assertEqual(
                [(w.span.line, w.span.column, source[w.span.start:w.span.end], w.message)
                 for w in result.warnings],
                expected,
            )
            self.assertEqual([w.span.source for w in result.warnings], [SOURCE] * len(expected))

    def test_invalid_declarations(self):
        cases = (
            ("(defconst x)", "expected (defconst name initializer [:type type])", (1, 1, "(defconst x)")),
            ("(defvar x 1 :type)", "expected (defvar name initializer [:type type])",
             (1, 1, "(defvar x 1 :type)")),
            ("(defvar x 1 :other i32)", "expected :type after defvar initializer", (1, 13, ":other")),
            ("(defconst x 1 :type void)", "expected a static type (bool, i32, u32 or string)",
             (1, 21, "void")),
            ("(defvar x nil :type (bool))", "expected a static type (bool, i32, u32 or string)",
             (1, 21, "(bool)")),
            ("(defconst x nil :type i32)", "type mismatch: expected type.i32, got type.bool",
             (1, 13, "nil")),
            ("(defvar x)", "expected (defvar name initializer [:type type])", (1, 1, "(defvar x)")),
            ("(defvar x (when t))", "expected a scalar value, got an effects-only form", (1, 11, "(when t)")),
            ("(defvar FeAt 1)", "expected an unqualified non-reserved binding name", (1, 9, "FeAt")),
            ("(defconst x.y 1)", "expected an unqualified non-reserved binding name", (1, 11, "x.y")),
            ("(defconst t 1)", "expected an unqualified non-reserved binding name", (1, 11, "t")),
            ("(DefVar Head 0)\n(defconst HEAD 0)",
             f"duplicate static binding: head (first at {SOURCE}:1:9)", (2, 11, "HEAD")),
            ("(defconst first 0)\n(defvar First 1)",
             f"duplicate static binding: first (first at {SOURCE}:1:11)", (2, 9, "First")),
            ("(defconst x x)", "unknown static name: x", (1, 13, "x")),
            ("(defvar x y)\n(defconst y 1)", "unknown static name: y", (1, 11, "y")),
            ("(setf x 1)\n(defvar x 0)", "unknown assignment target: x", (1, 7, "x")),
            ("(defvar x 1)\n(setf x (u32 2))", "type mismatch: expected type.i32, got type.u32",
             (2, 9, "(u32 2)")),
            ("(defconst x 1)\n(when nil (setf X 2))", "read-only assignment target: x", (2, 17, "X")),
            ("(defvar x 1)\n(defconst y (if t 2 (setf x 3)))",
             "setf is not allowed in a pure static expression", (2, 21, "(setf x 3)")),
            ("(defvar x (progn (dotimes (i 0) (setf i 1)) 2))",
             "setf is not allowed in a pure static expression", (1, 33, "(setf i 1)")),
        )
        for source, message, location in cases:
            with self.subTest(source=source):
                self.assert_error(source, message, location)

    def test_full_file_local_validation_precedes_selected_errors(self):
        cases = (
            ("(/ 1 0)\n(when nil (defconst n 2))", "unsupported static form: defconst", (2, 12, "defconst")),
            ("(let () (defvar n 2))", "unsupported static form: defvar", (1, 10, "defvar")),
            ("(dotimes (i 0) missing)", "unknown static name: missing", (1, 16, "missing")),
            ("(when nil (not 1))", "type mismatch: expected type.bool, got type.i32/type.u32", (1, 16, "1")),
            ("(defconst x (if t 1\n                  2147483648))", "integer literal out of range for type.i32",
             (2, 19, "2147483648")),
            ("(behavior setup)", "unsupported static form: behavior", (1, 2, "behavior")),
            ("(if t 1 (assert 0))", "type mismatch: expected type.bool, got type.i32/type.u32",
             (1, 17, "0")),
            ("(defconst x (if t 1 feat.g.path.v))", "unsupported static reference",
             (1, 21, "feat.g.path.v")),
        )
        for source, message, location in cases:
            with self.subTest(source=source):
                self.assert_error(source, message, location)

    def test_shared_constants_support_pure_values_and_keep_origins(self):
        syntax = forms("(defconst BIG u32.max)\n"
                       "(defconst n (let ((m big)) (progn (not t) (if t (- m 1) (/ m 0)))))")
        result = evaluate_constants(iter(syntax))
        self.assertEqual(result, evaluate_file(syntax))
        self.assertEqual(result.exports, (
            ConstantExport("big", Cell(U32, 4294967295), syntax[0].span),
            ConstantExport("n", Cell(U32, 4294967294), syntax[1].span),
        ))
        for entry in (evaluate_file, evaluate_constants):
            empty = entry((), limits=EvalLimits(work=0, storage=0, depth=0))
            self.assertEqual((empty.exports, empty.warnings), ((), ()))

    def test_shared_constants_reject_effects_or_nonconstant_inputs(self):
        for form in ("(defvar x 1)", "(when nil (defconst x 1))", "(progn (defconst x 1))",
                     "x", "(+ 1 2)", "(behavior x)"):
            with self.subTest(form=form):
                self.assert_error(form, "expected a direct top-level defconst", (1, 1, form),
                                  entry=evaluate_constants)
        cases = (
            ("(when nil 1)", "effects-only when is not allowed in a shared constant initializer", "(when nil 1)"),
            ("(dotimes (i 0) 1)", "effects-only dotimes is not allowed in a shared constant initializer",
             "(dotimes (i 0) 1)"),
            ("(if nil 1)", "effects-only if is not allowed in a shared constant initializer", "(if nil 1)"),
            ("(progn)", "expected a scalar value in a shared constant initializer", "(progn)"),
            ("(let ())", "expected a scalar value in a shared constant initializer", "(let ())"),
            ("(setf i 1)", "setf is not allowed in a pure static expression", "(setf i 1)"),
            ("feat.future.x", "unsupported static reference", "feat.future.x"),
            ("(defconst nested 1)", "unsupported static form: defconst", "defconst"),
            ("(if t 1 nil)", "type mismatch: expected type.i32/type.u32, got type.bool", "nil"),
        )
        prefix = "(defconst x (if t 2 (progn "
        for form, message, highlight in cases:
            with self.subTest(form=form):
                self.assert_error(prefix + form + " 3)))", message,
                                  (1, len(prefix) + 1 + form.index(highlight), highlight), entry=evaluate_constants)
        self.assert_error("(defconst a b)\n(defconst b 1)", "unknown static name: b", (1, 13, "b"),
                          entry=evaluate_constants)

    def test_shared_admissibility_does_not_change_discarded_arithmetic_types(self):
        for entry in (evaluate_file, evaluate_constants):
            with self.subTest(entry=entry):
                self.assert_error(
                    "(defconst x (progn (if t (+ 2147483647 1) u32.min) 7))",
                    "checked arithmetic overflow for type.i32", (1, 26, "(+ 2147483647 1)"), entry=entry,
                )
                self.assert_error(
                    "(defconst x (progn (if nil (let () (progn 4294967295)) u32.min) 7))",
                    "integer literal out of range for type.i32", (1, 43, "4294967295"), entry=entry,
                )
                inverse = entry(forms("(defconst x (progn (if t (- 0 1) u32.min) 7))"))
                self.assertEqual(inverse.exports[0].cell, Cell(I32, 7))
                used = entry(forms("(defconst x (if t (+ 2147483647 1) u32.min))"))
                self.assertEqual(used.exports[0].cell, Cell(U32, 2147483648))

    def test_aggregate_declaration_and_export_budget(self):
        source = "(defconst a 1)\n(defconst b 2)"
        for entry in (evaluate_file, evaluate_constants):
            with self.subTest(entry=entry):
                self.assertEqual(len(entry(forms(source), limits=EvalLimits(work=14, storage=8)).exports), 2)
                self.assert_error(source, "static evaluation work limit exceeded", (2, 1, "(defconst b 2)"),
                                  limits=EvalLimits(work=13), entry=entry)
                self.assert_error(source, "static evaluation storage limit exceeded", (2, 1, "(defconst b 2)"),
                                  limits=EvalLimits(storage=7), entry=entry)
                self.assert_error(source, "static evaluation work limit exceeded", (1, 1, "(defconst a 1)"),
                                  limits=EvalLimits(work=3), entry=entry)
        count = 512
        source = "(defconst a0 1)\n" + "\n".join(f"(defconst a{i} a{i - 1})" for i in range(1, count))
        result = evaluate_file(forms(source), limits=EvalLimits(work=count * 9, storage=count * 4))
        self.assertEqual(len(result.exports), count)
        self.assertEqual(result.exports[-1].cell, Cell(I32, 1))

    def test_depth_locals_loops_and_warnings_share_limits(self):
        source = "(defconst x 1)\n(defconst y (+ x 1))"
        self.assert_error(source, "static expression depth limit exceeded", (2, 16, "x"),
                          limits=EvalLimits(depth=2))
        self.assertEqual(len(evaluate_file(forms(source), limits=EvalLimits(depth=3)).exports), 2)
        local = "(let ((x 1)) x)"
        self.assert_error(f"{local}\n{local}", "static evaluation storage limit exceeded", (2, 14, "x"),
                          limits=EvalLimits(storage=9))
        loop = "(dotimes (i 2) (u32 -1))"
        self.assertEqual(len(evaluate_file(forms(loop), limits=EvalLimits(work=25)).warnings), 2)
        self.assert_error(f"{loop}\n{loop}", "static evaluation work limit exceeded", (2, 1, loop),
                          limits=EvalLimits(work=25))
        self.assertEqual(len(evaluate_file(forms(f"{loop}\n{loop}"), limits=EvalLimits(storage=12)).warnings), 4)
        self.assert_error(f"{loop}\n{loop}", "static evaluation storage limit exceeded", (2, 16, "(u32 -1)"),
                          limits=EvalLimits(storage=11))


if __name__ == "__main__":
    unittest.main()
