#include "bvm_vm.h"
#include "bvm_package_internal.h"

#include <string.h>

struct span {
    const void *ptr;
    size_t size;
};

enum { WRITABLE_SPANS = 13 };

#if defined(BVM_FLAT_ADDRESS_SPACE) && BVM_FLAT_ADDRESS_SPACE
/* The port guarantees byte-linear uintptr_t values. Subtract the smaller
 * address instead of computing an end address that could wrap. */
static bool overlaps(struct span a, struct span b)
{
    if (a.size == 0u || b.size == 0u) {
        return false;
    }
    const uintptr_t x = (uintptr_t)a.ptr, y = (uintptr_t)b.ptr;
    return x <= y ? y - x < a.size : x - y < b.size;
}
#else
/* Equality is portable even for pointers into unrelated C objects. Scan for
 * either start within the other live span; no address ordering or cast to an
 * integer is needed. v4 also uses this check on the bounded object extents. */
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
#endif

static struct span selection_span(const struct bvm_location_config *locations)
{
    const struct bvm_index_config *indexed = locations == NULL ? NULL : locations->indexed;
    return indexed == NULL ? (struct span){0} :
           (struct span){indexed->indices, (size_t)indexed->capacity * sizeof(*indexed->indices)};
}

static struct span text_span(const struct bvm_location_config *locations)
{
    const struct bvm_text_config *text = locations == NULL ? NULL : locations->text;
    return text == NULL ? (struct span){0} : (struct span){text->bytes, text->capacity};
}

static void writable_spans(const struct bvm_vm *vm, const struct bvm_vm_config *config,
                           const struct bvm_vm_workspace *workspace,
                           struct span spans[WRITABLE_SPANS])
{
    spans[0] = (struct span){vm, sizeof(*vm)};
    if (config->arena == NULL) {
        spans[1] = (struct span){config->stack, config->stack_capacity * sizeof(*config->stack)};
        spans[2] = (struct span){config->data, config->data_capacity * sizeof(*config->data)};
    } else {
        spans[1] = (struct span){config->arena->bytes, config->arena->count * sizeof(uint32_t)};
        spans[2] = (struct span){0};
    }
    const size_t bindings_size = config->binding_capacity * sizeof(*config->bindings[0]);
    spans[3] = (struct span){config->bindings[0], bindings_size};
    spans[4] = (struct span){config->bindings[1], bindings_size};
    spans[5] = (struct span){config->scratch, config->scratch_size};
    const struct bvm_location_config *locations = config->locations;
    const size_t place_size = locations == NULL ? 0u : locations->capacity * sizeof(*locations->banks[0]);
    spans[6] = (struct span){locations == NULL ? NULL : locations->banks[0], place_size};
    spans[7] = (struct span){locations == NULL ? NULL : locations->banks[1], place_size};
    spans[8] = (struct span){workspace, workspace == NULL ? 0u : sizeof(*workspace)};
    spans[9] = (struct span){workspace == NULL ? NULL : workspace->bytes,
                             workspace == NULL ? 0u : workspace->size};
    spans[10] = (struct span){workspace == NULL ? NULL : workspace->lock,
                              workspace == NULL ? 0u : workspace->lock_size};
    spans[11] = selection_span(locations);
    spans[12] = text_span(locations);
}

static struct bvm_package_authority vm_authority(const struct bvm_vm_config *config)
{
    return (struct bvm_package_authority){
        .interface_id = config->interface_id, .natives = config->natives,
        .native_count = config->native_count, .package_limit = config->package_limit,
    };
}

static struct span scope_span(const struct bvm_lifetime_config *life)
{
    return (struct span){life->scopes, (size_t)life->scope_capacity * sizeof(*life->scopes)};
}

static struct span register_span(const struct bvm_location_config *config, size_t i)
{
    const struct bvm_owned_register *reg = &config->lifetimes->registers[i];
    return (struct span){reg->object, bvm_location_find_type(config, reg->type_id)->size};
}

static bool overlaps_lifetime_backing(struct span span, const struct bvm_location_config *config)
{
    if (config == NULL || config->lifetimes == NULL) {
        return false;
    }
    const struct bvm_lifetime_config *life = config->lifetimes;
    if (overlaps(span, scope_span(life))) {
        return true;
    }
    for (size_t i = 0; i < life->register_count; ++i) {
        if (overlaps(span, register_span(config, i))) {
            return true;
        }
    }
    return false;
}

