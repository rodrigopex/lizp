/* Run the counter fixture and report state, native calls and results. */
#include "bvm_package_internal.h"

#include <stdio.h>
#include <stdlib.h>

#define CHECK(x) do { if (!(x)) { \
    (void)fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #x); return 1; \
} } while (0)

enum { ENTRY_UPDATE = 10, ENTRY_CHOOSE = 11, ENTRY_SHORT = 12, ENTRY_FAULT = 13 };
enum { NATIVE_ADD_INTRINSIC = 100, NATIVE_ADD_APP = 300, NATIVE_RECORD = 301,
       NATIVE_PREDICATE = 302, NATIVE_FAIL = 303 };
enum { TRACE_CAPACITY = 32, PACKAGE_CAPACITY = 65536, STACK_CAPACITY = 4096,
       DATA_CAPACITY = 4096, BINDING_CAPACITY = 256, SCRATCH_CAPACITY = 65536 };

struct trace_event {
    uint32_t id;
    uint8_t argc;
    uint32_t args[2];
};

struct observations {
    struct trace_event events[TRACE_CAPACITY];
    size_t count;
};

struct native_context {
    uint32_t id;
    struct observations *observations;
};

struct fixture {
    uint8_t bytes[PACKAGE_CAPACITY];
    size_t size;
    struct observations observations;
    struct native_context native_contexts[5];
    struct bvm_entry_authority entries[5];
    struct bvm_native_authority natives[5];
    struct bvm_package_authority authority;
    struct bvm_package_storage storage;
    uint32_t stack[STACK_CAPACITY];
    uint32_t data[DATA_CAPACITY];
    const struct bvm_native_authority *bindings[BINDING_CAPACITY];
    uint8_t scratch[SCRATCH_CAPACITY];
    struct bvm_verified_package view;
    struct bvm_package_instance instance;
};

static bool record_trace(struct native_context *context, uint8_t argc,
                         uint32_t first, uint32_t second)
{
    struct observations *observations = context->observations;
    if (observations->count >= TRACE_CAPACITY) return false;
    struct trace_event *event = &observations->events[observations->count++];
    event->id = context->id;
    event->argc = argc;
    event->args[0] = first;
    event->args[1] = second;
    return true;
}

static int checked_add(struct bvm_native_stack *frame, void *user)
{
    struct native_context *context = user;
    uint32_t right, left;
    if (!bvm_native_pop(frame, &right) || !bvm_native_pop(frame, &left) ||
        !record_trace(context, 2u, left, right) || right > UINT32_MAX - left) {
        return -1;
    }
    return bvm_native_push(frame, left + right) ? 1 : -1;
}

static int record_value(struct bvm_native_stack *frame, void *user)
{
    struct native_context *context = user;
    uint32_t value;
    if (!bvm_native_pop(frame, &value) || !record_trace(context, 1u, value, 0u)) {
        return -1;
    }
    return 0;
}

static int predicate(struct bvm_native_stack *frame, void *user)
{
    struct native_context *context = user;
    uint32_t value;
    if (!bvm_native_pop(frame, &value) || !record_trace(context, 1u, value, 0u)) {
        return -1;
    }
    return bvm_native_push(frame, value != 0u ? 1u : 0u) ? 1 : -1;
}

static int deliberate_fault(struct bvm_native_stack *frame, void *user)
{
    struct native_context *context = user;
    (void)frame;
    (void)record_trace(context, 0u, 0u, 0u);
    return -1;
}

static int parse_size(const char *text, size_t *value)
{
    char *end = NULL;
    const unsigned long parsed = strtoul(text, &end, 10);
    if (end == text || *end != '\0') return 0;
    *value = (size_t)parsed;
    return (unsigned long)*value == parsed;
}

static int read_package(const char *path, uint8_t *bytes, size_t capacity, size_t *size)
{
    FILE *file = fopen(path, "rb");
    if (file == NULL) return 0;
    *size = fread(bytes, 1u, capacity, file);
    int overflow = 0;
    if (*size == capacity && fgetc(file) != EOF) overflow = 1;
    const int failed = ferror(file);
    const int closed = fclose(file);
    return !overflow && !failed && closed == 0 && *size != 0u;
}

