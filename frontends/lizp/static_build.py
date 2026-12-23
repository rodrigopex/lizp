"""Generate a standalone C header from evaluated top-level Lizp constants."""

import os
import re
import tempfile
import unicodedata
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

from .native_build import Output, read_source
from .reader import Diagnostic, Limits, Span, Symbol, invalid_utf8, read
from .scalar import Scalar
from .static_eval import ConstantExport, StaticFileResult, evaluate_file
from .static_expand import at_macro_use
from .static_kconfig import Substitution, prepare_static_forms
from .static_prelude import PreludeOptions, static_macro_files
from .static_values import StaticValue, StringValue

if TYPE_CHECKING:
    from .static_instances import StaticNodeResult


_KEY = re.compile(r"[a-z_][a-z0-9_]*\Z", re.ASCII)
_KeyDecl = TypeVar("_KeyDecl", ConstantExport, Symbol)
_HEADER_STRING_BYTES = 1_000_000


def _key_collision(message: str, span: Span, first_span: Span) -> Diagnostic:
    first = first_span.call_origin or first_span
    related = ((first, "First declaration"),) if span.trace or first_span.trace else ()
    if first is not first_span:
        related += ((first_span, "First generated syntax"),)
    return Diagnostic(f"{message} (first at {first.source}:{first.line}:{first.column})",
                      span, related=related)


def _c_keys(declarations: Iterable[_KeyDecl], *, kind: str, scope: str,
            qualified: bool = False) -> dict[str, _KeyDecl]:
    keys: dict[str, _KeyDecl] = {}
    for decl in declarations:
        key = _c_key(decl.name, decl.span, kind=kind, scope=scope, qualified=qualified)
        first = keys.get(key)
        if first is not None:
            raise _key_collision(
                f"{kind} key collision in {scope} after C normalization: "
                f"{first.name} and {decl.name} both normalize to {key}",
                decl.span, first.span)
        keys[key] = decl
    return keys


def _resolve_path(path: str | Path, description: str, *, strict: bool = True) -> Path:
    try:
        return Path(path).resolve(strict=strict)
    except (OSError, RuntimeError, ValueError) as exc:
        raise Diagnostic(f"cannot resolve static {description} path {path}: {exc}") from exc


def _path_exists(path: Path, description: str) -> bool:
    try:
        path.stat()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise Diagnostic(f"cannot inspect static {description} path {path}: {exc}") from exc


def _check_output_directory_path(output_dir: str | Path) -> None:
    path = Path(output_dir)
    if path.is_absolute():
        prefix = Path(path.anchor)
        parts = path.parts[1:]
    else:
        prefix = Path.cwd()
        parts = path.parts

    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not _path_exists(prefix, "output directory"):
                raise Diagnostic(
                    "static --out-dir cannot contain '..' after a nonexistent directory component")
            prefix /= part
            continue
        prefix /= part


def _same_file(first: Path, second: Path) -> bool:
    try:
        return first.samefile(second)
    except FileNotFoundError:
        # A new output or unsaved editor source has no existing file identity.
        return False
    except OSError as exc:
        raise Diagnostic(f"cannot determine static source/output identity: {exc}") from exc


def _planned_alias(first: Path, second: Path) -> bool:
    if first == second:
        return True
    try:
        return first.samefile(second)
    except FileNotFoundError:
        # Neither name needs to exist yet. Conservatively reject case and
        # Unicode normalization variants of a planned path.
        return (unicodedata.normalize("NFD", str(first).casefold())
                == unicodedata.normalize("NFD", str(second).casefold()))


