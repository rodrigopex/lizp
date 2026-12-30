#include "bvm_vm.h"
#include "bvm_package_internal.h"

#include <string.h>

struct span {
    const void *ptr;
    size_t size;
};

enum { WRITABLE_SPANS = 6 };

/* Equality is portable even for pointers into unrelated C objects. Scan for
 * either start within the other live span; no address ordering or cast to an
 * integer is needed. These checks run on setup/load, not on invocation. */
static bool contains(struct span span, const void *start)
{
    const unsigned char *p = span.ptr;
    for (size_t i = 0; i < span.size; ++i) {
        if (p + i == start) {
            return true;
        }
    }
    return false;
}

static bool overlaps(struct span a, struct span b)
{
    return a.size != 0u && b.size != 0u && (contains(a, b.ptr) || contains(b, a.ptr));
}

static void writable_spans(const struct bvm_vm *vm, const struct bvm_vm_config *config,
                           struct span spans[WRITABLE_SPANS])
{
    spans[0] = (struct span){vm, sizeof(*vm)};
    spans[1] = (struct span){config->stack, config->stack_capacity * sizeof(*config->stack)};
    spans[2] = (struct span){config->data, config->data_capacity * sizeof(*config->data)};
    const size_t bindings_size = config->binding_capacity * sizeof(*config->bindings[0]);
    spans[3] = (struct span){config->bindings[0], bindings_size};
    spans[4] = (struct span){config->bindings[1], bindings_size};
    spans[5] = (struct span){config->scratch, config->scratch_size};
}

static struct bvm_package_authority vm_authority(const struct bvm_vm_config *config)
{
    return (struct bvm_package_authority){
        .interface_id = config->interface_id, .natives = config->natives,
        .native_count = config->native_count, .package_limit = config->package_limit,
    };
}

static bool overlaps_authority(struct span span, const struct bvm_vm_config *config)
{
    const struct span native_table = {
        config->natives, (size_t)config->native_count * sizeof(*config->natives),
    };
    if (overlaps(span, (struct span){config, sizeof(*config)}) || overlaps(span, native_table)) {
        return true;
    }
    if (config->msleep != NULL &&
        overlaps(span, (struct span){config->msleep, sizeof(*config->msleep)})) {
        return true;
    }
    if (overlaps(span, (struct span){config->signature.types,
                                    bvm_signature_size(config->signature)})) {
        return true;
    }
    for (size_t i = 0; i < config->native_count; ++i) {
        const struct bvm_signature signature = config->natives[i].signature;
        if (signature.types != NULL &&
            overlaps(span, (struct span){signature.types, bvm_signature_size(signature)})) {
            return true;
        }
    }
    return false;
}

static bool valid_config(const struct bvm_vm *vm, const struct bvm_vm_config *config, bool typed)
{
    if (config == NULL || config->interface_id == 0u || config->fuel_ceiling == 0u ||
        config->package_limit < BVM_PACKAGE_HEADER_SIZE ||
        config->stack_capacity > SIZE_MAX / sizeof(*config->stack) ||
        config->data_capacity > SIZE_MAX / sizeof(*config->data) ||
        config->binding_capacity > SIZE_MAX / sizeof(*config->bindings[0]) ||
        (config->native_count != 0u && config->natives == NULL)) {
        return false;
    }
    if (config->native_count != 0u &&
        SIZE_MAX / (size_t)config->native_count < sizeof(*config->natives)) {
        return false;
    }
    const struct bvm_signature sig = config->signature;
    if (typed ? (config->msleep != NULL || sig.argc > config->data_capacity ||
                 !bvm_package_typed_signature_valid(sig))
              : (sig.argc != 1u || sig.resultc != 1u || sig.types == NULL ||
                 sig.types[0] != BVM_LITERAL_U32 || sig.types[1] != BVM_LITERAL_U32)) {
        return false;
    }
    const struct bvm_package_authority authority = vm_authority(config);
    struct span spans[WRITABLE_SPANS];
    writable_spans(vm, config, spans);
    for (size_t i = 0; i < WRITABLE_SPANS; ++i) {
        if ((spans[i].size != 0u && spans[i].ptr == NULL) ||
            overlaps_authority(spans[i], config)) {
            return false;
        }
        for (size_t j = 0; j < i; ++j) {
            if (overlaps(spans[i], spans[j])) {
                return false;
            }
        }
    }
    return bvm_package_machine_authority_valid(&authority) &&
           bvm_package_msleep_valid(&authority, config->msleep);
}

