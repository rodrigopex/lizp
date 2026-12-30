#include "bvm_package_internal.h"
#include "bvm_sha256.h"

#include <string.h>

static bool valid_span(const void *pointer, size_t count, size_t item_size)
{
    return count <= SIZE_MAX / item_size && (count == 0u || pointer != NULL);
}

static bool valid_types(const uint8_t *types, size_t count)
{
    if (count != 0u && types == NULL) {
        return false;
    }
    for (size_t i = 0; i < count; ++i) {
        if (!bvm_type_valid(types[i])) {
            return false;
        }
    }
    return true;
}

bool bvm_package_typed_signature_valid(struct bvm_signature signature)
{
    return signature.resultc <= 1u && valid_types(signature.types, bvm_signature_size(signature));
}

static bool valid_authority(const struct bvm_package_authority *a, bool machine)
{
    if (a == NULL || a->interface_id == 0u ||
        (machine ? (a->entry_count != 0u || a->grant_count != 0u)
                 : a->entry_count == 0u) ||
        !valid_span(a->entries, a->entry_count, sizeof(*a->entries)) ||
        !valid_span(a->natives, a->native_count, sizeof(*a->natives)) ||
        !valid_span(a->grants, a->grant_count, sizeof(*a->grants))) {
        return false;
    }
    for (size_t i = 0; i < a->entry_count; ++i) {
        const struct bvm_entry_authority *entry = &a->entries[i];
        if ((i != 0u && entry->id <= a->entries[i - 1u].id) ||
            (entry->id == 0u && entry->signature.argc != 0u) ||
            entry->profile > BVM_PROFILE_INLINE ||
            !valid_types(entry->signature.types, bvm_signature_size(entry->signature))) {
            return false;
        }
    }
    for (size_t i = 0; i < a->native_count; ++i) {
        const struct bvm_native_authority *native = &a->natives[i];
        if (native->id == 0u || (i != 0u && native->id <= a->natives[i - 1u].id) ||
            native->effects > BVM_NATIVE_INLINE_SAFE ||
            !valid_types(native->signature.types, bvm_signature_size(native->signature))) {
            return false;
        }
    }
    size_t native_index = 0u;
    for (size_t i = 0; i < a->grant_count; ++i) {
        const uint32_t id = a->grants[i];
        if (i != 0u && id <= a->grants[i - 1u]) {
            return false;
        }
        while (native_index < a->native_count && a->natives[native_index].id < id) {
            ++native_index;
        }
        if (native_index == a->native_count || a->natives[native_index].id != id) {
            return false;
        }
    }
    return true;
}

bool bvm_package_machine_authority_valid(const struct bvm_package_authority *authority)
{
    return valid_authority(authority, true);
}

bool bvm_package_msleep_valid(const struct bvm_package_authority *authority,
                              const struct bvm_msleep_config *msleep)
{
    if (msleep == NULL) {
        return true;
    }
    if (!valid_authority(authority, true) ||
        msleep->sleep_native_id != BVM_MSLEEP_NATIVE_ID ||
        msleep->max_call_ms == 0u || msleep->max_call_ms > INT32_MAX ||
        msleep->max_invocation_ms < msleep->max_call_ms) {
        return false;
    }
    for (size_t i = 0; i < authority->native_count; ++i) {
        const struct bvm_native_authority *native = &authority->natives[i];
        if (native->id == msleep->sleep_native_id) {
            return native->effects == BVM_NATIVE_MAY_BLOCK && native->call != NULL &&
                   native->user == (const void *)msleep &&
                   native->signature.argc == 1u && native->signature.resultc == 1u &&
                   native->signature.types[0] == BVM_LITERAL_I32 &&
                   native->signature.types[1] == BVM_LITERAL_I32;
        }
    }
    return false;
}

static bool valid_storage(const struct bvm_package_storage *storage)
{
    return storage != NULL &&
           valid_span(storage->stack, storage->stack_capacity, sizeof(*storage->stack)) &&
           valid_span(storage->data, storage->data_capacity, sizeof(*storage->data)) &&
           valid_span(storage->bindings, storage->binding_capacity, sizeof(*storage->bindings));
}

