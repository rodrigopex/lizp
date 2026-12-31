#include "board_api.h"
#include "bvm_machine_ascii_sample.h"
#include "lz_vms.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if PLANNED
#include "bvm_vm_atomic.h"
static unsigned char scratch[BVM_MACHINE_ASCII_SAMPLE_SHARED_SCRATCH_BYTES];
static atomic_flag lock = ATOMIC_FLAG_INIT;
static const struct bvm_vm_workspace workspace = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(scratch, lock);
#endif

#define MACHINE LZ_VM_GET(ascii_sample)
#define CHECK(test) do { if (!(test)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #test); exit(EXIT_FAILURE); \
} } while (0)

static char shown[4][32];
static size_t display_count, adjustment_count;

void sample_adjust(void *user, struct calibration *calibration)
{
    (void)user;
    CHECK(calibration->gain == 37);
    calibration->gain = 42;
    ++adjustment_count;
}

int sample_check(struct bvm_native_stack *frame, void *user)
{
    (void)user;
    uint32_t fail;
    return bvm_native_pop(frame, &fail) && fail == 0u ? 0 : -1;
}

void sample_display(void *user, const char *text)
{
    (void)user;
    CHECK(display_count < 4u && strlen(text) < sizeof(shown[0]));
    strcpy(shown[display_count++], text); /* Copy now; do not retain the view. */
    printf("display: [%s]\n", text);
}

int sample_display_frame(struct bvm_native_stack *frame, void *user)
{
    const char *text = bvm_native_read_text(frame);
    if (text == NULL) {
        return -1;
    }
    sample_display(user, text);
    return 0;
}

static uint32_t invoke(int32_t number, bool fail, enum bvm_status expected)
{
    const struct reading reading = {.calibration = {37}, .value = number};
    uint32_t result = UINT32_MAX;
    display_count = 0u;
    CHECK(bvm_machine_ascii_sample_invoke(BVM_CALL_THREAD, &reading, fail, &result) == expected);
    CHECK(reading.calibration.gain == 37 && ascii_storage_clean(MACHINE));
    return result;
}

static struct bvm_behavior_image read_image(const char *path)
{
    FILE *file = fopen(path, "rb");
    CHECK(file != NULL && fseek(file, 0, SEEK_END) == 0);
    const long end = ftell(file);
    CHECK(end >= 0 && fseek(file, 0, SEEK_SET) == 0);
    const size_t size = (size_t)end;
    uint8_t *bytes = malloc(size != 0u ? size : 1u);
    CHECK(bytes != NULL && fread(bytes, 1, size, file) == size && fclose(file) == 0);
    return (struct bvm_behavior_image){bytes, size};
}

static void report_replacement(int32_t input, const char *message, uint32_t count)
{
    CHECK(invoke(input, false, BVM_OK) == count);
    CHECK(display_count == 4 && strcmp(shown[0], message) == 0 &&
          shown[1][0] == '\0' && shown[2][0] == '\0' && strcmp(shown[3], "Done") == 0);
}

int main(int argc, char **argv)
{
#if PLANNED
    CHECK(bvm_init_with_workspace(MACHINE, &workspace).status == BVM_OK);
#else
    CHECK(bvm_init(MACHINE).status == BVM_OK);
#endif
    CHECK(ascii_storage_clean(MACHINE));
    CHECK(invoke(0, false, BVM_OK) == 1);
    CHECK(display_count == 1 && strcmp(shown[0], "Initial 1") == 0);
    if (argc == 1) {
        return EXIT_SUCCESS;
    }
    if (argc == 3 && strcmp(argv[1], "--admit") == 0) {
        const struct bvm_behavior_image vector = read_image(argv[2]);
        const struct bvm_vm_load_result load = bvm_vm_load(MACHINE, &vector);
        CHECK(load.status == BVM_OK);
        CHECK(bvm_vm_deinit(MACHINE) == BVM_OK);
        free((void *)vector.bytes);
        return EXIT_SUCCESS;
    }
    const struct bvm_behavior_image replacement = read_image(argv[1]);
    CHECK(bvm_vm_load(MACHINE, &replacement).status == BVM_OK);
    report_replacement(INT32_MIN, "4294967295:-2147483648~", 1);
    CHECK(invoke(0, true, BVM_ERR_NATIVE_FAULT) == UINT32_MAX);
    CHECK(display_count == 0 && adjustment_count == 2);
    CHECK((argc - 2) % 2 == 0);
    for (int i = 2; i < argc; i += 2) {
        const struct bvm_behavior_image candidate = read_image(argv[i + 1]);
        const struct bvm_vm_load_result load = bvm_vm_load(MACHINE, &candidate);
        if (load.status != BVM_ERR_ADMISSION || load.admission != (enum bvm_package_admission)atoi(argv[i])) {
            fprintf(stderr, "%s: status %d admission %d expected %s\n",
                    argv[i + 1], load.status, load.admission, argv[i]);
            return EXIT_FAILURE;
        }
        free((void *)candidate.bytes);
    }
    report_replacement(INT32_MAX, "4294967295:2147483647~", 3);
    CHECK(adjustment_count == 3);
    CHECK(bvm_vm_deinit(MACHINE) == BVM_OK);
#if !PLANNED
    CHECK(ascii_authority_checks(MACHINE, &replacement));
#endif
    free((void *)replacement.bytes);
    return EXIT_SUCCESS;
}
