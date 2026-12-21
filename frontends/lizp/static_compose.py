"""Stage explicit static fragments with their original source locations."""

import os
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import chain
from pathlib import Path

from .native_build import ManifestError, read_source
from .reader import Diagnostic, Limits, ListNode, Literal, Span, Symbol, node_size, read
from .static_build import check_static_paths, render_static, write_static_output
from .static_eval import evaluate_file


COMBINED = "lizp_combined.lizp"
HEADER = "lizp_generated.h"
_OUTPUTS = (COMBINED, HEADER)


@dataclass(frozen=True)
class Fragment:
    """Map a half-open interval of combined code points to this source at offset zero."""

    source: str
    start: int
    end: int
    forms: tuple[ListNode | Literal | Symbol, ...]


@dataclass(frozen=True)
class Composition:
    text: str
    origins: tuple[Fragment, ...]

    def analyze(self):
        # Forms are already translated into their original locations by reading
        # the individual intervals. This also preserves secondary locations
        # that the evaluator or renderer formats before returning a diagnostic.
        return render_static(evaluate_file(chain.from_iterable(part.forms for part in self.origins)))


def _fragment_text(source: str, remaining: int) -> str:
    start = Span(source, 0, 0, 1, 1)
    if remaining < 0:
        raise Diagnostic("reader source size limit exceeded", start)
    try:
        return read_source(source, limit=remaining)
    except (UnicodeDecodeError, UnicodeEncodeError) as exc:
        prefix = exc.object[:exc.start]
        if isinstance(prefix, bytes):
            prefix = prefix.decode("utf-8")
        span = Span(source, len(prefix), len(prefix) + 1, prefix.count("\n") + 1,
                    len(prefix) - prefix.rfind("\n"))
        raise Diagnostic("static fragment is not valid UTF-8", span) from exc
    except (ManifestError, OSError) as exc:
        raise Diagnostic(str(exc), start) from exc


def compose(sources: Sequence[str | Path], *, limits: Limits = Limits()) -> Composition:
    """Stage one bounded logical input, reading each occurrence in supplied order."""
    if not sources:
        raise Diagnostic("static composition requires at least one source")
    origins, parts = [], []
    remaining_bytes, remaining_nodes = limits.source_bytes, limits.ast_nodes
    start = 0
    for index, source in enumerate(map(str, sources)):
        if index:
            remaining_bytes -= 1
            start += 1
        text = _fragment_text(source, remaining_bytes)
        # A successful read proves this boundary cannot participate in a larger
        # form. The LF also terminates any comment and separates adjacent atoms.
        forms = read(text, source, replace(limits, source_bytes=remaining_bytes,
                                           ast_nodes=remaining_nodes))
        end = start + len(text)
        origins.append(Fragment(source, start, end, forms))
        parts.append(text)
        remaining_bytes -= len(text.encode("utf-8"))
        remaining_nodes -= sum(map(node_size, forms))
        start = end
    return Composition("\n".join(parts), tuple(origins))


def stage(sources: Sequence[str | Path], output_dir: str | Path) -> Composition:
    """Check the artifact paths and stage sources in memory, without writing."""
    check_static_paths(sources, output_dir, _OUTPUTS)
    return compose(sources)


def configure_output_dir(sources: Sequence[str | Path], output_dir: Path,
                         used_dirs: Sequence[Path], used_sources: Sequence[str]) -> Path:
    """Check artifact ownership before a build system registers or cleans outputs."""
    check_static_paths(sources, output_dir, _OUTPUTS)
    try:
        resolved = output_dir.resolve()
        paths = tuple(resolved / name for name in _OUTPUTS)
        previous_paths = tuple(used / name for used in used_dirs for name in _OUTPUTS)
        for source in map(Path, sources):
            physical = source.resolve()
            if any(_planned_alias(physical, path) for path in (*paths, *previous_paths)):
                raise Diagnostic(f"static output would replace its source file: {source}")
            if ".." in source.parts and physical != Path(os.path.normpath(source)).resolve():
                # CMake normalizes its dependency names before filesystem
                # lookup. Do not let it track a different file than we read.
                raise Diagnostic(f"static source uses '..' across a symlink: {source}")
        for source in map(Path, used_sources):
            physical = source.resolve()
            if any(_planned_alias(physical, path) for path in paths):
                raise Diagnostic(f"static output would replace an earlier composition's source file: {source}")
        for used in used_dirs:
            if _planned_alias(resolved, used):
                raise Diagnostic(f"static OUT_DIR already belongs to another configuration: {resolved}")
        if any(_planned_alias(first, second) for first in paths for second in previous_paths):
            raise Diagnostic(f"static outputs overlap an earlier composition: {resolved}")
    except (OSError, RuntimeError) as exc:
        raise Diagnostic(f"cannot resolve static build paths: {exc}") from exc
    return resolved


def _planned_alias(first: Path, second: Path) -> bool:
    if first == second:
        return True
    try:
        return first.samefile(second)
    except FileNotFoundError:
        # Neither name needs to exist at configure time. Conservatively
        # reject case and Unicode normalization variants of a planned path.
        return (unicodedata.normalize("NFD", str(first).casefold())
                == unicodedata.normalize("NFD", str(second).casefold()))


def build(sources: Sequence[str | Path], output_dir: str | Path) -> tuple[Diagnostic, ...]:
    """Publish successful staging first, then publish the header after analysis."""
    staged = stage(sources, output_dir)
    write_static_output(output_dir, (COMBINED, staged.text, "utf-8"), sources, (HEADER,))
    (header,), warnings = staged.analyze()
    write_static_output(output_dir, header, sources, (COMBINED,))
    return warnings
