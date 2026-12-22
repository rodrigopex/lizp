#include "lizp_generated.h"

#include <stddef.h>
#include <stdint.h>
#include <zephyr/device.h>
#include <zephyr/devicetree.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/kernel.h>

#define TELEMETRY LZ_FEAT_LABEL(telemetry)
#define LOGGING LZ_FEAT_LABEL(diagnostics)

_Static_assert(LZ_FEAT_EXISTS(TELEMETRY) && LZ_FEAT_IS_ENABLED(TELEMETRY),
               "telemetry must be enabled by static configuration");
_Static_assert(LZ_FEAT_PROP(TELEMETRY, slots) == 8UL,
               "telemetry slot count changed");
_Static_assert(LZ_FEAT_CONST(TELEMETRY, storage_bytes) == 256UL,
               "telemetry storage calculation changed");
_Static_assert(LZ_FEAT_IS_ENABLED(LOGGING) == LZ_CONST(log_enabled),
               "conditional logging composition mismatch");
#if LZ_CONST(log_enabled)
_Static_assert(LZ_CONST(application_memory) ==
                   LZ_FEAT_CONST(TELEMETRY, storage_bytes) +
                       LZ_FEAT_CONST(LOGGING, storage_bytes),
               "Lizp aggregate must match its selected features");
#else
_Static_assert(LZ_CONST(application_memory) ==
                   LZ_FEAT_CONST(TELEMETRY, storage_bytes),
               "Lizp aggregate must match its selected features");
#endif

static volatile uint8_t
    telemetry_storage[LZ_FEAT_CONST(TELEMETRY, storage_bytes)];

#if LZ_FEAT_IS_ENABLED(LOGGING)
static volatile uint8_t
    diagnostics_storage[LZ_FEAT_CONST(LOGGING, storage_bytes)];
#endif

static size_t actual_storage_bytes(void)
{
    size_t total = sizeof telemetry_storage;
#if LZ_FEAT_IS_ENABLED(LOGGING)
    total += sizeof diagnostics_storage;
#endif
    return total;
}

static void write_console(const char *text)
{
    const struct device *console = DEVICE_DT_GET(DT_CHOSEN(zephyr_console));

    while (*text != '\0') {
        uart_poll_out(console, (unsigned char)*text);
        ++text;
    }
}

int main(void)
{
    const unsigned long calculated = LZ_CONST(application_memory);
    const size_t actual = actual_storage_bytes();
    const struct device *console = DEVICE_DT_GET(DT_CHOSEN(zephyr_console));

    if (!device_is_ready(console)) {
        return 1;
    }
    telemetry_storage[0] = UINT8_C(0x5a);
#if LZ_FEAT_IS_ENABLED(LOGGING)
    diagnostics_storage[0] = UINT8_C(0xa5);
    if (&telemetry_storage[0] == &diagnostics_storage[0] ||
        diagnostics_storage[0] != UINT8_C(0xa5)) {
        write_console("LIZP_STATIC_SAMPLE_FAILURE: storage is not independent\n");
        return 1;
    }
#endif
    if (actual != calculated || telemetry_storage[0] != UINT8_C(0x5a)) {
        write_console("LIZP_STATIC_SAMPLE_FAILURE: calculated/actual mismatch\n");
        return 1;
    }

    write_console("LIZP_STATIC_SAMPLE_SUCCESS\n");
    return 0;
}
