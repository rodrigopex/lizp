#include "bvm_package_internal.h"
#include "bvm_lifetimes_internal.h"
#include "bvm_text_internal.h"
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

enum { OBJECT_RECORD_SIZE = 10, LOCATION_PREFIX = 7, PATH_STEP_SIZE = 8,
       OWNED_ORIGIN_SIZE = 3, INDEXED_PATH_SIZE = 3 };

static size_t place_prefix(bool lifetime, bool indexed)
{
    return LOCATION_PREFIX + (lifetime ? OWNED_ORIGIN_SIZE : 0u) +
           (indexed ? INDEXED_PATH_SIZE : 0u);
}

static bool path_before(const uint8_t *a, const uint8_t *b, bool lifetime, bool indexed,
                        uint16_t selection_a, uint16_t selection_b)
{
    const size_t prefix = place_prefix(lifetime, indexed);
    if (lifetime && a[7] != b[7]) {
        return a[7] < b[7];
    }
    const uint32_t root_a = bvm_read_u32(a);
    const uint32_t root_b = bvm_read_u32(b);
    if (root_a != root_b) {
        return root_a < root_b;
    }
    if (lifetime && bvm_read_u16(a + 8) != bvm_read_u16(b + 8)) {
        return bvm_read_u16(a + 8) < bvm_read_u16(b + 8);
    }
    if (selection_a != selection_b) {
        return selection_a < selection_b;
    }
    for (size_t i = 0; i < a[6] && i < b[6]; ++i) {
        const uint32_t x = bvm_read_u32(a + prefix + PATH_STEP_SIZE * i);
        const uint32_t y = bvm_read_u32(b + prefix + PATH_STEP_SIZE * i);
        if (x != y) {
            return x < y;
        }
    }
    return a[6] < b[6];
}

static bool ascii_part(const uint8_t *p, size_t length)
{
    for (size_t i = 0; i < length; ++i) {
        if (p[i] == 0u || p[i] > 127u) {
            return false;
        }
    }
    return true;
}

static bool frame_format(const uint8_t *p, size_t left)
{
    if (left == 0u || p[0] >= left) {
        return false;
    }
    const size_t argc = *p++;
    for (size_t i = 0; i < argc; ++i) {
        if (p[i] != BVM_LITERAL_U32 && p[i] != BVM_LITERAL_I32) {
            return false;
        }
    }
    p += argc;
    left -= argc + 1u;
    for (size_t i = 0; i <= argc; ++i) {
        if (left < 2u) {
            return false;
        }
        const size_t len = bvm_read_u16(p);
        p += 2u;
        left -= 2u;
        if (len > left || !ascii_part(p, len)) {
            return false;
        }
        p += len;
        left -= len;
    }
    return left == 0u;
}

static bool frame_text(const uint8_t *p, size_t left)
{
    if (left < 4u || left - 4u > UINT16_MAX || bvm_read_u32(p) != left - 4u) {
        return false;
    }
    left -= 4u;
    p += 4u;
    if (left == 0u) {
        return true;
    }
    if (left < BVM_TEXT_HEADER || p[0] != 1u) {
        return false;
    }
    const size_t buffers = bvm_read_u16(p + 1), sites = bvm_read_u16(p + 3);
    left -= BVM_TEXT_HEADER;
    if (buffers > left / BVM_TEXT_BUFFER) {
        return false;
    }
    left -= buffers * BVM_TEXT_BUFFER;
    if ((buffers == 0u && sites == 0u) || sites > left / BVM_TEXT_SITE) {
        return false;
    }
    left -= sites * BVM_TEXT_SITE;
    const uint8_t *row = bvm_text_sites(p);
    const uint8_t *data = row + sites * BVM_TEXT_SITE;
    for (size_t i = 0; i < buffers; ++i) {
        if (bvm_read_u16(bvm_text_buffer(p, i) + 2u) == 0u) {
            return false;
        }
    }
    size_t used = 0u;
    for (size_t i = 0; i < sites; ++i, row += BVM_TEXT_SITE) {
        const size_t ref = bvm_read_u16(row + 3), length = bvm_read_u16(row + 7);
        if ((i != 0u && bvm_read_u16(row) <= bvm_read_u16(row - BVM_TEXT_SITE)) ||
            bvm_read_u16(row + 5) != used || length > left - used) {
            return false;
        }
        switch (row[2]) {
        case BVM_TEXT_FORMAT:
            if (ref >= buffers || !frame_format(data + used, length)) {
                return false;
            }
            break;
        case BVM_TEXT_VIEW:
            if (ref >= buffers || length != 0u) {
                return false;
            }
            break;
        case BVM_TEXT_LITERAL:
            if (ref != 0u || length == 0u || data[used + length - 1u] != 0u ||
                !ascii_part(data + used, length - 1u)) {
                return false;
            }
            break;
        default:
            return false;
        }
        used += length;
    }
    return used == left;
}

