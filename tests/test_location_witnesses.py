"""Compile generated v4 projections against exact and incompatible C members."""

from pathlib import Path
import subprocess
import sys
import tempfile


def main(compiler, source, generated, headers, core, std, output):
    output.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="witnesses-", dir=output))
    good = headers.read_text(encoding="ascii")
    cases = (
        ("compatible", good, None),
        ("widened-field", good.replace("uint16_t count;", "uint32_t count;"), "native member type mismatch"),
        ("readonly-field", good.replace("uint16_t count;", "const uint16_t count;"),
         "native member must be writable"),
        ("array-instead-of-scalar", good.replace("uint16_t count;", "uint16_t count[2];"),
         "native member type mismatch"),
        ("pointer-instead-of-embedded", good.replace("struct metrics current;", "struct metrics *current;"),
         "native member type mismatch"),
        ("volatile-field", good.replace("bool enabled;", "volatile bool enabled;"),
         "native member type mismatch"),
        ("packed-member", good.replace("struct metrics {", "struct __attribute__((packed)) metrics {"),
         "native member alignment mismatch"),
    )
    for name, header, diagnostic in cases:
        directory = artifacts / name
        directory.mkdir()
        (directory / "board_api.h").write_text(header, encoding="ascii")
        result = subprocess.run([
            compiler, "-std=c11", "-Werror", "-fsyntax-only", "-DBOARD_LAYOUT_B=0",
            "-I", str(directory), "-I", str(generated), "-I", str(core), "-I", str(std), str(source),
        ], text=True, capture_output=True)
        (directory / "compiler.log").write_text(result.stderr, encoding="utf-8")
        if diagnostic is None and result.returncode != 0:
            raise RuntimeError(result.stderr)
        if diagnostic is not None and (result.returncode == 0 or diagnostic not in result.stderr):
            raise RuntimeError(f"{name}: expected {diagnostic}:\n{result.stderr}")
    print(f"Native C witness artifacts: {artifacts}")


if __name__ == "__main__":
    main(sys.argv[1], *map(Path, sys.argv[2:]))
