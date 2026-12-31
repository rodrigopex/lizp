/* Freestanding, matched before/after probe; no Zephyr or test scheduler. */
#include "bvm_vm.h"
#include "board_api.h"
#include "lz_vms.h"

#if PROFILE == 1
#include "bvm_machine_monitor.h"
#define MACHINE LZ_VM_GET(monitor)
uint32_t board_adjust_reading(void *user, uint32_t value) { (void)user; return value; }

static bool execute(void)
{
    uint32_t result;
    return bvm_vm_push_u32(MACHINE, 6) == BVM_OK &&
           bvm_vm_run(MACHINE, BVM_CALL_THREAD) == BVM_OK &&
           bvm_vm_pop_u32(MACHINE, &result) == BVM_OK && result == 16;
}
#elif PROFILE == 3
#include "bvm_machine_typed_monitor.h"
#define MACHINE LZ_VM_GET(typed_monitor)
int board_adjust(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t raw, offset;
    return bvm_native_pop(frame, &raw) && bvm_native_pop(frame, &offset) &&
           bvm_native_push(frame, raw + offset) ? 1 : -1;
}

static bool execute(void)
{
    int32_t result;
    return bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, true, -2, 12, &result) == BVM_OK &&
           result == 12;
}
#elif PROFILE == 4
#include "bvm_machine_native_sample.h"
#define MACHINE LZ_VM_GET(native_sample)
int probe_check(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t value;
    return bvm_native_pop(frame, &value) && bvm_native_push(frame, value) ? 1 : -1;
}

static bool execute(void)
{
    const struct measurement src = {.current = {.count = 12}};
    struct measurement dest = {0};
    uint32_t result;
    return bvm_machine_native_sample_invoke(BVM_CALL_THREAD, &src, 3, &dest, &src.current,
                                             true, &result) == BVM_OK &&
           dest.current.count == 15 && result == 27;
}
#elif PROFILE == 5
#include "bvm_machine_owned_sample.h"
#define MACHINE LZ_VM_GET(owned_sample)
#include "package.inc.h"
static unsigned int defaults;
#if defined(PLANNED)
#include "bvm_vm_atomic.h"
static unsigned char scratch[BVM_MACHINE_OWNED_SAMPLE_SHARED_SCRATCH_BYTES];
static atomic_flag workspace_lock = ATOMIC_FLAG_INIT;
static const struct bvm_vm_workspace workspace = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(scratch, workspace_lock);
#endif

uint32_t board_adjust(void *user, struct calibration *temp, uint32_t delta,
                       const struct calibration *source)
{
    (void)user;
    if (temp == source || temp->board_value != source->board_value || temp->limit != source->limit) {
        return UINT32_MAX;
    }
    temp->limit = (uint16_t)((uint32_t)temp->limit + delta);
    return temp->limit;
}

uint32_t board_inspect(void *user, const struct calibration *value)
{
    (void)user;
    return value->board_value == 0 ? value->limit : UINT32_MAX;
}

uint32_t board_default(void *user, uint32_t value) { (void)user; ++defaults; return value; }

static bool execute(void)
{
    const struct sample src = {.calibration = {7, 813}};
    uint32_t result;
    if (bvm_machine_owned_sample_invoke(BVM_CALL_THREAD, &src, 4, false, &result) != BVM_OK ||
        result != 21 || defaults != 0 ||
        bvm_machine_owned_sample_invoke(BVM_CALL_THREAD, &src, 65536, true, &result) != BVM_ERR_LOCATION_RANGE ||
        result != 21 || defaults != 1 ||
        bvm_machine_owned_sample_invoke(BVM_CALL_THREAD, &src, 4, true, &result) != BVM_OK) {
        return false;
    }
    return result == 38 && defaults == 2 && src.calibration.limit == 7;
}
#elif PROFILE == 6 && defined(MONITORING)
#include "../monitoring/workload.h"

