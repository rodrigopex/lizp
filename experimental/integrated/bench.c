#include "sensor.h"
#include "bvm_vm.h"
#include "bvm_std.h"
#include <stdio.h>

/* Only this serialized caller binds objects. No staged pointer survives run. */
struct arguments {
    const struct sensor_sample *source;
    struct sensor_sample *destination;
};

_Static_assert(_Generic(&((struct sensor_sample *)0)->id, uint16_t *: 1, default: 0),
               "expected a writable u16 field");

static int read_source_id(struct bvm_native_stack *frame, void *user)
{
    const struct arguments *args = user;
    return args->source && bvm_native_push(frame, args->source->id) ? 1 : -1;
}

static int read_destination_id(struct bvm_native_stack *frame, void *user)
{
    const struct arguments *args = user;
    return args->destination && bvm_native_push(frame, args->destination->id) ? 1 : -1;
}

static int write_destination_id(struct bvm_native_stack *frame, void *user)
{
    const struct arguments *args = user;
    uint32_t value;
    if (!args->destination || !bvm_native_pop(frame, &value) || value > UINT16_MAX ||
        !bvm_native_push(frame, value)) return -1;
    args->destination->id = (sensor_id_t)value;
    return 1;
}

static enum bvm_status invoke(struct bvm_vm *vm, struct arguments *args,
                              const struct sensor_sample *source,
                              struct sensor_sample *destination, uint32_t increment,
                              uint32_t *result)
{
    if (!source || !destination || source == destination || !result) return BVM_ERR_ARGUMENT;
    if (args->source || args->destination) return BVM_ERR_BUSY;
    enum bvm_status status = bvm_vm_push_u32(vm, increment);
    if (status != BVM_OK) return status;
    *args = (struct arguments){source, destination};
    status = bvm_vm_run(vm, BVM_CALL_THREAD);
    *args = (struct arguments){0};
    return status == BVM_OK ? bvm_vm_pop_u32(vm, result) : status;
}

#define CHECK(expr) do { if (!(expr)) { printf("FAIL line %d\n", __LINE__); return 1; } } while (0)
#define LOAD(pkg) bvm_vm_load(&vm, &(struct bvm_behavior_image){pkg, sizeof(pkg)})

int main(void)
{
    struct bvm_vm vm = {0};
    struct arguments args = {0};
    /* Generated immutable grants for this invocation context and test images. */
    #include "fixture.h"
    const struct bvm_native_authority *banks[2][BINDING_SLOTS];
    uint32_t stack[STACK_CELLS], data[DATA_CELLS];
    uint8_t scratch[SCRATCH_BYTES];
    static const uint8_t signature[] = {BVM_LITERAL_U32, BVM_LITERAL_U32};
    const struct bvm_vm_config config = {
        .interface_id = INTERFACE_ID, .signature = {1, 1, signature},
        .natives = grants, .native_count = sizeof(grants) / sizeof(grants[0]),
        .stack = stack, .stack_capacity = STACK_CELLS, .data = data, .data_capacity = DATA_CELLS,
        .bindings = {banks[0], banks[1]}, .binding_capacity = BINDING_SLOTS,
        .scratch = scratch, .scratch_size = SCRATCH_BYTES, .fuel_ceiling = FUEL,
        .package_limit = PACKAGE_BYTES,
    };
    const struct sensor_sample a = {.id = 41}, b = {.id = UINT16_MAX};
    struct sensor_sample x = {.id = 5}, y = {.id = 6};
    uint32_t result = 0;
    CHECK(bvm_vm_init(&vm, &config, NULL).status == BVM_OK);
    CHECK(LOAD(transfer).status == BVM_OK);
    CHECK(invoke(&vm, &args, &a, &x, 1, &result) == BVM_OK && result == 42 && x.id == 42);
    CHECK(!args.source && !args.destination);
    CHECK(invoke(&vm, &args, NULL, &x, 1, &result) == BVM_ERR_ARGUMENT);
    CHECK(invoke(&vm, &args, &a, NULL, 1, &result) == BVM_ERR_ARGUMENT);
    CHECK(invoke(&vm, &args, &x, &x, 1, &result) == BVM_ERR_ARGUMENT);
    args = (struct arguments){&a, &x};
    CHECK(invoke(&vm, &args, &b, &y, 0, &result) == BVM_ERR_BUSY);
    CHECK(args.source == &a && args.destination == &x);
    args = (struct arguments){0};
    CHECK(invoke(&vm, &args, &b, &y, 1, &result) == BVM_ERR_NATIVE_FAULT);
    CHECK(!args.source && !args.destination && y.id == 6 && x.id == 42);
    CHECK(bvm_vm_pop_u32(&vm, &result) == BVM_ERR_NO_RESULT);
    /* Even bypassing the typed caller cannot recover the previous borrow. */
    CHECK(bvm_vm_push_u32(&vm, 0) == BVM_OK);
    CHECK(bvm_vm_run(&vm, BVM_CALL_THREAD) == BVM_ERR_NATIVE_FAULT);
    struct bvm_vm_load_result denied = LOAD(forged);
    CHECK(denied.status == BVM_ERR_ADMISSION && denied.admission == BVM_PACKAGE_INTERFACE);
    CHECK(invoke(&vm, &args, &b, &y, 0, &result) == BVM_OK);
    CHECK(result == UINT16_MAX && y.id == UINT16_MAX && x.id == 42);
    CHECK(LOAD(inspect).status == BVM_OK);
    CHECK(invoke(&vm, &args, &b, &x, 1, &result) == BVM_OK && result == 42 && x.id == 42);
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
    printf("PASS borrowed arguments=%u B grants=%u B\n",
           (unsigned)sizeof(args), (unsigned)sizeof(grants));
    return 0;
}