static enum bvm_package_admission frame_package(struct bvm_verified_package *view,
                                                 const uint8_t *bytes, size_t size,
                                                 size_t package_limit, const uint8_t **imports,
                                                 bool allow_v2, bool typed)
{
    static const uint8_t magic[] = {0x42, 0x56, 0x4d, 0x50};
    if (size > package_limit) {
        return BVM_PACKAGE_CAPACITY;
    }
    if (size < BVM_PACKAGE_HEADER_SIZE || memcmp(bytes, magic, sizeof(magic)) != 0) {
        return BVM_PACKAGE_FORMAT;
    }
    if (bytes[5] != 0u || (typed ? bytes[4] != BVM_PACKAGE_TYPED_VERSION
                                  : bytes[4] != 1u && !(allow_v2 && bytes[4] == 2u))) {
        return BVM_PACKAGE_VERSION;
    }
    const uint16_t entry_count = bvm_read_u16(bytes + 6);
    const uint16_t slot_count = bvm_read_u16(bytes + 8);
    const uint16_t import_count = bvm_read_u16(bytes + 10);
    const size_t code_size = bvm_read_u16(bytes + 12);
    if (entry_count == 0u || code_size == 0u || code_size > size - BVM_PACKAGE_HEADER_SIZE ||
        bvm_read_u32(bytes + 14) == 0u) {
        return BVM_PACKAGE_FORMAT;
    }
    const size_t metadata_end = size - code_size;
    size_t pos = BVM_PACKAGE_HEADER_SIZE;
    size_t code_left = code_size;
    uint32_t last_id = 0u;
    for (size_t i = 0; i < entry_count; ++i) {
        if (BVM_PACKAGE_ENTRY_PREFIX > metadata_end - pos) {
            return BVM_PACKAGE_FORMAT;
        }
        const uint8_t *p = bytes + pos;
        const uint32_t id = bvm_read_u32(p);
        const size_t length = bvm_read_u16(p + 4);
        const size_t type_count = (size_t)p[11] + p[12];
        pos += BVM_PACKAGE_ENTRY_PREFIX;
        if ((i != 0u && id <= last_id) || (id == 0u && p[11] != 0u) ||
            length == 0u || length > code_left || bvm_read_u16(p + 6) == UINT16_MAX ||
            bvm_read_u16(p + 8) == 0u || p[10] > BVM_PROFILE_INLINE ||
            type_count > metadata_end - pos || !valid_types(bytes + pos, type_count)) {
            return BVM_PACKAGE_FORMAT;
        }
        pos += type_count;
        code_left -= length;
        last_id = id;
    }
    if (code_left != 0u) {
        return BVM_PACKAGE_FORMAT;
    }
    view->private_slots = bytes + pos;
    for (size_t i = 0; i < slot_count; ++i) {
        if (BVM_PACKAGE_SLOT_SIZE > metadata_end - pos ||
            !bvm_cell_valid(bytes[pos], bvm_read_u32(bytes + pos + 1u))) {
            return BVM_PACKAGE_FORMAT;
        }
        pos += BVM_PACKAGE_SLOT_SIZE;
    }
    *imports = bytes + pos;
    last_id = 0u;
    for (size_t i = 0; i < import_count; ++i) {
        if (BVM_PACKAGE_IMPORT_PREFIX > metadata_end - pos) {
            return BVM_PACKAGE_FORMAT;
        }
        const uint8_t *p = bytes + pos;
        const uint32_t id = bvm_read_u32(p);
        const size_t type_count = (size_t)p[5] + p[6];
        pos += BVM_PACKAGE_IMPORT_PREFIX;
        if (id <= last_id || p[4] > BVM_NATIVE_INLINE_SAFE ||
            type_count > metadata_end - pos || !valid_types(bytes + pos, type_count)) {
            return BVM_PACKAGE_FORMAT;
        }
        pos += type_count;
        last_id = id;
    }
    if (pos != metadata_end) {
        return BVM_PACKAGE_FORMAT;
    }
    view->private_bytes = bytes;
    view->private_code = bytes + metadata_end;
    view->private_entry_count = entry_count;
    view->private_slot_count = slot_count;
    view->private_import_count = import_count;
    return BVM_PACKAGE_ACCEPT;
}

static bool signature_matches(struct bvm_signature trusted, struct bvm_signature wire)
{
    const size_t count = bvm_signature_size(trusted);
    return trusted.argc == wire.argc && trusted.resultc == wire.resultc &&
           (count == 0u || memcmp(trusted.types, wire.types, count) == 0);
}

static void encode_u32(uint8_t *p, uint32_t value)
{
    for (size_t i = 0; i < 4u; ++i) {
        p[i] = (uint8_t)(value >> (8u * i));
    }
}