def check_static_paths(sources: Sequence[str | Path], output_dir: str | Path,
                       names: tuple[str, ...], *, kconfig: str | Path | None = None) -> None:
    """Check all input/output and output/output identities without writing."""
    _check_output_directory_path(output_dir)
    # Inspect the original paths: normalizing ".." before following directory
    # symlinks can name a different target.
    outputs = tuple(Path(output_dir) / name for name in names)
    existing = [path for path in outputs if _path_exists(path, "output")]
    if kconfig is not None:
        snapshot = _resolve_path(kconfig, "Kconfig snapshot", strict=False)
        for output in outputs:
            destination = _resolve_path(output, "output", strict=False)
            if _planned_alias(snapshot, destination):
                raise Diagnostic(f"static output would replace its Kconfig snapshot: {kconfig}")
    for source in dict.fromkeys(map(Path, sources)):
        if _path_exists(source, "source"):
            for destination in existing:
                if _same_file(source, destination):
                    raise Diagnostic(f"static output would replace its source file: {source}")
    for prelude in static_macro_files():
        if any(_same_file(prelude, destination) for destination in existing):
            raise Diagnostic(f"static output would replace its compiler prelude: {prelude}")
    for index, first in enumerate(existing):
        for second in existing[index + 1:]:
            if _same_file(first, second):
                raise Diagnostic(f"static outputs alias one another: {first} and {second}")


def read_static_source(source: str | Path, *, limit: int = Limits().source_bytes) -> str:
    try:
        return read_source(source, limit=limit)
    except (UnicodeDecodeError, UnicodeEncodeError) as error:
        raise invalid_utf8(str(source), error, "static source is not valid UTF-8") from error


def analyze_static(source: str | Path, output_dir: str | Path, *, kconfig: str | Path | None = None,
                   tier: str = "builtins", prelude: PreludeOptions = PreludeOptions()
                   ) -> tuple[tuple[Output, ...], tuple[Diagnostic, ...]]:
    """Validate one bounded source and return its deterministic header, without writing."""
    check_static_paths((source,), output_dir, ("lizp_generated.h",), kconfig=kconfig)
    text = read_static_source(source)
    return render_prepared(prepare_static_forms(read(text, str(source)), kconfig,
                                                tier=tier, prelude=prelude))


def render_prepared(prepared: Substitution, *, facts=None):
    try:
        outputs, warnings = render_static(evaluate_file(prepared.forms, facts=facts))
    except Diagnostic as error:
        mapped = at_macro_use(error)
        if mapped is error:
            raise
        raise mapped from error
    return outputs, tuple(at_macro_use(warning, preserve_trace=True) for warning in warnings)


