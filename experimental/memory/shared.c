#include "storage.h"
#include "transition.h"
#include <stdio.h>
#include <string.h>
#ifndef TARGET_ARM
#include <pthread.h>
#endif

#define CHECK(expr) do { if (!(expr)) { printf("FAIL line %d\n", __LINE__); return 1; } } while (0)
#define START(n, ...) CHECK(LZ_VM_INIT(n).status == BVM_OK);
#define STOP(n, ...) CHECK(bvm_vm_deinit(LZ_VM_GET(n)) == BVM_OK);
#define REPORT(n, ...) printf(#n " total=%u base=%u workspace=%u\n",        \
                              (unsigned)sizeof(n), (unsigned)sizeof(n.base), \
                              (unsigned)sizeof(n.cells));
#define RUN(n, input, expected) CHECK(LZ_VM_RUN(n, input, &out) == BVM_OK && out == (expected))

static bool rejected(struct lz_transition r, enum bvm_package_admission reason)
{
    return r.outcome == LZ_UNCHANGED && r.load.status == BVM_ERR_ADMISSION &&
           r.load.admission == reason;
}

static int contender(void)
{
    uint32_t out;
    CHECK(LZ_VM_LOAD(automatic, &compute_image).load.status == BVM_ERR_BUSY);
    CHECK(LZ_VM_FORCE_LOAD(manual, &deep_image).load.status == BVM_ERR_BUSY);
    CHECK(LZ_VM_INIT(waiting).status == BVM_ERR_BUSY);
    CHECK(!acquire_workspace());
    RUN(permanent, 7, 7);
    return 0;
}

#ifndef TARGET_ARM
static void *thread_main(void *arg)
{
    *(int *)arg = contender();
    return NULL;
}
#endif