static bool frame_lifetime(const uint8_t *p, size_t left, bool indexed)
{
    if (left < BVM_LIFETIME_HEADER) {
        return false;
    }
    const uint16_t counts[] = {bvm_read_u16(p), bvm_read_u16(p + 2),
                               bvm_read_u16(p + 4), bvm_read_u16(p + 6)};
    const size_t widths[] = {BVM_ENTER_RECORD, BVM_DEFAULT_RECORD, BVM_OBJECT_CALL_RECORD,
                             BVM_OBJECT_OPERAND};
    const size_t size = left;
    left -= BVM_LIFETIME_HEADER;
    for (size_t i = 0; i < sizeof(counts) / sizeof(counts[0]); ++i) {
        if (counts[i] > left / widths[i]) {
            return false;
        }
        left -= (size_t)counts[i] * widths[i];
    }
    if (indexed ? !frame_text(p + (size - left), left) : left != 0u) {
        return false;
    }
    const uint8_t *row = bvm_call_records(p);
    size_t used = 0u;
    for (size_t i = 0; i < counts[2]; ++i, row += BVM_OBJECT_CALL_RECORD) {
        if ((i != 0u && bvm_read_u16(row) <= bvm_read_u16(row - BVM_OBJECT_CALL_RECORD)) ||
            bvm_read_u16(row + 2) != used || row[4] == 0u || row[4] > counts[3] - used) {
            return false;
        }
        used += row[4];
    }
    row = bvm_default_records(p);
    for (size_t i = 1; i < counts[1]; ++i) {
        if (bvm_read_u16(row + i * BVM_DEFAULT_RECORD) <=
            bvm_read_u16(row + (i - 1u) * BVM_DEFAULT_RECORD)) {
            return false;
        }
    }
    return used == counts[3];
}