static bool overlaps_authority(struct span span, const struct bvm_vm_config *config)
{
    const struct span native_table = {
        config->natives, (size_t)config->native_count * sizeof(*config->natives),
    };
    if (overlaps(span, (struct span){config, sizeof(*config)}) || overlaps(span, native_table)) {
        return true;
    }
    if (config->arena != NULL && overlaps(span, (struct span){config->arena, sizeof(*config->arena)})) {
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
    const struct bvm_location_config *l = config->locations;
    if (l != NULL) {
        if (overlaps(span, (struct span){l, sizeof(*l)}) ||
            overlaps(span, (struct span){l->types, (size_t)l->type_count * sizeof(*l->types)}) ||
            overlaps(span, (struct span){l->objects, (size_t)l->object_count * sizeof(*l->objects)})) {
            return true;
        }
        if (l->indexed != NULL && overlaps(span, (struct span){l->indexed, sizeof(*l->indexed)})) {
            return true;
        }
        const struct bvm_text_config *text = l->text;
        if (text != NULL && (overlaps(span, (struct span){text, sizeof(*text)}) ||
            overlaps(span, (struct span){text->natives, (size_t)text->native_count * sizeof(*text->natives)}))) {
            return true;
        }
        for (size_t i = 0; i < l->type_count; ++i) {
            const struct bvm_location_type *t = &l->types[i];
            if (overlaps(span, (struct span){t->members, (size_t)t->member_count * sizeof(*t->members)})) {
                return true;
            }
        }
        const struct bvm_lifetime_config *life = l->lifetimes;
        if (life != NULL) {
            if (overlaps(span, (struct span){life, sizeof(*life)}) ||
                overlaps(span, (struct span){life->registers,
                    (size_t)life->register_count * sizeof(*life->registers)}) ||
                overlaps(span, (struct span){life->natives,
                    (size_t)life->native_count * sizeof(*life->natives)})) {
                return true;
            }
            for (size_t i = 0; i < life->native_count; ++i) {
                const struct bvm_object_native *n = &life->natives[i];
                if (overlaps(span, (struct span){n->args, (size_t)n->count * sizeof(*n->args)})) {
                    return true;
                }
            }
        }
    }
    return false;
}

static bool valid_locations(const struct bvm_location_config *l, uint8_t scalar_count)
{
    if ((l->type_count == 0u ? l->text == NULL : l->types == NULL) ||
        (l->object_count != 0u && l->objects == NULL) ||
        (l->lifetimes == NULL && l->object_count == 0u) ||
        l->object_count > UINT8_MAX - scalar_count ||
        (l->type_count != 0u && SIZE_MAX / (size_t)l->type_count < sizeof(*l->types)) ||
        (l->object_count != 0u && SIZE_MAX / (size_t)l->object_count < sizeof(*l->objects)) ||
        l->capacity > UINT16_MAX || l->capacity > SIZE_MAX / sizeof(*l->banks[0])) {
        return false;
    }
    for (size_t i = 0; i < l->type_count; ++i) {
        const struct bvm_location_type *t = &l->types[i];
        if (t->id == 0u || (i != 0u && t->id <= l->types[i - 1u].id) || t->size == 0u ||
            t->member_count == 0u || t->members == NULL ||
            SIZE_MAX / (size_t)t->member_count < sizeof(*t->members)) {
            return false;
        }
    }
    for (size_t i = 0; i < l->type_count; ++i) {
        const struct bvm_location_type *t = &l->types[i];
        for (size_t j = 0; j < t->member_count; ++j) {
            const struct bvm_location_member *m = &t->members[j];
            const bool read = (m->rights & BVM_LOCATION_READ) != 0u;
            const bool write = (m->rights & BVM_LOCATION_WRITE) != 0u;
            if (m->id == 0u || (j != 0u && m->id <= t->members[j - 1u].id) ||
                m->rights == 0u || m->rights > BVM_LOCATION_RW ||
                (l->indexed == NULL && (!read || m->extent != 0u)) ||
                read != (m->read != NULL) || write != (m->write != NULL) ||
                m->representation > BVM_LOCATION_U16) {
                return false;
            }
            const struct bvm_location_type *child = m->representation == BVM_LOCATION_OBJECT ?
                bvm_location_find_type(l, m->child_type_id) : NULL;
            if (m->representation == BVM_LOCATION_OBJECT ? child == NULL : m->child_type_id != 0u) {
                return false;
            }
            if (m->extent != 0u) {
                const size_t sizes[] = {0u, sizeof(bool), sizeof(int32_t), sizeof(uint32_t), sizeof(uint16_t)};
                const size_t size = child == NULL ? sizes[m->representation] : child->size;
                if (m->stride != size || m->extent > t->size / size) {
                    return false;
                }
            } else if (m->stride != 0u) {
                return false;
            }
        }
    }
    for (size_t i = 0; i < l->object_count; ++i) {
        const struct bvm_object_parameter o = l->objects[i];
        if (o.position >= (size_t)scalar_count + l->object_count ||
            (i != 0u && o.position <= l->objects[i - 1u].position) ||
            (o.rights != BVM_LOCATION_READ && o.rights != BVM_LOCATION_RW) ||
            o.authority_id == 0u || bvm_location_find_type(l, o.type_id) == NULL) {
            return false;
        }
        for (size_t j = 0; j < i; ++j) {
            if (o.authority_id == l->objects[j].authority_id) {
                return false;
            }
        }
    }
    return true;
}

static bool count_fits(size_t count, size_t width, const void *p)
{
    return count == 0u || (p != NULL && count <= SIZE_MAX / width);
}

static bool valid_lifetimes(const struct bvm_vm_config *config)
{
    const struct bvm_location_config *l = config->locations;
    const struct bvm_lifetime_config *life = l->lifetimes;
    if (life->register_count > UINT16_MAX - l->object_count ||
        !count_fits(life->register_count, sizeof(*life->registers), life->registers) ||
        !count_fits(life->native_count, sizeof(*life->natives), life->natives) ||
        !count_fits(life->scope_capacity, sizeof(*life->scopes), life->scopes)) {
        return false;
    }
    for (size_t i = 0; i < life->register_count; ++i) {
        const struct bvm_owned_register *reg = &life->registers[i];
        if (reg->object == NULL || reg->zero == NULL ||
            bvm_location_find_type(l, reg->type_id) == NULL) {
            return false;
        }
        for (size_t j = 0; j < i; ++j) {
            const struct bvm_owned_register *prior = &life->registers[j];
            if ((reg->type_id == prior->type_id && reg->index == prior->index &&
                 reg->persistent == prior->persistent) ||
                overlaps(register_span(l, i), register_span(l, j))) {
                return false;
            }
        }
    }
    size_t next = 0u;
    for (size_t i = 0; i < life->native_count; ++i) {
        const struct bvm_object_native *n = &life->natives[i];
        if (n->count == 0u || !count_fits(n->count, sizeof(*n->args), n->args) ||
            (i != 0u && n->native_id <= life->natives[i - 1u].native_id)) {
            return false;
        }
        while (next < config->native_count && config->natives[next].id < n->native_id) {
            ++next;
        }
        if (next == config->native_count || config->natives[next].id != n->native_id ||
            n->count > UINT8_MAX - config->natives[next].signature.argc) {
            return false;
        }
        for (size_t j = 0; j < n->count; ++j) {
            if ((n->args[j].rights != BVM_LOCATION_READ && n->args[j].rights != BVM_LOCATION_RW) ||
                n->args[j].position >= (size_t)n->count + config->natives[next].signature.argc ||
                (j != 0u && n->args[j].position <= n->args[j - 1u].position) ||
                bvm_location_find_type(l, n->args[j].type_id) == NULL) {
                return false;
            }
        }
    }
    return true;
}

static bool valid_text_config(const struct bvm_vm_config *config)
{
    const struct bvm_location_config *l = config->locations;
    const struct bvm_text_config *text = l->text;
    if (text == NULL) {
        return true;
    }
    if (l->indexed == NULL || l->lifetimes == NULL ||
        text->scope_capacity > l->lifetimes->scope_capacity ||
        !count_fits(text->capacity, sizeof(*text->bytes), text->bytes) ||
        !count_fits(text->native_count, sizeof(*text->natives), text->natives)) {
        return false;
    }
    size_t next = 0u, object = 0u;
    for (size_t i = 0; i < text->native_count; ++i) {
        const uint32_t id = text->natives[i];
        if (i != 0u && id <= text->natives[i - 1u]) {
            return false;
        }
        while (next < config->native_count && config->natives[next].id < id) {
            ++next;
        }
        while (object < l->lifetimes->native_count && l->lifetimes->natives[object].native_id < id) {
            ++object;
        }
        if (next == config->native_count || config->natives[next].id != id ||
            config->natives[next].signature.argc != 0u ||
            config->natives[next].signature.resultc > 1u ||
            (object < l->lifetimes->native_count && l->lifetimes->natives[object].native_id == id)) {
            return false;
        }
    }
    return true;
}

static bool valid_config(const struct bvm_vm *vm, const struct bvm_vm_config *config,
                         bool typed, uint8_t profile, const struct bvm_vm_workspace *workspace)
{
    if (config == NULL || config->interface_id == 0u || config->fuel_ceiling == 0u ||
        config->package_limit < BVM_PACKAGE_HEADER_SIZE ||
        (config->arena == NULL && (config->stack_capacity > SIZE_MAX / sizeof(*config->stack) ||
                                  config->data_capacity > SIZE_MAX / sizeof(*config->data))) ||
        config->binding_capacity > SIZE_MAX / sizeof(*config->bindings[0]) ||
        (config->native_count != 0u && config->natives == NULL)) {
        return false;
    }
    if (config->native_count != 0u &&
        SIZE_MAX / (size_t)config->native_count < sizeof(*config->natives)) {
        return false;
    }
    const struct bvm_vm_arena *arena = config->arena;
    if ((arena == NULL) != (workspace == NULL) ||
        (arena != NULL &&
         (config->stack != NULL || config->data != NULL || config->scratch != NULL ||
          config->scratch_size != 0u || config->msleep != NULL ||
          arena->cells != (void *)arena->bytes ||
          !count_fits(arena->count, sizeof(*arena->cells), arena->cells) ||
          (typed && config->signature.argc > arena->count)))) {
        return false;
    }
    if (workspace != NULL && (workspace->lock_size == 0u || workspace->try_acquire == NULL ||
                              workspace->release == NULL)) {
        return false;
    }
    const struct bvm_signature sig = config->signature;
    if (typed ? (config->msleep != NULL || sig.argc > config->data_capacity ||
                 !bvm_package_typed_signature_valid(sig))
              : (sig.argc != 1u || sig.resultc != 1u || sig.types == NULL ||
                 sig.types[0] != BVM_LITERAL_U32 || sig.types[1] != BVM_LITERAL_U32)) {
        return false;
    }
    const struct bvm_location_config *l = config->locations;
    if ((profile != 0u) != (l != NULL) ||
        (l != NULL && (!typed || !valid_locations(l, sig.argc) ||
         (profile >= BVM_PACKAGE_LIFETIME_VERSION) != (l->lifetimes != NULL) ||
         (profile == BVM_PACKAGE_INDEXED_VERSION) != (l->indexed != NULL) ||
         (l->indexed != NULL &&
          !count_fits(l->indexed->capacity, sizeof(*l->indexed->indices), l->indexed->indices)) ||
         (l->lifetimes != NULL && !valid_lifetimes(config)) || !valid_text_config(config)))) {
        return false;
    }
    const struct bvm_package_authority authority = vm_authority(config);
    struct span spans[WRITABLE_SPANS];
    writable_spans(vm, config, workspace, spans);
    for (size_t i = 0; i < WRITABLE_SPANS; ++i) {
        if ((spans[i].size != 0u && spans[i].ptr == NULL) ||
            overlaps_authority(spans[i], config) || overlaps_lifetime_backing(spans[i], l) ||
            (vm->private_provision != NULL &&
             overlaps(spans[i], (struct span){vm->private_provision, sizeof(*vm->private_provision)}))) {
            return false;
        }
        for (size_t j = 0; j < i; ++j) {
            if (overlaps(spans[i], spans[j])) {
                return false;
            }
        }
    }
    if (l != NULL && l->lifetimes != NULL) {
        const struct span scopes = scope_span(l->lifetimes);
        if (overlaps_authority(scopes, config)) {
            return false;
        }
        for (size_t i = 0; i < l->lifetimes->register_count; ++i) {
            const struct span reg = register_span(l, i);
            if (overlaps(reg, scopes) || overlaps_authority(reg, config)) {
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

/* Admission and object invocation borrow external storage. Neither may
 * alias the machine, its authorities, or an image it still retains. */
static bool overlaps_machine(struct span bytes, const struct bvm_vm *vm,
                             const struct bvm_vm_config *config,
                             const struct bvm_vm_workspace *workspace, bool active)
{
    struct span spans[WRITABLE_SPANS];
    writable_spans(vm, config, workspace, spans);
    for (size_t i = 0; i < WRITABLE_SPANS; ++i) {
        if (overlaps(bytes, spans[i])) {
            return true;
        }
    }
    const struct bvm_vm_provision *provision = vm->private_provision;
    if (provision != NULL &&
        (overlaps(bytes, (struct span){provision, sizeof(*provision)}) ||
         (provision->initial != NULL &&
          overlaps(bytes, (struct span){provision->initial, sizeof(*provision->initial)})))) {
        return true;
    }
    return (active &&
            (overlaps(bytes, (struct span){vm->private_image.bytes, vm->private_image.size}) ||
             overlaps(bytes, (struct span){vm->private_preload.bytes, vm->private_preload.size}))) ||
           overlaps_authority(bytes, config) || overlaps_lifetime_backing(bytes, config->locations);
}

static struct bvm_vm_load_result check_image(const struct bvm_vm *vm,
                                              const struct bvm_vm_config *config,
                                              const struct bvm_vm_workspace *workspace,
                                              struct bvm_behavior_image image,
                                              bool replacement)
{
    if (image.size != 0u && image.bytes == NULL) {
        return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
    }
    const struct span bytes = {image.bytes, image.size};
    /* Even a capacity-rejected preload initializes an empty VM. Establish
     * disjointness from that write before returning an admission failure. */
    if (image.size > config->package_limit) {
        if (overlaps(bytes, (struct span){vm, sizeof(*vm)})) {
            return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
        }
        return (struct bvm_vm_load_result){BVM_ERR_ADMISSION, BVM_PACKAGE_CAPACITY};
    }
    if (overlaps_machine(bytes, vm, config, workspace, replacement)) {
        return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
    }
    return (struct bvm_vm_load_result){BVM_OK, BVM_PACKAGE_ACCEPT};
}

bool bvm_vm_workspace_try_acquire(const struct bvm_vm_workspace *workspace)
{
    return workspace->try_acquire(workspace->lock);
}

void bvm_vm_workspace_release(const struct bvm_vm_workspace *workspace)
{
    workspace->release(workspace->lock);
}

static uint8_t machine_version(const struct bvm_vm_config *config, bool typed)
{
    const struct bvm_location_config *l = config == NULL ? NULL : config->locations;
    return l == NULL ? (typed ? BVM_PACKAGE_TYPED_VERSION : 0u) :
           l->indexed != NULL ? BVM_PACKAGE_INDEXED_VERSION :
           l->lifetimes == NULL ? BVM_PACKAGE_LOCATIONS_VERSION : BVM_PACKAGE_LIFETIME_VERSION;
}

/* Select a single span. During safe replacement only scalar data and any
 * staged legacy I/O are live in the arena. Typed objects and plan banks are
 * separate C objects; scratch cannot borrow their representation. */
static struct bvm_vm_verify_space verify_space(const struct bvm_vm *vm, bool shared_only)
{
    const struct bvm_vm_config *config = vm->private_config;
    const struct bvm_vm_arena *arena = config->arena;
    if (arena == NULL) {
        return (struct bvm_vm_verify_space){
            .scratch = (unsigned char *)config->scratch, .scratch_size = config->scratch_size,
        };
    }
    const struct bvm_vm_workspace *workspace = vm->private_workspace;
    struct bvm_vm_verify_space space = {
        .scratch = workspace->bytes, .scratch_size = workspace->size,
        .cells = arena->cells, .cell_count = arena->count, .pooled = true,
    };
    const struct bvm_verified_package *active = vm->private_instance.private_view;
    const size_t keep = (vm->private_input_pending || vm->private_instance.private_result_count != 0u);
    const size_t data = active == NULL ? 0u : active->private_slot_count;
    const size_t idle_bytes = (arena->count - data - keep) * sizeof(uint32_t);
    if (!shared_only && idle_bytes > space.scratch_size) {
        space.scratch = arena->bytes + keep * sizeof(uint32_t);
        space.scratch_size = idle_bytes;
    }
    return space;
}

static struct bvm_vm_load_result admit(struct bvm_vm *vm, struct bvm_behavior_image image,
                                       struct bvm_vm_verify_space *space)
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
    const enum bvm_package_admission admission = bvm_package_verify_vm(
        view, image.bytes, image.size, &authority, &storage, config->fuel_ceiling, config->signature,
        config->msleep, machine_version(config, vm->private_typed), config->locations, bank, space);
    if (admission != BVM_PACKAGE_ACCEPT) {
        return (struct bvm_vm_load_result){BVM_ERR_ADMISSION, admission};
    }

    /* No operation from this point can reject the candidate. Keep native
     * register witnesses from reentering this machine during activation. */
    vm->private_instance.private_busy = true;
    bvm_package_activate_verified(&vm->private_instance, view);
    vm->private_views[vm->private_bank] = (struct bvm_verified_package){0};
    vm->private_bank = bank;
    vm->private_image = image;
    vm->private_input_pending = false;
    return (struct bvm_vm_load_result){BVM_OK, BVM_PACKAGE_ACCEPT};
}

static struct bvm_vm_load_result init(struct bvm_vm *vm, const struct bvm_vm_config *config,
                                      const struct bvm_behavior_image *initial, bool typed,
                                      uint8_t profile, const struct bvm_vm_workspace *workspace)
{
    if (vm != NULL && vm->private_self == vm && vm->private_instance.private_busy) {
        return (struct bvm_vm_load_result){BVM_ERR_BUSY, BVM_PACKAGE_ACCEPT};
    }
    if (vm == NULL || vm->private_self != NULL ||
        (vm->private_provision != NULL &&
         (vm->private_provision->object != vm || vm->private_provision->config != config ||
          vm->private_provision->initial != initial || vm->private_typed != typed)) ||
        !valid_config(vm, config, typed, profile, workspace) ||
        (config->sealed && initial == NULL)) {
        return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
    }
    struct bvm_behavior_image image = {0};
    struct bvm_vm_load_result check = {BVM_OK, BVM_PACKAGE_ACCEPT};
    if (initial != NULL) {
        image = *initial;
        check = check_image(vm, config, workspace, image, false);
        if (check.status == BVM_ERR_ARGUMENT || (workspace != NULL && check.status != BVM_OK)) {
            return check;
        }
    }
    if (workspace != NULL) {
        if (workspace->size < config->arena->shared_minimum) {
            return (struct bvm_vm_load_result){BVM_ERR_ADMISSION, BVM_PACKAGE_VERIFY_SCRATCH};
        }
        if (!bvm_vm_workspace_try_acquire(workspace)) {
            return (struct bvm_vm_load_result){BVM_ERR_BUSY, BVM_PACKAGE_ACCEPT};
        }
    }
    *vm = (struct bvm_vm){.private_provision = vm->private_provision,
                          .private_self = vm, .private_config = config, .private_typed = typed,
                          .private_workspace = workspace,
                          .private_preload = workspace == NULL ? (struct bvm_behavior_image){0} : image};
    if (initial != NULL && check.status == BVM_OK) {
        struct bvm_vm_verify_space space = verify_space(vm, true);
        check = admit(vm, image, &space);
    }
    if (workspace != NULL) {
        if (check.status != BVM_OK) {
            (void)bvm_vm_deinit(vm);
        }
        bvm_vm_workspace_release(workspace);
    }
    return check;
}

struct bvm_vm_load_result bvm_vm_init(struct bvm_vm *vm, const struct bvm_vm_config *config,
                                      const struct bvm_behavior_image *initial)
{
    return init(vm, config, initial, false, 0u, NULL);
}

struct bvm_vm_load_result bvm_vm_init_typed(struct bvm_vm *vm, const struct bvm_vm_config *config,
                                            const struct bvm_behavior_image *initial)
{
    return init(vm, config, initial, true, 0u, NULL);
}

struct bvm_vm_load_result bvm_vm_init_locations(
    struct bvm_vm *vm, const struct bvm_vm_config *config, const struct bvm_behavior_image *initial)
{
    return init(vm, config, initial, true, BVM_PACKAGE_LOCATIONS_VERSION, NULL);
}

struct bvm_vm_load_result bvm_vm_init_lifetimes(
    struct bvm_vm *vm, const struct bvm_vm_config *config, const struct bvm_behavior_image *initial)
{
    return init(vm, config, initial, true, BVM_PACKAGE_LIFETIME_VERSION, NULL);
}

struct bvm_vm_load_result bvm_vm_init_indexed(
    struct bvm_vm *vm, const struct bvm_vm_config *config, const struct bvm_behavior_image *initial)
{
    return init(vm, config, initial, true, BVM_PACKAGE_INDEXED_VERSION, NULL);
}

static struct bvm_vm_load_result init_generated(struct bvm_vm *vm, const struct bvm_vm_workspace *workspace)
{
    if (vm == NULL || vm->private_provision == NULL ||
        vm->private_provision->object != vm) {
        return (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT};
    }
    const struct bvm_vm_config *config = vm->private_provision->config;
    const uint8_t version = machine_version(config, vm->private_typed);
    const uint8_t profile = version >= BVM_PACKAGE_LOCATIONS_VERSION ? version : 0u;
    return init(vm, config, vm->private_provision->initial, vm->private_typed, profile, workspace);
}

struct bvm_vm_load_result bvm_init(struct bvm_vm *vm)
{
    return init_generated(vm, NULL);
}

struct bvm_vm_load_result bvm_init_with_workspace(struct bvm_vm *vm, const struct bvm_vm_workspace *workspace)
{
    return workspace == NULL ? (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT} :
           init_generated(vm, workspace);
}

struct bvm_vm_load_result bvm_vm_init_planned(
    struct bvm_vm *vm, const struct bvm_vm_config *config, const struct bvm_behavior_image *initial,
    bool typed, const struct bvm_vm_workspace *workspace)
{
    const uint8_t version = machine_version(config, typed);
    const uint8_t profile = version >= BVM_PACKAGE_LOCATIONS_VERSION ? version : 0u;
    return workspace == NULL ? (struct bvm_vm_load_result){BVM_ERR_ARGUMENT, BVM_PACKAGE_ACCEPT} :
           init(vm, config, initial, typed, profile, workspace);
}

static void clear_active(struct bvm_vm *vm)
{
    if (vm->private_instance.private_view != NULL &&
        vm->private_instance.private_view->private_lifetime_config != NULL) {
        vm->private_instance.private_busy = true;
        bvm_owned_clear(vm->private_config->locations);
    }
    vm->private_views[vm->private_bank] = (struct bvm_verified_package){0};
    vm->private_instance = (struct bvm_package_instance){0};
    vm->private_image = (struct bvm_behavior_image){0};
    vm->private_input_pending = false;
}

enum bvm_status bvm_vm_deinit(struct bvm_vm *vm)
{
    const enum bvm_status status = ready(vm);
    if (status == BVM_OK) {
        clear_active(vm);
        *vm = (struct bvm_vm){.private_provision = vm->private_provision,
                              .private_typed = vm->private_provision != NULL && vm->private_typed};
    }
    return status;
}

static struct bvm_vm_transition transition(struct bvm_vm *vm,
                                           const struct bvm_behavior_image *candidate,
                                           bool force, bool restore)
{
    const enum bvm_status status = ready(vm);
    struct bvm_vm_transition result = {{status, BVM_PACKAGE_ACCEPT}, BVM_VM_UNCHANGED};
    if (status != BVM_OK) {
        return result;
    }
    const struct bvm_vm_config *config = vm->private_config;
    const struct bvm_vm_workspace *workspace = vm->private_workspace;
    if (config->sealed) {
        result.load.status = BVM_ERR_SEALED;
        return result;
    }
    if ((!restore && candidate == NULL) || ((restore || force) && workspace == NULL)) {
        result.load.status = BVM_ERR_ARGUMENT;
        return result;
    }
    if (restore && vm->private_preload.bytes == NULL) {
        result.load.status = BVM_ERR_NO_PROGRAM;
        return result;
    }
    const struct bvm_behavior_image image = restore ? vm->private_preload : *candidate;
    if (!restore) {
        result.load = check_image(vm, config, workspace, image, true);
        if (result.load.status != BVM_OK) {
            return result;
        }
    }
    if (workspace != NULL && !bvm_vm_workspace_try_acquire(workspace)) {
        result.load.status = BVM_ERR_BUSY;
        return result;
    }
    struct bvm_vm_verify_space space = verify_space(vm, restore);
    result.load = admit(vm, image, &space);
    if (result.load.status == BVM_OK) {
        result.outcome = BVM_VM_INSTALLED;
    } else if (force && result.load.admission == BVM_PACKAGE_VERIFY_SCRATCH &&
               vm->private_instance.private_view != NULL &&
               space.scratch_needed <= config->arena->count * sizeof(uint32_t)) {
        /* Decoding proved this fits after release; it did not prove control
         * flow, stack shape, actual fuel or register lifetimes. Verify again. */
        clear_active(vm);
        space = verify_space(vm, false);
        result.load = admit(vm, image, &space);
        result.outcome = result.load.status == BVM_OK ? BVM_VM_FORCED : BVM_VM_EMPTY;
        if (result.outcome == BVM_VM_EMPTY && vm->private_preload.bytes != NULL) {
            space = verify_space(vm, true);
            if (admit(vm, vm->private_preload, &space).status == BVM_OK) {
                result.outcome = BVM_VM_RECOVERED;
            }
        }
    }
    if (workspace != NULL) {
        bvm_vm_workspace_release(workspace);
    }
    return result;
}

struct bvm_vm_load_result bvm_vm_load(struct bvm_vm *vm,
                                      const struct bvm_behavior_image *candidate)
{
    return transition(vm, candidate, false, false).load;
}

struct bvm_vm_transition bvm_vm_force_load(struct bvm_vm *vm,
                                          const struct bvm_behavior_image *candidate)
{
    return transition(vm, candidate, true, false);
}

struct bvm_vm_transition bvm_vm_restore(struct bvm_vm *vm)
{
    return transition(vm, NULL, false, true);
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
    vm->private_instance.private_view->private_stack[0] = value;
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

static enum bvm_status check_call(const struct bvm_vm *vm, enum bvm_call_context context,
                                  struct bvm_signature signature, const uint32_t *args,
                                  const void *result, bool locations)
{
    const enum bvm_status status = runnable(vm);
    if (status != BVM_OK) {
        return status;
    }
    if (!vm->private_typed || (vm->private_config->locations != NULL) != locations) {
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
    return BVM_OK;
}

enum bvm_status bvm_vm_invoke(struct bvm_vm *vm, enum bvm_call_context context,
                              struct bvm_signature signature, const uint32_t *args,
                              uint32_t *result)
{
    const enum bvm_status status = check_call(vm, context, signature, args, result, false);
    return status == BVM_OK ? bvm_exec_typed_machine(&vm->private_instance, args, result, NULL) : status;
}

static struct span loan_span(const struct bvm_location_config *config,
                             const struct bvm_object_loan *loan)
{
    return (struct span){
        loan->rights == BVM_LOCATION_RW ? loan->object.write : loan->object.read,
        bvm_location_find_type(config, loan->type_id)->size,
    };
}

static enum bvm_status invoke_locations(
    struct bvm_vm *vm, enum bvm_call_context context, struct bvm_signature signature,
    const uint32_t *args, const struct bvm_object_loan *objects, uint8_t object_count,
    void *result, bool native_result)
{
    const enum bvm_status status = check_call(vm, context, signature, args, result, true);
    if (status != BVM_OK) {
        return status;
    }
    const struct bvm_location_config *config = vm->private_config->locations;
    const uint8_t type = result == NULL ? 0u : signature.types[signature.argc];
    const struct span output = {result, result == NULL ? 0u :
        (native_result && type == BVM_LITERAL_BOOL ? sizeof(bool) : sizeof(uint32_t))};
    if (object_count != config->object_count) {
        return BVM_ERR_INPUT_COUNT;
    }
    if (object_count != 0u && objects == NULL) {
        return BVM_ERR_ARGUMENT;
    }
    for (size_t i = 0; i < object_count; ++i) {
        if (objects[i].type_id != config->objects[i].type_id ||
            objects[i].rights != config->objects[i].rights) {
            return BVM_ERR_INPUT_TYPE;
        }
        const struct span a = loan_span(config, &objects[i]);
        if (a.ptr == NULL) {
            return BVM_ERR_ARGUMENT;
        }
        if (overlaps(a, (struct span){objects, (size_t)object_count * sizeof(*objects)}) ||
            overlaps(a, (struct span){signature.types, bvm_signature_size(signature)}) ||
            overlaps(a, (struct span){args, (size_t)signature.argc * sizeof(*args)}) ||
            overlaps(a, output) ||
            overlaps_machine(a, vm, vm->private_config, vm->private_workspace, true)) {
            return BVM_ERR_LOAN_OVERLAP;
        }
        for (size_t j = 0; j < i; ++j) {
            if ((objects[i].rights == BVM_LOCATION_RW || objects[j].rights == BVM_LOCATION_RW) &&
                overlaps(a, loan_span(config, &objects[j]))) {
                return BVM_ERR_LOAN_OVERLAP;
            }
        }
    }
    if (!native_result || result == NULL || type == BVM_LITERAL_U32) {
        return bvm_exec_typed_machine(&vm->private_instance, args, result, objects);
    }
    uint32_t cell;
    const enum bvm_status execution = bvm_exec_typed_machine(&vm->private_instance, args, &cell, objects);
    if (execution == BVM_OK) {
        if (type == BVM_LITERAL_BOOL) {
            *(bool *)result = cell != 0u;
        } else {
            *(int32_t *)result = bvm_cell_as_i32(cell);
        }
    }
    return execution;
}

enum bvm_status bvm_vm_invoke_locations(
    struct bvm_vm *vm, enum bvm_call_context context, struct bvm_signature signature,
    const uint32_t *args, const struct bvm_object_loan *objects, uint8_t object_count,
    uint32_t *result)
{
    return invoke_locations(vm, context, signature, args, objects, object_count, result, false);
}

enum bvm_status bvm_vm_invoke_locations_typed(
    struct bvm_vm *vm, enum bvm_call_context context, struct bvm_signature signature,
    const uint32_t *args, const struct bvm_object_loan *objects, uint8_t object_count,
    void *result)
{
    return invoke_locations(vm, context, signature, args, objects, object_count, result, true);
}
