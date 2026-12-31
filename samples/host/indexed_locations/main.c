#include "board_api.h"
#include "bvm_machine_indexed_sample.h"
#include "lz_vms.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if PLANNED
#include "bvm_vm_atomic.h"
static unsigned char scratch[BVM_MACHINE_INDEXED_SAMPLE_SHARED_SCRATCH_BYTES];
static atomic_flag lock = ATOMIC_FLAG_INIT;
static const struct bvm_vm_workspace workspace = BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(scratch, lock);
#endif

#define MACHINE LZ_VM_GET(indexed_sample)
#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #expr); exit(EXIT_FAILURE); \
} } while (0)

static char effects[8];
static size_t effect_count;

static void note(char effect)
{
    CHECK(effect_count < sizeof(effects) - 1u);
    effects[effect_count++] = effect;
    effects[effect_count] = '\0';
}

static void expect_effects(const char *expected)
{
    CHECK(strcmp(effects, expected) == 0);
    effect_count = 0u;
    effects[0] = '\0';
}

uint32_t board_index(void *user, uint32_t value)
{
    (void)user;
    note('I');
    return value;
}

uint32_t board_value(void *user, uint32_t value)
{
    (void)user;
    note('V');
    return value;
}

uint32_t board_apply(void *user, const struct channel *source, uint32_t limit, struct channel *destination)
{
    (void)user;
    note('A');
    CHECK(source != destination && destination->duty == source->duty);
    destination->applied = source->duty < limit ? source->duty : limit;
    return destination->applied;
}

static struct bvm_behavior_image read_image(const char *path, uint8_t *bytes, size_t capacity)
{
    FILE *file = fopen(path, "rb");
    CHECK(file != NULL);
    const size_t size = fread(bytes, 1, capacity, file);
    CHECK(!ferror(file) && size < capacity);
    CHECK(fclose(file) == 0);
    return (struct bvm_behavior_image){bytes, size};
}

static uint32_t invoke(const struct sensor *source, struct sensor *destination,
                       uint32_t from, uint32_t to, uint32_t value, bool records,
                       enum bvm_status expected, const char *events)
{
    uint32_t result = UINT32_MAX;
    CHECK(bvm_machine_indexed_sample_invoke(BVM_CALL_THREAD, source, destination, from, to,
                                             value, records, &result) == expected);
    expect_effects(events);
    CHECK(expected == BVM_OK || result == UINT32_MAX);
    return result;
}

int main(int argc, char **argv)
{
    CHECK(argc >= 2 && argc % 2 == 0);
    static uint8_t update[4096], candidate[4096];
    const struct bvm_behavior_image replacement = read_image(argv[1], update, sizeof(update));
    const struct sensor first = {
        .history = {4, 5, 6, 7},
        .channels = {{.duty = 19}, {.duty = 37}, {.duty = UINT16_MAX}},
    };
    const struct sensor second = {.channels = {{.duty = 8}}};
    struct sensor destination = {
        .history = {31, 32, 33, 34}, .commands = {41, 42, 43, 44},
        .channels = {{.duty = 10}, {.duty = 11, .limit = 25, .enabled = true}, {.duty = 12}},
    };
    struct sensor other = {0};
#if PLANNED
    CHECK(bvm_init_with_workspace(MACHINE, &workspace).status == BVM_OK);
#else
    CHECK(bvm_init(MACHINE).status == BVM_OK);
#endif
    CHECK(invoke(&first, &destination, 0, 0, 0, false, BVM_OK, "") == 11);
    CHECK(bvm_vm_load(MACHINE, &replacement).status == BVM_OK);

    uint32_t calls = 100;
    for (uint32_t i = 0; i < 4u; ++i) {
        ++calls;
        CHECK(invoke(&first, &destination, i, i, UINT16_MAX - i, false, BVM_OK, "IIV") == calls + 65539);
        CHECK(destination.commands[i] == UINT16_MAX - i && destination.history[i] == UINT16_MAX - i);
        if (i < 3u) {
            CHECK(destination.commands[i + 1u] == 42u + i && destination.history[i + 1u] == 32u + i);
        }
    }
    CHECK(invoke(&first, &destination, 4, 0, 1, false, BVM_ERR_LOCATION_RANGE, "I") == UINT32_MAX);
    CHECK(invoke(&first, &destination, 0, UINT32_MAX, 1, false,
                 BVM_ERR_LOCATION_RANGE, "II") == UINT32_MAX);
    CHECK(invoke(&first, &destination, 0, UINT32_C(65536), 1, false,
                 BVM_ERR_LOCATION_RANGE, "II") == UINT32_MAX);
    CHECK(destination.commands[0] == UINT16_MAX && destination.history[0] == UINT16_MAX);
    CHECK(invoke(&first, &destination, 3, 3, 65536, false,
                 BVM_ERR_LOCATION_RANGE, "IIV") == UINT32_MAX);
    calls += 4;
    CHECK(destination.commands[3] == UINT16_MAX - 3u && destination.history[3] == UINT16_MAX - 3u);

    ++calls;
    CHECK(invoke(&first, &destination, 1, 1, 0, true, BVM_OK, "IIA") == calls + 25);
    CHECK(destination.channels[1].duty == 37 && destination.channels[1].applied == 25);
    CHECK(invoke(&first, &destination, 0, 3, 1, true, BVM_ERR_LOCATION_RANGE, "II") == UINT32_MAX);
    ++calls;
    CHECK(destination.channels[0].duty == 10 && destination.channels[2].duty == 12);
    ++calls;
    CHECK(invoke(&first, &destination, 0, 2, 1, true, BVM_OK, "II") == calls);
    CHECK(destination.channels[2].duty == 12);
    ++calls;
    CHECK(invoke(&first, &destination, 2, 2, 0, true, BVM_OK, "II") == calls + UINT16_MAX);
    CHECK(destination.channels[2].duty == UINT16_MAX && destination.channels[2].applied == 0);
    ++calls;
    CHECK(invoke(&second, &other, 0, 0, 0, true, BVM_OK, "II") == calls + 8);
    CHECK(other.channels[0].duty == 8 && first.channels[0].duty == 19);
    (void)invoke(&destination, &destination, 0, 0, 0, true, BVM_ERR_LOAN_OVERLAP, "");

    for (int i = 2; i < argc; i += 2) {
        const struct bvm_behavior_image image = read_image(argv[i + 1], candidate, sizeof(candidate));
        const struct bvm_vm_load_result rejected = bvm_vm_load(MACHINE, &image);
        if (rejected.status != BVM_ERR_ADMISSION || (int)rejected.admission != atoi(argv[i])) {
            fprintf(stderr, "%s: expected admission %s, got %d/%d\n",
                    argv[i + 1], argv[i], rejected.status, rejected.admission);
            return EXIT_FAILURE;
        }
        ++calls;
        CHECK(invoke(&second, &other, 0, 0, 0, true, BVM_OK, "II") == calls + 8);
    }
    CHECK(bvm_vm_deinit(MACHINE) == BVM_OK);
    CHECK(destination.channels[1].applied == 25 && other.channels[0].duty == 8);
    printf("array offset=%zu stride=%zu duty offset=%zu\n", offsetof(struct sensor, channels),
           sizeof(struct channel), offsetof(struct channel, duty));
    return 0;
}