static bool frame_locations(struct bvm_verified_package *view, const uint8_t *p, size_t left,
                             uint8_t scalar_count, bool lifetime, bool indexed)
{
    if (left < 3u || (!lifetime && p[0] == 0u) || p[0] > UINT8_MAX - scalar_count ||
        p[0] > (left - 3u) / OBJECT_RECORD_SIZE) {
        return false;
    }
    const size_t count = *p++;
    --left;
    for (size_t i = 0; i < count; ++i, p += OBJECT_RECORD_SIZE, left -= OBJECT_RECORD_SIZE) {
        if ((i != 0u && p[0] <= (p - OBJECT_RECORD_SIZE)[0]) ||
            (p[1] != BVM_LOCATION_READ && p[1] != BVM_LOCATION_RW) ||
            bvm_read_u32(p + 2) == 0u || bvm_read_u32(p + 6) == 0u) {
            return false;
        }
    }
    view->private_location_count = bvm_read_u16(p);
    if (view->private_location_count > UINT16_MAX - view->private_slot_count) {
        return false;
    }
    left -= 2u;
    p += 2u;
    const uint8_t *selections = NULL;
    size_t lifetime_size = 0u;
    const size_t place_count = view->private_location_count;
    if (indexed) {
        if (left < 4u) {
            return false;
        }
        const uint32_t place_bytes = bvm_read_u32(p);
        p += 4u;
        left -= 4u;
        if (place_bytes > left || place_count > (left - (size_t)place_bytes) / 2u) {
            return false;
        }
        selections = p + (size_t)place_bytes;
        lifetime_size = left - (size_t)place_bytes - 2u * place_count;
        left = (size_t)place_bytes;
    }
    const uint8_t *previous = NULL;
    uint16_t previous_selection = 0u;
    const size_t prefix = place_prefix(lifetime, indexed);
    for (size_t i = 0; i < place_count; ++i) {
        const uint16_t selection = indexed ? bvm_read_u16(selections + 2u * i) : 0u;
        if (left < prefix || bvm_read_u32(p) == 0u || p[4] > BVM_LOCATION_U16 ||
            (!lifetime && p[4] == BVM_LOCATION_OBJECT) ||
            p[5] > BVM_LOCATION_RW ||
            (p[6] == 0u && p[4] != BVM_LOCATION_OBJECT) || p[6] > BVM_LOCATION_MAX_DEPTH ||
            p[6] > (left - prefix) / PATH_STEP_SIZE ||
            (lifetime && (p[7] > 2u || (p[7] == 0u && bvm_read_u16(p + 8) != 0u))) ||
            (previous != NULL && !path_before(previous, p, lifetime, indexed, previous_selection, selection))) {
            return false;
        }
        const uint8_t array_step = indexed ? p[10] : 0u;
        const uint16_t extent = indexed ? bvm_read_u16(p + 11u) : 0u;
        if ((selection == 0u ? array_step != 0u || extent != 0u
                             : array_step == 0u || array_step > p[6] || extent == 0u) ||
            (p[5] == 0u && (selection == 0u || array_step != p[6]))) {
            return false;
        }
        for (size_t j = 0; j < p[6]; ++j) {
            const uint8_t *step = p + prefix + PATH_STEP_SIZE * j;
            if (bvm_read_u32(step) == 0u || (bvm_read_u32(step + 4u) == 0u) !=
                (j + 1u == p[6] && p[4] != BVM_LOCATION_OBJECT)) {
                return false;
            }
        }
        const size_t width = prefix + PATH_STEP_SIZE * p[6];
        previous = p;
        previous_selection = selection;
        p += width;
        left -= width;
    }
    if (!lifetime) {
        return left == 0u;
    }
    if (indexed) {
        if (left != 0u) {
            return false;
        }
        p += 2u * place_count;
        left = lifetime_size;
    }
    view->private_lifetime_wire = p;
    return frame_lifetime(p, left, indexed);
}

