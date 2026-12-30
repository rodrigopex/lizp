#include "board_api.h"
#include "lz_vms.h"

#include <stdio.h>

#define CHECK(condition) do { if (!(condition)) { \
    fprintf(stderr, "line %d: %s\n", __LINE__, #condition); return 1; \
} } while (0)

uint32_t board_adjust_reading(void *user, uint32_t reading)
{
    (void)user;
    return reading + UINT32_C(2);
}

static size_t read_package(const char *path, uint8_t *bytes, size_t capacity)
{
    FILE *file = fopen(path, "rb");
    if (file == NULL) {
        return 0u;
    }
    const size_t size = fread(bytes, 1u, capacity, file);
    const bool complete = (size < capacity || fgetc(file) == EOF) && feof(file) && !ferror(file);
    return fclose(file) == 0 && complete ? size : 0u;
}

static bool run_check(struct bvm_vm *vm, uint32_t expected)
{
    uint32_t value;
    return bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_OK &&
           bvm_vm_pop_u32(vm, &value) == BVM_OK && value == expected;
}

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "usage: %s replacement.bvmp rejected.bvmp\n", argv[0]);
        return 1;
    }
    uint8_t replacement[1024], ungranted[1024];
    const size_t replacement_size = read_package(argv[1], replacement, sizeof(replacement));
    const size_t ungranted_size = read_package(argv[2], ungranted, sizeof(ungranted));
    CHECK(replacement_size != 0u && replacement_size == ungranted_size);
    struct bvm_vm *vm = LZ_VM_GET(monitor);
    CHECK(bvm_init(vm).status == BVM_OK);
    CHECK(bvm_vm_push_u32(vm, 3u) == BVM_OK);
    CHECK(run_check(vm, 15u));
    CHECK(bvm_vm_push_u32(vm, 3u) == BVM_OK);
    CHECK(run_check(vm, 20u));

    const struct bvm_behavior_image candidate = {replacement, replacement_size};
    CHECK(bvm_vm_load(vm, &candidate).status == BVM_OK);
    CHECK(bvm_vm_push_u32(vm, 3u) == BVM_OK);
    CHECK(run_check(vm, 105u)); /* Successful replacement starts fresh state. */

    CHECK(bvm_vm_push_u32(vm, 3u) == BVM_OK);
    const struct bvm_behavior_image bad = {ungranted, ungranted_size};
    const struct bvm_vm_load_result rejected = bvm_vm_load(vm, &bad);
    CHECK(rejected.status == BVM_ERR_ADMISSION);
    CHECK(rejected.admission == BVM_PACKAGE_INTERFACE);
    CHECK(run_check(vm, 110u)); /* Rejection preserves the program, state and staged input. */
    CHECK(bvm_vm_deinit(vm) == BVM_OK);
    puts("preload: 15, 20; replacement: 105; rejected ungranted native; continued: 110");
    return 0;
}
