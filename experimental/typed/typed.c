#include "lizp.h"
#include "bvm_package_internal.h"
#include "bvm_std.h"
#include <float.h>
#include <string.h>

_Static_assert(sizeof(float) == 4 && FLT_RADIX == 2 && FLT_MANT_DIG == 24 &&
               FLT_MIN_EXP == -125 && FLT_MAX_EXP == 128, "requires binary32");
_Static_assert(BVM_LITERAL_F32 == 3 && BVM_LITERAL_U16 == 4, "trial type IDs");

static uint32_t pack(float f)
{
    uint32_t bits;
    memcpy(&bits, &f, sizeof(bits));
    return bits;
}

static float unpack(uint32_t bits)
{
    float f;
    memcpy(&f, &bits, sizeof(f));
    return f;
}

static int to_float(struct bvm_native_stack *s, void *user)
{
    uint32_t x;
    (void)user;
    if (!bvm_native_pop(s, &x) || x > UINT16_MAX) return -1;
    return bvm_native_push(s, pack((float)x)) ? 1 : -1;
}

static int add_float(struct bvm_native_stack *s, void *user)
{
    uint32_t a, b;
    (void)user;
    if (!bvm_std_pop2(s, &a, &b)) return -1;
    return bvm_native_push(s, pack(unpack(a) + unpack(b))) ? 1 : -1;
}

static int mul_float(struct bvm_native_stack *s, void *user)
{
    uint32_t a, b;
    (void)user;
    if (!bvm_std_pop2(s, &a, &b)) return -1;
    return bvm_native_push(s, pack(unpack(a) * unpack(b))) ? 1 : -1;
}

static int checked_u16(struct bvm_native_stack *s, void *user)
{
    uint32_t x;
    (void)user;
    if (!bvm_native_pop(s, &x) || x > UINT16_MAX) return -1;
    return bvm_native_push(s, x) ? 1 : -1;
}

static int require_value(struct bvm_native_stack *s, void *user)
{
    uint32_t enabled, value;
    (void)user;
    if (!bvm_std_pop2(s, &enabled, &value)) return -1;
    return enabled && bvm_cell_as_i32(value) < 0 ? -1 : 0;
}

#include "lz_payload.h"
#define LZ_EMBED(n)                                                           \
    static const uint8_t n##_bytes[] = {LZ_BYTES_##n};                        \
    static const lz_behavior n##_image = {n##_bytes, sizeof(n##_bytes)};
LZ_FOREACH_VM(LZ_EMBED)
#define LZ_SIGNATURE(n) LZ_VM_PROP(n, SIGNATURE)
#define LZ_ROW(number, function, effect, nargs, nresults, ...)                 \
    {number, BVM_NATIVE_##effect, {nargs, nresults, (const uint8_t[]){__VA_ARGS__}}, \
     function, NULL},
#include "instantiate.h"

/* A single call, no partial staging. The typed C helpers supply the signature;
 * compare it with the machine, not with an untrusted package. Single caller.
 * Internal entry 1 is the only permitted wire record, not a public selector. */
static lz_status invoke(lz_vm *vm, struct bvm_signature call, const uint32_t *args, uint32_t *out)
{
    if (!vm || vm->private_self != vm || !vm->private_config) return LZ_ERR_ARGUMENT;
    if (vm->private_instance.private_busy) return BVM_ERR_BUSY;
    if (!vm->private_instance.private_view) return BVM_ERR_NO_PROGRAM;
    const struct bvm_signature sig = vm->private_config->signature;
    if (sig.argc != call.argc || sig.resultc != call.resultc ||
        (sig.argc && !args) || (sig.resultc && !out) ||
        (bvm_signature_size(sig) && (!call.types ||
         memcmp(sig.types, call.types, bvm_signature_size(sig)) != 0))) return LZ_ERR_ARGUMENT;
    for (size_t i = 0; i < sig.argc; ++i) {
        if (!bvm_cell_valid(sig.types[i], args[i])) return LZ_ERR_ARGUMENT;
    }
    const uint32_t body = 1;
    lz_status status = bvm_exec_entry(&vm->private_instance, &body, BVM_CALL_THREAD, args, sig.argc);
    if (status != LZ_OK) return status;
    const struct bvm_package_results r = bvm_package_results(&vm->private_instance);
    if (r.count != sig.resultc) return BVM_ERR_RESULT_TYPE;
    if (sig.resultc) *out = r.cells[0];
    vm->private_instance.private_result_count = 0;
    return LZ_OK;
}

