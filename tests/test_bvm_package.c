#include "bvm_package_internal.h"
#include "bvm_sha256.h"

#include <stdio.h>
#include <string.h>

#define CHECK(condition) do { \
    if (!(condition)) { \
        fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); \
        return false; \
    } \
} while (0)

#define COUNT(array) (sizeof(array) / sizeof((array)[0]))

static bool read_fixture(const char *name, uint8_t *bytes, size_t capacity, size_t *size)
{
    FILE *file = fopen(name, "r");
    if (file == NULL) {
        perror(name);
        return false;
    }
    *size = 0u;
    unsigned int byte;
    int result;
    while ((result = fscanf(file, "%2x", &byte)) == 1 && *size < capacity) {
        bytes[(*size)++] = (uint8_t)byte;
    }
    const bool success = result == EOF && ferror(file) == 0;
    return fclose(file) == 0 && success;
}

static bool hex_bytes(uint8_t *bytes, size_t size, const char *hex)
{
    for (size_t i = 0; i < size; ++i) {
        unsigned int byte;
        CHECK(sscanf(hex + 2u * i, "%2x", &byte) == 1);
        bytes[i] = (uint8_t)byte;
    }
    return true;
}

struct probe {
    unsigned int calls;
    struct bvm_package_instance *reenter;
    enum bvm_status nested_status;
};

static int checked_add(struct bvm_native_stack *frame, void *user)
{
    struct probe *probe = user;
    ++probe->calls;
    if (probe->reenter != NULL) {
        probe->nested_status = bvm_exec_entry(probe->reenter, NULL, BVM_CALL_INLINE, NULL, 0u);
    }
    uint32_t right, left;
    if (!bvm_native_pop(frame, &right) || !bvm_native_pop(frame, &left) || right > UINT32_MAX - left) {
        return -1;
    }
    return bvm_native_push(frame, left + right) ? 1 : -1;
}

static const uint8_t u32_type[] = {BVM_LITERAL_U32};
static const uint8_t bool_to_u32[] = {BVM_LITERAL_BOOL, BVM_LITERAL_U32};
static const uint8_t add_types[] = {BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32};
static const uint8_t bad_add_types[] = {BVM_LITERAL_I32, BVM_LITERAL_U32, BVM_LITERAL_U32};
static const uint32_t add_grant[] = {300u};

struct counter {
    uint8_t wire[140];
    size_t size;
    struct probe probe;
    struct bvm_entry_authority entries[2];
    struct bvm_native_authority native;
    struct bvm_package_authority authority;
    struct bvm_package_storage storage;
    uint32_t stack[3];
    uint32_t data[2];
    const struct bvm_native_authority *bindings[2];
    _Alignas(uint16_t) uint8_t scratch[128];
    size_t scratch_size;
};

static bool prepare_counter(struct counter *c)
{
    *c = (struct counter){.data = {17u, 19u}, .stack = {20u, 23u, 25u}, .scratch_size = 76u};
    CHECK(read_fixture("package-v1-counter.hex", c->wire, sizeof(c->wire), &c->size));
    CHECK(c->size == 129u);
    c->entries[0] = (struct bvm_entry_authority){0u, BVM_PROFILE_INLINE, 6u, {0u, 1u, u32_type}};
    c->entries[1] = (struct bvm_entry_authority){7u, BVM_PROFILE_THREAD, 4u, {1u, 1u, bool_to_u32}};
    c->native = (struct bvm_native_authority){
        300u, BVM_NATIVE_INLINE_SAFE, {2u, 1u, add_types}, checked_add, &c->probe,
    };
    c->authority = (struct bvm_package_authority){
        .interface_id = 0x1001u, .entries = c->entries, .entry_count = 2u, .package_limit = 129u,
        .natives = &c->native, .native_count = 1u, .grants = add_grant, .grant_count = 1u,
    };
    c->storage = (struct bvm_package_storage){c->stack, 2u, c->data, 1u, c->bindings, 1u};
    return true;
}