int main(void)
{
    LZ_MACHINES(REPORT)
    printf("shared scratch=%u with lock=%u\n", (unsigned)sizeof(workspace.bytes),
           (unsigned)sizeof(workspace));
    /* The larger private span could admit this preload at boot, but must
     * not hide an insufficient independent recovery reserve. */
    struct bvm_vm_config short_cfg = manual_config;
    short_cfg.scratch_size = 81;
    const struct bvm_vm_provision undersized = {LZ_VM_GET(manual), &short_cfg, &accumulate_image};
    CHECK(lz_init(&undersized).admission == BVM_PACKAGE_VERIFY_SCRATCH);
    LZ_MACHINES(START)
    uint32_t out;
    lz_vm *vm = LZ_VM_GET(manual);
    CHECK(LZ_VM_FORCE_LOAD(permanent, &compute_image).load.status == BVM_ERR_SEALED);
    CHECK(LZ_VM_RESTORE(waiting).load.status == BVM_ERR_ARGUMENT);

    /* Hold the loan as another caller would. A contender never spins or
     * discards the active image. Running an independent VM needs no loan. */
    CHECK(acquire_workspace());
#ifdef TARGET_ARM
    CHECK(contender() == 0);
#else
    pthread_t thread;
    int code = -1;
    CHECK(pthread_create(&thread, NULL, thread_main, &code) == 0);
    CHECK(pthread_join(thread, NULL) == 0 && code == 0);
#endif
    release_workspace();

    /* Preserve live data, bindings and cell zero even after a late failure. */
    CHECK(LZ_VM_LOAD(automatic, &stateful_image).outcome == LZ_INSTALLED);
    const lz_behavior slice = {accumulate_bytes + 1, sizeof(accumulate_bytes) - 1};
    CHECK(LZ_VM_FORCE_LOAD(automatic, &slice).load.status == BVM_ERR_ARGUMENT);
    uint8_t bad[sizeof(compute_bytes)];
    memcpy(bad, compute_bytes, sizeof(bad));
    bad[58]++; /* Invalid fuel claim: decode and verification use scratch. */
    const lz_behavior invalid = {bad, sizeof(bad)};
    CHECK(bvm_vm_push_u32(LZ_VM_GET(automatic), 3) == BVM_OK);
    CHECK(rejected(LZ_VM_FORCE_LOAD(automatic, &invalid), BVM_PACKAGE_FUEL_CLAIM));
    CHECK(bvm_vm_run(LZ_VM_GET(automatic), BVM_CALL_THREAD) == BVM_OK);
    CHECK(rejected(LZ_VM_LOAD(automatic, &invalid), BVM_PACKAGE_FUEL_CLAIM));
    CHECK(bvm_vm_pop_u32(LZ_VM_GET(automatic), &out) == BVM_OK && out == 3);
    RUN(automatic, 5, 15);
    CHECK(LZ_VM_LOAD(automatic, &compute_image).outcome == LZ_INSTALLED);
    RUN(automatic, 2, 14);
    CHECK(LZ_VM_RESTORE(automatic).outcome == LZ_INSTALLED);
    RUN(automatic, 1, 1);

    CHECK(LZ_VM_LOAD(manual, &future_image).outcome == LZ_INSTALLED);
    CHECK(LZ_VM_LOAD(manual, &large_image).outcome == LZ_INSTALLED);
    /* Same transition as the private-pool control. Its idle gap alone is
     * too small; the shared area fits the candidate exactly. */
    RUN(manual, 7, 7);
    CHECK(LZ_VM_LOAD(manual, &compute_image).outcome == LZ_INSTALLED);
    RUN(manual, 2, 14);
    CHECK(LZ_VM_LOAD(manual, &large_image).outcome == LZ_INSTALLED);
    RUN(manual, 7, 7);
    CHECK(acquire_workspace());
    CHECK(LZ_VM_FORCE_LOAD(manual, &deep_image).load.status == BVM_ERR_BUSY);
    release_workspace();
    CHECK(rejected(LZ_VM_LOAD(manual, &deep_image), BVM_PACKAGE_VERIFY_SCRATCH));
    CHECK(rejected(LZ_VM_FORCE_LOAD(manual, &huge_image), BVM_PACKAGE_VERIFY_SCRATCH));
    CHECK(rejected(LZ_VM_FORCE_LOAD(manual, &excessive_image), BVM_PACKAGE_DATA_CAPACITY));
    CHECK(LZ_VM_FORCE_LOAD(manual, &large_image).load.status == BVM_ERR_ARGUMENT);
    RUN(manual, 4, 11);
    /* Returning to the preload requires no eviction, even here. */
    CHECK(LZ_VM_RESTORE(manual).outcome == LZ_INSTALLED);
    RUN(manual, 2, 2);
    CHECK(LZ_VM_LOAD(manual, &large_image).outcome == LZ_INSTALLED);
    CHECK(bvm_vm_push_u32(vm, 99) == BVM_OK);
    struct lz_transition forced = LZ_VM_FORCE_LOAD(manual, &deep_image);
    CHECK(forced.load.status == BVM_OK && forced.outcome == LZ_FORCED);
    CHECK(bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_ERR_INPUT_COUNT);
    RUN(manual, 2, 12);
    CHECK(LZ_VM_RESTORE(manual).outcome == LZ_INSTALLED);
    RUN(manual, 1, 1);

    /* The force retry still verifies. A late failure loses old state, not
     * permission checks. Distinguish recovery from an empty machine. */
    uint8_t broken[sizeof(deep_bytes)];
    memcpy(broken, deep_bytes, sizeof(broken));
    broken[58]++;
    const lz_behavior malformed = {broken, sizeof(broken)};
    CHECK(LZ_VM_LOAD(manual, &large_image).outcome == LZ_INSTALLED);
    RUN(manual, 8, 8);
    CHECK(rejected(LZ_VM_LOAD(manual, &malformed), BVM_PACKAGE_VERIFY_SCRATCH));
    RUN(manual, 1, 9);
    struct lz_transition failure = LZ_VM_FORCE_LOAD(manual, &malformed);
    CHECK(failure.outcome == LZ_RECOVERED && failure.load.status == BVM_ERR_ADMISSION &&
          failure.load.admission == BVM_PACKAGE_FUEL_CLAIM);
    RUN(manual, 1, 1);
    CHECK(LZ_VM_LOAD(waiting, &large_image).outcome == LZ_INSTALLED);
    failure = LZ_VM_FORCE_LOAD(waiting, &malformed);
    CHECK(failure.outcome == LZ_EMPTY && failure.load.admission == BVM_PACKAGE_FUEL_CLAIM);
    CHECK(LZ_VM_RUN(waiting, 1, &out) == BVM_ERR_NO_PROGRAM);
    CHECK(LZ_VM_FORCE_LOAD(waiting, &deep_image).outcome == LZ_INSTALLED);
    RUN(waiting, 3, 18);
    CHECK(LZ_VM_LOAD(waiting, &large_image).outcome == LZ_INSTALLED);
    CHECK(LZ_VM_FORCE_LOAD(waiting, &deep_image).outcome == LZ_FORCED);
    RUN(waiting, 4, 24);
    RUN(automatic, 2, 3);
    RUN(permanent, 1, 8);
    LZ_MACHINES(STOP)
    puts("PASS memory shared: safe, forced, recovered, empty, busy");
    return 0;
}
