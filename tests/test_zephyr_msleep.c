#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "bvm_machine_sleeper.c"

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #x); exit(1); } } while (0)

/* TEST_ADMISSION embeds a preload whose first byte is corrupted: initial
 * admission fails, leaving an initialized empty machine that holds the policy.
 * TEST_WIDE is preloaded with L=INT32_MAX and B=UINT32_MAX. */
#ifdef TEST_ADMISSION
#define TEST_INITIAL_STATUS BVM_ERR_ADMISSION
#else
#define TEST_INITIAL_STATUS BVM_OK
#endif

static int thread_token, other_token;
static k_tid_t current = &thread_token;
static bool isr, pre_kernel, sleepable = true, approved = true, qualified = true;
static bool inject_context_loss, reenter_from_hook;
static unsigned int calls, records, caller_checks, qualification_checks, hook_reentries;
static int32_t requested, recorded;
static int64_t backend;
static struct bvm_vm *const vm = &lz_vm_object_7_sleeper;

static bool qualify(const struct bvm_vm_config *config);
static bool caller(void);
static const struct bvm_zephyr_policy policy = {&thread_token, qualify, caller};

bool k_is_in_isr(void) { return isr; }
bool k_is_pre_kernel(void) { return pre_kernel; }
bool k_can_yield(void) { return sleepable; }
k_tid_t k_current_get(void) { return current; }
int32_t app_duration(void *user, uint32_t value)
{
    CHECK(user == NULL);
    if (inject_context_loss) {
        sleepable = false;
    }
    return bvm_cell_as_i32(value);
}
void app_remaining(void *user, int32_t value)
{
    CHECK(user == NULL);
    ++records;
    recorded = value;
}

/* When armed, a policy hook re-enters the dedicated entry points once, before
 * the core marks the VM busy. Both must report BUSY without running either
 * hook again. Disarming first keeps the probe bounded if the guard regresses. */
static void probe_hook_reentry(void)
{
    if (!reenter_from_hook) {
        return;
    }
    reenter_from_hook = false;
    const unsigned int callers = caller_checks, qualifiers = qualification_checks;
    CHECK(bvm_machine_sleeper_run() == BVM_ERR_BUSY);
    CHECK(bvm_machine_sleeper_init(&policy).status == BVM_ERR_BUSY);
    CHECK(caller_checks == callers && qualification_checks == qualifiers);
    ++hook_reentries;
}

static bool qualify(const struct bvm_vm_config *config)
{
    ++qualification_checks;
    probe_hook_reentry();
    /* Stub-only qualification: exact complete registry, no hidden lock/state
     * changes in either application wrapper on any normal return. NOT target
     * kernel/configuration evidence. */
    return qualified && config->native_count == 3 &&
        config->natives[0].call == bvm_manifest_adapter_1 &&
        config->natives[1].call == bvm_manifest_adapter_2;
}
static bool caller(void)
{
    ++caller_checks;
    probe_hook_reentry();
    return approved;
}

int64_t k_msleep(int32_t duration)
{
    ++calls;
    requested = duration;
    /* Same-instance reentry during native execution, through the generated
     * entry points and the library directly, reports BUSY before either
     * policy hook runs, even hooks that would reject. */
    const bool was_approved = approved, was_qualified = qualified;
    const unsigned int callers = caller_checks, qualifiers = qualification_checks;
    approved = false;
    qualified = false;
    CHECK(bvm_machine_sleeper_run() == BVM_ERR_BUSY);
    CHECK(bvm_machine_sleeper_init(&policy).status == BVM_ERR_BUSY);
    CHECK(bvm_zephyr_run(vm, &policy) == BVM_ERR_BUSY);
    CHECK(bvm_zephyr_init(vm, &bvm_machine_sleeper_config, NULL, &policy).status ==
          BVM_ERR_BUSY);
    CHECK(caller_checks == callers && qualification_checks == qualifiers);
    approved = was_approved;
    qualified = was_qualified;
    CHECK(bvm_vm_push_u32(vm, 1) == BVM_ERR_BUSY);
    CHECK(bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_ERR_BUSY);
    CHECK(bvm_vm_load(vm, &vm->private_image).status == BVM_ERR_BUSY);
    CHECK(bvm_vm_deinit(vm) == BVM_ERR_BUSY);
    return backend;
}

