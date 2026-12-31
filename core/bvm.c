#include "bvm_internal.h"
#include "bvm_lifetimes_internal.h"
#include "bvm_text_internal.h"

#include <string.h>

struct native_views {
    const struct bvm_execution *vm;
    const struct bvm_object_native *grant;
    const uint8_t *args;
    const char *text;
};

struct bvm_native_stack {
    uint32_t *cells;
    size_t args_left;
    size_t results_written;
    size_t result_limit;
    bool failed;
    const struct native_views *views;
};

const char *bvm_native_read_text(struct bvm_native_stack *frame)
{
    if (frame->failed || frame->views == NULL || frame->views->text == NULL) {
        frame->failed = true;
        return NULL;
    }
    return frame->views->text;
}

bool bvm_native_pop(struct bvm_native_stack *stack, uint32_t *cell)
{
    if (stack->failed || stack->args_left == 0u || cell == NULL) {
        stack->failed = true;
        return false;
    }
    --stack->args_left;
    *cell = stack->cells[stack->args_left];
    return true;
}

bool bvm_native_push(struct bvm_native_stack *stack, uint32_t cell)
{
    if (stack->failed || stack->args_left != 0u ||
        stack->results_written == stack->result_limit) {
        stack->failed = true;
        return false;
    }
    stack->cells[stack->results_written] = cell;
    ++stack->results_written;
    return true;
}

static enum bvm_status invoke_native(uint32_t *stack, size_t capacity, size_t *depth,
                                     const struct bvm_native *native, const uint8_t *types,
                                     enum bvm_status fault, const struct native_views *views)
{
    const size_t args = native->args;
    const size_t results = native->results;
    if (native->call == NULL) {
        return fault;
    }
    if (args > *depth) {
        return BVM_ERR_STACK;
    }
    const size_t base = *depth - args;
    if (results > capacity - base) {
        return BVM_ERR_STACK;
    }
    struct bvm_native_stack frame = {
        .cells = args == 0u && results == 0u ? NULL : &stack[base],
        .args_left = args,
        .result_limit = results,
        .views = views,
    };
    /* The wrapper can overwrite argument cells. On failure only the prefix
     * below the frame is still live. */
    *depth = base;
    const int result = native->call(&frame, native->user);
    if (result < 0) {
        return fault;
    }
    if ((unsigned int)result != results || frame.failed ||
        frame.args_left != 0u || frame.results_written != results) {
        return BVM_ERR_NATIVE_EFFECT;
    }
    if (types != NULL) {
        for (size_t i = 0; i < results; ++i) {
            if (!bvm_cell_valid(types[args + i], frame.cells[i])) {
                return BVM_ERR_NATIVE_EFFECT;
            }
        }
    }
    *depth = base + frame.results_written;
    return BVM_OK;
}

static char *text_buffer(const struct bvm_execution *vm, const uint8_t *text, size_t ref)
{
    return vm->lifetime_config->text->bytes + bvm_read_u16(bvm_text_buffer(text, ref));
}

static enum bvm_status call_native(const struct bvm_execution *vm, size_t ordinal,
                                   size_t pc, size_t *depth)
{
#ifdef BVM_TRUSTED_EMBEDDED
    (void)pc;
    if (ordinal >= vm->native_count) {
        return BVM_ERR_NATIVE_FAULT;
    }
    return invoke_native(vm->stack, vm->stack_capacity, depth,
                         &vm->raw_natives[ordinal], NULL, BVM_ERR_NATIVE_FAULT, NULL);
#else
    /* Non-trusted builds only mark admitted packages as validated. */
    const enum bvm_status fault = vm->code_validated ? BVM_ERR_NATIVE_FAULT : BVM_ERR_NATIVE;
    if (ordinal >= vm->native_count) {
        return fault;
    }
    if (!vm->code_validated) {
        return invoke_native(vm->stack, vm->stack_capacity, depth,
                             &vm->raw_natives[ordinal], NULL, fault, NULL);
    }
    const struct bvm_native_authority *binding = vm->bindings[ordinal];
    if (binding == NULL) {
        return fault;
    }
    const struct bvm_native native = {
        .call = binding->call,
        .user = binding->user,
        .args = binding->signature.argc,
        .results = binding->signature.resultc,
    };
    struct native_views views;
    if (vm->lifetime_wire != NULL) {
        const uint8_t *text = bvm_text_wire(vm->lifetime_config, vm->lifetime_wire);
        const uint8_t *site = bvm_find_text_site(text, pc);
        if (site != NULL) {
            views = (struct native_views){.text = site[2] == BVM_TEXT_LITERAL ?
                (const char *)bvm_text_data(text, site) : text_buffer(vm, text, bvm_read_u16(site + 3))};
            return invoke_native(vm->stack, vm->stack_capacity, depth,
                                 &native, binding->signature.types, fault, &views);
        }
        const uint8_t *row = bvm_find_object_call(vm->lifetime_wire, pc);
        if (row != NULL) {
            views = (struct native_views){
                .vm = vm, .grant = bvm_find_object_native(vm->lifetime_config->lifetimes, binding->id),
                .args = bvm_call_places(vm->lifetime_wire, row),
            };
            return invoke_native(vm->stack, vm->stack_capacity, depth,
                                 &native, binding->signature.types, fault, &views);
        }
    }
    return invoke_native(vm->stack, vm->stack_capacity, depth,
                         &native, binding->signature.types, fault, NULL);
#endif
}

