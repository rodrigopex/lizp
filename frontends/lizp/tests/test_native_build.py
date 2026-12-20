import contextlib
import io
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from frontends.lizp.cli import main
from frontends.lizp.native_build import ManifestError, build, generate_c, parse_bindings
from frontends.lizp.package import emit_package
from frontends.lizp.reader import Diagnostic, Limits


ABI = "(interface 4100)\n(entry-abi :default 0 () i32 thread 8)\n"
BASE = ABI + "(behavior demo (defentry-default () :returns i32 42))\n"


def native(ident, name, symbol, args="", result="void", kind="adapter", effects="nonblocking"):
    return (f"(native {name} ({args}) {result} {symbol} "
            f":id {ident} :effects {effects} :binding {kind})\n")


def auto_native(name, symbol, args="", result="void", kind="frame",
                effects="nonblocking"):
    return (f"(native {name} ({args}) {result} {symbol} "
            f":effects {effects} :binding {kind})\n")


class NativeBuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "demo.lizp"

    def write_source(self, text=BASE):
        self.source.write_text(text, encoding="utf-8")
        return self.source

    def tearDown(self):
        self.temp.cleanup()

    def test_embedded_hello_verifies_before_calling_native(self):
        compiler = shlex.split(os.environ.get("CC", "cc"))
        if not compiler or shutil.which(compiler[0]) is None:
            self.skipTest("C compiler not available")
        repo = Path(__file__).resolve().parents[3]
        source = self.write_source(
            ABI.replace("() i32", "() void") + "(entry-abi say-hello 17 () void thread)\n"
            + native(1, "console.hello", "hello_print")
            + "(import console)\n(behavior hello (defentry-default () (console.hello))\n"
              "  (defentry say-hello () (console.hello)))\n")
        (self.root / "console.h").write_text("void hello_print(void *user);\n", encoding="ascii")
        args = (source, "console.h", self.root)
        with self.assertRaisesRegex(ManifestError, "ungranted native"):
            build(*args, embedded_instance="bvm_behavior_hello")
        build(*args, embedded_instance="bvm_behavior_hello", grants=(1,))
        driver = self.root / "driver.c"
        driver.write_text("""
#include "bvm_behavior_hello.h"
#include "console.h"
static unsigned calls;
static enum bvm_status nested;
void hello_print(void *user)
{
    if (user == NULL) {
        ++calls;
        nested = bvm_exec_inst(&bvm_behavior_hello, BVM_CALL_THREAD);
    }
}
int main(void)
{
    if (calls != 0u) { return 1; }
#ifdef REJECT
    if (bvm_exec_inst_entry(&bvm_behavior_hello, BVM_CALL_THREAD,
                           BVM_BEHAVIOR_HELLO_ENTRY_SAY_HELLO) != BVM_ERR_ADMISSION ||
        calls != 0u) { return 2; }
#else
    if (bvm_exec_inst(&bvm_behavior_hello, BVM_CALL_OTHER) != BVM_ERR_CONTEXT ||
        calls != 0u) { return 3; }
    if (bvm_exec_inst_entry(&bvm_behavior_hello, BVM_CALL_THREAD,
                           BVM_BEHAVIOR_HELLO_ENTRY_SAY_HELLO) != BVM_OK ||
        calls != 1u || nested != BVM_ERR_BUSY) { return 4; }
    if (bvm_exec_inst_entry(&bvm_behavior_hello, BVM_CALL_THREAD, 18u) != BVM_ERR_NO_ENTRY ||
        calls != 1u) { return 5; }
    if (bvm_exec_inst(&bvm_behavior_hello, BVM_CALL_THREAD) != BVM_OK ||
        calls != 2u) { return 6; }
#endif
    return 0;
}
""", encoding="ascii")
        core = repo / "core"
        sources = [core / name for name in (
            "bvm.c", "bvm_behavior.c", "bvm_package.c", "bvm_package_flow.c", "bvm_sha256.c",
        )]
        binary = self.root / "hello-test"
        command = [*compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
                   "-I", str(core), "-I", str(self.root),
                   *(str(path) for path in sources), str(driver),
                   str(self.root / "bvm_manifest.c"), "-o", str(binary)]
        subprocess.run(command, check=True)
        subprocess.run([str(binary)], check=True)

        # A corrupt package must fail before the print binding can run.
        embedding = self.root / "package.inc"
        embedding.write_text("0x00" + embedding.read_text(encoding="ascii")[4:],
                             encoding="ascii")
        subprocess.run([*command, "-DREJECT"], check=True)
        subprocess.run([str(binary)], check=True)

        source.write_text(source.read_text().replace(":id 1 ", ""), encoding="ascii")
        build(*args, embedded_instance="bvm_behavior_hello", trusted_embedded=True)
        trusted_flags = [*compiler, "-DBVM_TRUSTED_EMBEDDED", "-std=c11", "-Wall", "-Wextra",
                         "-Werror", "-I", str(core), "-I", str(self.root)]
        manifest = str(self.root / "bvm_manifest.c")
        subprocess.run([*trusted_flags, *(str(path) for path in sources[:2]), str(driver),
                        manifest, "-o", str(binary)], check=True)
        subprocess.run([str(binary)], check=True)

        (self.root / "console.h").write_text("int hello_print(void *user);\n", encoding="ascii")
        mismatch = subprocess.run([*trusted_flags, "-fsyntax-only", manifest],
                                  capture_output=True, text=True)
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertIn("hello_print must have exact adapter prototype", mismatch.stderr)

    def test_trusted_embedding_rejects_invalid_emitted_code(self):
        def corrupt(behavior, **options):
            compiled = emit_package(behavior, **options)
            return replace(compiled, data=compiled.data[:-1] + b"\xff")

        with patch("frontends.lizp.native_build.emit_package", side_effect=corrupt):
            with self.assertRaisesRegex(ValueError, "unknown or truncated instruction"):
                build(self.write_source(), "api.h", self.root,
                      embedded_instance="bvm_behavior_demo", trusted_embedded=True)
        self.assertFalse((self.root / "bvm_manifest.c").exists())

    def test_trusted_auto_native_ids_are_stable_and_skip_explicit_ids(self):
        declaration_rows = (
            "(interface 4100)\n"
            + auto_native("sample.zeta", "sample_zeta")
            + native(2, "sample.fixed", "sample_fixed")
            + auto_native("sample.alpha", "sample_alpha")
            + auto_native("sample.unused", "sample_unused")
        )
        behavior = ("(import sample)\n"
                    "(behavior demo (sample.zeta) (sample.fixed) (sample.alpha))\n")
        outputs = []
        for index, rows in enumerate((declaration_rows,
                                      "".join(reversed(declaration_rows.splitlines(keepends=True))))):
            source = self.write_source(rows + behavior)
            out = self.root / f"trusted-auto-{index}"
            build(source, "api.h", out, embedded_instance="bvm_behavior_demo",
                  trusted_embedded=True)
            outputs.append({path.name: path.read_bytes() for path in out.iterdir()})
        self.assertEqual(outputs[0], outputs[1])
        manifest = outputs[0]["bvm_manifest.c"].decode("ascii")
        self.assertIn(".native_count = 3u", manifest)
        # Automatic IDs use qualified-name order and reserve explicit ID 2.
        # Thus alpha/unused/fixed/zeta receive 1/3/2/4; the unused declaration
        # gets a stable ID but is omitted from linked descriptors.
        self.assertLess(manifest.index("sample_alpha"), manifest.index("sample_fixed"))
        self.assertLess(manifest.index("sample_fixed"), manifest.index("sample_zeta"))
        self.assertNotIn("sample_unused", manifest)
        explicit = (declaration_rows.replace("sample_alpha :effects", "sample_alpha :id 1 :effects")
                    .replace("sample_unused :effects", "sample_unused :id 3 :effects")
                    .replace("sample_zeta :effects", "sample_zeta :id 4 :effects"))
        out = self.root / "trusted-explicit"
        build(self.write_source(explicit + behavior), "api.h", out,
              embedded_instance="bvm_behavior_demo", trusted_embedded=True, grants=(1, 2, 4))
        self.assertEqual(outputs[0], {path.name: path.read_bytes() for path in out.iterdir()})

    def test_auto_native_ids_are_limited_to_trusted_embedded_without_grants(self):
        source = self.root / "auto.lizp"
        source.write_text(
            "(interface 4100)\n(entry-abi :default 0 () void thread)\n"
            + auto_native("sample.used", "sample_used")
            + "(import sample)\n(behavior demo (sample.used))\n", encoding="utf-8")
        with self.assertRaisesRegex(Diagnostic, ":id id"):
            build(source, "api.h", self.root / "standalone")
        with self.assertRaisesRegex(Diagnostic, ":id id"):
            build(source, "api.h", self.root / "verified",
                  embedded_instance="bvm_behavior_demo")
        explicit_source = self.root / "explicit.lizp"
        explicit_source.write_text(
            "(interface 4100)\n"
            + native(1, "sample.used", "sample_used")
            + "(import sample)\n(behavior demo (sample.used))\n", encoding="utf-8")
        with self.assertRaisesRegex((Diagnostic, ManifestError), "embedded-instance"):
            build(explicit_source, "api.h", self.root / "trusted-no-instance",
                  trusted_embedded=True)
        with self.assertRaisesRegex(Diagnostic, ":id id"):
            build(source, "api.h", self.root / "trusted-with-grant",
                  embedded_instance="bvm_behavior_demo", trusted_embedded=True,
                  grants=(1,))

    def test_trusted_explicit_grants_must_cover_every_import(self):
        source = self.write_source(
            "(interface 4100)\n" + native(1, "sample.first", "sample_first")
            + native(2, "sample.second", "sample_second")
            + "(import sample)\n(behavior demo (sample.first) (sample.second))\n")
        with self.assertRaisesRegex(ManifestError, "imports an ungranted native"):
            build(source, "api.h", self.root / "partial-grants",
                  embedded_instance="bvm_behavior_demo", trusted_embedded=True, grants=(1,))
        self.assertFalse((self.root / "partial-grants").exists())

    def test_trusted_declarations_still_require_effects_and_binding(self):
        for incomplete in (
                "(native sample.used () void sample_used :binding frame)\n",
                "(native sample.used () void sample_used :effects nonblocking)\n"):
            source = self.write_source(
                "(interface 4100)\n" + incomplete
                + "(import sample)\n(behavior demo (sample.used))\n")
            with self.subTest(declaration=incomplete), self.assertRaisesRegex(
                    (Diagnostic, ManifestError), "effects|binding"):
                build(source, "api.h", self.root / "incomplete",
                      embedded_instance="bvm_behavior_demo", trusted_embedded=True)

    def test_defnative_matches_positional_native_artifacts(self):
        body = "(import sample)\n(behavior demo (sample.value))\n"
        positional = native(1, "sample.value", "sample_value", result="i32")
        keyword = ("(defnative sample.value :binding adapter :returns i32 "
                   ":c-function sample_value :effects nonblocking :args ()")
        for trusted in (False, True):
            outputs = []
            for index, declaration in enumerate((
                    positional,
                    keyword + " :id 1 :kind native.function)\n",
                    keyword + (")\n" if trusted else " :id 1)\n"))):
                with self.subTest(trusted=trusted, declaration=declaration):
                    out = self.root / f"defnative-{trusted}-{index}"
                    build(self.write_source(ABI + declaration + body), "api.h", out,
                          embedded_instance="bvm_behavior_demo", trusted_embedded=trusted,
                          grants=() if trusted else (1,))
                    outputs.append({p.name: p.read_bytes() for p in out.iterdir()})
            self.assertEqual(outputs[0], outputs[1])
            self.assertEqual(outputs[0], outputs[2])

    def test_defnative_rejects_unsupported_kinds_and_invalid_fields(self):
        valid = (":args () :returns void :c-function sample_run "
                 ":effects nonblocking :binding frame")
        for fields, message in (
                (":kind native.variable :type i32 :c-variable count", "only :kind native.function"),
                (":kind native.constant", "only :kind native.function"),
                (valid + " :args ()", "duplicate native option: :args"),
                (valid + " :other nil", "unknown.*:other"),
                (valid + " :id", "keyword value"),
                (valid.replace(":c-function sample_run ", ""), "requires :c-function"),
                (valid.replace(":returns void", ":returns (i32 i32)"), "type")):
            with self.subTest(fields=fields), self.assertRaisesRegex(Diagnostic, message):
                parse_bindings(BASE + f"(defnative sample.run {fields})\n", "demo.lizp",
                               infer_native_ids=True)
        with self.assertRaisesRegex(Diagnostic, "requires :id"):
            parse_bindings(BASE + f"(defnative sample.run {valid})\n", "demo.lizp")
        with self.assertRaisesRegex(Diagnostic, "duplicate native name"):
            parse_bindings(BASE + f"(defnative sample.run {valid} :id 2)\n"
                           + native(1, "sample.run", "sample_run", kind="frame"), "demo.lizp")

    def test_embedded_entry_names_must_have_distinct_selectors(self):
        source = self.write_source(ABI + """
(entry-abi add-two 17 () i32 thread)
(entry-abi add_two 18 () i32 thread)
(behavior demo
  (defentry-default () 42)
  (defentry add-two () 2)
  (defentry add_two () 3))
""")
        with self.assertRaisesRegex(ManifestError, "entry names collide as C selector"):
            build(source, "api.h", self.root, embedded_instance="bvm_behavior_demo")

    def test_declarations_require_exact_scalar_contract(self):
        manifest, body = parse_bindings(BASE, "demo.lizp")
        self.assertEqual(manifest.interface_id, 4100)
        self.assertEqual(body.index("(behavior"), BASE.index("(behavior"))
        for declaration, message in (
            ("(interface 1)", "one .*interface"),
            ("(entry-abi duplicate 0 () i32 thread 8)", "only :default"),
            ("(entry-abi :default 0 () i32 thread 8)", "duplicate entry"),
            ("(entry-abi other 1 () i32 unknown 8)", "entry profile"),
            ("(entry-abi other 1 (void) i32 thread 8)", "expected a native type"),
            (native(4, "sample.value", "sample_value", effects="unknown"), "native effects"),
            (native(4, "sample.value", "sample_value") + native(4, "sample.other", "sample_other"),
             "duplicate native ID"),
            (native(4, "sample.value", "sample_value").replace(":binding", ":id"),
             "duplicate native option"),
        ):
            with self.subTest(declaration=declaration), self.assertRaisesRegex(
                    (Diagnostic, ManifestError), message):
                parse_bindings(BASE + "\n" + declaration, "demo.lizp")
        for token in ("-1", "nil", "4294967296", "0"):
            with self.subTest(token=token), self.assertRaisesRegex(Diagnostic, "interface ID"):
                parse_bindings(BASE.replace("4100", token), "demo.lizp")

    def test_source_input_is_bounded_and_manifest_cli_option_is_gone(self):
        self.source.write_bytes(b" " * (Limits().source_bytes + 1))
        with self.assertRaisesRegex(ManifestError, "source size limit"):
            build(self.source, "api.h", self.root / "out")
        for raw in (b"\xef\xbb\xbf", b"\xff"):
            self.source.write_bytes(raw + BASE.encode("ascii"))
            with self.subTest(raw=raw), self.assertRaises((ManifestError, Diagnostic)):
                build(self.source, "api.h", self.root / "out")
        with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            main([str(self.source), "--emit", "package", "--out-dir", str(self.root / "out"),
                  "--manifest", "old.json"])
        self.assertIn("unrecognized arguments: --manifest", error.getvalue())

    def test_name_length_and_namespace_segment_limits_are_inclusive(self):
        def with_native(name):
            return parse_bindings(BASE + native(1, name, "sample_frame", kind="frame"),
                                  "demo.lizp")[0]

        self.assertEqual(len(with_native("app." + "a" * 252).natives[0].native.name), 256)
        with self.assertRaisesRegex(Diagnostic, "token"):
            with_native("app." + "a" * 253)
        self.assertTrue(with_native(".".join(["a"] * 16 + ["member"])).natives)
        with self.assertRaisesRegex(ManifestError, "namespace segment"):
            with_native(".".join(["a"] * 17 + ["member"]))

    def test_build_publishes_deterministic_package_and_firmware_descriptors(self):
        source = self.write_source()
        output = self.root / "out"
        build(source, "trusted_api.h", output)
        first = {path.name: path.read_bytes() for path in output.iterdir()}
        build(source, "trusted_api.h", output)
        self.assertEqual(first, {path.name: path.read_bytes() for path in output.iterdir()})
        self.assertEqual(set(first), {
            "package.bvmp", "package.inc", "resources.json", "bvm_manifest.h",
            "bvm_manifest.c",
        })
        self.assertEqual(first["package.inc"].decode("ascii"),
                         ", ".join(f"0x{byte:02x}" for byte in first["package.bvmp"]))
        self.assertIn(b"BVM_MANIFEST_INTERFACE_ID", first["bvm_manifest.h"])
        self.assertIn(b"bvm_manifest_entries", first["bvm_manifest.h"])
        self.assertIn(b"bvm_manifest_bind_natives", first["bvm_manifest.c"])

    def test_source_signatures_and_fuel_ceiling_are_authoritative(self):
        source = self.write_source(BASE.replace("thread 8", "thread 1"))
        with self.assertRaisesRegex(ManifestError, "fuel .* exceeds ceiling"):
            build(source, "api.h", self.root / "out")

        self.write_source(BASE.replace("() i32 thread", "() u32 thread"))
        with self.assertRaisesRegex(ManifestError, "signature differs"):
            build(source, "api.h", self.root / "out")

    def test_omitted_fuel_ceiling_uses_exact_computed_fuel(self):
        source = self.write_source(BASE.replace("thread 8", "thread"))
        automatic = self.root / "automatic"
        build(source, "api.h", automatic)
        self.assertIn("{0u, 0u, 2u,", (automatic / "bvm_manifest.c").read_text())

        self.write_source(BASE)
        explicit = self.root / "explicit"
        build(source, "api.h", explicit)
        self.assertIn("{0u, 0u, 8u,", (explicit / "bvm_manifest.c").read_text())
        self.assertEqual((automatic / "package.bvmp").read_bytes(),
                         (explicit / "package.bvmp").read_bytes())

    def test_embedded_default_inference_matches_explicit_wire_contract(self):
        inferred = "(interface 4100)\n(behavior demo 42)\n"
        explicit = inferred.replace(
            "(interface 4100)\n",
            "(interface 4100)\n(entry-abi :default 0 () i32 thread)\n")
        for trusted in (False, True):
            with self.subTest(trusted=trusted):
                outputs = []
                for index, source_text in enumerate((inferred, explicit)):
                    out = self.root / f"inferred-{trusted}-{index}"
                    build(self.write_source(source_text), "api.h", out,
                          embedded_instance="bvm_behavior_demo",
                          trusted_embedded=trusted)
                    outputs.append({path.name: path.read_bytes() for path in out.iterdir()})
                self.assertEqual(*outputs)
                entry, = json.loads(outputs[0]["resources.json"])["entries"]
                self.assertEqual((entry["id"], entry["fuel"]), (0, 2))

    def test_entry_inference_is_embedded_default_only(self):
        no_abi = "(interface 4100)\n(behavior demo (defentry-default () 42))\n"
        with self.assertRaisesRegex(Diagnostic, "entry-abi"):
            build(self.write_source(no_abi), "api.h", self.root / "standalone")
        named = ("(interface 4100)\n(behavior demo "
                 "(defentry-default () 42) (defentry named () 43))\n")
        with self.assertRaisesRegex(ManifestError, r"missing \[named\]"):
            build(self.write_source(named), "api.h", self.root / "named",
                  embedded_instance="bvm_behavior_demo")
        mixed = ("(interface 4100)\n(entry-abi named 1 () i32 thread)\n"
                 "(behavior demo (defentry-default () 42) (defentry named () 43))\n")
        with self.assertRaisesRegex(ManifestError, r"missing \[<default>\]"):
            build(self.write_source(mixed), "api.h", self.root / "mixed",
                  embedded_instance="bvm_behavior_demo")

    def test_explicit_defentry_default_needs_no_entry_abi_when_embedded(self):
        source = self.write_source(
            "(interface 4100)\n(behavior demo (defentry-default () 42))\n")
        build(source, "api.h", self.root / "explicit-default",
              embedded_instance="bvm_behavior_demo")
        manifest = (self.root / "explicit-default" / "bvm_manifest.c").read_text()
        self.assertIn("{0u, 0u, 2u,", manifest)

    def test_native_descriptors_sort_by_id_and_generate_checked_scalar_adapter(self):
        manifest, _ = parse_bindings(
            BASE + native(19, "sample.probe", "sample_probe", "bool i32 u32", "bool",
                          effects="inline-safe")
            + native(5, "sample.reset", "sample_reset_frame", kind="frame"), "demo.lizp")
        header, source = generate_c(manifest, "trusted_api.h")
        self.assertLess(source.index("sample_reset_frame"), source.index("sample_probe"))
        self.assertIn("bvm_manifest_cells_19[0u] > 1u", source)
        self.assertIn("bvm_cell_as_i32(bvm_manifest_cells_19[1u])", source)
        self.assertIn("bvm_manifest_result_19 ? 1u : 0u", source)
        self.assertIn("_Generic(&sample_probe", source)
        self.assertIn("_Generic(&sample_reset_frame", source)
        self.assertIn("users == NULL ? NULL", source)
        self.assertIn("BVM_MANIFEST_NATIVE_COUNT 2u", header)
        self.assertIn("int (*)(struct bvm_native_stack *, void *)", source)
        self.assertIn("(sample_probe)(bvm_manifest_user", source)
        self.assertIn("if (!bvm_native_pop", source)
        self.assertIn(")) { return -1; }", source)
        for local in ("bvm_manifest_stack", "bvm_manifest_user",
                      "bvm_manifest_out", "bvm_manifest_count",
                      "bvm_manifest_users", "bvm_manifest_ordinal"):
            self.assertIn(local, header + source)

    def test_c_symbols_allow_only_compatible_reuse_and_reject_reserved_names(self):
        def manifest_for(rows):
            return parse_bindings(BASE + "".join(rows), "demo.lizp")[0]

        def row(ident, name, symbol, args=(), results=(), kind="adapter"):
            return native(ident, name, symbol, " ".join(args),
                          results[0] if results else "void", kind)

        same = manifest_for((
            row(1, "sample.first", "sample_shared", ("type.i32",), ("type.i32",)),
            row(2, "sample.second", "sample_shared", ("type.i32",), ("type.i32",)),
            row(3, "sample.frame-first", "sample_frame", ("type.i32",), (), "frame"),
            row(4, "sample.frame-second", "sample_frame", ("type.u32",), (), "frame"),
        ))
        self.assertEqual(len(same.natives), 4)
        for reserved in (
                "malloc", "memcpy", "isalpha", "sinf", "sqrtl", "asctime",
                "quick_exit", "mtx_lock", "thrd_create", "fwide", "fgetwc",
                "wprintf", "putwchar", "vwprintf", "vwscanf", "ungetwc",
                "sin", "sqrt", "pow", "cabs", "wmemcpy",
                "cexp2", "cerff",
                "atomic_custom", "memory_buffer", "cnd_custom", "mtx_custom",
                "thrd_custom", "tss_custom",
                "uint24_t", "int_future_t", "fpclassify", "signbit",
                "if", "bvm_manifest_internal"):
            with self.subTest(reserved=reserved), self.assertRaisesRegex(
                    ManifestError, "non-reserved external"):
                manifest_for((row(1, "sample.first", reserved),))
        for allowed in (
                "sample_sinf", "sample_sqrtl", "sample_asctime", "sample_quick_exit",
                "sample_mtx_lock", "sample_thrd_create", "sample_fwide",
                "sample_fgetwc", "sample_wprintf", "sample_putwchar",
                "sample_sin", "sample_sqrt", "sample_pow", "sample_cabs",
                "sample_cexp2", "sample_cerff", "sample_vwprintf",
                "sample_vwscanf", "sample_ungetwc", "wmem_custom",
                "wmemwidget", "wmem_extension", "atomicity", "custom_memorybuffer", "cnd",
                "signbitf", "signbitl", "fpclassifyf", "fpclassifyl", "uint24_read",
                "mtx", "thrd", "tss", "my_cnd_feature"):
            with self.subTest(allowed=allowed):
                self.assertEqual(
                    len(manifest_for((row(1, "sample.first", allowed),)).natives), 1)
        with self.assertRaisesRegex(ManifestError, "incompatible C prototype"):
            manifest_for((
                row(1, "sample.first", "sample_shared", ("type.i32",), ("type.i32",)),
                row(2, "sample.second", "sample_shared", ("type.u32",), ("type.i32",)),
            ))
        with self.assertRaisesRegex(ManifestError, "incompatible C prototype"):
            manifest_for((
                row(1, "sample.first", "sample_shared", kind="adapter"),
                row(2, "sample.second", "sample_shared", kind="frame"),
            ))

    def test_declaration_include_path_is_portable_and_relative(self):
        source = self.write_source()
        for invalid in ("/tmp/api.h", "../api.h", "dir/../api.h", "dir//api.h",
                        "dir\\api.h", '"api.h"', "C:/api.h"):
            with self.subTest(path=invalid), self.assertRaisesRegex(
                    ManifestError, "portable relative"):
                build(source, invalid, self.root / "out")

    def test_outputs_ignore_input_roots_declaration_order_and_source_aliases(self):
        declarations = ABI.splitlines(keepends=True) + [
            "(entry-abi active 2 () i32 thread 8)\n",
            native(7, "sample.value", "sample_value", result="i32"),
            native(9, "sample.other", "sample_other", result="i32"),
        ]
        sources = (
            "(import sample as s)\n(behavior demo "
            "(defentry-default () :returns i32 (s.value)) "
            "(defentry active () :returns i32 (s.value)))",
            "(import sample)\n(behavior demo "
            "(defentry-default () :returns i32 (sample.value)) "
            "(defentry active () :returns i32 (sample.value)))",
        )
        outputs = []
        for index, (declaration_order, source_text) in enumerate(
                ((declarations, sources[0]), (reversed(declarations), sources[1]))):
            root = self.root / f"input-{index}"
            root.mkdir()
            source = root / "source.lizp"
            source.write_text("".join(declaration_order) + source_text, encoding="utf-8")
            out = root / "out"
            build(source, "sampling.h", out)
            outputs.append({path.name: path.read_bytes() for path in out.iterdir()})
        self.assertEqual(outputs[0], outputs[1])

    def test_cli_reports_source_warnings_but_keeps_artifacts_deterministic(self):
        source = self.root / "lossy.lizp"
        source.write_text(BASE.replace("42", "(i32 4294967295)"), encoding="utf-8")
        output = self.root / "out"
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertEqual(main([
                str(source), "--emit", "package",
                "--declarations", "api.h", "--out-dir", str(output),
            ]), 0)
        warning = stderr.getvalue()
        self.assertIn("warning:", warning)
        self.assertIn("lossy.lizp:3:", warning)
        artifacts = {path.name: path.read_bytes() for path in output.iterdir()}
        self.assertIn((0xFFFFFFFF).to_bytes(4, "little"), artifacts["package.bvmp"])
        self.assertNotIn(str(self.root).encode(), b"".join(artifacts.values()))
        lossy_root = self.root / "other-root"
        lossy_root.mkdir()
        (lossy_root / "lossy.lizp").write_text(source.read_text(encoding="utf-8"),
                                               encoding="utf-8")
        other_output = lossy_root / "out"
        other_stderr = io.StringIO()
        with contextlib.redirect_stderr(other_stderr):
            self.assertEqual(main([
                str(lossy_root / "lossy.lizp"), "--emit", "package",
                "--declarations", "api.h", "--out-dir", str(other_output),
            ]), 0)
        self.assertIn(str(lossy_root).encode(), other_stderr.getvalue().encode())
        self.assertEqual(artifacts, {
            path.name: path.read_bytes() for path in other_output.iterdir()
        })
        source.write_text(BASE.replace("42", "(i32 42)"), encoding="utf-8")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertEqual(main([
                str(source), "--emit", "package",
                "--declarations", "api.h", "--out-dir", str(output),
            ]), 0)
        self.assertEqual(stderr.getvalue(), "")
        self.assertNotEqual(artifacts["package.bvmp"],
                            {path.name: path.read_bytes() for path in output.iterdir()}
                            ["package.bvmp"])

    def test_generated_c_compiler_probe_checks_prototypes_macros_and_linkage(self):
        compiler = shlex.split(os.environ.get("CC", "cc"))
        executable = shutil.which(compiler[0]) if compiler else None
        if executable is None:
            self.skipTest("a C compiler is not available")
        compiler[0] = executable

        from frontends.lizp.ir import Effects, Native, Profile, Scalar
        from frontends.lizp.native_build import (
            EntryDescriptor, Manifest, NativeDescriptor, generate_c,
        )

        manifest = Manifest(
            31, "demo",
            (EntryDescriptor(0, None, (), (Scalar.I32,), Profile.THREAD, 8),),
            (NativeDescriptor(
                Native("sample.probe", 9, (), Scalar.I32, Effects.NONBLOCKING),
                "adapter", "sample_probe"),),
        )

        def write_case(directory, declaration, implementation=""):
            directory.mkdir()
            header, generated = generate_c(manifest, "trusted.h")
            (directory / "bvm_manifest.h").write_text(header, encoding="utf-8")
            (directory / "bvm_manifest.c").write_text(generated, encoding="utf-8")
            (directory / "trusted.h").write_text(declaration, encoding="utf-8")
            if implementation:
                (directory / "impl.c").write_text(implementation, encoding="utf-8")
            return directory

        core_include = Path(__file__).resolve().parents[3] / "core"
        flags = [
            "-std=c11", "-Wall", "-Wextra", "-Werror",
            "-Werror=strict-prototypes", "-Werror=old-style-definition",
            "-Werror=deprecated-non-prototype",
            "-I" + str(core_include),
        ]

        bad_headers = {
            "missing": '#include "bvm.h"\n',
            "arity": '#include "bvm.h"\nint32_t sample_probe(void *, int32_t);\n',
            "signedness": '#include "bvm.h"\nuint32_t sample_probe(void *, uint32_t);\n',
            "result": '#include "bvm.h"\nbool sample_probe(void *);\n',
            "varargs": '#include "bvm.h"\nint32_t sample_probe(void *, ...);\n',
        }
        for case, declaration in bad_headers.items():
            path = write_case(self.root / f"bad-{case}", declaration)
            result = subprocess.run(
                [*compiler, *flags, "-c", str(path / "bvm_manifest.c"),
                 "-o", str(path / "generated.o")],
                capture_output=True, text=True, cwd=path)
            with self.subTest(case=case):
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

        knr = write_case(
            self.root / "bad-knr",
            '#include "bvm.h"\nint32_t sample_probe(void *);\n',
            "int32_t sample_probe(user)\nvoid *user;\n"
            "{ (void)user; return 1; }\n",
        )
        knr_result = subprocess.run(
            [*compiler, *flags, "-c", str(knr / "bvm_manifest.c"),
             str(knr / "impl.c")],
            capture_output=True, text=True, cwd=knr)
        self.assertNotEqual(knr_result.returncode, 0,
                            knr_result.stdout + knr_result.stderr)

        macro_header = """#include <stdint.h>
#include "bvm.h"
int32_t sample_probe(void *);
int32_t macro_probe(void *);
#define sample_probe(...) macro_probe(__VA_ARGS__)
#define stack 1
#define user 2
#define cells 3
#define result 4
#define cell 5
#define out 6
#define count 7
#define ordinal 8
#define users 9
#define i 10
#define arg_0 11
"""
        harness = """#include <stdbool.h>
#include <stdint.h>
#include "bvm.h"
#include "bvm_manifest.h"
int32_t macro_probe(void *user) { (void)user; return 999; }
uint32_t pushed;
bool bvm_native_pop(struct bvm_native_stack *stack, uint32_t *cell)
{ (void)stack; (void)cell; return false; }
bool bvm_native_push(struct bvm_native_stack *stack, uint32_t cell)
{ (void)stack; pushed = cell; return true; }
int main(void)
{
    struct bvm_native_authority row;
    if (!bvm_manifest_bind_natives(&row, 1u, NULL)) return 1;
    if (row.call(NULL, NULL) != 1) return 2;
    return pushed == 123u ? 0 : 3;
}
"""
        successful = write_case(
            self.root / "macro-positive", macro_header,
            "#include <stdint.h>\n"
            "int32_t sample_probe(void *user) { (void)user; return 123; }\n" + harness,
        )
        link = subprocess.run(
            [*compiler, *flags, str(successful / "bvm_manifest.c"),
             str(successful / "impl.c"), "-o", str(successful / "probe")],
            capture_output=True, text=True, cwd=successful)
        self.assertEqual(link.returncode, 0, link.stdout + link.stderr)
        run = subprocess.run([str(successful / "probe")], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

        missing_impl = write_case(
            self.root / "missing-implementation", macro_header, harness,
        )
        missing_link = subprocess.run(
            [*compiler, *flags, str(missing_impl / "bvm_manifest.c"),
             str(missing_impl / "impl.c"), "-o", str(missing_impl / "probe")],
            capture_output=True, text=True, cwd=missing_impl)
        self.assertNotEqual(missing_link.returncode, 0,
                            missing_link.stdout + missing_link.stderr)


if __name__ == "__main__":
    unittest.main()
