/* Included in the experimental build-tree copy of bvm_vm.c only. */
struct arena_plan {
    struct bvm_package_storage execution;
    uint8_t *scratch;
    size_t bytes;
};

static bool plan_arena(struct arena_plan *plan, const struct bvm_vm *vm,
                       struct bvm_behavior_image image, unsigned bank)
{
    const struct bvm_vm_config *config = vm->private_config;
    const struct bvm_verified_package *active = vm->private_instance.private_view;
    /* The existing stack span covers the entire typed array for the VM's
     * overlap checks. Only the verified stack peak is passed to bvm_run. */
    uint32_t *cells = config->stack;
    const size_t capacity = config->stack_capacity;
    if (!cells || !capacity || config->data_capacity) return false;
#ifndef LZ_SHARED
    if (config->scratch_size) return false;
#endif

#ifdef LZ_UNIFIED_POOL
    /* BVMU: only delta is a physical cell. Field plans live in the views. */
    (void)image;
    const size_t data = 1;
    const size_t keep = active ? 2u : 0;
#else
    /* BVMP: this count is an untrusted sizing hint. The normal verifier checks
     * framing, actual capacity, signature, code, fuel and scratch separately. */
    const size_t data = image.size >= BVM_PACKAGE_HEADER_SIZE ? bvm_read_u16(image.bytes + 8) : 0;
    const size_t keep = active ? (size_t)active->private_slot_count + 1u : 0;
#endif
    if (data > capacity || keep > capacity) return false;
    plan->execution = (struct bvm_package_storage){
        .stack = cells, .stack_capacity = capacity - data,
        .data = data ? cells + (capacity - data) : NULL, .data_capacity = data,
        .bindings = config->bindings[bank], .binding_capacity = config->binding_capacity,
    };

    /* Protect the active suffix and cell zero (possible staged input or
     * unread result). The remaining bytes are idle until verification ends. */
    _Static_assert(_Generic((uint8_t)0, unsigned char: 1, default: 0),
                   "scratch access must use a character type");
    plan->scratch = (uint8_t *)(cells + (active ? 1 : 0));
    plan->bytes = (capacity - keep) * sizeof(*cells);
#ifdef LZ_SHARED
    /* Each verification needs one contiguous span. Never concatenate two
     * disjoint areas or borrow live bytes. The caller holds the scratch loan. */
    if (config->scratch_size >= plan->bytes) {
        plan->scratch = config->scratch;
        plan->bytes = config->scratch_size;
    }
#endif
#ifdef LZ_UNIFIED_POOL
    /* Preserve the earlier transfer manifest's independently advertised limits. */
    if (plan->bytes > LZ_SCRATCH_LIMIT) plan->bytes = LZ_SCRATCH_LIMIT;
    if (plan->execution.stack_capacity > LZ_STACK_LIMIT)
        plan->execution.stack_capacity = LZ_STACK_LIMIT;
#endif
    return true;
}