static const uint8_t calibration_types[] = {
    BVM_LITERAL_U16, BVM_LITERAL_F32, BVM_LITERAL_F32, BVM_LITERAL_F32
};

lz_status lz_calibrate(lz_vm *vm, uint16_t raw, float scale, float offset, float *out)
{
    if (!out) return LZ_ERR_ARGUMENT;
    const uint32_t args[] = {raw, pack(scale), pack(offset)};
    uint32_t bits;
    lz_status status = invoke(vm, (struct bvm_signature){3, 1, calibration_types}, args, &bits);
    if (status == LZ_OK) *out = unpack(bits);
    return status;
}

lz_status lz_checked(lz_vm *vm, uint32_t value, uint16_t *out)
{
    if (!out) return LZ_ERR_ARGUMENT;
    static const uint8_t types[] = {BVM_LITERAL_U32, BVM_LITERAL_U16};
    uint32_t bits;
    lz_status status = invoke(vm, (struct bvm_signature){1, 1, types}, &value, &bits);
    if (status == LZ_OK) *out = (uint16_t)bits;
    return status;
}

lz_status lz_validate(lz_vm *vm, bool enabled, int32_t value)
{
    static const uint8_t types[] = {BVM_LITERAL_BOOL, BVM_LITERAL_I32};
    const uint32_t args[] = {enabled, (uint32_t)value};
    return invoke(vm, (struct bvm_signature){2, 0, types}, args, NULL);
}

/* White-box tests exercise preflight errors the public C prototypes avoid. */
bool check_typed_frame(void)
{
    lz_vm *vm = LZ_VM_GET(calibration_vm);
    const uint8_t wrong[] = {BVM_LITERAL_U16, BVM_LITERAL_U32, BVM_LITERAL_F32, BVM_LITERAL_F32};
    const uint32_t valid[] = {42, 0, 0};
    const uint32_t invalid[] = {65536u, 0, 0};
    const uint8_t guard[] = {BVM_LITERAL_BOOL, BVM_LITERAL_I32};
    const uint32_t bad_bool[] = {2, 0};
    uint32_t bits = 99;
    return invoke(vm, (struct bvm_signature){2, 1, calibration_types}, valid, &bits) == LZ_ERR_ARGUMENT &&
           invoke(vm, (struct bvm_signature){3, 1, wrong}, valid, &bits) == LZ_ERR_ARGUMENT &&
           invoke(vm, (struct bvm_signature){3, 0, calibration_types}, valid, NULL) == LZ_ERR_ARGUMENT &&
           invoke(vm, (struct bvm_signature){3, 1, calibration_types}, invalid, &bits) == LZ_ERR_ARGUMENT &&
           invoke(vm, (struct bvm_signature){3, 1, calibration_types}, NULL, &bits) == LZ_ERR_ARGUMENT &&
           invoke(LZ_VM_GET(check), (struct bvm_signature){2, 0, guard}, bad_bool, NULL) == LZ_ERR_ARGUMENT &&
           bits == 99;
}

#if defined(DIRECT_SLOTS) && !defined(SIZE_CONTROL)
/* Verify the measured minima on a second machine, without borrowing any
 * mutable buffers or bindings from the fully provisioned instance. */
bool check_tight_slots(void)
{
    lz_vm vm = {0};
    uint32_t stack[2], data[3];
    uint8_t scratch[82];
    const struct bvm_native_authority *banks[2][3];
    struct bvm_vm_config config = calibration_vm_config;
    config.stack = stack;
    config.stack_capacity = 2;
    config.data = data;
    config.data_capacity = 3;
    config.scratch = scratch;
    config.scratch_size = sizeof(scratch);
    config.bindings[0] = banks[0];
    config.bindings[1] = banks[1];
    config.binding_capacity = 3;
    config.fuel_ceiling = 7;
    config.package_limit = calibration_vm_image.size;
    if (bvm_vm_init(&vm, &config, &calibration_vm_image).status != LZ_OK) return false;
    float output;
    if (lz_calibrate(&vm, 10, 2.0f, 3.0f, &output) != LZ_OK || output != 23.0f) return false;
    if (lz_calibrate(&vm, 9, 0.5f, -1.0f, &output) != LZ_OK || output != 3.5f) return false;
    return bvm_vm_deinit(&vm) == LZ_OK;
}
#endif