static void init_and_release(void)
{
    const struct bvm_zephyr_policy local_policy = {&thread_token, qualify, caller};
    CHECK(bvm_machine_sleeper_init(&local_policy).status == TEST_INITIAL_STATUS);
    CHECK(bvm_vm_deinit(vm) == BVM_OK);
}

/* The volatile indirect call keeps the local policy in a separate stack frame
 * even in Release builds, for ASan's stack-use-after-return regression. */
static void (*volatile init_and_release_call)(void) = init_and_release;

int main(int argc, char **argv)
{
    CHECK(argc == 2);
    FILE *file = fopen(argv[1], "rb");
    CHECK(file != NULL);
    uint8_t bytes[4096];
    const size_t size = fread(bytes, 1, sizeof(bytes), file);
    CHECK(!ferror(file) && feof(file));
    CHECK(fclose(file) == 0);
#ifndef TEST_EMPTY
    CHECK(size == sizeof(bvm_machine_sleeper_package));
#ifdef TEST_ADMISSION
    CHECK(bytes[0] != bvm_machine_sleeper_package[0]);
    CHECK(memcmp(bytes + 1, bvm_machine_sleeper_package + 1, size - 1u) == 0);
#else
    CHECK(memcmp(bytes, bvm_machine_sleeper_package, size) == 0);
#endif
#endif
    CHECK(bvm_init(vm).status == BVM_ERR_ARGUMENT);
    /* Missing policy members are rejected before qualification. */
    const struct bvm_zephyr_policy no_thread = {NULL, qualify, caller};
    const struct bvm_zephyr_policy no_qualify = {&thread_token, NULL, caller};
    const struct bvm_zephyr_policy no_caller = {&thread_token, qualify, NULL};
    unsigned int qualifiers = qualification_checks;
    CHECK(bvm_machine_sleeper_init(NULL).status == BVM_ERR_ARGUMENT);
    CHECK(bvm_machine_sleeper_init(&no_thread).status == BVM_ERR_ARGUMENT);
    CHECK(bvm_machine_sleeper_init(&no_qualify).status == BVM_ERR_ARGUMENT);
    CHECK(bvm_machine_sleeper_init(&no_caller).status == BVM_ERR_ARGUMENT);
    CHECK(vm->private_config == NULL && qualification_checks == qualifiers);
    /* The qualify hook re-enters both entry points before the VM exists. */
    qualified = false;
    reenter_from_hook = true;
    CHECK(bvm_machine_sleeper_init(&policy).status == BVM_ERR_ARGUMENT);
    CHECK(hook_reentries == 1u && !reenter_from_hook);
    CHECK(vm->private_config == NULL);
    qualified = true;
    /* The adapter rejects a mismatched wrapper or .user before qualification. */
    struct bvm_vm_config bad = bvm_machine_sleeper_config;
    struct bvm_native_authority natives[3];
    memcpy(natives, bad.natives, sizeof(natives));
    bad.natives = natives;
    qualifiers = qualification_checks;
    natives[2].user = (void *)&policy;
    CHECK(bvm_zephyr_init(vm, &bad, NULL, &policy).status == BVM_ERR_ARGUMENT);
    natives[2] = bvm_machine_sleeper_config.natives[2];
    natives[2].call = natives[0].call;
    CHECK(bvm_zephyr_init(vm, &bad, NULL, &policy).status == BVM_ERR_ARGUMENT);
    CHECK(qualification_checks == qualifiers);
    CHECK(bvm_machine_sleeper_init(&policy).status == TEST_INITIAL_STATUS);
#if defined(TEST_EMPTY) || defined(TEST_ADMISSION)
    CHECK(bvm_vm_push_u32(vm, 0) == BVM_ERR_NO_PROGRAM);
    const struct bvm_behavior_image candidate = {bytes, size};
    CHECK(bvm_vm_load(vm, &candidate).status == BVM_OK);
#endif
    CHECK(bvm_vm_push_u32(vm, 0) == BVM_OK);
    CHECK(bvm_zephyr_run(vm, NULL) == BVM_ERR_CONTEXT);
    CHECK(bvm_zephyr_run(vm, &no_caller) == BVM_ERR_CONTEXT);
    /* The caller hook re-enters both entry points, then refuses the call. */
    approved = false;
    reenter_from_hook = true;
    CHECK(bvm_machine_sleeper_run() == BVM_ERR_CONTEXT);
    CHECK(hook_reentries == 2u && !reenter_from_hook);
    approved = true;
    current = &other_token;
    CHECK(bvm_machine_sleeper_run() == BVM_ERR_CONTEXT);
    current = &thread_token;
    isr = true;
    CHECK(bvm_machine_sleeper_run() == BVM_ERR_CONTEXT);
    isr = false;
    pre_kernel = true;
    CHECK(bvm_machine_sleeper_run() == BVM_ERR_CONTEXT);
    pre_kernel = false;
    sleepable = false;
    CHECK(bvm_machine_sleeper_run() == BVM_ERR_CONTEXT);
    sleepable = true;
    CHECK(calls == 0);
    CHECK(bvm_machine_sleeper_run() == BVM_OK); /* staged zero preserved */
    CHECK(calls == 1 && requested == 0 && records == 1 && recorded == 0);
    uint32_t result;
    CHECK(bvm_vm_pop_u32(vm, &result) == BVM_OK && result == 0);
    /* Deliberate violation of the approved co-binding invariant: the wrapper
     * still refuses a detectable loss of eligibility immediately before sleep. */
    inject_context_loss = true;
    CHECK(bvm_vm_push_u32(vm, 1) == BVM_OK);
    CHECK(bvm_machine_sleeper_run() == BVM_ERR_NATIVE_FAULT);
    CHECK(calls == 1);
    inject_context_loss = false;
    sleepable = true;
    /* Requests outside 0..L fault before the kernel. Backend results are
     * published exactly inside the i32 range, including both endpoints and
     * negative values; outside it they fault after the completed sleep. */
    const uint32_t limit = bvm_machine_sleeper_msleep.max_call_ms;
    const struct {
        uint32_t request;
        int64_t backend;
        bool sleeps;
        bool publishes;
    } cases[] = {
        {1u, 7, true, true},
        {limit, 7, true, true},
        {limit + 1u, 7, false, false},
        {UINT32_C(0x80000000), 7, false, false},
        {UINT32_MAX, 7, false, false},
        {5u, INT32_MAX, true, true},
        {5u, (int64_t)INT32_MAX + 1, true, false},
        {6u, INT32_MIN, true, true},
        {6u, (int64_t)INT32_MIN - 1, true, false},
        {7u, -1, true, true},
        {8u, 0, true, true},
        {2u, 7, true, true},
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        const unsigned int before = calls, prior_records = records;
        backend = cases[i].backend;
        CHECK(bvm_vm_push_u32(vm, cases[i].request) == BVM_OK);
        const enum bvm_status status = bvm_machine_sleeper_run();
        CHECK(calls == before + (cases[i].sleeps ? 1u : 0u));
        if (cases[i].sleeps) {
            CHECK(requested == (int32_t)cases[i].request);
        }
        if (cases[i].publishes) {
            CHECK(status == BVM_OK && records == prior_records + 1u);
            CHECK(recorded == (int32_t)cases[i].backend);
            CHECK(bvm_vm_pop_u32(vm, &result) == BVM_OK && result == cases[i].request);
        } else {
            CHECK(status == BVM_ERR_NATIVE_FAULT && records == prior_records);
            CHECK(bvm_vm_pop_u32(vm, &result) == BVM_ERR_NO_RESULT);
        }
    }
    CHECK(bvm_vm_deinit(vm) == BVM_OK);
    init_and_release_call();
    const unsigned int callers_before = caller_checks;
    const unsigned int qualifiers_before = qualification_checks;
    CHECK(bvm_machine_sleeper_run() == BVM_ERR_ARGUMENT);
    CHECK(caller_checks == callers_before && qualification_checks == qualifiers_before);
    /* Rejected re-init must not revive the previous expired policy loan. */
    CHECK(bvm_machine_sleeper_init(NULL).status == BVM_ERR_ARGUMENT);
    CHECK(bvm_machine_sleeper_run() == BVM_ERR_ARGUMENT);
    CHECK(caller_checks == callers_before && qualification_checks == qualifiers_before);
    qualified = false;
    CHECK(bvm_machine_sleeper_init(&policy).status == BVM_ERR_ARGUMENT);
    qualified = true;
    CHECK(bvm_machine_sleeper_run() == BVM_ERR_ARGUMENT);
    CHECK(caller_checks == callers_before);
    CHECK(qualification_checks == qualifiers_before + 1u);
    CHECK(bvm_machine_sleeper_init(&policy).status == TEST_INITIAL_STATUS);
    CHECK(bvm_vm_deinit(vm) == BVM_OK);
    puts("generated CLI/package/adapter stub tests passed");
    return 0;
}