static bool verify_counter(struct counter *c, struct bvm_verified_package *view,
                           enum bvm_package_admission expected)
{
    const unsigned int calls = c->probe.calls;
    uint32_t data[COUNT(c->data)], stack[COUNT(c->stack)];
    memcpy(data, c->data, sizeof(data));
    memcpy(stack, c->stack, sizeof(stack));
    /* Use an odd address and canaries outside the exact quota. */
    c->scratch[0] = 0xacu;
    c->scratch[c->scratch_size + 1u] = 0xcau;
    const enum bvm_package_admission actual = bvm_package_verify(
        view, c->wire, c->size, &c->authority, &c->storage, c->scratch + 1, c->scratch_size);
    if (actual != expected) {
        fprintf(stderr, "admission: got %d, expected %d\n", (int)actual, (int)expected);
        return false;
    }
    CHECK(c->probe.calls == calls);
    CHECK(memcmp(data, c->data, sizeof(data)) == 0);
    CHECK(memcmp(stack, c->stack, sizeof(stack)) == 0);
    CHECK(c->scratch[0] == 0xacu && c->scratch[c->scratch_size + 1u] == 0xcau);
    if (expected != BVM_PACKAGE_ACCEPT) {
        struct bvm_package_instance instance = {0};
        CHECK(bvm_package_init(&instance, view) == BVM_ERR_ARGUMENT);
        CHECK(bvm_exec_entry(&instance, NULL, BVM_CALL_INLINE, NULL, 0u) == BVM_ERR_ARGUMENT);
    }
    return true;
}

static bool counter_vectors(void)
{
    static const struct {
        size_t offset;
        uint8_t byte;
        enum bvm_package_admission expected;
    } edits[] = {
        {0, 0, BVM_PACKAGE_FORMAT},
        {4, 2, BVM_PACKAGE_VERSION},
        {4, 3, BVM_PACKAGE_VERSION},
        {5, 1, BVM_PACKAGE_VERSION},
        {64, 0, BVM_PACKAGE_FORMAT},
        {79, 0, BVM_PACKAGE_FORMAT},
        {88, 3, BVM_PACKAGE_FORMAT},
        {88, 4, BVM_PACKAGE_FORMAT},
        {18, 8, BVM_PACKAGE_INTERFACE},
        {94, 8, BVM_PACKAGE_CODE}, /* First unassigned ISA v0 opcode. */
        {95, 1, BVM_PACKAGE_CODE},
        {104, 1, BVM_PACKAGE_CODE},
        {128, 1, BVM_PACKAGE_CODE}, /* Truncated PUSH. */
        {98, 0, BVM_PACKAGE_STACK_SHAPE}, /* Canonical bool is not a u32. */
        {99, 2, BVM_PACKAGE_ACCEPT}, /* A u32 literal need not be canonical bool. */
        {114, 0x0a, BVM_PACKAGE_CONTROL_FLOW},
        {114, 0, BVM_PACKAGE_CONTROL_FLOW},
        {114, 16, BVM_PACKAGE_CONTROL_FLOW}, /* End of slice. */
        {128, 4, BVM_PACKAGE_CONTROL_FLOW},
        {94, 3, BVM_PACKAGE_STACK_SHAPE},
        {98, 1, BVM_PACKAGE_STACK_SHAPE},
        {56, 1, BVM_PACKAGE_STACK_CLAIM},
        {58, 5, BVM_PACKAGE_FUEL_CLAIM},
    };
    struct counter c;
    struct bvm_verified_package view = {0};
    for (size_t i = 0; i < COUNT(edits); ++i) {
        CHECK(prepare_counter(&c));
        c.wire[edits[i].offset] = edits[i].byte;
        CHECK(verify_counter(&c, &view, edits[i].expected));
    }
    /* Private package/ISA pairs must never fall back to v1 admission. */
    for (uint8_t version = 128u; version <= 131u; ++version) {
        CHECK(prepare_counter(&c));
        c.wire[4] = version;
        c.wire[5] = version;
        CHECK(verify_counter(&c, &view, BVM_PACKAGE_VERSION));
    }
    CHECK(prepare_counter(&c));
    c.wire[c.size++] = 0u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_CAPACITY));
    c.authority.package_limit = 130u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_FORMAT));
    c.size = 128u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_FORMAT));

    CHECK(prepare_counter(&c));
    memcpy(c.wire + 94, (const uint8_t[]){5u, 3u, 0u}, 3u); /* JMP 3 in place of LOAD 0. */
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_STACK_SHAPE));
    CHECK(prepare_counter(&c));
    c.wire[56] = 3u;
    c.storage.stack_capacity = 3u;
    c.scratch_size = 83u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_STACK_CLAIM));
    CHECK(prepare_counter(&c));
    c.wire[98] = 0u;
    c.wire[99] = 2u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_CODE));
    return true;
}

