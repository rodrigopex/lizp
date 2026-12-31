#include "board_api.h"
#include "bvm_machine_native_sample.h"
#include "lz_vms.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(test) do { \
    if (!(test)) { \
        fprintf(stderr, "native locations: check failed at line %d: %s\n", __LINE__, #test); \
        exit(EXIT_FAILURE); \
    } \
} while (0)

static bool native_fault;

int probe_check(struct bvm_native_stack *stack, void *user)
{
    (void)user;
    uint32_t cell;
    struct bvm_vm *vm = LZ_VM_GET(native_sample);
    /* A rejected reentry must not replace or clear the running frame. */
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_THREAD, NULL, 0u, NULL, NULL, false, NULL)
          == BVM_ERR_BUSY);
    CHECK(bvm_vm_load(vm, NULL).status == BVM_ERR_BUSY);
    CHECK(bvm_vm_deinit(vm) == BVM_ERR_BUSY);
    CHECK(bvm_init(vm).status == BVM_ERR_BUSY);
    if (native_fault || !bvm_native_pop(stack, &cell) || !bvm_native_push(stack, cell)) {
        return -1;
    }
    return 1;
}

static struct bvm_behavior_image read_image(const char *path, uint8_t *bytes, size_t capacity)
{
    FILE *fp = fopen(path, "rb");
    CHECK(fp != NULL);
    const size_t size = fread(bytes, 1u, capacity, fp);
    CHECK(feof(fp) && !ferror(fp));
    CHECK(fclose(fp) == 0);
    return (struct bvm_behavior_image){bytes, size};
}

static struct measurement source(void)
{
    return (struct measurement){.current = {.count = 12u, .offset = INT32_MIN, .private_tag = 41u},
                                .board_only = 42u};
}

static struct measurement destination(void)
{
    return (struct measurement){.current = {.count = 9u, .private_tag = 43u},
                                .reference = {.count = 5u}, .board_only = 44u};
}

static uint32_t run(const struct measurement *src, struct measurement *dst,
                    uint32_t sequence, uint16_t count)
{
    uint32_t value = UINT32_MAX;
    /* These two read-only spans overlap: mirror is embedded inside src. */
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_THREAD, src, 3u, dst, &src->current,
                                           true, &value) == BVM_OK);
    CHECK(dst->current.count == count && dst->current.enabled);
    CHECK(dst->current.offset == INT32_MIN && dst->current.sequence == sequence);
    CHECK(dst->current.private_tag == 43u && dst->reference.count == 5u && dst->board_only == 44u);
    CHECK(src->current.count == 12u && src->current.offset == INT32_MIN &&
          src->current.private_tag == 41u && src->board_only == 42u);
    CHECK(value == (uint32_t)count + 12u);
    return value;
}

static void preflight(struct bvm_vm *vm, const struct measurement *src, struct measurement *dst)
{
    uint32_t value = 999u;
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_OTHER, src, 3u, dst, &src->current,
          true, &value) == BVM_ERR_CONTEXT);
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_THREAD, src, 3u, dst, &src->current,
          true, NULL) == BVM_ERR_ARGUMENT);
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_THREAD, NULL, 3u, dst, &src->current,
          true, &value) == BVM_ERR_ARGUMENT);
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_THREAD, src, 3u, NULL, &src->current,
          true, &value) == BVM_ERR_ARGUMENT);
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_THREAD, dst, 3u, dst, &src->current,
          true, &value) == BVM_ERR_LOAN_OVERLAP);
    /* Not just pointer equality: current is at a nonzero offset in layout B. */
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_THREAD, src, 3u, dst, &dst->current,
          true, &value) == BVM_ERR_LOAN_OVERLAP);
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_THREAD, src, 3u, dst, &src->current,
          true, &dst->current.sequence) == BVM_ERR_LOAN_OVERLAP);

    struct bvm_object_loan objects[] = {
        {10u, BVM_LOCATION_READ, {.read = src}},
        {10u, BVM_LOCATION_RW, {.write = dst}},
        {20u, BVM_LOCATION_READ, {.read = &src->current}},
    };
    const struct bvm_signature sig = bvm_machine_native_sample_signature;
    const uint32_t args[] = {3u, 1u};
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, sig, args, &value) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_push_u32(vm, 3u) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_invoke_locations(vm, BVM_CALL_THREAD, sig, args, objects, 2u, &value)
          == BVM_ERR_INPUT_COUNT);
    CHECK(bvm_vm_invoke_locations(vm, BVM_CALL_THREAD, sig, args, NULL, 3u, &value)
          == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_invoke_locations(vm, BVM_CALL_THREAD, sig, (uint32_t[]){3u, 2u}, objects, 3u, &value)
          == BVM_ERR_INPUT_TYPE);
    objects[0].type_id = 20u;
    CHECK(bvm_vm_invoke_locations(vm, BVM_CALL_THREAD, sig, args, objects, 3u, &value)
          == BVM_ERR_INPUT_TYPE);
    objects[0].type_id = 10u;
    objects[1].rights = BVM_LOCATION_READ;
    objects[1].object.read = dst;
    CHECK(bvm_vm_invoke_locations(vm, BVM_CALL_THREAD, sig, args, objects, 3u, &value)
          == BVM_ERR_INPUT_TYPE);
    CHECK(value == 999u && dst->current.count == 9u && dst->current.sequence == 0u);
}