static bool branch_boundary(const uint8_t *next, const uint8_t *target)
{
    /* Scan only skipped instructions, never bytes past the target. */
    while (next < target) {
        const size_t width = bvm_instruction_width(*next);
        if (width == 0u || width > (size_t)(target - next)) {
            return false;
        }
        next += width;
    }
    return true;
}

static inline bool advance(const uint8_t **pc, const uint8_t *end, size_t width)
{
    if (width > (size_t)(end - *pc)) {
        return false;
    }
    *pc += width;
    return true;
}

/* The witness returns the address of the whole array. Only a checked ENTER
 * can install the index; exact extent and element size were bound earlier. */
static uint16_t execution_selection(const struct bvm_execution *vm, size_t place)
{
    return bvm_place_selection(vm->lifetime_config, vm->lifetime_wire, vm->location_count, place);
}

static size_t element_offset(const struct bvm_execution *vm, const struct bvm_location_plan *place,
                              const struct bvm_location_member *member)
{
    const uint16_t selection = execution_selection(vm, (size_t)(place - vm->locations));
    return (size_t)vm->lifetime_config->indexed->indices[selection - 1u] * member->stride;
}

static const void *location_read(const struct bvm_execution *vm,
                                 const struct bvm_location_plan *place)
{
    const struct bvm_owned_register *reg = vm->lifetime_config == NULL ? NULL :
                                           bvm_place_register(vm->lifetime_config, place);
    const void *p;
    if (reg != NULL) {
        p = reg->object;
    } else {
        const struct bvm_object_loan *loan = &vm->objects[place->private_object];
        p = loan->rights == BVM_LOCATION_RW ? loan->object.write : loan->object.read;
    }
    for (size_t i = 0; i < place->private_depth; ++i) {
        const struct bvm_location_member *member = place->private_path[i];
        p = member->read(p);
        if (member->extent != 0u) {
            p = (const unsigned char *)p + element_offset(vm, place, member);
        }
    }
    return p;
}

static void *location_write(const struct bvm_execution *vm, const struct bvm_location_plan *place)
{
    const struct bvm_owned_register *reg = vm->lifetime_config == NULL ? NULL :
                                           bvm_place_register(vm->lifetime_config, place);
    void *p = reg == NULL ? vm->objects[place->private_object].object.write : reg->object;
    for (size_t i = 0; i < place->private_depth; ++i) {
        const struct bvm_location_member *member = place->private_path[i];
        p = member->write(p);
        if (member->extent != 0u) {
            p = (unsigned char *)p + element_offset(vm, place, member);
        }
    }
    return p;
}

static const struct bvm_location_plan *native_object(struct bvm_native_stack *frame,
                                                      uint8_t position, uint32_t type_id,
                                                      uint8_t rights)
{
    const struct native_views *call = frame->views;
    if (frame->failed || call == NULL || call->grant == NULL || position >= call->grant->count ||
        call->grant->args[position].type_id != type_id || call->grant->args[position].rights != rights) {
        frame->failed = true;
        return NULL;
    }
    return &call->vm->locations[bvm_read_u16(call->args + BVM_OBJECT_OPERAND * position)];
}

