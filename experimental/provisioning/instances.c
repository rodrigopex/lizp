#include "lizp.h"
#include "natives.h"
#include "sensor.h"
#include "lz_payload.h"

#ifdef __ZEPHYR__
#include <zephyr/kernel.h>
#endif

#define LZ_BEHAVIOR_INSTANTIATE(n)                                            \
    static const uint8_t lz_bytes_##n[] = {LZ_BYTES_##n};                     \
    const lz_behavior lz_behavior_##n = {lz_bytes_##n, sizeof(lz_bytes_##n)};
LZ_FOREACH_BEHAVIOR(LZ_BEHAVIOR_INSTANTIATE)

#define LZ_OBJECT_DECLARE(n) extern struct bvm_vm LZ_VM_PROP(n, OBJECT);
LZ_FOREACH_VM(LZ_OBJECT_DECLARE)

#ifndef BASELINE
#ifdef CONFIG_LIZP_TEST_BAD_PRELOAD
/* Negative control: a well-formed package for the wrong trait. */
#undef LZ_VM_probe_INITIAL
#define LZ_VM_probe_INITIAL LZ_BEHAVIOR_GET(identity)
#endif
#include "instantiate.h"
#endif

struct lz_vm {
    struct bvm_vm *engine;
    lz_load_result initial;
    bool has_preload;
    bool initialized;
    bool ready;
};

#define LZ_HANDLE(n) lz_vm lz_instance_##n = {                                 \
    .engine = &LZ_VM_PROP(n, OBJECT), .has_preload = LZ_VM_PROP(n, HAS_PRELOAD) \
};
LZ_FOREACH_VM(LZ_HANDLE)

lz_load_result lz_vm_init(lz_vm *vm)
{
    if (!vm) return (lz_load_result){.status = LZ_ERR_ARGUMENT};
    lz_load_result result = bvm_init(vm->engine);
    if (!vm->initialized) {
        vm->initial = result;
        vm->initialized = result.status == LZ_OK || result.status == LZ_ERR_ADMISSION;
        vm->ready = result.status == LZ_OK && vm->has_preload;
    }
    return result;
}

lz_load_result lz_vm_load(lz_vm *vm, const lz_behavior *image)
{
    if (!vm) return (lz_load_result){.status = LZ_ERR_ARGUMENT};
    lz_load_result result = bvm_vm_load(vm->engine, image);
    if (result.status == LZ_OK) vm->ready = true;
    return result;
}

lz_status lz_vm_deinit(lz_vm *vm)
{
    if (!vm) return LZ_ERR_ARGUMENT;
    lz_status status = bvm_vm_deinit(vm->engine);
    if (status == LZ_OK) vm->initialized = vm->ready = false;
    return status;
}

bool lz_vm_is_initialized(const lz_vm *vm) { return vm && vm->initialized; }
bool lz_vm_is_ready(const lz_vm *vm) { return vm && vm->ready; }

lz_load_result lz_vm_init_result(const lz_vm *vm)
{
    return lz_vm_is_initialized(vm) ? vm->initial : (lz_load_result){.status = LZ_ERR_ARGUMENT};
}

static lz_status invoke(lz_vm *vm, uint32_t input, uint32_t *output)
{
    if (!vm || !output) return LZ_ERR_ARGUMENT;
#ifdef __ZEPHYR__
    if (k_is_in_isr()) return BVM_ERR_CONTEXT;
#endif
    lz_status status = bvm_vm_push_u32(vm->engine, input);
    if (status == LZ_OK) status = bvm_vm_run(vm->engine, BVM_CALL_THREAD);
    if (status == LZ_OK) status = bvm_vm_pop_u32(vm->engine, output);
    return status;
}

lz_status lz_run_u32(lz_vm *vm, uint32_t input, uint32_t *output)
{
    if (vm == LZ_VM_GET(probe)) return LZ_ERR_ARGUMENT;
    return invoke(vm, input, output);
}

/* One serialized reading machine in both variants. Bind only during run. */
static const struct sensor_sample *borrow;

lz_status lz_run_sample(lz_vm *vm, const struct sensor_sample *sample, uint32_t *output)
{
    if (vm != LZ_VM_GET(probe) || !sample) return LZ_ERR_ARGUMENT;
    if (borrow) return BVM_ERR_BUSY;
    borrow = sample;
    lz_status status = invoke(vm, 0, output);
    borrow = NULL;
    return status;
}

unsigned trial_calls;

int sample_id(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    ++trial_calls;
    return borrow && bvm_native_push(frame, borrow->id) ? 1 : -1;
}

int trace_value(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    ++trial_calls;
    uint32_t x;
    return bvm_native_pop(frame, &x) && bvm_native_push(frame, x) ? 1 : -1;
}
