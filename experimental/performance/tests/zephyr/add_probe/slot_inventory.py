"""Count static stack/slot instruction patterns in local benchmark packages."""

import argparse
from collections import Counter
from pathlib import Path
from struct import unpack_from
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tools.bvm_asm import EXPERIMENT_PAIRS, disassemble


def inventory(data: bytes) -> dict[str, int]:
    if len(data) < 50 or data[:4] != b"BVMP":
        raise ValueError("not a complete BVMP header")
    version = data[4:6]
    profile = next((name for name, pair in EXPERIMENT_PAIRS.items() if pair == version), None)
    if version != b"\x01\x00" and profile is None:
        raise ValueError("not an ISA v0 or private scalar benchmark package")
    code = len(data) - unpack_from("<H", data, 12)[0]
    metadata_end, record = code, 50
    entries = unpack_from("<H", data, 6)[0]
    if entries == 0 or not 50 <= metadata_end < len(data):
        raise ValueError("invalid entry count or code extent")
    counts = Counter()
    for _ in range(entries):
        if metadata_end - record < 13:
            raise ValueError("incomplete entry record")
        _, length, _, _, _, argc, resultc = unpack_from("<IHHHBBB", data, record)
        record += 13 + argc + resultc
        if record > metadata_end or not 0 < length <= len(data) - code:
            raise ValueError("invalid entry extent")
        lines = [line.split()[0] for line in
                 disassemble(data[code:code + length], scalar_experiment=profile).splitlines()]
        code += length
        for i in range(len(lines) - 1):
            pair = lines[i:i + 2]
            if pair == ["NATIVE", "JZ"]:
                counts["NATIVE+JZ"] += 1
            if pair == ["LOAD", "LOAD"]:
                counts["LOAD2"] += 1
                if i + 2 < len(lines) and lines[i + 2] in ("ADD_I32", "MUL_I32", "NATIVE"):
                    op = lines[i + 2]
                    counts[f"LOAD2+{op}"] += 1
                    if i + 3 < len(lines) and lines[i + 3] == "STORE":
                        counts[f"LOAD2+{op}+STORE"] += 1
    if code != len(data):
        raise ValueError("entry slices do not consume code")
    return dict(sorted(counts.items()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", type=Path, nargs="+")
    for package in parser.parse_args().packages:
        print(f"{package}: {inventory(package.read_bytes())}")
