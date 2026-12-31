#include "sensor.h"
#include "lizp.h"
#include "bvm_package_internal.h"
#include <stddef.h>
#include <stdio.h>
#ifdef LZ_TEXT
#include "text.h"
#include <string.h>

static char displayed[128];
static unsigned display_calls;
static bool dirty_exit;

void display_text(const char *text, size_t length)
{
    if (length >= sizeof(displayed) || text[length] != '\0') {
        dirty_exit = true;
        return;
    }
    memcpy(displayed, text, length + 1);
    ++display_calls;
}
#endif

#ifdef LZ_SCOPED
#define MAILBOX_BYTES 8192
#else
#define MAILBOX_BYTES 4096
#endif
#ifdef TARGET_ARM
extern const uint8_t mailbox[MAILBOX_BYTES];
#else
static uint8_t mailbox[MAILBOX_BYTES];
#endif

#ifdef LZ_SCOPED
#ifndef LZ_DIRECT
static int enter_cal(struct bvm_native_stack *stack, void *user)
{
    (void)stack;
    return scope_step(user, LZ_ENTER_ID) ? 0 : -1;
}

static int clone_cal(struct bvm_native_stack *stack, void *user)
{
    (void)stack;
    return scope_step(user, LZ_CLONE_ID) ? 0 : -1;
}

static int leave_cal(struct bvm_native_stack *stack, void *user)
{
    (void)stack;
    return scope_step(user, LZ_LEAVE_ID) ? 0 : -1;
}
#endif

static int zerop(struct bvm_native_stack *stack, void *user)
{
    (void)user;
    uint32_t value;
    return bvm_native_pop(stack, &value) && bvm_native_push(stack, value == 0) ? 1 : -1;
}
#endif

static lz_status transfer_run(lz_vm *vm, const struct sensor_sample *src,
                              struct sensor_sample *dst, uint32_t delta, uint32_t *result)
{
    if (!src || !dst || src == dst || !result) return LZ_ERR_ARGUMENT;
    struct bvm_package_instance *instance = &vm->private_instance;
    if (instance->private_busy || instance->args.source || instance->args.destination)
        return BVM_ERR_BUSY;
    if (!instance->private_view) return BVM_ERR_NO_PROGRAM;
#ifdef LZ_TEXT
    /* Literal-only calls must not pay for resetting the writable register.
     * Activation and lexical entry/exit own that work. */
    instance->args.source = src;
    instance->args.destination = dst;
#else
    instance->args = (struct borrows){.source = src, .destination = dst};
#endif
#ifdef LZ_SCOPED
    instance->args.local = instance->local;
#ifdef LZ_STATE
    instance->args.event = &instance->event;
    if (instance->private_view->private_slots[6] & STATE_FLAG)
        instance->args.persistent = &instance->persistent;
#endif
#elif defined(LZ_LOCALS)
    const uint8_t init = instance->private_view->private_slots[6];
    if (init) {
        instance->local[0] = init == COPY_CAL ? src->calibration : (struct calibration){0};
        instance->args.local = &instance->local[0];
    }
#endif
    const uint32_t body = 1;
    lz_status status = bvm_exec_entry(instance, &body, BVM_CALL_THREAD, &delta, 1);
#ifdef LZ_SCOPED
    /* A fault can skip any number of lexical exits. */
    while (instance->args.depth) (void)scope_step(&instance->args, LZ_LEAVE_ID);
#endif
#ifdef LZ_TEXT
    const struct text_buffer *buffer = &instance->args.text;
    if (buffer->live || buffer->complete || buffer->used) dirty_exit = true;
    for (size_t i = 0; i < sizeof(buffer->data); ++i)
        if (buffer->data[i]) dirty_exit = true;
    instance->args.source = NULL;
    instance->args.destination = NULL;
    instance->args.local = NULL;
#else
    instance->args = (struct borrows){0};
#endif
    if (status != LZ_OK) return status;
    const struct bvm_package_results values = bvm_package_results(instance);
    if (values.count != 1) return BVM_ERR_RESULT_TYPE;
    *result = values.cells[0];
    instance->private_result_count = 0;
    return LZ_OK;
}