const void *bvm_native_read_object(struct bvm_native_stack *frame, uint8_t position,
                                   uint32_t type_id)
{
    const struct bvm_location_plan *place = native_object(frame, position, type_id, BVM_LOCATION_READ);
    return place == NULL ? NULL : location_read(frame->views->vm, place);
}

void *bvm_native_write_object(struct bvm_native_stack *frame, uint8_t position, uint32_t type_id)
{
    const struct bvm_location_plan *place = native_object(frame, position, type_id, BVM_LOCATION_RW);
    return place == NULL ? NULL : location_write(frame->views->vm, place);
}

/* Admission fixed the path, witness types and permissions; invocation
 * preflight fixed the root type and borrow mode. Narrow before mutation. */
static uint32_t location_load(const struct bvm_execution *vm, size_t ordinal)
{
    const struct bvm_location_plan *place = &vm->locations[ordinal];
    const void *p = location_read(vm, place);
    switch (bvm_place_repr(place)) {
    case BVM_LOCATION_BOOL: return *(const bool *)p ? 1u : 0u;
    case BVM_LOCATION_I32: return (uint32_t)*(const int32_t *)p;
    case BVM_LOCATION_U16: return *(const uint16_t *)p;
    default: return *(const uint32_t *)p;
    }
}

static bool location_store(const struct bvm_execution *vm, size_t ordinal, uint32_t cell)
{
    const struct bvm_location_plan *place = &vm->locations[ordinal];
    const uint8_t repr = bvm_place_repr(place);
    if (!bvm_place_value_fits(repr, cell)) {
        return false;
    }
    void *p = location_write(vm, place);
    switch (repr) {
    case BVM_LOCATION_BOOL: *(bool *)p = cell != 0u; break;
    case BVM_LOCATION_I32: *(int32_t *)p = bvm_cell_as_i32(cell); break;
    case BVM_LOCATION_U16: *(uint16_t *)p = (uint16_t)cell; break;
    default: *(uint32_t *)p = cell; break;
    }
    return true;
}

void bvm_owned_clear(const struct bvm_location_config *config)
{
    const struct bvm_lifetime_config *life = config->lifetimes;
    if (config->text != NULL && config->text->capacity != 0u) {
        memset(config->text->bytes, 0, config->text->capacity);
    }
    if (config->indexed != NULL) {
        for (size_t i = 0; i < config->indexed->capacity; ++i) {
            config->indexed->indices[i] = 0u;
        }
    }
    for (size_t i = 0; i < life->register_count; ++i) {
        const struct bvm_owned_register *reg = &life->registers[i];
        reg->zero(reg->object);
    }
}

void bvm_owned_activate(const struct bvm_verified_package *view)
{
    const struct bvm_location_config *config = view->private_lifetime_config;
    bvm_owned_clear(config);
    const struct bvm_execution vm = {
        .locations = view->private_locations, .lifetime_config = config,
    };
    const uint8_t *wire = view->private_lifetime_wire;
    const uint8_t *row = bvm_default_records(wire);
    for (size_t i = 0; i < bvm_read_u16(wire + 2); ++i, row += BVM_DEFAULT_RECORD) {
        (void)location_store(&vm, bvm_read_u16(row), bvm_read_u32(row + 2));
    }
}

static void clear_text_buffer(const struct bvm_execution *vm, size_t ref)
{
    const uint8_t *text = bvm_text_wire(vm->lifetime_config, vm->lifetime_wire);
    memset(text_buffer(vm, text, ref), 0, bvm_read_u16(bvm_text_buffer(text, ref) + 2));
}

/* Render backwards into a fixed digit array, then copy only if it fits.
 * Unsigned subtraction gives the signed magnitude even for INT32_MIN. */
static bool decimal(char *out, size_t left, uint32_t cell, uint8_t type, size_t *written)
{
    char digits[11];
    size_t pos = sizeof(digits);
    const bool negative = type == BVM_LITERAL_I32 && cell > INT32_MAX;
    uint32_t value = negative ? 0u - cell : cell;
    do {
        digits[--pos] = (char)(0x30u + value % 10u);
        value /= 10u;
    } while (value != 0u);
    if (negative) {
        digits[--pos] = (char)0x2d;
    }
    *written = sizeof(digits) - pos;
    if (*written > left) {
        return false;
    }
    memcpy(out, digits + pos, *written);
    return true;
}

