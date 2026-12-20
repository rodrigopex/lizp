#!/bin/sh
# Correctness only; no host elapsed times enter the performance report.
set -eu
fixture=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$fixture/../../.." && pwd)
out=$(mktemp -d "${TMPDIR:-/tmp}/bvm-debounce.XXXXXX")
trap 'rm -rf -- "$out"' EXIT
python=${PYTHON:-python3}
cc=${CC:-cc}
case "${BVM_OPTIMIZE_PRIVATE_SLOTS:-0}" in
    0) optimize= ;;
    1) optimize=--optimize-private-slots ;;
    *) printf '%s\n' "BVM_OPTIMIZE_PRIVATE_SLOTS must be 0 or 1" >&2; exit 2 ;;
esac
case "${BVM_STD_INLINE_FRAME:-0}" in
    0) frame= ;;
    1) frame=-DBVM_STD_INLINE_FRAME ;;
    *) printf '%s\n' "BVM_STD_INLINE_FRAME must be 0 or 1" >&2; exit 2 ;;
esac

"$python" -B "$root/tools/lizpc" "$fixture/machine.lizp" --emit vm \
    --trait "$fixture/trait.lizp" --behavior-source "$fixture/policy.lizp" \
    --declarations bvm.h --out-dir "$out" ${optimize:+$optimize}
"$python" -B "$root/tools/lizpc" "$fixture/machine.lizp" --emit vm-access --out-dir "$out"
"$cc" -std=c11 -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Werror \
    "$fixture/host_driver.c" -o "$out/debounce-c"
"$cc" -std=c11 -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Werror -DDEBOUNCE_BVM \
    ${frame:+$frame} \
    -I"$root/core" -I"$root/libraries/std" -I"$out" \
    "$fixture/host_driver.c" "$out/bvm_machine_debounce.c" \
    "$root/core/bvm.c" "$root/core/bvm_package.c" "$root/core/bvm_package_flow.c" \
    "$root/core/bvm_sha256.c" "$root/core/bvm_vm.c" -o "$out/debounce-bvm"
"$python" -B "$fixture/check.py" "$out" "${LUA:-lua}" "$@"
