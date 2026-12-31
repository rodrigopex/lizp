/* Trial integration for the generated VMs in storage.h. The application
 * serializes each instance; the workspace lock is shared across instances. */
#include "bvm_package_internal.h"

enum lz_outcome {
    LZ_UNCHANGED,       /* Includes contention and preflight failures. */
    LZ_INSTALLED,
    LZ_FORCED,          /* Installation needed the old state's storage. */
    LZ_RECOVERED,       /* Candidate failed; preload started with fresh state. */
    LZ_EMPTY            /* Candidate failed after discard; no active behavior. */
};

struct lz_transition {
    struct bvm_vm_load_result load;
    enum lz_outcome outcome;
};

static bool acquire_workspace(void)
{
    return !atomic_flag_test_and_set_explicit(&workspace.busy, memory_order_acquire);
}

static void release_workspace(void)
{
    atomic_flag_clear_explicit(&workspace.busy, memory_order_release);
}

/* Only for immutable v1 images after admission or VERIFY_SCRATCH. At that
 * point framing, single-body signature, capacities and decode have passed.
 * Recount rather than trusting a host-supplied workspace requirement. */
static bool fits_scratch(lz_behavior image, size_t available)
{
    if (image.size < BVM_PACKAGE_HEADER_SIZE + BVM_PACKAGE_ENTRY_PREFIX) return false;
    const uint16_t length = bvm_read_u16(image.bytes + 12);
    if (length == 0u || length > image.size - BVM_PACKAGE_HEADER_SIZE) return false;
    const uint16_t stack = bvm_read_u16(image.bytes + BVM_PACKAGE_HEADER_SIZE + 6);
    const uint8_t *code = image.bytes + image.size - length;
    uint16_t instructions = 0;
    for (size_t pc = 0; pc < length; ++instructions) {
        const size_t width = bvm_instruction_width(code[pc]);
        if (!width || width > length - pc) return false;
        pc += width;
    }
    return bvm_package_workspace_fits(available, length, instructions, stack);
}

/* A different image must not pin any part of the reserved recovery image:
 * the normal loader rejects any overlap with the currently active bytes. */
static bool conflicts_with_preload(const lz_behavior *preload, lz_behavior image)
{
    if (!preload || !image.bytes || !image.size) return false;
    if (preload->bytes == image.bytes) return preload->size != image.size;
    for (size_t i = 1; i < preload->size; ++i)
        if (preload->bytes + i == image.bytes) return true;
    for (size_t i = 1; i < image.size; ++i)
        if (image.bytes + i == preload->bytes) return true;
    return false;
}

static struct bvm_vm_load_result lz_init(const struct bvm_vm_provision *target)
{
    if (!acquire_workspace()) return (struct bvm_vm_load_result){.status = BVM_ERR_BUSY};
    struct bvm_vm_load_result r = bvm_vm_init(target->object, target->config, target->initial);
    /* Once checked, a firmware preload can always be readmitted using shared
     * scratch alone, even if every private cell belongs to the active image. */
    if (r.status == BVM_OK && target->initial &&
        !fits_scratch(*target->initial, target->config->scratch_size))
        r = (struct bvm_vm_load_result){BVM_ERR_ADMISSION, BVM_PACKAGE_VERIFY_SCRATCH};
    if (r.status == BVM_ERR_ADMISSION) (void)bvm_vm_deinit(target->object);
    release_workspace();
    return r;
}

static struct lz_transition install_locked(const struct bvm_vm_provision *target,
                                            const lz_behavior *candidate, bool force)
{
    lz_vm *vm = target->object;
    const struct bvm_vm_config *cfg = target->config;
    if (!candidate || vm->private_config != cfg)
        return (struct lz_transition){.load.status = BVM_ERR_ARGUMENT};
    /* Copy before verification: the descriptor itself is borrowed only
     * during the call. The package bytes must be immutable and disjoint. */
    const lz_behavior image = *candidate;
    if (image.size <= cfg->package_limit && conflicts_with_preload(target->initial, image))
        return (struct lz_transition){.load.status = BVM_ERR_ARGUMENT};
    struct bvm_vm_load_result r = bvm_vm_load(vm, &image);
    if (r.status == BVM_OK) return (struct lz_transition){r, LZ_INSTALLED};
    if (!force || r.status != BVM_ERR_ADMISSION || r.admission != BVM_PACKAGE_VERIFY_SCRATCH ||
        !vm->private_instance.private_view || !fits_scratch(image, cfg->stack_capacity * sizeof(uint32_t)))
        return (struct lz_transition){r, LZ_UNCHANGED};

    /* Point of no return. No stale staged input, result or state may survive.
     * Re-run the complete verifier, never execute a partially checked view. */
    enum bvm_status status = bvm_vm_deinit(vm);
    if (status != BVM_OK) return (struct lz_transition){.load.status = status};
    r = bvm_vm_init(vm, cfg, &image);
    if (r.status == BVM_OK) return (struct lz_transition){r, LZ_FORCED};
    if (target->initial && bvm_vm_load(vm, target->initial).status == BVM_OK)
        return (struct lz_transition){r, LZ_RECOVERED};
    return (struct lz_transition){r, LZ_EMPTY};
}

static struct lz_transition transition(const struct bvm_vm_provision *target,
                                       const lz_behavior *candidate, bool force)
{
    if (!acquire_workspace()) return (struct lz_transition){.load.status = BVM_ERR_BUSY};
    struct lz_transition result = install_locked(target, candidate, force);
    release_workspace();
    return result;
}

#define LZ_TARGET(n, image, ...)                                               \
    static const struct bvm_vm_provision n##_target = {                         \
        LZ_VM_GET(n), &n##_config, image                                       \
    };
LZ_MACHINES(LZ_TARGET)
#define LZ_VM_INIT(n) lz_init(&n##_target)
#define LZ_VM_LOAD(n, image) transition(&n##_target, (image), false)
#define LZ_VM_FORCE_LOAD(n, image) transition(&n##_target, (image), true)
#define LZ_VM_RESTORE(n) transition(&n##_target, n##_target.initial, false)
