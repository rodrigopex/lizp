#include "format.h"

#include <stdio.h>
#include <string.h>
#ifndef CORTEX_M3
#include <inttypes.h>
#include <time.h>
#endif

#define CHECK(test) do { if (!(test)) { printf("FAIL line %d\n", __LINE__); return 1; } } while (0)
#define LOAD(name) CHECK(install(&vm, &panel, pkg_##name, sizeof(pkg_##name)))

/* One serialized VM with one writable C buffer. */
static struct panel panel;
static struct bvm_vm vm;
static const struct label room = {"Room"};
static const uint8_t types[] = {BVM_LITERAL_U32, BVM_LITERAL_BOOL};
static const uint8_t words[] = {BVM_LITERAL_U32, BVM_LITERAL_U32};
static const struct bvm_native_authority natives[] = {
    {1, BVM_NATIVE_NONBLOCKING, {0, 1, words}, fmt_display, &panel},
#if PLAN
    {2, BVM_NATIVE_NONBLOCKING, {1, 1, types}, fmt_execute, &panel},
#else
    {2, BVM_NATIVE_NONBLOCKING, {0, 1, types + 1}, fmt_begin, &panel},
    {3, BVM_NATIVE_NONBLOCKING, {1, 1, types}, fmt_text, &panel},
    {4, BVM_NATIVE_NONBLOCKING, {0, 1, types + 1}, fmt_label, &panel},
    {5, BVM_NATIVE_NONBLOCKING, {1, 1, types}, fmt_signed, &panel},
    {6, BVM_NATIVE_NONBLOCKING, {1, 1, types}, fmt_unsigned, &panel},
    {7, BVM_NATIVE_NONBLOCKING, {1, 1, types}, fmt_hex, &panel},
#endif
};

static bool run(uint32_t input, const struct label *label, enum bvm_status expected, bool ok)
{
    if (bvm_vm_push_u32(&vm, input) != BVM_OK) return false;
    panel.label = label;
    panel.complete = false;
    panel.displayed = false;
    panel.used = 0;
    panel.message[0] = '\0';
    const enum bvm_status status = bvm_vm_run(&vm, BVM_CALL_THREAD);
    panel.label = NULL;
    if (status != expected || panel.displayed != ok) return false;
    uint32_t output;
    enum bvm_status popped = bvm_vm_pop_u32(&vm, &output);
    if (status != BVM_OK) return popped == BVM_ERR_NO_RESULT;
    return popped == BVM_OK && output == (uint32_t)ok &&
           panel.used < BUFFER_BYTES && panel.message[panel.used] == '\0';
}

static bool matches(uint32_t input, bool ok, const char *expected)
{
    return run(input, &room, BVM_OK, ok) && strcmp(panel.message, expected) == 0;
}

#ifndef CORTEX_M3
/* Independent oracle, not part of target formatting or timed calls. */
static int compare_libc(void)
{
    char expected[BUFFER_BYTES];
    const struct label percent = {"%n"};
    for (unsigned int phase = 0; phase < 3; ++phase) {
        if (phase == 0) LOAD(report);
        if (phase == 1) LOAD(replacement);
        if (phase == 2) LOAD(repeated);
        uint32_t bits = 0;
        for (unsigned int i = 0; i < 4096; ++i) {
            int length;
            if (phase == 0) {
                length = snprintf(expected, sizeof(expected), "Temperature: %" PRId32 " C",
                                  bvm_cell_as_i32(bits));
            } else if (phase == 1) {
                length = snprintf(expected, sizeof(expected), "%s: %" PRIu32 "%%",
                                  percent.bytes, bits);
            } else {
                length = snprintf(expected, sizeof(expected), "%s/%s: %" PRIx32, "OK", "OK", bits);
            }
            CHECK(length >= 0 && run(bits, &percent, BVM_OK, (size_t)length < sizeof(expected)));
            CHECK(strcmp(panel.message, expected) == 0);
            bits = bits * 1664525u + 1013904223u;
        }
    }
    return 0;
}
#endif

