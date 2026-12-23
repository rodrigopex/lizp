"""Lizp language server over stdio (pygls).

Check recorded build contexts with the text of all open buffers. Static
composition results also supply source-position hover and Kconfig completion.
"""

import asyncio
from dataclasses import dataclass, replace
from functools import cache
import logging
import os
import stat

from lsprotocol import types
from pygls.lsp.server import LanguageServer
from pygls.uris import from_fs_path, to_fs_path

from ..analysis import Issue, Location, StaticAnalysis, check, inspect_static
from ..reader import Diagnostic as ReaderDiagnostic
from ..reader import Limits, read
from ..scalar import Scalar
from ..static_compose import COMBINED, HEADER
from ..static_diagnostics import bounded_text
from ..static_facts import placement
from ..static_kconfig import SnapshotInput, completion_prefix, read_snapshot_input, substitute_kconfig
from ..static_prelude import read_prelude, static_macro_files
from ..static_syntax import SCHEMA_INCLUDE
from .context import BuildContext, Contexts, StaticComposition, stamp
from .syntax import TOKEN_TYPES, Lines, folding_ranges, outline, schema_include_completion, semantic_tokens

LANGUAGE_ID = "lizp"
SYNTAX_DELAY_SECONDS = 0.15
REFRESH_SECONDS = 0.5
HOVER_RESULTS_PER_BUILD = 32
HOVER_LOOP_EXAMPLES = 3
NO_CONTEXT = "no-build-context"
SYMBOL_KINDS = {
    "behavior": types.SymbolKind.Class, "vm": types.SymbolKind.Object,
    "trait": types.SymbolKind.Interface, "native": types.SymbolKind.Function,
    "macro": types.SymbolKind.Function, "entry": types.SymbolKind.Method,
    "event": types.SymbolKind.Event, "variable": types.SymbolKind.Variable,
    "constant": types.SymbolKind.Constant, "function": types.SymbolKind.Function,
    "import": types.SymbolKind.Module, "interface": types.SymbolKind.Interface,
}
LEGEND = types.SemanticTokensLegend(token_types=list(TOKEN_TYPES), token_modifiers=[])

log = logging.getLogger(__name__)


@dataclass
class RefreshPlan:
    overrides: dict[str, str]
    contexts: dict[str, list[BuildContext]]
    inputs: dict[BuildContext, tuple[str, ...]]
    revisions: dict[BuildContext, tuple]
    problems: set[str]
    snapshots: dict[str, SnapshotInput]


def _plan(overrides, roots, configured):
    databases = Contexts()
    contexts, revisions, inputs, snapshots = {}, {}, {}, {}
    problems = set()
    macro_revisions = {}
    for file in overrides:
        contexts[file], rejected = databases.commands_for(file, roots, configured)
        problems.update(rejected)
        for command in contexts[file]:
            if command in revisions:
                continue
            inputs[command] = command.inputs
            sources = command.sources if isinstance(command, StaticComposition) else command.inputs
            revision = []
            for source in sources:
                real = os.path.realpath(source)
                revision.append((real, overrides[real]) if real in overrides else stamp(source))
            if command.uses_static_macros:
                enabled = command.uses_prelude
                if enabled not in macro_revisions:
                    try:
                        content = read_prelude(enabled).revision
                    except ReaderDiagnostic as error:
                        content = str(error)
                    macro_revisions[enabled] = (content, *(stamp(path) for path in static_macro_files(enabled)))
                revision.append(macro_revisions[enabled])
            if isinstance(command, StaticComposition):
                paths = (command.out_dir, *(os.path.join(command.out_dir, name)
                                             for name in (COMBINED, HEADER)))
                if command.kconfig is not None:
                    snapshot = command.kconfig
                    if snapshot not in snapshots:
                        snapshots[snapshot] = read_snapshot_input(snapshot)
                    revision.extend((stamp(snapshot), snapshots[snapshot]))
                revision.extend(map(stamp, paths))
            revisions[command] = (*revision, databases.revision(command.origin))
    return RefreshPlan(overrides, contexts, inputs, revisions, problems, snapshots)


