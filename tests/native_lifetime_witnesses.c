#include "bvm_vm.h"

#undef NDEBUG
#include <assert.h>

struct value {
    uint16_t number;
    uint32_t hidden;
};

static struct value registers[4];
static bool probe_fault;
static unsigned int trace[16];
static size_t trace_count;

static const void *read_number(const void *p)
{
    return &((const struct value *)p)->number;
}

static void *write_number(void *p)
{
    assert(trace_count == 4);
    for (size_t i = 0; i < 4; ++i) {
        assert(trace[i] == i && registers[i].number == 0 && registers[i].hidden == 0);
    }
    return &((struct value *)p)->number;
}

static void zero(void *p)
{
    struct value *object = p;
    assert(trace_count < sizeof(trace) / sizeof(trace[0]));
    trace[trace_count++] = (unsigned int)(object - registers);
    *object = (struct value){0};
}

static void copy(void *destination, const void *source)
{
    assert(destination == &registers[1] && source == &registers[2]);
    assert(registers[1].number == 0 && registers[1].hidden == 0);
    *(struct value *)destination = *(const struct value *)source;
}

static int fault_probe(struct bvm_native_stack *frame, void *user)
{
    (void)frame;
    (void)user;
    assert(registers[0].number == 0 && registers[0].hidden == 0);
    assert(registers[1].number == 123 && registers[1].hidden == 987);
    registers[0] = (struct value){65, 66};
    registers[1] = (struct value){67, 68};
    return probe_fault ? -1 : 0;
}

void test_native_lifetime_witnesses(const struct bvm_behavior_image *image,
                                    const struct bvm_behavior_image *reject);

void test_native_lifetime_witnesses(const struct bvm_behavior_image *image,
                                    const struct bvm_behavior_image *reject)
{
    const struct bvm_location_member member = {
        1, 0, BVM_LOCATION_U16, BVM_LOCATION_RW, read_number, write_number, 0, 0,
    };
    const struct bvm_location_type type = {1, sizeof(struct value), 1, &member};
    const struct bvm_owned_register backing[] = {
        {1, 0, false, &registers[0], zero, copy},
        {1, 1, false, &registers[1], zero, copy},
        {1, 0, true, &registers[2], zero, copy},
        {1, 1, true, &registers[3], zero, copy},
    };
    uint16_t scopes[2];
    struct bvm_lifetime_config life = {
        .registers = backing, .register_count = 4, .scopes = scopes, .scope_capacity = 2,
    };
    struct bvm_location_plan places[2][4];
    struct bvm_location_config locations = {
        .types = &type, .type_count = 1, .banks = {places[0], places[1]}, .capacity = 4, .lifetimes = &life,
    };
    const struct bvm_native_authority native = {7, BVM_NATIVE_NONBLOCKING, {0}, fault_probe, NULL};
    const struct bvm_native_authority *banks[2];
    uint8_t scratch[128];
    struct bvm_vm_config config = {
        .interface_id = 9502, .natives = &native, .native_count = 1,
        .fuel_ceiling = 20, .package_limit = 512, .bindings = {&banks[0], &banks[1]}, .binding_capacity = 1,
        .scratch = scratch, .scratch_size = sizeof(scratch), .locations = &locations,
    };
    struct bvm_vm vm = {0};
    for (size_t i = 0; i < 4; ++i) {
        registers[i] = (struct value){3, 9};
    }
    trace_count = 0;
    assert(bvm_vm_init_locations(&vm, &config, image).status == BVM_ERR_ARGUMENT);
    assert(bvm_vm_init_lifetimes(&vm, &config, image).status == BVM_OK);
    assert(trace_count == 4 && registers[2].number == 123);
    assert(registers[3].number == 0 && registers[3].hidden == 0);
    registers[2].hidden = 987;
    trace_count = 0;
    const struct bvm_vm_load_result rejected = bvm_vm_load(&vm, reject);
    assert(rejected.status == BVM_ERR_ADMISSION && rejected.admission == BVM_PACKAGE_FUEL_CLAIM);
    assert(trace_count == 0 && registers[2].number == 123 && registers[2].hidden == 987);
    assert(bvm_vm_invoke(&vm, BVM_CALL_THREAD, config.signature, NULL, NULL) == BVM_ERR_ARGUMENT);
    for (unsigned int fault = 0; fault < 2; ++fault) {
        /* A trusted observer can contaminate idle registers to expose a
         * missing per-ENTER zero or missing scope exit clear. */
        registers[0] = (struct value){3, 9};
        registers[1] = (struct value){3, 9};
        trace_count = 0;
        probe_fault = fault != 0;
        assert(bvm_vm_invoke_locations(&vm, BVM_CALL_THREAD, config.signature, NULL, NULL, 0, NULL) ==
               (probe_fault ? BVM_ERR_NATIVE_FAULT : BVM_OK));
        assert(trace_count == 4 && trace[0] == 0 && trace[1] == 1 && trace[2] == 1 && trace[3] == 0);
        assert(registers[0].number == 0 && registers[0].hidden == 0);
        assert(registers[1].number == 0 && registers[1].hidden == 0);
        assert(registers[2].number == 123 && registers[2].hidden == 987);
    }
    trace_count = 0;
    assert(bvm_vm_deinit(&vm) == BVM_OK);
    assert(trace_count == 4 && registers[2].number == 0 && registers[2].hidden == 0);
    life.scope_capacity = 1;
    const struct bvm_vm_load_result limited = bvm_vm_init_lifetimes(&vm, &config, image);
    assert(limited.status == BVM_ERR_ADMISSION && limited.admission == BVM_PACKAGE_LIFETIME);
    assert(trace_count == 4);
    assert(bvm_vm_deinit(&vm) == BVM_OK);
}
