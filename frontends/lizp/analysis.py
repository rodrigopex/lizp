"""Check one lizpc invocation for editor tooling, without writing any file.

``check`` runs the same option validation and compilation as ``lizpc`` and
returns its first error and its warnings. Compilation stops at the first
error, so at most one error is reported. ``inspect`` also returns an ``Index``
of what the compiler resolved before it stopped: native declarations, file
scopes, references, macros and traits. Source offsets count Unicode code
points, as Python string indices do.
"""

import argparse
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from . import facts as _facts
from .cli import analyze, make_parser
from .native_build import source_overrides
from .reader import Diagnostic, Span
from .static_compose import stage
from .static_facts import StaticFacts, StaticReference
from .static_kconfig import KconfigReference, Snapshot, SnapshotInput, load_snapshot, prepare_static_forms
from .static_prelude import PreludeOptions


@dataclass(frozen=True)
class Location:
    """A source range: absolute ``file``, code point offsets, 1-based line and column."""

    file: str
    start: int
    end: int
    line: int
    column: int


@dataclass(frozen=True)
class Issue:
    """One error or warning. ``trace`` lists enclosing macro expansions, outermost first."""

    severity: str
    message: str
    code: str | None = None
    location: Location | None = None
    trace: tuple[Location, ...] = ()
    related: tuple[tuple[Location, str], ...] = ()


@dataclass(frozen=True)
class StaticAnalysis:
    """Read-only results for one ordered static composition."""

    issues: tuple[Issue, ...]
    snapshot: Snapshot | None
    kconfig_references: tuple[KconfigReference, ...]
    references: tuple[StaticReference, ...]


@dataclass(frozen=True)
class NativeInfo:
    """A native export: signature, effects, binding and where it is declared."""

    name: str
    id: int
    args: tuple[str, ...]
    result: str | None
    effects: str
    binding: str | None = None
    c_function: str | None = None
    library: str | None = None
    declaration: Location | None = None
    name_location: Location | None = None


@dataclass(frozen=True)
class ScopeInfo:
    """One source file's imports, ``as`` aliases and ``use``-exposed short names."""

    imports: frozenset[str]
    aliases: Mapping[str, str]
    alias_locations: Mapping[str, Location]
    exposed: Mapping[str, tuple[str, ...]]


@dataclass(frozen=True)
class Reference:
    """A resolved name occurrence. ``kind`` is native, constant, local or function."""

    location: Location
    kind: str
    name: str
    target: Location | None = None
    detail: str | None = None


@dataclass(frozen=True)
class Index:
    natives: Mapping[str, NativeInfo]
    namespaces: frozenset[str]
    scopes: Mapping[str, ScopeInfo]
    references: tuple[Reference, ...]
    macros: Mapping[str, Location]
    traits: Mapping[str, Location]


class UsageError(Exception):
    """An invalid lizpc option, reported instead of exiting the process."""