def _context_label(context, result):
    output = bounded_text(os.path.realpath(context.out_dir), 512)
    board = result.snapshot.board if result.snapshot else None
    board = f" ({bounded_text(board, 256)})" if board else ""
    return f"{output}{board} [{bounded_text(context.origin, 512)}]"


def _value_text(typ, value):
    if typ is Scalar.BOOL:
        return "t (true)" if value else "nil (false)"
    return bounded_text(value, 256, quoted=True) if isinstance(value, str) else str(value)


class LizpServer(LanguageServer):
    def __init__(self):
        super().__init__("lizp-lsp", "0.1.0")
        self.configured: tuple[str, ...] = ()
        self.analysis: dict[BuildContext, tuple[tuple, StaticAnalysis | tuple[Issue, ...]]] = {}
        self.matches: dict[str, list[BuildContext]] = {}
        self.published: dict[str, list[types.Diagnostic]] = {}
        self.problems: set[str] = set()
        self.last_plan: RefreshPlan | None = None
        self.pending: asyncio.TimerHandle | None = None
        self.watch: asyncio.Task | None = None
        self.check_lock = asyncio.Lock()

    # Documents and positions -------------------------------------------------

    def open_documents(self) -> dict[str, object]:
        documents = {}
        for uri, document in self.workspace.text_documents.items():
            path = to_fs_path(uri)
            if path is not None and (document.language_id == LANGUAGE_ID or path.endswith(".lizp")):
                documents[os.path.realpath(path)] = document
        return documents

    def text_of(self, path: str) -> str:
        document = self.open_documents().get(path)
        if document is not None:
            return document.source
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
            try:
                if stat.S_ISREG(os.fstat(fd).st_mode):
                    with open(fd, encoding="utf-8", errors="replace", newline="", closefd=False) as stream:
                        return stream.read(Limits().source_bytes)
            finally:
                os.close(fd)
        except OSError:
            pass
        return ""

    def uri_of(self, path: str) -> str:
        document = self.open_documents().get(path)
        return document.uri if document is not None else from_fs_path(path)

    def position(self, lines: Lines, offset: int) -> types.Position:
        line, before = lines.line_col(offset)
        return types.Position(line, self.workspace.position_codec.client_num_units(before))

    def range(self, lines: Lines, start: int, end: int) -> types.Range:
        return types.Range(self.position(lines, start), self.position(lines, end))

    def offset(self, lines: Lines, position: types.Position) -> int | None:
        if not 0 <= position.line < len(lines.starts) or position.character < 0:
            return None
        start = lines.starts[position.line]
        end = (lines.starts[position.line + 1] if position.line + 1 < len(lines.starts)
               else len(lines.text))
        line = lines.text[start:end].rstrip("\r\n")
        if position.character > self.workspace.position_codec.client_num_units(line):
            return None
        local = self.workspace.position_codec.position_from_client_units(
            [line], types.Position(0, position.character))
        return start + local.character

    def roots(self) -> list[str]:
        roots = [to_fs_path(folder.uri) for folder in self.workspace.folders.values()]
        if self.workspace.root_path:
            roots.append(self.workspace.root_path)
        return [root for root in roots if root]

    # Diagnostics -------------------------------------------------------------

    def diagnostic(self, issue: Issue, fallback: str, source: str) -> tuple[str, types.Diagnostic]:
        """Convert an issue to (real path, LSP diagnostic); unlocated issues go to ``fallback``."""
        location = issue.location
        path = os.path.realpath(location.file) if location else fallback
        files = {}

        def source_range(file: str, start: int, end: int) -> types.Range:
            if start == end == 0:
                return types.Range(types.Position(0, 0), types.Position(0, 0))
            if file not in files:
                files[file] = Lines(self.text_of(file))
            return self.range(files[file], start, end)

        where = source_range(path, location.start, location.end) if location else source_range(path, 0, 0)
        related = []
        for frame, label in (*((frame, "expanded from here") for frame in issue.trace), *issue.related):
            frame_path = os.path.realpath(frame.file)
            related.append(types.DiagnosticRelatedInformation(
                location=types.Location(uri=self.uri_of(frame_path),
                                        range=source_range(frame_path, frame.start, frame.end)),
                message=label))
        severity = (types.DiagnosticSeverity.Error if issue.severity == "error"
                    else types.DiagnosticSeverity.Warning)
        return path, types.Diagnostic(
            range=where, message=issue.message, severity=severity, code=issue.code,
            source=source, related_information=related or None)

    def check_syntax(self, path: str, text: str, *, no_context: bool) -> list[types.Diagnostic]:
        try:
            forms = read(text, path)
        except ReaderDiagnostic as exc:
            location = (Location(path, exc.span.start, exc.span.end, exc.span.line, exc.span.column)
                        if exc.span is not None else None)
            _, found = self.diagnostic(Issue("error", exc.message, exc.code, location), path, "lizp")
            return [found]
        if no_context and "kconfig." in text.lower():
            references = []
            try:
                substitute_kconfig(forms, observe=references.append, complete_prelude=True)
            except ReaderDiagnostic:
                pass
            if references:
                span = references[0].span
                loc = Location(path, span.start, span.end, span.line, span.column)
                _, found = self.diagnostic(Issue("error", "Kconfig configuration unavailable: "
                                                 "no recorded build context covers this file",
                                                 "kconfig-unavailable", loc), path, "lizp")
                return [found]
        return []

    def schedule(self):
        if self.pending is not None:
            self.pending.cancel()
        self.pending = asyncio.get_running_loop().call_later(
            SYNTAX_DELAY_SECONDS, lambda: asyncio.create_task(self.refresh()))

    async def watch_inputs(self):
        # Some clients don't support dynamic watched-file registration. Poll
        # only while Lizp documents are open; unchanged inputs aren't compiled.
        while self.open_documents():
            await asyncio.sleep(REFRESH_SECONDS)
            await self.refresh()

    def plan(self):
        overrides = {path: doc.source for path, doc in self.open_documents().items()}
        return _plan(overrides, self.roots(), self.configured)

    async def refresh(self, *, force=False) -> None:
        async with self.check_lock:
            plan = self.plan()
            while force or plan != self.last_plan:
                results = {}
                for command, revision in plan.revisions.items():
                    cached = self.analysis.get(command)
                    if force or cached is None or cached[0] != revision:
                        cached = revision, await self.run_check(command, plan)
                    results[command] = cached
                # Editor notifications can arrive while the compiler is in
                # the worker. Never publish an obsolete plan or its ranges.
                current = self.plan()
                if current == plan:
                    self.last_plan, self.analysis, self.matches = plan, results, plan.contexts
                    self.publish_plan(plan)
                    break
                plan, force = current, False

    def publish_plan(self, plan: RefreshPlan):
        for problem in sorted(plan.problems - self.problems):
            self.window_log_message(types.LogMessageParams(types.MessageType.Warning, problem))
        self.problems = plan.problems
        by_file = {}
        for path, text in plan.overrides.items():
            no_context = not plan.contexts[path]
            found = by_file[path] = self.check_syntax(path, text, no_context=no_context)
            if no_context:
                found.append(types.Diagnostic(
                    range=types.Range(types.Position(0, 0), types.Position(0, 0)),
                    severity=types.DiagnosticSeverity.Information, code=NO_CONTEXT,
                    source="lizp", message=(
                        "No lizp_commands.json covers this file. Configure a build separately "
                        "or set commandsDir to its build directory.")))
        for command, (_, result) in self.analysis.items():
            opened = [path for path in plan.inputs[command] if path in plan.overrides]
            if not opened:
                continue
            static = isinstance(result, StaticAnalysis)
            for issue in result.issues if static else result:
                if issue.location is not None and command.uses_static_macros and any(
                        os.path.realpath(issue.location.file) == os.path.realpath(path)
                        for path in static_macro_files(command.uses_prelude)):
                    issue = replace(issue, location=None,
                                    related=(*issue.related, (issue.location, "Compiler prelude")))
                # An unlocated failure invalidates each open fragment in
                # this composition, but should not mask another context.
                fallbacks = opened if static and issue.location is None else opened[:1]
                for fallback in fallbacks:
                    path, diagnostic = self.diagnostic(issue, fallback, "lizpc")
                    if static:
                        diagnostic.message += f"\nBuild: {_context_label(command, result)}"
                    by_file.setdefault(path, []).append(diagnostic)
        previous = self.published
        self.published = by_file
        for path in sorted(by_file.keys() | previous.keys()):
            diagnostics = by_file.get(path, [])
            if path not in previous or diagnostics != previous[path]:
                self.text_document_publish_diagnostics(types.PublishDiagnosticsParams(
                    uri=self.uri_of(path), diagnostics=diagnostics))

    async def run_check(self, command: BuildContext, plan: RefreshPlan):
        try:
            if isinstance(command, StaticComposition):
                return await asyncio.to_thread(inspect_static, command.sources,
                                               directory=command.directory,
                                               output_dir=command.out_dir, kconfig=command.kconfig,
                                               tier=command.tier, prelude=command.prelude,
                                               overrides=plan.overrides,
                                               snapshot_input=plan.snapshots.get(command.kconfig))
            return await asyncio.to_thread(check, command.arguments,
                                           directory=command.directory, overrides=plan.overrides)
        except Exception:  # A compiler bug must not stop the server or log input data.
            self.window_log_message(types.LogMessageParams(
                types.MessageType.Error, "Internal error while checking Lizp build context"))
            issues = (Issue("error", "internal lizp-lsp error"),)
            return StaticAnalysis(issues, None, (), ()) if isinstance(command, StaticComposition) else issues

    def static_results(self, path: str):
        for context in self.matches.get(path, ()):
            if isinstance(context, StaticComposition):
                yield context, self.analysis[context][1]


