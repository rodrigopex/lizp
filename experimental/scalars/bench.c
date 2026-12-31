#include "bvm_vm.h"
#include "bvm_std.h"

#include <float.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

_Static_assert(sizeof(float) == sizeof(uint32_t) && FLT_RADIX == 2 &&
               FLT_MANT_DIG == 24 && FLT_MAX_EXP == 128 && FLT_MIN_EXP == -125,
               "requires binary32");

static inline float unpack(uint32_t bits)
{
    float x;
    memcpy(&x, &bits, sizeof(x));
    return x;
}

static inline uint32_t pack(float x)
{
    uint32_t bits;
    memcpy(&bits, &x, sizeof(bits));
    return bits;
}

static inline int result(struct bvm_native_stack *s, uint32_t value)
{
    return bvm_native_push(s, value) ? 1 : -1;
}

#define UNARY(name, expression)                                               \
    static inline int name(struct bvm_native_stack *s, void *user)             \
    {                                                                         \
        uint32_t x;                                                           \
        (void)user;                                                           \
        if (!bvm_native_pop(s, &x)) return -1;                                 \
        return result(s, (expression));                                       \
    }

#define BINARY(name, expression)                                              \
    static inline int name(struct bvm_native_stack *s, void *user)             \
    {                                                                         \
        uint32_t x, y;                                                        \
        (void)user;                                                           \
        if (!bvm_std_pop2(s, &x, &y)) return -1;                               \
        return result(s, (expression));                                       \
    }

UNARY(as_signed, x)
UNARY(as_unsigned, x)
UNARY(low8, (uint8_t)x)
UNARY(limit8, x > UINT8_MAX ? UINT8_MAX : x)
UNARY(signed8, (x & 127u) - (x & 128u))
UNARY(slimit8, bvm_cell_as_i32(x) < INT8_MIN ? (uint32_t)INT8_MIN :
               bvm_cell_as_i32(x) > INT8_MAX ? INT8_MAX : x)

static inline int check8(struct bvm_native_stack *s, void *user)
{
    uint32_t x;
    (void)user;
    if (!bvm_native_pop(s, &x) || x > UINT8_MAX) return -1;
    return result(s, x);
}

static inline int store8(struct bvm_native_stack *s, void *user)
{
    uint32_t x;
    if (!bvm_native_pop(s, &x) || x > UINT8_MAX) return -1;
    *(uint8_t *)user = (uint8_t)x;
    return result(s, x);
}

BINARY(band, x & y)
BINARY(bor, x | y)
BINARY(bxor, x ^ y)
UNARY(bnot, ~x)

static inline int shift(struct bvm_native_stack *s, bool sign)
{
    uint32_t x, y;
    if (!bvm_std_pop2(s, &x, &y)) return -1;
    int32_t n = bvm_cell_as_i32(y);
    if (n < -31 || n > 31) return -1;
    if (n >= 0) return result(s, x << n);
    return result(s, sign && (x >> 31) ? ~(~x >> -n) : x >> -n);
}

static inline int ushift(struct bvm_native_stack *s, void *user)
{
    (void)user;
    return shift(s, false);
}

static inline int sshift(struct bvm_native_stack *s, void *user)
{
    (void)user;
    return shift(s, true);
}

static inline int arithmetic(struct bvm_native_stack *s, float value)
{
#if FINITE_ONLY
    if (!isfinite(value)) return -1;
#endif
    return result(s, pack(value));
}

#define FLOAT_OP(name, op)                                                    \
    static inline int name(struct bvm_native_stack *s, void *user)             \
    {                                                                         \
        uint32_t x, y;                                                        \
        (void)user;                                                           \
        if (!bvm_std_pop2(s, &x, &y)) return -1;                               \
        return arithmetic(s, unpack(x) op unpack(y));                          \
    }

FLOAT_OP(fadd32, +)
FLOAT_OP(fsub32, -)
FLOAT_OP(fmul32, *)
/* Only run on the tested non-trapping IEEE environments. */
FLOAT_OP(fdiv32, /)
BINARY(feq32, unpack(x) == unpack(y))
BINARY(flt32, unpack(x) < unpack(y))
UNARY(fromu, pack((float)x))
UNARY(fromi, pack((float)bvm_cell_as_i32(x)))
UNARY(finite32, isfinite(unpack(x)) ? 1u : 0u)
UNARY(nan32, isnan(unpack(x)) ? 1u : 0u)
UNARY(inf32, isinf(unpack(x)) ? 1u : 0u)

