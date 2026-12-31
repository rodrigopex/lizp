/* A concrete, statically allocated object per machine. No pointer casts
 * into byte arrays: C chooses all pointer and cell sizes and alignment. */
#include "bvm_vm.h"
#include "bvm_std.h"
#include "properties.h"

typedef struct bvm_vm lz_vm;
typedef struct bvm_behavior_image lz_behavior;
typedef const struct bvm_native_authority *binding;

#define EMBED(n)                                                               \
    static const uint8_t n##_bytes[] = {LZ_BYTES_##n};                         \
    static const lz_behavior n##_image = {n##_bytes, sizeof(n##_bytes)};
LZ_IMAGES(EMBED)
#if defined(LZ_SHARED) || defined(POOLED)
EMBED(large)
#endif
#ifdef LZ_SHARED
EMBED(deep)
EMBED(huge)
#include <stdatomic.h>
static struct {
    atomic_flag busy;
    uint8_t bytes[LZ_SHARED_BYTES];
} workspace = {.busy = ATOMIC_FLAG_INIT};
#endif

static const uint8_t u32[] = {BVM_LITERAL_U32, BVM_LITERAL_U32, BVM_LITERAL_U32};
static const struct bvm_native_authority grants[] = {
    {BVM_STD_U32_ADD_ID, BVM_NATIVE_INLINE_SAFE, {2, 1, u32}, bvm_std_u32_add, NULL},
    {BVM_STD_U32_MUL_ID, BVM_NATIVE_INLINE_SAFE, {2, 1, u32}, bvm_std_u32_mul, NULL},
};

#define WORDS(bytes) (((bytes) + 3u) / 4u)
#define FIXED(s, d, v) ((s) + (d) + WORDS(v))
#define DOWN(bytes, align) ((bytes) - (bytes) % (align))

#ifdef LZ_SHARED
#define MIN_WORDS(n, s, d, v, p) LZ_EXEC_##n
#define PARTITION(n, s, d)                                                     \
    .stack = n.cells, .stack_capacity = n##_words,                             \
    .scratch = workspace.bytes, .scratch_size = sizeof(workspace.bytes)
#elif defined(POOLED)
#define MIN_WORDS(n, s, d, v, p) (p)
#define PARTITION(n, s, d) .stack = n.cells, .stack_capacity = n##_words
#else
/* The fixed comparison reserves the known maxima separately. Extra manual
 * budget goes to verification, not to data or execution stack. */
#define MIN_WORDS(n, s, d, v, p) FIXED(s, d, v)
#define PARTITION(n, s, d)                                                     \
    .stack = n.cells, .stack_capacity = (s),                                   \
    .data = n.cells + (s), .data_capacity = (d),                               \
    .scratch = (uint8_t *)(n.cells + (s) + (d)),                               \
    .scratch_size = (n##_words - (s) - (d)) * sizeof(uint32_t)
#endif

/* Round a user cap down, never up. Reject a too-small cap before allowing
 * unsigned subtraction to influence an array bound. Includes both banks. */
#define INSTANTIATE(n, image, seal, cap, fuel, b, s, d, v, p)                    \
    struct n##_base { lz_vm vm; binding banks[2][b]; };                        \
    enum {                                                                      \
        n##_limit = DOWN(cap, _Alignof(struct n##_base)),                      \
        n##_words = (cap) == 0 ? MIN_WORDS(n, s, d, v, p) :                    \
            n##_limit > sizeof(struct n##_base) ?                             \
            (n##_limit - sizeof(struct n##_base)) / sizeof(uint32_t) : 1u       \
    };                                                                          \
    _Static_assert(n##_words >= MIN_WORDS(n, s, d, v, p), #n ": insufficient memory"); \
    static struct { struct n##_base base; uint32_t cells[n##_words]; } n;       \
    _Static_assert(!(cap) || sizeof(n) <= (cap), #n ": memory budget exceeded"); \
    static const struct bvm_vm_config n##_config = {                           \
        .interface_id = TRAIT_ID, .signature = {1, 1, u32},                    \
        .natives = grants, .native_count = sizeof(grants) / sizeof(grants[0]), \
        .fuel_ceiling = (fuel), .package_limit = 1024, .sealed = (seal),       \
        .bindings = {n.base.banks[0], n.base.banks[1]}, .binding_capacity = (b), \
        PARTITION(n, s, d),                                                    \
    };

LZ_MACHINES(INSTANTIATE)

#define LZ_VM_GET(n) (&n.base.vm)
#ifndef LZ_SHARED
#define LZ_INITIAL(n, image, ...) static const lz_behavior *const n##_initial = image;
LZ_MACHINES(LZ_INITIAL)
#define LZ_VM_INIT(n) bvm_vm_init(LZ_VM_GET(n), &n##_config, n##_initial)
#endif
#define LZ_VM_RUN(n, input, output) lz_run(LZ_VM_GET(n), input, output)

static inline enum bvm_status lz_run(lz_vm *vm, uint32_t value, uint32_t *out)
{
    if (!out) return BVM_ERR_ARGUMENT;
    enum bvm_status status = bvm_vm_push_u32(vm, value);
    if (status == BVM_OK) status = bvm_vm_run(vm, BVM_CALL_THREAD);
    return status == BVM_OK ? bvm_vm_pop_u32(vm, out) : status;
}
