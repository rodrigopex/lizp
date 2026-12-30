"""Compile replacements after linking and run both on the same host machine."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


_SAMPLE = Path(__file__).resolve().parent
_ROOT = _SAMPLE.parents[2]
_CONTRACT = "machine-contract.lizp"
_ARTIFACTS = ("package.bvmp", "package.inc", "resources.json")

# This audit checks accidental dependencies, not adversarial Python code.
# Run the ordinary lizpc entry point and confine its file reads to the copied
# compiler, the consumer's inputs/output directory, and the stdlib.
_AUDITED_CLI = """
import os, runpy, sys, sysconfig
from pathlib import Path

sys.argv.pop(0)
stdlib = Path(sysconfig.get_path("stdlib")).resolve()
allowed = (Path.cwd(), Path(sys.argv[0]).resolve().parents[1], stdlib)

def audit(event, args):
    if event in ("open", "os.listdir", "os.scandir") and isinstance(args[0], (str, bytes)):
        path = Path(os.fsdecode(args[0])).resolve()
        if not any(path.is_relative_to(root) for root in allowed):
            raise RuntimeError(f"unexpected isolated compiler file access: {path}")
    if event in ("subprocess.Popen", "os.system") or event.startswith("socket."):
        raise RuntimeError(f"unexpected isolated compiler operation: {event}")

sys.addaudithook(audit)
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def _copy_compiler(dst):
    for rel in ("tools/lizpc", "tools/bvm_asm.py", "tools/bvm_package.py",
                "spec/isa-v0.json"):
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_ROOT / rel, dst / rel)
    frontend = dst / "frontends/lizp"
    frontend.mkdir(parents=True)
    for path in (_ROOT / "frontends/lizp").glob("*.py"):
        shutil.copyfile(path, frontend / path.name)


def compile_isolated(compiler, consumer, source, contract, output):
    # Windows may need SystemRoot to start the interpreter.
    env = {key: os.environ[key] for key in ("SystemRoot",) if key in os.environ}
    subprocess.run([sys.executable, "-I", "-S", "-B", "-c", _AUDITED_CLI,
                    str(compiler / "tools/lizpc"), source, "--emit", "package",
                    "--machine-contract", contract, "--out-dir", output],
                   cwd=consumer, env=env, check=True)
    return consumer / output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, help="already linked bvm_machine_contract_sample")
    parser.add_argument("contract", type=Path, help="export from the linked machine's build")
    parser.add_argument("output", type=Path, help="parent directory for retained artifacts")
    args = parser.parse_args()
    binary = args.binary.resolve()
    if not binary.is_file():
        parser.error("link the host sample binary before compiling replacements")
    args.output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=args.output.resolve()))
    print(f"Machine contract sample artifacts: {run}", flush=True)
    compiler = run / "compiler"
    _copy_compiler(compiler)
    consumer = run / "consumer"
    consumer.mkdir()
    shutil.copyfile(args.contract, consumer / _CONTRACT)
    shutil.copyfile(_SAMPLE / "replacement.lizp", consumer / "replacement.lizp")

    replacement = compile_isolated(compiler, consumer, "replacement.lizp", _CONTRACT, "replacement")
    reference = run / "trait-reference"
    subprocess.run([sys.executable, "-B", str(_ROOT / "tools/lizpc"),
                    str(_SAMPLE / "replacement.lizp"), "--emit", "package",
                    "--trait", str(_SAMPLE / "trait.lizp"), "--out-dir", str(reference)],
                   check=True)
    for artifact in _ARTIFACTS:
        if (replacement / artifact).read_bytes() != (reference / artifact).read_bytes():
            raise RuntimeError(f"machine contract and trait outputs differ: {artifact}")

    # Simulate stale or incorrect public grants. The ordinary emitter builds a
    # well-formed v1 package with identical resources, but firmware never grants ID 18.
    contract = (consumer / _CONTRACT).read_bytes()
    before = b"(native sensor.adjust :id 17 "
    if contract.count(before) != 1:
        raise RuntimeError("expected one public sensor.adjust grant with ID 17")
    (consumer / "wrong-grant.lizp").write_bytes(contract.replace(
        before, b"(native sensor.adjust :id 18 "))
    rejected = compile_isolated(compiler, consumer, "replacement.lizp", "wrong-grant.lizp", "wrong-grant")
    if (replacement / "resources.json").read_bytes() != (rejected / "resources.json").read_bytes():
        raise RuntimeError("rejection candidate must have the same resource requirements")
    subprocess.run([str(binary), str(replacement / "package.bvmp"),
                    str(rejected / "package.bvmp")], check=True)


if __name__ == "__main__":
    main()
