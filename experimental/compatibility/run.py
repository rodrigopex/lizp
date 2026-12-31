"""Replay frozen packages across independently linked sensor firmware revisions."""
import argparse
from dataclasses import asdict, dataclass, replace
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from frontends.lizp.trait_build import compile_trait_behavior, read_trait
from frontends.lizp.vm_build import build_access, build_vm


@dataclass(frozen=True)
class Grant:
    id: int
    name: str
    symbol: str
    meaning: str
    args: str = "u32"
    result: str = "u32"
    effects: str = "nonblocking"

    def contract(self):
        # Neither the source alias nor C spelling defines deployed identity.
        return self.meaning, self.args, self.result, self.effects


VALID = Grant(10, "valid", "read_valid", "sample.valid:read:bool", "", "bool")
READ = Grant(20, "read", "read_celsius", "sensor.read:celsius")
HISTORY = Grant(30, "history", "read_history", "sample.history:read:u16[8]")
WRITE = Grant(40, "record", "record_history", "sample.history:write-first:u16")
ID = Grant(15, "id", "read_id", "sample.id:read:u16", "")
FAHRENHEIT = Grant(21, "fahrenheit", "read_fahrenheit", "sensor.read:fahrenheit")
SHORT = replace(HISTORY, id=31, meaning="sample.history:read:u16[4]")
OLD = (VALID, READ, HISTORY, WRITE)
NEW = (WRITE, ID, HISTORY, READ, VALID)


def check_registry(interface, current):
    """Compare to cumulative history, not just the last active grant set."""
    released = json.loads((HERE / "released.json").read_text())
    registry = released["contracts"] if interface == released["interface"] else {}
    seen = set()
    for g in current:
        prior = registry.get(str(g.id))
        if g.id in seen or (prior is not None and tuple(prior) != g.contract()):
            raise ValueError(f"duplicate or repurposed capability {g.id}")
        seen.add(g.id)


def trait(out, grants, interface=9801):
    out.mkdir(exist_ok=True, parents=True)
    path = out / "trait.lizp"
    lines = [f"(vm-trait sensor :id {interface} :input u32 :result u32"]
    for g in grants:
        lines.append(f"  (defnative sample.{g.name} :id {g.id} :args ({g.args}) :returns {g.result}"
                     f" :effects {g.effects} :binding adapter :c-function {g.symbol})")
    path.write_text("\n".join(lines) + ")\n")
    return path


def freeze(root):
    old = read_trait(trait(root / "old", OLD))
    new = read_trait(trait(root / "new", NEW))
    images = {}
    for name in ("monitor", "history", "update"):
        src = HERE / f"{name}.lizp"
        package, _ = compile_trait_behavior(src, old)
        rebuilt, _ = compile_trait_behavior(src, new)
        if package.data != rebuilt.data:
            raise ValueError(f"unrelated grants changed {name}")
        images[name] = package.data
    src = root / "new/id.lizp"
    src.write_text("(behavior identify :requires sensor :input raw (sample.id))\n")
    images["id"] = compile_trait_behavior(src, new)[0].data
    dual = read_trait(trait(root / "dual", NEW + (FAHRENHEIT,)))
    src = root / "dual/fahrenheit.lizp"
    src.write_text("(behavior convert :requires sensor :input raw (sample.fahrenheit raw))\n")
    images["fahrenheit"] = compile_trait_behavior(src, dual)[0].data
    for name, data in images.items():
        (root / f"{name}.bvm").write_bytes(data)
    print("Frozen packages:", {k: len(v) for k, v in images.items()})
    return images


def fixtures(out, contract, images, expected):
    fallback = out / "fallback.lizp"
    fallback.write_text("(behavior fallback :requires sensor :input raw raw)\n")
    data = compile_trait_behavior(fallback, contract)[0].data
    rows = ["#include \"bvm_vm.h\"",
            "struct trial { struct bvm_behavior_image image; enum bvm_package_admission reason;"
            " uint32_t input, expected; bool write; };"]
    for name, blob in {"safe": data, **images}.items():
        rows.append(f"static const uint8_t pkg_{name}[] = {{" + ",".join(map(str, blob)) + "};")
    rows += ["static const struct bvm_behavior_image fallback = {pkg_safe, sizeof(pkg_safe)};",
             "static const struct trial cases[] = {"]
    for name, raw, value in (("monitor", 25, 25), ("history", 0, 42),
                             ("update", 65, 65), ("id", 0, 71), ("fahrenheit", 25, 77)):
        outcome = expected.get(name, "ACCEPT")
        if outcome == "WRONG_UNIT":
            outcome, value = "ACCEPT", 77  # Negative control: wire checks cannot see units.
        rows.append(f"  {{{{pkg_{name}, sizeof(pkg_{name})}}, BVM_PACKAGE_{outcome}, "
                    f"{raw}, {value}, {'true' if name == 'update' else 'false'}}},")
    (out / "packages.h").write_text("\n".join(rows) + "\n};\n")


