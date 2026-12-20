# Performance study — closed

Read the [results](tests/benchmarks/RESULTS.md) first. They describe the
measured builds, not a timing guarantee for v0.1.0. The
[study plan](BVM_PERFORMANCE_PLAN.md) records the individual trials.

## Reconstruct the study

The files here are an overlay on the original Git revision. The workloads
and probes retain their original relative paths. `runtime.patch` captures
the matching changes to shared code, including the now-retired opcodes,
verifier branches, host generators and build switches. Do **not** apply it
to an active checkout. In a clone with the base commit available, run
from the project root with Git, tar, `patch` and the host prerequisites:

```sh
set -eu
mkdir -p build
study=$(mktemp -d "$PWD/build/study.XXXXXX")
git archive afb433513a78ebe06ae8729297bf1c683f0bb94f > "$study/base.tar"
tar -xf "$study/base.tar" -C "$study"
cp -R experimental/performance/. "$study/"
cd "$study"
patch -p1 < runtime.patch
cmake -S . -B build/control -DCMAKE_BUILD_TYPE=Release -DBVM_ADD_EXPERIMENT_TESTS=ON
cmake --build build/control
ctest --test-dir build/control --output-on-failure
python3 -B -m unittest discover -s frontends/lizp/tests
sh samples/host/heavy/run.sh
```

Use that directory as the root for the original instructions, including
the [debounce replay](tests/benchmarks/debounce/README.md) with Lua.
The overlay does not include the SDK, Zephyr workspace, Lua, firmware or
measurement logs. Hardware collectors replace board firmware; they are
never part of normal verification.