static void hash_descriptor(struct bvm_sha256 *hash, uint32_t id, uint8_t mode,
                            struct bvm_signature signature)
{
    uint8_t prefix[7] = {0u, 0u, 0u, 0u, mode, signature.argc, signature.resultc};
    encode_u32(prefix, id);
    bvm_sha256_update(hash, prefix, sizeof(prefix));
    bvm_sha256_update(hash, signature.types, bvm_signature_size(signature));
}

/* Both authoritative registry and wire imports are sorted. Resolve them in
 * linear time; do not write references before checking binding capacity. */
static const struct bvm_native_authority *resolve(const struct bvm_package_authority *a,
                                                  size_t *index, uint32_t id)
{
    while (*index < a->native_count && a->natives[*index].id < id) {
        ++*index;
    }
    return *index < a->native_count && a->natives[*index].id == id ? &a->natives[*index] : NULL;
}

static const uint8_t *next_import(const uint8_t *p)
{
    return p + BVM_PACKAGE_IMPORT_PREFIX + (size_t)p[5] + p[6];
}

static bool interface_matches(const struct bvm_verified_package *view,
                              const struct bvm_package_authority *a, const uint8_t *import,
                              const struct bvm_signature *machine_signature,
                              const struct bvm_msleep_config *msleep)
{
    if (a->interface_id != bvm_read_u32(view->private_bytes + 14) ||
        (machine_signature != NULL ? view->private_entry_count != 1u
                                   : a->entry_count != view->private_entry_count)) {
        return false;
    }
    uint8_t domain[] = {
        0x42, 0x56, 0x4d, 0x2d, 0x49, 0x46, 0x41, 0x43, 0x45, 0x2d, 0x76, 0x31, 0x00,
    };
    const bool v2 = view->private_bytes[4] == 2u;
    domain[11] = (uint8_t)(0x30u + view->private_bytes[4]);
    const uint16_t entry_count = view->private_entry_count;
    uint8_t preface[] = {0u, 0u, 0u, 0u, 0u, (uint8_t)entry_count,
                         (uint8_t)(entry_count >> 8)};
    encode_u32(preface + 1, a->interface_id);
    struct bvm_sha256 hash;
    bvm_sha256_init(&hash);
    bvm_sha256_update(&hash, domain, sizeof(domain));
    bvm_sha256_update(&hash, preface, sizeof(preface));

    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    for (size_t i = 0; i < entry_count; ++i) {
        const struct bvm_package_entry wire = bvm_package_next_entry(&cursor);
        if (machine_signature != NULL) {
            if ((bvm_package_is_typed(view) && wire.id != BVM_PACKAGE_MACHINE_ENTRY_ID) ||
                !signature_matches(*machine_signature, wire.signature)) {
                return false;
            }
            /* V1 has no fixed wire ID. Thread-only policy still follows code
             * decoding and structural validation, as for legacy machines. */
            hash_descriptor(&hash, wire.id, wire.profile, *machine_signature);
        } else {
            const struct bvm_entry_authority *entry = &a->entries[i];
            if (entry->id != wire.id || entry->profile != wire.profile ||
                !signature_matches(entry->signature, wire.signature)) {
                return false;
            }
            hash_descriptor(&hash, entry->id, entry->profile, entry->signature);
        }
    }
    const uint8_t import_count[] = {(uint8_t)view->private_import_count,
                                    (uint8_t)(view->private_import_count >> 8)};
    bvm_sha256_update(&hash, import_count, sizeof(import_count));
    size_t index = 0u;
    for (size_t i = 0; i < view->private_import_count; ++i, import = next_import(import)) {
        const struct bvm_native_authority *native = resolve(a, &index, bvm_read_u32(import));
        const struct bvm_signature signature = {import[5], import[6],
                                                 import + BVM_PACKAGE_IMPORT_PREFIX};
        if (native == NULL || native->call == NULL || native->effects != import[4] ||
            !signature_matches(native->signature, signature)) {
            return false;
        }
        hash_descriptor(&hash, native->id, native->effects, native->signature);
    }
    if (v2) {
        uint8_t limits[12];
        encode_u32(limits, msleep->sleep_native_id);
        encode_u32(limits + 4, msleep->max_call_ms);
        encode_u32(limits + 8, msleep->max_invocation_ms);
        bvm_sha256_update(&hash, limits, sizeof(limits));
    }
    uint8_t digest[32];
    bvm_sha256_finish(&hash, digest);
    return memcmp(view->private_bytes + 18, digest, sizeof(digest)) == 0;
}