static enum bvm_status ready(const struct bvm_vm *vm)
{
    if (vm == NULL || vm->private_self != vm) {
        return BVM_ERR_ARGUMENT;
    }
    return vm->private_instance.private_busy ? BVM_ERR_BUSY : BVM_OK;
}

static struct bvm_vm_load_result check_image(const struct bvm_vm *vm,
                                              const struct bvm_vm_config *config,
                                              struct bvm_behavior_image image,
                                              struct bvm_behavior_image current)
{
    if (image.size != 0u && image.bytes == NULL) {
        return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
    }
    const struct span bytes = {image.bytes, image.size};
    /* Even a capacity-rejected preload initializes an empty VM. Establish
     * disjointness from that write before returning an admission failure. */
    if (overlaps(bytes, (struct span){vm, sizeof(*vm)})) {
        return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
    }
    if (image.size > config->package_limit) {
        return (struct bvm_vm_load_result){BVM_ERR_ADMISSION, BVM_PACKAGE_CAPACITY};
    }
    const struct span active = {current.bytes, current.size};
    struct span spans[WRITABLE_SPANS];
    writable_spans(vm, config, spans);
    for (size_t i = 1; i < WRITABLE_SPANS; ++i) {
        if (overlaps(bytes, spans[i])) {
            return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
        }
    }
    if (overlaps(bytes, active) || overlaps_authority(bytes, config)) {
        return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
    }
    return (struct bvm_vm_load_result){BVM_OK, BVM_PACKAGE_ACCEPT};
}

static struct bvm_vm_load_result admit(struct bvm_vm *vm, struct bvm_behavior_image image)
{
    const struct bvm_vm_config *config = vm->private_config;
    const unsigned int bank = vm->private_bank ^ 1u;
    const struct bvm_package_authority authority = vm_authority(config);
    const struct bvm_package_storage storage = {
        .stack = config->stack, .stack_capacity = config->stack_capacity,
        .data = config->data, .data_capacity = config->data_capacity,
        .bindings = config->bindings[bank], .binding_capacity = config->binding_capacity,
    };
    struct bvm_verified_package *view = &vm->private_views[bank];
    const enum bvm_package_admission admission = vm->private_typed
        ? bvm_package_verify_typed_machine(
            view, image.bytes, image.size, &authority, &storage,
            config->scratch, config->scratch_size, config->fuel_ceiling, config->signature)
        : bvm_package_verify_machine_msleep(
            view, image.bytes, image.size, &authority, &storage,
            config->scratch, config->scratch_size, config->fuel_ceiling, config->signature,
            config->msleep);
    if (admission != BVM_PACKAGE_ACCEPT) {
        return (struct bvm_vm_load_result){BVM_ERR_ADMISSION, admission};
    }

    /* The wrapper is idle and the newly admitted view has the same execution
     * buffers. No operation from this point can reject the candidate. */
    bvm_package_activate_verified(&vm->private_instance, view);
    vm->private_views[vm->private_bank] = (struct bvm_verified_package){0};
    vm->private_bank = bank;
    vm->private_image = image;
    vm->private_input_pending = false;
    return (struct bvm_vm_load_result){BVM_OK, BVM_PACKAGE_ACCEPT};
}