static void initialize_fixture(struct fixture *f, const char *path,
                               size_t stack_capacity, size_t data_capacity,
                               size_t binding_capacity,
                               size_t package_limit, const size_t fuels[5])
{
    static const uint8_t u32[] = {BVM_LITERAL_U32};
    static const uint8_t u32_to_u32[] = {BVM_LITERAL_U32, BVM_LITERAL_U32};
    static const uint8_t bool_arg_result[] = {BVM_LITERAL_BOOL, BVM_LITERAL_U32};
    static const uint8_t bool_type[] = {BVM_LITERAL_BOOL};
    static const uint8_t binary_u32[] = {
        BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32,
    };
    static const uint8_t unary_bool[] = {BVM_LITERAL_U32, BVM_LITERAL_BOOL};
    f->native_contexts[0] = (struct native_context){NATIVE_ADD_INTRINSIC, &f->observations};
    f->native_contexts[1] = (struct native_context){NATIVE_ADD_APP, &f->observations};
    f->native_contexts[2] = (struct native_context){NATIVE_RECORD, &f->observations};
    f->native_contexts[3] = (struct native_context){NATIVE_PREDICATE, &f->observations};
    f->native_contexts[4] = (struct native_context){NATIVE_FAIL, &f->observations};
    f->entries[0] = (struct bvm_entry_authority){
        0u, BVM_PROFILE_THREAD, (uint16_t)fuels[0], {0u, 1u, u32},
    };
    f->entries[1] = (struct bvm_entry_authority){
        ENTRY_UPDATE, BVM_PROFILE_THREAD, (uint16_t)fuels[1], {1u, 1u, u32_to_u32},
    };
    f->entries[2] = (struct bvm_entry_authority){
        ENTRY_CHOOSE, BVM_PROFILE_THREAD, (uint16_t)fuels[2], {1u, 1u, bool_arg_result},
    };
    f->entries[3] = (struct bvm_entry_authority){
        ENTRY_SHORT, BVM_PROFILE_THREAD, (uint16_t)fuels[3], {0u, 1u, bool_type},
    };
    f->entries[4] = (struct bvm_entry_authority){
        ENTRY_FAULT, BVM_PROFILE_THREAD, (uint16_t)fuels[4], {0u, 1u, u32},
    };
    f->natives[0] = (struct bvm_native_authority){
        NATIVE_ADD_INTRINSIC, BVM_NATIVE_INLINE_SAFE, {2u, 1u, binary_u32},
        checked_add, &f->native_contexts[0],
    };
    f->natives[1] = (struct bvm_native_authority){
        NATIVE_ADD_APP, BVM_NATIVE_INLINE_SAFE, {2u, 1u, binary_u32},
        checked_add, &f->native_contexts[1],
    };
    f->natives[2] = (struct bvm_native_authority){
        NATIVE_RECORD, BVM_NATIVE_INLINE_SAFE, {1u, 0u, u32},
        record_value, &f->native_contexts[2],
    };
    f->natives[3] = (struct bvm_native_authority){
        NATIVE_PREDICATE, BVM_NATIVE_INLINE_SAFE, {1u, 1u, unary_bool},
        predicate, &f->native_contexts[3],
    };
    f->natives[4] = (struct bvm_native_authority){
        NATIVE_FAIL, BVM_NATIVE_INLINE_SAFE, {0u, 1u, u32},
        deliberate_fault, &f->native_contexts[4],
    };
    static const uint32_t grants[] = {
        NATIVE_ADD_INTRINSIC, NATIVE_ADD_APP, NATIVE_RECORD, NATIVE_PREDICATE, NATIVE_FAIL,
    };
    f->authority = (struct bvm_package_authority){
        .interface_id = 0x3c01u, .entries = f->entries, .entry_count = 5u,
        .natives = f->natives, .native_count = 5u, .grants = grants, .grant_count = 5u,
        .package_limit = package_limit,
    };
    f->storage = (struct bvm_package_storage){
        f->stack, stack_capacity, f->data, data_capacity, f->bindings, binding_capacity,
    };
    if (!read_package(path, f->bytes, sizeof(f->bytes), &f->size)) f->size = 0u;
}

static void print_call(const char *case_name, const char *label,
                       const struct fixture *f, enum bvm_status status,
                       struct bvm_package_results result)
{
    (void)printf("{\"case\":\"%s\",\"call\":\"%s\",\"status\":%d,\"results\":[",
                 case_name, label, (int)status);
    for (size_t i = 0u; i < result.count; ++i) {
        if (i != 0u) (void)putchar(',');
        (void)printf("%u", (unsigned int)result.cells[i]);
    }
    (void)printf("],\"state\":%u,\"trace\":[", (unsigned int)f->data[0]);
    for (size_t i = 0u; i < f->observations.count; ++i) {
        const struct trace_event *event = &f->observations.events[i];
        if (i != 0u) (void)putchar(',');
        (void)printf("{\"id\":%u,\"args\":[", (unsigned int)event->id);
        for (size_t arg = 0u; arg < event->argc; ++arg) {
            if (arg != 0u) (void)putchar(',');
            (void)printf("%u", (unsigned int)event->args[arg]);
        }
        (void)printf("]}");
    }
    (void)printf("]}\n");
}