def render_static(result: StaticFileResult) -> tuple[tuple[Output, ...], tuple[Diagnostic, ...]]:
    remaining_string_bytes = _HEADER_STRING_BYTES

    def c_value(cell: StaticValue, span: Span, name: str,
                node: "StaticNodeResult | None" = None) -> str:
        nonlocal remaining_string_bytes
        if isinstance(cell, StringValue):
            octets = cell.value.encode("utf-8")
            if len(octets) > remaining_string_bytes:
                export = f"global constant {name}"
                if node is not None:
                    site = node.name.span
                    loop = f", loop indices {node.loop_indices}" if node.loop_indices else ""
                    export = (f"member {name} of node {node.name.name} at "
                              f"{site.source}:{site.line}:{site.column}{loop}")
                raise Diagnostic(
                    f"static C string export limit exceeded (1,000,000 UTF-8 bytes) at {export}", span)
            remaining_string_bytes -= len(octets)
            return '"' + "".join(f"\\{octet:03o}" for octet in octets) + '"'
        return _c_scalar(cell.type, cell.value)

    keys = _c_keys(result.exports, kind="constant", scope="global constant scope")
    schemas = _c_keys(result.schema_names, kind="schema",
                      scope="declared schema scope", qualified=True)
    labels = _c_keys(
        (node.label for node in result.nodes if node.label is not None),
        kind="label", scope="global label scope")
    sibling_keys: dict[int | None, dict[str, Symbol]] = {}
    node_keys: dict[int, str] = {}
    for index, node in enumerate(result.nodes):
        parent_keys = sibling_keys.setdefault(node.parent, {})
        if node.parent is None:
            sibling_scope = "root siblings"
        else:
            parent = result.nodes[node.parent]
            sibling_scope = (
                f"children of node {parent.name.name} at "
                f"{parent.span.source}:{parent.span.line}:{parent.span.column}")
        key = _c_key(node.name.name, node.name.span, kind="sibling name",
                     scope=sibling_scope)
        first = parent_keys.get(key)
        if first is not None:
            raise _key_collision(
                f"sibling name key collision in {sibling_scope}: "
                f"{first.name} and {node.name.name} both normalize to {key}",
                node.name.span, first.span)
        parent_keys[key] = node.name
        node_keys[index] = key

    handles = {index: f"LZ_STATIC_N{index}" for index in range(len(result.nodes))}
    lines = [
        "/* Generated by lizpc --emit static. */",
        "#ifndef LIZP_GENERATED_H",
        "#define LIZP_GENERATED_H",
        "",
        "#define LZ_STATIC_SECOND(a, b, ...) b",
        "#define LZ_STATIC_PROBE() ~, 1",
        "#define LZ_STATIC_CHECK(...) LZ_STATIC_SECOND(__VA_ARGS__, 0, 0)",
        "#define LZ_STATIC_CAT_I(a, b) a##b",
        "#define LZ_STATIC_CAT(a, b) LZ_STATIC_CAT_I(a, b)",
        "#define LZ_STATIC_CHILD_SELECT_0(node, key) LZ_STATIC_MISSING",
        "#define LZ_STATIC_CHILD_SELECT_1(node, key) LZ_STATIC_CHILD_VALUE(node, key)",
        "#define LZ_STATIC_CHILD_SELECT(has, node, key) "
        "LZ_STATIC_CAT(LZ_STATIC_CHILD_SELECT_, has)(node, key)",
        "#define LZ_STATIC_CHILD_VALUE_I(node, key) LZ_STATIC_CHILD_VALUE_##node##_##key",
        "#define LZ_STATIC_CHILD_VALUE(node, key) LZ_STATIC_CHILD_VALUE_I(node, key)",
        "#define LZ_STATIC_CHILD_I(node, key) "
        "LZ_STATIC_CHILD_SELECT(LZ_STATIC_CHECK(LZ_STATIC_CHILD_MARK_##node##_##key), node, key)",
        "#define LZ_STATIC_CHILD(node, key) LZ_STATIC_CHILD_I(node, key)",
        "#define LZ_STATIC_START_SELECT_0(key) LZ_STATIC_CHILD(LZ_STATIC_ROOT, key)",
        "#define LZ_STATIC_START_SELECT_1(key) LZ_STATIC_START_VALUE(key)",
        "#define LZ_STATIC_START_VALUE_I(key) LZ_STATIC_START_VALUE_##key",
        "#define LZ_STATIC_START_VALUE(key) LZ_STATIC_START_VALUE_I(key)",
        "#define LZ_STATIC_START_I(key) "
        "LZ_STATIC_CAT(LZ_STATIC_START_SELECT_, "
        "LZ_STATIC_CHECK(LZ_STATIC_START_MARK_##key))(key)",
        "#define LZ_STATIC_START(key) LZ_STATIC_START_I(key)",
        "#define LZ_STATIC_LABEL_SELECT_0(key) LZ_STATIC_MISSING",
        "#define LZ_STATIC_LABEL_SELECT_1(key) LZ_STATIC_LABEL_VALUE(key)",
        "#define LZ_STATIC_LABEL_VALUE_I(key) LZ_STATIC_LABEL_VALUE_##key",
        "#define LZ_STATIC_LABEL_VALUE(key) LZ_STATIC_LABEL_VALUE_I(key)",
        "#define LZ_STATIC_LABEL_I(key) "
        "LZ_STATIC_CAT(LZ_STATIC_LABEL_SELECT_, "
        "LZ_STATIC_CHECK(LZ_STATIC_LABEL_MARK_##key))(key)",
        "#define LZ_STATIC_LABEL(key) LZ_STATIC_LABEL_I(key)",
        "#define LZ_STATIC_LOOKUP_SELECT_0(node, key, kind) 0",
        "#define LZ_STATIC_LOOKUP_SELECT_1(node, key, kind) "
        "LZ_STATIC_LOOKUP_VALUE(node, key, kind)",
        "#define LZ_STATIC_LOOKUP_VALUE_I(node, key, kind) "
        "kind##_##node##_##key",
        "#define LZ_STATIC_LOOKUP_VALUE(node, key, kind) "
        "LZ_STATIC_LOOKUP_VALUE_I(node, key, kind)",
        "#define LZ_STATIC_LOOKUP_I(node, key, kind) "
        "LZ_STATIC_CAT(LZ_STATIC_LOOKUP_SELECT_, "
        "LZ_STATIC_CHECK(kind##_MARK_##node##_##key))(node, key, kind)",
        "#define LZ_STATIC_LOOKUP(node, key, kind) LZ_STATIC_LOOKUP_I(node, key, kind)",
        "#define LZ_STATIC_NODE_VALUE_I(node, kind) kind##_##node",
        "#define LZ_STATIC_NODE_VALUE(node, kind) LZ_STATIC_NODE_VALUE_I(node, kind)",
        "#define LZ_STATIC_HAS(node) LZ_STATIC_NODE_VALUE(node, LZ_STATIC_NODE_EXISTS)",
        "#define LZ_STATIC_ENABLED(node) "
        "LZ_STATIC_NODE_VALUE(node, LZ_STATIC_NODE_ENABLED)",
        "#define LZ_STATIC_GET_VALUE_I(node, key, kind) kind##_##node##_##key",
        "#define LZ_STATIC_GET_VALUE(node, key, kind) "
        "LZ_STATIC_GET_VALUE_I(node, key, kind)",
        "#define LZ_STATIC_GET_I(node, key, kind) LZ_STATIC_GET_VALUE(node, key, kind)",
        "#define LZ_STATIC_GET(node, key, kind) LZ_STATIC_GET_I(node, key, kind)",
        "#define LZ_STATIC_PROP_HAS(node, key) "
        "LZ_STATIC_LOOKUP(node, key, LZ_STATIC_PROP_HAS)",
        "#define LZ_STATIC_CONST_HAS(node, key) "
        "LZ_STATIC_LOOKUP(node, key, LZ_STATIC_CONST_HAS)",
        "#define LZ_STATIC_PROP_VALUE(node, key) "
        "LZ_STATIC_GET(node, key, LZ_STATIC_PROP_VALUE)",
        "#define LZ_STATIC_CONST_VALUE(node, key) "
        "LZ_STATIC_GET(node, key, LZ_STATIC_CONST_VALUE)",
        "#define LZ_STATIC_SELECT_0(value, fallback) (fallback)",
        "#define LZ_STATIC_SELECT_1(value, fallback) (value)",
        "#define LZ_STATIC_SELECT_I(has, value, fallback) "
        "LZ_STATIC_CAT(LZ_STATIC_SELECT_, has)(value, fallback)",
        "#define LZ_STATIC_SELECT(has, value, fallback) "
        "LZ_STATIC_SELECT_I(has, value, fallback)",
        "#define LZ_STATIC_NARG_I(_1, _2, _3, _4, _5, _6, _7, _8, "
        "_9, _10, _11, _12, _13, _14, _15, _16, n, ...) n",
        "#define LZ_STATIC_NARG(...) "
        "LZ_STATIC_NARG_I(__VA_ARGS__, 16, 15, 14, 13, 12, 11, 10, 9, "
        "8, 7, 6, 5, 4, 3, 2, 1, 0)",
        "#define LZ_STATIC_PATH_1(a) LZ_STATIC_START(a)",
    ]
    for count in range(2, 17):
        args = [f"a{index}" for index in range(1, count + 1)]
        expression = "LZ_STATIC_START(a1)"
        for key in args[1:]:
            expression = f"LZ_STATIC_CHILD({expression}, {key})"
        lines.append(f"#define LZ_STATIC_PATH_{count}({', '.join(args)}) {expression}")
    lines.extend((
        "#define LZ_STATIC_PATH_DISPATCH_I(n) LZ_STATIC_CAT(LZ_STATIC_PATH_, n)",
        "#define LZ_STATIC_PATH_DISPATCH(n) LZ_STATIC_PATH_DISPATCH_I(n)",
        "#define LZ_FEAT_PATH(...) "
        "LZ_STATIC_PATH_DISPATCH(LZ_STATIC_NARG(__VA_ARGS__))(__VA_ARGS__)",
        "#define LZ_FEAT_LABEL(label) LZ_STATIC_LABEL(label)",
        "#define LZ_FEAT_EXISTS(node) LZ_STATIC_HAS(node)",
        "#define LZ_FEAT_IS_ENABLED(node) LZ_STATIC_ENABLED(node)",
        "#define LZ_STATIC_GLOBAL_VALUE_I(name) LZ_STATIC_GLOBAL_VALUE_##name",
        "#define LZ_STATIC_GLOBAL_PRESENT_I(name) LZ_STATIC_GLOBAL_PRESENT_##name",
        "#define LZ_CONST(name) LZ_STATIC_GLOBAL_VALUE_I(name)",
        "#define LZ_CONST_EXISTS(name) "
        "LZ_STATIC_CHECK(LZ_STATIC_GLOBAL_PRESENT_I(name))",
        "#define LZ_FEAT_PROP_EXISTS(node, name) LZ_STATIC_PROP_HAS(node, name)",
        "#define LZ_FEAT_CONST_EXISTS(node, name) LZ_STATIC_CONST_HAS(node, name)",
        "#define LZ_FEAT_PROP(node, name) LZ_STATIC_PROP_VALUE(node, name)",
        "#define LZ_FEAT_CONST(node, name) LZ_STATIC_CONST_VALUE(node, name)",
        "#define LZ_FEAT_PROP_OR(node, name, fallback) "
        "LZ_STATIC_SELECT(LZ_FEAT_PROP_EXISTS(node, name), "
        "LZ_FEAT_PROP(node, name), fallback)",
        "#define LZ_STATIC_COUNT_SELECT_0(compat) 0UL",
        "#define LZ_STATIC_COUNT_SELECT_1(compat) LZ_STATIC_COMPAT_COUNT_##compat",
        "#define LZ_STATIC_COUNT_ENABLED_SELECT_0(compat) 0UL",
        "#define LZ_STATIC_COUNT_ENABLED_SELECT_1(compat) "
        "LZ_STATIC_COMPAT_ENABLED_##compat",
        "#define LZ_STATIC_ITER_SELECT_0(compat) LZ_STATIC_EMPTY",
        "#define LZ_STATIC_ITER_SELECT_1(compat) LZ_STATIC_ITER_ALL_BODY_##compat",
        "#define LZ_STATIC_ITER_ENABLED_SELECT_0(compat) LZ_STATIC_EMPTY",
        "#define LZ_STATIC_ITER_ENABLED_SELECT_1(compat) LZ_STATIC_ITER_ON_BODY_##compat",
        "#define LZ_STATIC_APPLY(fn, callback) fn(callback)",
        "#define LZ_STATIC_EMPTY(callback)",
        "#define LZ_STATIC_ITER_I(compat) "
        "LZ_STATIC_CAT(LZ_STATIC_ITER_SELECT_, "
        "LZ_STATIC_CHECK(LZ_STATIC_COMPAT_MARK_##compat))(compat)",
        "#define LZ_STATIC_ITER(compat) LZ_STATIC_ITER_I(compat)",
        "#define LZ_STATIC_COUNT(compat) "
        "LZ_STATIC_CAT(LZ_STATIC_COUNT_SELECT_, "
        "LZ_STATIC_CHECK(LZ_STATIC_COMPAT_MARK_##compat))(compat)",
        "#define LZ_FEAT_COUNT(compat) LZ_STATIC_COUNT(compat)",
        "#define LZ_STATIC_COUNT_ENABLED(compat) "
        "LZ_STATIC_CAT(LZ_STATIC_COUNT_ENABLED_SELECT_, "
        "LZ_STATIC_CHECK(LZ_STATIC_COMPAT_MARK_##compat))(compat)",
        "#define LZ_FEAT_COUNT_ENABLED(compat) LZ_STATIC_COUNT_ENABLED(compat)",
        "#define LZ_FEAT_FOREACH(compat, callback) "
        "LZ_STATIC_APPLY(LZ_STATIC_ITER(compat), callback)",
        "#define LZ_FEAT_FOREACH_ENABLED(compat, callback) "
        "LZ_STATIC_APPLY(LZ_STATIC_ITER_ENABLED(compat), callback)",
        "#define LZ_STATIC_ITER_ENABLED_I(compat) "
        "LZ_STATIC_CAT(LZ_STATIC_ITER_ENABLED_SELECT_, "
        "LZ_STATIC_CHECK(LZ_STATIC_COMPAT_MARK_##compat))(compat)",
        "#define LZ_STATIC_ITER_ENABLED(compat) LZ_STATIC_ITER_ENABLED_I(compat)",
    ))
    grouped: dict[str, list[tuple[int, bool]]] = {key: [] for key in schemas}
    for index, node in enumerate(result.nodes):
        handle = handles[index]
        lines.append(f"#define LZ_STATIC_START_MARK_{handle} LZ_STATIC_PROBE()")
        lines.append(f"#define LZ_STATIC_START_VALUE_{handle} {handle}")
        lines.append(f"#define LZ_STATIC_NODE_EXISTS_{handle} 1")
        lines.append(f"#define LZ_STATIC_NODE_ENABLED_{handle} {int(node.enabled)}")
        if node.label is not None:
            label_key = _c_key(node.label.name, node.label.span, kind="label",
                               scope="global label scope")
            lines.append(f"#define LZ_STATIC_LABEL_MARK_{label_key} LZ_STATIC_PROBE()")
            lines.append(f"#define LZ_STATIC_LABEL_VALUE_{label_key} {handle}")
        if node.parent is None:
            parent = "LZ_STATIC_ROOT"
        else:
            parent = handles[node.parent]
        lines.append(f"#define LZ_STATIC_CHILD_MARK_{parent}_{node_keys[index]} "
                     "LZ_STATIC_PROBE()")
        lines.append(f"#define LZ_STATIC_CHILD_VALUE_{parent}_{node_keys[index]} {handle}")
        public = []
        for kind, members in (("PROP", node.properties), ("CONST", node.constants)):
            for name, member in members.items():
                public.append((name, member, kind))
        public_keys: dict[str, tuple[str, object]] = {}
        for name, member, kind in public:
            member_scope = (
                f"public members of node {node.name.name} at "
                f"{node.span.source}:{node.span.line}:{node.span.column}")
            key = _c_key(name, member.span, kind="public member",
                         scope=member_scope)
            first = public_keys.get(key)
            if first is not None:
                first_name, first_span = first
                raise _key_collision(
                    f"public member key collision in {member_scope}: "
                    f"{first_name} and {name} both normalize to {key}",
                    member.span, first_span)
            public_keys[key] = (name, member.span)
            if member.cell is None:
                continue
            value = c_value(member.cell, member.span, name, node)
            lines.append(f"#define LZ_STATIC_{kind}_HAS_MARK_{handle}_{key} "
                         "LZ_STATIC_PROBE()")
            lines.append(f"#define LZ_STATIC_{kind}_HAS_{handle}_{key} 1")
            lines.append(f"#define LZ_STATIC_{kind}_VALUE_{handle}_{key} {value}")
        if node.compatible is not None:
            schema_key = _c_key(node.compatible.name, node.compatible.span,
                                kind="schema", scope="declared schema scope", qualified=True)
            grouped.setdefault(schema_key, []).append((index, node.enabled))
    for key in keys:
        export = keys[key]
        lines.append(f"#define LZ_STATIC_GLOBAL_PRESENT_{key} LZ_STATIC_PROBE()")
        lines.append(f"#define LZ_STATIC_GLOBAL_VALUE_{key} "
                     f"{c_value(export.cell, export.span, export.name)}")
    for key in schemas:
        entries = grouped[key]
        enabled = [(index, flag) for index, flag in entries if flag]
        lines.append(f"#define LZ_STATIC_COMPAT_MARK_{key} LZ_STATIC_PROBE()")
        lines.append(f"#define LZ_STATIC_COMPAT_COUNT_{key} {len(entries)}UL")
        lines.append(f"#define LZ_STATIC_COMPAT_ENABLED_{key} {len(enabled)}UL")
        all_items = " ".join(f"callback({handles[index]})" for index, _ in entries)
        enabled_items = " ".join(f"callback({handles[index]})" for index, _ in enabled)
        lines.append(f"#define LZ_STATIC_ITER_ALL_BODY_{key}(callback) {all_items}")
        lines.append(f"#define LZ_STATIC_ITER_ON_BODY_{key}(callback) {enabled_items}")
    lines.extend((
        "#define LZ_STATIC_MISSING LZ_STATIC_MISSING",
        "#define LZ_STATIC_START_MARK_LZ_STATIC_MISSING LZ_STATIC_PROBE()",
        "#define LZ_STATIC_START_VALUE_LZ_STATIC_MISSING LZ_STATIC_MISSING",
        "#define LZ_STATIC_NODE_EXISTS_LZ_STATIC_MISSING 0",
        "#define LZ_STATIC_NODE_ENABLED_LZ_STATIC_MISSING 0",
        "",
        "#endif /* LIZP_GENERATED_H */",
        "",
    ))
    return (("lizp_generated.h", "\n".join(lines), "ascii"),), result.warnings


