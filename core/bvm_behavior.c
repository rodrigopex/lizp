#include "bvm_behavior.h"
#include "bvm_package_internal.h"

enum bvm_status bvm_exec_inst(struct bvm_behavior *instance, enum bvm_call_context context)
{
    return bvm_exec_inst_entry(instance, context, 0u);
}

enum bvm_status bvm_exec_inst_entry(struct bvm_behavior *instance, enum bvm_call_context context,
                                    uint32_t entry_id)
{
    if (instance == NULL || instance->config == NULL) {
        return BVM_ERR_ARGUMENT;
    }
    if (context != BVM_CALL_THREAD && context != BVM_CALL_INLINE) {
        return BVM_ERR_CONTEXT;
    }
#ifdef BVM_TRUSTED_EMBEDDED
    if (instance->private_busy) {
        return BVM_ERR_BUSY;
    }
    const struct bvm_behavior_config *config = instance->config;
    for (size_t i = 0u; i < config->entry_count; ++i) {
        const struct bvm_linked_entry *entry = &config->entries[i];
        if (entry->id != entry_id) {
            continue;
        }
        if (context != (entry->profile == BVM_PROFILE_INLINE ? BVM_CALL_INLINE : BVM_CALL_THREAD)) {
            return BVM_ERR_CONTEXT;
        }
        if (entry->argc != 0u) {
            return BVM_ERR_ARGUMENT;
        }
        const struct bvm_execution execution = {
            .code = entry->code, .code_size = entry->length,
            .stack = config->stack, .stack_capacity = entry->stack_cells,
            .data = config->data, .data_capacity = config->data_cells,
            .native_count = config->native_count, .raw_natives = config->natives,
            .code_validated = true,
        };
        size_t result_count = 0u;
        instance->private_busy = true;
        const enum bvm_status status = bvm_run(&execution, 0u, 0u, &result_count);
        instance->private_busy = false;
        return status;
    }
    return BVM_ERR_NO_ENTRY;
#else
    if (!instance->private_initialized) {
        const struct bvm_behavior_config *const config = instance->config;
        if (bvm_package_verify(&instance->private_view, config->bytes, config->size,
                               &config->authority, &config->storage,
                               config->scratch, config->scratch_size) != BVM_PACKAGE_ACCEPT) {
            return BVM_ERR_ADMISSION;
        }
        const enum bvm_status status =
            bvm_package_init(&instance->private_instance, &instance->private_view);
        if (status != BVM_OK) {
            return status;
        }
        instance->private_initialized = true;
    }
    return bvm_exec_entry(&instance->private_instance, &entry_id, context, NULL, 0u);
#endif
}
