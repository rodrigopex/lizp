/* Direct C provisioning and explicit inspection of caller-owned backing. */
#include "board_api.h"
#include "bvm_vm.h"
#include "bvm_vm_atomic.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #expr); exit(EXIT_FAILURE); \
} } while (0)

static const void *read_history(const void *p) { return &((const struct sensor *)p)->history; }
static void *write_history(void *p) { return &((struct sensor *)p)->history; }
static void zero(void *p) { *(struct sensor *)p = (struct sensor){0}; }
static void copy(void *d, const void *s) { *(struct sensor *)d = *(const struct sensor *)s; }

int main(int argc, char **argv)
{
    CHECK(argc == 2);
    uint8_t image_bytes[512], invalid_bytes[512];
    FILE *file = fopen(argv[1], "rb");
    CHECK(file != NULL);
    const size_t size = fread(image_bytes, 1, sizeof(image_bytes), file);
    CHECK(!ferror(file) && size < sizeof(image_bytes) && size > 60 && fclose(file) == 0);
    const struct bvm_behavior_image image = {image_bytes, size};
    memcpy(invalid_bytes, image_bytes, size);
    --invalid_bytes[58]; /* Same plans, late fuel-claim failure. */
    const struct bvm_behavior_image invalid = {invalid_bytes, size};

    const struct bvm_location_member member = {
        .id = 1, .representation = BVM_LOCATION_U16, .rights = BVM_LOCATION_RW,
        .read = read_history, .write = write_history, .extent = 4, .stride = sizeof(uint16_t),
    };
    const struct bvm_location_type type = {10, sizeof(struct sensor), 1, &member};
    const struct bvm_object_parameter parameters[] = {
        {100, 10, 0, BVM_LOCATION_READ}, {200, 10, 1, BVM_LOCATION_RW},
    };
    struct sensor local = {.history = {90, 91, 92, 93}};
    const struct bvm_owned_register reg = {10, 0, false, &local, zero, copy};
    uint16_t scopes[3];
    struct sensor index_owner = {.history = {100, 200}};
    uint16_t *const indices = index_owner.history;
    const struct bvm_lifetime_config lifetimes = {
        .registers = &reg, .register_count = 1, .scopes = scopes, .scope_capacity = 3,
    };
    struct bvm_index_config indexed = {.indices = scopes, .capacity = 2};
    struct bvm_location_plan places[2][4];
    const struct bvm_location_config locations = {
        .types = &type, .type_count = 1, .objects = parameters, .object_count = 2,
        .banks = {places[0], places[1]}, .capacity = 4, .lifetimes = &lifetimes, .indexed = &indexed,
    };
    /* Leave a whole loan-sized extent behind every rejected address. */
    uint32_t stack[sizeof(struct sensor)], data[sizeof(struct sensor)];
    const struct bvm_native_authority *bindings[2][sizeof(struct sensor)];
    uint8_t scratch[192];
    const uint8_t signature_types[] = {
        BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_BOOL, BVM_LITERAL_U32,
    };
    const struct bvm_vm_config config = {
        .interface_id = 9606, .signature = {4, 1, signature_types}, .fuel_ceiling = 12,
        .package_limit = sizeof(image_bytes), .stack = stack, .stack_capacity = 1,
        .bindings = {bindings[0], bindings[1]}, .binding_capacity = 1,
        .data = data, .data_capacity = 4, .scratch = scratch, .scratch_size = sizeof(scratch),
        .locations = &locations,
    };
    struct bvm_vm vm = {0};
    CHECK(bvm_vm_init_indexed(&vm, &config, &image).status == BVM_ERR_ARGUMENT); /* Aliased backing. */
    indexed.indices = indices;
    CHECK(bvm_vm_init_lifetimes(&vm, &config, &image).status == BVM_ERR_ARGUMENT); /* Explicit v6. */
    CHECK(bvm_vm_init_indexed(&vm, &config, &image).status == BVM_OK);
    CHECK(local.history[1] == 0 && indices[0] == 0 && indices[1] == 0);

    const struct sensor source = {.history = {8, 9, 10, 11}};
    struct sensor destination = {.history = {90, 91, 92, 93}};
    struct bvm_object_loan loans[] = {
        {.type_id = 10, .rights = BVM_LOCATION_READ, .object.read = &source},
        {.type_id = 10, .rights = BVM_LOCATION_RW, .object.write = &destination},
    };
    uint32_t args[sizeof(struct sensor)] = {1, 2, 65536, 0};
    uint32_t result = 99;
    const void *conflicts[] = {
        &index_owner, &local, stack, data, bindings[0], bindings[1], scratch,
        &places, &vm, &config, image_bytes + 1, args,
    };
    for (size_t i = 0; i < sizeof(conflicts) / sizeof(conflicts[0]); ++i) {
        loans[0].object.read = conflicts[i];
        CHECK(bvm_vm_invoke_locations(&vm, BVM_CALL_THREAD, config.signature, args, loans, 2, &result) ==
              BVM_ERR_LOAN_OVERLAP);
        CHECK(result == 99 && indices[0] == 0 && indices[1] == 0 && destination.history[2] == 92);
    }
    loans[0].object.read = &source;
    destination.channels[0].applied = 42;
    CHECK(bvm_vm_invoke_locations(&vm, BVM_CALL_THREAD, config.signature, args, loans, 2,
                                  &destination.channels[0].applied) == BVM_ERR_LOAN_OVERLAP);
    CHECK(destination.channels[0].applied == 42);
    loans[1].object.write = data;
    CHECK(bvm_vm_invoke_locations(&vm, BVM_CALL_THREAD, config.signature, args, loans, 2, &result) ==
          BVM_ERR_LOAN_OVERLAP);
    loans[1].object.write = &destination;
    CHECK(bvm_vm_invoke_locations(&vm, BVM_CALL_THREAD, config.signature, args, loans, 2, &result) ==
          BVM_ERR_LOCATION_RANGE);
    CHECK(result == 99 && destination.history[2] == 92 && local.history[1] == 0);
    CHECK(indices[0] == 0 && indices[1] == 0); /* Unwind both live selections. */

    args[1] = UINT32_MAX;
    CHECK(bvm_vm_invoke_locations(&vm, BVM_CALL_THREAD, config.signature, args, loans, 2, &result) ==
          BVM_ERR_LOCATION_RANGE);
    CHECK(result == 99 && local.history[1] == 0 && indices[0] == 0 && indices[1] == 0);
    CHECK(destination.history[2] == 92);

    const struct bvm_vm_load_result rejection = bvm_vm_load(&vm, &invalid);
    CHECK(rejection.status == BVM_ERR_ADMISSION && rejection.admission == BVM_PACKAGE_FUEL_CLAIM);
    args[1] = 3;
    args[2] = UINT16_MAX;
    CHECK(bvm_vm_invoke_locations(&vm, BVM_CALL_THREAD, config.signature, args, loans, 2, &result) == BVM_OK);
    CHECK(result == 9 && source.history[1] == 9 && destination.history[3] == UINT16_MAX);
    CHECK(destination.history[2] == 92 && local.history[1] == 0 && indices[0] == 0 && indices[1] == 0);
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);

    /* After replacement both images are live: ordinary invocation uses the
     * new bytes and restore still needs the original ones. */
    memcpy(invalid_bytes, image_bytes, size);
    const struct bvm_behavior_image update = {invalid_bytes, size};
    const struct bvm_vm_arena arena = BVM_VM_ARENA_INITIALIZER(data, 0);
    atomic_flag lock = ATOMIC_FLAG_INIT;
    const struct bvm_vm_workspace workspace = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(scratch, lock);
    struct bvm_vm_config planned = config;
    planned.stack = NULL;
    planned.data = NULL;
    planned.scratch = NULL;
    planned.scratch_size = 0;
    planned.arena = &arena;
    CHECK(bvm_vm_init_planned(&vm, &planned, &image, true, &workspace).status == BVM_OK);
    CHECK(bvm_vm_load(&vm, &update).status == BVM_OK);
    const void *planned_conflicts[] = {data, scratch, image_bytes, invalid_bytes};
    for (size_t i = 0; i < sizeof(planned_conflicts) / sizeof(planned_conflicts[0]); ++i) {
        loans[0].object.read = planned_conflicts[i];
        result = 99;
        CHECK(bvm_vm_invoke_locations(&vm, BVM_CALL_THREAD, config.signature, args, loans, 2, &result) ==
              BVM_ERR_LOAN_OVERLAP);
        CHECK(result == 99);
    }
    loans[0].object.read = &source;
    CHECK(bvm_vm_restore(&vm).outcome == BVM_VM_INSTALLED);
    CHECK(bvm_vm_invoke_locations(&vm, BVM_CALL_THREAD, config.signature, args, loans, 2, &result) == BVM_OK);
    CHECK(result == 9);
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
    return 0;
}
