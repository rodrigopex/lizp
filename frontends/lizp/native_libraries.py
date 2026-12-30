"""Maintained native descriptors for trait opt-in libraries."""

from .ir import Effects, Native, Scalar
from .native_build import NativeDescriptor
from .resolve import intrinsic_binding


_OPERATORS = (
    (0x01, "+", "add"), (0x02, "-", "sub"), (0x03, "*", "mul"),
    (0x04, "/", "div"), (0x05, "=", "eq"), (0x06, "/=", "ne"),
    (0x07, "<", "lt"), (0x08, "<=", "le"), (0x09, ">", "gt"),
    (0x0A, ">=", "ge"),
)

LIBRARIES = {
    "std": tuple(
        NativeDescriptor(intrinsic_binding(operator, scalar, base + offset, Effects.INLINE_SAFE),
                         "frame", f"bvm_std_{type_name}_{suffix}", library="std")
        for scalar, type_name, base in (
            (Scalar.I32, "i32", 0x53544400), (Scalar.U32, "u32", 0x53544410))
        for offset, operator, suffix in _OPERATORS
    ),
    "zephyr": (
        NativeDescriptor(Native("zephyr.msleep", 0x5A4D0001, (Scalar.I32,), Scalar.I32,
                                Effects.MAY_BLOCK),
                         "frame", "bvm_zephyr_msleep", library="zephyr"),
    ),
}