static const void *read_count(const void *obj)
{
    return &((const struct metrics *)obj)->count;
}

static void arity_boundary(const char *valid_path, const char *excess_path)
{
    const struct bvm_object_parameter param = {100u, 20u, 0u, BVM_LOCATION_READ};
    struct bvm_location_member member = {1u, 0u, BVM_LOCATION_U16, BVM_LOCATION_READ, read_count, NULL, 0, 0};
    const struct bvm_location_type type = {20u, sizeof(struct metrics), 1u, &member};
    const struct bvm_location_config locations = {
        .types = &type, .objects = &param, .type_count = 1u, .object_count = 1u,
    };
    enum { SCALARS = 254 };
    uint8_t types[SCALARS], scratch[6], valid[2048], excess[2048];
    uint32_t data[SCALARS], args[SCALARS] = {0};
    memset(types, BVM_LITERAL_U32, sizeof(types));
    const struct bvm_vm_config config = {
        .interface_id = 9402u, .signature = {SCALARS, 0u, types}, .fuel_ceiling = 1u,
        .package_limit = sizeof(valid), .data = data, .data_capacity = SCALARS,
        .scratch = scratch, .scratch_size = sizeof(scratch), .locations = &locations,
    };
    struct bvm_vm vm = {0};
    const struct bvm_behavior_image preload = read_image(valid_path, valid, sizeof(valid));
    member.rights = 7u;
    CHECK(bvm_vm_init_locations(&vm, &config, &preload).status == BVM_ERR_ARGUMENT);
    member.rights = BVM_LOCATION_READ;
    CHECK(bvm_vm_init_locations(&vm, &config, &preload).status == BVM_OK);
    const struct bvm_behavior_image too_many = read_image(excess_path, excess, sizeof(excess));
    const struct bvm_vm_load_result rejected = bvm_vm_load(&vm, &too_many);
    CHECK(rejected.status == BVM_ERR_ADMISSION && rejected.admission == BVM_PACKAGE_FORMAT);
    const struct metrics object = {0};
    const struct bvm_object_loan loan = {20u, BVM_LOCATION_READ, {.read = &object}};
    CHECK(bvm_vm_invoke_locations(&vm, BVM_CALL_THREAD, config.signature, args, &loan, 1u, NULL) == BVM_OK);
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
}

int main(int argc, char **argv)
{
    CHECK(argc >= 2);
    if (strcmp(argv[1], "--arity") == 0) {
        CHECK(argc == 4);
        arity_boundary(argv[2], argv[3]);
        return EXIT_SUCCESS;
    }
    struct bvm_vm *vm = LZ_VM_GET(native_sample);
    CHECK(bvm_init(vm).status == BVM_OK);
    const struct measurement src = source();
    struct measurement dst = destination();
    preflight(vm, &src, &dst);
    printf("layout: %zu %zu\n", offsetof(struct measurement, current), offsetof(struct metrics, count));
    printf("factory: %" PRIu32 "\n", run(&src, &dst, 1u, 15u));

    uint32_t value = 999u;
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_THREAD, &src, UINT16_MAX - 12u, &dst,
          &src.current, false, &value) == BVM_OK);
    CHECK(value == UINT16_MAX + UINT32_C(12) && dst.current.count == UINT16_MAX && !dst.current.enabled);
    value = 999u;
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_THREAD, &src, UINT16_MAX - 11u, &dst,
          &src.current, true, &value) == BVM_ERR_LOCATION_RANGE);
    CHECK(value == 999u && dst.current.count == UINT16_MAX && dst.current.sequence == 3u);
    native_fault = true;
    CHECK(bvm_machine_native_sample_invoke(BVM_CALL_THREAD, &src, 2u, &dst,
          &src.current, true, &value) == BVM_ERR_NATIVE_FAULT);
    CHECK(value == 999u && dst.current.count == 14u && dst.current.sequence == 4u);
    native_fault = false;
    struct measurement other = destination();
    CHECK(run(&src, &other, 5u, 15u) == 27u);
    CHECK(dst.current.count == 14u);

    uint8_t next[1025], rejected[1025];
    const struct bvm_behavior_image replacement = read_image(argv[1], next, sizeof(next));
    CHECK(bvm_vm_load(vm, &replacement).status == BVM_OK);
    printf("replacement: %" PRIu32 "\n", run(&src, &dst, 101u, 20u));
    for (int i = 2; i < argc; ++i) {
        const struct bvm_behavior_image image = read_image(argv[i], rejected, sizeof(rejected));
        const struct bvm_vm_load_result result = bvm_vm_load(vm, &image);
        CHECK(result.status == BVM_ERR_ADMISSION);
        printf("rejection: %d\n", (int)result.admission);
        CHECK(run(&src, &dst, 100u + (uint32_t)i, 20u) == 32u);
    }
    CHECK(bvm_vm_deinit(vm) == BVM_OK);
    CHECK(bvm_init(vm).status == BVM_OK);
    CHECK(run(&src, &dst, 1u, 15u) == 27u);
    CHECK(bvm_vm_deinit(vm) == BVM_OK);
    return EXIT_SUCCESS;
}
