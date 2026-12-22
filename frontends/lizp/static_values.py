"""Static-only value extension; runtime scalar types and cells stay unchanged."""

from dataclasses import dataclass
from enum import Enum
from typing import ClassVar

from .reader import STRING_VALUE_BYTES
from .scalar import SCALAR_NAMES, Cell, Scalar


class StringType(Enum):
    STRING = "type.string"


STRING = StringType.STRING
StaticType = Scalar | StringType
STATIC_TYPE_NAMES = {**SCALAR_NAMES, "string": STRING}


@dataclass(frozen=True, slots=True)
class StringValue:
    value: str
    type: ClassVar[StringType] = STRING

    def __post_init__(self):
        if type(self.value) is not str:
            raise ValueError("expected a string value")
        if len(self.value) > STRING_VALUE_BYTES:
            raise ValueError("string value exceeds 768 decoded UTF-8 bytes")
        if "\0" in self.value:
            raise ValueError("NUL is not allowed in a string")
        if len(self.value.encode("utf-8")) > STRING_VALUE_BYTES:
            raise ValueError("string value exceeds 768 decoded UTF-8 bytes")


StaticValue = Cell | StringValue