static int invoke_report(struct fixture *f, const char *case_name, const char *label,
                         uint32_t id, const uint32_t *args, size_t argc)
{
    f->observations.count = 0u;
    const enum bvm_status status = bvm_exec_entry(
        &f->instance, id == 0u ? NULL : &id, BVM_CALL_THREAD, args, argc);
    const struct bvm_package_results result = bvm_package_results(&f->instance);
    CHECK(result.count <= f->storage.stack_capacity);
    CHECK(result.cells == (result.count == 0u ? NULL : f->storage.stack));
    CHECK(status == BVM_OK || result.count == 0u);
    print_call(case_name, label, f, status, result);
    return 0;
}

static enum bvm_package_admission admit(struct fixture *f, size_t scratch_capacity)
{
    return bvm_package_verify(&f->view, f->bytes, f->size, &f->authority, &f->storage,
                              f->scratch, scratch_capacity);
}

static int make_instance(const char *path, const size_t capacities[5],
                         const size_t fuels[5], struct fixture *f)
{
    initialize_fixture(f, path, capacities[0], capacities[1], capacities[2],
                       capacities[4], fuels);
    if (f->size == 0u) return 2;
    if (admit(f, capacities[3]) != BVM_PACKAGE_ACCEPT) return 3;
    if (bvm_package_init(&f->instance, &f->view) != BVM_OK || f->data[0] != 3u) return 4;
    return 0;
}

static int scenario_normal(const char *path, const size_t capacities[5],
                           const size_t fuels[5])
{
    struct fixture f = {0};
    CHECK(make_instance(path, capacities, fuels, &f) == 0);
    const uint32_t delta = 4u, yes = 1u, no = 0u;
    CHECK(invoke_report(&f, "normal", "default", 0u, NULL, 0u) == 0);
    CHECK(invoke_report(&f, "normal", "update", ENTRY_UPDATE, &delta, 1u) == 0);
    CHECK(invoke_report(&f, "normal", "choose-true", ENTRY_CHOOSE, &yes, 1u) == 0);
    CHECK(invoke_report(&f, "normal", "choose-false", ENTRY_CHOOSE, &no, 1u) == 0);
    CHECK(invoke_report(&f, "normal", "short", ENTRY_SHORT, NULL, 0u) == 0);
    CHECK(invoke_report(&f, "normal", "fault", ENTRY_FAULT, NULL, 0u) == 0);
    CHECK(invoke_report(&f, "normal", "after-fault", 0u, NULL, 0u) == 0);
    return 0;
}

static int scenario_update(const char *path, const size_t capacities[5],
                           const size_t fuels[5], const char *name, uint32_t delta)
{
    struct fixture f = {0};
    CHECK(make_instance(path, capacities, fuels, &f) == 0);
    CHECK(invoke_report(&f, name, "update", ENTRY_UPDATE, &delta, 1u) == 0);
    CHECK(invoke_report(&f, name, "after-update", 0u, NULL, 0u) == 0);
    const uint32_t no = 0u;
    CHECK(invoke_report(&f, name, "choose-false", ENTRY_CHOOSE, &no, 1u) == 0);
    return 0;
}

int main(int argc, char **argv)
{
    if (argc != 12) {
        (void)fprintf(stderr,
                      "usage: runner PACKAGE STACK DATA BINDINGS SCRATCH PACKAGE_LIMIT FUEL0 FUEL10 FUEL11 FUEL12 FUEL13\n");
        return 2;
    }
    size_t capacities[5], fuels[5];
    for (size_t i = 0u; i < 5u; ++i) {
        if (!parse_size(argv[i + 2u], &capacities[i])) return 2;
    }
    for (size_t i = 0u; i < 5u; ++i) {
        if (!parse_size(argv[i + 7u], &fuels[i]) || fuels[i] > UINT16_MAX) return 2;
    }
    if (capacities[0] > STACK_CAPACITY || capacities[1] > DATA_CAPACITY ||
        capacities[2] > BINDING_CAPACITY || capacities[3] > SCRATCH_CAPACITY ||
        capacities[4] > PACKAGE_CAPACITY) return 2;

    struct fixture admission = {0};
    initialize_fixture(&admission, argv[1], capacities[0], capacities[1], capacities[2],
                       capacities[4], fuels);
    if (admission.size == 0u) return 2;
    const enum bvm_package_admission admission_status = admit(&admission, capacities[3]);
    if (admission_status != BVM_PACKAGE_ACCEPT) {
        (void)printf("REJECT %d\n", (int)admission_status);
        return 0;
    }
    CHECK(scenario_normal(argv[1], capacities, fuels) == 0);
    CHECK(scenario_update(argv[1], capacities, fuels, "boundary-success", UINT32_C(0x7ffffffe)) == 0);
    CHECK(scenario_update(argv[1], capacities, fuels, "outer-overflow", UINT32_C(0x7fffffff)) == 0);
    CHECK(scenario_update(argv[1], capacities, fuels, "inner-overflow", UINT32_C(0x80000000)) == 0);
    return 0;
}