def build(root, sdk, images, name, grants, expected, *, humidity=True, interface=9801,
          slots=4, invalid=False):
    out = root / "firmware" / name
    try:
        check_registry(interface, grants)
    except ValueError:
        if not invalid:
            raise
    else:
        if invalid:
            raise AssertionError(f"registry missed {name}")
    # Deliberately compile even the rejected controls to isolate target behavior.
    path = trait(out, grants, interface)
    machine = out / "machine.lizp"
    machine.write_text(f"(vm controller :implements sensor :stack-cells 4 :data-cells 4"
                       f" :binding-slots {slots} :scratch-bytes 256 :package-bytes 512 :fuel 32)\n")
    build_vm(machine, out, declarations="bindings.h", trait_path=path)
    build_access([machine], out)
    manifest = json.loads((out / "vm_resources.json").read_text())
    manifest["format"] = "compatibility-trial-1"
    manifest["logical_grants"] = [asdict(g) for g in grants]
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    fixtures(out, read_trait(path), images, expected)
    header = (HERE.parent / "native_discovery/sensor.h").read_text()
    if SHORT in grants:
        header = header.replace("#define SENSOR_COUNT (2 * 4)", "#define SENSOR_COUNT 4")
    if VALID not in grants:
        if "    bool valid;\n" not in header:
            raise ValueError("sensor fixture changed")
        header = header.replace("    bool valid;\n", "")
    (out / "sensor.h").write_text(header)
    elf = out / "firmware"
    flags = ["-std=c11", "-Os", "-Wall", "-Wextra", "-Werror",
             f"-DEXPECTED_COUNT={4 if SHORT in grants else 8}", f"-DHAS_VALID={int(VALID in grants)}",
             f"-DWITH_HUMIDITY={int(humidity)}", "-I", HERE, "-I", out, "-I", ROOT / "core"]
    if sdk:
        flags += ["-mcpu=cortex-m3", "-mthumb", "-ffunction-sections", "-fdata-sections",
                  "-specs=picolibc.specs", "--crt0=semihost", "--oslib=semihost", "-T", "picolibc.ld",
                  "-Wl,--gc-sections,--defsym=__flash=0,--defsym=__flash_size=4M,"
                  "--defsym=__ram=0x20000000,--defsym=__ram_size=4M"]
        cc = sdk / "gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gcc"
        run = [sdk / "hosttools/usr/bin/qemu-system-arm", "-M", "mps2-an385",
               "-nographic", "-semihosting", "-kernel", elf]
    else:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
        cc, run = "cc", [elf]
    core = [ROOT / "core" / f"{n}.c" for n in
            ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    subprocess.run([cc, *flags, HERE / "firmware.c", out / "bvm_machine_controller.c",
                    *core, "-o", elf], cwd=out, check=True)
    p = subprocess.run(run, text=True, capture_output=True, timeout=15)
    output = (p.stdout + p.stderr).strip()
    if p.returncode or "PASS " not in output:
        raise RuntimeError(f"{name}: {output}")
    print(name, output, expected)


def main(sdk):
    root = ROOT / "build/compatibility" / ("m3" if sdk else "host")
    images = freeze(root)

    def test(name, grants, expected, *, supports_fahrenheit=False, **kwargs):
        if not supports_fahrenheit:
            expected = {**expected, "fahrenheit": "INTERFACE"}
        build(root, sdk, images, name, grants, expected, **kwargs)

    reject = "INTERFACE"
    test("original", OLD, {"id": reject}, humidity=False)
    test("expanded", NEW, {})
    test("read_only", (VALID, READ, HISTORY, ID), {"update": reject})
    test("smaller_array", (VALID, READ, SHORT, WRITE, ID), {"history": reject})
    test("removed_field", (READ, HISTORY, WRITE, ID), {"monitor": reject})
    test("new_units", (VALID, FAHRENHEIT, HISTORY, WRITE, ID), {"monitor": reject},
         supports_fahrenheit=True)
    test("legacy_adapter", NEW + (FAHRENHEIT,), {}, supports_fahrenheit=True)
    test("limited", NEW, {"monitor": "BINDING_CAPACITY"}, slots=1)
    test("new_interface", NEW, {k: reject for k in images}, interface=9802)
    # Invalid registries: verify which mistakes the device can catch independently.
    for name, change, outcome in (
        ("signature", replace(READ, result="i32", symbol="read_signed"), reject),
        ("effect", replace(READ, effects="inline-safe"), reject),
        ("reused_id", replace(FAHRENHEIT, id=READ.id), "WRONG_UNIT"),
    ):
        test(name, (VALID, change, HISTORY, WRITE, ID), {"monitor": outcome}, invalid=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, help="Zephyr SDK 1.x; default: sanitized host")
    sdk = parser.parse_args().sdk
    main(sdk.resolve() if sdk else None)
