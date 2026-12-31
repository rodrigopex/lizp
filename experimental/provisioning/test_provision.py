"""Host configuration errors, C diagnostics and optional Zephyr boot checks."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from provision import HERE, ROOT, generate, options
from frontends.lizp.reader import read


class Options(unittest.TestCase):
    def parse(self, flags, **kwargs):
        text = f"(vm demo :implements counter {flags})"
        node, = read(text)
        return options(text, node, **kwargs)

    def test_defaults_and_range(self):
        self.assertEqual(self.parse("")[3:], (False, "CONFIG_LIZP_INIT_PRIORITY"))
        self.assertEqual(self.parse(":deferred-init t")[3], True)
        for n in (0, 999):
            self.assertEqual(self.parse(f":deferred-init nil :init-priority {n}")[4], n)

    def test_invalid_or_conflicting_lifecycle(self):
        for flags in (":deferred-init 1", ":init-priority t", ":init-priority -1",
                      ":init-priority 1000", ":init-priority 1 :init-priority 1",
                      ":deferred-init t :init-priority 10"):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                self.parse(flags)
        with self.assertRaisesRegex(ValueError, "platform"):
            self.parse(":init-priority 10", auto_init=False)


class Diagnostics(unittest.TestCase):
    def test_c_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            generate(out)
            cmd = [os.environ.get("CC", "cc"), "-std=c11", "-Werror", "-Wpedantic",
                   "-I", out, "-I", HERE, "-I", ROOT / "core",
                   "-I", ROOT / "libraries/std", "-I", HERE.parent / "native_discovery"]

            def compile_call(call):
                text = '#include "lizp.h"\nvoid check(void) { uint32_t n = 0; ' + call + '; }\n'
                return subprocess.run([*cmd, "-x", "c", "-fsyntax-only", "-"], input=text,
                                      capture_output=True, text=True)

            valid = compile_call("LZ_VM_RUN(primary, 1, &n)")
            self.assertEqual(valid.returncode, 0, valid.stderr)
            for call, diagnostic in (("LZ_VM_RUN(probe, &n, &n)", "incompatible"),
                                     ("LZ_VM_RUN(primary, 1, &n, &n)", "too many"),
                                     ("LZ_VM_GET(absent)", "lz_instance_absent"),
                                     ("LZ_BEHAVIOR_GET(absent)", "lz_behavior_absent")):
                with self.subTest(call=call):
                    bad = compile_call(call)
                    self.assertNotEqual(bad.returncode, 0)
                    self.assertIn(diagnostic, bad.stderr)
            # Link the whole app with an accidental second instantiation TU.
            core = [ROOT / "core" / f"{n}.c" for n in
                    ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
            app = [*cmd, HERE / "instances.c", HERE / "peer.c", HERE / "main.c",
                   *core, "-o", out / "trial"]
            subprocess.run(app, check=True, capture_output=True)
            dup = subprocess.run([*app, HERE / "instances.c"], capture_output=True, text=True)
            self.assertNotEqual(dup.returncode, 0)
            self.assertRegex(dup.stderr, "duplicate symbol|multiple definition")


@unittest.skipUnless("ZEPHYR_SDK_INSTALL_DIR" in os.environ, "set SDK path after building both images")
class Zephyr(unittest.TestCase):
    def test_boot(self):
        sys.path.insert(0, str(HERE.parent / "native_discovery/zephyr_app"))
        from test_app import SDK, boot
        qemu = SDK(os.environ["ZEPHYR_SDK_INSTALL_DIR"]).tool("hosttools/usr/bin/qemu-system-arm")
        for directory, failure in (("provision-zephyr", False), ("provision-bad", True)):
            with self.subTest(directory=directory):
                output = boot(qemu, ROOT / "build" / directory / "zephyr/zephyr.elf")
                print(output, end="")
                lines = [line.split() for line in output.splitlines() if line.startswith("init ")]
                self.assertEqual([row[1:3] for row in lines],
                                 [["empty", "60"], ["probe", "70"], ["primary", "80"], ["fixed", "90"]])
                self.assertEqual([row[3] != "0" for row in lines], [False, failure, False, False])
                self.assertIn("PASS: provisioning calls=8\n", output)
                self.assertNotIn("FAIL:", output)


if __name__ == "__main__":
    unittest.main()