server = LizpServer()


def _path(uri: str) -> str | None:
    path = to_fs_path(uri)
    return os.path.realpath(path) if path else None


@server.feature(types.INITIALIZE)
def initialize(ls: LizpServer, params: types.InitializeParams):
    options = params.initialization_options or {}
    configured = options.get("commandsDir") if isinstance(options, dict) else None
    if isinstance(configured, str):
        configured = [configured]
    ls.configured = tuple(os.path.expanduser(item) for item in configured or ()
                          if isinstance(item, str))


@server.feature(types.TEXT_DOCUMENT_DID_OPEN)
async def did_open(ls: LizpServer, params: types.DidOpenTextDocumentParams):
    path = _path(params.text_document.uri)
    if path:
        if ls.watch is None or ls.watch.done():
            ls.watch = asyncio.create_task(ls.watch_inputs())
        await ls.refresh()


@server.feature(types.TEXT_DOCUMENT_DID_CHANGE)
def did_change(ls: LizpServer, params: types.DidChangeTextDocumentParams):
    if _path(params.text_document.uri):
        ls.schedule()


@server.feature(types.TEXT_DOCUMENT_DID_SAVE)
async def did_save(ls: LizpServer, params: types.DidSaveTextDocumentParams):
    if _path(params.text_document.uri):
        await ls.refresh(force=True)