#ifdef LZ_ARRAYS
/* Test instrumentation: make repeated index evaluation observable. */
static unsigned index_calls;
static int probe_index(struct bvm_native_stack *stack, void *user)
{
    (void)user;
    uint32_t value;
    ++index_calls;
    return bvm_native_pop(stack, &value) && bvm_native_push(stack, value) ? 1 : -1;
}
#endif

#ifdef LZ_RECORDS
static unsigned apply_calls;

static int minimum(struct bvm_native_stack *stack, void *user)
{
    (void)user;
    uint32_t a, b;
    return bvm_native_pop(stack, &b) && bvm_native_pop(stack, &a) &&
           bvm_native_push(stack, a < b ? a : b) ? 1 : -1;
}

/* Stand-in for synchronous device I/O. Do not retain the caller's address. */
static uint32_t channel_apply(struct channel *channel)
{
    ++apply_calls;
    return channel->duty;
}

static int apply_channel(struct bvm_native_stack *stack, void *user)
{
    const struct borrows *args = user;
    if (!args->depth) return -1;
    struct channel *channel = writable_channel(args, args->depth - 1u);
    return channel && bvm_native_push(stack, channel_apply(channel)) ? 1 : -1;
}

#define NEEDS_ARGS(id) ((id) == LZ_PUBLISH_ID || (id) == APPLY_ID)
#elif defined(LZ_ARRAY_NATIVE)
static int history_native(struct bvm_native_stack *stack, void *user, struct place place)
{
    uint32_t cells[2];
    const bool store = place.rights == WRITE_FIELD;
    if ((store && !bvm_native_pop(stack, &cells[1])) || !bvm_native_pop(stack, &cells[0]) ||
        !history_access(&place, user, store, cells)) return -1;
    return bvm_native_push(stack, cells[0]) ? 1 : -1;
}

#define ADAPTER(name, origin, right)                                           \
    static int name(struct bvm_native_stack *stack, void *user)                \
    {                                                                         \
        return history_native(stack, user, (struct place){origin, HISTORY_MEMBER, right}); \
    }
ADAPTER(read_src, 0, READ_FIELD)
ADAPTER(read_dst, 1, READ_FIELD)
ADAPTER(write_dst, 1, WRITE_FIELD)
#define NEEDS_ARGS(id) ((id) == LZ_PUBLISH_ID || (id) >= FIRST_ARRAY_ID)
#else
#define NEEDS_ARGS(id) ((id) == LZ_PUBLISH_ID)
#endif

#ifdef LZ_LOCALS
/* Synchronous, non-retaining stand-in for an application publisher. */
static uint32_t sensor_publish(struct sensor_sample *dst, const struct calibration *value)
{
    dst->calibration = *value;
    return value->scale;
}

static int publish(struct bvm_native_stack *stack, void *user)
{
    const struct borrows *args = user;
    if (!args->local || !args->destination) return -1;
    const struct calibration *value = args->local;
#ifdef LZ_SCOPED
    if (!args->depth) return -1;
#ifdef LZ_RECORDS
    if (args->selected[args->depth - 1u].plan) return -1;
#endif
#ifdef LZ_STATE
    if (args->event_depth == args->depth) return -1;
#endif
    value += args->depth - 1;
#endif
    return bvm_native_push(stack, sensor_publish(args->destination, value)) ? 1 : -1;
}

#define SCOPE_ROW(number, function)                                            \
    {number, BVM_NATIVE_INLINE_SAFE, {0, 0, NULL}, function, &lz_transfer.private_instance.args},
#ifdef LZ_TEXT
#define NATIVE_USER(id) ((id) >= FORMAT_ID ? (void *)&lz_transfer.private_instance : \
                         NEEDS_ARGS(id) ? &lz_transfer.private_instance.args : NULL)
