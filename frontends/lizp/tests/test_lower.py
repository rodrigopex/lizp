import unittest

from frontends.lizp.ir import Cell, Effects, Native, Op, Profile, Scalar
from frontends.lizp.lower import lower_sources
from frontends.lizp.reader import Diagnostic, Span
from frontends.lizp.resolve import (
    ConstantExport, EntryBinding, FixtureExports, FixtureInterface, intrinsic_binding,
)

BOOL, I32, U32 = Scalar.BOOL, Scalar.I32, Scalar.U32
SAFE = Effects.INLINE_SAFE
DEFAULT = EntryBinding(None, 0)
FIXTURES = FixtureExports(
    natives=(
        Native("test.arg", 10, (I32,), I32, SAFE),
        Native("test.predicate", 11, (BOOL,), BOOL, SAFE),
        Native("test.observe", 12, (U32,), None, SAFE),
        Native("test.fail", 13, (), None, SAFE),
        Native("test.wait", 14, (), None, Effects.MAY_BLOCK),
        Native("test.thread", 15, (), None, Effects.NONBLOCKING),
        Native("test.sub.arg", 16, (I32,), I32, SAFE),
        Native("other.arg", 17, (I32,), I32, SAFE),
        Native("test.sub.leaf.get", 18, (), U32, SAFE),
        Native("conflict.u32", 19, (), U32, SAFE),
        Native("app.type", 20, (), U32, SAFE),
    ),
    constants=(ConstantExport("test.sub.limit", Cell(U32, 42)),),
    intrinsics=tuple(intrinsic_binding(op, typ, id_, SAFE)
                     for id_, (op, typ) in enumerate(
                         [(op, typ) for typ in (I32, U32)
                          for op in ("+", "-", "*", "/", "=", "/=", "<", "<=", ">", ">=")]
                         + [("i32", U32), ("u32", I32)], 100)),
)


def interface(*entries, behavior="demo", id_=7):
    return FixtureInterface(behavior, id_, entries or (DEFAULT,))


def lower(text, *entries, tier="builtins", fixtures=FIXTURES):
    return lower_sources({"test.lizp": text}, fixtures=fixtures,
                         interfaces=(interface(*entries),), tier=tier)


def body(text, **kwargs):
    return lower(f"(behavior demo {text})", **kwargs).behaviors[0]


class Fault(Exception):
    pass


class IRInstance:
    """Small test driver for order/lifetime, not a package executor."""

    def __init__(self, behavior):
        self.behavior = behavior
        self.data = [slot.initial.value for slot in behavior.slots]
        self.calls = []

    def invoke(self, id_=0, args=()):
        entry = next(e for e in self.behavior.entries if e.id == id_)
        stack = list(args)
        code = entry.code
        labels = {ins.operand: i for i, ins in enumerate(code) if ins.op is Op.LABEL}
        initialized = set()
        self.calls = []
        offset = 0
        while True:
            op, operand = code[offset].op, code[offset].operand
            offset += 1
            if op is Op.PUSH:
                stack.append(operand.value)
            elif op is Op.LOAD:
                if self.behavior.slots[operand].persistent_name is None:
                    assert operand in initialized, "read of stale private cell"
                stack.append(self.data[operand])
            elif op is Op.STORE:
                self.data[operand] = stack.pop()
                initialized.add(operand)
            elif op is Op.DROP:
                stack.pop()
            elif op is Op.JMP:
                offset = labels[operand]
            elif op is Op.JZ:
                test = stack.pop()
                if not test:
                    offset = labels[operand]
            elif op is Op.NATIVE:
                n = len(operand.args)
                values = tuple(stack[len(stack) - n:])
                del stack[len(stack) - n:]
                self.calls.append((operand.name, values))
                if operand.name == "test.fail":
                    raise Fault
                if operand.name in ("test.arg", "test.predicate"):
                    stack.append(values[0])
                elif operand.name.endswith(".add"):
                    stack.append(sum(values))
                elif operand.result is not None:
                    raise AssertionError(f"test does not model {operand.name}")
            elif op is Op.HALT:
                return tuple(stack)