static bool authority_and_capacity(void)
{
    struct counter c;
    struct bvm_verified_package view = {0};
    CHECK(prepare_counter(&c));
    c.native.signature.types = bad_add_types;
    c.authority.grant_count = 0u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_INTERFACE));
    c.native.signature.types = add_types;
    c.native.call = NULL;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_INTERFACE));
    c.native.call = checked_add;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_CAPABILITY));
    c.authority.grant_count = 1u;

    c.storage.data_capacity = 0u;
    c.storage.binding_capacity = 0u;
    c.storage.stack_capacity = 1u;
    c.entries[0].fuel_ceiling = 5u;
    c.scratch_size = 75u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_DATA_CAPACITY));
    c.storage.data_capacity = 1u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_BINDING_CAPACITY));
    c.storage.binding_capacity = 1u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_STACK_CAPACITY));
    c.storage.stack_capacity = 2u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_FUEL_CAPACITY));
    c.entries[0].fuel_ceiling = 6u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_VERIFY_SCRATCH));
    c.wire[128] = 0xffu; /* Later bad code takes precedence over earlier missing scratch. */
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_CODE));

    CHECK(prepare_counter(&c));
    c.storage.data_capacity = 2u;
    c.storage.binding_capacity = 2u;
    c.wire[95] = 1u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_CODE));
    c.wire[95] = 0u;
    c.wire[104] = 1u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_CODE));

    CHECK(prepare_counter(&c));
    c.storage.stack = NULL;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_CONFIGURATION));
    c.storage.stack_capacity = 0u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_STACK_CAPACITY));
    return true;
}

static bool control_flow_and_profiles(void)
{
    struct counter c;
    struct bvm_verified_package view = {0};
    CHECK(prepare_counter(&c));
    static const char *digests[] = {
        "c6b40c07e6c7684ede82c871c3ea3d7dd8363fa41d112be801a4143c9c59066c",
        "23bee9f2bc63f40e70f1ca2455e3e9881363378d644d373ce66d0501f8376bb4",
    };
    for (uint8_t effect = 0u; effect < COUNT(digests); ++effect) {
        CHECK(hex_bytes(c.wire + 18, 32u, digests[effect]));
        c.wire[88] = c.native.effects = effect;
        CHECK(verify_counter(&c, &view, BVM_PACKAGE_PROFILE));
        c.wire[114] = 0x0au;
        CHECK(verify_counter(&c, &view, BVM_PACKAGE_CONTROL_FLOW));
        c.wire[114] = 9u;
    }

    /* Both paths have a valid shape at HALT individually. Only the join
       before DROP is invalid in the second variant. */
    CHECK(prepare_counter(&c));
    c.size = c.authority.package_limit = 133u;
    c.wire[12] = 39u;
    c.wire[68] = 20u;
    c.wire[72] = c.entries[1].fuel_ceiling = 6u;
    memcpy(c.wire + 128, (const uint8_t[]){4u, 2u, 0u, 0u, 0u}, 5u);
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_ACCEPT));
    c.wire[123] = 1u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_STACK_SHAPE));

    CHECK(prepare_counter(&c));
    c.wire[114] = 3u;  /* JZ's fallthrough and branch target coincide. */
    c.wire[119] = 3u;  /* STORE 0; all remaining instructions still reachable. */
    c.wire[120] = 0u;
    c.wire[72] = c.entries[1].fuel_ceiling = 5u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_ACCEPT));

    CHECK(prepare_counter(&c));
    /* JZ 7; LOAD 0; HALT; PUSH u32 0; HALT. Code after HALT is reachable. */
    const uint8_t two_halts[] = {6, 7, 0, 2, 0, 0, 0, 1, 2, 0, 0, 0, 0, 0};
    memcpy(c.wire + 113, two_halts, sizeof(two_halts));
    c.size = 113u + sizeof(two_halts);
    c.wire[12] = 19u + sizeof(two_halts);
    c.wire[68] = sizeof(two_halts);
    c.wire[72] = 3u;
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_ACCEPT));
    return true;
}

