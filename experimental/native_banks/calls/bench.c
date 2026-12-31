/* One serialized machine. The only arguments on its stack are scalars. */
#include "bvm_std.h"
#include "bvm_vm.h"
#include "fixture.h"

#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#define CHECK(test) do { if (!(test)) { \
    fprintf(stderr, "line %d: %s\n", __LINE__, #test); exit(1); \
} } while (0)

struct sample { uint32_t value; };
struct calibration { uint32_t bias; };
static struct sample samples[LENGTH];
static const struct calibration factory = {5};
static struct bvm_vm vm;

/* Address probes are test instrumentation, not values supplied by the VM. */
static struct {
    struct sample *expected[2];
    const struct calibration *config;
    unsigned calls;
    unsigned indices;
} audit;

static int32_t sensor_calibrate(struct sample *dest, const struct calibration *config,
                                uint32_t offset)
{
    if (audit.config) {
        CHECK(audit.calls < 2 && dest == audit.expected[audit.calls] && config == audit.config);
        ++audit.calls;
    }
    const uint64_t value = (uint64_t)dest->value + config->bias + offset;
    if (value > UINT32_MAX) return -1; /* Application error, not a VM fault. */
    dest->value = (uint32_t)value;
    return 0;
}

struct bank {
    struct sample samples[SLOT_COUNT];
    struct calibration config;
    bool ready[SLOT_COUNT];
    bool configured;
};
static struct bank bank;

static int init_sample(struct bvm_native_stack *frame, void *user)
{
    struct bank *b = user;
    uint32_t index, value;
    if (!bvm_std_pop2(frame, &index, &value) || index >= SLOT_COUNT) return -1;
    b->samples[index] = (struct sample){value};
    b->ready[index] = true;
    return 0;
}

static int init_config(struct bvm_native_stack *frame, void *user)
{
    struct bank *b = user;
    uint32_t bias;
    if (!bvm_native_pop(frame, &bias)) return -1;
    b->config = (struct calibration){bias};
    b->configured = true;
    return 0;
}

static int invoke(struct bvm_native_stack *frame, struct bank *b, uint32_t slot, uint32_t offset)
{
    if (slot >= SLOT_COUNT || !b->ready[slot] || !b->configured) return -1;
    int32_t status = sensor_calibrate(&b->samples[slot], &b->config, offset);
    return bvm_native_push(frame, (uint32_t)status) ? 1 : -1;
}

#if SPECIALIZED
#define WRAPPER(i)                                                                  \
    static int call_slot##i(struct bvm_native_stack *frame, void *user)              \
    {                                                                               \
        uint32_t offset;                                                            \
        if (!bvm_native_pop(frame, &offset)) return -1;                              \
        return invoke(frame, user, i, offset);                                       \
    }
EACH_SLOT(WRAPPER)
#define GRANT(i) {100 + i, BVM_NATIVE_NONBLOCKING, {1, 1, single}, call_slot##i, &bank},
#elif RECORDS
struct plan { struct bank *bank; uint32_t slot; };
#define PLAN(i) {&bank, i},
static const struct plan plans[] = { EACH_SLOT(PLAN) };
static int call_slot(struct bvm_native_stack *frame, void *user)
{
    const struct plan *plan = user;
    uint32_t offset;
    if (!bvm_native_pop(frame, &offset)) return -1;
    return invoke(frame, plan->bank, plan->slot, offset);
}
/* The frame ABI has void *user; the wrapper only reads these immutable records. */
#define GRANT(i) {100 + i, BVM_NATIVE_NONBLOCKING, {1, 1, single}, call_slot, (void *)&plans[i]},
#elif INDEXED
static int bank_call(struct bvm_native_stack *frame, void *user)
{
    uint32_t index, offset;
    if (!bvm_std_pop2(frame, &index, &offset)) return -1;
    return invoke(frame, user, index, offset);
}
#endif

static int vector_call(struct bvm_native_stack *frame, void *user)
{
    struct sample *base = user;
    uint32_t index, offset;
    if (!bvm_std_pop2(frame, &index, &offset) || index >= LENGTH) return -1;
    int32_t status = sensor_calibrate(&base[index], &factory, offset);
    return bvm_native_push(frame, (uint32_t)status) ? 1 : -1;
}

static int check_index(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t i;
    return bvm_native_pop(frame, &i) && i < LENGTH && bvm_native_push(frame, i) ? 1 : -1;
}

static int probe_index(struct bvm_native_stack *frame, void *user)
{
    uint32_t i;
    ++audit.indices;
    CHECK(bvm_vm_run(user, BVM_CALL_THREAD) == BVM_ERR_BUSY);
    return bvm_native_pop(frame, &i) && bvm_native_push(frame, i) ? 1 : -1;
}

static const uint8_t args[] = {BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_I32};
static const uint8_t eq[] = {BVM_LITERAL_I32, BVM_LITERAL_I32, BVM_LITERAL_BOOL};
#if !INDEXED
static const uint8_t single[] = {BVM_LITERAL_U32, BVM_LITERAL_I32};
#endif
static const struct bvm_native_authority natives[] = {
    {1, BVM_NATIVE_NONBLOCKING, {2, 0, args}, init_sample, &bank},
    {2, BVM_NATIVE_NONBLOCKING, {1, 0, args}, init_config, &bank},
    {3, BVM_NATIVE_NONBLOCKING, {1, 1, args}, check_index, NULL},
    {4, BVM_NATIVE_NONBLOCKING, {1, 1, args}, probe_index, &vm},
    {5, BVM_NATIVE_NONBLOCKING, {2, 1, args}, vector_call, samples},
#if INDEXED
    {6, BVM_NATIVE_NONBLOCKING, {2, 1, args}, bank_call, &bank},
#else
    EACH_SLOT(GRANT)
#endif
    {0x53544405, BVM_NATIVE_INLINE_SAFE, {2, 1, eq}, bvm_std_i32_eq, NULL},
};

