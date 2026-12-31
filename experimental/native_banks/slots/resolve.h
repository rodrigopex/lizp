/* Included only in the build-tree copy of bvm_vm.c. */
#include "bvm_package_internal.h"
#include <string.h>

static enum bvm_package_admission resolve_slots(
    struct bvm_verified_package *view, const struct bvm_vm_config *config,
    const uint8_t *ids, uint8_t count)
{
    if (!count) return BVM_PACKAGE_ACCEPT;
    if (count > view->private_slot_count || !config->fields) return BVM_PACKAGE_FORMAT;
    struct slot_plan *plan = &view->plan;
    plan->catalog = config->fields;
    plan->locals = (uint16_t)(view->private_slot_count - count);
    /* Sorted unique imports; package ordinals never select addresses directly. */
    size_t next = 0;
    for (size_t i = 0; i < count; ++i) {
        if (i && ids[i - 1] >= ids[i]) return BVM_PACKAGE_FORMAT;
        while (next < config->field_count && config->fields[next].id < ids[i]) ++next;
        if (next == config->field_count || config->fields[next].id != ids[i])
            return BVM_PACKAGE_INTERFACE;
        const uint8_t *slot = view->private_slots + (plan->locals + i) * BVM_PACKAGE_SLOT_SIZE;
        const uint8_t type = config->fields[next].kind == ALARM ? BVM_LITERAL_BOOL : BVM_LITERAL_U32;
        if (*slot != type || bvm_read_u32(slot + 1) != 0) return BVM_PACKAGE_INTERFACE;
        plan->index[i] = (uint8_t)next;
    }

    /* The stock verifier has already checked every instruction, including
     * boundaries, slot indices and typed stack effects. Check write grants
     * before committing the inactive view, even on conditional paths. */
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    const struct bvm_package_entry body = bvm_package_next_entry(&cursor);
    for (size_t pc = 0; pc < body.length; pc += bvm_instruction_width(body.code[pc])) {
        if (body.code[pc] != BVM_OP_STORE) continue;
        const uint16_t slot = bvm_read_u16(body.code + pc + 1);
        if (slot >= plan->locals && plan->catalog[plan->index[slot - plan->locals]].kind == LIMIT)
            return BVM_PACKAGE_CAPABILITY;
    }
    return BVM_PACKAGE_ACCEPT;
}