static bool expected_result(const struct bvm_package_instance *instance, uint32_t value)
{
    const struct bvm_package_results results = bvm_package_results(instance);
    return results.count == 1u && results.cells != NULL && results.cells[0] == value;
}

static bool no_results(const struct bvm_package_instance *instance)
{
    const struct bvm_package_results results = bvm_package_results(instance);
    return results.count == 0u && results.cells == NULL;
}

static bool counter_execution(void)
{
    struct counter c;
    struct bvm_verified_package view;
    struct bvm_package_instance instance = {0};
    CHECK(prepare_counter(&c));
    CHECK(verify_counter(&c, &view, BVM_PACKAGE_ACCEPT));
    CHECK(c.bindings[0] == &c.native);
    /* Reuse the verifier workspace immediately and leave the wire untouched. */
    memset(c.scratch, 0xcc, sizeof(c.scratch));
    CHECK(bvm_package_init(&instance, &view) == BVM_OK);
    CHECK(c.data[0] == 41u && c.data[1] == 19u && c.probe.calls == 0u);
    CHECK(no_results(&instance));
    struct bvm_verified_package copy = view;
    struct bvm_package_instance not_initialized = {0};
    CHECK(bvm_package_init(&not_initialized, &copy) == BVM_ERR_ARGUMENT);
    c.probe.reenter = &instance;
    CHECK(bvm_exec_entry(&instance, NULL, BVM_CALL_INLINE, NULL, 0u) == BVM_OK);
    CHECK(expected_result(&instance, 42u) && c.data[0] == 42u && c.probe.calls == 1u);
    CHECK(c.probe.nested_status == BVM_ERR_BUSY);
    CHECK(bvm_package_init(&instance, &view) == BVM_ERR_ARGUMENT && c.data[0] == 42u);

    const uint32_t default_id = 0u, entry = 7u, absent = 99u, yes = 1u, no = 0u, bad = 2u;
    CHECK(bvm_exec_entry(&instance, &absent, BVM_CALL_OTHER, NULL, 1u) == BVM_ERR_NO_ENTRY);
    CHECK(no_results(&instance));
    CHECK(bvm_exec_entry(&instance, &entry, BVM_CALL_THREAD, &yes, 1u) == BVM_OK);
    CHECK(expected_result(&instance, 42u));
    CHECK(bvm_exec_entry(&instance, &entry, BVM_CALL_THREAD, &no, 1u) == BVM_OK);
    CHECK(expected_result(&instance, 0u));
    CHECK(bvm_exec_entry(&instance, &entry, BVM_CALL_INLINE, NULL, 1u) == BVM_ERR_CONTEXT);
    CHECK(no_results(&instance));
    CHECK(bvm_exec_entry(&instance, &entry, BVM_CALL_OTHER, &yes, 1u) == BVM_ERR_CONTEXT);
    CHECK(bvm_exec_entry(&instance, &default_id, BVM_CALL_THREAD, NULL, 0u) == BVM_ERR_CONTEXT);
    CHECK(bvm_exec_entry(&instance, &default_id, BVM_CALL_OTHER, NULL, 0u) == BVM_ERR_CONTEXT);
    CHECK(bvm_exec_entry(&instance, &entry, BVM_CALL_THREAD, NULL, 0u) == BVM_ERR_ARGUMENT);
    CHECK(bvm_exec_entry(&instance, &entry, BVM_CALL_THREAD, NULL, 1u) == BVM_ERR_ARGUMENT);
    CHECK(bvm_exec_entry(&instance, &entry, BVM_CALL_THREAD, &yes, 1u) == BVM_OK);
    CHECK(bvm_exec_entry(&instance, &entry, BVM_CALL_THREAD, &bad, 1u) == BVM_ERR_ARGUMENT);
    CHECK(no_results(&instance));
    CHECK(c.data[0] == 42u && c.probe.calls == 1u);

    struct counter overflowing;
    struct bvm_verified_package second_view;
    struct bvm_package_instance second = {0};
    CHECK(prepare_counter(&overflowing));
    memset(overflowing.wire + 80, 0xff, 4u);
    CHECK(verify_counter(&overflowing, &second_view, BVM_PACKAGE_ACCEPT));
    CHECK(bvm_package_init(&second, &second_view) == BVM_OK);
    const uint32_t zero = 0u;
    CHECK(bvm_exec_entry(&second, &zero, BVM_CALL_INLINE, NULL, 0u) == BVM_ERR_NATIVE_FAULT);
    CHECK(no_results(&second) && overflowing.data[0] == UINT32_MAX && overflowing.probe.calls == 1u);
    CHECK(bvm_exec_entry(&second, &entry, BVM_CALL_THREAD, &yes, 1u) == BVM_OK);
    CHECK(expected_result(&second, UINT32_MAX));
    CHECK(c.data[0] == 42u && no_results(&instance));

    struct counter store_then_fault;
    struct bvm_verified_package third_view;
    struct bvm_package_instance third = {0};
    CHECK(prepare_counter(&store_then_fault));
    const uint8_t prefix[] = {1, 2, 255, 255, 255, 255, 3, 0, 0}; /* PUSH max; STORE 0 */
    memmove(store_then_fault.wire + 94 + sizeof(prefix), store_then_fault.wire + 94, 35u);
    memcpy(store_then_fault.wire + 94, prefix, sizeof(prefix));
    store_then_fault.wire[12] = 35u + sizeof(prefix);
    store_then_fault.wire[54] = 19u + sizeof(prefix);
    store_then_fault.wire[58] = store_then_fault.entries[0].fuel_ceiling = 8u;
    store_then_fault.size += sizeof(prefix);
    store_then_fault.authority.package_limit = store_then_fault.size;
    store_then_fault.scratch_size = 106u;
    CHECK(verify_counter(&store_then_fault, &third_view, BVM_PACKAGE_ACCEPT));
    CHECK(bvm_package_init(&third, &third_view) == BVM_OK && store_then_fault.data[0] == 41u);
    CHECK(bvm_exec_entry(&third, NULL, BVM_CALL_INLINE, NULL, 0u) == BVM_ERR_NATIVE_FAULT);
    CHECK(no_results(&third) && store_then_fault.data[0] == UINT32_MAX);
    return true;
}