static bool imports_granted(const struct bvm_verified_package *view,
                            const struct bvm_package_authority *a, const uint8_t *import)
{
    size_t grant = 0u;
    for (size_t i = 0; i < view->private_import_count; ++i, import = next_import(import)) {
        const uint32_t id = bvm_read_u32(import);
        while (grant < a->grant_count && a->grants[grant] < id) {
            ++grant;
        }
        if (grant == a->grant_count || a->grants[grant] != id) {
            return false;
        }
    }
    return true;
}

static enum bvm_package_admission check_capacities(const struct bvm_verified_package *view,
                                                    const struct bvm_package_authority *a,
                                                    const struct bvm_package_storage *storage,
                                                    uint16_t machine_fuel_ceiling)
{
    if (view->private_slot_count > storage->data_capacity) {
        return BVM_PACKAGE_DATA_CAPACITY;
    }
    if (view->private_import_count > storage->binding_capacity) {
        return BVM_PACKAGE_BINDING_CAPACITY;
    }
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    bool fuel_fits = true;
    for (size_t i = 0; i < view->private_entry_count; ++i) {
        const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
        if (entry.stack > storage->stack_capacity) {
            return BVM_PACKAGE_STACK_CAPACITY;
        }
        const uint16_t ceiling = machine_fuel_ceiling != 0u
                                 ? machine_fuel_ceiling : a->entries[i].fuel_ceiling;
        if (entry.fuel > ceiling) {
            fuel_fits = false;
        }
    }
    return fuel_fits ? BVM_PACKAGE_ACCEPT : BVM_PACKAGE_FUEL_CAPACITY;
}

static bool valid_argument_slots(const struct bvm_verified_package *view, struct bvm_signature sig)
{
    if (view->private_slot_count < sig.argc) {
        return false;
    }
    const uint8_t *slot = view->private_slots;
    for (size_t i = 0; i < sig.argc; ++i, slot += BVM_PACKAGE_SLOT_SIZE) {
        if (slot[0] != sig.types[i] || bvm_read_u32(slot + 1u) != 0u) {
            return false;
        }
    }
    return true;
}

static enum bvm_package_admission verify_package(
    struct bvm_verified_package *out, const uint8_t *bytes, size_t size,
    const struct bvm_package_authority *authority,
    const struct bvm_package_storage *storage, uint8_t *scratch, size_t scratch_size,
    uint16_t machine_fuel_ceiling, const struct bvm_signature *machine_signature,
    const struct bvm_msleep_config *msleep, bool typed)
{
    if (out == NULL) {
        return BVM_PACKAGE_CONFIGURATION;
    }
    *out = (struct bvm_verified_package){0};
    const bool machine = machine_signature != NULL;
    if (!valid_span(bytes, size, 1u) || !valid_span(scratch, scratch_size, 1u) ||
        !valid_storage(storage) || !valid_authority(authority, machine) ||
        !bvm_package_msleep_valid(authority, msleep) ||
        (msleep != NULL &&
         (machine_signature == NULL || machine_signature->argc != 1u ||
          machine_signature->resultc != 1u || machine_signature->types == NULL ||
          machine_signature->types[0] != BVM_LITERAL_U32 ||
          machine_signature->types[1] != BVM_LITERAL_U32)) ||
        (typed && (!machine || !bvm_package_typed_signature_valid(*machine_signature))) ||
        (machine && (machine_fuel_ceiling == 0u ||
                     !valid_types(machine_signature->types,
                                  bvm_signature_size(*machine_signature))))) {
        return BVM_PACKAGE_CONFIGURATION;
    }
    struct bvm_verified_package view = {
        .private_stack = storage->stack,
        .private_data = storage->data,
        .private_bindings = storage->bindings,
    };
    const uint8_t *import = NULL;
    enum bvm_package_admission status = frame_package(&view, bytes, size,
                                                       authority->package_limit, &import,
                                                       machine && msleep != NULL, typed);
    if (status != BVM_PACKAGE_ACCEPT) {
        return status;
    }
    if (!interface_matches(&view, authority, import, machine_signature, msleep)) {
        return BVM_PACKAGE_INTERFACE;
    }
    if (typed && !valid_argument_slots(&view, *machine_signature)) {
        return BVM_PACKAGE_FORMAT;
    }
    /* The replaceable VM's registry is exactly its exposed subset. */
    if (!machine && !imports_granted(&view, authority, import)) {
        return BVM_PACKAGE_CAPABILITY;
    }
    status = check_capacities(&view, authority, storage, machine_fuel_ceiling);
    if (status != BVM_PACKAGE_ACCEPT) {
        return status;
    }
    size_t index = 0u;
    for (size_t i = 0; i < view.private_import_count; ++i, import = next_import(import)) {
        storage->bindings[i] = resolve(authority, &index, bvm_read_u32(import));
    }
    status = bvm_package_verify_code(&view, scratch, scratch_size, machine,
                                      bytes[4] == 2u ? msleep : NULL);
    if (status == BVM_PACKAGE_ACCEPT) {
        view.private_verified = out;
        *out = view;
    }
    return status;
}

