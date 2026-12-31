#ifndef TRIAL_LIZP_H
#define TRIAL_LIZP_H

#include "bvm_vm.h"
#include "lz_properties.h"

typedef struct lz_vm lz_vm;
typedef struct bvm_behavior_image lz_behavior;
typedef struct bvm_vm_load_result lz_load_result;
typedef enum bvm_status lz_status;
struct sensor_sample;

#define LZ_OK BVM_OK
#define LZ_ERR_ARGUMENT BVM_ERR_ARGUMENT
#define LZ_ERR_ADMISSION BVM_ERR_ADMISSION
#define LZ_ERR_NO_PROGRAM BVM_ERR_NO_PROGRAM
#define LZ_ERR_SEALED BVM_ERR_SEALED
#define LZ_ERR_FAULT BVM_ERR_NATIVE_FAULT

#define LZ_VM_DECLARE(n) extern lz_vm lz_instance_##n;
#define LZ_BEHAVIOR_DECLARE(n) extern const lz_behavior lz_behavior_##n;
LZ_FOREACH_VM(LZ_VM_DECLARE)
LZ_FOREACH_BEHAVIOR(LZ_BEHAVIOR_DECLARE)

#define LZ_VM_GET(n) (&lz_instance_##n)
#define LZ_BEHAVIOR_GET(n) (&lz_behavior_##n)
#define LZ_VM_PROP(n, key) LZ_VM_##n##_##key
#define LZ_VM_RUN(n, ...) LZ_VM_PROP(n, RUN)(LZ_VM_GET(n), __VA_ARGS__)

/* Caller serializes lifecycle and execution; readiness is not a lock. */
lz_load_result lz_vm_init(lz_vm *vm);
lz_load_result lz_vm_load(lz_vm *vm, const lz_behavior *image);
lz_status lz_vm_deinit(lz_vm *vm);
bool lz_vm_is_initialized(const lz_vm *vm);
bool lz_vm_is_ready(const lz_vm *vm);
lz_load_result lz_vm_init_result(const lz_vm *vm);
lz_status lz_run_u32(lz_vm *vm, uint32_t input, uint32_t *output);
lz_status lz_run_sample(lz_vm *vm, const struct sensor_sample *sample, uint32_t *output);

#endif
