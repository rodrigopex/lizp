#include "array_ops.h"
#include "bvm_std.h"
#include "bvm_vm.h"
#include "images.h"
#include "shape.h"

#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define CHECK(test) do { if (!(test)) { \
    fprintf(stderr, "line %d: %s\n", __LINE__, #test); exit(1); \
} } while (0)

/* Single serialized firmware fixture. Descriptors span whole array objects,
 * not pointers into the first row. No base, offset or stride comes from Lizp. */
struct channel {
    unsigned char duty;
    const unsigned char limit;
};
static struct channel channels[4] = {{0, 10}, {0, 20}, {0, 30}, {0, 40}};
static unsigned char samples[8] = {1, 2, 3, 4, 5, 6, 7, 8};
#define COUNT(a) (sizeof(a) / sizeof((a)[0]))
_Static_assert(SAMPLE_COUNT == COUNT(samples), "sample shape mismatch");
_Static_assert(CHANNEL_COUNT == COUNT(channels), "channel shape mismatch");
static struct vector values = {samples, samples, COUNT(samples), 1, 0};
static struct vector duties = {(const unsigned char *)&channels, (unsigned char *)&channels,
                               COUNT(channels), sizeof(struct channel), offsetof(struct channel, duty)};
static struct vector limits = {(const unsigned char *)&channels, NULL, COUNT(channels),
                               sizeof(struct channel), offsetof(struct channel, limit)};

int array_read(struct bvm_native_stack *frame, void *user)
{
    uint32_t index, value;
    return bvm_native_pop(frame, &index) && get_byte(user, index, &value) &&
           bvm_native_push(frame, value) ? 1 : -1;
}

int array_write(struct bvm_native_stack *frame, void *user)
{
    uint32_t index, value;
    return bvm_native_pop(frame, &value) && bvm_native_pop(frame, &index) &&
           put_byte(user, index, value) && bvm_native_push(frame, value) ? 1 : -1;
}

static int check_channel(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t index;
    return bvm_native_pop(frame, &index) && index < COUNT(channels) &&
           bvm_native_push(frame, index) ? 1 : -1;
}

/* 1 = index evaluated once, 12 = index then value, no implicit readback. */
static uint32_t trace;
static int probe_index(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t index;
    trace = trace * 10u + 1u;
    return bvm_native_pop(frame, &index) && bvm_native_push(frame, index) ? 1 : -1;
}

static int probe_value(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    trace = trace * 10u + 2u;
    return bvm_native_push(frame, 55u) ? 1 : -1;
}

static const uint8_t words[] = {BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32};
static const uint8_t comparison[] = {BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_BOOL};
static const struct bvm_native_authority natives[] = {
    {1, BVM_NATIVE_NONBLOCKING, {1, 1, words}, array_read, &values},
    {2, BVM_NATIVE_NONBLOCKING, {2, 1, words}, array_write, &values},
    {3, BVM_NATIVE_NONBLOCKING, {1, 1, words}, array_read, &duties},
    {4, BVM_NATIVE_NONBLOCKING, {2, 1, words}, array_write, &duties},
    {5, BVM_NATIVE_NONBLOCKING, {1, 1, words}, array_read, &limits},
    {6, BVM_NATIVE_NONBLOCKING, {1, 1, words}, check_channel, NULL},
    {7, BVM_NATIVE_NONBLOCKING, {1, 1, words}, probe_index, &trace},
    {8, BVM_NATIVE_NONBLOCKING, {0, 1, words}, probe_value, NULL},
    {0x53544411, BVM_NATIVE_INLINE_SAFE, {2, 1, words}, bvm_std_u32_add, NULL},
    {0x53544417, BVM_NATIVE_INLINE_SAFE, {2, 1, comparison}, bvm_std_u32_lt, NULL},
};
static struct bvm_vm vm;

#define LOAD(image) load(image, sizeof(image), BVM_PACKAGE_ACCEPT)
static void load(const uint8_t *bytes, size_t size, enum bvm_package_admission expected)
{
    const struct bvm_behavior_image image = {bytes, size};
    struct bvm_vm_load_result result = bvm_vm_load(&vm, &image);
    CHECK(result.status == (expected == BVM_PACKAGE_ACCEPT ? BVM_OK : BVM_ERR_ADMISSION));
    CHECK(result.admission == expected);
}

static void run(uint32_t input, enum bvm_status status, uint32_t expected)
{
    uint32_t result;
    trace = 0;
    CHECK(bvm_vm_push_u32(&vm, input) == BVM_OK);
    CHECK(bvm_vm_run(&vm, BVM_CALL_THREAD) == status);
    if (status == BVM_OK) {
        CHECK(bvm_vm_pop_u32(&vm, &result) == BVM_OK && result == expected);
    } else {
        CHECK(bvm_vm_pop_u32(&vm, &result) == BVM_ERR_NO_RESULT);
    }
}

