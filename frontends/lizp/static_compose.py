"""Stage explicit static fragments with their original source locations."""

import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import chain
from pathlib import Path

from .native_build import ManifestError
from .reader import Diagnostic, Limits, ListNode, Literal, Span, Symbol, node_size, read
from .static_build import _planned_alias, check_static_paths, read_static_source, render_prepared, write_static_output
from .static_expand import STATIC_LIMITS
from .static_kconfig import Substitution, prepare_static_forms
from .static_prelude import PreludeOptions, static_macro_files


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
    kconfig: Path | None = None
    tier: str = "builtins"
    limits: Limits = STATIC_LIMITS
    prelude: PreludeOptions = PreludeOptions()

    def forms(self):
        return chain.from_iterable(part.forms for part in self.origins)

    def prepare(self) -> Substitution:
        """Prepare the same typed syntax for build analysis and editor tooling."""
        # Forms are already translated into their original locations by reading
        # the individual intervals. This also preserves secondary locations
        # that the evaluator or renderer formats before returning a diagnostic.
        return prepare_static_forms(self.forms(), self.kconfig, tier=self.tier, limits=self.limits,
                                    prelude=self.prelude)

    def analyze(self, *, facts=None, prepared=None):
        prepared = self.prepare() if prepared is None else prepared
        return render_prepared(prepared, facts=facts)


def _fragment_text(source: str, remaining: int) -> str:
    start = Span(source, 0, 0, 1, 1)
    if remaining < 0:
        raise Diagnostic("reader source size limit exceeded", start)
    try:
        return read_static_source(source, limit=remaining)
    except (ManifestError, OSError) as exc:
        raise Diagnostic(str(exc), start) from exc


def compose(sources: Sequence[str | Path], *, limits: Limits = STATIC_LIMITS,
            kconfig: str | Path | None = None, tier: str = "builtins",
            prelude: PreludeOptions = PreludeOptions()) -> Composition:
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
                                           ast_nodes=remaining_nodes), fragment=index + 1)
        end = start + len(text)
        origins.append(Fragment(source, start, end, forms))
        parts.append(text)
        remaining_bytes -= len(text.encode("utf-8"))
        remaining_nodes -= sum(map(node_size, forms))
        start = end
    return Composition("\n".join(parts), tuple(origins), None if kconfig is None else Path(kconfig),
                       tier, limits, prelude)


def stage(sources: Sequence[str | Path], output_dir: str | Path, *,
          kconfig: str | Path | None = None, tier: str = "builtins",
          prelude: PreludeOptions = PreludeOptions()) -> Composition:
    """Check the artifact paths and stage sources in memory, without writing."""
    check_static_paths(sources, output_dir, _OUTPUTS, kconfig=kconfig)
    return compose(sources, kconfig=kconfig, tier=tier, prelude=prelude)


def configure_output_dir(sources: Sequence[str | Path], output_dir: Path,
                         used_dirs: Sequence[Path], used_sources: Sequence[str], *,
                         kconfig: str | Path | None = None,
                         used_kconfigs: Sequence[str | Path] = (),
                         zephyr_entry: bool = False,
                         protected_paths: Sequence[Path] = ()) -> Path:
    """Check artifact ownership before a build system registers or cleans outputs."""
    check_static_paths(sources, output_dir, _OUTPUTS, kconfig=kconfig)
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
        if kconfig is not None:
            snapshot = Path(kconfig)
            physical = snapshot.resolve()
            if any(_planned_alias(physical, path.resolve()) for path in previous_paths):
                raise Diagnostic(f"an earlier static output would replace its Kconfig snapshot: {snapshot}")
            if ".." in snapshot.parts and physical != Path(os.path.normpath(snapshot)).resolve():
                raise Diagnostic(f"static Kconfig snapshot uses '..' across a symlink: {snapshot}")
        for source in map(Path, used_sources):
            physical = source.resolve()
            if any(_planned_alias(physical, path) for path in paths):
                raise Diagnostic(f"static output would replace an earlier composition's source file: {source}")
        for snapshot in map(Path, used_kconfigs):
            if any(_planned_alias(snapshot.resolve(), path.resolve()) for path in paths):
                raise Diagnostic(f"static output would replace an earlier composition's Kconfig snapshot: {snapshot}")
        if zephyr_entry:
            # Here the snapshot is an output as well as a compiler input.
            # Source paths are the registrations followed by the selected entry.
            if kconfig is None:
                raise Diagnostic("Zephyr static composition requires a Kconfig snapshot path")
            snapshot = Path(kconfig).resolve()
            for protected in (*sources, *used_sources, *previous_paths, *used_kconfigs, *static_macro_files()):
                if _planned_alias(Path(protected).resolve(), snapshot):
                    raise Diagnostic(f"Zephyr Kconfig snapshot would replace a composition input or output: {protected}")
            for used in used_dirs:
                if _planned_alias(used, snapshot) or snapshot in used.parents:
                    raise Diagnostic(f"Zephyr Kconfig snapshot would replace a composition directory: {used}")
            automatic = (snapshot, *(path.resolve() for path in paths))
            for protected in protected_paths:
                # CMake normalizes names before registering a build rule,
                # while a tool can open a literal argument as spelled. With
                # '..' after a symlink these can name different files.
                identities = {protected.resolve(), Path(os.path.normpath(protected)).resolve()}
                if any(_planned_alias(identity, output) for identity in identities for output in automatic):
                    raise Diagnostic(f"Zephyr static output aliases an ordinary Lizp command path: {protected}")
            entry = Path(sources[-1]).resolve()
            for source in map(Path, sources[:-1]):
                if _planned_alias(source.resolve(), entry):
                    raise Diagnostic(f"selected Lizp entry is also a registered fragment: {source}")
            for source in map(Path, dict.fromkeys(sources)):
                _check_readable_source(source)
        for used in used_dirs:
            if _planned_alias(resolved, used):
                raise Diagnostic(f"static OUT_DIR already belongs to another configuration: {resolved}")
        if any(_planned_alias(first, second) for first in paths for second in previous_paths):
            raise Diagnostic(f"static outputs overlap an earlier composition: {resolved}")
    except (OSError, RuntimeError) as exc:
        raise Diagnostic(f"cannot resolve static build paths: {exc}") from exc
    return resolved


def _check_readable_source(path: Path) -> None:
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise Diagnostic(f"expected a readable regular Lizp source: {path}")
        # Do not parse at configure time. In particular, never open a FIFO
        # in blocking mode, even if replaced between stat() and open().
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise Diagnostic(f"expected a readable regular Lizp source: {path}")
        finally:
            os.close(fd)
    except OSError as exc:
        raise Diagnostic(f"cannot read Lizp source {path}: {exc.strerror}") from exc


def build(sources: Sequence[str | Path], output_dir: str | Path, *,
          kconfig: str | Path | None = None, tier: str = "builtins",
          prelude: PreludeOptions = PreludeOptions()) -> tuple[Diagnostic, ...]:
    """Publish successful staging first, then publish the header after analysis."""
    staged = stage(sources, output_dir, kconfig=kconfig, tier=tier, prelude=prelude)
    write_static_output(output_dir, (COMBINED, staged.text, "utf-8"), sources, (HEADER,), kconfig=kconfig)
    (header,), warnings = staged.analyze()
    write_static_output(output_dir, header, sources, (COMBINED,), kconfig=kconfig)
    return warnings