static enum bvm_package_admission frame_package(struct bvm_verified_package *view,
                                                 const uint8_t *bytes, size_t size,
                                                 size_t package_limit, const uint8_t **imports,
                                                 const uint8_t **locations, size_t *locations_size,
                                                 bool allow_v2, uint8_t typed_version)
{
    static const uint8_t magic[] = {0x42, 0x56, 0x4d, 0x50};
    if (size > package_limit) {
        return BVM_PACKAGE_CAPACITY;
    }
    if (size < BVM_PACKAGE_HEADER_SIZE || memcmp(bytes, magic, sizeof(magic)) != 0) {
        return BVM_PACKAGE_FORMAT;
    }
    if (bytes[5] != 0u || (typed_version != 0u ? bytes[4] != typed_version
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
    uint8_t first_argc = 0u;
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
        if (i == 0u) {
            first_argc = p[11];
        }
    }
    if (code_left != 0u) {
        return BVM_PACKAGE_FORMAT;
    }
    view->private_slots = bytes + pos;
    view->private_slot_count = slot_count;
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
    *locations = bytes + pos;
    *locations_size = metadata_end - pos;
    if (typed_version >= BVM_PACKAGE_LOCATIONS_VERSION
        ? !frame_locations(view, *locations, *locations_size, first_argc,
                            typed_version >= BVM_PACKAGE_LIFETIME_VERSION,
                            typed_version == BVM_PACKAGE_INDEXED_VERSION) : pos != metadata_end) {
        return BVM_PACKAGE_FORMAT;
    }
    view->private_bytes = bytes;
    view->private_code = bytes + metadata_end;
    view->private_entry_count = entry_count;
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
                              const struct bvm_msleep_config *msleep,
                              const uint8_t *locations, size_t locations_size)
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
    if (locations_size != 0u) {
        bvm_sha256_update(&hash, locations, locations_size);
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
                                                    uint16_t machine_fuel_ceiling,
                                                    const struct bvm_vm_verify_space *space)
{
    if (view->private_slot_count > storage->data_capacity ||
        (space->pooled && view->private_slot_count > space->cell_count)) {
        return BVM_PACKAGE_DATA_CAPACITY;
    }
    if (view->private_import_count > storage->binding_capacity) {
        return BVM_PACKAGE_BINDING_CAPACITY;
    }
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    bool fuel_fits = true;
    for (size_t i = 0; i < view->private_entry_count; ++i) {
        const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
        if (entry.stack > storage->stack_capacity ||
            (space->pooled && entry.stack > space->cell_count - view->private_slot_count)) {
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

const struct bvm_location_type *bvm_location_find_type(const struct bvm_location_config *config,
                                                       uint32_t id)
{
    size_t lo = 0u, hi = config->type_count;
    while (lo < hi) {
        const size_t mid = lo + (hi - lo) / 2u;
        if (config->types[mid].id < id) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    return lo < config->type_count && config->types[lo].id == id ? &config->types[lo] : NULL;
}

static const struct bvm_location_member *find_member(const struct bvm_location_type *type,
                                                      uint32_t id)
{
    size_t lo = 0u, hi = type->member_count;
    while (lo < hi) {
        const size_t mid = lo + (hi - lo) / 2u;
        if (type->members[mid].id < id) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    return lo < type->member_count && type->members[lo].id == id ? &type->members[lo] : NULL;
}

static bool resolve_location(const struct bvm_location_config *config, const uint8_t *p,
                             struct bvm_location_plan *out)
{
    const uint32_t id = bvm_read_u32(p);
    size_t root = 0u;
    uint32_t type_id = id;
    uint8_t rights = BVM_LOCATION_RW;
    const bool lifetime = config->lifetimes != NULL;
    const bool indexed = config->indexed != NULL;
    if (!lifetime || p[7] == 0u) {
        while (root < config->object_count && config->objects[root].authority_id != id) {
            ++root;
        }
        if (root == config->object_count) {
            return false;
        }
        type_id = config->objects[root].type_id;
        rights = config->objects[root].rights;
    } else {
        const struct bvm_lifetime_config *life = config->lifetimes;
        const uint16_t index = bvm_read_u16(p + 8);
        for (; root < life->register_count; ++root) {
            const struct bvm_owned_register *reg = &life->registers[root];
            if (reg->type_id == id && reg->index == index && reg->persistent == (p[7] == 2u)) {
                break;
            }
        }
        if (root == life->register_count) {
            return false;
        }
        root += config->object_count;
    }
    struct bvm_location_plan place = {
        .private_depth = p[6], .private_object = (uint16_t)root, .private_rights = p[5],
    };
    const size_t array_step = indexed ? p[10] : 0u;
    const size_t prefix = place_prefix(lifetime, indexed);
    for (size_t i = 0; i < p[6]; ++i) {
        const uint8_t *step = p + prefix + PATH_STEP_SIZE * i;
        const struct bvm_location_type *type = bvm_location_find_type(config, type_id);
        const struct bvm_location_member *member = type == NULL ? NULL :
            find_member(type, bvm_read_u32(step));
        const uint8_t repr = i + 1u == p[6] ? p[4] : BVM_LOCATION_OBJECT;
        if (member == NULL || member->representation != repr ||
            member->child_type_id != bvm_read_u32(step + 4u) ||
            member->extent != (i + 1u == array_step ? bvm_read_u16(p + 11u) : 0u)) {
            return false;
        }
        place.private_path[i] = member;
        rights &= member->rights;
        type_id = member->child_type_id;
    }
    if (rights == 0u || (p[5] & rights) != p[5]) {
        return false;
    }
    *out = place;
    return true;
}

static enum bvm_package_admission bind_locations(struct bvm_verified_package *view,
                                                  const uint8_t *p,
                                                  const struct bvm_location_config *config,
                                                  unsigned int bank)
{
    if (*p++ != config->object_count) {
        return BVM_PACKAGE_INTERFACE;
    }
    for (size_t i = 0; i < config->object_count; ++i, p += OBJECT_RECORD_SIZE) {
        const struct bvm_object_parameter o = config->objects[i];
        if (p[0] != o.position || p[1] != o.rights ||
            bvm_read_u32(p + 2) != o.authority_id || bvm_read_u32(p + 6) != o.type_id) {
            return BVM_PACKAGE_INTERFACE;
        }
    }
    if (view->private_location_count > config->capacity) {
        return BVM_PACKAGE_LOCATION_CAPACITY;
    }
    p += config->indexed == NULL ? 2u : 6u;
    struct bvm_location_plan *plans = config->banks[bank];
    for (size_t i = 0; i < view->private_location_count; ++i) {
        if (config->indexed != NULL &&
            bvm_place_selection(config, view->private_lifetime_wire,
                                view->private_location_count, i) > config->indexed->capacity) {
            return BVM_PACKAGE_LOCATION_CAPACITY;
        }
        if (!resolve_location(config, p, &plans[i])) {
            return BVM_PACKAGE_CAPABILITY;
        }
        p += place_prefix(config->lifetimes != NULL, config->indexed != NULL) +
             PATH_STEP_SIZE * p[6];
    }
    view->private_locations = plans;
    if (config->lifetimes != NULL) {
        view->private_lifetime_config = config;
    }
    return BVM_PACKAGE_ACCEPT;
}

static bool valid_lifetime_plans(const struct bvm_verified_package *view)
{
    const uint8_t *wire = view->private_lifetime_wire;
    const struct bvm_location_config *config = view->private_lifetime_config;
    const struct bvm_location_plan *places = view->private_locations;
    const size_t count = view->private_location_count;
    const uint8_t *text = bvm_text_wire(config, wire);
    for (size_t i = 0; i < bvm_read_u16(wire); ++i) {
        const uint8_t *row = bvm_enter_record(wire, i);
        const size_t dest = bvm_read_u16(row), src = bvm_read_u16(row + 2);
        if (dest == UINT16_MAX && text != NULL && src < bvm_read_u16(text + 1)) {
            continue;
        }
        if (dest >= count) {
            return false;
        }
        const struct bvm_location_plan *place = &places[dest];
        if (bvm_place_selection(config, wire, count, dest) != 0u) {
            if (place->private_path[place->private_depth - 1u]->extent == 0u || src != UINT16_MAX) {
                return false;
            }
            continue;
        }
        if (place->private_depth != 0u ||
            (places[dest].private_rights & BVM_LOCATION_WRITE) == 0u) {
            return false;
        }
        const struct bvm_owned_register *reg = bvm_place_register(config, &places[dest]);
        if (reg == NULL || reg->persistent) {
            return false;
        }
        if (src != UINT16_MAX && (src >= count || reg->copy == NULL ||
            (places[src].private_rights & BVM_LOCATION_READ) == 0u ||
            bvm_place_repr(&places[src]) != BVM_LOCATION_OBJECT ||
            bvm_object_place_type(config, &places[src]) != reg->type_id)) {
            return false;
        }
    }
    const uint8_t *row = bvm_default_records(wire);
    for (size_t i = 0; i < bvm_read_u16(wire + 2); ++i, row += BVM_DEFAULT_RECORD) {
        const size_t dest = bvm_read_u16(row);
        if (dest >= count) {
            return false;
        }
        const struct bvm_owned_register *reg = bvm_place_register(config, &places[dest]);
        const uint8_t repr = bvm_place_repr(&places[dest]);
        if (reg == NULL || !reg->persistent || repr == BVM_LOCATION_OBJECT ||
            bvm_place_selection(config, wire, count, dest) != 0u ||
            (places[dest].private_rights & BVM_LOCATION_WRITE) == 0u ||
            !bvm_place_value_fits(repr, bvm_read_u32(row + 2))) {
            return false;
        }
    }
    return true;
}

static enum bvm_package_admission check_text(const struct bvm_location_config *config,
                                             const uint8_t *wire)
{
    if (config->indexed == NULL || bvm_read_u32(bvm_lifetime_end(wire)) == 0u) {
        return BVM_PACKAGE_ACCEPT;
    }
    if (config->text == NULL) {
        return BVM_PACKAGE_CAPABILITY;
    }
    const uint8_t *text = bvm_text_wire(config, wire);
    const size_t capacity = config->text->capacity;
    for (size_t i = 0; i < bvm_read_u16(text + 1); ++i) {
        const uint8_t *buffer = bvm_text_buffer(text, i);
        const size_t offset = bvm_read_u16(buffer);
        if (offset > capacity || bvm_read_u16(buffer + 2) > capacity - offset) {
            return BVM_PACKAGE_LOCATION_CAPACITY;
        }
    }
    return BVM_PACKAGE_ACCEPT;
}

static enum bvm_package_admission verify_package(
    struct bvm_verified_package *out, const uint8_t *bytes, size_t size,
    const struct bvm_package_authority *authority,
    const struct bvm_package_storage *storage, struct bvm_vm_verify_space *space,
    uint16_t machine_fuel_ceiling, const struct bvm_signature *machine_signature,
    const struct bvm_msleep_config *msleep, uint8_t typed_version,
    const struct bvm_location_config *locations, unsigned int bank)
{
    if (out == NULL) {
        return BVM_PACKAGE_CONFIGURATION;
    }
    *out = (struct bvm_verified_package){0};
    const bool machine = machine_signature != NULL;
    space->scratch_needed = 0u;
    if (!valid_span(bytes, size, 1u) || !valid_span(space->scratch, space->scratch_size, 1u) ||
        !(space->pooled ? valid_span(space->cells, space->cell_count, sizeof(*space->cells)) &&
                          valid_span(storage->bindings, storage->binding_capacity,
                                     sizeof(*storage->bindings))
                        : valid_storage(storage)) || !valid_authority(authority, machine) ||
        !bvm_package_msleep_valid(authority, msleep) ||
        (msleep != NULL &&
         (machine_signature == NULL || machine_signature->argc != 1u ||
          machine_signature->resultc != 1u || machine_signature->types == NULL ||
          machine_signature->types[0] != BVM_LITERAL_U32 ||
          machine_signature->types[1] != BVM_LITERAL_U32)) ||
        (typed_version != 0u && (!machine || !bvm_package_typed_signature_valid(*machine_signature))) ||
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
    const uint8_t *location_wire = NULL;
    size_t location_wire_size = 0u;
    enum bvm_package_admission status = frame_package(&view, bytes, size,
                                                       authority->package_limit, &import,
                                                       &location_wire, &location_wire_size,
                                                       machine && msleep != NULL, typed_version);
    if (status != BVM_PACKAGE_ACCEPT) {
        return status;
    }
    if (!interface_matches(&view, authority, import, machine_signature, msleep,
                           location_wire, location_wire_size)) {
        return BVM_PACKAGE_INTERFACE;
    }
    if (typed_version != 0u && !valid_argument_slots(&view, *machine_signature)) {
        return BVM_PACKAGE_FORMAT;
    }
    /* The replaceable VM's registry is exactly its exposed subset. */
    if (!machine && !imports_granted(&view, authority, import)) {
        return BVM_PACKAGE_CAPABILITY;
    }
    status = check_capacities(&view, authority, storage, machine_fuel_ceiling, space);
    if (status != BVM_PACKAGE_ACCEPT) {
        return status;
    }
    if (space->pooled) {
        view.private_stack = space->cells;
        view.private_data = view.private_slot_count == 0u ? NULL :
                            space->cells + (space->cell_count - view.private_slot_count);
    }
    if (locations != NULL) {
        status = bind_locations(&view, location_wire, locations, bank);
        if (status != BVM_PACKAGE_ACCEPT) {
            return status;
        }
        if (view.private_lifetime_config != NULL) {
            status = check_text(locations, view.private_lifetime_wire);
            if (status != BVM_PACKAGE_ACCEPT) {
                return status;
            }
            if (!valid_lifetime_plans(&view)) {
                return BVM_PACKAGE_CAPABILITY;
            }
        }
    }
    size_t index = 0u;
    for (size_t i = 0; i < view.private_import_count; ++i, import = next_import(import)) {
        storage->bindings[i] = resolve(authority, &index, bvm_read_u32(import));
    }
    status = bvm_package_verify_code(&view, space, machine,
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
    struct bvm_vm_verify_space space = {.scratch = (unsigned char *)scratch, .scratch_size = scratch_size};
    return verify_package(out, bytes, size, authority, storage, &space, 0u, NULL, NULL, 0u, NULL, 0u);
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
    struct bvm_vm_verify_space space = {.scratch = (unsigned char *)scratch, .scratch_size = scratch_size};
    return verify_package(out, bytes, size, authority, storage, &space,
                          fuel_ceiling, &signature, msleep, 0u, NULL, 0u);
}

enum bvm_package_admission bvm_package_verify_vm(
    struct bvm_verified_package *out, const uint8_t *bytes, size_t size,
    const struct bvm_package_authority *authority, const struct bvm_package_storage *storage,
    uint16_t fuel_ceiling, struct bvm_signature signature, const struct bvm_msleep_config *msleep,
    uint8_t version, const struct bvm_location_config *locations, unsigned int bank,
    struct bvm_vm_verify_space *space)
{
    return verify_package(out, bytes, size, authority, storage, space, fuel_ceiling,
                          &signature, msleep, version, locations, bank);
}

void bvm_package_activate_verified(struct bvm_package_instance *instance,
                                   const struct bvm_verified_package *view)
{
    if (view->private_lifetime_config != NULL) {
        bvm_owned_activate(view);
    }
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
                                  const struct bvm_package_entry *entry, size_t depth,
                                  const struct bvm_object_loan *objects)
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
        .locations = view->private_locations,
        .location_count = view->private_location_count,
        .objects = objects,
        .lifetime_config = view->private_lifetime_config,
        .lifetime_wire = view->private_lifetime_wire,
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
    return run_entry(instance, entry, argc, NULL);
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
                                       const uint32_t *args, uint32_t *result,
                                       const struct bvm_object_loan *objects)
{
    const struct bvm_verified_package *view = instance->private_view;
    struct bvm_entry_cursor cursor = bvm_package_entries(view);
    const struct bvm_package_entry entry = bvm_package_next_entry(&cursor);
    if (entry.signature.argc != 0u) {
        (void)memcpy(view->private_data, args, (size_t)entry.signature.argc * sizeof(*args));
    }
    const enum bvm_status status = run_entry(instance, &entry, 0u, objects);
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