static bool named_only_vectors(void)
{
    struct bvm_entry_authority entry = {42u, BVM_PROFILE_THREAD, 1u, {0u, 0u, NULL}};
    struct bvm_package_authority authority = {
        .interface_id = 0x1002u, .entries = &entry, .entry_count = 1u, .package_limit = 64u,
    };
    struct bvm_package_storage storage = {0};
    uint8_t wire[70], scratch[25];
    size_t size;
    CHECK(read_fixture("package-v1-named-only.hex", wire, sizeof(wire), &size));
    CHECK(size == 64u);
    struct bvm_verified_package view;
    struct bvm_package_instance instance = {0};
    CHECK(bvm_package_verify(&view, NULL, 0u, &authority, &storage, scratch, 6u) == BVM_PACKAGE_FORMAT);
    CHECK(bvm_package_verify(&view, NULL, size, &authority, &storage, scratch, 6u) ==
          BVM_PACKAGE_CONFIGURATION);
    CHECK(bvm_package_verify(&view, wire, size, &authority, &storage, NULL, 0u) ==
          BVM_PACKAGE_VERIFY_SCRATCH);
    struct bvm_verified_package short_scratch_view = {0};
    struct bvm_package_instance rejected_instance = {0};
    CHECK(bvm_package_verify(&short_scratch_view, wire, size, &authority, &storage,
                             scratch, 5u) == BVM_PACKAGE_VERIFY_SCRATCH);
    CHECK(bvm_package_init(&rejected_instance, &short_scratch_view) == BVM_ERR_ARGUMENT);
    CHECK(bvm_package_verify(&view, wire, size, &authority, &storage, scratch, 6u) == BVM_PACKAGE_ACCEPT);
    memset(scratch, 0xcc, sizeof(scratch));
    CHECK(bvm_package_init(&instance, &view) == BVM_OK);
    const uint32_t selected = 42u, zero = 0u;
    CHECK(bvm_exec_entry(&instance, NULL, BVM_CALL_THREAD, NULL, 0u) == BVM_ERR_NO_ENTRY);
    CHECK(bvm_exec_entry(&instance, &zero, BVM_CALL_THREAD, NULL, 0u) == BVM_ERR_NO_ENTRY);
    CHECK(bvm_exec_entry(&instance, &selected, BVM_CALL_THREAD, NULL, 0u) == BVM_OK);
    CHECK(no_results(&instance));

    /* Rejection cases use a new, unpublished view and a copy of the bytes. */
    uint8_t variant[sizeof(wire)];
    memcpy(variant, wire, size);
    struct bvm_verified_package rejected;
    authority.package_limit = 65u;
    variant[12] = variant[54] = 2u;
    variant[64] = 0u;
    CHECK(bvm_package_verify(&rejected, variant, 65u, &authority, &storage, scratch, 12u) ==
          BVM_PACKAGE_CONTROL_FLOW);
    authority.package_limit = 70u;
    entry.fuel_ceiling = 2u;
    variant[12] = variant[54] = 7u;
    variant[56] = 1u;
    variant[58] = 2u;
    memcpy(variant + 63, (const uint8_t[]){1, 2, 0, 0, 0, 0, 0}, 7u);
    uint32_t stack;
    storage.stack = &stack;
    storage.stack_capacity = 1u;
    CHECK(bvm_package_verify(&rejected, variant, 70u, &authority, &storage, scratch, sizeof(scratch)) ==
          BVM_PACKAGE_STACK_SHAPE);
    return true;
}

