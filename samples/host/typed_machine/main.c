#include "board_api.h"
#include "bvm_machine_typed_monitor.h"
#include "lz_vms.h"

#include <inttypes.h>
#include <stdio.h>

#define CHECK(expr) do { \
    if (!(expr)) { \
        fprintf(stderr, "line %d: %s\n", __LINE__, #expr); \
        return 1; \
    } \
} while (0)

int board_adjust(struct bvm_native_stack *frame, void *user)
{
    uint32_t raw, offset;
    (void)user;
    if (!bvm_native_pop(frame, &raw) || !bvm_native_pop(frame, &offset) || raw == UINT32_MAX) {
        return -1;
    }
    if (raw == 0u) {
        int32_t nested = 7;
        if (bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, true, 0, 1, &nested) != BVM_ERR_BUSY ||
            nested != 7) {
            return -1;
        }
    }
    if (!bvm_native_push(frame, offset + raw)) {
        return -1;
    }
    return raw == UINT32_MAX - 1u ? 0 : 1;
}

static bool read_image(const char *path, uint8_t *bytes, size_t capacity,
                       struct bvm_behavior_image *image)
{
    FILE *file = fopen(path, "rb");
    if (file == NULL) {
        return false;
    }
    const size_t size = fread(bytes, 1u, capacity, file);
    const bool complete = fgetc(file) == EOF && !ferror(file);
    const int closed = fclose(file);
    *image = (struct bvm_behavior_image){bytes, size};
    return complete && closed == 0;
}

int main(int argc, char **argv)
{
    if (argc < 2) {
        fprintf(stderr, "usage: %s replacement.bvmp [rejected.bvmp ...]\n", argv[0]);
        return 1;
    }
    struct bvm_vm *const vm = LZ_VM_GET(typed_monitor);
    int32_t value = 123;
    CHECK(bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, true, 0, 1, &value) == BVM_ERR_ARGUMENT);
    CHECK(bvm_init(vm).status == BVM_OK);

    uint32_t bits = 123u;
    const uint32_t inputs[] = {1u, 2u, 3u};
    const uint32_t noncanonical[] = {2u, 2u, 3u};
    const struct bvm_signature sig = bvm_machine_typed_monitor_signature;
    const uint8_t wrong_arg[] = {BVM_LITERAL_I32, BVM_LITERAL_BOOL, BVM_LITERAL_U32, BVM_LITERAL_I32};
    const uint8_t wrong_result[] = {BVM_LITERAL_BOOL, BVM_LITERAL_I32, BVM_LITERAL_U32, BVM_LITERAL_U32};
    CHECK(bvm_vm_push_u32(vm, 0u) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_pop_u32(vm, &bits) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_invoke(vm, BVM_CALL_OTHER, sig, inputs, &bits) == BVM_ERR_CONTEXT);
    CHECK(bvm_machine_typed_monitor_invoke(BVM_CALL_INLINE, true, 0, 1, &value) == BVM_ERR_CONTEXT);
    CHECK(bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, true, 0, 1, NULL) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, sig, NULL, &bits) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, (struct bvm_signature){3u, 1u, NULL},
                        inputs, &bits) == BVM_ERR_ARGUMENT);
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, (struct bvm_signature){2u, 1u, sig.types},
                        inputs, &bits) == BVM_ERR_INPUT_COUNT);
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, (struct bvm_signature){3u, 0u, sig.types},
                        inputs, &bits) == BVM_ERR_RESULT_TYPE);
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, (struct bvm_signature){3u, 1u, wrong_arg},
                        inputs, &bits) == BVM_ERR_INPUT_TYPE);
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, (struct bvm_signature){3u, 1u, wrong_result},
                        inputs, &bits) == BVM_ERR_RESULT_TYPE);
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, sig, noncanonical, &bits) == BVM_ERR_INPUT_TYPE);
    CHECK(bits == 123u && value == 123);
    CHECK(bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, true, -10, 4, &value) == BVM_OK);
    CHECK(value == -4);
    printf("factory: %" PRId32 "\n", value);
    CHECK(bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, false, -2, 5, &value) == BVM_OK);
    CHECK(value == -2);
    CHECK(bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, true, -10, UINT32_MAX, &value)
          == BVM_ERR_NATIVE_FAULT);
    CHECK(value == -2);
    CHECK(bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, true, -10, UINT32_MAX - 1u, &value)
          == BVM_ERR_NATIVE_EFFECT);
    CHECK(value == -2);
    CHECK(bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, true, -10, 0, &value) == BVM_OK);
    CHECK(value == -4); /* Both faults kept the preceding stores. */

    uint8_t buffer[256];
    struct bvm_behavior_image image;
    uint32_t visits = 6u;
    for (int i = 2; i < argc; ++i) {
        CHECK(read_image(argv[i], buffer, sizeof(buffer), &image));
        const struct bvm_vm_load_result rejected = bvm_vm_load(vm, &image);
        CHECK(rejected.status == BVM_ERR_ADMISSION);
        printf("rejection: %d\n", (int)rejected.admission);
        CHECK(bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, true, -500, 12, &value) == BVM_OK);
        ++visits;
        CHECK(value == bvm_cell_as_i32(visits - 488u)); /* A rejection preserves active state. */
    }

    CHECK(read_image(argv[1], buffer, sizeof(buffer), &image));
    CHECK(bvm_vm_load(vm, &image).status == BVM_OK);
    CHECK(bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, true, -10, 4, &value) == BVM_OK);
    CHECK(value == 96);
    printf("replacement: %" PRId32 "\n", value);
    uint32_t aliased[] = {1u, (uint32_t)-10, 4u};
    CHECK(bvm_vm_invoke(vm, BVM_CALL_THREAD, sig, aliased, &aliased[1]) == BVM_OK);
    CHECK(aliased[1] == 98u);
    CHECK(bvm_vm_deinit(vm) == BVM_OK);
    CHECK(bvm_init(vm).status == BVM_OK);
    CHECK(bvm_machine_typed_monitor_invoke(BVM_CALL_THREAD, true, -10, 4, &value) == BVM_OK);
    CHECK(value == -4);
    CHECK(bvm_vm_deinit(vm) == BVM_OK);
    return 0;
}
