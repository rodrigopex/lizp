#include "sensor.h"
#include "lz_vms.h"
#include "bindings.h"
#include "packages.h"
#include <stddef.h>
#include <stdio.h>

/* The firmware owns the sample. No package contains its layout or address. */
static struct sensor_sample sample;
_Static_assert(SENSOR_COUNT == EXPECTED_COUNT, "history extent");

#if HAS_VALID
bool read_valid(void *user)
{
    (void)user;
    return sample.valid;
}
#endif

uint32_t read_celsius(void *user, uint32_t raw)
{
    (void)user;
    return raw;
}

uint32_t read_fahrenheit(void *user, uint32_t raw)
{
    (void)user;
    return raw * 9u / 5u + 32u;
}

int32_t read_signed(void *user, uint32_t raw)
{
    (void)user;
    return raw > INT32_MAX ? INT32_MAX : (int32_t)raw;
}

uint32_t read_history(void *user, uint32_t index)
{
    (void)user;
    return index < SENSOR_COUNT ? sample.history[index] : 0u;
}

uint32_t record_history(void *user, uint32_t raw)
{
    (void)user;
    if (raw > UINT16_MAX) return 0;
    sample.history[0] = (uint16_t)raw;
    return raw;
}

uint32_t read_id(void *user)
{
    (void)user;
    return sample.id;
}

#define CHECK(expr) do { if (!(expr)) { printf("FAIL line %d\n", __LINE__); return 1; } } while (0)

int main(void)
{
    struct bvm_vm *vm = LZ_VM_GET(controller);
    CHECK(bvm_init(vm).status == BVM_OK);
    sample.id = 71;
#if HAS_VALID
    sample.valid = true;
#endif
    sample.history[0] = 42;
    bool fallback_active = false;
    /* A small, known-good fallback is already active before each candidate. */
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        const struct trial *t = &cases[i];
        if (!fallback_active) CHECK(bvm_vm_load(vm, &fallback).status == BVM_OK);
        CHECK(bvm_vm_push_u32(vm, 93) == BVM_OK);
        struct bvm_vm_load_result r = bvm_vm_load(vm, &t->image);
        CHECK(r.admission == t->reason);
        fallback_active = r.status == BVM_ERR_ADMISSION;
        if (t->reason == BVM_PACKAGE_ACCEPT) {
            CHECK(r.status == BVM_OK);
            CHECK(bvm_vm_push_u32(vm, t->input) == BVM_OK);
        } else {
            CHECK(r.status == BVM_ERR_ADMISSION);
        }
        CHECK(bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_OK);
        uint32_t result;
        CHECK(bvm_vm_pop_u32(vm, &result) == BVM_OK);
        CHECK(result == (t->reason == BVM_PACKAGE_ACCEPT ? t->expected : 93u));
        CHECK(sample.history[0] == (t->write && r.status == BVM_OK ? 65u : 42u));
        sample.history[0] = 42;
    }
    CHECK(bvm_vm_deinit(vm) == BVM_OK);
#if HAS_VALID
    printf("PASS valid@%u ", (unsigned)offsetof(struct sensor_sample, valid));
#else
    printf("PASS no-valid ");
#endif
    printf("history@%u\n", (unsigned)offsetof(struct sensor_sample, history));
    return 0;
}
