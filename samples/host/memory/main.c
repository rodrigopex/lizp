#include "board_api.h"
#include "bvm_isa_v0.h"
#include "bvm_machine_automatic.h"
#include "bvm_machine_bounded.h"
#include "bvm_machine_sealed.h"
#include "bvm_machine_vacant.h"
#include "bvm_vm_atomic.h"
#include "lz_vms.h"

#include <stdio.h>
#include <string.h>

#define CHECK(ok) do { \
    if (!(ok)) { fprintf(stderr, "memory sample:%d: %s\n", __LINE__, #ok); return 1; } \
} while (0)

/* automatic's report is the largest minimum in this group. Allocate it once. */
static unsigned char scratch[BVM_MACHINE_AUTOMATIC_SHARED_SCRATCH_BYTES];
static atomic_flag group_lock = ATOMIC_FLAG_INIT;
static const struct bvm_vm_workspace group = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(scratch, group_lock);
static unsigned char too_short[sizeof(scratch) - 1u];
static atomic_flag short_lock = ATOMIC_FLAG_INIT;
static const struct bvm_vm_workspace short_group = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(too_short, short_lock);

static const uint8_t twice_bytes[] = {
#include "twice/package.inc"
};
static const uint8_t dense_bytes[] = {
#include "dense/package.inc"
};
static const uint8_t deep_bytes[] = {
#include "deep/package.inc"
};
static const uint8_t huge_bytes[] = {
#include "huge/package.inc"
};
static const struct bvm_behavior_image twice = {twice_bytes, sizeof(twice_bytes)};
static const struct bvm_behavior_image dense = {dense_bytes, sizeof(dense_bytes)};
static const struct bvm_behavior_image deep = {deep_bytes, sizeof(deep_bytes)};
static const struct bvm_behavior_image huge = {huge_bytes, sizeof(huge_bytes)};
static uint8_t malformed_bytes[sizeof(deep_bytes)];
static const struct bvm_behavior_image malformed = {malformed_bytes, sizeof(malformed_bytes)};
static uint8_t bad_binding_bytes[sizeof(twice_bytes)];
static const struct bvm_behavior_image bad_binding = {bad_binding_bytes, sizeof(bad_binding_bytes)};

uint32_t board_add(void *user, uint32_t left, uint32_t right)
{
    (void)user;
    return left + right;
}

uint32_t board_scale(void *user, uint32_t value)
{
    (void)user;
    return 2u * value;
}

static bool pop_is(struct bvm_vm *vm, uint32_t expected)
{
    uint32_t value;
    return bvm_vm_pop_u32(vm, &value) == BVM_OK && value == expected;
}

static bool invoke_is(struct bvm_vm *vm, uint32_t input, uint32_t expected)
{
    return bvm_vm_push_u32(vm, input) == BVM_OK &&
           bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_OK && pop_is(vm, expected);
}

static bool rejected(struct bvm_vm_load_result load, enum bvm_package_admission reason)
{
    return load.status == BVM_ERR_ADMISSION && load.admission == reason;
}

static int add_frame(struct bvm_native_stack *frame, void *user)
{
    uint32_t right, left;
    return bvm_native_pop(frame, &right) && bvm_native_pop(frame, &left) &&
           bvm_native_push(frame, board_add(user, left, right)) ? 1 : -1;
}

static int scale_frame(struct bvm_native_stack *frame, void *user)
{
    uint32_t value;
    return bvm_native_pop(frame, &value) && bvm_native_push(frame, board_scale(user, value)) ? 1 : -1;
}

static int caller_provisioned(void)
{
    struct bvm_vm vm = {0};
    static uint32_t cells[64];
    static const struct bvm_vm_arena arena = BVM_VM_ARENA_INITIALIZER(cells, 0);
    static unsigned char tiny_bytes[1];
    static atomic_flag tiny_lock = ATOMIC_FLAG_INIT;
    static const struct bvm_vm_workspace tiny = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(tiny_bytes, tiny_lock);
    struct bvm_vm_workspace overlapping = tiny;
    static const uint8_t types[] = {BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32};
    static const struct bvm_native_authority grants[] = {
        {17, BVM_NATIVE_NONBLOCKING, {2, 1, types}, add_frame, NULL},
        {18, BVM_NATIVE_NONBLOCKING, {1, 1, types}, scale_frame, NULL},
    };
    static const struct bvm_native_authority *bank[2][2];
    const struct bvm_vm_config config = {
        .interface_id = 9601, .signature = {1, 1, types}, .natives = grants, .native_count = 2,
        .fuel_ceiling = 160, .package_limit = 1024, .stack_capacity = 64, .data_capacity = 64,
        .bindings = {bank[0], bank[1]}, .binding_capacity = 2, .arena = &arena,
    };
    struct bvm_behavior_image initial = twice;
    overlapping.bytes = (unsigned char *)&cells;
    overlapping.size = sizeof(cells);
    CHECK(bvm_vm_init_planned(&vm, &config, &initial, false, &overlapping).status == BVM_ERR_ARGUMENT);
    overlapping = tiny;
    overlapping.lock = &cells;
    overlapping.lock_size = sizeof(cells);
    CHECK(bvm_vm_init_planned(&vm, &config, &initial, false, &overlapping).status == BVM_ERR_ARGUMENT);
    /* Even with no declared minimum and ample idle private cells, preloads
     * must verify using the shared span alone. Failure does not initialize. */
    CHECK(rejected(bvm_vm_init_planned(&vm, &config, &initial, false, &tiny), BVM_PACKAGE_VERIFY_SCRATCH));
    CHECK(bvm_vm_init_planned(&vm, &config, &initial, false, &group).status == BVM_OK);
    initial = (struct bvm_behavior_image){0}; /* The descriptor is not retained. */
    CHECK(bvm_vm_load(&vm, &dense).status == BVM_OK && invoke_is(&vm, 3, 6));
    CHECK(bvm_vm_load(&vm, &twice).status == BVM_ERR_ARGUMENT); /* Overlaps only the preload. */
    CHECK(bvm_vm_restore(&vm).outcome == BVM_VM_INSTALLED && invoke_is(&vm, 5, 10));
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
    return 0;
}

int main(void)
{
    struct bvm_vm *const automatic = LZ_VM_GET(automatic);
    struct bvm_vm *const vm = LZ_VM_GET(bounded);
    struct bvm_vm *const vacant = LZ_VM_GET(vacant);
    struct bvm_vm *const sealed = LZ_VM_GET(sealed);
    struct bvm_vm_transition update;

    CHECK(bvm_machine_bounded_private_bytes() <= BVM_MACHINE_BOUNDED_PRIVATE_CAP_BYTES);
    printf("private bytes: automatic=%zu sealed=%zu bounded=%zu (%zu cells) vacant=%zu; "
           "group descriptor=%zu scratch=%zu\n",
           bvm_machine_automatic_private_bytes(), bvm_machine_sealed_private_bytes(),
           bvm_machine_bounded_private_bytes(), bvm_machine_bounded_arena_cells(),
           bvm_machine_vacant_private_bytes(), sizeof(group) + sizeof(group_lock), sizeof(scratch));

    CHECK(bvm_init(vm).status == BVM_ERR_ARGUMENT);
    CHECK(rejected(bvm_init_with_workspace(vm, &short_group), BVM_PACKAGE_VERIFY_SCRATCH));
    CHECK(bvm_init_with_workspace(automatic, &group).status == BVM_OK);
    CHECK(bvm_init_with_workspace(vm, &group).status == BVM_OK);
    CHECK(bvm_init_with_workspace(sealed, &group).status == BVM_OK);
    CHECK(bvm_vm_force_load(sealed, &twice).load.status == BVM_ERR_SEALED);
    CHECK(bvm_vm_restore(sealed).load.status == BVM_ERR_SEALED);

    CHECK(bvm_vm_workspace_try_acquire(&group));
    CHECK(!bvm_vm_workspace_try_acquire(&group));
    CHECK(bvm_init_with_workspace(vacant, &group).status == BVM_ERR_BUSY);
    update = bvm_vm_force_load(vm, &deep);
    CHECK(update.load.status == BVM_ERR_BUSY && update.outcome == BVM_VM_UNCHANGED);
    CHECK(bvm_vm_restore(vm).load.status == BVM_ERR_BUSY);
    CHECK(invoke_is(vm, 2, 2) && invoke_is(automatic, 5, 5));
    bvm_vm_workspace_release(&group);
    CHECK(bvm_init_with_workspace(vacant, &group).status == BVM_OK);
    CHECK(bvm_vm_restore(vacant).load.status == BVM_ERR_NO_PROGRAM);
    const struct bvm_behavior_image overlap = {(const uint8_t *)scratch, sizeof(scratch)};
    CHECK(bvm_vm_load(vacant, &overlap).status == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_load(automatic, &twice).status == BVM_OK && invoke_is(automatic, 7, 14));
    CHECK(bvm_vm_restore(automatic).outcome == BVM_VM_INSTALLED && invoke_is(automatic, 3, 3));

    /* Mutate the low byte of the sole entry's fuel claim (wire v1, 50 + 8).
     * Framing and decode succeed, but full verification must reject it. */
    memcpy(malformed_bytes, deep_bytes, sizeof(deep_bytes));
    ++malformed_bytes[58];
    memcpy(bad_binding_bytes, twice_bytes, sizeof(twice_bytes));
    ++bad_binding_bytes[58];
    CHECK(bvm_vm_push_u32(vm, 3) == BVM_OK);
    CHECK(rejected(bvm_vm_load(vm, &bad_binding), BVM_PACKAGE_FUEL_CLAIM));
    CHECK(rejected(bvm_vm_load(vm, &malformed), BVM_PACKAGE_FUEL_CLAIM));
    CHECK(bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_OK && pop_is(vm, 5));

    /* The force request has enough idle scratch: no eviction is needed. */
    update = bvm_vm_force_load(vm, &dense);
    CHECK(update.load.status == BVM_OK && update.outcome == BVM_VM_INSTALLED);
    CHECK(bvm_vm_push_u32(vm, 3) == BVM_OK && bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_OK);
    CHECK(bvm_vm_load(vm, &dense).status == BVM_ERR_ARGUMENT); /* Active image overlap. */
    update = bvm_vm_force_load(vm, &huge);
    CHECK(rejected(update.load, BVM_PACKAGE_VERIFY_SCRATCH) && update.outcome == BVM_VM_UNCHANGED);
    CHECK(pop_is(vm, 6)); /* An unread result survived a force preflight failure. */
    CHECK(bvm_vm_push_u32(vm, 2) == BVM_OK);
    CHECK(rejected(bvm_vm_load(vm, &deep), BVM_PACKAGE_VERIFY_SCRATCH));
    CHECK(bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_OK && pop_is(vm, 10));

    update = bvm_vm_force_load(vm, &deep);
    CHECK(update.load.status == BVM_OK && update.outcome == BVM_VM_FORCED);
    CHECK(invoke_is(vm, 2, 17));

    CHECK(bvm_vm_load(vm, &dense).status == BVM_OK);
    CHECK(invoke_is(vm, 4, 8));
    update = bvm_vm_force_load(vm, &malformed);
    CHECK(rejected(update.load, BVM_PACKAGE_FUEL_CLAIM) && update.outcome == BVM_VM_RECOVERED);
    CHECK(invoke_is(vm, 2, 2)); /* Fresh preload, not the old accumulator. */

    CHECK(bvm_vm_load(vacant, &dense).status == BVM_OK && invoke_is(vacant, 4, 8));
    update = bvm_vm_force_load(vacant, &malformed);
    CHECK(rejected(update.load, BVM_PACKAGE_FUEL_CLAIM) && update.outcome == BVM_VM_EMPTY);
    CHECK(bvm_vm_push_u32(vacant, 1) == BVM_ERR_NO_PROGRAM);
    CHECK(bvm_vm_load(vacant, &deep).status == BVM_OK && invoke_is(vacant, 6, 21));

    CHECK(bvm_vm_load(vm, &dense).status == BVM_OK && invoke_is(vm, 6, 12));
    CHECK(bvm_vm_restore(vm).outcome == BVM_VM_INSTALLED && invoke_is(vm, 7, 7));
    CHECK(bvm_vm_deinit(vm) == BVM_OK && bvm_vm_deinit(vacant) == BVM_OK &&
          bvm_vm_deinit(automatic) == BVM_OK && bvm_vm_deinit(sealed) == BVM_OK);
    CHECK(caller_provisioned() == 0);
    puts("safe, forced, recovered, empty and busy transitions verified");
    return 0;
}
