#include "bvm_behavior_heavy.h"
#include "policy.h"

bool heavy_run(enum heavy_entry entry)
{
    static const uint32_t ids[] = {
        [HEAVY_TICK] = 0u,
        [HEAVY_PAUSE] = BVM_BEHAVIOR_HEAVY_ENTRY_PAUSE,
        [HEAVY_RESUME] = BVM_BEHAVIOR_HEAVY_ENTRY_RESUME,
        [HEAVY_RESET] = BVM_BEHAVIOR_HEAVY_ENTRY_RESET,
    };
    return bvm_exec_inst_entry(&bvm_behavior_heavy, BVM_CALL_THREAD, ids[entry]) == BVM_OK;
}
