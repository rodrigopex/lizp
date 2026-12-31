#ifndef TRIAL_TYPED_LIZP_H
#define TRIAL_TYPED_LIZP_H

#include "bvm_vm.h"
#include "lz_properties.h"

typedef enum bvm_status lz_status;
typedef struct bvm_vm lz_vm;
typedef struct bvm_behavior_image lz_behavior;
typedef struct bvm_vm_load_result lz_load_result;
#define LZ_OK BVM_OK
#define LZ_ERR_ARGUMENT BVM_ERR_ARGUMENT
#define LZ_ERR_ADMISSION BVM_ERR_ADMISSION
#define LZ_ERR_FAULT BVM_ERR_NATIVE_FAULT
#define LZ_VM_PROP(n, key) LZ_VM_##n##_##key
#define LZ_VM_DECLARE(n) extern lz_vm LZ_VM_PROP(n, OBJECT);
LZ_FOREACH_VM(LZ_VM_DECLARE)
#define LZ_VM_GET(n) (&LZ_VM_PROP(n, OBJECT))
#define LZ_VM_RUN(n, ...) LZ_VM_PROP(n, RUN)(LZ_VM_GET(n), __VA_ARGS__)

static inline lz_load_result lz_vm_init(lz_vm *vm)
{
    return bvm_init(vm);
}

static inline lz_load_result lz_vm_load(lz_vm *vm, const lz_behavior *image)
{
    return bvm_vm_load(vm, image);
}

lz_status lz_calibrate(lz_vm *vm, uint16_t raw, float scale, float offset, float *out);
lz_status lz_checked(lz_vm *vm, uint32_t value, uint16_t *out);
lz_status lz_validate(lz_vm *vm, bool enabled, int32_t value);

#endif