#else
#define NATIVE_USER(id) (NEEDS_ARGS(id) ? &lz_transfer.private_instance.args : NULL)
#endif
#define LZ_ROW(number, function, effect, nargs, ...)                            \
    {number, BVM_NATIVE_##effect, {nargs, 1, (const uint8_t[]){__VA_ARGS__}},  \
     function, NATIVE_USER(number)},
#endif
#include "instantiate.h"

/* Test transport only. All images remain live and immutable until teardown. */
static lz_load_result install(lz_vm *vm, size_t *pos)
{
    if (*pos <= sizeof(mailbox) - 2) {
        const size_t size = bvm_read_u16(mailbox + *pos);
        *pos += 2;
        if (size && size <= sizeof(mailbox) - *pos) {
            const lz_behavior image = {mailbox + *pos, size};
            *pos += size;
            return lz_vm_load(vm, &image);
        }
    }
    return (lz_load_result){.status = LZ_ERR_ARGUMENT};
}

#define CHECK(expr) do { if (!(expr)) { printf("FAIL line %d\n", __LINE__); return 1; } } while (0)
#define RUN(...) LZ_VM_RUN(transfer_vm, __VA_ARGS__)

int main(void)
{
#ifdef ENABLE_FPU
    *(volatile uint32_t *)0xe000ed88u |= 0xfu << 20;
    __asm__ volatile("dsb\nisb" ::: "memory");
#endif
#ifndef TARGET_ARM
    if (fread(mailbox, 1, sizeof(mailbox), stdin) != sizeof(mailbox)) return 1;
#endif
    lz_vm *vm = LZ_VM_GET(transfer_vm);
    size_t pos = 0;
    const struct sensor_sample a = {.id = 41, .temperature = 91, .calibration = {-12, 7}};
    const struct sensor_sample b = {.id = UINT16_MAX, .calibration = {.scale = UINT16_MAX}};
    struct sensor_sample x = {.id = 5, .temperature = 100, .calibration = {.scale = 3}};
    struct sensor_sample y = {.id = 9};
    uint32_t result = 0;
    CHECK(lz_vm_init(vm).status == LZ_OK);
    CHECK(RUN(&a, &x, 1, &result) == BVM_ERR_NO_PROGRAM);
    CHECK(install(vm, &pos).status == LZ_OK);
    CHECK(RUN(&a, &x, 1, &result) == LZ_OK && result == 42 && x.id == 42);
    CHECK(a.id == 41 && x.temperature == 100 && x.calibration.scale == 3);
    CHECK(!vm->private_instance.args.source && !vm->private_instance.args.destination);
    CHECK(RUN(NULL, &x, 1, &result) == LZ_ERR_ARGUMENT);
    CHECK(RUN(&a, NULL, 1, &result) == LZ_ERR_ARGUMENT);
    CHECK(RUN(&x, &x, 1, &result) == LZ_ERR_ARGUMENT);
    CHECK(RUN(&a, &x, 1, NULL) == LZ_ERR_ARGUMENT);
    vm->private_instance.args = (struct borrows){.source = &a, .destination = &x};
    CHECK(RUN(&b, &y, 0, &result) == BVM_ERR_BUSY);
    CHECK(vm->private_instance.args.source == &a && vm->private_instance.args.destination == &x);
    vm->private_instance.args = (struct borrows){0};
    CHECK(RUN(&b, &y, 1, &result) == BVM_ERR_DATA && y.id == 9 && result == 42);
    CHECK(!vm->private_instance.args.source && !vm->private_instance.args.destination);
    CHECK(RUN(&a, &y, UINT32_MAX, &result) == LZ_ERR_FAULT && y.id == 9);
    CHECK(bvm_vm_push_u32(vm, 0) == LZ_OK && bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_ERR_DATA);
    CHECK(bvm_vm_pop_u32(vm, &result) == BVM_ERR_NO_RESULT);
    CHECK(RUN(&b, &y, 0, &result) == LZ_OK && y.id == UINT16_MAX && x.id == 42);

    /* A different map now points to nested members, not id. */
    CHECK(install(vm, &pos).status == LZ_OK);
    CHECK(RUN(&a, &x, 2, &result) == LZ_OK && result == 9 && x.calibration.scale == 9);
    CHECK(RUN(&b, &x, 1, &result) == BVM_ERR_DATA && x.calibration.scale == 9);
#ifdef LZ_LOCALS
    for (unsigned i = 0; i < LZ_LOCALS; ++i)
        vm->private_instance.local[i] = (struct calibration){-1, 99};
    CHECK(install(vm, &pos).status == LZ_OK);
    /* Activation's typed aggregate initialization clears the entire bank. */
    for (unsigned i = 0; i < LZ_LOCALS; ++i)
        CHECK(!vm->private_instance.local[i].offset && !vm->private_instance.local[i].scale);
    vm->private_instance.local[0] = (struct calibration){42, 42};
    CHECK(RUN(&a, &x, 3, &result) == LZ_OK && result == 3);
    CHECK(x.calibration.offset == 0 && x.calibration.scale == 3);
#ifdef LZ_SCOPED
    CHECK(install(vm, &pos).status == LZ_OK);
    struct calibration *bank = vm->private_instance.local;
    bank[0] = bank[1] = (struct calibration){-1, 99};
    CHECK(RUN(&a, &x, 0, &result) == LZ_OK && result == 41 && x.calibration.scale == 3);
    CHECK(bank[0].scale == 99 && bank[1].scale == 99); /* skipped both lets */
    CHECK(RUN(&a, &x, 4, &result) == LZ_OK && result == 11);
    CHECK(x.calibration.offset == -12 && x.calibration.scale == 11);
    CHECK(!bank[0].offset && !bank[0].scale && !bank[1].offset && !bank[1].scale);
    CHECK(RUN(&b, &x, 1, &result) == BVM_ERR_DATA && x.calibration.scale == 11);
    CHECK(!bank[0].offset && !bank[0].scale && !bank[1].offset && !bank[1].scale);
    CHECK(RUN(&a, &x, 65536, &result) == BVM_ERR_DATA && x.calibration.scale == 11);
    CHECK(!bank[0].offset && !bank[0].scale && !bank[1].offset && !bank[1].scale);
#endif
    CHECK(install(vm, &pos).status == LZ_OK);
    CHECK(RUN(&a, &x, 4, &result) == LZ_OK && result == 11);
    CHECK(x.calibration.offset == -12 && x.calibration.scale == 11);
    CHECK(a.calibration.offset == -12 && a.calibration.scale == 7);
    CHECK(RUN(&b, &x, 1, &result) == BVM_ERR_DATA && x.calibration.scale == 11);
    CHECK(!vm->private_instance.args.local && !vm->private_instance.args.source);
    CHECK(RUN(&b, &y, 0, &result) == LZ_OK && result == UINT16_MAX && y.calibration.offset == 0);
    CHECK(RUN(&a, &x, 0, &result) == LZ_OK && result == 7 && !vm->private_instance.args.local);
    printf("calibration registers=%u storage=%u alignment=%u\n", LZ_LOCALS,
           (unsigned)sizeof(vm->private_instance.local), (unsigned)_Alignof(struct calibration));
#endif
#ifdef LZ_TEXT
    const struct sensor_sample extreme = {.id = UINT16_MAX, .temperature = INT32_MIN};
    CHECK(install(vm, &pos).status == LZ_OK);
    CHECK(RUN(&extreme, &x, 0, &result) == LZ_OK && result == 1 && display_calls == 1);
    CHECK(!strcmp(displayed, "Sensor 65535: -2147483648 C"));
#endif
    static const enum bvm_package_admission reasons[] = {
        BVM_PACKAGE_CAPABILITY, BVM_PACKAGE_FORMAT, BVM_PACKAGE_CODE, BVM_PACKAGE_INTERFACE,
        BVM_PACKAGE_STACK_SHAPE, BVM_PACKAGE_FUEL_CLAIM
    };
    CHECK(pos < sizeof(mailbox));
    const unsigned count = mailbox[pos++];
#ifdef LZ_TEXT
    CHECK(count == 55);
#elif defined(LZ_RECORDS)
    CHECK(count == 58);
#elif defined(LZ_ARRAY_NATIVE)
    CHECK(count == 42);
#elif defined(LZ_INDEXED)
    CHECK(count == 49);
#elif defined(LZ_ARRAYS)
    CHECK(count == 47);
#elif defined(LZ_STATE)
    CHECK(count == 39);
#elif defined(LZ_PLANS)
    CHECK(count == 36);
#elif defined(LZ_SCOPED)
    CHECK(count == 34);
#elif defined(LZ_LOCALS)
    CHECK(count == 26);
#else
    CHECK(count == 20);
#endif
    for (unsigned i = 0; i < count; ++i) {
        CHECK(pos < sizeof(mailbox));
        const unsigned reason = mailbox[pos++];
        CHECK(reason < sizeof(reasons) / sizeof(reasons[0]));
#ifdef LZ_SCOPED
        bank[0] = (struct calibration){-42, 42};
#endif
        const lz_load_result r = install(vm, &pos);
        if (r.status != LZ_ERR_ADMISSION || r.admission != reasons[reason]) {
            printf("FAIL vector %u status=%d admission=%d\n", i, r.status, r.admission);
            return 1;
        }
        /* A rejected candidate must not disturb the active slot or binding plan. */
#ifdef LZ_SCOPED
        CHECK(bank[0].offset == -42 && bank[0].scale == 42);
#endif
#ifdef LZ_TEXT
        CHECK(RUN(&a, &x, i, &result) == LZ_OK && result == 1);
        CHECK(!strcmp(displayed, "Sensor 41: 91 C") && display_calls == i + 2);
#else
        CHECK(RUN(&a, &x, i, &result) == LZ_OK && result == 7u + i);
        CHECK(x.calibration.scale == result && x.id == 42 && x.temperature == 100);
#ifdef LZ_LOCALS
        CHECK(x.calibration.offset == -12 && !vm->private_instance.args.local);
#endif
#endif
    }
#ifdef LZ_TEXT
    CHECK(install(vm, &pos).status == LZ_OK);
    CHECK(RUN(&a, &x, 0, &result) == LZ_OK && result == 1);
    CHECK(!strcmp(displayed, "Alarme: 100% ~a C"));
    CHECK(install(vm, &pos).status == LZ_OK);
    const struct sensor_sample cold = {.temperature = -12};
    CHECK(RUN(&cold, &x, 123, &result) == LZ_OK && result == 1);
    CHECK(!strcmp(displayed, "123:-12"));
    const unsigned before = display_calls;
    CHECK(RUN(&cold, &x, 1234, &result) == LZ_OK && !result && display_calls == before);
    CHECK(RUN(&cold, &x, UINT32_MAX, &result) == LZ_OK && !result && display_calls == before);
    CHECK(RUN(&cold, &x, 1, &result) == LZ_OK && result == 1 && !strcmp(displayed, "1:-12"));
    CHECK(install(vm, &pos).status == LZ_OK);
    CHECK(RUN(&cold, &x, 1234, &result) == LZ_ERR_FAULT && display_calls == before + 1);
    CHECK(RUN(&cold, &x, 2, &result) == LZ_OK && result == 1 && !strcmp(displayed, "2:-12"));
    CHECK(install(vm, &pos).status == LZ_OK);
    CHECK(RUN(&cold, &x, 0, &result) == LZ_OK && result == 1 && displayed[0] == 0);
    CHECK(!dirty_exit && display_calls == before + 3);
    printf("text buffer=%u display calls=%u\n", (unsigned)sizeof(vm->private_instance.args.text), display_calls);
#endif
#ifdef LZ_STATE
    struct bvm_package_instance *instance = &vm->private_instance;
    CHECK(install(vm, &pos).status == LZ_OK);
    CHECK(instance->persistent.scale == 10 && !instance->persistent.offset);
    CHECK(RUN(&a, &x, 4, &result) == LZ_OK && result == 14);
    CHECK(x.calibration.offset == -12 && x.calibration.scale == 14 && !instance->event.code);
    CHECK(RUN(&b, &x, 3, &result) == LZ_OK && result == 17 && x.calibration.offset == 0);
    CHECK(RUN(&a, &x, 65535, &result) == BVM_ERR_DATA && instance->persistent.scale == 17);
    CHECK(!instance->event.code && !bank[0].scale && x.calibration.scale == 17);
    CHECK(install(vm, &pos).admission == BVM_PACKAGE_CAPABILITY);
    CHECK(instance->persistent.scale == 17);
    CHECK(install(vm, &pos).admission == BVM_PACKAGE_FUEL_CLAIM);
    CHECK(RUN(&a, &x, 1, &result) == LZ_OK && result == 18);
    CHECK(install(vm, &pos).status == LZ_OK && instance->persistent.scale == 10);
    CHECK(RUN(&a, &x, 1, &result) == LZ_OK && result == 11);
    printf("persistent=%u alarm=%u\n", (unsigned)sizeof(instance->persistent),
           (unsigned)sizeof(instance->event));
#endif
#ifdef LZ_ARRAYS
#ifdef LZ_ARRAY_NATIVE
    const lz_status access_fault = BVM_ERR_NATIVE_FAULT;
#else
    const lz_status access_fault = BVM_ERR_DATA;
#endif
    const struct sensor_sample history = {.id = 1, .history = {0, 1, 2, 3, 4, 5, UINT16_MAX, 65534}};
    CHECK(install(vm, &pos).status == LZ_OK);
    for (uint32_t i = 0; i < SENSOR_COUNT; ++i)
        CHECK(RUN(&history, &x, i, &result) == LZ_OK && result == history.history[i]);
    CHECK(RUN(&history, &x, SENSOR_COUNT, &result) == access_fault && result == 65534);
    CHECK(RUN(&history, &x, UINT32_MAX, &result) == access_fault);
    CHECK(install(vm, &pos).status == LZ_OK);
    CHECK(RUN(&a, &x, 0, &result) == LZ_OK && result == 41 && x.history[0] == 41);
    CHECK(RUN(&b, &x, 7, &result) == LZ_OK && result == UINT16_MAX && x.history[7] == result);
    CHECK(RUN(&a, &x, SENSOR_COUNT, &result) == access_fault && result == UINT16_MAX);
    CHECK(RUN(&a, &x, UINT32_MAX, &result) == access_fault);
    CHECK(install(vm, &pos).status == LZ_OK);
    CHECK(RUN(&history, &x, 3, &result) == LZ_OK && result == 4 && index_calls == 1);
    CHECK(RUN(&history, &x, 6, &result) == access_fault && result == 4 && index_calls == 2);
    CHECK(RUN(&history, &x, 8, &result) == access_fault && result == 4 && index_calls == 3);
    CHECK(!vm->private_instance.args.source && !vm->private_instance.args.destination);
    CHECK(RUN(&history, &y, 7, &result) == LZ_OK && result == UINT16_MAX && index_calls == 4);
    CHECK(y.history[7] == UINT16_MAX && history.history[7] == 65534);
    const uint16_t expected[] = {41, 0, 0, 4, 0, 0, 0, UINT16_MAX};
    for (unsigned i = 0; i < SENSOR_COUNT; ++i) CHECK(x.history[i] == expected[i]);
    printf("history@%u probes=%u\n", (unsigned)offsetof(struct sensor_sample, history), index_calls);
#endif
#ifdef LZ_RECORDS
    CHECK(install(vm, &pos).status == LZ_OK);
    CHECK(RUN(&a, &x, 8, &result) == BVM_ERR_DATA && index_calls == 4);
    CHECK(RUN(&a, &x, 7, &result) == LZ_OK && result == 7 && index_calls == 5);
    CHECK(install(vm, &pos).status == LZ_OK);
    index_calls = 0;
    x.channels[0] = (struct channel){.duty = 11, .limit = 30, .enabled = true};
    x.channels[7] = (struct channel){.duty = 19, .limit = 2};
    y.channels[0] = (struct channel){.limit = 100, .enabled = true};
    bank[0] = (struct calibration){-1, 99};
    CHECK(RUN(&a, &x, 0, &result) == LZ_OK && result == 30 && index_calls == 1 && apply_calls == 1);
    CHECK(x.channels[0].duty == 30 && x.channels[0].limit == 30 && x.channels[0].enabled);
    CHECK(RUN(&a, &x, 7, &result) == LZ_OK && result == 19 && index_calls == 2 && apply_calls == 1);
    CHECK(RUN(&a, &x, 8, &result) == BVM_ERR_DATA && result == 19 && index_calls == 3);
    CHECK(RUN(&a, &x, UINT32_MAX, &result) == BVM_ERR_DATA && result == 19 && index_calls == 4);
    CHECK(RUN(&a, &y, 0, &result) == LZ_OK && result == 41 && index_calls == 5 && apply_calls == 2);
    CHECK(y.channels[0].duty == 41 && x.channels[0].duty == 30 && x.channels[7].duty == 19);
    CHECK(bank[0].offset == -1 && bank[0].scale == 99);
    CHECK(install(vm, &pos).status == LZ_OK);
    const struct sensor_sample input = {.id = 7, .channels = {
        [0] = {.duty = UINT16_MAX}, [3] = {.duty = 5}}};
    CHECK(RUN(&input, &x, 3, &result) == LZ_OK && result == 24 && index_calls == 6);
    CHECK(x.channels[7].duty == 24 && input.channels[3].duty == 5 && x.channels[7].limit == 2);
    CHECK(RUN(&input, &x, 0, &result) == BVM_ERR_DATA && x.channels[7].duty == 24);
    CHECK(RUN(&a, &x, 0, &result) == BVM_ERR_DATA && result == 24);
    CHECK(!vm->private_instance.args.depth && !vm->private_instance.args.selected[0].plan &&
          !vm->private_instance.args.selected[1].plan);
    CHECK(RUN(&input, &x, 3, &result) == LZ_OK && result == 29 && index_calls == 9);
    printf("channels@%u stride=%u duty@%u selections=%u\n",
           (unsigned)offsetof(struct sensor_sample, channels), (unsigned)sizeof(struct channel),
           (unsigned)offsetof(struct channel, duty), (unsigned)sizeof(vm->private_instance.args.selected));
#endif
    CHECK(install(vm, &pos).status == LZ_OK);
#ifdef LZ_STATE
    CHECK(!instance->persistent.scale && !instance->event.code);
#endif
    CHECK(RUN(&b, &x, 1, &result) == LZ_OK && result == 42 && x.id == 42);
    CHECK(bvm_vm_deinit(vm) == LZ_OK);
    printf("PASS unified id@%u scale@%u rejected=%u VM=%u plan=%u borrows=%u\n",
           (unsigned)offsetof(struct sensor_sample, id),
           (unsigned)offsetof(struct sensor_sample, calibration.scale), count,
           (unsigned)sizeof(*vm), (unsigned)sizeof(vm->private_views[0].places),
           (unsigned)sizeof(struct borrows));
    return 0;
}
