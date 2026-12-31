#include "storage.h"
#include <stdio.h>
#include <string.h>

#define CHECK(expr) do { if (!(expr)) { printf("FAIL line %d\n", __LINE__); return 1; } } while (0)
#define START(n, ...) CHECK(LZ_VM_INIT(n).status == BVM_OK);
#define STOP(n, ...) CHECK(bvm_vm_deinit(LZ_VM_GET(n)) == BVM_OK);
#define REPORT(n, ...) printf(#n " total=%u base=%u workspace=%u\n",        \
                              (unsigned)sizeof(n), (unsigned)sizeof(n.base), \
                              (unsigned)sizeof(n.cells));

static bool reject(lz_vm *vm, const lz_behavior *candidate, enum bvm_package_admission reason)
{
    const struct bvm_vm_load_result r = bvm_vm_load(vm, candidate);
    return r.status == BVM_ERR_ADMISSION && r.admission == reason;
}

int main(void)
{
    LZ_MACHINES(REPORT)
    LZ_MACHINES(START)
    lz_vm *vm = LZ_VM_GET(automatic);
    uint32_t result;
    CHECK(LZ_VM_RUN(permanent, 4, &result) == BVM_OK && result == 4);
    CHECK(bvm_vm_load(LZ_VM_GET(permanent), &compute_image).status == BVM_ERR_SEALED);
    CHECK(LZ_VM_RUN(waiting, 1, &result) == BVM_ERR_NO_PROGRAM);
    CHECK(LZ_VM_RUN(automatic, 2, &result) == BVM_OK && result == 2);
    CHECK(LZ_VM_RUN(manual, 9, &result) == BVM_OK && result == 9);

    /* All embedded transitions, including reload from disjoint image bytes. */
    const lz_behavior *known[] = {&accumulate_image, &stateful_image, &compute_image};
    uint8_t copy[sizeof(stateful_bytes)];
    for (size_t i = 0; i < 3; ++i) {
        CHECK(known[i]->size <= sizeof(copy));
        for (size_t j = 0; j < 3; ++j) {
            memcpy(copy, known[i]->bytes, known[i]->size);
            const lz_behavior from = {copy, known[i]->size};
            CHECK(bvm_vm_load(vm, &from).status == BVM_OK);
            CHECK(bvm_vm_load(vm, known[j]).status == BVM_OK);
        }
    }

    /* Fail late, after scratch and the inactive bank have been written.
     * A new import order would change multiply into add if banks leaked. */
    CHECK(bvm_vm_load(vm, &stateful_image).status == BVM_OK);
    uint8_t bad[sizeof(compute_bytes)];
    memcpy(bad, compute_bytes, sizeof(bad));
    bad[58]++; /* Valid descriptor fingerprint, wrong fuel claim. */
    const lz_behavior invalid = {bad, sizeof(bad)};
    CHECK(bvm_vm_push_u32(vm, 3) == BVM_OK);
    CHECK(reject(vm, &invalid, BVM_PACKAGE_FUEL_CLAIM));
    CHECK(bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_OK);
    CHECK(reject(vm, &invalid, BVM_PACKAGE_FUEL_CLAIM));
    CHECK(bvm_vm_pop_u32(vm, &result) == BVM_OK && result == 3);
    CHECK(reject(vm, &excessive_image, BVM_PACKAGE_DATA_CAPACITY));
    CHECK(LZ_VM_RUN(automatic, 5, &result) == BVM_OK && result == 15);

    /* Worst known transition: all nine live cells, then 166 scratch bytes. */
    CHECK(bvm_vm_load(vm, &compute_image).status == BVM_OK);
    CHECK(LZ_VM_RUN(automatic, 2, &result) == BVM_OK && result == 14);
    CHECK(bvm_vm_load(vm, &accumulate_image).status == BVM_OK);
    CHECK(LZ_VM_RUN(automatic, 1, &result) == BVM_OK && result == 1);

#ifdef POOLED
    /* Held-out package: more state than any embedded behavior. It fits by
     * itself, but leaves too little space to verify compute on automatic. */
    CHECK(bvm_vm_load(vm, &future_image).status == BVM_OK);
    CHECK(LZ_VM_RUN(automatic, 7, &result) == BVM_OK && result == 7);
    CHECK(reject(vm, &compute_image, BVM_PACKAGE_VERIFY_SCRATCH));
    CHECK(LZ_VM_RUN(automatic, 4, &result) == BVM_OK && result == 11);
    CHECK(bvm_vm_load(vm, &accumulate_image).status == BVM_OK);
    CHECK(bvm_vm_load(LZ_VM_GET(manual), &future_image).status == BVM_OK);
    CHECK(LZ_VM_RUN(manual, 8, &result) == BVM_OK && result == 8);
    CHECK(bvm_vm_load(LZ_VM_GET(manual), &compute_image).status == BVM_OK);
    CHECK(LZ_VM_RUN(manual, 2, &result) == BVM_OK && result == 14);
    CHECK(bvm_vm_load(LZ_VM_GET(manual), &large_image).status == BVM_OK);
    CHECK(LZ_VM_RUN(manual, 7, &result) == BVM_OK && result == 7);
    CHECK(reject(LZ_VM_GET(manual), &compute_image, BVM_PACKAGE_VERIFY_SCRATCH));
    CHECK(LZ_VM_RUN(manual, 4, &result) == BVM_OK && result == 11);
    CHECK(bvm_vm_load(LZ_VM_GET(waiting), &future_image).status == BVM_OK);
    CHECK(LZ_VM_RUN(waiting, 3, &result) == BVM_OK && result == 3);
#else
    CHECK(reject(vm, &future_image, BVM_PACKAGE_DATA_CAPACITY));
    CHECK(reject(LZ_VM_GET(manual), &future_image, BVM_PACKAGE_DATA_CAPACITY));
    CHECK(bvm_vm_load(LZ_VM_GET(waiting), &compute_image).status == BVM_OK);
#endif
    CHECK(LZ_VM_RUN(permanent, 1, &result) == BVM_OK && result == 5);
    LZ_MACHINES(STOP)
    puts("PASS memory");
    return 0;
}
