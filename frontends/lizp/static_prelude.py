"""Compiler-owned static prelude inputs and replay identity."""

import hashlib
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

from .reader import Diagnostic, Limits, Span, invalid_utf8


# Ordered relative to this distribution, never to the application's directory.
_STDLIB = Path(__file__).resolve().parent / "stdlib"
CORE_MACRO_FILE = _STDLIB / "schema.lizp"
PRELUDE_FILES = (_STDLIB / "prelude.lizp",)
CORE_EXPORTS = frozenset(("deffeature",))
PRELUDE_EXPORTS = frozenset(("defproperties",))


def static_macro_files(prelude: bool = True) -> tuple[Path, ...]:
    return (CORE_MACRO_FILE, *PRELUDE_FILES) if prelude else (CORE_MACRO_FILE,)
BOOTSTRAP_LIMITS = Limits(source_bytes=8192, ast_nodes=512, depth=32)


def revision_valid(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


@dataclass(frozen=True)
class PreludeOptions:
    enabled: bool = True
    revision: str | None = None  # None means unpinned for an ad hoc build.

    def __post_init__(self):
        if self.revision is not None and (not self.enabled or not revision_valid(self.revision)):
            raise ValueError("prelude revision requires an enabled prelude and a lowercase SHA-256 digest")


def add_prelude_options(parser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--no-prelude", action="store_true", help="disable compiler-owned static macros")
    group.add_argument("--prelude-revision", metavar="SHA256", help="require this static prelude revision for replay")


@dataclass(frozen=True)
class PreludeInput:
    contents: tuple[tuple[Path, bytes], ...]
    revision: str

    def sources(self):
        for path, data in self.contents:
            try:
                yield path, data.decode("utf-8")
            except UnicodeDecodeError as error:
                raise invalid_utf8(str(path), error, "static prelude is not valid UTF-8") from error


def read_prelude(enabled: bool = True) -> PreludeInput:
    """Read bounded raw bytes; the same bytes identify replay and feed the reader."""
    remaining = BOOTSTRAP_LIMITS.source_bytes
    digest = hashlib.sha256(b"lizp-static-prelude-v1\0")
    contents = []
    for path in static_macro_files(enabled):
        span = Span(str(path), 0, 0, 1, 1)
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise Diagnostic("static prelude must be a regular file", span)
                with open(fd, "rb", closefd=False) as stream:
                    data = stream.read(remaining + 1)
            finally:
                os.close(fd)
        except OSError as exc:
            raise Diagnostic(f"cannot read compiler-owned static prelude: {exc.strerror}", span) from exc
        if len(data) > remaining:
            raise Diagnostic("static prelude source size limit exceeded", span)
        remaining -= len(data)
        digest.update(path.name.encode("ascii") + b"\0" + len(data).to_bytes(8, "big"))
        digest.update(data)
        contents.append((path, data))
    return PreludeInput(tuple(contents), digest.hexdigest())


if __name__ == "__main__":
    # In-tree CMake tooling uses this manifest rather than duplicating paths
    # or the revision algorithm. No application inputs are read at configure.
    try:
        source = read_prelude("--no-prelude" not in sys.argv[1:])
    except Diagnostic as exc:
        sys.exit(str(exc))
    print(json.dumps({"revision": source.revision, "paths": [str(path) for path, _ in source.contents]}))
