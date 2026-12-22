import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from frontends.lizp.reader import Diagnostic
from frontends.lizp.static_build import analyze_static


QUEUE_SOURCE = """\
(deffeature messaging.queue
  (defprop capacity u32 :required t :min 1)
  (defprop item-size u32 :required t :min 1)
  (defprop double-buffer bool :default nil)
  (defprop watermark u32)
  (defvar size (* capacity item-size) :type u32)
  (when double-buffer (setf size (* size 2)))
  (defconst storage-size size :type u32))
(feature events :compatible messaging.queue :label events :enabled t
  :capacity 16 :item-size 32 :double-buffer t)
(feature commands :compatible messaging.queue :label commands :enabled t
  :capacity 8 :item-size 16)
(defconst application-memory
  (+ feat.events.storage-size feat.commands.storage-size) :type u32)
(feature-group diagnostics :label diagnostics
  (defconst group-value 7 :type i32)
  (feature debug :compatible messaging.queue :label debug :enabled t
    :capacity 1 :item-size 4))
(feature spare :compatible messaging.queue :label spare :capacity 2
  (defconst slot-count capacity :type u32))
(feature-group a_b (feature-group c (defconst path-value 1 :type i32)))
(feature-group a (feature-group b_c (defconst path-value 2 :type i32)))
"""


class StaticCApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "config.lizp"
        self.output = self.root / "out"

    def generate(self, source=QUEUE_SOURCE):
        self.source.write_text(source, encoding="utf-8")
        outputs, _ = analyze_static(self.source, self.output)
        self.output.mkdir(exist_ok=True)
        (self.output / "lizp_generated.h").write_text(outputs[0][1], encoding="ascii")

    def compile_and_run(self, c_source, *, freestanding=False):
        compiler = shutil.which("cc")
        if compiler is None:
            self.skipTest("cc is unavailable")
        source = self.root / "api.c"
        executable = self.root / "api"
        source.write_text(c_source, encoding="ascii")
        command = [compiler, "-std=c11", "-pedantic-errors", "-Wall", "-Wextra",
                   "-Werror", "-Wundef", "-I", str(self.output)]
        if freestanding:
            command.extend(("-ffreestanding", "-fsyntax-only"))
        else:
            command.extend((str(source), "-o", str(executable)))
        if freestanding:
            command.append(str(source))
        subprocess.run(command, check=True, capture_output=True, text=True)
        if not freestanding:
            subprocess.run([str(executable)], check=True, capture_output=True, text=True)

    def test_cp2_string_accessors_emit_exact_portable_bytes(self):
        source = r'''
(defconst wire "é\"\\\n\r\t??/9\u{0080}🌍")
(defconst empty "")
(defvar private "not exported")
(deffeature s
  (defprop title string :default "")
  (defprop missing string)
  (defprop required string :required t)
  (defconst caption title))
(feature full :compatible s :label full :required "supplied")
(feature partial :compatible s :label partial :title "B")
'''
        source += '(defconst longest "' + 'é' * 384 + '")'
        self.generate(source)
        header = (self.output / "lizp_generated.h").read_bytes()
        self.assertTrue(header.isascii())
        self.assertNotIn(b"\r", header)
        self.assertIn(rb'#define LZ_STATIC_GLOBAL_VALUE_wire "\303\251\042\134\012\015\011\077\077\057\071\302\200\360\237\214\215"'
                      + b"\n", header)
        self.generate(source)
        self.assertEqual((self.output / "lizp_generated.h").read_bytes(), header)
        c_source = r'''
#include "lizp_generated.h"
#define FULL LZ_FEAT_LABEL(full)
#define PARTIAL LZ_FEAT_PATH(partial)
#if !LZ_CONST_EXISTS(empty) || !LZ_FEAT_PROP_EXISTS(FULL, title) || !LZ_FEAT_CONST_EXISTS(FULL, caption)
#error missing present empty string
#endif
#if LZ_CONST_EXISTS(private) || LZ_FEAT_PROP_EXISTS(FULL, missing) || LZ_FEAT_CONST_EXISTS(PARTIAL, caption)
#error unexpected string export
#endif
static const unsigned char wire[] = LZ_CONST(wire);
static const unsigned char concatenated[] = LZ_CONST(empty) LZ_FEAT_PROP(PARTIAL, title);
static const unsigned char caption[] = LZ_FEAT_CONST(FULL, caption);
static const unsigned char longest[] = LZ_CONST(longest);
_Static_assert(sizeof wire == 18 && sizeof caption == 1, "one terminator");
_Static_assert(sizeof longest == 769, "longest literal");
_Static_assert(sizeof concatenated == 2, "direct accessors can concatenate");
int main(void)
{
    static const unsigned char expected[] = {
        0xc3, 0xa9, 0x22, 0x5c, 10, 13, 9, 0x3f, 0x3f, 0x2f, 0x39,
        0xc2, 0x80, 0xf0, 0x9f, 0x8c, 0x8d, 0
    };
    unsigned int calls = 0;
    const char *present = LZ_FEAT_PROP_OR(FULL, title, (++calls, "\101"));
    const char *absent = LZ_FEAT_PROP_OR(FULL, missing, (++calls, "\101"));
    for (unsigned int i = 0; i < sizeof expected; ++i) {
        if (wire[i] != expected[i]) {
            return 1;
        }
    }
    for (unsigned int i = 0; i < sizeof longest - 1; i += 2) {
        if (longest[i] != 0xc3 || longest[i + 1] != 0xa9) {
            return 2;
        }
    }
    return !(longest[768] == 0 && caption[0] == 0 &&
             concatenated[0] == 0x42 && concatenated[1] == 0 &&
             present[0] == 0 && absent[0] == 0x41 && calls == 1);
}
'''
        self.compile_and_run(c_source)
        self.compile_and_run(c_source, freestanding=True)

    def test_spec_queue_api_hosted_and_freestanding(self):
        self.generate()
        c_source = """\
#include "lizp_generated.h"
#define ENABLED 1
#define EXISTS 0
#define PROP_HAS 0
#define CONST_HAS 0
#define PROP_VALUE 77UL
#define CONST_VALUE 88UL
#define EVENTS LZ_FEAT_LABEL(events)
#define COMMANDS LZ_FEAT_LABEL(commands)
#define DIAGNOSTICS LZ_FEAT_PATH(diagnostics)
#define DEBUG LZ_FEAT_PATH(DIAGNOSTICS, debug)
#define SPARE LZ_FEAT_LABEL(spare)
#define CAPACITY capacity
#define QUEUE_SCHEMA messaging_queue
#define CAP(node) LZ_FEAT_PROP(node, capacity),
#define STORAGE(node) LZ_FEAT_CONST(node, storage_size),
#if !LZ_CONST_EXISTS(application_memory)
#error missing_constant
#endif
_Static_assert(LZ_FEAT_EXISTS(EVENTS), "events exists");
_Static_assert(LZ_FEAT_IS_ENABLED(EVENTS), "events enabled");
_Static_assert(LZ_FEAT_EXISTS(DIAGNOSTICS) && !LZ_FEAT_IS_ENABLED(DIAGNOSTICS),
               "disabled group exists");
_Static_assert(LZ_FEAT_CONST(DIAGNOSTICS, group_value) == 7LL,
               "group constants are public");
_Static_assert(LZ_FEAT_EXISTS(DEBUG) && !LZ_FEAT_IS_ENABLED(DEBUG),
               "parent disablement is inherited");
_Static_assert(LZ_FEAT_PROP(EVENTS, CAPACITY) == 16UL, "aliased member key");
_Static_assert(_Generic(LZ_FEAT_PROP_OR(EVENTS, capacity, 1), unsigned long: 1, default: 0),
               "present value keeps its type");
_Static_assert(LZ_FEAT_PROP(DEBUG, capacity) == 1UL, "disabled property remains");
_Static_assert(LZ_FEAT_PROP_OR(DEBUG, watermark, (2UL + 5UL)) == 7UL,
               "absent property fallback");
_Static_assert(_Generic(LZ_FEAT_PROP_OR(SPARE, item_size, 1), int: 1, default: 0),
               "absent fallback keeps its type");
_Static_assert(LZ_FEAT_PROP_OR(COMMANDS, double_buffer, 1UL) == 0,
               "false is present, not fallback");
_Static_assert(!LZ_FEAT_PROP_EXISTS(EVENTS, unknown_member), "unknown property");
_Static_assert(LZ_FEAT_CONST(EVENTS, storage_size) == 1024UL, "public constant");
_Static_assert(LZ_FEAT_CONST(SPARE, slot_count) == 2UL, "instance constant");
_Static_assert(!LZ_FEAT_CONST_EXISTS(SPARE, storage_size), "inactive constant");
_Static_assert(!LZ_FEAT_CONST_EXISTS(EVENTS, size), "private constant is absent");
_Static_assert(!LZ_FEAT_EXISTS(LZ_FEAT_LABEL(not_declared)), "unknown label");
_Static_assert(!LZ_FEAT_EXISTS(LZ_FEAT_PATH(not_declared)), "unknown path");
_Static_assert(!LZ_FEAT_EXISTS(LZ_FEAT_PATH(LZ_FEAT_PATH(not_declared), debug)),
               "missing node remains missing when a path continues");
_Static_assert(LZ_FEAT_COUNT(QUEUE_SCHEMA) == 4UL, "all exact-schema nodes");
_Static_assert(LZ_FEAT_COUNT_ENABLED(QUEUE_SCHEMA) == 2UL, "enabled count");
_Static_assert(LZ_FEAT_COUNT(unknown_schema) == 0UL, "unknown schema count");
_Static_assert(LZ_CONST(application_memory) == 1152UL, "global constant value");
_Static_assert(!LZ_CONST_EXISTS(unknown_constant), "unknown global constant");
_Static_assert(LZ_FEAT_CONST(LZ_FEAT_PATH(a_b, c), path_value) == 1LL,
               "adversarial path one");
_Static_assert(LZ_FEAT_CONST(LZ_FEAT_PATH(a, b_c), path_value) == 2LL,
               "adversarial path two");
#define COMPOSED LZ_FEAT_PATH(diagnostics)
_Static_assert(LZ_FEAT_EXISTS(LZ_FEAT_PATH(COMPOSED, debug)), "composed path");
static const unsigned long all_capacities[] = {
    LZ_FEAT_FOREACH(messaging_queue, CAP)
};
static const unsigned long enabled_storage[] = {
    LZ_FEAT_FOREACH_ENABLED(messaging_queue, STORAGE)
};
#define ONE_MORE(node) + 1
enum { no_matches = 1 LZ_FEAT_FOREACH(unknown_schema, ONE_MORE) };
static unsigned int fallback_calls;
_Static_assert(sizeof all_capacities / sizeof all_capacities[0] == 4, "all iteration");
_Static_assert(sizeof enabled_storage / sizeof enabled_storage[0] == 2, "enabled iteration");
_Static_assert(no_matches == 1, "unknown-schema iteration is empty");
int main(void)
{
    return !(LZ_FEAT_PROP_OR(EVENTS, capacity, ++fallback_calls) == 16UL &&
             fallback_calls == 0U &&
             all_capacities[0] == 16UL && all_capacities[1] == 8UL &&
             all_capacities[2] == 1UL && all_capacities[3] == 2UL &&
             enabled_storage[0] == 1024UL && enabled_storage[1] == 128UL);
}
"""
        self.compile_and_run(c_source)
        self.compile_and_run(c_source, freestanding=True)

    def test_path_limit_and_chaining_from_a_node_handle(self):
        chain = "(feature-group d0"
        for index in range(1, 16):
            chain += f" (feature-group d{index}"
        chain += ")" * 16
        self.generate(chain)
        names = [f"d{index}" for index in range(16)]
        path = ", ".join(names)
        prefix = ", ".join(names[:-1])
        suffix = ", ".join(names[2:])
        self.compile_and_run(
            '#include "lizp_generated.h"\n'
            f"_Static_assert(LZ_FEAT_EXISTS(LZ_FEAT_PATH({path})), \"16 step path\");\n"
            f"_Static_assert(LZ_FEAT_EXISTS(LZ_FEAT_PATH(LZ_FEAT_PATH(d0, d1), {suffix})), "
            '"continued path");\n'
            f"_Static_assert(!LZ_FEAT_EXISTS(LZ_FEAT_PATH({prefix}, absent)), "
            '"missing final prefix step");\n'
            "int main(void) { return 0; }\n")

    def test_empty_configuration_still_exposes_every_query_family(self):
        self.generate("")
        self.compile_and_run(
            '#include "lizp_generated.h"\n'
            "_Static_assert(!LZ_FEAT_EXISTS(LZ_FEAT_LABEL(unknown)), \"missing label\");\n"
            "_Static_assert(!LZ_FEAT_EXISTS(LZ_FEAT_PATH(unknown)), \"missing path\");\n"
            "_Static_assert(!LZ_FEAT_IS_ENABLED(LZ_FEAT_PATH(unknown)), \"missing disabled\");\n"
            "_Static_assert(!LZ_CONST_EXISTS(unknown), \"missing global constant\");\n"
            "_Static_assert(!LZ_FEAT_CONST_EXISTS(LZ_FEAT_PATH(unknown), member), "
            '"missing node constant");\n'
            "_Static_assert(!LZ_FEAT_PROP_EXISTS(LZ_FEAT_PATH(unknown), member), "
            '"missing property");\n'
            "_Static_assert(LZ_FEAT_PROP_OR(LZ_FEAT_PATH(unknown), member, "
            "(3UL + 4UL)) == 7UL, \"missing fallback\");\n"
            "_Static_assert(LZ_FEAT_COUNT(unknown_schema) == 0UL, \"zero count\");\n"
            "_Static_assert(LZ_FEAT_COUNT_ENABLED(unknown_schema) == 0UL, "
            '"zero enabled count");\n'
            "#define EMPTY_CALLBACK(node) + 1\n"
            "enum { empty_iteration = 1 LZ_FEAT_FOREACH(unknown_schema, EMPTY_CALLBACK) };\n"
            "enum { empty_enabled_iteration = 1 "
            "LZ_FEAT_FOREACH_ENABLED(unknown_schema, EMPTY_CALLBACK) };\n"
            "_Static_assert(empty_iteration == 1 && empty_enabled_iteration == 1, "
            '"zero callbacks");\n'
            "int main(void) { return 0; }\n")

    def test_inherited_members_and_exact_compatible_iteration(self):
        self.generate(
            "(deffeature base (defprop capacity u32 :default 17) "
            "(defconst bytes (* capacity 2) :type u32))\n"
            "(deffeature derived :extends base (defprop extra u32 :default 3))\n"
            "(feature instance :compatible derived :label instance)\n")
        self.compile_and_run(
            '#include "lizp_generated.h"\n'
            "_Static_assert(LZ_FEAT_COUNT(derived) == 1UL, \"derived instance\");\n"
            "_Static_assert(LZ_FEAT_COUNT(base) == 0UL, \"no base instance\");\n"
            "_Static_assert(LZ_FEAT_COUNT_ENABLED(derived) == 0UL, \"disabled instance\");\n"
            "_Static_assert(LZ_FEAT_PROP(LZ_FEAT_LABEL(instance), capacity) == 17UL, "
            '"inherited property");\n'
            "_Static_assert(LZ_FEAT_CONST(LZ_FEAT_LABEL(instance), bytes) == 34UL, "
            '"inherited constant");\n'
            "#define VISIT(node) + 1\n"
            "enum { derived_visits = 0 LZ_FEAT_FOREACH(derived, VISIT) };\n"
            "enum { base_visits = 0 LZ_FEAT_FOREACH(base, VISIT) };\n"
            "_Static_assert(derived_visits == 1 && base_visits == 0, "
            '"exact-schema iteration");\n'
            "int main(void) { return 0; }\n")

    def test_missing_accessor_has_no_value_fallback_and_keys_collide_per_scope(self):
        self.generate("(defconst present 1)")
        c_source = self.root / "missing.c"
        c_source.write_text(
            '#include "lizp_generated.h"\n'
            "int main(void) { return LZ_CONST(missing); }\n",
            encoding="ascii",
        )
        compiler = shutil.which("cc")
        if compiler is None:
            self.skipTest("cc is unavailable")
        result = subprocess.run(
            [compiler, "-std=c11", "-pedantic-errors", "-Werror", "-Wundef",
             "-I", str(self.output), "-fsyntax-only", str(c_source)],
            capture_output=True, text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("LZ_STATIC_GLOBAL_VALUE_missing", result.stderr)

        self.generate(
            "(deffeature optional (defprop value u32))\n"
            "(feature node :compatible optional :label node)\n")
        c_source.write_text(
            '#include "lizp_generated.h"\n'
            "int main(void) { return LZ_FEAT_PROP(LZ_FEAT_LABEL(node), value); }\n",
            encoding="ascii",
        )
        result = subprocess.run(
            [compiler, "-std=c11", "-pedantic-errors", "-Werror", "-Wundef",
             "-I", str(self.output), "-fsyntax-only", str(c_source)],
            capture_output=True, text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("LZ_STATIC_PROP_VALUE_", result.stderr)

        self.source.write_text(
            "(feature-group rx-queue)\n(feature-group rx_queue)\n",
            encoding="utf-8",
        )
        with self.assertRaises(Diagnostic) as caught:
            analyze_static(self.source, self.output)
        self.assertIn("sibling name key collision", caught.exception.message)
        self.assertIn("root siblings", caught.exception.message)
        self.assertIn("rx-queue and rx_queue", caught.exception.message)
        self.assertIn("first at", caught.exception.message)

        for source, message in (
            ("(feature-group first :label rx-queue)\n"
             "(feature-group second :label rx_queue)\n", "label key collision"),
            ("(deffeature base (defprop rx-queue u32))\n"
             "(deffeature derived :extends base (defprop rx_queue u32))\n"
             "(feature node :compatible derived)\n", "public member key collision"),
        ):
            with self.subTest(source=source):
                self.source.write_text(source, encoding="utf-8")
                with self.assertRaises(Diagnostic) as collision:
                    analyze_static(self.source, self.output)
                self.assertIn(message, collision.exception.message)
                if "label" in message:
                    self.assertIn("global label scope", collision.exception.message)
                    self.assertIn("rx-queue and rx_queue", collision.exception.message)
                else:
                    self.assertIn("public members of node node", collision.exception.message)
                    self.assertIn("rx-queue and rx_queue", collision.exception.message)
                    self.assertIn("first at", collision.exception.message)


if __name__ == "__main__":
    unittest.main()