enum bvm_package_admission bvm_package_verify(
    struct bvm_verified_package *out, const uint8_t *bytes, size_t size,
    const struct bvm_package_authority *authority,
    const struct bvm_package_storage *storage, uint8_t *scratch, size_t scratch_size)
{
    return verify_package(out, bytes, size, authority, storage, scratch, scratch_size,
                          0u, NULL, NULL, false);
}

enum bvm_package_admission bvm_package_verify_machine(
    struct bvm_verified_package *out, const uint8_t *bytes, size_t size,
    const struct bvm_package_authority *authority,
    const struct bvm_package_storage *storage, uint8_t *scratch, size_t scratch_size,
    uint16_t fuel_ceiling, struct bvm_signature signature)
{
    return bvm_package_verify_machine_msleep(out, bytes, size, authority, storage,
                                             scratch, scratch_size, fuel_ceiling,
                                             signature, NULL);
}

enum bvm_package_admission bvm_package_verify_machine_msleep(
    struct bvm_verified_package *out, const uint8_t *bytes, size_t size,
    const struct bvm_package_authority *authority,
    const struct bvm_package_storage *storage, uint8_t *scratch, size_t scratch_size,
    uint16_t fuel_ceiling, struct bvm_signature signature,
    const struct bvm_msleep_config *msleep)
{
    if (fuel_ceiling == 0u) {
        if (out != NULL) {
            *out = (struct bvm_verified_package){0};
        }
        return BVM_PACKAGE_CONFIGURATION;
    }
    return verify_package(out, bytes, size, authority, storage, scratch, scratch_size,
                          fuel_ceiling, &signature, msleep, false);
}

enum bvm_package_admission bvm_package_verify_typed_machine(
    struct bvm_verified_package *out, const uint8_t *bytes, size_t size,
    const struct bvm_package_authority *authority,
    const struct bvm_package_storage *storage, uint8_t *scratch, size_t scratch_size,
    uint16_t fuel_ceiling, struct bvm_signature signature)
{
    return verify_package(out, bytes, size, authority, storage, scratch, scratch_size,
                          fuel_ceiling, &signature, NULL, true);
}

void bvm_package_activate_verified(struct bvm_package_instance *instance,
                                   const struct bvm_verified_package *view)
{
    const uint8_t *slot = view->private_slots;
    for (size_t i = 0; i < view->private_slot_count; ++i, slot += BVM_PACKAGE_SLOT_SIZE) {
        view->private_data[i] = bvm_read_u32(slot + 1);
    }
    *instance = (struct bvm_package_instance){.private_instance = instance, .private_view = view};
}

enum bvm_status bvm_package_init(struct bvm_package_instance *instance,
                                 const struct bvm_verified_package *view)
{
    if (instance == NULL || instance->private_instance != NULL ||
        view == NULL || view->private_verified != view) {
        return BVM_ERR_ARGUMENT;
    }
    bvm_package_activate_verified(instance, view);
    return BVM_OK;
}

static bool valid_instance(const struct bvm_package_instance *instance)
{
    return instance != NULL && instance->private_instance == instance &&
           instance->private_view->private_verified == instance->private_view;
}

static bool context_matches(uint8_t profile, enum bvm_call_context context)
{
    return (profile == BVM_PROFILE_THREAD && context == BVM_CALL_THREAD) ||
           (profile == BVM_PROFILE_INLINE && context == BVM_CALL_INLINE);
}