class _Parser(argparse.ArgumentParser):
    """Raise on usage errors and never print: stdout may be an editor channel."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, add_help=False, **kwargs)

    def _print_message(self, message, file=None):
        pass

    def error(self, message):
        raise UsageError(message)

    def exit(self, status=0, message=None):
        raise UsageError((message or "").strip() or f"lizpc exited with status {status}")


def _absolute(directory: Path, path: Path | None) -> Path | None:
    if path is None or path.is_absolute():
        return path
    return directory / path


def _location(directory: Path, span: Span) -> Location:
    file = span.source
    if not os.path.isabs(file):
        file = os.path.normpath(directory / file)
    return Location(file, span.start, span.end, span.line, span.column)


def _issue(directory: Path, severity: str, diagnostic: Diagnostic) -> Issue:
    related = [(span, label) for span, label in diagnostic.related]
    for span in (diagnostic.span, *(span for span, _ in diagnostic.related)):
        if span is not None and span.kconfig is not None:
            origin = span.kconfig
            related.append((Span(str(origin.path), 0, 0, 1, 1), origin.describe()))
    return Issue(
        severity, diagnostic.message, diagnostic.code,
        _location(directory, diagnostic.span) if diagnostic.span is not None else None,
        tuple(_location(directory, frame) for frame in diagnostic.trace),
        tuple(dict.fromkeys((_location(directory, span), label) for span, label in related)))


def check(arguments: Sequence[str], *, directory: str | Path,
          overrides: Mapping[str, str] | None = None) -> tuple[Issue, ...]:
    """Check ``lizpc ARGUMENTS`` as if run in ``directory``.

    ``overrides`` maps file paths to unsaved text that replaces the file's
    contents. ``--out-dir`` never causes writes; static checks use it to
    reject a source/header path collision.
    """
    return _run(arguments, Path(directory), overrides)


def check_static(sources: Sequence[str | Path], *, directory: str | Path,
                 output_dir: str | Path,
                 kconfig: str | Path | None = None,
                 tier: str = "builtins",
                 prelude: PreludeOptions = PreludeOptions(),
                 overrides: Mapping[str, str] | None = None) -> tuple[Issue, ...]:
    """Check a build-side composition in memory, with paths relative to ``directory``."""
    directory = Path(directory).absolute()
    try:
        with source_overrides(_absolute_overrides(directory, overrides)):
            staged = stage([directory / path for path in sources], directory / output_dir,
                           kconfig=None if kconfig is None else directory / kconfig, tier=tier, prelude=prelude)
            _, warnings = staged.analyze()
    except (OSError, ValueError) as exc:
        return (_error(directory, exc),)
    return _warnings(directory, warnings)


def inspect_static(sources: Sequence[str | Path], *, directory: str | Path,
                   output_dir: str | Path, kconfig: str | Path | None = None,
                   tier: str = "builtins",
                   prelude: PreludeOptions = PreludeOptions(),
                   overrides: Mapping[str, str] | None = None,
                   snapshot_input: SnapshotInput | None = None) -> StaticAnalysis:
    """Check one composition, retaining observations even when analysis stops.

    Load the snapshot independently so a bad fragment does not hide completion
    data. A failed snapshot never reaches the evaluator.
    """
    directory = Path(directory).absolute()
    snapshot_path = None if kconfig is None else directory / kconfig
    snapshot, unavailable = None, ()
    if snapshot_path is not None:
        try:
            snapshot = load_snapshot(snapshot_input if snapshot_input is not None else snapshot_path)
        except Diagnostic as error:
            unavailable = (Issue("error", f"Kconfig configuration unavailable: {error.message}",
                                 "kconfig-unavailable"),)
    references: list[KconfigReference] = []
    facts = StaticFacts()
    issues = ()
    try:
        with source_overrides(_absolute_overrides(directory, overrides)):
            staged = stage([directory / path for path in sources], directory / output_dir,
                           kconfig=snapshot_path, tier=tier, prelude=prelude)
            try:
                prepared = prepare_static_forms(staged.forms(), snapshot, tier=staged.tier,
                                                limits=staged.limits, prelude=staged.prelude,
                                                observe=references.append)
            except Diagnostic:
                if not unavailable:
                    raise
            if not unavailable:
                _, warnings = staged.analyze(facts=facts, prepared=prepared)
                issues = _warnings(directory, warnings)
    except (OSError, ValueError) as error:
        issues = (_error(directory, error),)
    return StaticAnalysis(issues + unavailable, snapshot, tuple(references), facts.freeze())


def inspect(arguments: Sequence[str], *, directory: str | Path,
            overrides: Mapping[str, str] | None = None) -> tuple[tuple[Issue, ...], Index]:
    """Like ``check``, and also index what was resolved before any error."""
    directory = Path(directory)
    with _facts.recording() as facts:
        issues = _run(arguments, directory, overrides)
    return issues, _index(directory, facts)


def _maybe(directory: Path, span: Span | None) -> Location | None:
    return None if span is None else _location(directory, span)


def _index(directory: Path, facts: _facts.Facts) -> Index:
    natives = {
        name: NativeInfo(fact.name, fact.id, fact.args, fact.result, fact.effects,
                         fact.binding, fact.c_function, fact.library,
                         _maybe(directory, fact.declaration), _maybe(directory, fact.name_span))
        for name, fact in sorted(facts.natives.items())}
    scopes = {
        _location(directory, Span(file, 0, 0, 1, 1)).file: ScopeInfo(
            frozenset(scope.imports), dict(scope.aliases),
            {alias: _location(directory, span) for alias, span in scope.alias_spans.items()},
            dict(scope.exposed))
        for file, scope in facts.scopes.items()}
    references = tuple(
        Reference(_location(directory, ref.span), ref.kind, ref.name,
                  _maybe(directory, ref.target), ref.detail)
        for ref in facts.references)
    return Index(natives, frozenset(facts.namespaces), scopes, references,
                 {name: _location(directory, span) for name, span in facts.macros.items()},
                 {name: _location(directory, span) for name, span in facts.traits.items()})


def _absolute_overrides(directory: Path, overrides: Mapping[str, str] | None) -> dict[str, str]:
    return {str(directory / path): text for path, text in (overrides or {}).items()}


def _error(directory: Path, exc: OSError | ValueError) -> Issue:
    # Some build steps rewrap a located Diagnostic as a plain ValueError
    # ("raise ... from"); recover the original to keep its span and trace.
    cause = exc
    while cause is not None and not isinstance(cause, Diagnostic):
        cause = cause.__cause__
    return _issue(directory, "error", cause) if cause is not None else Issue("error", str(exc))


def _warnings(directory: Path, warnings: Sequence[Diagnostic | str]) -> tuple[Issue, ...]:
    return tuple(_issue(directory, "warning", warning) if isinstance(warning, Diagnostic)
                 else Issue("warning", str(warning))
                 for warning in warnings)


def _run(arguments: Sequence[str], directory: Path,
         overrides: Mapping[str, str] | None) -> tuple[Issue, ...]:
    parser = make_parser(_Parser)
    try:
        args = parser.parse_args(list(arguments))
        args.source = _absolute(directory, args.source)
        args.out_dir = _absolute(directory, args.out_dir)
        args.trait = _absolute(directory, args.trait)
        args.machine_contract = [_absolute(directory, path) for path in args.machine_contract]
        args.behavior_source = _absolute(directory, args.behavior_source)
        args.known_behavior_source = [_absolute(directory, path) for path in args.known_behavior_source]
        args.vm_source = [_absolute(directory, path) for path in args.vm_source]
        args.kconfig = [_absolute(directory, path) for path in args.kconfig]
        with source_overrides(_absolute_overrides(directory, overrides)):
            result = analyze(parser, args)
    except UsageError as exc:
        return (Issue("error", f"lizpc: {exc}"),)
    except (OSError, ValueError) as exc:
        return (_error(directory, exc),)
    return _warnings(directory, result.warnings)
