#!/bin/sh
# Build and compare all controller variants in a fresh output directory.
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
board=${BVM_CONTROLLER_QEMU_BOARD:-qemu_cortex_m3}
lua_module=${BVM_CONTROLLER_QEMU_LUA_MODULE:-}
case "$board" in
    qemu_cortex_m3|qemu_riscv32) ;;
    *) printf 'Unsupported controller QEMU board: %s\n' "$board" >&2; exit 1 ;;
esac
if [ ! -f "$root/ws/.west/config" ]; then
    printf '%s\n' "Set up the pinned Zephyr workspace first: sh zephyr-test/setup.sh" >&2
    exit 1
fi
variants="c trusted verified"
if [ -n "$lua_module" ]; then
    lua_module=$(CDPATH= cd -- "$lua_module" && pwd)
    variants="$variants lua"
fi
mkdir -p "$root/build"
output=$(mktemp -d "$root/build/controller-benchmark.XXXXXX")
printf 'Benchmark output: %s\n' "$output"
cd "$root/ws"

capture()
{
    log=$1
    shift
    if ! "$@" >"$log" 2>&1; then
        cat "$log" >&2
        exit 1
    fi
}

for variant in $variants; do
    overlay=
    case "$variant" in
        c) set -- -DCONTROLLER_BVM=OFF ;;
        trusted) set -- -DCONTROLLER_BVM=ON; overlay=trusted.conf ;;
        verified) set -- -DCONTROLLER_BVM=ON ;;
        lua) set -- -DCONTROLLER_BVM=OFF "-DZEPHYR_EXTRA_MODULES=$lua_module"; overlay=lua.conf ;;
    esac
    if [ -n "$lua_module" ]; then
        overlay="${overlay:+$overlay;}$root/tests/zephyr/controller/picolibc.conf"
    fi
    if [ -n "$overlay" ]; then
        set -- "$@" "-DEXTRA_CONF_FILE=$overlay"
    fi
    build="$output/$variant"
    capture "$output/$variant.build.log" west build -b "$board" \
        -d "$build" "$root/samples/zephyr/controller" -- "$@"
    for report in rom ram; do
        capture "$output/$variant.$report.log" west build -d "$build" -t "${report}_report"
    done
done

set -- "$output/c" "$output/verified" --trusted-build "$output/trusted"
if [ -n "$lua_module" ]; then
    set -- "$@" --lua-build "$output/lua"
fi
capture "$output/comparison.log" python3 -B "$root/tests/zephyr/controller/compare.py" "$@"
{
    for variant in $variants; do
        printf '\n%s\n' "$variant"
        grep -E '^[[:space:]]*(FLASH|RAM):' "$output/$variant.build.log"
    done
    printf '\n'
    cat "$output/comparison.log"
} >"$output/summary.txt"
cat "$output/summary.txt"
