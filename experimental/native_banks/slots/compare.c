/* Identical firmware objects and scalar std operations, two access paths. */
#include "bvm_std.h"
#include "bvm_vm.h"
#include "workload.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define CHECK(condition) do { if (!(condition)) { \
    fprintf(stderr, "line %d: %s\n", __LINE__, #condition); exit(1); \
} } while (0)

/* This harness provisions exactly one VM and serializes all calls. */
static struct storage objects;
static uint8_t initialized[REGISTER_COUNT];
static uint32_t limit;
static bool alarm;
static uint8_t duty;
static const uint8_t words[] = {BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32};
static const uint8_t comparison[] = {BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_BOOL};

#if UNIFIED
#define FIELD(id, type, i, member, lane) \
    {id, REGISTER, {.word = &objects.type[i].member}, &initialized[lane]},
static const struct field fields[] = {
    {10, LIMIT, {.limit = &limit}, NULL},
    {12, ALARM, {.alarm = &alarm}, NULL},
    {14, DUTY, {.duty = &duty}, NULL},
    REGISTERS(FIELD)
};
#define ACCESS_ERROR BVM_ERR_DATA
#else
#define ACCESS_ERROR BVM_ERR_NATIVE_FAULT
#define ACCESSORS(id, type, i, member, lane)                                      \
    static int init_##type##i(struct bvm_native_stack *frame, void *user)           \
    {                                                                               \
        struct type *object = user;                                                 \
        if (!bvm_native_pop(frame, &object->member)) return -1;                     \
        initialized[lane] = 1;                                                      \
        return 0;                                                                   \
    }                                                                               \
    static int read_##type##i(struct bvm_native_stack *frame, void *user)           \
    {                                                                               \
        const struct type *object = user;                                           \
        if (!initialized[lane]) return -1;                                          \
        return bvm_native_push(frame, object->member) ? 1 : -1;                      \
    }
REGISTERS(ACCESSORS)

static int read_limit(struct bvm_native_stack *frame, void *user)
{
    return bvm_native_push(frame, *(const uint32_t *)user) ? 1 : -1;
}

static int write_alarm(struct bvm_native_stack *frame, void *user)
{
    uint32_t value;
    if (!bvm_native_pop(frame, &value) || value > 1u) return -1;
    *(bool *)user = value != 0;
    return 0;
}

static int write_duty(struct bvm_native_stack *frame, void *user)
{
    uint32_t value;
    if (!bvm_native_pop(frame, &value) || value > UINT8_MAX) return -1;
    *(uint8_t *)user = (uint8_t)value;
    return 0;
}

static int read_duty(struct bvm_native_stack *frame, void *user)
{
    return bvm_native_push(frame, *(const uint8_t *)user) ? 1 : -1;
}