static struct bvm_vm_load_result init(struct bvm_vm *vm, const struct bvm_vm_config *config,
                                      const struct bvm_behavior_image *initial, bool typed)
{
    if (vm != NULL && vm->private_self == vm && vm->private_instance.private_busy) {
        return (struct bvm_vm_load_result){BVM_ERR_BUSY, BVM_PACKAGE_ACCEPT};
    }
    if (vm == NULL || vm->private_self != NULL ||
        (vm->private_provision != NULL &&
         (vm->private_provision->object != vm || vm->private_provision->config != config ||
          vm->private_provision->initial != initial || vm->private_typed != typed)) ||
        !valid_config(vm, config, typed) ||
        (config->sealed && initial == NULL)) {
        return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
    }
    struct bvm_behavior_image image = {0};
    struct bvm_vm_load_result check = {BVM_OK, BVM_PACKAGE_ACCEPT};
    if (initial != NULL) {
        image = *initial;
        check = check_image(vm, config, image, (struct bvm_behavior_image){0});
        if (check.status == BVM_ERR_ARGUMENT) {
            return check;
        }
    }
    *vm = (struct bvm_vm){.private_provision = vm->private_provision,
                          .private_self = vm, .private_config = config, .private_typed = typed};
    return initial != NULL && check.status == BVM_OK ? admit(vm, image) : check;
}

struct bvm_vm_load_result bvm_vm_init(struct bvm_vm *vm, const struct bvm_vm_config *config,
                                      const struct bvm_behavior_image *initial)
{
    return init(vm, config, initial, false);
}

struct bvm_vm_load_result bvm_vm_init_typed(struct bvm_vm *vm, const struct bvm_vm_config *config,
                                            const struct bvm_behavior_image *initial)
{
    return init(vm, config, initial, true);
}

struct bvm_vm_load_result bvm_init(struct bvm_vm *vm)
{
    if (vm == NULL || vm->private_provision == NULL ||
        vm->private_provision->object != vm) {
        return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
    }
    return init(vm, vm->private_provision->config, vm->private_provision->initial, vm->private_typed);
}

enum bvm_status bvm_vm_deinit(struct bvm_vm *vm)
{
    const enum bvm_status status = ready(vm);
    if (status == BVM_OK) {
        *vm = (struct bvm_vm){.private_provision = vm->private_provision,
                              .private_typed = vm->private_provision != NULL && vm->private_typed};
    }
    return status;
}

struct bvm_vm_load_result bvm_vm_load(struct bvm_vm *vm,
                                      const struct bvm_behavior_image *candidate)
{
    const enum bvm_status status = ready(vm);
    if (status != BVM_OK) {
        return (struct bvm_vm_load_result){status, BVM_PACKAGE_ACCEPT};
    }
    if (vm->private_config->sealed) {
        return (struct bvm_vm_load_result){BVM_ERR_SEALED, BVM_PACKAGE_ACCEPT};
    }
    if (candidate == NULL) {
        return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
    }
    const struct bvm_behavior_image image = *candidate;
    const struct bvm_vm_load_result check = check_image(vm, vm->private_config, image,
                                                        vm->private_image);
    return check.status == BVM_OK ? admit(vm, image) : check;
}

static enum bvm_status runnable(const struct bvm_vm *vm)
{
    const enum bvm_status status = ready(vm);
    return status == BVM_OK && vm->private_instance.private_view == NULL
           ? BVM_ERR_NO_PROGRAM : status;
}

static enum bvm_status legacy_runnable(const struct bvm_vm *vm)
{
    const enum bvm_status status = runnable(vm);
    return status == BVM_OK && vm->private_typed ? BVM_ERR_ARGUMENT : status;
}

static enum bvm_status push(struct bvm_vm *vm, uint8_t type, uint32_t value)
{
    const enum bvm_status status = legacy_runnable(vm);
    if (status != BVM_OK) {
        return status;
    }
    if (type != BVM_LITERAL_U32) {
        return BVM_ERR_INPUT_TYPE;
    }
    if (vm->private_input_pending) {
        return BVM_ERR_INPUT_COUNT;
    }
    vm->private_instance.private_result_count = 0u;
    vm->private_config->stack[0] = value;
    vm->private_input_pending = true;
    return BVM_OK;
}

enum bvm_status bvm_vm_push_bool(struct bvm_vm *vm, bool value)
{
    return push(vm, BVM_LITERAL_BOOL, value ? 1u : 0u);
}