def _c_scalar(typ: Scalar, value: int) -> str:
    if typ is Scalar.BOOL:
        return "1" if value else "0"
    if typ is Scalar.U32:
        return f"{value}UL"
    if value == -(1 << 31):
        return "(-2147483648LL)"
    return f"({value}LL)"


def _c_key(name: str, span, *, kind: str, scope: str, qualified: bool = False) -> str:
    key = name.replace("-", "_")
    if qualified:
        key = key.replace(".", "_")
    if not _KEY.fullmatch(key):
        raise Diagnostic(
            f"{kind} name cannot be represented as a C key in {scope}: {name}", span)
    return key


def write_static_header(output_dir: str | Path, outputs: tuple[Output, ...],
                        source: str | Path, *, kconfig: str | Path | None = None) -> None:
    """Atomically replace the one validated generated header."""
    if len(outputs) != 1 or outputs[0][0] != "lizp_generated.h":
        raise ValueError("static output must contain exactly lizp_generated.h")
    _, content, encoding = outputs[0]
    if not isinstance(content, str) or encoding != "ascii":
        raise ValueError("static header must be ASCII text")
    write_static_output(output_dir, outputs[0], (source,), (), kconfig=kconfig)


def write_static_output(output_dir: str | Path, output: Output, sources: Sequence[str | Path],
                        other_outputs: tuple[str, ...], *, kconfig: str | Path | None = None) -> None:
    """Publish one staged text artifact using the static backend's path checks."""
    name, content, encoding = output
    if not isinstance(content, str) or encoding is None:
        raise ValueError("static output must be text with a specified encoding")
    names = (name, *other_outputs)
    check_static_paths(sources, output_dir, names, kconfig=kconfig)
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    directory = _resolve_path(directory, "output directory")
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=f".{Path(name).stem}.", dir=directory)
        with os.fdopen(descriptor, "w", encoding=encoding, newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        check_static_paths(sources, directory, names, kconfig=kconfig)
        os.replace(temporary, directory / name)
    except BaseException:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
        raise
