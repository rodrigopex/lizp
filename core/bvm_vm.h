#ifndef BVM_VM_H
#define BVM_VM_H

#include "bvm_package.h"
#include "bvm_locations.h"

/* Borrowed package bytes, not an execution instance or update transport. */
struct bvm_behavior_image {
    const uint8_t *bytes;
    size_t size;
};

/* One immutable, caller-owned group descriptor. bytes is an unsigned char
 * array and lock is a complete initialized lock object, both private to this
 * group. The callbacks must synchronize scratch access across all borrowers,
 * never block, and not call back into BVM or application code. try_acquire
 * returns false on contention without gaining ownership. No invocation takes
 * the loan. The descriptor, lock and scratch must outlive their machines. */
struct bvm_vm_workspace {
    unsigned char *bytes;
    size_t size;
    void *lock;
    size_t lock_size;
    bool (*try_acquire)(void *lock);
    void (*release)(void *lock);
};

/* Both calls require an initialized, non-NULL workspace. A successful
 * try_acquire must be paired with one release by the borrower.
 * Do not call transition APIs while holding a loan and expecting them to succeed. */
bool bvm_vm_workspace_try_acquire(const struct bvm_vm_workspace *workspace);
void bvm_vm_workspace_release(const struct bvm_vm_workspace *workspace);

/* A complete uint32_t array; bytes designates its whole object representation.
 * During admission a loan may write only the idle part of that representation.
 * A zero-cell arena is also valid with both pointers NULL. */
struct bvm_vm_arena {
    uint32_t *cells;
    unsigned char *bytes;
    size_t count;
    size_t shared_minimum;
};

#define BVM_VM_ARENA_INITIALIZER(array, minimum) \
    { .cells = (array), .bytes = (unsigned char *)&(array), \
      .count = sizeof(array) / sizeof(uint32_t), .shared_minimum = (minimum) }

struct bvm_vm_config {
    uint32_t interface_id;
    /* Fixed at provisioning, including for an empty VM. Types are immutable
     * caller-owned bytes, arguments then results, live until deinit. Legacy
     * machines require one u32 input and one u32 result. */
    struct bvm_signature signature;
    /* Sorted, strictly increasing IDs. This is the entire exposed set. */
    const struct bvm_native_authority *natives;
    uint16_t native_count;
    uint16_t fuel_ceiling; /* Nonzero ceiling for the sole body. */
    size_t package_limit;
    uint32_t *stack;
    size_t stack_capacity;
    uint32_t *data;
    size_t data_capacity;
    const struct bvm_native_authority **bindings[2];
    size_t binding_capacity; /* Per bank, not the sum. */
    uint8_t *scratch;
    size_t scratch_size;
    bool sealed;
    /* Opt-in v2 authority, not a generic MAY_BLOCK permission. The trusted
     * platform provisioning validator must check the reviewed wrapper identity
     * and platform qualification before calling init, even without a preload.
     * The resolved descriptor's user must be this exact immutable object. */
    const struct bvm_msleep_config *msleep;
    /* v4–v6; config.signature is the scalar projection of the call. */
    const struct bvm_location_config *locations;
    /* Planned machines only. Stack/data/scratch pointers and scratch_size
     * must be zero; stack/data capacities remain logical ceilings. */
    const struct bvm_vm_arena *arena;
};

struct bvm_vm;
/* Immutable generated provisioning, live for the object's entire lifetime.
 * The identity prevents a copied generated object from borrowing its storage. */
struct bvm_vm_provision {
    struct bvm_vm *object;
    const struct bvm_vm_config *config;
    const struct bvm_behavior_image *initial;
};

/* Caller-allocated, zero-initialized (or generated), noncopyable.
 * Fields are library-owned. */
struct bvm_vm {
    const struct bvm_vm_provision *private_provision;
    const struct bvm_vm *private_self;
    const struct bvm_vm_config *private_config;
    struct bvm_verified_package private_views[2];
    struct bvm_package_instance private_instance;
    struct bvm_behavior_image private_image;
    bool private_input_pending;
    bool private_typed; /* Includes the immutable mode of a generated object. */
    unsigned int private_bank;
    const struct bvm_vm_workspace *private_workspace;
    struct bvm_behavior_image private_preload;
};

struct bvm_vm_load_result {
    enum bvm_status status;
    /* A verifier rejection reason only when status is BVM_ERR_ADMISSION. */
    enum bvm_package_admission admission;
};

enum bvm_vm_outcome {
    BVM_VM_UNCHANGED,
    BVM_VM_INSTALLED,
    BVM_VM_FORCED,
    BVM_VM_RECOVERED,
    BVM_VM_EMPTY,
};

