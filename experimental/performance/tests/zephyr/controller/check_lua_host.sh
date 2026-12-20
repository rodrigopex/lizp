#!/bin/sh
# Validate Lua bytecode and the native bridge against the board's golden trace.
set -eu

test_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
sample="$test_dir/../../../samples/zephyr/controller"
output=$(mktemp -d "${TMPDIR:-/tmp}/controller-lua.XXXXXX")
trap 'rm -rf -- "$output"' EXIT

lua_pc=${LUA_PKG_CONFIG:-lua}
"${LUAC:-luac}" -v
pkg-config --modversion "$lua_pc"
"${LUAC:-luac}" -s -o "$output/controller.luac" "$sample/controller.lua"
# pkg-config emits separate compiler/linker flags.
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Wpedantic -Wconversion -Wsign-conversion \
    -Werror $(pkg-config --cflags "$lua_pc") -I"$sample" \
    "$test_dir/lua_host.c" "$sample/policy_lua.c" "$sample/device.c" \
    $(pkg-config --libs "$lua_pc") -o "$output/controller"
"$output/controller" "$output/controller.luac" > "$output/trace.txt"
PYTHONPATH="$test_dir" "${PYTHON:-python3}" -B - "$output/trace.txt" <<'PY'
from pathlib import Path
import sys
from compare import check_golden

trace = Path(sys.argv[1])
check_golden(trace.read_text(encoding="utf-8").splitlines(), str(trace))
print("Lua matches the 26-tick golden trace on both passes")
PY

printf '%s\n' 'return function() end' > "$output/wrong_entries.lua"
"${LUAC:-luac}" -s -o "$output/wrong_entries.luac" "$output/wrong_entries.lua"
for invalid in "$sample/controller.lua" "$output/wrong_entries.luac"; do
    if "$output/controller" "$invalid"; then
        printf '%s\n' "Unexpectedly accepted $invalid" >&2
        exit 1
    fi
done
printf '%s\n' "Lua rejected source text and an incomplete entry set"
