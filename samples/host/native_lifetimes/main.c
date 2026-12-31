#include "board_api.h"
#include "bvm_machine_owned_sample.h"
#include "lz_vms.h"

#include <stdio.h>
#include <stdlib.h>

#define CHECK(x) do { if (!(x)) { \
    fprintf(stderr, "native lifetime check failed at %d: %s\n", __LINE__, #x); \
    exit(EXIT_FAILURE); \
} } while (0)

static unsigned int defaults;

uint32_t board_adjust(void *user, struct calibration *temporary, uint32_t delta,
                       const struct calibration *source)
{
    (void)user;
    CHECK(temporary != source && temporary->limit == source->limit);
    CHECK(temporary->board_value == source->board_value);
    CHECK(bvm_vm_deinit(LZ_VM_GET(owned_sample)) == BVM_ERR_BUSY);
    temporary->limit = (uint16_t)((uint32_t)temporary->limit + delta);
    return temporary->limit;
}

uint32_t board_inspect(void *user, const struct calibration *value)
{
    (void)user;
    if (value->limit == 0) {
        CHECK(value->board_value == 0);
    }
    return value->limit;
}

uint32_t board_default(void *user, uint32_t value)
{
    (void)user;
    ++defaults;
    return value;
}

static struct bvm_behavior_image read_image(const char *path, uint8_t *bytes, size_t capacity)
{
    FILE *file = fopen(path, "rb");
    CHECK(file != NULL);
    const size_t size = fread(bytes, 1u, capacity, file);
    CHECK(feof(file) && !ferror(file));
    CHECK(fclose(file) == 0);
    return (struct bvm_behavior_image){bytes, size};
}

#ifdef BVM_TEST_LIFETIME_WITNESSES
void test_native_lifetime_witnesses(const struct bvm_behavior_image *image,
                                    const struct bvm_behavior_image *reject);
#endif

int main(int argc, char **argv)
{
    int first_negative = 2;
#ifdef BVM_TEST_LIFETIME_WITNESSES
    CHECK(argc >= 4);
    uint8_t probe_bytes[512], late_bytes[512];
    const struct bvm_behavior_image probe = read_image(argv[2], probe_bytes, sizeof(probe_bytes));
    const struct bvm_behavior_image late = read_image(argv[3], late_bytes, sizeof(late_bytes));
    test_native_lifetime_witnesses(&probe, &late);
    first_negative = 4;
#endif
    CHECK(argc >= first_negative && argc % 2 == 0);
    struct bvm_vm *vm = LZ_VM_GET(owned_sample);
    const struct sample source = {.sequence = 45, .calibration = {7, 813}};
    uint32_t result = 0;
    CHECK(bvm_init(vm).status == BVM_OK);
    CHECK(bvm_machine_owned_sample_invoke(BVM_CALL_THREAD, &source, 2, true, &result) == BVM_OK);
    CHECK(result == 19 && defaults == 0);
    uint8_t replacement[4097], candidate[4097];
    const struct bvm_behavior_image active = read_image(argv[1], replacement, sizeof(replacement));
    CHECK(bvm_vm_load(vm, &active).status == BVM_OK);
    CHECK(bvm_machine_owned_sample_invoke(BVM_CALL_THREAD, &source, 4, false, &result) == BVM_OK);
    CHECK(result == 21 && defaults == 0);
    CHECK(bvm_machine_owned_sample_invoke(BVM_CALL_THREAD, &source, 4, true, &result) == BVM_OK);
    CHECK(result == 37 && defaults == 1);
    result = 999;
    CHECK(bvm_machine_owned_sample_invoke(BVM_CALL_THREAD, &source, 65536, true, &result)
          == BVM_ERR_LOCATION_RANGE);
    CHECK(result == 999 && defaults == 2);
    CHECK(source.sequence == 45 && source.calibration.limit == 7 && source.calibration.board_value == 813);
    unsigned int visits = 23;
    for (int i = first_negative; i < argc; i += 2) {
        const struct bvm_behavior_image image = read_image(argv[i + 1], candidate, sizeof(candidate));
        const struct bvm_vm_load_result load = bvm_vm_load(vm, &image);
        CHECK(load.status == BVM_ERR_ADMISSION && (long)load.admission == strtol(argv[i], NULL, 10));
        CHECK(bvm_machine_owned_sample_invoke(BVM_CALL_THREAD, &source, 4, false, &result) == BVM_OK);
        CHECK(result == ++visits && defaults == 2);
    }
    /* Replace using disjoint bytes, not the still-active borrowed image. */
    const struct bvm_behavior_image reinstall = read_image(argv[1], candidate, sizeof(candidate));
    CHECK(bvm_vm_load(vm, &reinstall).status == BVM_OK);
    CHECK(bvm_machine_owned_sample_invoke(BVM_CALL_THREAD, &source, 4, true, &result) == BVM_OK);
    CHECK(result == 36 && defaults == 3);
    CHECK(bvm_vm_deinit(vm) == BVM_OK);
    return 0;
}
