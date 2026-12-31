#include "bvm_vm.h"
#include "board_api.h"

#include <string.h>

static bool bytes_are(const struct bvm_text_config *text, char value)
{
    for (size_t i = 0; i < text->capacity; ++i) {
        if (text->bytes[i] != value) {
            return false;
        }
    }
    return true;
}

bool ascii_storage_clean(const struct bvm_vm *vm)
{
    /* White-box assertion, called only outside invocation. Check the actual
     * private bytes and owning copy, not just visibility on the next ENTER. */
    const struct bvm_location_config *locations = vm->private_config->locations;
    if (!bytes_are(locations->text, '\0')) {
        return false;
    }
    for (size_t i = 0; i < locations->lifetimes->register_count; ++i) {
        const struct calibration *value = locations->lifetimes->registers[i].object;
        if (value->gain != 0u) {
            return false;
        }
    }
    return true;
}

static bool rejected(struct bvm_vm_config *config, const struct bvm_behavior_image *image,
                     enum bvm_package_admission expected)
{
    struct bvm_vm vm = {0};
    const struct bvm_vm_load_result load = bvm_vm_init_indexed(&vm, config, image);
    return load.status == BVM_ERR_ADMISSION && load.admission == expected &&
           bvm_vm_deinit(&vm) == BVM_OK;
}

bool ascii_authority_checks(const struct bvm_vm *vm, const struct bvm_behavior_image *image)
{
    /* The sample is deinitialized; borrow its fixed storage serially rather
     * than duplicate the backing or replace immutable generated descriptors. */
    struct bvm_vm_config config = *vm->private_provision->config;
    struct bvm_location_config locations = *config.locations;
    const struct bvm_text_config *original = locations.text;
    struct bvm_text_config text = *original;
    config.locations = &locations;
    locations.text = NULL;
    if (!rejected(&config, image, BVM_PACKAGE_CAPABILITY)) {
        return false;
    }
    locations.text = &text;
    text.native_count = 0;
    if (!rejected(&config, image, BVM_PACKAGE_CAPABILITY)) {
        return false;
    }
    text = *original;
    text.scope_capacity = 1;
    memset(text.bytes, 'x', text.capacity);
    if (!rejected(&config, image, BVM_PACKAGE_LIFETIME) || !bytes_are(&text, 'x')) {
        return false;
    }
    struct bvm_vm caller = {0};
    const struct bvm_behavior_image overlap = {(const uint8_t *)text.bytes, text.capacity};
    const struct bvm_vm_load_result load = bvm_vm_init_indexed(&caller, &config, NULL);
    if (load.status != BVM_OK || bvm_vm_load(&caller, &overlap).status != BVM_ERR_ARGUMENT ||
        bvm_vm_deinit(&caller) != BVM_OK || !bytes_are(&text, 'x')) {
        return false;
    }
    /* Make enough scopes available again; activation clears the sentinel
     * bytes, and installed deinit clears them even without an invocation. */
    text = *original;
    if (bvm_vm_init_indexed(&caller, &config, image).status != BVM_OK ||
        !ascii_storage_clean(&caller)) {
        return false;
    }
    memset(text.bytes, 'x', text.capacity);
    if (bvm_vm_deinit(&caller) != BVM_OK || !bytes_are(&text, '\0')) {
        return false;
    }
    text.bytes = (char *)config.scratch;
    return bvm_vm_init_indexed(&caller, &config, NULL).status == BVM_ERR_ARGUMENT;
}