static void check_access(void)
{
    const enum bvm_status fault = INDEXED ? BVM_ERR_DATA : BVM_ERR_NATIVE_FAULT;
    LOAD(fetch);
    run(0, BVM_OK, 1);
    run(7, BVM_OK, 8);
    run(8, fault, 0);
    run(UINT32_MAX, fault, 0);
    LOAD(guarded);
    run(7, BVM_OK, 8);
    run(8, BVM_OK, 999);
    LOAD(ordered);
    run(3, BVM_OK, 55);
    CHECK(trace == 12 && samples[3] == 55);
    LOAD(sequential);
    run(16, BVM_OK, 17);
    CHECK(samples[0] == 16 && samples[1] == 17);
    LOAD(put);
    unsigned char before[sizeof(samples)];
    memcpy(before, samples, sizeof(samples));
    run(8, fault, 0);
    run(UINT32_MAX, fault, 0);
    CHECK(!memcmp(samples, before, sizeof(samples)));
    LOAD(narrow);
    run(255, BVM_OK, 255);
    run(256, fault, 0);
    CHECK(samples[0] == 255);
    LOAD(adjust);
    run(3, BVM_OK, 40);
    CHECK(trace == 1 && channels[3].duty == 40 && channels[2].duty == 0);
    run(4, BVM_ERR_NATIVE_FAULT, 0); /* channel.check before entering the body */
    CHECK(trace == 1);
    CHECK(!put_byte(&limits, 0, 33) && channels[0].limit == 10);
#if INDEXED
    /* A valid scalar signature is insufficient: the opcode must refer to
     * an authorized array operation, not a read grant or unrelated function. */
    uint8_t invalid[sizeof(fetch)];
    memcpy(invalid, fetch, sizeof(fetch));
    CHECK(invalid[sizeof(fetch) - 4] == BVM_OP_ALOAD);
    invalid[sizeof(fetch) - 4] = BVM_OP_ASTORE;
    load(invalid, sizeof(invalid), BVM_PACKAGE_CAPABILITY);
    invalid[sizeof(fetch) - 3] = 1; /* one past import table */
    load(invalid, sizeof(invalid), BVM_PACKAGE_CODE);
    uint8_t forged[sizeof(ordered)];
    memcpy(forged, ordered, sizeof(ordered));
    CHECK(forged[sizeof(ordered) - 10] == BVM_OP_NATIVE);
    forged[sizeof(ordered) - 10] = BVM_OP_ALOAD; /* probe.index: u32 -> u32 */
    load(forged, sizeof(forged), BVM_PACKAGE_CAPABILITY);
    run(0, BVM_OK, 10); /* prior image still active */
#endif
    LOAD(copy);
    run(29, BVM_OK, 29);
    for (size_t i = 0; i < COUNT(samples); ++i) CHECK(samples[i] == 29);
}

enum workload { FETCH, PUT, ADJUST, COPY, SCALAR };
static double time_runs(enum workload which)
{
    const uint32_t iterations = 200000;
    const clock_t start = clock();
    for (uint32_t i = 0; i < iterations; ++i) {
        switch (which) {
        case FETCH: run(i % 8u, BVM_OK, 29); break;
        case PUT: run(i % 8u, BVM_OK, 42); break;
        case ADJUST: run(i % 4u, BVM_OK, (i % 4u + 1u) * 10u); break;
        case COPY: run(i % 256u, BVM_OK, i % 256u); break;
        case SCALAR: run(i, BVM_OK, i + 1u); break;
        }
    }
    const clock_t end = clock();
    CHECK(start != (clock_t)-1 && end > start);
    return (double)(end - start) * 1e9 / CLOCKS_PER_SEC / iterations;
}

int main(void)
{
    const struct bvm_native_authority *bindings[2][5];
    uint32_t stack[4], data[4];
    uint8_t scratch[512];
    struct bvm_vm_config config = {
        .interface_id = 9501, .signature = {1, 1, words},
        .natives = natives, .native_count = COUNT(natives),
        .stack = stack, .stack_capacity = COUNT(stack), .data = data, .data_capacity = COUNT(data),
        .bindings = {bindings[0], bindings[1]}, .binding_capacity = COUNT(bindings[0]),
        .scratch = scratch, .scratch_size = sizeof(scratch), .fuel_ceiling = 37, .package_limit = 256,
    };
    CHECK(bvm_vm_init(&vm, &config, NULL).status == BVM_OK);
    load(copy, sizeof(copy), BVM_PACKAGE_FUEL_CAPACITY);
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
    config.fuel_ceiling = 38;
    CHECK(bvm_vm_init(&vm, &config, NULL).status == BVM_OK);
    check_access();
    LOAD(fetch);
    double read_time = time_runs(FETCH);
    LOAD(put);
    double write_time = time_runs(PUT);
    for (size_t i = 0; i < COUNT(samples); ++i) CHECK(samples[i] == 42);
    LOAD(adjust);
    double adjust_time = time_runs(ADJUST);
    LOAD(copy);
    double copy_time = time_runs(COPY);
    LOAD(scalar);
    double scalar_time = time_runs(SCALAR);
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
    printf("%.1f %.1f %.1f %.1f %.1f\n", read_time, write_time, adjust_time, copy_time, scalar_time);
    return 0;
}
