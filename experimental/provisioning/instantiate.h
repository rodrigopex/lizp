/* Private to the single instantiation translation unit. */
#include "bvm_std.h"
#include "lz_tables.h"

#define LZ_CAT_RAW(a, b) a##b
#define LZ_CAT(a, b) LZ_CAT_RAW(a, b)
#define LZ_IF_0(yes, no) no
#define LZ_IF_1(yes, no) yes
#define LZ_IF(flag) LZ_CAT(LZ_IF_, flag)
#define LZ_FIELD(n, key) LZ_CAT(key, LZ_VM_PROP(n, TRAIT))

#ifndef LZ_SIGNATURE
static const uint8_t words[] = {BVM_LITERAL_U32, BVM_LITERAL_U32};
#define LZ_SIGNATURE(n) {1, 1, words}
#endif

#ifndef LZ_ROW
#define LZ_ROW(number, function, effect, nargs, ...)                            \
    {number, BVM_NATIVE_##effect, {nargs, 1, (const uint8_t[]){__VA_ARGS__}},  \
     function, NULL},
#endif
#define LZ_TABLE(t)                                                           \
    static const struct bvm_native_authority lz_table_##t[] = {               \
        LZ_ROWS_##t(LZ_ROW)                                                   \
    };
LZ_FOREACH_TABLE(LZ_TABLE)

#define LZ_DATA(n) LZ_IF(LZ_VM_PROP(n, HAS_DATA_CELLS))
#define LZ_BANKS(n) LZ_IF(LZ_VM_PROP(n, HAS_BINDING_SLOTS))
#define LZ_NATIVES(n) LZ_IF(LZ_FIELD(n, LZ_HAS_TABLE_))
#define LZ_TABLE_FOR(n) LZ_FIELD(n, lz_table_)

#ifdef LZ_POOL_CELLS
#define LZ_WORKSPACE(n) static uint32_t n##_stack[LZ_POOL_CELLS(n)];
#define LZ_LAYOUT(n) .stack = n##_stack, .stack_capacity = LZ_POOL_CELLS(n)
#else
#define LZ_WORKSPACE(n)                                                        \
    static uint32_t n##_stack[LZ_VM_PROP(n, STACK_CELLS)];                    \
    static uint8_t n##_scratch[LZ_VM_PROP(n, SCRATCH_BYTES)];                  \
    LZ_DATA(n)(static uint32_t n##_data[LZ_VM_PROP(n, DATA_CELLS)];, )
#define LZ_LAYOUT(n)                                                           \
    .stack = n##_stack, .stack_capacity = LZ_VM_PROP(n, STACK_CELLS),          \
    .data = LZ_DATA(n)(n##_data, NULL), .data_capacity = LZ_VM_PROP(n, DATA_CELLS), \
    .scratch = n##_scratch, .scratch_size = sizeof(n##_scratch)
#endif

#define LZ_VM_INSTANTIATE(n)                                                   \
    LZ_WORKSPACE(n)                                                            \
    LZ_BANKS(n)(static const struct bvm_native_authority                       \
        *n##_banks[2][LZ_VM_PROP(n, BINDING_SLOTS)];, )                        \
    static const struct bvm_vm_config n##_config = {                           \
        .interface_id = LZ_FIELD(n, LZ_ID_), .signature = LZ_SIGNATURE(n),    \
        .natives = LZ_NATIVES(n)(LZ_TABLE_FOR(n), NULL),                       \
        .native_count = LZ_NATIVES(n)(sizeof(LZ_TABLE_FOR(n)) /                \
                                      sizeof(LZ_TABLE_FOR(n)[0]), 0),          \
        LZ_LAYOUT(n),                                                          \
        .bindings = {LZ_BANKS(n)(n##_banks[0], NULL),                          \
                     LZ_BANKS(n)(n##_banks[1], NULL)},                         \
        .binding_capacity = LZ_VM_PROP(n, BINDING_SLOTS),                      \
        .package_limit = LZ_VM_PROP(n, PACKAGE_BYTES),                         \
        .fuel_ceiling = LZ_VM_PROP(n, FUEL), .sealed = LZ_VM_PROP(n, SEALED),   \
    };                                                                         \
    static const struct bvm_vm_provision n##_provision = {                     \
        &LZ_VM_PROP(n, OBJECT), &n##_config, LZ_VM_PROP(n, INITIAL)             \
    };                                                                         \
    struct bvm_vm LZ_VM_PROP(n, OBJECT) = {.private_provision = &n##_provision};

LZ_FOREACH_VM(LZ_VM_INSTANTIATE)
