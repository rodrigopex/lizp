#include "lizp.h"
#ifndef SIZE_CONTROL
#include "vectors.h"
#endif
#include <math.h>
#include <stdio.h>

bool check_typed_frame(void);
#ifdef DIRECT_SLOTS
bool check_tight_slots(void);
#endif

#ifdef TARGET_ARM
/* QEMU's generic loader stages a length-prefixed replacement after link. */
extern const uint8_t mailbox[514];
#endif

#define CHECK(test) do { if (!(test)) { printf("FAIL line %d\n", __LINE__); return 1; } } while (0)

int main(void)
{
#ifdef ENABLE_FPU
    *(volatile uint32_t *)0xe000ed88u |= 0xfu << 20;
    __asm__ volatile("dsb\nisb" ::: "memory");
#endif
    lz_vm *vm = LZ_VM_GET(calibration_vm);
    float voltage = -1.0f;
    CHECK(LZ_VM_RUN(calibration_vm, 1, 1.0f, 0.0f, &voltage) == LZ_ERR_ARGUMENT && voltage == -1.0f);
    CHECK(lz_vm_init(vm).status == LZ_OK);
    CHECK(lz_vm_init(LZ_VM_GET(limiter)).status == LZ_OK);
    CHECK(lz_vm_init(LZ_VM_GET(check)).status == LZ_OK);
#ifndef SIZE_CONTROL
    CHECK(check_typed_frame());
#ifdef DIRECT_SLOTS
    CHECK(check_tight_slots());
#endif
#endif
    CHECK(LZ_VM_RUN(calibration_vm, 2048, 0.000805664f, 0.0f, &voltage) == LZ_OK);
    CHECK(voltage == 0x1.a66664p0f);
    CHECK(LZ_VM_RUN(calibration_vm, UINT16_MAX, 1.0f, -1.0f, &voltage) == LZ_OK && voltage == 65534.0f);
    CHECK(LZ_VM_RUN(calibration_vm, 1, NAN, 0.0f, &voltage) == LZ_OK && isnan(voltage));
    CHECK(LZ_VM_RUN(calibration_vm, 1, 2.0f, 3.0f, NULL) == LZ_ERR_ARGUMENT);
    uint16_t narrowed = 0;
    CHECK(LZ_VM_RUN(limiter, 65535u, &narrowed) == LZ_OK && narrowed == 65535u);
    CHECK(LZ_VM_RUN(limiter, 65536u, &narrowed) == LZ_ERR_FAULT && narrowed == 65535u);
    CHECK(LZ_VM_RUN(limiter, 0u, &narrowed) == LZ_OK && narrowed == 0);
    CHECK(LZ_VM_RUN(check, true, -1) == LZ_ERR_FAULT);
    CHECK(LZ_VM_RUN(check, false, INT32_MIN) == LZ_OK);
    CHECK(LZ_VM_RUN(check, true, 0) == LZ_OK);
#ifndef SIZE_CONTROL
    for (size_t i = 0; i < sizeof(negative) / sizeof(negative[0]); ++i) {
        const lz_load_result r = lz_vm_load(vm, &negative[i].image);
        if (r.status != LZ_ERR_ADMISSION || r.admission != negative[i].reason) {
            printf("FAIL %s status=%d reason=%d\n", negative[i].name, r.status, r.admission);
            return 1;
        }
        CHECK(LZ_VM_RUN(calibration_vm, 10, 2.0f, 3.0f, &voltage) == LZ_OK && voltage == 23.0f);
    }
#endif
#ifdef TARGET_ARM
    size_t size = (size_t)mailbox[0] | (size_t)mailbox[1] << 8;
    CHECK(size > 0 && size <= sizeof(mailbox) - 2);
    const lz_behavior replacement = {mailbox + 2, size};
#else
    const lz_behavior replacement = {alternative, sizeof(alternative)};
#endif
    CHECK(lz_vm_load(vm, &replacement).status == LZ_OK);
    CHECK(LZ_VM_RUN(calibration_vm, 10, 2.0f, 3.0f, &voltage) == LZ_OK && voltage == 26.0f);
#ifdef SIZE_CONTROL
    puts("PASS typed size control");
#else
    printf("PASS typed calibration 23 -> 26; rejected=%u vm=%u\n",
           (unsigned)(sizeof(negative) / sizeof(negative[0])), (unsigned)sizeof(*vm));
#endif
    return 0;
}
