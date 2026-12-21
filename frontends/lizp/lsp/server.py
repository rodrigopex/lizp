"""Lizp language server over stdio (pygls).

As the user types, the server reports reader errors and serves semantic
tokens, folding ranges and the outline. On open and save it checks each
recorded build context that reads the file (``lizp_commands.json``) with
the text of all open buffers, and reports the compiler's first error and its
warnings in the files they belong to.
"""

import asyncio
import logging
import os
import traceback

from lsprotocol import types
from pygls.lsp.server import LanguageServer
from pygls.uris import from_fs_path, to_fs_path

from ..analysis import Issue, Location, check, check_static
from ..reader import Diagnostic as ReaderDiagnostic
from ..reader import Limits, read
from .context import BuildContext, Contexts, StaticComposition
from .syntax import TOKEN_TYPES, Lines, folding_ranges, outline, semantic_tokens

LANGUAGE_ID = "lizp"
SYNTAX_DELAY_SECONDS = 0.15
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


class LizpServer(LanguageServer):
    def __init__(self):
        super().__init__("lizp-lsp", "0.1.0")
        self.contexts = Contexts()
        self.configured: tuple[str, ...] = ()
        # Diagnostics by real path: reader errors, and compiler results per command.
        self.syntax: dict[str, list[types.Diagnostic]] = {}
        self.semantic: dict[str, dict[BuildContext | str, list[types.Diagnostic]]] = {}
        self.compositions: dict[str, set[StaticComposition]] = {}
        self.pending: dict[str, asyncio.Task] = {}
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
            with open(path, encoding="utf-8", errors="replace", newline="") as stream:
                return stream.read(Limits().source_bytes)
        except OSError:
            return ""

    def uri_of(self, path: str) -> str:
        document = self.open_documents().get(path)
        return document.uri if document is not None else from_fs_path(path)

    def position(self, lines: Lines, offset: int) -> types.Position:
        line, before = lines.line_col(offset)
        return types.Position(line, self.workspace.position_codec.client_num_units(before))

    def range(self, lines: Lines, start: int, end: int) -> types.Range:
        return types.Range(self.position(lines, start), self.position(lines, end))

    def roots(self) -> list[str]:
        roots = [to_fs_path(folder.uri) for folder in self.workspace.folders.values()]
        if self.workspace.root_path:
            roots.append(self.workspace.root_path)
        return [root for root in roots if root]

    # Diagnostics -------------------------------------------------------------

    def publish(self, path: str) -> None:
        diagnostics = list(self.syntax.get(path, ()))
        for found in self.semantic.get(path, {}).values():
            diagnostics.extend(found)
        self.text_document_publish_diagnostics(
            types.PublishDiagnosticsParams(uri=self.uri_of(path), diagnostics=diagnostics))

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
        for frame in issue.trace:
            frame_path = os.path.realpath(frame.file)
            related.append(types.DiagnosticRelatedInformation(
                location=types.Location(uri=self.uri_of(frame_path),
                                        range=source_range(frame_path, frame.start, frame.end)),
                message="expanded from here"))
        severity = (types.DiagnosticSeverity.Error if issue.severity == "error"
                    else types.DiagnosticSeverity.Warning)
        return path, types.Diagnostic(
            range=where, message=issue.message, severity=severity, code=issue.code,
            source=source, related_information=related or None)

    def check_syntax(self, path: str) -> None:
        text = self.text_of(path)
        try:
            read(text, path)
            self.syntax[path] = []
        except ReaderDiagnostic as exc:
            location = (Location(path, exc.span.start, exc.span.end, exc.span.line, exc.span.column)
                        if exc.span is not None else None)
            _, found = self.diagnostic(Issue("error", exc.message, exc.code, location), path, "lizp")
            self.syntax[path] = [found]
        self.publish(path)

    def schedule_syntax(self, path: str) -> None:
        pending = self.pending.pop(path, None)
        if pending is not None:
            pending.cancel()

        async def later():
            await asyncio.sleep(SYNTAX_DELAY_SECONDS)
            self.pending.pop(path, None)
            self.check_syntax(path)
        self.pending[path] = asyncio.ensure_future(later())

    async def check_semantics(self, path: str) -> None:
        async with self.check_lock:
            commands, problems = self.contexts.commands_for(path, self.roots(), self.configured)
            for problem in problems:
                self.window_log_message(types.LogMessageParams(types.MessageType.Warning, problem))
            touched = {path}
            self.semantic.setdefault(path, {}).pop(NO_CONTEXT, None)
            for origin, previous in tuple(self.compositions.items()):
                obsolete = previous.difference(self.contexts.compositions_at(origin))
                for old in obsolete:
                    for file in old.inputs:
                        if self.semantic.get(file, {}).pop(old, None) is not None:
                            touched.add(file)
                previous.difference_update(obsolete)
                if not previous:
                    del self.compositions[origin]
            if not commands:
                self.semantic[path][NO_CONTEXT] = [types.Diagnostic(
                    range=types.Range(types.Position(0, 0), types.Position(0, 0)),
                    severity=types.DiagnosticSeverity.Information, code=NO_CONTEXT,
                    source="lizp", message=(
                        "No lizp_commands.json covers this file: run west build, or set "
                        "commandsDir to its build directory. Only syntax errors are shown."))]
            overrides = {open_path: document.source
                         for open_path, document in self.open_documents().items()}
            for command in commands:
                found = await self.run_check(command, overrides)
                if isinstance(command, StaticComposition):
                    self.compositions.setdefault(command.origin, set()).add(command)
                key = command
                by_file = {input_path: [] for input_path in command.inputs}
                for issue in found:
                    file, diagnostic = self.diagnostic(issue, path, "lizpc")
                    by_file.setdefault(file, []).append(diagnostic)
                for file, diagnostics in by_file.items():
                    self.semantic.setdefault(file, {})[key] = diagnostics
                    touched.add(file)
            for file in sorted(touched):
                self.publish(file)

    async def run_check(self, command: BuildContext, overrides) -> tuple[Issue, ...]:
        try:
            if isinstance(command, StaticComposition):
                return await asyncio.to_thread(check_static, command.sources,
                                               directory=command.directory,
                                               output_dir=command.out_dir, overrides=overrides)
            return await asyncio.to_thread(check, command.arguments,
                                           directory=command.directory, overrides=overrides)
        except Exception as exc:  # A compiler bug must not stop the server.
            self.window_log_message(types.LogMessageParams(
                types.MessageType.Error, traceback.format_exc()))
            return (Issue("error", f"internal lizp-lsp error: {exc!r}"),)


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
        ls.check_syntax(path)
        await ls.check_semantics(path)


@server.feature(types.TEXT_DOCUMENT_DID_CHANGE)
def did_change(ls: LizpServer, params: types.DidChangeTextDocumentParams):
    path = _path(params.text_document.uri)
    if path:
        ls.schedule_syntax(path)


@server.feature(types.TEXT_DOCUMENT_DID_SAVE)
async def did_save(ls: LizpServer, params: types.DidSaveTextDocumentParams):
    path = _path(params.text_document.uri)
    if path:
        ls.check_syntax(path)
        await ls.check_semantics(path)


@server.feature(types.TEXT_DOCUMENT_DID_CLOSE)
def did_close(ls: LizpServer, params: types.DidCloseTextDocumentParams):
    path = _path(params.text_document.uri)
    if path:
        pending = ls.pending.pop(path, None)
        if pending is not None:
            pending.cancel()
        ls.syntax.pop(path, None)
        ls.semantic.pop(path, None)
        ls.text_document_publish_diagnostics(
            types.PublishDiagnosticsParams(uri=params.text_document.uri, diagnostics=[]))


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
