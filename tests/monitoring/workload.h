/* Shared by the single-translation-unit QEMU and DK test drivers. */
#ifndef BVM_MONITORING_WORKLOAD_H
#define BVM_MONITORING_WORKLOAD_H

#include "board_api.h"
#include "bvm_machine_monitoring.h"
#include "bvm_vm_atomic.h"
#include "lz_vms.h"
#include <string.h>

#define MACHINE LZ_VM_GET(monitoring)
static const uint8_t replacement[] = {
#include "replacement/package.inc"
};
static unsigned char scratch[BVM_MACHINE_MONITORING_SHARED_SCRATCH_BYTES];
static atomic_flag workspace_lock = ATOMIC_FLAG_INIT;
static const struct bvm_vm_workspace workspace = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(scratch, workspace_lock);
static unsigned alarms, displays;
static char displayed[16];

void monitor_calibrate(void *user, struct calibration *value)
{
    (void)user;
    ++value->gain;
}

void monitor_alarm(void *user, const struct calibration *value)
{
    (void)user;
    if (value->gain == 8u) {
        ++alarms;
    }
}

void monitor_display(void *user, const char *message)
{
    (void)user;
    const size_t length = strlen(message);
    if (length < sizeof(displayed)) {
        memcpy(displayed, message, length + 1u);
        ++displays;
    }
}

static bool reading(int32_t temperature, uint32_t expected)
{
    const struct sensor_sample sample = {
        .valid = true, .temperature = temperature, .calibration = {.gain = 7u},
    };
    uint32_t count = 0;
    return bvm_machine_monitoring_invoke(BVM_CALL_THREAD, &sample, &count) == BVM_OK &&
           count == expected && sample.calibration.gain == 7u;
}

#endif
