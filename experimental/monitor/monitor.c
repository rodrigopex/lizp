#include "text.h"
#include "bvm_vm.h"
#include "bvm_package_internal.h"
#include "bvm_std.h"
#include "factory.h"
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

typedef struct bvm_vm lz_vm;
typedef struct bvm_behavior_image lz_behavior;
static const lz_behavior factory = {factory_bytes, sizeof(factory_bytes)};
static struct {
    atomic_flag busy;
    uint8_t bytes[LZ_SCRATCH_LIMIT];
} workspace = {.busy = ATOMIC_FLAG_INIT};

/* One statically sized machine. The scalar ABI reserves a single argument
 * cell, not addressable by the monitoring policy. */
static struct {
    lz_vm vm;
    const struct bvm_native_authority *banks[2][BINDINGS];
    uint32_t cells[1 + LZ_STACK_LIMIT];
} monitor;
_Static_assert(!MEMORY_CAP || sizeof(monitor) <= MEMORY_CAP, "monitor exceeds :memory");

/* Application-owned observations, not VM registers. Neither adapter retains
 * a loan of the caller's sample or of the VM's temporary storage. */
static struct {
    char message[TEXT_CAPACITY];
    struct calibration last;
    unsigned displays, alarms, calibrations;
} observed;

void display_text(const char *text, size_t length)
{
    if (length >= sizeof(observed.message) || text[length]) return;
    memcpy(observed.message, text, length + 1);
    ++observed.displays;
}

static struct calibration *active_copy(void *user)
{
    struct bvm_package_instance *instance = user;
    return instance->args.depth == 1 && !instance->args.text.live ? instance->local : NULL;
}

static int calibrate(struct bvm_native_stack *frame, void *user)
{
    (void)frame;
    struct calibration *copy = active_copy(user);
    if (!copy || copy->scale == UINT16_MAX) return -1;
    ++copy->scale;
    ++observed.calibrations;
    return 0;
}

static int activate(struct bvm_native_stack *frame, void *user)
{
    (void)frame;
    const struct calibration *copy = active_copy(user);
    if (!copy) return -1;
    observed.last = *copy;
    ++observed.alarms;
    return 0;
}

static const uint8_t words[] = {BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32};
static const uint8_t format_types[] = {BVM_LITERAL_U32, BVM_LITERAL_I32, BVM_LITERAL_BOOL};
static const uint8_t compare_types[] = {BVM_LITERAL_I32, BVM_LITERAL_I32, BVM_LITERAL_BOOL};
#define INSTANCE (&monitor.vm.private_instance)
static const struct bvm_native_authority grants[] = {
    {ADD_ID, BVM_NATIVE_INLINE_SAFE, {2, 1, words}, bvm_std_u32_add, NULL},
    {FORMAT_ID, BVM_NATIVE_INLINE_SAFE, {2, 1, format_types}, text_format, INSTANCE},
    {DISPLAY_ID, BVM_NATIVE_INLINE_SAFE, {0, 1, words}, text_display, INSTANCE},
    {GT_ID, BVM_NATIVE_INLINE_SAFE, {2, 1, compare_types}, bvm_std_i32_gt, NULL},
    {CALIBRATE_ID, BVM_NATIVE_INLINE_SAFE, {0, 0, NULL}, calibrate, INSTANCE},
    {ALARM_ID, BVM_NATIVE_INLINE_SAFE, {0, 0, NULL}, activate, INSTANCE},
};
_Static_assert(sizeof(grants) / sizeof(grants[0]) == BINDINGS, "authority count");

static const struct bvm_vm_config monitor_config = {
    .interface_id = TRAIT_ID, .signature = {1, 1, words},
    .natives = grants, .native_count = BINDINGS, .fuel_ceiling = FUEL_LIMIT,
    .package_limit = MAX_PACKAGE, .stack = monitor.cells, .stack_capacity = 1 + LZ_STACK_LIMIT,
    .bindings = {monitor.banks[0], monitor.banks[1]}, .binding_capacity = BINDINGS,
    .scratch = workspace.bytes, .scratch_size = sizeof(workspace.bytes),
};
#define LZ_MACHINES(X) X(monitor, &factory, 0)
#define LZ_VM_GET(name) (&name.vm)
#include "transition.h"

static enum bvm_status run(const struct sensor_sample *sample, uint32_t *result)
{
    if (!sample || !result) return BVM_ERR_ARGUMENT;
    struct bvm_package_instance *instance = INSTANCE;
    if (instance->private_busy || instance->args.source) return BVM_ERR_BUSY;
    if (!instance->private_view) return BVM_ERR_NO_PROGRAM;
    instance->args.source = sample;
    instance->args.local = instance->local;
    instance->args.counter = &instance->counter;
    const uint32_t body = 1, reserved = 0;
    enum bvm_status status = bvm_exec_entry(instance, &body, BVM_CALL_THREAD, &reserved, 1);
    while (instance->args.depth) (void)scope_step(&instance->args, LZ_LEAVE_ID);
    instance->args.source = NULL;
    instance->args.local = NULL;
    instance->args.counter = NULL;
    if (status != BVM_OK) return status;
    const struct bvm_package_results values = bvm_package_results(instance);
    if (values.count != 1) return BVM_ERR_RESULT_TYPE;
    *result = values.cells[0];
    instance->private_result_count = 0;
    return BVM_OK;
}