enum native_mode { NATIVE_NORMAL, NATIVE_BAD_BOOL, NATIVE_BAD_COUNT, NATIVE_STICKY };

struct typed_probe {
    enum native_mode mode;
    unsigned int calls;
};

static int typed_native(struct bvm_native_stack *frame, void *user)
{
    struct typed_probe *probe = user;
    ++probe->calls;
    uint32_t number, flag;
    if (!bvm_native_pop(frame, &number) || !bvm_native_pop(frame, &flag) ||
        number != 99u || flag != 1u) {
        return -1;
    }
    const uint32_t result_bit = probe->mode == NATIVE_BAD_BOOL ? 2u : 0u;
    if (!bvm_native_push(frame, 11u) || !bvm_native_push(frame, result_bit)) {
        return -1;
    }
    /* The caller's i32 prefix is not a third argument. Even with exact
       input/output counts, the frame effect fails if a helper failed. */
    if (probe->mode == NATIVE_STICKY && bvm_native_pop(frame, &number)) {
        return -1;
    }
    return probe->mode == NATIVE_BAD_COUNT ? 1 : 2;
}

static int empty_native(struct bvm_native_stack *frame, void *user)
{
    (void)frame;
    ++*(unsigned int *)user;
    return 0;
}

static bool typed_bindings(void)
{
    /* Thread entry 7: incoming (i32, bool, u32), final (i32, u32, bool).
     * NATIVE 0 transforms the heterogeneous suffix and preserves the prefix.
     * The second import is deliberately unused in the original. */
    uint8_t wire[94] = {
        [0] = 0x42, 0x56, 0x4d, 0x50, 1, 0, 1, 0, 0, 0, 2, 0, 4, 0, 3, 0x10, 0, 0,
        [50] = 7, 0, 0, 0, 4, 0, 3, 0, 2, 0, 0, 3, 3, 1, 0, 2, 1, 2, 0,
        [69] = 0x2c, 1, 0, 0, 0, 2, 2, 0, 2, 2, 0,
        [80] = 0x2d, 1, 0, 0, 0, 0, 0,
        [87] = 7, 0, 0, 0,
    };
    const char *digest = "d77c7b8c786ade2349c8eaee974dc2d332d0c49d0f65882d37f28f45da7dab3f";
    CHECK(hex_bytes(wire + 18, 32, digest));
    const uint8_t entry_types[] = {1, 0, 2, 1, 2, 0};
    const uint8_t native_types[] = {0, 2, 2, 0};
    const uint8_t swapped_types[] = {2, 0, 2, 0};
    struct typed_probe probe = {0};
    unsigned int empty_calls = 0u;
    struct bvm_native_authority registry[] = {
        {10u, BVM_NATIVE_INLINE_SAFE, {0u, 0u, NULL}, empty_native, &empty_calls},
        {300u, BVM_NATIVE_NONBLOCKING, {2u, 2u, native_types}, typed_native, &probe},
        {301u, BVM_NATIVE_NONBLOCKING, {0u, 0u, NULL}, empty_native, &empty_calls},
    };
    const struct bvm_entry_authority entry = {7u, BVM_PROFILE_THREAD, 3u, {3u, 3u, entry_types}};
    const uint32_t grants[] = {300u, 301u};
    const struct bvm_package_authority authority = {
        .interface_id = 0x1003u, .entries = &entry, .entry_count = 1u, .package_limit = sizeof(wire),
        .natives = registry, .native_count = 3u, .grants = grants, .grant_count = 2u,
    };
    uint32_t stack[3];
    const struct bvm_native_authority *bindings[2];
    const struct bvm_package_storage storage = {stack, 3u, NULL, 0u, bindings, 2u};
    uint8_t scratch[38];
    struct bvm_verified_package view;
    CHECK(bvm_package_verify(&view, wire, 91u, &authority, &storage, scratch, 25u) == BVM_PACKAGE_ACCEPT);
    /* The view is not used until the final variant has been verified. */
    wire[76] = 2u;
    wire[77] = 0u;
    registry[1].signature.types = swapped_types;
    CHECK(hex_bytes(wire + 18, 32u,
                    "54d24dee89b8819195975813a7939ef78e5e9e61f7dcf56f749ee78e21bdccdc"));
    CHECK(bvm_package_verify(&view, wire, 91u, &authority, &storage, scratch, 25u) ==
          BVM_PACKAGE_STACK_SHAPE);
    wire[76] = 0u;
    wire[77] = 2u;
    registry[1].signature.types = native_types;
    wire[84] = registry[2].effects = BVM_NATIVE_MAY_BLOCK;
    CHECK(hex_bytes(wire + 18, 32u,
                    "a835c2c21c063b7480e0122d275e0b0f4af8521aa22f4dcd9c87731831a9f48b"));
    CHECK(bvm_package_verify(&view, wire, 91u, &authority, &storage, scratch, 25u) == BVM_PACKAGE_PROFILE);
    CHECK(probe.calls == 0u && empty_calls == 0u);
    wire[84] = registry[2].effects = BVM_NATIVE_NONBLOCKING;
    CHECK(hex_bytes(wire + 18, 32u, digest));

    wire[12] = wire[54] = 7u;
    wire[58] = 3u;
    memcpy(wire + 90, (const uint8_t[]){7, 1, 0, 0}, 4u); /* NATIVE 1; HALT */
    CHECK(bvm_package_verify(&view, wire, sizeof(wire), &authority, &storage, scratch, sizeof(scratch)) ==
          BVM_PACKAGE_ACCEPT);
    CHECK(bindings[0] == &registry[1] && bindings[1] == &registry[2]);
    CHECK(probe.calls == 0u && empty_calls == 0u);
    struct bvm_package_instance instance = {0};
    CHECK(bvm_package_init(&instance, &view) == BVM_OK);
    const uint32_t args[] = {UINT32_MAX, 1u, 99u};
    const uint32_t id = 7u;
    CHECK(bvm_exec_entry(&instance, &id, BVM_CALL_THREAD, args, COUNT(args)) == BVM_OK);
    const struct bvm_package_results result = bvm_package_results(&instance);
    CHECK(result.count == 3u && result.cells != NULL && result.cells[0] == UINT32_MAX &&
          result.cells[1] == 11u && result.cells[2] == 0u);
    CHECK(probe.calls == 1u && empty_calls == 1u);
    const enum native_mode failures[] = {NATIVE_BAD_BOOL, NATIVE_BAD_COUNT, NATIVE_STICKY};
    for (size_t i = 0; i < COUNT(failures); ++i) {
        probe.mode = failures[i];
        CHECK(bvm_exec_entry(&instance, &id, BVM_CALL_THREAD, args, COUNT(args)) ==
              BVM_ERR_NATIVE_EFFECT);
        CHECK(no_results(&instance) && empty_calls == 1u);
    }
    probe.mode = NATIVE_NORMAL;
    CHECK(bvm_exec_entry(&instance, &id, BVM_CALL_THREAD, args, COUNT(args)) == BVM_OK);
    CHECK(probe.calls == 5u && empty_calls == 2u);
    return true;
}

