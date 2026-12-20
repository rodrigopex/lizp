"""Check sleep package and preload parity in the supplied build directory."""
import argparse
from pathlib import Path
import re
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    sample = root / "samples/zephyr/msleep"
    args.output.mkdir(parents=True, exist_ok=True)

    def cli(source, *options, trait=sample / "sleepy.lizp"):
        result = subprocess.run(
            [sys.executable, "-B", str(root / "tools/lizpc"), str(sample / source),
             "--trait", str(trait), *map(str, options)],
            cwd=root, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr)
        return result

    def parity(name, trait=sample / "sleepy.lizp"):
        """Compile the actual CLI standalone and preloaded; return the C text."""
        out = args.output / name
        standalone = cli("policy.lizp", "--emit", "package",
                         "--out-dir", out / "package", trait=trait)
        preload = cli("machine.lizp", "--emit", "vm", "--declarations", "app.h",
                      "--behavior-source", sample / "policy.lizp",
                      "--out-dir", out, trait=trait)
        assert standalone.stderr == preload.stderr, (standalone.stderr, preload.stderr)
        assert standalone.stderr.count("W_ZEPHYR_MSLEEP") == 1, standalone.stderr
        text = (out / "bvm_machine_sleeper.c").read_text()
        embedded = re.search(r"sleeper_package\[\] = \{([^}]+)\}", text).group(1)
        data = bytes(int(byte, 16) for byte in embedded.split(","))
        assert data == (out / "package/package.bvmp").read_bytes()
        assert data[4] == 2
        return text

    text = parity("generated")
    (args.output / "package").mkdir(exist_ok=True)
    (args.output / "package/package.bvmp").write_bytes(
        (args.output / "generated/package/package.bvmp").read_bytes())
    # A second configured limit: L=INT32_MAX, B=UINT32_MAX (N=1 call).
    trait_text = (sample / "sleepy.lizp").read_text()
    assert trait_text.count(":max-call-ms 1000 ") == 1
    assert trait_text.count(":max-invocation-ms 3000)") == 1
    wide_trait = args.output / "wide.lizp"
    wide_trait.write_text(trait_text.replace(
        ":max-call-ms 1000 ", ":max-call-ms 2147483647 ").replace(
        ":max-invocation-ms 3000)", ":max-invocation-ms 4294967295)"))
    parity("wide", trait=wide_trait.resolve())
    # Empty opt-in generation must provision authority before any package load.
    machine_text = (sample / "machine.lizp").read_text().replace(":preload step", """
      :stack-cells 8 :data-cells 8 :binding-slots 8 :scratch-bytes 4096
      :package-bytes 4096 :fuel 100""")
    empty_source = args.output / "empty.lizp"
    empty_source.write_text(machine_text)
    cli(empty_source.resolve(), "--emit", "vm", "--declarations", "app.h",
        "--out-dir", args.output / "empty")
    # Corrupt only the first embedded byte: initial admission then fails and
    # leaves an initialized empty machine that must still hold the policy.
    corrupted, count = re.subn(
        r"(sleeper_package\[\] = \{)0x([0-9a-fA-F]{2})",
        lambda match: f"{match.group(1)}0x{int(match.group(2), 16) ^ 0xFF:02x}",
        text, count=1)
    assert count == 1
    admission = args.output / "admission"
    admission.mkdir(exist_ok=True)
    (admission / "bvm_machine_sleeper.c").write_text(corrupted)
    (admission / "bvm_machine_sleeper.h").write_text(
        (args.output / "generated/bvm_machine_sleeper.h").read_text())
    # Test-only copy of the sample whose qualify returns true, so its initial
    # admission-failure path is reachable on the host. Never a target build.
    sample_main = (sample / "main.c").read_text()
    assert sample_main.count("return false;") == 1
    (admission / "qualified_main.c").write_text(
        sample_main.replace("return false;", "return true;"))
    print("actual CLI standalone/preload bytes and diagnostics match")


if __name__ == "__main__":
    main()