struct bvm_vm_transition {
    struct bvm_vm_load_result load; /* The requested image's result, not recovery's. */
    enum bvm_vm_outcome outcome;
};

/* Caller serializes all operations. Reentry from a native returns BUSY.
 * Config and native descriptors must remain live and unchanged until deinit.
 * The caller provides live, aligned backing with truthful capacities. Backing
 * is private to this VM (scratch may be reused between serialized loads).
 * The VM checks that the writable spans are disjoint from each other and
 * the config, native descriptors and their signatures. Native user objects
 * are governed by the C bindings. Zero capacity permits NULL. Scratch need not be
 * preserved, but the configured storage must be available on every load.
 * A bad initial admission leaves an initialized, empty VM. A sealed VM
 * requires an initial image. */
struct bvm_vm_load_result bvm_vm_init(struct bvm_vm *vm, const struct bvm_vm_config *config,
                                      const struct bvm_behavior_image *initial);
/* Caller-provisioned v3 only: 0..255 scalar arguments, 0..1 scalar result,
 * no msleep. Argument cells count against data capacity. Same span and
 * lifecycle rules as bvm_vm_init. Use bvm_init for generated objects. */
struct bvm_vm_load_result bvm_vm_init_typed(struct bvm_vm *vm, const struct bvm_vm_config *config,
                                            const struct bvm_behavior_image *initial);
/* Caller-provisioned v4 only. Requires .locations and no .msleep. */
struct bvm_vm_load_result bvm_vm_init_locations(
    struct bvm_vm *vm, const struct bvm_vm_config *config, const struct bvm_behavior_image *initial);
/* Caller-provisioned v5 only. Requires .locations->lifetimes and no .msleep.
 * Register objects are real, writable instances of the declared types, not
 * byte buffers. All descriptor, witness and disjoint backing rules apply. */
struct bvm_vm_load_result bvm_vm_init_lifetimes(
    struct bvm_vm *vm, const struct bvm_vm_config *config, const struct bvm_behavior_image *initial);
/* Caller-provisioned v6 only. As for v5, plus .locations->indexed and any
 * disjoint private selection cells and reviewed array member witnesses.
 * Optional .locations->text grants the bounded ASCII extension and provides
 * disjoint private char storage. No text authority is implied by v6 alone. */
struct bvm_vm_load_result bvm_vm_init_indexed(
    struct bvm_vm *vm, const struct bvm_vm_config *config, const struct bvm_behavior_image *initial);
/* Generated objects only. Selects the generated provisioning, including its mode.
 * Call deinit before reinitializing. Provisioning survives deinit; runtime
 * state does not. Caller serializes this call with all other VM operations. */
struct bvm_vm_load_result bvm_init(struct bvm_vm *vm);
/* Planned generated objects only, or equivalent caller provisioning below.
 * The group and its backing must outlive every associated machine. Keep group
 * backing disjoint from all members' private storage, authorities, borrowed
 * objects and package bytes; distinct groups must not alias. Initial bytes,
 * if present, stay live and immutable until DEINIT, even while not active.
 * An unsuccessful planned init leaves the machine uninitialized. The initial
 * package must verify with the shared workspace alone, guaranteeing a safe
 * restore whenever the machine and group are idle. No sleep opt-in here. */
struct bvm_vm_load_result bvm_init_with_workspace(struct bvm_vm *vm,
                                                 const struct bvm_vm_workspace *workspace);
struct bvm_vm_load_result bvm_vm_init_planned(
    struct bvm_vm *vm, const struct bvm_vm_config *config, const struct bvm_behavior_image *initial,
    bool typed, const struct bvm_vm_workspace *workspace);
/* Releases the active bytes and clears installed owned registers and index cells.
 * Does not undo native effects. */
enum bvm_status bvm_vm_deinit(struct bvm_vm *vm);

/* No copy of the bytes. Keep them live and immutable throughout admission,
 * and if installed, until released by a later transition or deinit. The span
 * descriptor is not retained. The loader rejects overlaps with the current
 * image, VM or group backing, or native/config descriptors. A failed safe load
 * leaves the active image, state, staged input and results alone. Success
 * resets state and clears staged input and results. */
struct bvm_vm_load_result bvm_vm_load(struct bvm_vm *vm,
                                      const struct bvm_behavior_image *candidate);

