#ifndef BVM_VM_ATOMIC_H
#define BVM_VM_ATOMIC_H

#include "bvm_vm.h"

#include <stdatomic.h>

/* Optional adapter for targets with C11 atomic_flag support. On a target
 * without it, provide a platform lock via struct bvm_vm_workspace instead.
 * The portable core and fixed machines do not depend on C atomics. */
static inline bool bvm_vm_atomic_try_acquire(void *lock)
{
    return !atomic_flag_test_and_set_explicit((atomic_flag *)lock, memory_order_acquire);
}

static inline void bvm_vm_atomic_release(void *lock)
{
    atomic_flag_clear_explicit((atomic_flag *)lock, memory_order_release);
}

#define BVM_VM_ATOMIC_WORKSPACE_INITIALIZER(array, flag) \
    { .bytes = (array), .size = sizeof(array), .lock = &(flag), .lock_size = sizeof(flag), \
      .try_acquire = bvm_vm_atomic_try_acquire, .release = bvm_vm_atomic_release }

#endif
