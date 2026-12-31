#include "board_api.h"
#include "bvm_machine_monitoring.h"
#include "bvm_vm_atomic.h"
#include "lz_vms.h"

#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MACHINE LZ_VM_GET(monitoring)
#define CHECK(test) do { \
    if (!(test)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #test); exit(EXIT_FAILURE); } \
} while (0)

/* Both builds use the same generated code and public contract. These checks
 * ensure the compiler actually sees different layouts for both types. */
#if MONITOR_LAYOUT_B
_Static_assert(offsetof(struct sensor_sample, calibration) == 0, "revised sample layout");
_Static_assert(offsetof(struct calibration, gain) > 0, "revised gain offset");
#else
_Static_assert(offsetof(struct sensor_sample, calibration) > 0, "original sample layout");
_Static_assert(offsetof(struct calibration, gain) == 0, "original gain offset");
#endif

static unsigned char scratch[BVM_MACHINE_MONITORING_SHARED_SCRATCH_BYTES];
static atomic_flag workspace_lock = ATOMIC_FLAG_INIT;
static const struct bvm_vm_workspace workspace = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(scratch, workspace_lock);

/* Synchronous application-owned sinks. No VM view is retained. */
static char displayed[32];
static unsigned calibrations, alarms, displays;

void monitor_calibrate(void *user, struct calibration *value)
{
    (void)user;
    CHECK(value->gain == 7u);
    value->gain = 8u;
    ++calibrations;
}

void monitor_alarm(void *user, const struct calibration *value)
{
    (void)user;
    CHECK(value->gain == 8u);
#if MONITOR_LAYOUT_B
    CHECK(value->board_revision == 23u); /* The reviewed C value includes private members. */
#endif
    ++alarms;
}

void monitor_display(void *user, const char *message)
{
    (void)user;
    const size_t length = strlen(message);
    CHECK(length < sizeof(displayed));
    memcpy(displayed, message, length + 1u);
    ++displays;
}

static void expect_sample(const char *step, bool valid, int32_t temperature, uint32_t count,
                          bool calibrate, bool alarm, bool display, const char *text)
{
    struct sensor_sample sample = {
        .valid = valid, .temperature = temperature,
        .calibration = {
            .gain = 7u,
#if MONITOR_LAYOUT_B
            .board_revision = 23u,
#endif
        },
    };
    const unsigned before_calibrations = calibrations, before_alarms = alarms, before_displays = displays;
    uint32_t result = UINT32_MAX;
    CHECK(bvm_machine_monitoring_invoke(BVM_CALL_THREAD, &sample, &result) == BVM_OK);
    CHECK(result == count && calibrations == before_calibrations + (unsigned)calibrate &&
          alarms == before_alarms + (unsigned)alarm && displays == before_displays + (unsigned)display);
    CHECK(strcmp(displayed, text) == 0);
    CHECK(sample.valid == valid && sample.temperature == temperature && sample.calibration.gain == 7u);
#if MONITOR_LAYOUT_B
    CHECK(sample.calibration.board_revision == 23u);
#endif
    printf("%s: count=%lu calibrated=%d alarm=%d display=%d [%s]\n",
           step, (unsigned long)result, calibrate, alarm, display, displayed);
}

/* Host-only file input, not a device update protocol. The bytes are kept
 * immutable from successful admission through restore/deinit. The rejected
 * candidate never acquires that loan, so we may reuse its storage. */
static struct bvm_behavior_image read_image(const char *path)
{
    static uint8_t bytes[1024];
    FILE *file = fopen(path, "rb");
    CHECK(file != NULL);
    const size_t length = fread(bytes, 1, sizeof(bytes), file);
    CHECK(length < sizeof(bytes) || fgetc(file) == EOF);
    CHECK(!ferror(file));
    CHECK(fclose(file) == 0);
    return (struct bvm_behavior_image){bytes, length};
}

int main(int argc, char **argv)
{
    if (argc != 1 && argc != 3 && argc != 5) {
        fprintf(stderr, "usage: %s [update.bvmp rejected.bvmp [factory-max.bvmp update-max.bvmp]]\n", argv[0]);
        return EXIT_FAILURE;
    }
    CHECK(bvm_init_with_workspace(MACHINE, &workspace).status == BVM_OK);
    expect_sample("factory invalid", false, 91, 0, false, false, false, "");
    expect_sample("factory signed cold", true, INT32_MIN, 0, true, false, false, "");
    expect_sample("factory threshold", true, 80, 0, true, false, false, "");
    expect_sample("factory hot", true, 91, 1, true, true, true, "Alarm 1: 91 C");

    if (argc >= 3) {
        const struct bvm_behavior_image rejected = read_image(argv[2]);
        const struct bvm_vm_load_result bad = bvm_vm_load(MACHINE, &rejected);
        CHECK(bad.status == BVM_ERR_ADMISSION && bad.admission == BVM_PACKAGE_INTERFACE);
        CHECK(calibrations == 3u && alarms == 1u && displays == 1u && strcmp(displayed, "Alarm 1: 91 C") == 0);
        expect_sample("after rejection", true, 91, 2, true, true, true, "Alarm 2: 91 C");

        const struct bvm_behavior_image update = read_image(argv[1]);
        CHECK(bvm_vm_load(MACHINE, &update).status == BVM_OK);
        expect_sample("update threshold", true, 60, 10, false, false, false, "Alarm 2: 91 C");
        expect_sample("update invalid", false, 91, 10, false, false, false, "Alarm 2: 91 C");
        expect_sample("update hot", true, 61, 11, true, true, true, "Early 11: 61 C");
        expect_sample("update overflow", true, INT32_MAX, 12, true, true, false, "Early 11: 61 C");

        const struct bvm_vm_transition restore = bvm_vm_restore(MACHINE);
        CHECK(restore.load.status == BVM_OK && restore.outcome == BVM_VM_INSTALLED);
        expect_sample("restored cold", true, 61, 0, true, false, false, "Early 11: 61 C");
        expect_sample("restored hot", true, 81, 1, true, true, true, "Alarm 1: 81 C");
        expect_sample("factory overflow", true, 100, 2, true, true, false, "Alarm 1: 81 C");
    }
    for (int i = 3; i < argc; ++i) {
        const struct bvm_behavior_image near_max = read_image(argv[i]);
        CHECK(bvm_vm_load(MACHINE, &near_max).status == BVM_OK);
        expect_sample("last increment", true, 81, UINT32_MAX, true, true, false, "Alarm 1: 81 C");
        expect_sample("saturated", true, 81, UINT32_MAX, true, true, false, "Alarm 1: 81 C");
        /* Release the image loan before read_image reuses its file buffer. */
        CHECK(bvm_vm_restore(MACHINE).outcome == BVM_VM_INSTALLED);
    }
    CHECK(bvm_vm_deinit(MACHINE) == BVM_OK);
    return EXIT_SUCCESS;
}