def assert_ir(test, behavior):
    """Check stack type and private definite initialization on all forward paths."""
    used = {}
    for entry in behavior.entries:
        after = {}
        offset = 0
        for pc, inst in enumerate(entry.code):
            if inst.op is Op.LABEL:
                test.assertNotIn(inst.operand, after)
                after[inst.operand] = offset
            else:
                offset += 1
        incoming = {0: (entry.args, set())}
        pc = 0
        def propagate(at, shape, initialized):
            test.assertLess(at, offset)
            test.assertGreater(at, pc)
            if at in incoming:
                other_shape, other_initialized = incoming[at]
                test.assertEqual(shape, other_shape)
                initialized = initialized & other_initialized
            incoming[at] = (shape, initialized)
        for inst in entry.code:
            op, operand = inst.op, inst.operand
            if op is Op.LABEL:
                continue
            shape, initialized = incoming[pc]
            if op is Op.PUSH:
                test.assertTrue(operand.type.fits(operand.value))
                shape += (operand.type,)
            elif op in (Op.LOAD, Op.STORE):
                slot = behavior.slots[operand]
                if op is Op.LOAD:
                    if slot.persistent_name is None:
                        test.assertIn(operand, initialized)
                    shape += (slot.initial.type,)
                else:
                    test.assertEqual(shape[-1], slot.initial.type)
                    shape = shape[:-1]
                    initialized = initialized | {operand}
            elif op is Op.DROP:
                test.assertTrue(shape)
                shape = shape[:-1]
            elif op is Op.NATIVE:
                n = len(operand.args)
                test.assertGreaterEqual(len(shape), n)
                test.assertEqual(shape[len(shape) - n:], operand.args)
                shape = shape[:len(shape) - n] + (() if operand.result is None else (operand.result,))
                used[operand.id] = operand
            elif op is Op.JZ:
                test.assertIs(shape[-1], BOOL)
                shape = shape[:-1]
                propagate(after[operand], shape, initialized)
            elif op is Op.JMP:
                propagate(after[operand], shape, initialized)
            elif op is Op.HALT:
                test.assertEqual(shape, () if entry.result is None else (entry.result,))
            else:
                test.fail(f"unexpected IR: {inst}")
            if op not in (Op.JMP, Op.HALT):
                propagate(pc + 1, shape, initialized)
            pc += 1
    test.assertEqual(behavior.imports, tuple(used[x] for x in sorted(used)))