@server.feature(types.TEXT_DOCUMENT_DID_CLOSE)
async def did_close(ls: LizpServer, params: types.DidCloseTextDocumentParams):
    path = _path(params.text_document.uri)
    if path:
        ls.published.pop(path, None)
        ls.last_plan = None
        ls.text_document_publish_diagnostics(
            types.PublishDiagnosticsParams(uri=params.text_document.uri, diagnostics=[]))
        await ls.refresh()


@server.feature(types.TEXT_DOCUMENT_HOVER)
async def hover(ls: LizpServer, params: types.HoverParams):
    path = _path(params.text_document.uri)
    if path is None:
        return None
    await ls.refresh()
    lines = Lines(ls.text_of(path))
    offset = ls.offset(lines, params.position)
    if offset is None:
        return None

    real = cache(os.path.realpath)

    def covers(span):
        return span.start <= offset < span.end and real(span.source) == path

    def location(span):
        at = f"{bounded_text(span.source, 256)}:{span.line}:{span.column}"
        return f"{at}, fragment #{span.fragment}" if span.fragment is not None else at

    def expansion(span):
        return f" (expansion at {location(span.trace[0])})" if span.trace else ""

    sections = []
    hovered = None
    for context, result in ls.static_results(path):
        entries = []
        repeated = sum(real(source) == path for source in context.sources) > 1
        skipped = 0
        for ref in result.kconfig_references:
            if not covers(ref.span):
                continue
            hovered = ref.span
            if len(entries) == HOVER_RESULTS_PER_BUILD:
                skipped += 1
                continue
            fragment = f" (fragment #{ref.span.fragment})" if repeated else ""
            title = f"kconfig.{ref.key} (CONFIG_{ref.key}){fragment}"
            if ref.origin is None:
                state = "unknown key" if result.snapshot else "configuration unavailable"
            else:
                record = ref.origin.symbol
                mapped = record.mapped_type.value if record.mapped_type is not None else "none"
                state = f"Kconfig {record.declared_type} → {mapped}; {record.state}"
                if record.value is not None:
                    state += f": {_value_text(record.value.type, record.value.value)}"
                elif record.reason is not None:
                    state += f" ({record.reason})"
            entries.append(f"{title}: {state}{expansion(ref.span)}")
        if skipped:
            entries.append(f"{skipped} more fragment occurrences omitted")
        # Group equivalent loop visits before formatting. A valid input can
        # evaluate the same written reference tens of thousands of times.
        groups = {}
        for ref in result.references:
            if not covers(ref.span):
                continue
            hovered = ref.span
            key = (ref.name, ref.type, ref.value, ref.span.fragment,
                   placement(ref.target), placement(ref.instance), id(ref.span) if ref.span.trace else None)
            if key not in groups:
                groups[key] = ref, []
            _, visits = groups[key]
            visits.append(ref.indices)
        shown = 0
        for ref, visits in groups.values():
            if shown == HOVER_RESULTS_PER_BUILD:
                break
            shown += 1
            typ = ref.type.value if ref.type is not None else "type not established"
            value = _value_text(ref.type, ref.value) if ref.value is not None else "not evaluated"
            detail = f"{ref.name}: {typ} = {value}"
            if repeated:
                detail += f" (fragment #{ref.span.fragment})"
            detail += expansion(ref.span)
            if visits[0]:
                examples = ", ".join(map(str, visits[:HOVER_LOOP_EXAMPLES]))
                omitted = f", {len(visits) - HOVER_LOOP_EXAMPLES} more" if len(visits) > HOVER_LOOP_EXAMPLES else ""
                detail += f" (loop indices {examples}{omitted})"
            if ref.instance is not None:
                detail += f" (instance at {location(ref.instance)})"
            if ref.target is not None:
                detail += f"\nDeclared at {location(ref.target)}"
            entries.append(detail)
        if shown < len(groups):
            entries.append(f"{len(groups) - shown} more distinct results omitted")
        if entries:
            sections.append("\n".join([f"Build: {_context_label(context, result)}", *entries]))
    if hovered is None:
        return None
    return types.Hover(types.MarkupContent(types.MarkupKind.PlainText, "\n\n".join(sections)),
                       range=ls.range(lines, hovered.start, hovered.end))