#ifdef TARGET_ARM
extern const uint8_t mailbox[2048];
#else
static uint8_t mailbox[2048];
#endif
#define CHECK(test) do { if (!(test)) { printf("FAIL line %d\n", __LINE__); return 1; } } while (0)
#define RUN(expected) CHECK(run(&reading, &result) == BVM_OK && result == (expected))

static bool clean(void)
{
    const struct borrows *args = &INSTANCE->args;
    for (size_t i = 0; i < sizeof(args->text.data); ++i)
        if (args->text.data[i]) return false;
    return !args->depth && !args->source && !args->counter && !args->local &&
           !args->text.live && !args->text.complete && !args->text.used &&
           !INSTANCE->local[0].offset && !INSTANCE->local[0].scale;
}

int main(void)
{
#ifndef TARGET_ARM
    CHECK(fread(mailbox, 1, sizeof(mailbox), stdin) == sizeof(mailbox));
#endif
    lz_behavior candidates[4];
    size_t pos = 0;
    for (unsigned i = 0; i < 4; ++i) {
        CHECK(pos <= sizeof(mailbox) - 2);
        const size_t size = bvm_read_u16(mailbox + pos);
        pos += 2;
        CHECK(size && size <= sizeof(mailbox) - pos);
        candidates[i] = (lz_behavior){mailbox + pos, size};
        pos += size;
    }
    CHECK(LZ_VM_INIT(monitor).status == BVM_OK && clean());
    CHECK(!observed.calibrations && !observed.displays && !observed.alarms);
    struct sensor_sample reading = {.temperature = 91, .calibration = {-3, 7}};
    uint32_t result = 0;
    CHECK(run(NULL, &result) == BVM_ERR_ARGUMENT);
    RUN(0);
    CHECK(!observed.calibrations);
    reading.valid = true;
    reading.temperature = 80;
    RUN(0);
    CHECK(observed.calibrations == 1 && !observed.alarms && !observed.displays);
    reading.temperature = 91;
    RUN(1);
    CHECK(!strcmp(observed.message, "Alarm 1: temperature 91 C") && observed.alarms == 1);
    CHECK(observed.last.scale == 8 && observed.last.offset == -3 && reading.calibration.scale == 7 && clean());
    reading.calibration.scale = UINT16_MAX;
    CHECK(run(&reading, &result) == BVM_ERR_NATIVE_FAULT && clean() && INSTANCE->counter == 1);
    reading.calibration.scale = 7;
    CHECK(acquire_workspace());
    CHECK(LZ_VM_LOAD(monitor, &candidates[3]).load.status == BVM_ERR_BUSY);
    release_workspace();
    const enum bvm_package_admission reasons[] = {
        BVM_PACKAGE_FORMAT, BVM_PACKAGE_CAPABILITY, BVM_PACKAGE_FUEL_CLAIM,
    };
    for (unsigned i = 0; i < 3; ++i) {
        struct lz_transition r = LZ_VM_LOAD(monitor, &candidates[i]);
        CHECK(r.outcome == LZ_UNCHANGED && r.load.status == BVM_ERR_ADMISSION && r.load.admission == reasons[i]);
        RUN(i + 2);
        CHECK(clean() && observed.displays == result && observed.alarms == result);
    }
    CHECK(!strcmp(observed.message, "Alarm 4: temperature 91 C"));
    CHECK(LZ_VM_LOAD(monitor, &candidates[3]).outcome == LZ_INSTALLED);
    CHECK(INSTANCE->counter == 10 && observed.alarms == 4 && clean());
    reading.temperature = 60;
    const unsigned prior = observed.calibrations;
    RUN(10);
    CHECK(observed.calibrations == prior);
    reading.temperature = 61;
    RUN(11);
    CHECK(!strcmp(observed.message, "Early 11: 61 C") && observed.alarms == 5);
    reading.temperature = INT32_MAX;
    RUN(12);
    CHECK(observed.displays == 5 && observed.alarms == 6 && clean());
    CHECK(!strcmp(observed.message, "Early 11: 61 C"));
    CHECK(LZ_VM_RESTORE(monitor).outcome == LZ_INSTALLED && INSTANCE->counter == 0);
    reading.temperature = 61;
    RUN(0);
    CHECK(clean() && bvm_vm_deinit(&monitor.vm) == BVM_OK);
    printf("PASS monitor private=%u VM=%u shared=%u scratch=%u alarms=%u displayed=%u\n",
           (unsigned)sizeof(monitor), (unsigned)sizeof(lz_vm), (unsigned)sizeof(workspace),
           (unsigned)sizeof(workspace.bytes), observed.alarms, observed.displays);
    return 0;
}
