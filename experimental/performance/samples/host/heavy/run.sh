#!/bin/sh
set -eu

sample_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
repo=$(CDPATH= cd -- "$sample_dir/../../.." && pwd)
build=$(mktemp -d "${TMPDIR:-/tmp}/bvm-heavy.XXXXXX")
trap 'rm -rf -- "$build"' EXIT

python=${PYTHON:-python3}
compiler=${CC:-cc}
profile=${BVM_HEAVY_PROFILE:-0}
case "$profile" in
    0|1|steady) ;;
    *) printf 'BVM_HEAVY_PROFILE must be 0, 1 or steady\n' >&2; exit 1 ;;
esac

build_and_run() {
    mode=$1
    shift
    output=$build/$mode
    if [ "$profile" = steady ]; then
        set -- "$@" --trim-discarded-reloads
    fi

    "$python" -B "$repo/tools/lizpc" "$sample_dir/heavy.lizp" \
        --declarations heavy_native.h --embedded-instance bvm_behavior_heavy \
        --out-dir "$output" "$@"

    set --
    if [ "$mode" = trusted ]; then
        set -- -DBVM_TRUSTED_EMBEDDED
    else
        set -- "$repo/core/bvm_package.c" "$repo/core/bvm_package_flow.c" \
            "$repo/core/bvm_sha256.c"
    fi
    if [ "$profile" != 0 ]; then
        set -- -fprofile-instr-generate -fcoverage-mapping "$@"
    fi
    if [ "$profile" = steady ]; then
        set -- -DBVM_HEAVY_PROFILE_STEADY "$@"
    fi
    if [ "${BVM_HEAVY_INLINE_FRAME:-0}" = 1 ]; then
        set -- -DBVM_HEAVY_INLINE_FRAME "$@"
    fi

    "$compiler" -std=c11 -O2 -Wall -Wextra -Wpedantic -Wconversion \
        -Wsign-conversion -Werror -I"$repo/core" -I"$sample_dir" -I"$output" \
        "$sample_dir/main.c" "$sample_dir/heavy_workload.c" "$sample_dir/heavy_native.c" \
        "$output/bvm_manifest.c" \
        "$repo/core/bvm.c" "$repo/core/bvm_behavior.c" "$@" -o "$output/run"
    LLVM_PROFILE_FILE="$output/run.profraw" "$output/run" > "$output/trace.txt"
}

build_and_run verified --grant 1 --grant 2 --grant 3 --grant 4 --grant 5 --grant 6 --grant 7
build_and_run trusted --trusted-embedded
cmp "$build/verified/package.bvmp" "$build/trusted/package.bvmp"
cmp "$build/verified/trace.txt" "$build/trusted/trace.txt"
cat "$build/verified/trace.txt"
cat "$build/verified/resources.json"
if [ "$profile" != 0 ]; then
    for mode in verified trusted; do
        output=$build/$mode
        "${LLVM_PROFDATA:-llvm-profdata}" merge "$output/run.profraw" -o "$output/run.profdata"
        "${LLVM_COV:-llvm-cov}" export "$output/run" -instr-profile="$output/run.profdata" \
            "$repo/core/bvm.c" "$sample_dir/heavy_native.c" "$sample_dir/heavy_workload.c" \
            "$sample_dir/main.c" > "$output/coverage.json"
        "$python" -B "$sample_dir/profile_counts.py" "$mode" "$repo/core/bvm.c" "$output/coverage.json"
    done
fi