static bool render_text(char *out, size_t capacity, const uint8_t *data, const uint32_t *values)
{
    const size_t argc = data[0];
    const uint8_t *types = data + 1u, *part = types + argc;
    size_t left = capacity - 1u; /* Reserve the terminator before any write. */
    char *next = out;
    for (size_t i = 0; i <= argc; ++i) {
        const size_t len = bvm_read_u16(part);
        part += 2u;
        if (len > left) {
            break;
        }
        for (size_t j = 0; j < len; ++j) {
            next[j] = (char)part[j]; /* Framing restricts every byte to 1..127. */
        }
        next += len;
        left -= len;
        part += len;
        if (i == argc) {
            *next = '\0';
            return true;
        }
        size_t written;
        if (!decimal(next, left, values[i], types[i], &written)) {
            break;
        }
        next += written;
        left -= written;
    }
    /* No native can observe the private buffer until after this operation. */
    memset(out, 0, capacity);
    return false;
}

static void format_text(const struct bvm_execution *vm, size_t pc, size_t *depth)
{
    const uint8_t *text = bvm_text_wire(vm->lifetime_config, vm->lifetime_wire);
    const uint8_t *site = bvm_find_text_site(text, pc);
    const uint8_t *data = bvm_text_data(text, site);
    const size_t ref = bvm_read_u16(site + 3);
    const size_t base = *depth - data[0];
    const size_t capacity = bvm_read_u16(bvm_text_buffer(text, ref) + 2);
    const bool complete = render_text(text_buffer(vm, text, ref), capacity, data, vm->stack + base);
    vm->stack[base] = complete ? 1u : 0u;
    *depth = base + 1u;
}

static void leave_scope(const struct bvm_execution *vm, size_t *depth)
{
    const struct bvm_location_config *config = vm->lifetime_config;
    const uint8_t *plan = bvm_enter_record(vm->lifetime_wire, config->lifetimes->scopes[--*depth]);
    const size_t destination = bvm_read_u16(plan);
    if (destination == UINT16_MAX) {
        clear_text_buffer(vm, bvm_read_u16(plan + 2u));
        return;
    }
    const uint16_t selection = execution_selection(vm, destination);
    if (selection != 0u) {
        config->indexed->indices[selection - 1u] = 0u;
    } else {
        const struct bvm_owned_register *reg = bvm_place_register(config, &vm->locations[destination]);
        reg->zero(reg->object);
    }
}

