"""Selection for the Zephyr discovery experiment, not release compiler syntax."""
from dataclasses import dataclass
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from discover import ROOT
sys.path.insert(0, str(ROOT))
from frontends.lizp.reader import Diagnostic, ListNode, Literal, Symbol, read


@dataclass(frozen=True)
class Import:
    header: str
    kind: str
    local: str
    original: str

    @property
    def key(self):
        return "struct " + self.original if self.kind in ("opaque", "struct") else self.original


def parse(text, source="imports.lizp"):
    items = {}
    aliases = set()
    for form in read(text, str(source)):
        match form:
            case ListNode((Symbol("import"), Literal(header), *groups)) if isinstance(header, str) and groups:
                if not re.fullmatch(r"(?:[a-zA-Z0-9_]+/)*[a-zA-Z0-9_]+\.h", header):
                    raise Diagnostic("invalid header name", form.span)
            case _:
                raise Diagnostic('expected (import "header.h" (:kind ...) ...)', form.span)
        for group in groups:
            match group:
                case ListNode((Symbol(keyword), *entries)) if entries and keyword in (
                        ":function", ":variable", ":constant", ":struct", ":opaque"):
                    kind = keyword[1:]
                case _:
                    raise Diagnostic("expected a nonempty :function, :variable, :constant, "
                                     ":struct or :opaque group", group.span)
            for entry in entries:
                match entry:
                    case Symbol() as original:
                        local = original.name
                    case ListNode((Symbol(local), Symbol() as original)):
                        pass
                    case _:
                        raise Diagnostic("expected name or (local C_name)", entry.span)
                c_name = original.spelling or original.name
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", c_name):
                    raise Diagnostic("invalid C identifier", original.span)
                if not re.fullmatch(r"[a-z][a-z0-9._-]*", local):
                    raise Diagnostic("invalid local name", entry.span)
                item = Import(header, kind, local, c_name)
                if local in aliases or item.key in items:
                    raise Diagnostic("duplicate import or alias", entry.span)
                aliases.add(local)
                items[item.key] = item
    if not items:
        raise Diagnostic("no imports")
    return items