enum bvm_status bvm_vm_push_i32(struct bvm_vm *vm, int32_t value)
{
    return push(vm, BVM_LITERAL_I32, (uint32_t)value);
}

enum bvm_status bvm_vm_push_u32(struct bvm_vm *vm, uint32_t value)
{
    return push(vm, BVM_LITERAL_U32, value);
}

enum bvm_status bvm_vm_run(struct bvm_vm *vm, enum bvm_call_context context)
{
    const enum bvm_status status = legacy_runnable(vm);
    if (status != BVM_OK) {
        return status;
    }
    if (context != BVM_CALL_THREAD) {
        return BVM_ERR_CONTEXT;
    }
    if (!vm->private_input_pending) {
        return BVM_ERR_INPUT_COUNT;
    }
    vm->private_input_pending = false;
    return bvm_exec_machine(&vm->private_instance, context);
}

static enum bvm_status pop(struct bvm_vm *vm, uint8_t type, bool has_output, uint32_t *cell)
{
    const enum bvm_status status = legacy_runnable(vm);
    if (status != BVM_OK) {
        return status;
    }
    if (!has_output) {
        return BVM_ERR_ARGUMENT;
    }
    const struct bvm_package_results results = bvm_package_results(&vm->private_instance);
    if (results.count == 0u) {
        return BVM_ERR_NO_RESULT;
    }
    const size_t index = results.count - 1u;
    if (type != BVM_LITERAL_U32) {
        return BVM_ERR_RESULT_TYPE;
    }
    *cell = results.cells[index];
    vm->private_instance.private_result_count = index;
    return BVM_OK;
}

enum bvm_status bvm_vm_pop_bool(struct bvm_vm *vm, bool *value)
{
    uint32_t cell;
    const enum bvm_status status = pop(vm, BVM_LITERAL_BOOL, value != NULL, &cell);
    if (status == BVM_OK) {
        *value = cell != 0u;
    }
    return status;
}

enum bvm_status bvm_vm_pop_i32(struct bvm_vm *vm, int32_t *value)
{
    uint32_t cell;
    const enum bvm_status status = pop(vm, BVM_LITERAL_I32, value != NULL, &cell);
    if (status == BVM_OK) {
        *value = bvm_cell_as_i32(cell);
    }
    return status;
}

enum bvm_status bvm_vm_pop_u32(struct bvm_vm *vm, uint32_t *value)
{
    uint32_t cell;
    const enum bvm_status status = pop(vm, BVM_LITERAL_U32, value != NULL, &cell);
    if (status == BVM_OK) {
        *value = cell;
    }
    return status;
}

enum bvm_status bvm_vm_invoke(struct bvm_vm *vm, enum bvm_call_context context,
                              struct bvm_signature signature, const uint32_t *args,
                              uint32_t *result)
{
    const enum bvm_status status = runnable(vm);
    if (status != BVM_OK) {
        return status;
    }
    if (!vm->private_typed) {
        return BVM_ERR_ARGUMENT;
    }
    if (context != BVM_CALL_THREAD) {
        return BVM_ERR_CONTEXT;
    }
    const struct bvm_signature expected = vm->private_config->signature;
    if (signature.argc != expected.argc) {
        return BVM_ERR_INPUT_COUNT;
    }
    if ((expected.argc != 0u && args == NULL) ||
        ((expected.resultc != 0u) != (result != NULL)) ||
        (bvm_signature_size(signature) != 0u && signature.types == NULL)) {
        return BVM_ERR_ARGUMENT;
    }
    if (expected.argc != 0u && memcmp(expected.types, signature.types, expected.argc) != 0) {
        return BVM_ERR_INPUT_TYPE;
    }
    if (signature.resultc != expected.resultc ||
        (expected.resultc != 0u && signature.types[expected.argc] != expected.types[expected.argc])) {
        return BVM_ERR_RESULT_TYPE;
    }
    for (size_t i = 0; i < expected.argc; ++i) {
        if (!bvm_cell_valid(expected.types[i], args[i])) {
            return BVM_ERR_INPUT_TYPE;
        }
    }
    return bvm_exec_typed_machine(&vm->private_instance, args, result);
}