static inline int castu(struct bvm_native_stack *s, void *user)
{
    uint32_t x;
    (void)user;
    if (!bvm_native_pop(s, &x)) return -1;
    float f = unpack(x);
    if (!(f > -1.0f && f < 0x1p32f)) return -1;
    return result(s, (uint32_t)f);
}

static inline int casti(struct bvm_native_stack *s, void *user)
{
    uint32_t x;
    (void)user;
    if (!bvm_native_pop(s, &x)) return -1;
    float f = unpack(x);
    if (!(f >= -0x1p31f && f < 0x1p31f)) return -1;
    return result(s, (uint32_t)(int32_t)f);
}

struct test {
    struct bvm_behavior_image image;
    uint32_t input, expected;
    enum bvm_status status;
    uint8_t field;
};

/* One serialized machine. Same storage ceilings even for the baseline. */
static uint8_t humidity;
#include "fixture.h"

#define CHECK(cond) do { if (!(cond)) { printf("FAIL %u line %u\n", i, (unsigned)__LINE__); return 1; } } while (0)

int main(void)
{
#ifdef ENABLE_FPU
    *(volatile uint32_t *)0xe000ed88u |= 0xfu << 20;
    __asm__ volatile("dsb\nisb" ::: "memory");
#endif
    static struct bvm_vm vm;
    static const struct bvm_native_authority *banks[2][4];
    static uint32_t stack[4], data[4];
    static uint8_t scratch[256];
    static const uint8_t words[] = {BVM_LITERAL_U32, BVM_LITERAL_U32};
    static const struct bvm_vm_config config = {
        .interface_id = 9100, .signature = {1, 1, words},
        .natives = natives, .native_count = sizeof(natives) / sizeof(natives[0]),
        .stack = stack, .stack_capacity = 4, .data = data, .data_capacity = 4,
        .bindings = {banks[0], banks[1]}, .binding_capacity = 4,
        .scratch = scratch, .scratch_size = sizeof(scratch),
        .fuel_ceiling = 32, .package_limit = 512,
    };
    unsigned i = 0;
    CHECK(bvm_vm_init(&vm, &config, NULL).status == BVM_OK);
    for (; i < sizeof(tests) / sizeof(tests[0]); ++i) {
        const struct test *t = &tests[i];
        humidity = 17;
        CHECK(bvm_vm_load(&vm, &t->image).status == BVM_OK);
        CHECK(bvm_vm_push_u32(&vm, t->input) == BVM_OK);
        CHECK(bvm_vm_run(&vm, BVM_CALL_THREAD) == t->status);
        uint32_t value;
        enum bvm_status status = bvm_vm_pop_u32(&vm, &value);
        CHECK(t->status == BVM_OK ? status == BVM_OK && value == t->expected :
                                   status == BVM_ERR_NO_RESULT);
        CHECK(humidity == t->field);
    }
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
#if TEST_REPLACEMENTS
    /* Drop the experimental prefix, keeping the stock std descriptors. */
    struct bvm_vm_config restricted = config;
    restricted.natives += EXTRA_COUNT;
    restricted.native_count = (uint16_t)(config.native_count - EXTRA_COUNT);
    CHECK(bvm_vm_init(&vm, &restricted, &tests[0].image).status == BVM_OK);
    for (unsigned j = 1; j < i; ++j) {
        struct bvm_vm_load_result denied = bvm_vm_load(&vm, &tests[j].image);
        /* Missing IDs fail interface resolution on a replaceable machine. */
        CHECK(denied.status == BVM_ERR_ADMISSION && denied.admission == BVM_PACKAGE_INTERFACE);
    }
    CHECK(bvm_vm_push_u32(&vm, 4) == BVM_OK);
    CHECK(bvm_vm_run(&vm, BVM_CALL_THREAD) == BVM_OK);
    uint32_t original;
    CHECK(bvm_vm_pop_u32(&vm, &original) == BVM_OK && original == 43);
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
#endif
    printf("PASS %u authority=%u\n", i, (unsigned)sizeof(natives));
    return 0;
}