static enum bvm_status run(const struct bvm_execution *vm, size_t depth,
                            uint16_t fuel, size_t *result_count, size_t *scope_depth)
{
    if (vm->code_size == 0u) {
        return BVM_ERR_NO_HALT;
    }
    /* Entry slices fit in uint16_t, including raw callers' checked spans.
     * Every cursor and difference stays within this one array or its end. */
    const uint8_t *pc = vm->code;
    const uint8_t *const end = pc + vm->code_size;
#ifdef BVM_TRUSTED_EMBEDDED
    (void)fuel; /* Build-checked forward-only code cannot loop. */
#endif
    while (pc < end) {
#ifndef BVM_TRUSTED_EMBEDDED
        if (vm->code_validated) {
            if (fuel == 0u) {
                return BVM_ERR_FUEL;
            }
            --fuel;
        }
#endif
        const uint8_t op = *pc;
        const uint8_t *operand = pc + 1u;

        /* Use the width table with a constant opcode in each handler so the
         * compiler can fold the lookup. Check bounds before reading operands. */
        switch (op) {
        case (uint8_t)BVM_OP_HALT:
            *result_count = depth;
            return BVM_OK;
        case (uint8_t)BVM_OP_PUSH: {
            if (!advance(&pc, end, bvm_instruction_width(BVM_OP_PUSH))) {
                return BVM_ERR_OPERAND;
            }
            const uint32_t cell = bvm_read_u32(&operand[1]);
            const uint8_t type = operand[0];
            if (!bvm_cell_valid(type, cell)) {
                return BVM_ERR_OPERAND;
            }
            if (depth == vm->stack_capacity) {
                return BVM_ERR_STACK;
            }
            vm->stack[depth] = cell;
            ++depth;
            break;
        }
        case (uint8_t)BVM_OP_LOAD:
        case (uint8_t)BVM_OP_STORE: {
            if (!advance(&pc, end, op == (uint8_t)BVM_OP_LOAD
                         ? bvm_instruction_width(BVM_OP_LOAD)
                         : bvm_instruction_width(BVM_OP_STORE))) {
                return BVM_ERR_OPERAND;
            }
            const size_t slot = bvm_read_u16(operand);
            const bool mapped = slot >= vm->data_capacity;
            const size_t place = mapped ? slot - vm->data_capacity : 0u;
            if (mapped && place >= vm->location_count) {
                return BVM_ERR_DATA;
            }
            if (op == (uint8_t)BVM_OP_LOAD) {
                if (depth == vm->stack_capacity) {
                    return BVM_ERR_STACK;
                }
                vm->stack[depth] = mapped ? location_load(vm, place) : vm->data[slot];
                ++depth;
            } else {
                if (depth == 0u) {
                    return BVM_ERR_STACK;
                }
                --depth;
                if (mapped) {
                    if (!location_store(vm, place, vm->stack[depth])) {
                        return BVM_ERR_LOCATION_RANGE;
                    }
                } else {
                    vm->data[slot] = vm->stack[depth];
                }
            }
            break;
        }
        case (uint8_t)BVM_OP_DROP:
            pc += bvm_instruction_width(BVM_OP_DROP); /* No operands. */
            if (depth == 0u) {
                return BVM_ERR_STACK;
            }
            --depth;
            break;
        case (uint8_t)BVM_OP_JMP:
        case (uint8_t)BVM_OP_JZ: {
            if (!advance(&pc, end, op == (uint8_t)BVM_OP_JMP
                         ? bvm_instruction_width(BVM_OP_JMP)
                         : bvm_instruction_width(BVM_OP_JZ))) {
                return BVM_ERR_OPERAND;
            }
            const size_t offset = bvm_read_u16(operand);
            if (offset >= vm->code_size) {
                return BVM_ERR_BRANCH;
            }
            const uint8_t *const target = vm->code + offset;
            if (target < pc) {
                return BVM_ERR_BRANCH;
            }
            if (op == (uint8_t)BVM_OP_JZ) {
                if (depth == 0u) {
                    return BVM_ERR_STACK;
                }
                --depth;
                const uint32_t condition = vm->stack[depth];
                if (condition > 1u) {
                    return BVM_ERR_OPERAND;
                }
                if (condition != 0u) {
                    break;
                }
            }
            if (!vm->code_validated && !branch_boundary(pc, target)) {
                return BVM_ERR_BRANCH;
            }
            pc = target;
            break;
        }
        case (uint8_t)BVM_OP_NATIVE: {
            const size_t offset = (size_t)(pc - vm->code);
            if (!advance(&pc, end, bvm_instruction_width(BVM_OP_NATIVE))) {
                return BVM_ERR_OPERAND;
            }
            const uint16_t ordinal = bvm_read_u16(operand);
            if (scope_depth != NULL && ordinal == UINT16_MAX) {
                format_text(vm, offset, &depth);
                break;
            }
            const enum bvm_status status = call_native(vm, ordinal, offset, &depth);
            if (status != BVM_OK) {
                return status;
            }
            break;
        }
        case BVM_OP_ENTER: {
            if (scope_depth == NULL) {
                return BVM_ERR_OPCODE;
            }
            /* Reachable only for an immutable, verified lifetime slice. */
            const uint16_t ordinal = bvm_read_u16(operand);
            const uint8_t *plan = bvm_enter_record(vm->lifetime_wire, ordinal);
            const size_t destination = bvm_read_u16(plan);
            const struct bvm_location_config *config = vm->lifetime_config;
            if (destination == UINT16_MAX) {
                clear_text_buffer(vm, bvm_read_u16(plan + 2u));
                config->lifetimes->scopes[(*scope_depth)++] = ordinal;
                pc += 3u;
                break;
            }
            const struct bvm_location_plan *place = &vm->locations[destination];
            const uint16_t selection = execution_selection(vm, destination);
            if (selection != 0u) {
                const uint32_t index = vm->stack[--depth];
                if (index >= place->private_path[place->private_depth - 1u]->extent) {
                    return BVM_ERR_LOCATION_RANGE;
                }
                config->indexed->indices[selection - 1u] = (uint16_t)index;
            } else {
                const struct bvm_owned_register *reg = bvm_place_register(config, place);
                reg->zero(reg->object);
                const uint16_t source = bvm_read_u16(plan + 2u);
                if (source != UINT16_MAX) {
                    reg->copy(reg->object, location_read(vm, &vm->locations[source]));
                }
            }
            config->lifetimes->scopes[(*scope_depth)++] = ordinal;
            pc += 3u;
            break;
        }
        case BVM_OP_LEAVE:
            if (scope_depth == NULL) {
                return BVM_ERR_OPCODE;
            }
            leave_scope(vm, scope_depth);
            ++pc;
            break;
        default:
            return BVM_ERR_OPCODE;
        }
    }
    return BVM_ERR_NO_HALT;
}