/* Safe loads use bvm_vm_load (OK = installed, error = unchanged).
 * Force tries safe admission first. Only a proven scratch shortage that
 * releasing an active image would resolve permits destructive admission.
 * Late rejection recovers a fresh preload, or leaves an empty machine.
 * Restore always safely installs a fresh immutable preload (or reports
 * NO_PROGRAM). Other images must not overlap it; use restore to select it.
 * Restore requires a planned machine. Sealed machines reject all loads
 * and restores. No behavior runs, and native side effects are not undone. */
struct bvm_vm_transition bvm_vm_force_load(struct bvm_vm *vm,
                                          const struct bvm_behavior_image *candidate);
struct bvm_vm_transition bvm_vm_restore(struct bvm_vm *vm);

/* Exactly one u32 is staged on the execution operand stack. The first
 * successful push invalidates unread results. Wrong/extra pushes preserve
 * everything (INPUT_TYPE / INPUT_COUNT). Empty and busy VMs reject pushes.
 * The other typed pushes exist to diagnose mismatches, not to admit new types. */
enum bvm_status bvm_vm_push_bool(struct bvm_vm *vm, bool value);
enum bvm_status bvm_vm_push_i32(struct bvm_vm *vm, int32_t value);
enum bvm_status bvm_vm_push_u32(struct bvm_vm *vm, uint32_t value);
/* No selector. Missing input reports INPUT_COUNT without executing.
 * Only actual thread-context calls are accepted. Rejected context preserves
 * input; actual execution consumes it even on fault, which publishes no
 * results. No rollback of data or native side effects. */
enum bvm_status bvm_vm_run(struct bvm_vm *vm, enum bvm_call_context context);

/* Incorrect typed pops and NULL outputs do not consume results or input.
 * Unchecked caller precondition: outputs are disjoint from VM-owned memory,
 * config/native descriptors and package bytes. */
enum bvm_status bvm_vm_pop_bool(struct bvm_vm *vm, bool *value);
enum bvm_status bvm_vm_pop_i32(struct bvm_vm *vm, int32_t *value);
enum bvm_status bvm_vm_pop_u32(struct bvm_vm *vm, uint32_t *value);

/* Typed (v3) machine only. Legacy push/run/pop reject a loaded typed machine
 * with ARGUMENT; this call rejects loaded legacy machines the same way.
 * Supply the actual thread context and the exact ordered call signature.
 * args has signature.argc cells, and signature.types has argc + resultc bytes;
 * each pointer is ignored when its count is zero. The type vector may be the
 * immutable one used in provisioning. Bool input bits must be 0 or 1.
 * result must be non-NULL for one result, NULL for void. It may point to a
 * writable input cell, because the VM copies all arguments before execution.
 * All supplied storage must be live, suitably sized and aligned, and disjoint
 * from mutable VM backing. The cell spans must also be disjoint from the
 * provisioning, native descriptors, type vectors and active package bytes.
 * No pointer is retained. Preflight changes no state. A fault leaves *result
 * unchanged but does not undo stores or native effects. On success only, a
 * scalar result is written as one untagged cell. No result is staged. */
enum bvm_status bvm_vm_invoke(struct bvm_vm *vm, enum bvm_call_context context,
                              struct bvm_signature signature, const uint32_t *args,
                              uint32_t *result);

/* v4–v6 only. The scalar projection follows bvm_vm_invoke. Objects appear in
 * increasing parameter position, with exact type ID and rights. Loaned C
 * objects must be initialized, aligned, live, of the declared effective type,
 * and stable through return. Writable loans must be disjoint from all other
 * loans; read-only loans may coincide. The caller serializes access, including
 * from other VMs/native code. Object spans must be disjoint from VM backing,
 * provisioning, retained package bytes and call frame/result storage.
 * These overlaps are rejected with BVM_ERR_LOAN_OVERLAP before execution.
 * The caller remains responsible for effective types, extents and any
 * storage behind opaque native user pointers. No object
 * pointer is kept in the instance, plan or a cell. On fault, no result is
 * published; preceding writes are not undone. */
enum bvm_status bvm_vm_invoke_locations(
    struct bvm_vm *vm, enum bvm_call_context context, struct bvm_signature signature,
    const uint32_t *args, const struct bvm_object_loan *objects, uint8_t object_count,
    uint32_t *result);

/* Generated wrappers pass the caller's actual output for overlap preflight.
 * As above, but result must point to bool, int32_t or uint32_t according
 * to the exact signature, or be NULL for void, rather than a raw cell. */
enum bvm_status bvm_vm_invoke_locations_typed(
    struct bvm_vm *vm, enum bvm_call_context context, struct bvm_signature signature,
    const uint32_t *args, const struct bvm_object_loan *objects, uint8_t object_count,
    void *result);

#endif
