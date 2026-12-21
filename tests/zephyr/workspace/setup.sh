#!/bin/sh
set -eu

source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
workspace="$source_dir/../../../ws"

if [ -e "$workspace" ] || [ -L "$workspace" ]; then
    printf '%s\n' "Refusing to overwrite existing workspace: $workspace" >&2
    exit 1
fi

export PYENV_VERSION=zephyr
unset ZEPHYR_BASE
west --version
cd "$source_dir"
if west topdir >/dev/null 2>&1; then
    printf '%s\n' "Cannot create $workspace inside an existing west workspace." >&2
    exit 1
fi

mkdir "$workspace"
if ! (cd "$workspace" &&
      mkdir manifest &&
      cp "$source_dir/west.yml" manifest/west.yml &&
      west init -l manifest); then
    # Remove only files created by this initialization attempt.
    for dir in "$workspace/.west" "$workspace/manifest"; do
        if [ -d "$dir" ]; then
            case "$dir" in
                */.west) rm -f "$dir/config" ;;
                */manifest) rm -f "$dir/west.yml" ;;
            esac
            rmdir "$dir"
        fi
    done
    rmdir "$workspace"
    exit 1
fi

cd "$workspace"
# Fetch only Zephyr first so west can resolve imports without fetching them.
west update --narrow --fetch-opt=--depth=1 zephyr
projects=$(west list --all -f '{name} {path}')
expected='manifest manifest
zephyr zephyr
cmsis_6 modules/hal/cmsis_6
hal_nordic modules/hal/nordic'
if [ "$projects" != "$expected" ]; then
    printf 'Unexpected west project set:\n%s\n' "$projects" >&2
    exit 1
fi
# West only updates imported projects as part of an unrestricted update.
west update --narrow --fetch-opt=--depth=1

for checkout in zephyr modules/hal/cmsis_6 modules/hal/nordic; do
    shallow=$(git -C "$checkout" rev-parse --is-shallow-repository)
    count=$(git -C "$checkout" rev-list --count HEAD)
    if [ "$shallow" != true ] || [ "$count" != 1 ]; then
        printf '%s\n' "Expected a depth-one checkout: $checkout" >&2
        exit 1
    fi
done
west list -f '{name} {path} {revision}'