enum bvm_status bvm_run(const struct bvm_execution *vm, size_t depth,
                         uint16_t fuel, size_t *result_count)
{
    if (vm->lifetime_config == NULL) {
        return run(vm, depth, fuel, result_count, NULL);
    }
    size_t scope_depth = 0u;
    const enum bvm_status status = run(vm, depth, fuel, result_count, &scope_depth);
    while (scope_depth != 0u) {
        leave_scope(vm, &scope_depth);
    }
    return status;
}

enum bvm_status bvm_exec_raw(struct bvm *vm)
{
    if (vm == NULL) {
        return BVM_ERR_ARGUMENT;
    }
    if (vm->busy) {
        return BVM_ERR_BUSY;
    }
    vm->result_count = 0u;
    if (vm->code == NULL || vm->code_size == 0u || vm->code_size > (size_t)UINT16_MAX ||
        (vm->stack == NULL && vm->stack_capacity != 0u) ||
        (vm->data == NULL && vm->data_capacity != 0u) ||
        (vm->natives == NULL && vm->native_count != 0u)) {
        return BVM_ERR_ARGUMENT;
    }
    const struct bvm_execution execution = {
        .code = vm->code,
        .code_size = vm->code_size,
        .stack = vm->stack,
        .stack_capacity = vm->stack_capacity,
        .data = vm->data,
        .data_capacity = vm->data_capacity,
        .native_count = vm->native_count,
        .raw_natives = vm->natives,
        .code_validated = false,
    };
    vm->busy = true;
    const enum bvm_status status = bvm_run(&execution, 0u, 0u, &vm->result_count);
    vm->busy = false;
    return status;
}

static enum bvm_status check_direct_stack(const struct bvm *vm)
{
    if (vm == NULL) {
        return BVM_ERR_ARGUMENT;
    }
    if (vm->busy) {
        return BVM_ERR_BUSY;
    }
    if ((vm->stack == NULL && vm->stack_capacity != 0u) ||
        vm->result_count > vm->stack_capacity) {
        return BVM_ERR_ARGUMENT;
    }
    return BVM_OK;
}

enum bvm_status bvm_push_i32(struct bvm *vm, int32_t value)
{
    const enum bvm_status status = check_direct_stack(vm);
    if (status != BVM_OK) {
        return status;
    }
    if (vm->result_count == vm->stack_capacity) {
        return BVM_ERR_STACK;
    }
    vm->stack[vm->result_count] = (uint32_t)value;
    ++vm->result_count;
    return BVM_OK;
}

enum bvm_status bvm_pop_i32(struct bvm *vm, int32_t *value)
{
    const enum bvm_status status = check_direct_stack(vm);
    if (status != BVM_OK) {
        return status;
    }
    if (value == NULL) {
        return BVM_ERR_ARGUMENT;
    }
    if (vm->result_count == 0u) {
        return BVM_ERR_STACK;
    }
    --vm->result_count;
    *value = bvm_cell_as_i32(vm->stack[vm->result_count]);
    return BVM_OK;
}

enum bvm_status bvm_call_native(struct bvm *vm, bvm_native_fn_t call,
                                uint16_t args, uint16_t results)
{
    const enum bvm_status status = check_direct_stack(vm);
    if (status != BVM_OK) {
        return status;
    }
    if (call == NULL) {
        return BVM_ERR_ARGUMENT;
    }
    const struct bvm_native native = {.call = call, .args = args, .results = results};
    vm->busy = true;
    const enum bvm_status called = invoke_native(vm->stack, vm->stack_capacity,
                                                 &vm->result_count, &native, NULL,
                                                 BVM_ERR_NATIVE, NULL);
    vm->busy = false;
    return called;
}