@server.feature(types.TEXT_DOCUMENT_COMPLETION, types.CompletionOptions(trigger_characters=[".", ":"]))
async def completion(ls: LizpServer, params: types.CompletionParams):
    path = _path(params.text_document.uri)
    if path is None:
        return []
    await ls.refresh()
    lines = Lines(ls.text_of(path))
    offset = ls.offset(lines, params.position)
    if offset is None:
        return []
    include_range = schema_include_completion(lines.text, offset)
    if include_range is not None:
        return [types.CompletionItem(label=SCHEMA_INCLUDE, kind=types.CompletionItemKind.Keyword,
                                     detail="Include one parent schema",
                                     text_edit=types.TextEdit(ls.range(lines, *include_range), SCHEMA_INCLUDE))]
    plain_prefix = completion_prefix(lines.text, offset)
    grouped_prefix = plain_prefix or completion_prefix(lines.text, offset, prelude=True)
    if grouped_prefix is None:
        return []
    key, end = grouped_prefix
    replacing = ls.range(lines, offset - len(key), end)
    offered = {}
    for context, result in ls.static_results(path):
        if result.snapshot is None or (plain_prefix is None and not context.prelude.enabled):
            continue
        label = _context_label(context, result)
        for name, record in result.snapshot.symbols.items():
            if name.startswith(key) and record.state == "resolved":
                offered.setdefault(name, []).append(label)
    return [types.CompletionItem(label=name, sort_text=name, kind=types.CompletionItemKind.Constant,
                                 detail="Builds: " + "; ".join(offered[name]),
                                 text_edit=types.TextEdit(replacing, name))
            for name in sorted(offered)]