static const uint8_t boolean[] = {BVM_LITERAL_BOOL};
#define GRANT(id, type, i, member, lane)                                            \
    {id, BVM_NATIVE_NONBLOCKING, {1, 0, words}, init_##type##i, &objects.type[i]},  \
    {id + 1, BVM_NATIVE_NONBLOCKING, {0, 1, words}, read_##type##i, &objects.type[i]},
#endif

static const struct bvm_native_authority natives[] = {
#if !UNIFIED
    {10, BVM_NATIVE_NONBLOCKING, {0, 1, words}, read_limit, &limit},
    {12, BVM_NATIVE_NONBLOCKING, {1, 0, boolean}, write_alarm, &alarm},
    {14, BVM_NATIVE_NONBLOCKING, {1, 0, words}, write_duty, &duty},
    {15, BVM_NATIVE_NONBLOCKING, {0, 1, words}, read_duty, &duty},
    REGISTERS(GRANT)
#endif
    {0x53544411, BVM_NATIVE_INLINE_SAFE, {2, 1, words}, bvm_std_u32_add, NULL},
    {0x53544419, BVM_NATIVE_INLINE_SAFE, {2, 1, comparison}, bvm_std_u32_gt, NULL},
};

static struct bvm_vm vm;
#define LOAD(bytes, reason) load((bytes), sizeof(bytes), (reason))
static void load(const uint8_t *bytes, size_t size, enum bvm_package_admission reason)
{
    const struct bvm_behavior_image image = {bytes, size};
    struct bvm_vm_load_result result = bvm_vm_load(&vm, &image);
    CHECK(result.status == (reason == BVM_PACKAGE_ACCEPT ? BVM_OK : BVM_ERR_ADMISSION));
    CHECK(result.admission == reason);
}

static void run(uint32_t input, enum bvm_status status, uint32_t expected)
{
    uint32_t output;
    memset(initialized, 0, sizeof(initialized));
    CHECK(bvm_vm_push_u32(&vm, input) == BVM_OK);
    CHECK(bvm_vm_run(&vm, BVM_CALL_THREAD) == status);
    if (status == BVM_OK) {
        CHECK(bvm_vm_pop_u32(&vm, &output) == BVM_OK && output == expected);
    } else {
        CHECK(bvm_vm_pop_u32(&vm, &output) == BVM_ERR_NO_RESULT);
    }
}

static void check_replacement(void)
{
    LOAD(reuse, BVM_PACKAGE_ACCEPT);
    run(42, BVM_OK, 42);
    LOAD(three, BVM_PACKAGE_ACCEPT);
    run(10, BVM_OK, 40);
    LOAD(four, BVM_PACKAGE_INTERFACE);
    run(11, BVM_OK, 41);
    LOAD(stale, BVM_PACKAGE_ACCEPT);
    run(10, ACCESS_ERROR, 0);
    LOAD(overflow, BVM_PACKAGE_ACCEPT);
    run(255, BVM_OK, 255);
    run(256, ACCESS_ERROR, 0);
    CHECK(duty == 255);
    LOAD(control, BVM_PACKAGE_ACCEPT);
    limit = 60;
    run(75, BVM_OK, 90);
    CHECK(alarm && duty == 90 && objects.sample[0].humidity == 75);
#if UNIFIED
    LOAD(denied, BVM_PACKAGE_CAPABILITY);
    uint8_t invalid[sizeof(control)];
    memcpy(invalid, control, sizeof(control));
    invalid[0] = 0;
    LOAD(invalid, BVM_PACKAGE_FORMAT);
    invalid[0] = 'L';
    invalid[5] = 10; /* Repeated import. */
    LOAD(invalid, BVM_PACKAGE_FORMAT);
    invalid[5] = 12;
    invalid[4] = 12; /* Map a u32 slot onto a bool. */
    LOAD(invalid, BVM_PACKAGE_INTERFACE);
#else
    LOAD(denied, BVM_PACKAGE_INTERFACE);
#endif
    CHECK(limit == 60 && alarm && duty == 90);
    limit = 75;
    run(75, BVM_OK, 0);
    CHECK(!alarm && duty == 0);
}

static double elapsed(clock_t start, uint32_t iterations)
{
    const clock_t end = clock();
    CHECK(start != (clock_t)-1 && end > start);
    return (double)(end - start) * 1e9 / CLOCKS_PER_SEC / iterations;
}

int main(void)
{
    const struct bvm_native_authority *bindings[2][UNIFIED ? 1 : 9];
    uint32_t stack[8], data[8];
    uint8_t scratch[1024];
    const struct bvm_vm_config config = {
        .interface_id = INTERFACE_ID, .signature = {1, 1, words},
        .natives = natives, .native_count = sizeof(natives) / sizeof(natives[0]),
        .stack = stack, .stack_capacity = 8, .data = data, .data_capacity = 8,
        .bindings = {bindings[0], bindings[1]}, .binding_capacity = UNIFIED ? 1 : 9,
        .scratch = scratch, .scratch_size = sizeof(scratch),
        .fuel_ceiling = 128, .package_limit = 512,
#if UNIFIED
        .fields = fields, .field_count = sizeof(fields) / sizeof(fields[0]),
#endif
    };
    CHECK(bvm_vm_init(&vm, &config, NULL).status == BVM_OK);
    check_replacement();
    const uint32_t iterations = 300000;
    LOAD(measure, BVM_PACKAGE_ACCEPT);
    clock_t start = clock();
    for (uint32_t i = 0; i < iterations; ++i) run(i, BVM_OK, i + 7u);
    double bank_time = elapsed(start, iterations);
    LOAD(control, BVM_PACKAGE_ACCEPT);
    start = clock();
    for (uint32_t i = 0; i < iterations; ++i) run(i % 100u, BVM_OK, i % 100u > 75u ? 90u : 0u);
    double mixed_time = elapsed(start, iterations);
    LOAD(scalar, BVM_PACKAGE_ACCEPT);
    start = clock();
    for (uint32_t i = 0; i < iterations; ++i) run(i, BVM_OK, i + i);
    double scalar_time = elapsed(start, iterations);
    const uint32_t replacements = 10000;
    start = clock();
    for (uint32_t i = 0; i < replacements; ++i) {
        LOAD(measure, BVM_PACKAGE_ACCEPT);
        LOAD(tune, BVM_PACKAGE_ACCEPT);
    }
    double load_time = elapsed(start, replacements * 2u);
    run(10, BVM_OK, 22);
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
    size_t descriptors = sizeof(natives);
#if UNIFIED
    descriptors += sizeof(fields);
#endif
    printf("authority=%zu vm=%zu config=%zu bindings=%zu measure=%zu control=%zu scalar=%zu\n",
           descriptors, sizeof(vm), sizeof(config), sizeof(bindings), sizeof(measure),
           sizeof(control), sizeof(scalar));
    printf("%.1f %.1f %.1f %.1f\n", bank_time, mixed_time, scalar_time, load_time);
    return 0;
}