static bool execute(void)
{
    return reading(60, 10) && reading(61, 11) && reading(INT32_MAX, 12) &&
           alarms == 2 && displays == 1 && strcmp(displayed, "Early 11: 61 C") == 0;
}
#elif PROFILE == 6 && defined(ASCII_TEXT)
#include "bvm_machine_ascii_sample.h"
#include "package.inc.h"
#include <string.h>
#define MACHINE LZ_VM_GET(ascii_sample)
#if defined(PLANNED)
#include "bvm_vm_atomic.h"
static unsigned char scratch[BVM_MACHINE_ASCII_SAMPLE_SHARED_SCRATCH_BYTES];
static atomic_flag workspace_lock = ATOMIC_FLAG_INIT;
static const struct bvm_vm_workspace workspace = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(scratch, workspace_lock);
#endif

static unsigned int displays;
static bool bad_text;

void sample_adjust(void *user, struct calibration *calibration)
{
    (void)user;
    calibration->gain = 42;
}

int sample_check(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t fail;
    return bvm_native_pop(frame, &fail) && fail == 0u ? 0 : -1;
}

void sample_display(void *user, const char *text)
{
    (void)user;
    static const char *const expected[] = {"4294967295:-2147483648~", "", "", "Done"};
    if (displays >= sizeof(expected) / sizeof(expected[0]) || strcmp(text, expected[displays]) != 0) {
        bad_text = true;
    }
    ++displays;
}

int sample_display_frame(struct bvm_native_stack *frame, void *user)
{
    const char *text = bvm_native_read_text(frame);
    if (text == NULL) {
        return -1;
    }
    sample_display(user, text);
    return 0;
}

static bool execute(void)
{
    const struct reading input = {.calibration = {37}, .value = INT32_MIN};
    uint32_t result = 0;
    return bvm_machine_ascii_sample_invoke(BVM_CALL_THREAD, &input, false, &result) == BVM_OK &&
           result == 1 && displays == 4 && !bad_text && input.calibration.gain == 37 &&
           bvm_machine_ascii_sample_invoke(BVM_CALL_THREAD, &input, true, &result) == BVM_ERR_NATIVE_FAULT &&
           result == 1 && displays == 4;
}
#elif PROFILE == 6
#include "bvm_machine_indexed_sample.h"
#define MACHINE LZ_VM_GET(indexed_sample)
#include "package.inc.h"
#if defined(PLANNED)
#include "bvm_vm_atomic.h"
static unsigned char scratch[BVM_MACHINE_INDEXED_SAMPLE_SHARED_SCRATCH_BYTES];
static atomic_flag workspace_lock = ATOMIC_FLAG_INIT;
static const struct bvm_vm_workspace workspace = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(scratch, workspace_lock);
#endif

uint32_t board_index(void *user, uint32_t value) { (void)user; return value; }
uint32_t board_value(void *user, uint32_t value) { (void)user; return value; }
uint32_t board_apply(void *user, const struct channel *source, uint32_t limit, struct channel *destination)
{
    (void)user;
    destination->applied = source->duty < limit ? source->duty : limit;
    return destination->applied;
}

static bool execute(void)
{
    const struct sensor source = {.history = {4, 5, 6, 7}, .channels = {{.duty = 37}}};
    struct sensor destination = {.channels = {{.limit = 25, .enabled = true}}};
    uint32_t result = UINT32_MAX;
    return bvm_machine_indexed_sample_invoke(BVM_CALL_THREAD, &source, &destination, 3, 3, 11, false,
                                             &result) == BVM_OK &&
           result == 119 && destination.history[3] == 11 && destination.commands[3] == 11 &&
           bvm_machine_indexed_sample_invoke(BVM_CALL_THREAD, &source, &destination, 0, UINT32_MAX, 1, true,
                                             &result) == BVM_ERR_LOCATION_RANGE && result == 119 &&
           bvm_machine_indexed_sample_invoke(BVM_CALL_THREAD, &source, &destination, 0, 0, 0, true,
                                             &result) == BVM_OK &&
           result == 128 && destination.channels[0].duty == 37 && destination.channels[0].applied == 25;
}
#else
#error unsupported probe profile
#endif