static enum bvm_status run_entry(struct bvm_package_instance *instance,
                                  const struct bvm_package_entry *entry, size_t depth)
{
    const struct bvm_verified_package *view = instance->private_view;
    const struct bvm_execution execution = {
        .code = entry->code,
        .code_size = entry->length,
        .stack = view->private_stack,
        .stack_capacity = entry->stack,
        .data = view->private_data,
        .data_capacity = view->private_slot_count,
        .native_count = view->private_import_count,
        .bindings = view->private_bindings,
        .code_validated = true,
    };
    instance->private_result_count = 0u;
    instance->private_busy = true;
    size_t result_count = 0u;
    const enum bvm_status status = bvm_run(&execution, depth, entry->fuel, &result_count);
    instance->private_busy = false;
    if (status == BVM_OK) {
        instance->private_result_count = result_count;
    }
    return status;
}

static enum bvm_status invoke_entry(struct bvm_package_instance *instance,
                                     const struct bvm_package_entry *entry,
                                     enum bvm_call_context context, const uint32_t *args, size_t argc,
                                     bool staged)
{
    if (!context_matches(entry->profile, context)) {
        return BVM_ERR_CONTEXT;
    }
    if (argc != entry->signature.argc || (argc != 0u && args == NULL)) {
        return BVM_ERR_ARGUMENT;
    }
    for (size_t i = 0; i < argc; ++i) {
        if (!bvm_cell_valid(entry->signature.types[i], args[i])) {
            return BVM_ERR_ARGUMENT;
        }
    }
    if (argc != 0u && !staged) {
        (void)memcpy(instance->private_view->private_stack, args, argc * sizeof(*args));
    }
    return run_entry(instance, entry, argc);
}

bool bvm_package_find_entry(const struct bvm_verified_package *view, uint32_t id,
                            struct bvm_package_entry *out)
{
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    for (size_t i = 0; i < view->private_entry_count; ++i) {
        const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
        if (entry.id == id) {
            *out = entry;
            return true;
        }
        if (entry.id > id) {
            break;
        }
    }
    return false;
}

enum bvm_status bvm_exec_entry(struct bvm_package_instance *instance,
                               const uint32_t *id, enum bvm_call_context context,
                               const uint32_t *args, size_t argc)
{
    if (!valid_instance(instance)) {
        return BVM_ERR_ARGUMENT;
    }
    if (instance->private_busy) {
        return BVM_ERR_BUSY;
    }
    if (bvm_package_is_typed(instance->private_view)) {
        return BVM_ERR_ARGUMENT;
    }
    instance->private_result_count = 0u;
    struct bvm_package_entry entry;
    return bvm_package_find_entry(instance->private_view, id == NULL ? 0u : *id, &entry)
           ? invoke_entry(instance, &entry, context, args, argc, false) : BVM_ERR_NO_ENTRY;
}

enum bvm_status bvm_exec_machine(struct bvm_package_instance *instance,
                                 enum bvm_call_context context)
{
    if (!valid_instance(instance)) {
        return BVM_ERR_ARGUMENT;
    }
    if (instance->private_busy) {
        return BVM_ERR_BUSY;
    }
    const struct bvm_verified_package *view = instance->private_view;
    if (view->private_entry_count != 1u || bvm_package_is_typed(view)) {
        return BVM_ERR_ARGUMENT;
    }
    /* Admission validated framing and this sole record's code slice. */
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
    if (entry.profile != BVM_PROFILE_THREAD || entry.signature.argc != 1u ||
        entry.signature.resultc != 1u || entry.signature.types[0] != BVM_LITERAL_U32 ||
        entry.signature.types[1] != BVM_LITERAL_U32) {
        return BVM_ERR_ARGUMENT;
    }
    return invoke_entry(instance, &entry, context, view->private_stack, 1u, true);
}

enum bvm_status bvm_exec_typed_machine(struct bvm_package_instance *instance,
                                       const uint32_t *args, uint32_t *result)
{
    const struct bvm_verified_package *view = instance->private_view;
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
    if (entry.signature.argc != 0u) {
        (void)memcpy(view->private_data, args, (size_t)entry.signature.argc * sizeof(*args));
    }
    const enum bvm_status status = run_entry(instance, &entry, 0u);
    if (status == BVM_OK && result != NULL) {
        *result = view->private_stack[0];
    }
    instance->private_result_count = 0u;
    return status;
}

struct bvm_package_results bvm_package_results(const struct bvm_package_instance *instance)
{
    if (!valid_instance(instance) || instance->private_busy || instance->private_result_count == 0u) {
        return (struct bvm_package_results){0};
    }
    return (struct bvm_package_results){instance->private_view->private_stack,
                                        instance->private_result_count};
}
