#include "lizp.h"

lz_vm *peer_vm(void) { return LZ_VM_GET(primary); }
const lz_behavior *peer_image(void) { return LZ_BEHAVIOR_GET(replace); }
