#include "sensor.h"
#include "lz_vms.h"

#include <stdio.h>

struct sensor_sample current_sample;
const struct calibration factory_calibration = {.scale = 1};
static int32_t last_alarm;

int32_t sensor_read(struct sensor_sample *sample, uint32_t raw)
{
    if (sample != &current_sample || raw > 125u) return -1;
    sample->temperature = (int32_t)raw;
    sample->valid = raw != 99u;
    return 0;
}

void alarm_activate(int32_t temperature)
{
    last_alarm = temperature;
}

int main(void)
{
    struct bvm_vm *vm = LZ_VM_GET(monitor);
    if (bvm_init(vm).status != BVM_OK) return 1;
    static const struct { uint32_t raw; int32_t alarm; } cases[] = {
        {80, 0}, {81, 81}, {126, 0}, {99, 0},
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        uint32_t result;
        last_alarm = 0;
        if (bvm_vm_push_u32(vm, cases[i].raw) != BVM_OK ||
            bvm_vm_run(vm, BVM_CALL_THREAD) != BVM_OK ||
            bvm_vm_pop_u32(vm, &result) != BVM_OK ||
            result != (cases[i].alarm != 0 ? 1u : 0u) || last_alarm != cases[i].alarm) {
            return 1;
        }
        printf("raw=%u alarm=%d\n", (unsigned)cases[i].raw, (int)last_alarm);
    }
    if (bvm_vm_deinit(vm) != BVM_OK) return 1;
    puts("PASS: monitoring");
    return 0;
}