static bool quota_and_sha256(void)
{
    CHECK(bvm_package_workspace_fits(76u, 19u, 6u, 2u));
    CHECK(!bvm_package_workspace_fits(75u, 19u, 6u, 2u));
#if SIZE_MAX >= UINT32_MAX
    CHECK(!bvm_package_workspace_fits(UINT32_MAX, UINT16_MAX, UINT16_MAX, UINT16_MAX - 1u));
#endif
#if SIZE_MAX >= UINT64_C(4295229434)
    CHECK(!bvm_package_workspace_fits(UINT64_C(4295229433), UINT16_MAX, UINT16_MAX, UINT16_MAX - 1u));
    CHECK(bvm_package_workspace_fits(UINT64_C(4295229434), UINT16_MAX, UINT16_MAX, UINT16_MAX - 1u));
#endif
    static const struct {
        const char *text;
        const char *hex;
    } cases[] = {
        {"", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"},
        {"abc", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"},
        {"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
         "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"},
        {"abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmnoijklmnop"
         "jklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu",
         "cf5b16a778af8380036ce59e7b0492370b249b11e8f07a51afac45037afee9d1"},
    };
    for (size_t i = 0; i < COUNT(cases); ++i) {
        struct bvm_sha256 hash;
        uint8_t actual[32], expected[32];
        CHECK(hex_bytes(expected, sizeof(expected), cases[i].hex));
        bvm_sha256_init(&hash);
        bvm_sha256_update(&hash, NULL, 0u);
        const size_t size = strlen(cases[i].text);
        for (size_t pos = 0; pos < size;) {
            const size_t chunk = size - pos < 9u ? size - pos : 9u;
            bvm_sha256_update(&hash, (const uint8_t *)cases[i].text + pos, chunk);
            pos += chunk;
        }
        bvm_sha256_finish(&hash, actual);
        CHECK(memcmp(actual, expected, sizeof(actual)) == 0);
    }
    return true;
}

int main(void)
{
    return counter_vectors() && authority_and_capacity() && control_flow_and_profiles() &&
           counter_execution() && named_only_vectors() && typed_bindings() && quota_and_sha256()
           ? 0 : 1;
}
