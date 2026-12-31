/* One executable per layout. No new bytecode operations or object addresses
 * in the package: each authorized operation names one type and one lane. */
#include "bvm_std.h"
#include "bvm_vm.h"
#include "layout.h"

#include <stdio.h>
#include <string.h>
#include <time.h>

struct registers {
    struct storage objects;
    uint8_t active[SLOT_COUNT];
};

/* A typed store starts the member lifetime. Never read through an inactive
 * union member, even if a package bypasses the experimental frontend. */
#define ACCESSORS(id, type, index, path, field, lane, tag)                          \
    static int init_##type##index(struct bvm_native_stack *frame, void *user)       \
    {                                                                               \
        struct registers *r = user;                                                 \
        uint32_t value;                                                             \
        if (!bvm_native_pop(frame, &value)) return -1;                               \
        r->objects.path = (struct type){.field = value};                            \
        r->active[lane] = tag;                                                      \
        return 0;                                                                   \
    }                                                                               \
    static int read_##type##index(struct bvm_native_stack *frame, void *user)       \
    {                                                                               \
        const struct registers *r = user;                                           \
        if (r->active[lane] != tag) return -1;                                      \
        const struct type *object = &r->objects.path;                               \
        return bvm_native_push(frame, object->field) ? 1 : -1;                      \
    }
SLOTS(ACCESSORS)

static const uint8_t words[] = {BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32};
#define GRANT(id, type, index, path, field, lane, tag)                              \
    {id, BVM_NATIVE_NONBLOCKING, {1, 0, words}, init_##type##index, &regs},         \
    {id + 1, BVM_NATIVE_NONBLOCKING, {0, 1, words}, read_##type##index, &regs},

#define CHECK(test) do {                                                            \
    if (!(test)) {                                                                  \
        fprintf(stderr, "line %d: %s failed\n", __LINE__, #test);                   \
        return 1;                                                                   \
    }                                                                               \
} while (0)

static bool load(struct bvm_vm *vm, const uint8_t *bytes, size_t size, bool accept)
{
    const struct bvm_behavior_image image = {bytes, size};
    struct bvm_vm_load_result result = bvm_vm_load(vm, &image);
    if (accept) return result.status == BVM_OK;
    return result.status == BVM_ERR_ADMISSION && result.admission == BVM_PACKAGE_INTERFACE;
}

static bool run(struct bvm_vm *vm, struct registers *regs, uint32_t input,
                enum bvm_status expected, uint32_t result)
{
    memset(regs->active, 0, sizeof(regs->active));
    if (bvm_vm_push_u32(vm, input) != BVM_OK ||
        bvm_vm_run(vm, BVM_CALL_THREAD) != expected) return false;
    uint32_t output;
    enum bvm_status status = bvm_vm_pop_u32(vm, &output);
    if (expected != BVM_OK) return status == BVM_ERR_NO_RESULT;
    return status == BVM_OK && output == result;
}

int main(int argc, char **argv)
{
    CHECK(argc == 2);
    const bool fits = strcmp(argv[1], "accept") == 0;
    static struct registers regs;
    static const struct bvm_native_authority natives[] = {
        SLOTS(GRANT)
        {0x53544411, BVM_NATIVE_INLINE_SAFE, {2, 1, words}, bvm_std_u32_add, NULL},
    };
    /* The largest candidate imports eight object operations plus u32 add.
     * Keep the VM bounds identical so rejection isolates the missing slot. */
    const struct bvm_native_authority *bindings[2][9];
    uint32_t stack[8], data[8];
    uint8_t scratch[1024];
    const struct bvm_vm_config config = {
        .interface_id = INTERFACE_ID, .signature = {1, 1, words},
        .natives = natives, .native_count = sizeof(natives) / sizeof(natives[0]),
        .stack = stack, .stack_capacity = 8, .data = data, .data_capacity = 8,
        .bindings = {bindings[0], bindings[1]}, .binding_capacity = 9,
        .scratch = scratch, .scratch_size = sizeof(scratch),
        .fuel_ceiling = 128, .package_limit = 512,
    };
    struct bvm_vm vm = {0};
    CHECK(bvm_vm_init(&vm, &config, NULL).status == BVM_OK);
    CHECK(load(&vm, measure, sizeof(measure), true));
    CHECK(run(&vm, &regs, 10, BVM_OK, 17));
    CHECK(load(&vm, tune, sizeof(tune), true));
    CHECK(run(&vm, &regs, 10, BVM_OK, 22));
    CHECK(load(&vm, transmit, sizeof(transmit), true));
    CHECK(run(&vm, &regs, 10, BVM_OK, 18));
    CHECK(load(&vm, reuse, sizeof(reuse), true));
    CHECK(run(&vm, &regs, 10, BVM_OK, 10));
    CHECK(load(&vm, three, sizeof(three), fits));
    CHECK(run(&vm, &regs, 11, BVM_OK, fits ? 41u : 11u));
    CHECK(load(&vm, four, sizeof(four), false));
    CHECK(run(&vm, &regs, 12, BVM_OK, fits ? 42u : 12u));
    CHECK(load(&vm, stale, sizeof(stale), true));
    CHECK(run(&vm, &regs, 10, BVM_ERR_NATIVE_FAULT, 0));
    CHECK(load(&vm, wrong, sizeof(wrong), true));
    CHECK(run(&vm, &regs, 10, BVM_ERR_NATIVE_FAULT, 0));

    CHECK(load(&vm, measure, sizeof(measure), true));
    const clock_t start = clock();
    const uint32_t iterations = 200000;
    for (uint32_t i = 0; i < iterations; ++i) {
        CHECK(run(&vm, &regs, i, BVM_OK, i + 7u));
    }
    const clock_t end = clock();
    CHECK(start != (clock_t)-1 && end > start);
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
    printf("storage=%zu B with-tags=%zu B authority=%zu B natives=%u "
           "three=%s four=rejected measure=%.1f ns/run\n",
           sizeof(regs.objects), sizeof(regs), sizeof(natives), (unsigned)config.native_count,
           fits ? "accepted" : "rejected",
           (double)(end - start) * 1e9 / CLOCKS_PER_SEC / iterations);
    return 0;
}
