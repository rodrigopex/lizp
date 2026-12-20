#include "policy.h"

#include "bvm_behavior_climate.h"
#include "bvm_behavior_fault.h"
#include "bvm_behavior_report.h"

bool policy_set_low_power(bool enabled)
{
    const uint32_t entry = enabled ? BVM_BEHAVIOR_CLIMATE_ENTRY_LOW_POWER
                                   : BVM_BEHAVIOR_CLIMATE_ENTRY_NORMAL_POWER;
    return bvm_exec_inst_entry(&bvm_behavior_climate, BVM_CALL_THREAD, entry) == BVM_OK;
}

bool policy_tick(void)
{
    return bvm_exec_inst(&bvm_behavior_fault, BVM_CALL_THREAD) == BVM_OK &&
           bvm_exec_inst(&bvm_behavior_climate, BVM_CALL_THREAD) == BVM_OK &&
           bvm_exec_inst(&bvm_behavior_report, BVM_CALL_THREAD) == BVM_OK;
}
