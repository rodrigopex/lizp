"""Build a single typed call site and exercise its lifetime on the stock VM."""
import argparse
from dataclasses import replace
from pathlib import Path
import subprocess

from borrow import HERE, compile_behavior, parameters
from contract import Contract, Operation, ReadField, STD
from experimental.lockfile.ledger import Request, resolve
from frontends.lizp.native_build import source_overrides
from frontends.lizp.native_libraries import LIBRARIES
from frontends.lizp.reader import ListNode, Literal, Symbol, read

ROOT = HERE.parents[1]
LIMITS = {":stack-cells": 4, ":data-cells": 4, ":binding-slots": 4,
          ":scratch-bytes": 256, ":package-bytes": 512, ":fuel": 32}


def generate(out):
    path = HERE / "trait.lizp"
    text = path.read_text()
    match read(text, str(path)):
        case [ListNode((Symbol("vm-trait"), Symbol("transfer"), Symbol(":args"), args,
                       Symbol(":returns"), Symbol("u32"), Symbol(":libraries"), ListNode((Symbol("std"),)),
                       ListNode((Symbol("import"), Literal("sensor.h"), ListNode((Symbol(":struct"),
                                ListNode((Symbol("sensor-sample"), Symbol("sensor_sample")))))))))]:
            pass
        case _:
            raise ValueError("unsupported transfer trait")
    source, destination = parameters(args)
    if source.writable or not destination.writable:
        raise ValueError("trait does not match the C caller")
    accessors = {source.accessor(): "read_source_id", destination.accessor(): "read_destination_id",
                 destination.accessor(write=True): "write_destination_id"}
    requests = [Request("traits", "transfer", "const sample, sample, u32 -> u32"),
                Request("types", "sensor-sample", "struct"), Request("sample", "id", "u16")]
    requests += [Request("ops", op, "u16") for op in accessors]
    entries, ids = resolve([], requests)
    field = ReadField("sensor-sample", ids["types", "sensor-sample"], "id", ids["sample", "id"],
                      "u32", source.accessor())
    ops = tuple(Operation(op, ids["ops", op], ("u32",) if op == destination.accessor(write=True) else (),
                          "u32", "nonblocking") for op in accessors)
    contract = Contract("transfer", ids["traits", "transfer"], "copyid", LIMITS, field, ops, STD)
    manifest = out / "transfer.manifest"
    manifest.write_text(f"(borrow-trial 1 :args {text[args.span.start:args.span.end]}\n"
                        + contract.render() + ")\n")
    lines = [f"#define INTERFACE_ID {contract.interface_id}"]
    for key, limit in LIMITS.items():
        lines.append(f"#define {key[1:].upper().replace('-', '_')} {limit}")
    lines.append("const struct bvm_native_authority grants[] = {")
    symbols = {row.native.name: row.symbol for row in LIBRARIES["std"]}
    for op in sorted(ops + STD, key=lambda o: o.id):
        effect = op.effects.upper().replace("-", "_")
        types = ", ".join("BVM_LITERAL_" + t.upper() for t in (*op.args, op.result))
        binding = f"{accessors[op.name]}, &args" if op.name in accessors else f"{symbols[op.name]}, NULL"
        lines.append(f"  {{{op.id}, BVM_NATIVE_{effect}, "
                     f"{{{len(op.args)}, 1, (const uint8_t[]){{{types}}}}}, {binding}}},")
    lines.append("};")

    for label in ("transfer", "inspect"):
        package = compile_behavior(manifest, HERE / f"{label}.lizp")
        (out / f"{label}.bvm").write_bytes(package.data)
        print(label, package.report)
        lines.append(f"static const uint8_t {label}[] = {{" + ",".join(map(str, package.data)) + "};")

    # Bypass host permissions with a false write grant but a valid v1 package.
    _, fake = resolve(entries, [Request("ops", "arg0.write-id", "u16")])
    writer = Operation("arg0.write-id", fake["ops", "arg0.write-id"], ("u32",), "u32", "nonblocking")
    with source_overrides({"invalid.lizp": "(behavior bad :requires transfer :input n (arg0.write-id n))"}):
        forged, _ = replace(contract, functions=(*ops, writer)).compile("invalid.lizp")
    lines.append("static const uint8_t forged[] = {" + ",".join(map(str, forged.data)) + "};")
    (out / "fixture.h").write_text("\n".join(lines) + "\n")
    return manifest


def run(sdk):
    out = ROOT / "build/integrated" / ("m3" if sdk else "host")
    out.mkdir(parents=True, exist_ok=True)
    generate(out)
    binary = out / "bench"
    flags = ["-std=c11", "-Os", "-Wall", "-Wextra", "-Wconversion", "-Werror",
             "-I", out, "-I", ROOT / "core", "-I", ROOT / "libraries/std",
             "-I", HERE.parent / "native_discovery", "-DWITH_HUMIDITY=1"]
    if sdk:
        cc = sdk / "gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gcc"
        flags += ["-mcpu=cortex-m3", "-mthumb", "-ffunction-sections", "-fdata-sections",
                  "-specs=picolibc.specs", "--crt0=semihost", "--oslib=semihost", "-T", "picolibc.ld",
                  "-Wl,--gc-sections,--defsym=__flash=0,--defsym=__flash_size=4M,"
                  "--defsym=__ram=0x20000000,--defsym=__ram_size=4M"]
        command = [sdk / "hosttools/usr/bin/qemu-system-arm", "-M", "mps2-an385",
                   "-nographic", "-semihosting", "-kernel", binary]
    else:
        cc = "cc"
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
        command = [binary]
    core = [ROOT / "core" / f"{name}.c" for name in
            ("bvm", "bvm_package", "bvm_package_flow", "bvm_sha256", "bvm_vm")]
    subprocess.run([cc, *flags, HERE / "bench.c", *core, "-o", binary], check=True)
    result = subprocess.run(command, capture_output=True, text=True, timeout=15)
    output = result.stdout + result.stderr
    if result.returncode or "PASS " not in output:
        raise RuntimeError(output)
    print(output.strip())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, help="Zephyr SDK 1.x, otherwise sanitized host")
    run(parser.parse_args().sdk)
