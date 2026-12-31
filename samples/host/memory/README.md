# Planned memory and transactional replacement

```sh
cmake -S . -B build/host -DCMAKE_BUILD_TYPE=Release
cmake --build build/host --target bvm_memory_sample
./build/host/samples/host/memory/bvm_memory_sample
```

The compiler sizes `automatic` from [known workloads](known.lizp) and
`sealed` from its preload. `bounded` has an immutable preload and `vacant`
starts empty. Both reserve a total private budget of 568 bytes on the target
for their metadata, typed binding banks, scalar arena and padding.
The program prints actual C sizes. Inspect generated `vm_resources.json` files
under `build/host/samples/host/memory/generated` for the compiler breakdown.
All four machines share one workspace. `main.c` also uses the public API to
provision another machine without generated storage.

Use a real `unsigned char` scratch array. This example initializes one group
with `BVM_VM_ATOMIC_WORKSPACE_INITIALIZER` from the optional `bvm_vm_atomic.h`
adapter. Fixed machines do not require C atomics. A planned machine may use
another platform primitive with the same nonblocking, acquire/release contract:
the core calls the group's trusted callbacks to acquire or release an explicit
loan, and releases exactly once per successful acquire, including recovery.
Lock callbacks must not call back into BVM or application code.

The group descriptor, lock, scratch, authority and backing must stay live
while any VM uses them. Keep the group descriptor, lock and scratch mutually
disjoint and separate from all machines' backing, borrowed objects and package
bytes. Do not copy a VM or its group. An independent machine can execute even
when this group is busy; the application serializes activity on the *same*
machine. The loan does not make caller/native state safe to share.

```c
struct bvm_vm *vm = LZ_VM_GET(bounded);
struct bvm_vm_load_result init = bvm_init_with_workspace(vm, &group);
/* Check init.status before using vm. Choose one policy for an update: */
struct bvm_vm_load_result safe = bvm_vm_load(vm, &candidate);
/* Or, only if old state may be lost: */
struct bvm_vm_transition forced = bvm_vm_force_load(vm, &candidate);
/* A separate request: configure the original preload with fresh state. */
struct bvm_vm_transition restored = bvm_vm_restore(vm);
```

The ordinary load reports success (installed) or failure (unchanged).
For force and restore check both `load` and `outcome`:

| Outcome | Meaning |
|---|---|
| `BVM_VM_UNCHANGED` | Rejected before eviction, or busy. Active image, binding/plan banks, state and staged I/O retain their meaning. |
| `BVM_VM_INSTALLED` | Installed with fresh state without prior eviction; also possible for force. |
| `BVM_VM_FORCED` | Active state was discarded to free scratch; the new package passed full verification. |
| `BVM_VM_RECOVERED` | The candidate failed after eviction. The immutable preload was reinstalled with fresh state. |
| `BVM_VM_EMPTY` | The candidate failed after eviction and the machine is empty. |

The bounded arena puts active data at its high end and the operand stack at
its low end. Admission can borrow the unused low part, preserving all active
data and the first stack cell if legacy input or a result is staged. It uses
the larger of the available private span and group scratch, never their sum.
Neither typed objects nor pointers are placed in scratch. A safe acceptance
commits only after candidate validation completes. A force request must first
pass framing, interface, capacity, grant and instruction decoding checks,
then demonstrate that the full private span fits the verifier request.
After eviction it runs the complete verifier, including flow, fuel and
lifetime checks. The loan is held through any recovery.

The sample installs `dense`, whose live state leaves too little idle
scratch for `deep`, though `deep` can fit after release. `huge` cannot fit
even after release, so its force attempt leaves an unread result intact.
A wrong fuel claim on `deep` passes decoding but fails full verification:
force recovers `accumulate` on `bounded` and leaves `vacant` empty. A safe
late rejection preserves staged input and binding resolution. Success and
recovery do not run the behavior, undo native effects, authenticate packages,
or provide power-loss rollback.

The caller retains candidate bytes through the operation and through their
active lifetime if installed. A planned preload must remain immutable and
live until deinitialization, even after replacement. Use restore rather than
loading bytes overlapping that preload. An undersized shared reserve rejects
initialization without creating an initialized machine. Sealed machines
refuse replacement and restore.