class LowerTests(unittest.TestCase):
    def reject(self, text, pattern, *entries, **kwargs):
        with self.assertRaisesRegex(Diagnostic, pattern):
            lower(text, *entries, **kwargs)

    def test_alias_exposure_and_type_spellings_have_same_ir_operands(self):
        variants = (
            "(import test) (behavior demo (defvar n type.u32.max :type type.u32) "
            "(test.observe test.sub.limit) n)",
            "(import test as c) (behavior demo (defvar n u32.max :type u32) "
            "(c.observe c.sub.limit) n)",
            "(use c.sub) (use c) (use test.sub) (behavior demo (defvar n u32.max :type u32) "
            "(observe limit) n) (import test as c)",
        )
        summaries = []
        for variant in variants:
            b = lower(variant).behaviors[0]
            assert_ir(self, b)
            summaries.append((b.imports, b.slots[0].initial,
                              [(ins.op, ins.operand) for ins in b.entries[0].code]))
        self.assertEqual(summaries[0], summaries[1])
        self.assertEqual(summaries[0], summaries[2])
        self.assertEqual(summaries[0][0][0].name, "test.observe")

    def test_namespace_errors_and_no_cross_file_aliases(self):
        for imports, expression, error in (
            ("", "(test.arg 1)", "namespace not imported"),
            ("(import test)", "(arg 1)", "unexposed"),
            ("(import test) (use test.sub)", "(observe 1)", "unexposed"),
            ("(import test) (use test.sub)", "(get)", "unexposed"),
            ("(import test)", "(test.missing)", "unknown fixture export"),
            ("(import test)", "(test.sub.missing)", "unknown fixture export"),
            ("(use test.sub)", "1", "namespace not imported"),
            ("(import test as other)", "1", "conflicting"),
            ("(import test as x) (import other as x)", "1", "conflicting"),
            ("(import test as type)", "1", "conflicting"),
            ("(import test as u32)", "1", "conflicting"),
            ("(import conflict) (use conflict)", "1", "reserved"),
            ("(import test) (import unknown)", "1", "unknown fixture namespace"),
            ("(import test) (use test.sub) (use test)", "(arg 1)",
             "ambiguous name arg: test.arg, test.sub.arg"),
        ):
            with self.subTest(imports=imports, expression=expression):
                self.reject(f"{imports} (behavior demo {expression})", error)
        with self.assertRaisesRegex(Diagnostic, "unknown qualifier"):
            lower_sources({"a": "(import test as a) (behavior demo (a.arg 1))",
                           "b": "(behavior second (a.arg 2))"},
                          fixtures=FIXTURES, interfaces=(interface(), interface(behavior="second", id_=8)))

    def test_scalar_macros_cannot_intercept_qualified_or_exposed_exports(self):
        for name in ("k.observe", "test.observe", "type.future"):
            with self.subTest(name=name):
                self.reject(f"(import test as k) (defmacro {name} (x) `0) "
                            f"(behavior demo ({name} 1))", "qualified macro names", tier="templates")
        for directives, name, canonical in (
            ("(import test as k) (use k)", "observe", "test.observe"),
            ("(import test as k) (use k.sub)", "limit", "test.sub.limit"),
            ("(import test) (use test) (use test.sub)", "arg", "test.arg, test.sub.arg"),
            ("(import test) (defmacro expose () `(use test)) (expose)",
             "observe", "test.observe"),
        ):
            with self.subTest(name=name, directives=directives):
                self.reject(f"(defmacro {name} (x) `0) (behavior demo ({name} 1)) {directives}",
                            f"macro {name} conflicts with exposed fixture export.*: {canonical}",
                            tier="templates")
        b = lower("(defmacro arg () `5) (import test) (behavior demo (test.arg (arg)))",
                  tier="templates").behaviors[0]
        self.assertEqual(IRInstance(b).invoke(), (5,))

    def test_reserved_type_name_does_not_hide_qualified_app_export(self):
        self.reject("(defmacro type () `1) (behavior demo (type))", "reserved",
                    tier="templates")
        self.reject("(import app) (use app) (behavior demo (type))",
                    "exposure conflicts with reserved name: app.type")
        b = lower("(import app as a) (behavior demo (a.type))").behaviors[0]
        self.assertEqual(b.imports[0].name, "app.type")

    def test_exposure_requires_short_name_to_read_as_symbol(self):
        for short in ("-1", "+1", "t", "nil"):
            with self.subTest(short=short):
                export = Native(f"app.{short}", 20, (), U32, SAFE)
                fixtures = FixtureExports(natives=(export,))
                with self.assertRaisesRegex(Diagnostic, "unspellable fixture name") as caught:
                    lower("(import app as a) (use a) (behavior demo 1)", fixtures=fixtures)
                self.assertEqual(caught.exception.message,
                                 f"cannot expose unspellable fixture name: app.{short}")
                b = lower(f"(import app as a) (behavior demo (a.{short}))",
                          fixtures=fixtures).behaviors[0]
                assert_ir(self, b)
                self.assertEqual(b.imports, (export,))

    def test_contextual_literal_through_branches_and_either_operand(self):
        source = """
        (import test)
        (behavior demo
          (defvar n #xffffffff :type u32)
          (defentry value ((x u32) (gate bool)) :returns u32
            (if gate (+ 2 x) (+ x #b1)))
          (test.observe (if t #o377 (+ #x0 n)))
          n)
        """
        b = lower(source, DEFAULT, EntryBinding("value", 3)).behaviors[0]
        assert_ir(self, b)
        self.assertEqual(b.slots[0].initial.bits, 0xFFFFFFFF)
        self.assertEqual(b.entries[1].args, (U32, BOOL))
        self.assertEqual(b.entries[1].result, U32)
        self.assertEqual(IRInstance(b).invoke(3, (9, 1)), (11,))
        self.assertEqual(IRInstance(b).invoke(3, (9, 0)), (10,))

    def test_range_mismatch_and_inferred_bindings_are_fixed(self):
        for text, diagnostic in (
            ("#x80000000", "out of range for type.i32"),
            ("(defvar x -1 :type u32) x", "out of range for type.u32"),
            ("(defvar x 4294967296 :type u32) x", "out of range for type.u32"),
            ("(defvar x 1) (setf x u32.min)", "type mismatch"),
            ("(let ((x 1)) (+ x u32.min))", "type mismatch"),
            ("(let ((x (+ 1 2))) (setf x u32.min))", "type mismatch"),
            ("(+ i32.min u32.min)", "type mismatch"),
            ("(= i32.min u32.min)", "type mismatch"),
            ("(if 0 1 2)", "type mismatch"),
            ("(if t nil 2)", "type mismatch"),
            ("(and t 1)", "type mismatch"),
            ("(or 0 t)", "type mismatch"),
            ("(not 0)", "type mismatch"),
            ("(u32 nil)", "type mismatch"),
        ):
            with self.subTest(text=text):
                self.reject(f"(behavior demo {text})", diagnostic)

    def test_literal_representability_constrains_inferred_parameters_not_defaults(self):
        b = lower("""
        (behavior demo
          (defentry neg (x) (< x -1))
          (defentry high (x) (< #x80000000 x)))
        """, EntryBinding("neg", 1), EntryBinding("high", 2)).behaviors[0]
        assert_ir(self, b)
        self.assertEqual([entry.args for entry in b.entries], [(I32,), (U32,)])
        self.reject("(behavior demo (defentry ambig (x) (< x 0)))", "ambiguous type",
                    EntryBinding("ambig", 1))
        self.reject("(behavior demo (defentry conflict (x) (and (< x -1) (> x #x80000000))))",
                    "no parameter type can represent", EntryBinding("conflict", 1))
        for expression in ("#x80000000", "(+ #x80000000 0)", "(let ((x #x80000000)) x)"):
            self.reject(f"(behavior demo {expression})", "out of range for type.i32")

    def test_checked_arithmetic_and_casts(self):
        for expression, expected in (
            ("(/ -7 3)", -2), ("(/ 7 -3)", -2), ("(/ -7 -3)", 2),
            ("(i32 u32.max)", -1), ("(type.u32 -1)", 4294967295),
            ("(i32 #x100000001)", 1), ("(u32 42)", 42),
            ("(<= (/ -7 3) -2)", 1), ("(>= 0 1)", 0),
        ):
            with self.subTest(expression=expression):
                b = body(expression)
                self.assertEqual(IRInstance(b).invoke(), (expected,))
                self.assertFalse(b.imports)
        for expression, error in (
            ("(+ i32.max 1)", "overflow"),
            ("(- u32.min 1)", "overflow"),
            ("(* (u32 #x80000000) 2)", "overflow"),
            ("(/ i32.min -1)", "overflow"),
            ("(/ 1 (- 1 1))", "division by zero"),
            ("(let ((x 1)) (/ x 0))", "division by zero"),
            ("(and nil (= (/ 1 0) 0))", "division by zero"),
        ):
            with self.subTest(expression=expression):
                self.reject(f"(behavior demo {expression})", error)
        result = lower("(behavior demo (defvar n i32.min) (u32 42) (u32 -1) (u32 n))")
        self.assertEqual(len(result.warnings), 2)
        self.assertTrue(all("potentially lossy" in w.message for w in result.warnings))
        self.assertEqual(result.behaviors[0].imports[0].name, "lizp.scalar.i32.to-u32")
        source = "(behavior demo (defvar x 1) (+ x 1))"
        self.reject(source, "missing host fixture intrinsic", fixtures=FixtureExports())

    def test_scalar_errors_keep_operand_spans_and_expansion_trace(self):
        for source, message, primary, call, definition in (
            ("(defmacro bad (v) `(/ ,v 0))\n(behavior demo\n"
             "  (defvar n 1)\n  (if nil (bad n) 3))",
             "division by zero", (25, 26, 1, 26), (69, 76, 4, 11), (0, 28, 1, 1)),
            ("(defmacro bad () `(+ i32.max 1))\n(behavior demo\n  (if t 3 (bad)))",
             "checked arithmetic overflow for type.i32",
             (18, 31, 1, 19), (58, 63, 3, 11), (0, 32, 1, 1)),
            ("(defmacro bad () `4294967295)\n(behavior demo\n  (bad))",
             "integer literal out of range for type.i32",
             (18, 28, 1, 19), (47, 52, 3, 3), (0, 29, 1, 1)),
        ):
            with self.subTest(message=message):
                with self.assertRaises(Diagnostic) as caught:
                    lower(source, tier="templates")
                error = caught.exception
                self.assertEqual(error.message, message)
                self.assertEqual(error.span, Span("test.lizp", *primary))
                self.assertEqual(error.trace, (Span("test.lizp", *call), Span("test.lizp", *definition)))
                self.assertEqual(error.span.call_origin, Span("test.lizp", *call))

    def test_scalar_cast_warnings_keep_order_and_expansion_trace(self):
        result = lower("(defmacro cast (v) `(u32 ,v))\n(behavior demo\n"
                       "  (defvar n 1)\n  (cast n)\n  (cast -1))", tier="templates")
        self.assertEqual(len(result.warnings), 2)
        for warning, call in zip(result.warnings, ((62, 70, 4, 3), (73, 82, 5, 3))):
            self.assertEqual(warning.message, "potentially lossy explicit cast to type.u32")
            self.assertEqual(warning.span, Span("test.lizp", 20, 28, 1, 21))
            self.assertEqual(warning.trace, (Span("test.lizp", *call), Span("test.lizp", 0, 29, 1, 1)))
            self.assertEqual(warning.span.call_origin, Span("test.lizp", *call))

    def test_dynamic_numeric_operators_use_exact_fixture_signatures(self):
        b = lower("""
        (behavior demo
          (defentry signed ((x i32) (y i32)) :returns bool (> (/ x y) -1))
          (defentry unsigned ((x u32) (y u32)) :returns i32 (i32 (/ x y))))
        """, EntryBinding("signed", 11), EntryBinding("unsigned", 4)).behaviors[0]
        assert_ir(self, b)
        self.assertEqual([entry.id for entry in b.entries], [4, 11])
        self.assertEqual({(n.name, n.args, n.result) for n in b.imports}, {
            ("lizp.scalar.i32.div", (I32, I32), I32),
            ("lizp.scalar.u32.div", (U32, U32), U32),
            ("lizp.scalar.i32.gt", (I32, I32), BOOL),
            ("lizp.scalar.u32.to-i32", (U32,), I32),
        })

    def test_known_result_keeps_effectful_operands_in_order(self):
        b = body("(defvar n 0) (+ (setf n 1) (setf n 2))")
        assert_ir(self, b)
        self.assertEqual(b.imports, ())
        vm = IRInstance(b)
        self.assertEqual(vm.invoke(), (3,))
        self.assertEqual(vm.data, [2])

    def test_equal_if_arms_are_known_without_erasing_condition_effects(self):
        for expression, error in (
            ("(/ 100 (if (test.predicate x) 0 0))", "division by zero"),
            ("(+ (if (test.predicate x) i32.max i32.max) 1)", "overflow"),
            ("(/ (if (test.predicate x) i32.min i32.min) -1)", "overflow"),
        ):
            with self.subTest(expression=expression):
                self.reject(f"(import test) (behavior demo (defentry f ((x bool)) {expression}))",
                            error, EntryBinding("f", 3))
        b = lower("""
        (import test)
        (behavior demo
          (defentry equal ((x bool)) (+ (if (test.predicate x) 1 1) 2))
          (defentry unequal ((x bool)) (/ 100 (if (test.predicate x) 0 1))))
        """, EntryBinding("equal", 3), EntryBinding("unequal", 4)).behaviors[0]
        assert_ir(self, b)
        vm = IRInstance(b)
        for flag in (0, 1):
            self.assertEqual(vm.invoke(3, (flag,)), (3,))
            self.assertEqual(vm.calls, [("test.predicate", (flag,))])
        calls = [i.operand.name for i in b.entries[1].code if i.op is Op.NATIVE]
        self.assertEqual(calls, ["test.predicate", "lizp.scalar.i32.div"])

    def test_absorbing_boolean_operand_makes_result_known_after_unknown_prefix(self):
        for expression in (
            "(/ 1 (if (and (test.predicate x) nil) 1 0))",
            "(/ 1 (if (or (test.predicate x) t) 0 1))",
        ):
            with self.subTest(expression=expression):
                self.reject(f"(import test) (behavior demo (defentry f ((x bool)) {expression}))",
                            "division by zero", EntryBinding("f", 3))
        b = lower("""
        (import test)
        (behavior demo
          (defentry both ((x bool))
            (+ (if (and (test.predicate x) (test.predicate t) nil (test.predicate nil)) 1 2) 3))
          (defentry either ((x bool))
            (+ (if (or (test.predicate x) (test.predicate nil) t (test.predicate t)) 2 1) 3)))
        """, EntryBinding("both", 3), EntryBinding("either", 4)).behaviors[0]
        assert_ir(self, b)
        self.assertEqual([native.name for native in b.imports], ["test.predicate"])
        vm = IRInstance(b)
        for entry, flag, observed in (
            (3, 0, [0]), (3, 1, [1, 1]), (4, 0, [0, 0]), (4, 1, [1]),
        ):
            with self.subTest(entry=entry, flag=flag):
                self.assertEqual(vm.invoke(entry, (flag,)), (5,))
                self.assertEqual(vm.calls, [("test.predicate", (value,)) for value in observed])

    def test_boolean_short_circuit_and_forward_joins(self):
        b = lower("""
        (import test)
        (behavior demo
          (defentry check ((flag bool)) :returns bool
            (and (not (test.predicate flag))
                 (or (test.predicate t) (test.predicate nil)) (test.predicate t))))
        """, EntryBinding("check", 9)).behaviors[0]
        assert_ir(self, b)
        vm = IRInstance(b)
        self.assertEqual(vm.invoke(9, (0,)), (1,))
        self.assertEqual(vm.calls, [("test.predicate", (0,)), ("test.predicate", (1,)),
                                    ("test.predicate", (1,))])
        self.assertEqual(vm.invoke(9, (1,)), (0,))
        self.assertEqual(vm.calls, [("test.predicate", (1,))])
        self.assertEqual(IRInstance(body("(and)")).invoke(), (1,))
        self.assertEqual(IRInstance(body("(or)")).invoke(), (0,))

    def test_inline_arguments_once_parallel_let_and_callee_lexical_scope(self):
        b = lower("""
        (import test)
        (behavior demo
          (defvar state 3)
          (defun f ((used i32) (unused i32)) (+ (+ used used) state))
          (let ((state 7))
            (let ((state 40) (arg state))
              (f (test.arg arg) (test.arg state)))))
        """).behaviors[0]
        assert_ir(self, b)
        self.assertEqual((b.persistent_cells, b.private_cells), (1, 5))
        vm = IRInstance(b)
        self.assertEqual(vm.invoke(), (17,))
        self.assertEqual(vm.calls[:2], [("test.arg", (7,)), ("test.arg", (40,))])
        self.assertEqual(sum(name == "test.arg" for name, _ in vm.calls), 2)
        self.assertTrue(any(ins.inlined_from for ins in b.entries[0].code))

    def test_private_slots_do_not_leak_across_entries_or_faults(self):
        b = lower("""
        (import test)
        (behavior demo
          (defvar total (+ 5 5))
          (defentry set ((n i32) (fault bool)) :returns i32
            (let ((local (+ n 1)))
              (setf total local)
              (if fault (test.fail))
              (if fault (let ((x 0)) x) (let ((x n)) (setf x (+ x local))))))
          (defentry read () total)
          (defentry-default () total))
        """, DEFAULT, EntryBinding("set", 10), EntryBinding("read", 3)).behaviors[0]
        assert_ir(self, b)
        vm = IRInstance(b)
        self.assertEqual(vm.invoke(), (10,))
        with self.assertRaises(Fault):
            vm.invoke(10, (2, 1))
        self.assertEqual(vm.invoke(3), (3,))
        self.assertEqual(vm.invoke(10, (100, 0)), (201,))
        self.assertEqual(vm.invoke(10, (8, 0)), (17,))
        self.assertEqual(vm.invoke(3), (9,))
        self.assertEqual(IRInstance(b).invoke(3), (10,))

    def test_signatures_forward_calls_and_rejected_recursion(self):
        b = body("""
          (defun f (x) :returns bool (if x (g 8) nil))
          (defun g ((n u32)) (> n 5))
          (f t)
        """)
        assert_ir(self, b)
        self.assertEqual(b.entries[0].result, BOOL)
        for definition, error in (
            ("(defun f (x) (+ x 1))", "ambiguous type"),
            ("(defun f (x) x)", "ambiguous type"),
            ("(defun f () (f))", "recursive"),
            ("(defun f () (g)) (defun g () (f))", "recursive"),
            ("(defun f () y)", "unknown or unexposed"),
            ("(defun f ((x void)) t)", "void is not a parameter"),
        ):
            with self.subTest(definition=definition):
                self.reject(f"(behavior demo {definition} 0)", error)

    def test_entry_authority_void_and_profiles(self):
        b = lower("(import test) (behavior demo (defentry go () :returns void (test.observe 42) 3))",
                  EntryBinding("go", 17, Profile.INLINE)).behaviors[0]
        assert_ir(self, b)
        self.assertEqual([(entry.id, entry.result) for entry in b.entries], [(17, None)])
        self.assertEqual(IRInstance(b).invoke(17), ())
        for text, error in (
            ("(behavior demo (defvar x 0))", "no entries"),
            ("(behavior demo (defentry-default () 1) (defentry-default () 2))", "duplicate default"),
            ("(behavior demo (defentry-default () 1) 2)", "cannot mix"),
            ("(behavior demo (defentry-default ((n i32)) n))", "cannot take arguments"),
            ("(behavior demo (defentry go () 1))", "fixture entry bindings differ"),
            ("(behavior demo (defentry go () 1) (defentry go () 1))", "duplicate behavior declaration"),
            ("(import test) (behavior demo (test.wait))", "not permitted"),
        ):
            with self.subTest(text=text):
                self.reject(text, error)
        self.reject("(import test) (behavior demo (test.thread))", "not permitted",
                    EntryBinding(None, 0, Profile.INLINE))
        with self.assertRaisesRegex(ValueError, "invalid or duplicate fixture entry"):
            lower("(behavior demo 1)", EntryBinding("go", 0))

    def test_unsupported_features_and_initializer_constraints(self):
        for text, error in (
            ("(behavior demo &test.object)", "runtime references/handles"),
            ("(behavior demo ev.temperature)", "structured field"),
            ("(behavior demo (on &test.event (ev) ev.temperature))", "event entries"),
            ("(behavior demo (defvar n 0 :type u16) n)", "unsupported"),
            ("(behavior demo (defvar n 0 :type (array i32 4)) n)", "expected package v1 type"),
            ("(behavior demo (defvar n 0 :type void) n)", "not a persistent cell"),
            ("(behavior demo 1.25)", "floating-point"),
            ("(behavior demo '(1 2))", "quote is unsupported"),
            ("(behavior demo (array 1 2))", "unsupported scalar"),
            ("(component dev :label x)", "static configuration"),
            ("(import test) (behavior demo (defvar n (test.arg 3)) n)", "calls are not allowed"),
            ("(behavior demo (defvar n (+ 1 i32.max)) n)", "overflow"),
            ("(behavior demo (defvar n 1) (defvar m n) m)", "state reads are not allowed"),
            ("(behavior demo (defvar m n) (defvar n 1) m)", "state reads are not allowed"),
        ):
            with self.subTest(text=text):
                self.reject(text, error)

    def test_macro_provenance_for_metadata_and_binding_transfers(self):
        def source(inner, behavior):
            return (f"(defmacro inner () `{inner})\n"
                    "(defmacro outer () `(inner))\n"
                    f"{behavior}")

        def locations(spans):
            return [(s.source, s.line, s.column) for s in spans]

        trace = [("test.lizp", 3, 16), ("test.lizp", 2, 1),
                 ("test.lizp", 2, 21), ("test.lizp", 1, 1)]
        named = (EntryBinding("run", 5),)
        for inner, behavior, entries, error, column, extra in (
            ("(when 123 nil)", "(behavior demo (outer))", (), "type mismatch", 27,
             [("test.lizp", 1, 21)]),
            ("(defvar n 1 :type u16)", "(behavior demo (outer) 0)", (),
             "unsupported in package v1", 39, []),
            ("(defvar n 1 :type void)", "(behavior demo (outer) 0)", (),
             "void is not a persistent cell", 39, []),
            ("(defentry run ((n void)) n)", "(behavior demo (outer))", named,
             "void is not a parameter type", 39, []),
            ("(setf missing 9)", "(behavior demo (outer))", (),
             "unknown assignment target", 27, []),
        ):
            with self.subTest(inner=inner):
                with self.assertRaisesRegex(Diagnostic, error) as caught:
                    lower(source(inner, behavior), *entries, tier="templates")
                self.assertEqual(locations([caught.exception.span]), [("test.lizp", 1, column)])
                self.assertEqual(locations(caught.exception.trace), trace + extra)

        for inner, entries, columns in (
            ("(defentry run ((n i32)) n)", named, [37]),
            ("(let ((n 1)) (setf n 9))", (), [28, 40]),
        ):
            with self.subTest(inner=inner):
                b = lower(source(inner, "(behavior demo (outer))"),
                          *entries, tier="templates").behaviors[0]
                spans = [i.span for i in b.entries[0].code if i.op is Op.STORE]
                self.assertEqual(locations(spans), [("test.lizp", 1, c) for c in columns])
                for span in spans:
                    self.assertEqual(locations(span.trace), trace)

    def test_macro_fresh_binding(self):
        b = lower("""
        (defmacro once (arg) (let ((g (gensym))) `(let ((,g ,arg)) (+ ,g ,g))))
        (behavior demo (let ((g 91)) (once 8)))
        """, tier="programmable").behaviors[0]
        assert_ir(self, b)
        self.assertEqual(IRInstance(b).invoke(), (16,))

    def test_direct_fresh_macro_result_keeps_trace_at_inline_argument_transfer(self):
        source = ("(defmacro pass (v) v)\n"
                  "(defmacro outer () (let ((g (gensym))) `(let ((,g 8)) (f (pass ,g)))))\n"
                  "(behavior demo (defun f ((x i32)) x) (outer))")
        b = lower(source, tier="programmable").behaviors[0]
        assert_ir(self, b)
        self.assertEqual(IRInstance(b).invoke(), (8,))
        code = b.entries[0].code
        transfers = [i for i in code if (i.op, i.operand) in ((Op.LOAD, 0), (Op.STORE, 1))]
        self.assertEqual([i.op for i in transfers], [Op.LOAD, Op.STORE])
        for i in transfers:
            self.assertEqual((i.span.source, i.span.line, i.span.column), ("test.lizp", 2, 64))
            self.assertEqual([(s.source, s.line, s.column) for s in i.span.trace],
                             [("test.lizp", 3, 38), ("test.lizp", 2, 1),
                              ("test.lizp", 2, 58), ("test.lizp", 1, 1)])

    def test_unbound_fresh_macro_result_keeps_initializer_trace(self):
        with self.assertRaisesRegex(Diagnostic, "unbound fresh identifier") as caught:
            lower("(defmacro bad () (gensym))\n(behavior demo (defvar n (bad)) n)",
                  tier="programmable")
        span = caught.exception.span
        self.assertEqual((span.source, span.line, span.column), ("test.lizp", 1, 18))
        self.assertEqual([(s.source, s.line, s.column) for s in caught.exception.trace],
                         [("test.lizp", 2, 26), ("test.lizp", 1, 1)])

    def test_forwarded_binding_metadata_keeps_full_expansion_lineage(self):
        def source(form):
            return ("(defmacro pass (v) v)\n"
                    f"(defmacro outer () (let ((g (gensym))) `(pass {form})))\n"
                    "(behavior demo (outer))")

        trace = [("test.lizp", 3, 16), ("test.lizp", 2, 1),
                 ("test.lizp", 2, 41), ("test.lizp", 1, 1)]
        for form, columns in (("(let ((,g 8)) ,g)", [54, 61]), ("(let ((v 8)) v)", [54, 60])):
            with self.subTest(form=form):
                b = lower(source(form), tier="programmable").behaviors[0]
                assert_ir(self, b)
                self.assertEqual(IRInstance(b).invoke(), (8,))
                transfers = [i for i in b.entries[0].code if i.op in (Op.LOAD, Op.STORE)]
                self.assertEqual([i.op for i in transfers], [Op.STORE, Op.LOAD])
                self.assertEqual([(i.span.line, i.span.column) for i in transfers],
                                 [(2, c) for c in columns])
                for i in transfers:
                    self.assertEqual([(s.source, s.line, s.column) for s in i.span.trace], trace)
        for form in ("(setf ,g 9)", "(setf missing 9)"):
            with self.subTest(form=form):
                with self.assertRaisesRegex(Diagnostic, "unknown assignment target") as caught:
                    lower(source(form), tier="programmable")
                self.assertEqual((caught.exception.span.line, caught.exception.span.column), (2, 53))
                self.assertEqual([(s.source, s.line, s.column) for s in caught.exception.trace],
                                 trace)

    def test_implicit_entry_does_not_inherit_expansion_from_first_sibling(self):
        prefix = "(defmacro pass (v) v)\n"
        suffix = "\n(behavior demo (pass 0) (outer))"
        trace = [("test.lizp", 3, 25), ("test.lizp", 2, 1),
                 ("test.lizp", 2, 41), ("test.lizp", 1, 1)]
        for form in ("(let ((,g 8)) ,g)", "(let ((v 8)) v)"):
            with self.subTest(form=form):
                source = prefix + f"(defmacro outer () (let ((g (gensym))) `(pass {form})))" + suffix
                b = lower(source, tier="programmable").behaviors[0]
                self.assertEqual(IRInstance(b).invoke(), (8,))
                transfers = [i for i in b.entries[0].code if i.op in (Op.STORE, Op.LOAD)]
                self.assertEqual([i.op for i in transfers], [Op.STORE, Op.LOAD])
                for i in transfers:
                    self.assertEqual([(s.source, s.line, s.column) for s in i.span.trace], trace)
        for form in ("(setf ,g 9)", "(setf missing 9)"):
            with self.subTest(form=form):
                source = prefix + f"(defmacro outer () (let ((g (gensym))) `(pass {form})))" + suffix
                with self.assertRaisesRegex(Diagnostic, "unknown assignment target") as caught:
                    lower(source, tier="programmable")
                self.assertEqual([(s.source, s.line, s.column) for s in caught.exception.trace],
                                 trace)

    def test_inline_budget_is_checked_after_resolution(self):
        definitions = ["(defun fn0 () 1)"]
        definitions.extend(f"(defun fn{i} () (fn{i-1}))" for i in range(1, 34))
        self.reject(f"(behavior demo {' '.join(definitions)} (fn33))", "inline depth limit")

    def test_fixture_bindings_are_explicit_and_validated(self):
        cases = (
            (FixtureExports(natives=(Native("type.x", 1, (), BOOL, SAFE),)), "fixture export"),
            (FixtureExports(natives=(Native("app.x", 0, (), BOOL, SAFE),)), "fixture native binding"),
            (FixtureExports(natives=(Native("app.x", 10, (), BOOL, SAFE),
                                     Native("app.y", 10, (), BOOL, SAFE))), "fixture native binding"),
            (FixtureExports(intrinsics=(Native("lizp.scalar.u32.div", 1, (I32, I32), I32, SAFE),)),
             "fixture intrinsic"),
            (FixtureExports(constants=(ConstantExport("app.flag", Cell(BOOL, 2)),)), "fixture constant"),
        )
        for fixtures, error in cases:
            with self.subTest(fixtures=fixtures), self.assertRaisesRegex(ValueError, error):
                lower("(behavior demo 1)", fixtures=fixtures)

    def test_fixture_interface_ids_are_unique_within_compilation(self):
        sources = {"a": "(behavior demo 1)", "b": "(behavior second (defentry run () 1))"}
        named = EntryBinding("run", 3)
        with self.assertRaisesRegex(ValueError, "duplicate fixture interface ID: 7"):
            lower_sources(sources, fixtures=FIXTURES,
                          interfaces=(interface(), interface(named, behavior="second")))
        result = lower_sources(sources, fixtures=FIXTURES,
                               interfaces=(interface(), interface(named, behavior="second", id_=8)))
        self.assertEqual([(b.interface_id, tuple(entry.id for entry in b.entries))
                          for b in result.behaviors], [(7, (0,)), (8, (3,))])


if __name__ == "__main__":
    unittest.main()