#define LOAD(name) CHECK(load(pkg_##name, sizeof(pkg_##name)).status == BVM_OK)
static struct bvm_vm_load_result load(const uint8_t *bytes, size_t size)
{
    const struct bvm_behavior_image image = {bytes, size};
    return bvm_vm_load(&vm, &image);
}

static void run(uint32_t input, enum bvm_status status, uint32_t expected)
{
    uint32_t output;
    for (size_t i = 0; i < SLOT_COUNT; ++i) bank.ready[i] = false;
    bank.configured = false;
    CHECK(bvm_vm_push_u32(&vm, input) == BVM_OK);
    CHECK(bvm_vm_run(&vm, BVM_CALL_THREAD) == status);
    if (status == BVM_OK) {
        CHECK(bvm_vm_pop_u32(&vm, &output) == BVM_OK && output == expected);
    } else {
        CHECK(bvm_vm_pop_u32(&vm, &output) == BVM_ERR_NO_RESULT);
    }
}

static void check_calls(void)
{
    LOAD(pair);
    audit.config = &bank.config;
    audit.expected[0] = &bank.samples[0];
    audit.expected[1] = &bank.samples[1];
    run(2, BVM_OK, 1);
    CHECK(audit.calls == 2 && bank.samples[0].value == 25 && bank.samples[1].value == 45);
    audit.config = NULL;
    run(UINT32_MAX, BVM_OK, 0);
    CHECK(bank.samples[0].value == 20 && bank.samples[1].value == 40);
    LOAD(stale);
    run(0, BVM_ERR_NATIVE_FAULT, 0);
    LOAD(unconfigured);
    run(0, BVM_ERR_NATIVE_FAULT, 0);
#if INDEXED
    LOAD(outside);
    run(0, BVM_ERR_NATIVE_FAULT, 0);
#endif
    LOAD(alias);
    audit.calls = 0;
    audit.config = &factory;
    audit.expected[0] = audit.expected[1] = &samples[LENGTH - 1];
    run(LENGTH - 1, BVM_OK, 1);
    CHECK(audit.calls == 2 && audit.indices == 1 && samples[LENGTH - 1].value == 13);
    audit.config = NULL;
    LOAD(select);
    run(LENGTH, BVM_ERR_NATIVE_FAULT, 0);
    run(UINT32_MAX, BVM_ERR_NATIVE_FAULT, 0);
    CHECK(samples[0].value == 0 && samples[LENGTH - 1].value == 13);
    const struct bvm_vm_load_result rejected = load(pkg_missing, sizeof(pkg_missing));
    CHECK(rejected.status == BVM_ERR_ADMISSION && rejected.admission == BVM_PACKAGE_INTERFACE);
    run(0, BVM_OK, 1);
    CHECK(samples[0].value == 7);
    LOAD(mixed);
    run(1, BVM_OK, 1);
    CHECK(samples[1].value == 7 && bank.samples[0].value == 14);
    LOAD(same);
    run(0, BVM_OK, 1);
    CHECK(bank.samples[0].value == 16);
    LOAD(distinct);
    run(0, BVM_OK, 1);
    for (size_t i = 0; i < SLOT_COUNT; ++i) CHECK(bank.samples[i].value == 16 / SLOT_COUNT);
}

static double timed(uint32_t iterations)
{
    const clock_t start = clock();
    for (uint32_t i = 0; i < iterations; ++i) run(i % LENGTH, BVM_OK, 1);
    const clock_t end = clock();
    CHECK(start != (clock_t)-1 && end > start);
    return (double)(end - start) * 1e9 / CLOCKS_PER_SEC / iterations;
}

int main(void)
{
    const struct bvm_native_authority *bindings[2][BINDING_SLOTS];
    uint32_t stack[STACK_CELLS], data[DATA_CELLS];
    uint8_t scratch[VERIFIER_SCRATCH_BYTES];
    const struct bvm_vm_config config = {
        .interface_id = 9601, .signature = {1, 1, args},
        .natives = natives, .native_count = sizeof(natives) / sizeof(natives[0]),
        .stack = stack, .stack_capacity = STACK_CELLS, .data = data, .data_capacity = DATA_CELLS,
        .bindings = {bindings[0], bindings[1]}, .binding_capacity = BINDING_SLOTS,
        .scratch = scratch, .scratch_size = sizeof(scratch),
        .fuel_ceiling = FUEL, .package_limit = PACKAGE_BYTES,
    };
    CHECK(bvm_vm_init(&vm, &config, NULL).status == BVM_OK);
    check_calls();
    LOAD(pair);
    double pair_time = timed(100000);
    LOAD(select);
    double vector_time = timed(100000);
    LOAD(distinct);
    double many_time = timed(30000);
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
    size_t records = 0;
#if RECORDS
    records = sizeof(plans);
#endif
    printf("array=%zu bank=%zu authority=%zu records=%zu bindings=%zu scratch=%zu stack+data=%zu\n",
           sizeof(samples), sizeof(bank), sizeof(natives), records, sizeof(bindings),
           sizeof(scratch), sizeof(stack) + sizeof(data));
    printf("%.1f %.1f %.1f\n", pair_time, vector_time, many_time);
    return 0;
}
