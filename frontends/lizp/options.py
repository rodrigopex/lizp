"""Keyword options of declaration forms, shared by the parsers and editor tooling.

The parsers validate against these tables, so editor completion offers exactly
what the compiler accepts. Order is significant where error messages list
choices.
"""

from .ir import Effects, Profile

EFFECTS = {effect.name.lower().replace("_", "-"): effect for effect in Effects}
PROFILES = {profile.name.lower(): profile for profile in Profile}
BINDING_KINDS = {"adapter": "adapter", "frame": "frame"}
NATIVE_KINDS = ("native.function",)

# (native name (args) result c-function :id ID :effects E :binding K)
NATIVE_OPTIONS = frozenset((":id", ":effects", ":binding"))
# (defnative name :args (...) :returns T :c-function f :effects E :binding K [:id ID] [:kind K])
DEFNATIVE_OPTIONS = NATIVE_OPTIONS | {":kind", ":args", ":returns", ":c-function"}
DEFNATIVE_REQUIRED = frozenset((":args", ":returns", ":c-function", ":effects", ":binding"))

TRAIT_OPTIONS = frozenset((":id", ":input", ":args", ":result", ":libraries", ":msleep",
                           ":package-version", ":text"))
TRAIT_REQUIRED = frozenset((":id", ":result"))
MSLEEP_OPTIONS = frozenset((":id", ":max-call-ms", ":max-invocation-ms"))

BEHAVIOR_OPTIONS = frozenset((":requires", ":input", ":args", ":package-version"))
BEHAVIOR_REQUIRED = frozenset((":requires",))
PACKAGE_VERSIONS = (1, 2, 3, 4, 5, 6)
LOCATION_LIMIT = ":location-slots"
OWNED_LIMIT = ":owned-registers"
SELECTION_LIMIT = ":selection-slots"
MEMORY_LIMIT = ":memory"
ARENA_LIMIT = ":arena-cells"
SCOPE_LIMIT = ":scope-slots"
TEXT_BYTES = ":text-bytes"
TEXT_SCOPES = ":text-scopes"
TEXT_LIMITS = {TEXT_BYTES: (65535, 0), TEXT_SCOPES: (65535, 0)}

# Units match bvm_vm_config, including scratch bytes and per-bank binding slots.
# A minimal u32 echo package is a 50-byte header, 15-byte entry and HALT;
# its scratch quota is 2*1 + 1*(4+1) + 1 = 8 bytes (package-v1 formula).
VM_LIMITS = {
    ":stack-cells": (65534, 1), ":data-cells": (65535, 0),
    ":binding-slots": (65535, 0), ":scratch-bytes": (0xFFFFFFFF, 8),
    ":package-bytes": (0xFFFFFFFF, 66), ":fuel": (65535, 1),
}


def vm_limits(typed, argc=0, object_count=0, lifetime=False, indexed=False, text=False):
    if not typed:
        return VM_LIMITS
    # A zero-argument void body can be HALT alone with no operand/data cells.
    limits = {
        **VM_LIMITS, ":stack-cells": (65534, 0), ":data-cells": (65535, argc),
        ":scratch-bytes": (0xFFFFFFFF, 6), ":package-bytes": (0xFFFFFFFF, 64),
    }
    if object_count or lifetime:
        limits[LOCATION_LIMIT] = (65535, 0)
        limits[":package-bytes"] = (0xFFFFFFFF, 67 + 10 * object_count + (8 if lifetime else 0))
    if indexed:
        limits[SELECTION_LIMIT] = (65535, 0)
        limits[":package-bytes"] = (0xFFFFFFFF, 83 + 10 * object_count)
    if text:
        limits.update(TEXT_LIMITS)
    return limits


VM_FLAGS = frozenset((":sealed", ":implements", ":preload", ":allow-msleep", ":compact"))
VM_OPTIONS = (frozenset(VM_LIMITS) | VM_FLAGS | {LOCATION_LIMIT, OWNED_LIMIT, SELECTION_LIMIT, MEMORY_LIMIT} |
              TEXT_LIMITS.keys())