@server.feature(types.TEXT_DOCUMENT_SEMANTIC_TOKENS_FULL, LEGEND)
def semantic_tokens_full(ls: LizpServer, params: types.SemanticTokensParams):
    document = ls.workspace.get_text_document(params.text_document.uri)
    text = document.source
    lines = Lines(text)
    data, previous_line, previous_start = [], 0, 0
    for start, end, kind in semantic_tokens(text):
        piece = text[start:end]
        cut = piece.find("\r")  # A lone CR ends an LSP line; tokens are single-line.
        if cut >= 0:
            piece = piece[:cut]
        line, before = lines.line_col(start)
        column = ls.workspace.position_codec.client_num_units(before)
        length = ls.workspace.position_codec.client_num_units(piece)
        if length == 0:
            continue
        delta_line = line - previous_line
        delta_start = column - previous_start if delta_line == 0 else column
        data.extend((delta_line, delta_start, length, TOKEN_TYPES.index(kind), 0))
        previous_line, previous_start = line, column
    return types.SemanticTokens(data=data)


@server.feature(types.TEXT_DOCUMENT_FOLDING_RANGE)
def folding_range(ls: LizpServer, params: types.FoldingRangeParams):
    text = ls.workspace.get_text_document(params.text_document.uri).source
    return [types.FoldingRange(start_line=first, end_line=last)
            for first, last in folding_ranges(text)]


@server.feature(types.TEXT_DOCUMENT_DOCUMENT_SYMBOL)
def document_symbol(ls: LizpServer, params: types.DocumentSymbolParams):
    text = ls.workspace.get_text_document(params.text_document.uri).source
    lines = Lines(text)

    def convert(symbol):
        return types.DocumentSymbol(
            name=symbol.name, kind=SYMBOL_KINDS[symbol.kind], detail=symbol.kind,
            range=ls.range(lines, symbol.start, symbol.end),
            selection_range=ls.range(lines, symbol.name_start, symbol.name_end),
            children=[convert(child) for child in symbol.children] or None)
    return [convert(symbol) for symbol in outline(text)]


def main() -> None:
    logging.basicConfig(level=logging.WARNING)  # Logging goes to stderr, never stdout.
    server.start_io()