static int check_rejections(void)
{
    uint8_t bad[sizeof(pkg_report)];
    memcpy(bad, pkg_report, sizeof(bad));
    const size_t terminator = 8u + bad[7];
    bad[terminator] = 1;
    CHECK(!install(&vm, &panel, bad, sizeof(bad)));
    bad[terminator] = 0;
    bad[8] = 0;
    CHECK(!install(&vm, &panel, bad, sizeof(bad)));
    bad[8] = 0x80;
    CHECK(!install(&vm, &panel, bad, sizeof(bad)));
    memcpy(bad, pkg_report, sizeof(bad));
    CHECK(!install(&vm, &panel, bad, terminator));
    bad[4] += 1;
    CHECK(!install(&vm, &panel, bad, sizeof(bad)));
    memcpy(bad, pkg_report, sizeof(bad));
    bad[5] = MAX_LITERALS + 1;
    CHECK(!install(&vm, &panel, bad, sizeof(bad)));
    memcpy(bad, pkg_report, sizeof(bad));
#if PLAN
    size_t token = 7;
    for (unsigned i = 0; i < bad[5]; ++i) token += 2u + bad[token];
    bad[token] = bad[5]; /* first nonexistent literal */
    CHECK(!install(&vm, &panel, bad, sizeof(bad)));
    bad[token] = 255;
    CHECK(!install(&vm, &panel, bad, sizeof(bad)));
    memcpy(bad, pkg_report, sizeof(bad));
#endif
    bad[sizeof(bad) - 1] = 255; /* corrupt the inner program */
    CHECK(!install(&vm, &panel, bad, sizeof(bad)));
    CHECK(panel.pool.image == pkg_replacement);
    CHECK(matches(42, true, "Room: 42%"));
    return 0;
}

int main(void)
{
    const struct bvm_native_authority *banks[2][BINDING_SLOTS];
    uint32_t stack[STACK_CELLS], data[DATA_CELLS];
    uint8_t scratch[VERIFIER_SCRATCH_BYTES];
    const struct bvm_vm_config config = {
        .interface_id = INTERFACE_ID, .signature = {1, 1, words},
        .natives = natives, .native_count = sizeof(natives) / sizeof(natives[0]),
        .stack = stack, .stack_capacity = STACK_CELLS, .data = data, .data_capacity = DATA_CELLS,
        .bindings = {banks[0], banks[1]}, .binding_capacity = BINDING_SLOTS,
        .scratch = scratch, .scratch_size = sizeof(scratch),
        .fuel_ceiling = FUEL, .package_limit = 512,
    };
    CHECK(bvm_vm_init(&vm, &config, NULL).status == BVM_OK);
#ifndef CORTEX_M3
    CHECK(compare_libc() == 0);
#endif
    LOAD(report);
    CHECK(matches(0, true, "Temperature: 0 C"));
    CHECK(matches((uint32_t)-25, true, "Temperature: -25 C"));
    CHECK(matches(12345678, true, "Temperature: 12345678 C"));
    CHECK(matches(123456789, false, "Temperature: 123456789 "));
    CHECK(matches((uint32_t)INT32_MIN, false, "Temperature: -214748364"));
    CHECK(matches(1, true, "Temperature: 1 C"));
    LOAD(empty);
    CHECK(matches(0, true, ""));
    LOAD(repeated);
    CHECK(panel.pool.count == 3 && matches(UINT32_MAX, true, "OK/OK: ffffffff"));
    LOAD(replacement);
    CHECK(matches(UINT32_MAX, true, "Room: 4294967295%"));
    struct label invalid;
    memset(invalid.bytes, 'x', sizeof(invalid.bytes)); /* no NUL within the bound */
    CHECK(run(42, &invalid, BVM_ERR_NATIVE_FAULT, false));
    invalid = (struct label){"\xc2\xb0"};
    CHECK(run(42, &invalid, BVM_ERR_NATIVE_FAULT, false));
    CHECK(run(42, NULL, BVM_ERR_NATIVE_FAULT, false)); /* no stale label */
    CHECK(check_rejections() == 0);
    printf("PASS %s: %s; panel=%u authority=%u bindings=%u scratch=%u stack+data=%u\n",
           PLAN ? "plan" : "append", panel.message, (unsigned)sizeof(panel),
           (unsigned)sizeof(natives), (unsigned)sizeof(banks), (unsigned)sizeof(scratch),
           (unsigned)(sizeof(stack) + sizeof(data)));
#ifndef CORTEX_M3
    const uint32_t iterations = 200000;
    const clock_t start = clock();
    for (uint32_t i = 0; i < iterations; ++i) {
        CHECK(run(i, &room, BVM_OK, true));
    }
    const clock_t end = clock();
    CHECK(start != (clock_t)-1 && end > start);
    printf("%.1f\n", (double)(end - start) * 1e9 / CLOCKS_PER_SEC / iterations);
#endif
    CHECK(bvm_vm_deinit(&vm) == BVM_OK);
    return 0;
}