static bool admit(void)
{
#if defined(PLANNED)
    const struct bvm_vm_load_result init = bvm_init_with_workspace(MACHINE, &workspace);
#else
    const struct bvm_vm_load_result init = bvm_init(MACHINE);
#endif
    if (init.status != BVM_OK) {
        return false;
    }
#if PROFILE == 5 || PROFILE == 6
    const struct bvm_behavior_image image = {replacement, sizeof(replacement)};
    return bvm_vm_load(MACHINE, &image).status == BVM_OK;
#else
    return true;
#endif
}

extern uint32_t data_start[], data_end[], data_load[], bss_start[], bss_end[];
extern uint32_t stack_begin[], stack_end[];

static void semihost(uint32_t operation, const void *argument)
{
    register uint32_t r0 __asm__("r0") = operation;
    register const void *r1 __asm__("r1") = argument;
    __asm__ volatile("bkpt 0xab" : "+r"(r0) : "r"(r1) : "memory");
}

/* Paint only the unused part of the stack below this measuring frame. Count
 * the deepest overwritten word, not a guarantee for unexecuted paths. */
__attribute__((noinline))
static uint32_t high_water(bool (*action)(void))
{
    uintptr_t sp;
    __asm__ volatile("mov %0, sp" : "=r"(sp));
    const uint32_t canary = UINT32_C(0x73c1285e);
    for (uintptr_t i = (uintptr_t)stack_begin; i < sp; i += 4) {
        *(volatile uint32_t *)i = canary;
    }
    if (!action()) {
        return UINT32_MAX;
    }
    uintptr_t i = (uintptr_t)stack_begin;
    while (i < sp && *(const volatile uint32_t *)i == canary) {
        i += 4;
    }
    return (uint32_t)(sp - i);
}

static void hex(uint32_t n)
{
    char text[11] = "0x00000000";
    for (unsigned int i = 0; i < 8; ++i) {
        text[9u - i] = "0123456789abcdef"[n & 15u];
        n >>= 4u;
    }
    semihost(4, text);
}

void reset(void)
{
    for (uintptr_t a = (uintptr_t)data_start, b = (uintptr_t)data_load;
         a < (uintptr_t)data_end; a += 4, b += 4) {
        *(volatile uint32_t *)a = *(const uint32_t *)b;
    }
    for (uintptr_t a = (uintptr_t)bss_start; a < (uintptr_t)bss_end; a += 4) {
        *(volatile uint32_t *)a = 0;
    }
    const uint32_t init = high_water(admit);
    const uint32_t run = init == UINT32_MAX ? UINT32_MAX : high_water(execute);
#if defined(MONITORING)
    const bool restored = run != UINT32_MAX && bvm_vm_restore(MACHINE).outcome == BVM_VM_INSTALLED &&
                          reading(80, 0) && reading(81, 1) && reading(100, 2) &&
                          alarms == 4 && displays == 2 && strcmp(displayed, "Alarm 1: 81 C") == 0;
#endif
    semihost(4, "vm=");
    hex(sizeof(struct bvm_vm));
    semihost(4, " admit=");
    hex(init);
    semihost(4, " invoke=");
    hex(run);
#if defined(PLANNED)
    semihost(4, " private=");
#if defined(MONITORING)
    hex(bvm_machine_monitoring_private_bytes());
#elif defined(ASCII_TEXT)
    hex(bvm_machine_ascii_sample_private_bytes());
#elif PROFILE == 6
    hex(bvm_machine_indexed_sample_private_bytes());
#else
    hex(bvm_machine_owned_sample_private_bytes());
#endif
    semihost(4, " group=");
    hex(sizeof(workspace) + sizeof(workspace_lock) + sizeof(scratch));
#endif
    semihost(4, "\n");
#if defined(MONITORING)
    const uint32_t exit_block[] = {0x20026, restored ? 0u : 1u};
#else
    const uint32_t exit_block[] = {0x20026, run == UINT32_MAX ? 1u : 0u};
#endif
    semihost(0x20, exit_block);
    for (;;) {}
}

__attribute__((section(".vectors"), used))
static const void *const vectors[] = {stack_end, (const void *)reset};
