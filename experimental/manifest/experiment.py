"""Link sensor firmware first, then compile and replay external packages."""
import argparse
from dataclasses import asdict, replace
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIXTURE = HERE.parent / "lockfile"
sys.path[:0] = [str(ROOT), str(FIXTURE)]
from experimental.lockfile import run as sensor
from contract import Contract, Operation, ReadField, load
from frontends.lizp.trait_build import compile_trait_behavior, read_trait
from frontends.lizp.vm_build import read_machine

MAILBOX = "0x20300000"


def export(out, ids):
    machine = read_machine(out / "machine.lizp", trait_path=out / "trait.lizp",
                           behavior_source=out / "policy.lizp")
    if machine.sealed or machine.sleep:
        raise ValueError("expected replaceable v1 machine")
    rows = sorted(machine.manifest.natives, key=lambda row: row.native.id)
    # Only the validity accessor is exposed, not the entire discovered C type.
    field = ReadField("sample", ids["monitoring/types", "sample"], "valid",
                      ids["monitoring/sample", "valid"], "bool", "sample.valid")
    contract = Contract(machine.trait_name, machine.manifest.interface_id, machine.name,
                        machine.limits, field,
                        tuple(Operation.from_native(r.native) for r in rows if not r.library),
                        tuple(Operation.from_native(r.native) for r in rows if r.library))
    path = out / "firmware.manifest"
    path.write_text(contract.render())
    if load(path) != contract:
        raise ValueError("manifest round trip changed contract")
    return path


def firmware(sdk, root, source, humidity):
    out = root / source

    def finish(ids, _sealed, flags, _bindings):
        manifest = export(out, ids)
        core = [ROOT / "core" / f"{n}.c" for n in
                ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
        subprocess.run([sdk.gcc, *sensor.TARGET, *flags, "-Os", "-Wall", "-Wextra",
                        "-I", FIXTURE, "-I", out, "-I", ROOT / "core", "-I", ROOT / "libraries/std",
                        "-ffunction-sections", "-fdata-sections", "-specs=picolibc.specs",
                        "--crt0=semihost", "--oslib=semihost", "-T", "picolibc.ld",
                        "-Wl,--gc-sections,--defsym=__flash=0,--defsym=__flash_size=4M,"
                        f"--defsym=__ram=0x20000000,--defsym=__ram_size=3M,--defsym=mailbox={MAILBOX}",
                        HERE / "firmware.c", FIXTURE / "adapters.c", out / "bvm_machine_monitor.c",
                        *core, "-o", out / "monitor.elf"], check=True)
        return manifest

    return sensor.provision(sdk, root, out, "auto", f"{source}.lizp", humidity, finish)


def bundle(dest):
    """Copy just the Python compiler modules and ISA specification."""
    for folder in ("tools", "spec", "frontends/lizp"):
        (dest / folder).mkdir(parents=True)
    for module in (ROOT / "frontends/lizp").glob("*.py"):
        shutil.copyfile(module, dest / "frontends/lizp" / module.name)
    for path in ("tools/bvm_package.py", "tools/bvm_asm.py", "spec/isa-v0.json"):
        shutil.copyfile(ROOT / path, dest / path)
    for path in ("standalone.py", "contract.py"):
        shutil.copyfile(HERE / path, dest / path)


# Test for hidden dependencies; this is an I/O tripwire, not a security sandbox.
ISOLATE = """
import pathlib, runpy, sys, sysconfig
Path = pathlib.Path
sys.argv.pop(0)
allowed = (Path.cwd(), Path(sys.argv[0]).parent, Path(sysconfig.get_path('stdlib')))
def audit(event, args):
    if event == 'open' and not isinstance(args[0], int):
        path = Path(args[0]).resolve()
        if not any(path.is_relative_to(base) for base in allowed):
            raise RuntimeError('unexpected dependency: ' + str(path))
    if event in ('subprocess.Popen', 'os.system', 'socket.connect'):
        raise RuntimeError('unexpected external operation: ' + event)
sys.addaudithook(audit)
runpy.run_path(sys.argv[0], run_name='__main__')
"""


def independent(root, label, manifest, source, *, error=None):
    out = root / "consumer" / label
    out.mkdir(parents=True)
    shutil.copyfile(manifest, out / "firmware.manifest")
    shutil.copyfile(source, out / "policy.lizp")
    command = [sys.executable, "-I", "-S", "-B", "-c", ISOLATE, root / "compiler/standalone.py",
               "--manifest", "firmware.manifest", "policy.lizp", "-o", "policy.bvm",
               "--json", "inspection.json"]
    p = subprocess.run(command, cwd=out, env={}, text=True, capture_output=True, timeout=15)
    image = out / "policy.bvm"
    if error:
        if p.returncode != 1 or error not in p.stderr or image.exists():
            raise RuntimeError(f"{label}: expected {error}: {p.stderr}")
        print(label, p.stderr.strip())
        return None
    if p.returncode or not image.exists():
        raise RuntimeError(f"{label}: {p.stderr}")
    report = json.loads(p.stdout)
    if json.loads((out / "inspection.json").read_text()) != json.loads(json.dumps(asdict(load(manifest)))):
        raise ValueError("inspection copy disagrees with the exported manifest")
    print(label, report["package_bytes"], "bytes,", report["entries"][0]["fuel"], "fuel")
    return image


def replay(sdk, manifest, image, expected):
    data = image.read_bytes()
    if not 0 < len(data) <= 512:
        raise ValueError("mailbox capacity exceeded")
    (image.parent / "mailbox.bin").write_bytes(len(data).to_bytes(2, "little") + data)
    output = subprocess.run([sdk.tool("hosttools/usr/bin/qemu-system-arm"), "-M", "mps2-an385",
                             "-nographic", "-semihosting", "-kernel", manifest.parent / "monitor.elf",
                             "-device", f"loader,file=mailbox.bin,addr={MAILBOX},force-raw=on"],
                            cwd=image.parent, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=15)
    if output.returncode or f"PASS {expected}" not in output.stdout:
        raise RuntimeError(f"{manifest.parent.name}/{image.parent.name}: {output.stdout}")
    print(manifest.parent.name, image.parent.name, output.stdout.strip())


def main(sdk):
    base = ROOT / "build/manifest"
    base.mkdir(exist_ok=True, parents=True)
    root = Path(tempfile.mkdtemp(dir=base)).resolve()
    print(root)
    original = firmware(sdk, root, "original", False)
    expanded = firmware(sdk, root, "expanded", True)
    bundle(root / "compiler")
    hot = independent(root, "hot", original, FIXTURE / "hot.lizp")
    reference, _ = compile_trait_behavior(FIXTURE / "hot.lizp", read_trait(original.parent / "trait.lizp"))
    if hot.read_bytes() != reference.data:
        raise ValueError("standalone package differs from firmware-side reference")
    alarm = independent(root, "alarm", expanded, HERE / "alarm.lizp")
    independent(root, "missing", original, HERE / "alarm.lizp", error="alarm.activate")
    independent(root, "type", original, HERE / "wrong-type.lizp", error="type mismatch")
    independent(root, "over", original, HERE / "oversize.lizp", error=":binding-slots: needs 4, has 3")
    # A stale/incorrect manifest can mislead the compiler, not the verifier.
    real = load(original)
    inflated = root / "inflated.manifest"
    inflated.write_text(replace(real, limits={k: n * 4 for k, n in real.limits.items()}).render())
    oversized = independent(root, "inflated", inflated, HERE / "oversize.lizp")
    for manifest in (original, expanded):
        replay(sdk, manifest, hot, "replacement")
    replay(sdk, expanded, alarm, "replacement")
    replay(sdk, original, alarm, "rejected interface")
    replay(sdk, original, oversized, "rejected capacity")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, required=True)
    main(sensor.SDK(parser.parse_args().sdk))
