"""Compile Lizp with native declarations and generate package C authority."""

from __future__ import annotations

import json
import os
import re
import stat
import unicodedata
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Generic, TypeVar

from tools import bvm_package

from .ir import Native, Profile, Scalar
from .lower import lower_forms, lower_sources
from . import facts as _facts
from .macros import head
from .options import (
    BINDING_KINDS, DEFNATIVE_OPTIONS, DEFNATIVE_REQUIRED, EFFECTS, NATIVE_KINDS,
    NATIVE_OPTIONS, PROFILES,
)
from .package import emit_package
from .reader import Diagnostic, Limits, ListNode, Literal, Symbol, read
from .resolve import EntryBinding, FixtureExports, FixtureInterface, RESERVED_NAMES, TYPE_NAMES

MAX_NAME_LENGTH = 256
MAX_NAMESPACE_SEGMENTS = 16

_EFFECTS = EFFECTS
_PROFILES = PROFILES
_SEGMENT = re.compile(r"[a-z][a-z0-9_-]*\Z", re.ASCII)
_C_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]*\Z", re.ASCII)
_C_KEYWORDS = frozenset("""
    auto break case char const continue default do double else enum extern float
    for goto if inline int long register restrict return short signed sizeof
    static struct switch typedef union unsigned void volatile while _Alignas
    _Alignof _Atomic _Bool _Complex _Generic _Imaginary _Noreturn _Static_assert
    _Thread_local alignas alignof bool constexpr false nullptr static_assert
    thread_local true typeof typeof_unqual
""".split())
# C11 7.1.3 reserves standard-header identifiers. 7.31 adds the future
# families below. The `<wchar.h>` wmem functions are listed individually;
# unlike `wcs`, `wmem` is not a blanket future-name prefix.
_C11_MATH_BASES = frozenset("""
    acos acosh asin asinh atan atan2 atanh cbrt ceil copysign cos cosh erf erfc
    exp exp2 expm1 fabs fdim floor fma fmax fmin fmod frexp hypot ilogb ldexp
    lgamma llrint llround log log10 log1p log2 logb lrint lround modf nearbyint
    nextafter nexttoward pow remainder remquo rint round scalbln scalbn
    sin sinh sqrt tan tanh tgamma trunc nan
    cabs cacos cacosh carg casin casinh catan catanh ccos ccosh cexp cimag clog
    conj cpow cproj creal csin csinh csqrt ctan ctanh
""".split())
_C11_COMPLEX_FUTURE_BASES = frozenset("""
    cerf cerfc cexp2 cexpm1 clog10 clog1p clog2 clgamma ctgamma
""".split())
_C_RESERVED_EXTERNALS = frozenset("""
    abort abs aligned_alloc atof atoi atol atoll atexit at_quick_exit bsearch
    calloc div exit free getenv labs ldiv llabs lldiv malloc mblen mbstowcs mbtowc
    qsort quick_exit rand realloc srand strtod strtof strtol strtold strtoll
    strtoul strtoull system wcstombs wctomb
    asctime clock ctime difftime gmtime localtime mktime strftime time timespec_get
    clearerr fclose feof ferror fflush fgetc fgetpos fgets fopen fprintf fputc
    fputs fread freopen fscanf fseek fsetpos ftell fwrite getc getchar perror
    printf putc putchar puts remove rename rewind scanf setbuf setvbuf snprintf
    sprintf sscanf tmpfile tmpnam ungetc vfprintf vfscanf vprintf vscanf
    vsnprintf vsprintf vsscanf fgetwc fgetws fputwc fputws fwide fwprintf fwscanf
    getwc getwchar putwc putwchar ungetwc swprintf swscanf vfwprintf vfwscanf
    vswprintf vswscanf vwprintf vwscanf wprintf wscanf
    errno localeconv setlocale longjmp raise signal setjmp
    feclearexcept fegetenv fegetexceptflag fegetround feholdexcept feraiseexcept
    fesetenv fesetexceptflag fesetround fetestexcept feupdateenv
    imaxabs imaxdiv imaxdiv_t strtoimax strtoumax
    va_arg va_copy va_end va_start
    btowc mbrlen mbrtowc mbsinit mbsrtowcs wcrtomb wctob
    wcstod wcstof wcstol wcstold wcstoll wcstoul wcstoull wcsrtombs
    wcscat wcschr wcscmp wcscoll wcscpy wcscspn wcsftime wcslen wcsncat
    wcsncmp wcsncpy wcspbrk wcsrchr wcsspn wcsstr wcsxfrm wctype wctrans
    wmemchr wmemcmp wmemcpy wmemmove wmemset
    c16rtomb c32rtomb mbrtoc16 mbrtoc32
    call_once cnd_broadcast cnd_destroy cnd_init cnd_signal cnd_timedwait
    cnd_wait mtx_destroy mtx_init mtx_lock mtx_timedlock mtx_trylock mtx_unlock
    thrd_create thrd_current thrd_detach thrd_equal thrd_exit thrd_join
    thrd_sleep thrd_yield tss_create tss_delete tss_get tss_set
    once_flag cnd_t mtx_t thrd_t tss_t thrd_start_t tss_dtor_t
    atomic_flag atomic_init atomic_is_lock_free atomic_store atomic_store_explicit
    atomic_load atomic_load_explicit atomic_exchange atomic_exchange_explicit
    atomic_compare_exchange_strong atomic_compare_exchange_strong_explicit
    atomic_compare_exchange_weak atomic_compare_exchange_weak_explicit
    atomic_fetch_add atomic_fetch_add_explicit atomic_fetch_sub
    atomic_fetch_sub_explicit atomic_fetch_or atomic_fetch_or_explicit
    atomic_fetch_xor atomic_fetch_xor_explicit atomic_fetch_and
    atomic_fetch_and_explicit atomic_flag_test_and_set
    atomic_flag_test_and_set_explicit atomic_flag_clear atomic_flag_clear_explicit
    atomic_thread_fence atomic_signal_fence
    memory_order memory_order_relaxed memory_order_consume memory_order_acquire
    memory_order_release memory_order_acq_rel memory_order_seq_cst
    clock_t time_t size_t ptrdiff_t wchar_t wint_t mbstate_t va_list fenv_t
    fexcept_t wctrans_t wctype_t sig_atomic_t fpos_t max_align_t char16_t char32_t
    div_t ldiv_t lldiv_t jmp_buf offsetof
    int8_t int16_t int32_t int64_t uint8_t uint16_t uint32_t uint64_t
    int_least8_t int_least16_t int_least32_t int_least64_t
    uint_least8_t uint_least16_t uint_least32_t uint_least64_t
    int_fast8_t int_fast16_t int_fast32_t int_fast64_t
    uint_fast8_t uint_fast16_t uint_fast32_t uint_fast64_t
    intptr_t uintptr_t intmax_t uintmax_t
    thrd_success thrd_busy thrd_error thrd_nomem thrd_timedout
    mtx_plain mtx_recursive mtx_timed assert static_assert noreturn
    and and_eq bitand bitor compl not not_eq or or_eq xor xor_eq complex imaginary
    stdin stdout stderr fpclassify signbit
""".split()) | _C11_MATH_BASES | _C11_COMPLEX_FUTURE_BASES | frozenset(
    base + suffix
    for base in (_C11_MATH_BASES | _C11_COMPLEX_FUTURE_BASES)
    for suffix in ("f", "l")
)
_C_RESERVED_PREFIXES = ("str", "mem", "wcs", "is", "to")
_C11_RESERVED_FAMILIES = (
    "atomic_", "memory_", "memory_order_", "cnd_", "mtx_", "thrd_", "tss_",
)
# C11 7.31.10 reserves these future typedef names in <stdint.h>,
# which is included by the generated header.
_C11_STDINT_TYPEDEF = re.compile(r"u?int[a-z0-9_]*_t\Z", re.ASCII)
_HEADER_COMPONENT = re.compile(r"[A-Za-z0-9_+.-]+\Z", re.ASCII)


class ManifestError(ValueError):
    """Invalid native declarations or compilation input."""


@dataclass(frozen=True)
class EntryDescriptor:
    id: int
    name: str | None
    args: tuple[Scalar, ...]
    results: tuple[Scalar, ...]
    profile: Profile
    fuel_ceiling: int | None


@dataclass(frozen=True)
class NativeGrant:
    native: Native
    library: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class NativeDescriptor(NativeGrant):
    binding_kind: str
    symbol: str


_Grant = TypeVar("_Grant", bound=NativeGrant, covariant=True)


@dataclass(frozen=True)
class Manifest(Generic[_Grant]):
    interface_id: int
    behavior: str
    entries: tuple[EntryDescriptor, ...]
    natives: tuple[_Grant, ...]


# Unsaved editor text, keyed by real path. Set only through source_overrides().
_SOURCE_OVERRIDES: ContextVar[Mapping[str, str] | None] = ContextVar(
    "lizp_source_overrides", default=None)

# One generated file: name, content, and text encoding (None for bytes).
Output = tuple[str, "str | bytes", "str | None"]


@contextmanager
def source_overrides(texts: Mapping[str, str]) -> Iterator[None]:
    """Make read_source return these texts for their paths in this context only."""
    token = _SOURCE_OVERRIDES.set({os.path.realpath(path): text for path, text in texts.items()})
    try:
        yield
    finally:
        _SOURCE_OVERRIDES.reset(token)


def write_outputs(output_dir: str | Path, outputs: tuple[Output, ...]) -> None:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    for name, content, encoding in outputs:
        if encoding is None:
            (output / name).write_bytes(content)
        else:
            (output / name).write_text(content, encoding=encoding)


def planned_path_alias(first: Path, second: Path) -> bool:
    """Compare resolved paths, including hard links and not-yet-written outputs."""
    if first == second:
        return True
    try:
        return first.samefile(second)
    except FileNotFoundError:
        # Conservatively reject case and Unicode normalization variants of
        # a planned path even if one of its names does not yet exist.
        return (unicodedata.normalize("NFD", str(first).casefold())
                == unicodedata.normalize("NFD", str(second).casefold()))


def read_source(path: str | Path, *, limit: int = Limits().source_bytes) -> str:
    """Read bounded UTF-8 without translating newlines."""
    overrides = _SOURCE_OVERRIDES.get()
    text = overrides.get(os.path.realpath(path)) if overrides else None
    if text is not None:
        if len(text) > limit or len(text.encode("utf-8")) > limit:
            raise ManifestError("reader source size limit exceeded")
        return text
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ManifestError(f"expected a readable regular Lizp source: {path}")
        with open(fd, "rb", closefd=False) as stream:
            raw = stream.read(limit + 1)
    finally:
        os.close(fd)
    if len(raw) > limit:
        raise ManifestError("reader source size limit exceeded")
    return raw.decode("utf-8")


def without_declarations(text, declarations):
    """Blank top-level declarations without moving any source spans."""
    parts, position = [], 0
    for form in declarations:
        start, end = form.span.start, form.span.end
        parts.extend((text[position:start], re.sub(r"[^\n]", " ", text[start:end])))
        position = end
    return "".join((*parts, text[position:]))


def _symbol(node, label: str) -> str:
    if not isinstance(node, Symbol):
        raise Diagnostic(f"expected {label}", node.span)
    return node.name


def _uint(node, maximum: int, label: str, minimum: int = 0) -> int:
    if (not isinstance(node, Literal) or type(node.value) is not int
            or not minimum <= node.value <= maximum):
        raise Diagnostic(f"{label} must be in {minimum}..{maximum}", node.span)
    return node.value


def _segments(name: str, label: str, *, qualified: bool) -> tuple[str, ...]:
    if type(name) is not str or not name or len(name) > MAX_NAME_LENGTH:
        raise ManifestError(f"{label} must be a 1..{MAX_NAME_LENGTH} character Lizp name")
    parts = tuple(name.split("."))
    if (qualified and len(parts) < 2) or (not qualified and len(parts) != 1):
        raise ManifestError(f"{label} has incorrect qualification")
    if any(not _SEGMENT.fullmatch(part) for part in parts):
        raise ManifestError(f"{label} has an invalid Lizp name segment")
    if qualified and len(parts) - 1 > MAX_NAMESPACE_SEGMENTS:
        raise ManifestError(f"{label} exceeds {MAX_NAMESPACE_SEGMENTS} namespace segments")
    return parts


def _unqualified(name: str, label: str) -> str:
    _segments(name, label, qualified=False)
    if name in RESERVED_NAMES or name in {"t", "nil"}:
        raise ManifestError(f"{label} is a reserved Lizp name")
    return name


def scalar_type(node, *, allow_void=False):
    name = _symbol(node, "a scalar type").removeprefix("type.")
    if name not in TYPE_NAMES or (TYPE_NAMES[name] is None and not allow_void):
        expected = "bool, i32, u32 or void" if allow_void else "bool, i32 or u32"
        raise Diagnostic(f"expected a native type ({expected})", node.span)
    return TYPE_NAMES[name]


def native_signature(args, result):
    if not isinstance(args, ListNode) or len(args.items) > 255:
        raise Diagnostic("expected a list with at most 255 argument types", args.span)
    return tuple(scalar_type(arg) for arg in args.items), scalar_type(result, allow_void=True)


def _choice(node, choices, label):
    name = _symbol(node, label)
    if name not in choices:
        raise Diagnostic(f"{label} must be one of {', '.join(choices)}", node.span)
    return choices[name]


def parse_native_grant(name, args, result, effects, ident: int, *, locations=None) -> Native:
    """Validate the public part of a native declaration, independently of its C ABI."""
    spelling = _symbol(name, "a qualified native name")
    intrinsic = spelling.startswith("lizp.scalar.")
    parts = _segments(spelling, "native name", qualified=True)
    if not intrinsic and (parts[0] in RESERVED_NAMES or parts[0] in {"lizp", "t", "nil"}):
        raise ManifestError("native export has a reserved root")
    objects = ()
    text_arg = bool(locations and locations.text and isinstance(args, ListNode) and
                    len(args.items) == 1 and isinstance(args.items[0], Symbol) and args.items[0].name == "text")
    if text_arg:
        if intrinsic:
            raise Diagnostic("scalar intrinsics cannot take text", args.span)
        args = ListNode((), args.span)
    if locations is not None and locations.lifetime:
        from .native_lifetimes import native_args

        args, objects = native_args(spelling, args, locations)
    args, result = native_signature(args, result)
    effect = _choice(effects, _EFFECTS, "native effects")
    if intrinsic and _INTRINSIC_SIGNATURES.get(spelling) != (args, result):
        raise ManifestError(f"intrinsic signature mismatch: {spelling}")
    return Native(spelling, ident, args, result, effect, objects, text_arg)


def _intrinsic_signatures():
    signatures = {}
    for typ in (Scalar.I32, Scalar.U32):
        tname = typ.value[5:]
        for op in ("add", "sub", "mul", "div", "eq", "ne", "lt", "le", "gt", "ge"):
            result = typ if op in ("add", "sub", "mul", "div") else Scalar.BOOL
            signatures[f"lizp.scalar.{tname}.{op}"] = ((typ, typ), result)
        other = Scalar.U32 if typ is Scalar.I32 else Scalar.I32
        signatures[f"lizp.scalar.{tname}.to-{other.value[5:]}"] = ((typ,), other)
    return signatures


_INTRINSIC_SIGNATURES = _intrinsic_signatures()


def native_namespace_conflict(names) -> str | None:
    exports = {name for name in names if not name.startswith("lizp.scalar.")}
    namespaces = set()
    for name in exports:
        parts = name.split(".")
        namespaces.update(".".join(parts[:end]) for end in range(1, len(parts)))
    return min(exports & namespaces, default=None)


def _entry_descriptor(form):
    if len(form.items) not in (6, 7):
        raise Diagnostic("expected (entry-abi name id (types ...) result profile [fuel-ceiling])",
                         form.span)
    _, name, ident, args, result, profile, *ceiling = form.items
    name = _symbol(name, "an entry name or :default")
    name = None if name == ":default" else _unqualified(name, "entry name")
    ident = _uint(ident, 0xFFFFFFFF, "entry ID")
    if (ident == 0) != (name is None):
        raise Diagnostic("only :default uses entry ID 0", form.span)
    args, result = native_signature(args, result)
    if ident == 0 and args:
        raise Diagnostic("default entry ID 0 must have no arguments", form.span)
    return EntryDescriptor(ident, name, args, () if result is None else (result,),
                           _choice(profile, _PROFILES, "entry profile"),
                           _uint(ceiling[0], 0xFFFF, "fuel ceiling", 1) if ceiling else None)


def _native_fields(form, infer_native_ids):
    keyword_form = head(form) == "defnative"
    allowed = NATIVE_OPTIONS
    if keyword_form:
        if len(form.items) < 2 or len(form.items) % 2:
            raise Diagnostic("expected (defnative name keyword value ...)", form.span)
        _, name, *options = form.items
        allowed = DEFNATIVE_OPTIONS
    else:
        if len(form.items) != 11 and not (infer_native_ids and len(form.items) == 9):
            id_option = "[:id id]" if infer_native_ids else ":id id"
            raise Diagnostic(
                "expected (native name (types ...) result c-function "
                f"{id_option} :effects effect :binding kind)", form.span)
        _, name, args, result, symbol, *options = form.items
    fields = {}
    for key, value in zip(options[::2], options[1::2]):
        key = _symbol(key, "a native option")
        if key in fields:
            raise Diagnostic(f"unknown or duplicate native option: {key}", form.span)
        fields[key] = value
    if keyword_form:
        if ":kind" in fields:
            node = fields[":kind"]
            if _symbol(node, "a native kind") not in NATIVE_KINDS:
                raise Diagnostic("defnative supports only :kind native.function", node.span)
    for key in fields:
        if key not in allowed:
            raise Diagnostic(f"unknown or duplicate native option: {key}", form.span)
    if keyword_form:
        required = set(DEFNATIVE_REQUIRED)
        if not infer_native_ids:
            required.add(":id")
        missing = required - fields.keys()
        if missing:
            raise Diagnostic(f"defnative requires {', '.join(sorted(missing))}", form.span)
        args, result, symbol = fields[":args"], fields[":returns"], fields[":c-function"]
    elif not {":effects", ":binding"} <= fields.keys():
        raise Diagnostic("native requires :effects and :binding", form.span)
    return name, args, result, symbol, fields


def parse_bindings(text: str, source: str, *, infer_default: bool = False,
                   infer_native_ids: bool = False) -> tuple[Manifest[NativeDescriptor], str]:
    """Read literal build declarations, leaving only behavior source to lower."""
    manifest, declarations = parse_binding_forms(
        text, read(text, source, allow_strings=False), infer_default=infer_default,
        infer_native_ids=infer_native_ids)
    return manifest, without_declarations(text, declarations)


def parse_binding_forms(text, forms, *, infer_default=False, infer_native_ids=False, locations=None):
    """Validate build declarations from existing syntax without reparsing their spans."""
    behaviors = [form for form in forms if head(form) == "behavior"]
    if len(behaviors) != 1 or len(behaviors[0].items) < 2:
        raise Diagnostic("package mode requires exactly one top-level behavior")
    behavior = _unqualified(_symbol(behaviors[0].items[1], "a behavior name"), "behavior")
    native_forms = ("native", "defnative")
    declarations = [form for form in forms
                    if head(form) in ("interface", "entry-abi", *native_forms)]
    interfaces = [form for form in declarations if head(form) == "interface"]
    if len(interfaces) != 1 or len(interfaces[0].items) != 2:
        raise Diagnostic("package mode requires one (interface id) declaration")
    interface_id = _uint(interfaces[0].items[1], 0xFFFFFFFF, "interface ID", 1)
    entries = []
    entry_ids, entry_names = set(), set()
    for form in declarations:
        if head(form) == "entry-abi":
            entry = _entry_descriptor(form)
            if entry.id in entry_ids or entry.name in entry_names:
                raise Diagnostic("duplicate entry ID or name", form.span)
            entry_ids.add(entry.id)
            entry_names.add(entry.name)
            entries.append(entry)
    if len(entries) > 0xFFFF or (not entries and not infer_default):
        raise Diagnostic("package mode requires 1..65535 entry-abi declarations")

    natives = []
    native_ids, native_names = set(), set()
    symbols: dict[str, tuple] = {}
    for form in declarations:
        if head(form) not in native_forms:
            continue
        name, args, result, symbol, fields = _native_fields(form, infer_native_ids)
        name_node = name
        # Zero is an internal placeholder until all explicit IDs are known.
        ident = 0
        if ":id" in fields:
            ident = _uint(fields[":id"], 0xFFFFFFFF, "native ID", 1)
            if ident in native_ids:
                raise Diagnostic("duplicate native ID", form.span)
            native_ids.add(ident)
        native = parse_native_grant(name, args, result, fields[":effects"], ident, locations=locations)
        if native.name in native_names:
            raise Diagnostic("duplicate native name", form.span)
        native_names.add(native.name)
        kind = _choice(fields[":binding"], BINDING_KINDS, "binding kind")
        _symbol(symbol, "a C function name")
        symbol = text[symbol.span.start:symbol.span.end]
        if (not _C_IDENTIFIER.fullmatch(symbol)
                or symbol in _C_KEYWORDS or symbol in _C_RESERVED_EXTERNALS
                or _C11_STDINT_TYPEDEF.fullmatch(symbol)
                or symbol.startswith("bvm_manifest_")
                or any(symbol.startswith(prefix) and len(symbol) > len(prefix)
                       and symbol[len(prefix)].islower()
                       for prefix in _C_RESERVED_PREFIXES + _C11_RESERVED_FAMILIES)):
            raise ManifestError("binding symbol must be a non-reserved external C identifier")
        c_signature = ("frame",) if kind == "frame" else (
            "adapter", native.args, native.object_args, native.result, native.text_arg)
        previous_signature = symbols.get(symbol)
        # Frame symbols share one callback prototype. Adapter symbols can be
        # reused only for identical ordered arguments and result type.
        if previous_signature is not None and previous_signature != c_signature:
            raise ManifestError(
                f"binding symbol {symbol} is reused with an incompatible C prototype")
        symbols[symbol] = c_signature
        if native.name.startswith("lizp.scalar.") and kind != "frame":
            raise ManifestError("Lizp scalar intrinsics require frame bindings")
        natives.append(NativeDescriptor(native, kind, symbol))
        if (recorder := _facts.active()) is not None:
            recorder.native(natives[-1], form.span, name_node.span)

    if len(natives) > 0xFFFF:
        raise Diagnostic("package mode supports at most 65535 native declarations")
    missing_ids = (i for i, row in enumerate(natives) if row.native.id == 0)
    next_id = 1
    for index in sorted(missing_ids, key=lambda i: natives[i].native.name):
        row = natives[index]
        while next_id in native_ids:
            next_id += 1
        natives[index] = replace(row, native=replace(row.native, id=next_id))
        next_id += 1
    if conflict := native_namespace_conflict(native_names):
        raise ManifestError(f"native export conflicts with namespace: {conflict}")
    return Manifest(interface_id, behavior, tuple(entries), tuple(natives)), declarations


def _source_signatures(manifest: Manifest[NativeGrant], source: str, tier: str,
                       source_name: str = "source.lizp", *, forms=None, sleep_native=None,
                       argument_slots=False, locations=None, object_names=()):
    if (recorder := _facts.active()) is not None:
        for descriptor in manifest.natives:
            recorder.native(descriptor)
    exports = tuple(d.native for d in manifest.natives
                    if not d.native.name.startswith("lizp.scalar."))
    intrinsics = tuple(d.native for d in manifest.natives
                       if d.native.name.startswith("lizp.scalar."))
    interface = FixtureInterface(
        manifest.behavior, manifest.interface_id,
        tuple(EntryBinding(e.name, e.id, e.profile) for e in manifest.entries)
        or (EntryBinding(None, 0, Profile.THREAD),), sleep_native, argument_slots,
        locations, object_names)
    try:
        lower = lower_sources if forms is None else lower_forms
        lowered = lower({source_name: source if forms is None else forms},
                        fixtures=FixtureExports(
                            natives=exports, intrinsics=intrinsics,
                            intrinsic_libraries=tuple(
                                (d.native.name, d.library) for d in manifest.natives
                                if d.library is not None)),
                        interfaces=(interface,), tier=tier)
    except (ValueError, Diagnostic) as exc:
        if argument_slots and isinstance(exc, Diagnostic):
            raise
        raise ManifestError(str(exc)) from exc
    behavior = lowered.behaviors[0]
    if not manifest.entries:
        # Lowering matched the source against exactly one default binding.
        # Take the signature from the typed entry; the emitter supplies fuel.
        entry, = behavior.entries
        descriptor = EntryDescriptor(
            entry.id, entry.name, entry.args,
            () if entry.result is None else (entry.result,), entry.profile, None)
        return replace(manifest, entries=(descriptor,)), behavior, lowered.warnings
    expected = {entry.id: entry for entry in manifest.entries}
    for entry in behavior.entries:
        desc = expected[entry.id]
        if entry.args != desc.args or (() if entry.result is None else (entry.result,)) != desc.results:
            raise ManifestError(f"entry {entry.id} source signature differs from entry-abi")
    return manifest, behavior, lowered.warnings


def _c_type(scalar: Scalar) -> str:
    return {Scalar.BOOL: "bool", Scalar.I32: "int32_t", Scalar.U32: "uint32_t"}[scalar]


def _signature_type(args: tuple[Scalar, ...], result: Scalar | None) -> str:
    params = ", ".join(("void *", *(_c_type(arg) for arg in args)))
    result_type = "void" if result is None else _c_type(result)
    return f"{result_type} (*)({params})"


def _frame_type() -> str:
    return "int (*)(struct bvm_native_stack *, void *)"


def _c_literal_types(types: tuple[Scalar, ...]) -> str:
    ids = {Scalar.BOOL: "BVM_LITERAL_BOOL", Scalar.I32: "BVM_LITERAL_I32",
           Scalar.U32: "BVM_LITERAL_U32"}
    return ", ".join(ids[t] for t in types) or "0"


def generate_c(manifest: Manifest[NativeDescriptor], declarations: str, *, embedded=None,
               linked=None, machine=False, machine_users=None, locations=None) -> tuple[str, str]:
    """Return generated header/source with compile-time exact pointer checks."""
    external_declarations = "" if embedded is not None else """\
extern const struct bvm_entry_authority bvm_manifest_entries[BVM_MANIFEST_ENTRY_COUNT];
bool bvm_manifest_bind_natives(struct bvm_native_authority *bvm_manifest_out,
                               size_t bvm_manifest_count,
                               void *const bvm_manifest_users[]);
/* NULL users binds all rows with NULL user. Firmware must ensure each wrapper
 * is stateless or otherwise valid with NULL; the manifest cannot certify this. */

"""
    header = f"""#ifndef BVM_MANIFEST_H
#define BVM_MANIFEST_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "bvm_package.h"

#define BVM_MANIFEST_INTERFACE_ID UINT32_C({manifest.interface_id})
#define BVM_MANIFEST_ENTRY_COUNT {len(manifest.entries)}u
#define BVM_MANIFEST_NATIVE_COUNT {len(manifest.natives)}u

{external_declarations}#endif
"""
    entries = []
    for e in sorted(() if machine else manifest.entries, key=lambda row: row.id):
        types = (*e.args, *e.results)
        if types:
            arr = f"bvm_manifest_entry_types_{e.id}"
            entries.append(f"static const uint8_t {arr}[] = {{{_c_literal_types(types)}}};")
    entry_rows = []
    for e in sorted(() if machine else manifest.entries, key=lambda row: row.id):
        if e.fuel_ceiling is None:
            raise ManifestError(f"entry {e.id} fuel must be resolved before C generation")
        types = (*e.args, *e.results)
        pointer = f"bvm_manifest_entry_types_{e.id}" if types else "NULL"
        entry_rows.append(
            f"    {{{e.id}u, {int(e.profile)}u, {e.fuel_ceiling}u, "
            f"{{{len(e.args)}u, {len(e.results)}u, {pointer}}}}},")
    native_rows = sorted(manifest.natives, key=lambda row: row.native.id)
    if linked is not None:
        imports = set(linked[1].imports)
        native_rows = [row for row in native_rows if row.native.id in imports]
    native_prelude = []
    native_rows_code = []
    linked_rows = []
    object_structs = {t.id: t.c_struct for t in locations.types.values()} if locations else {}
    for ordinal, desc in enumerate(native_rows):
        native = desc.native
        if desc.binding_kind == "frame":
            fn_type = _frame_type()
            native_prelude.append(
                f'_Static_assert(_Generic(&{desc.symbol}, {fn_type}: 1, default: 0), '
                f'"{desc.symbol} must have exact frame prototype");')
            call = desc.symbol
        else:
            fn_type = _signature_type(native.args, native.result)
            object_types = []
            if native.text_arg:
                fn_type = f"{_c_type(native.result) if native.result else 'void'} (*)(void *, const char *)"
            if native.object_args:
                c_params = [_c_type(s) for s in native.args]
                for obj in native.object_args:
                    tag = object_structs[obj.type_id]
                    c_type = f"{'const ' if obj.rights == bvm_package.READ else ''}struct {tag} *"
                    object_types.append(c_type)
                    c_params.insert(obj.position, c_type)
                params = ", ".join(("void *", *c_params))
                fn_type = f"{_c_type(native.result) if native.result else 'void'} (*)({params})"
            native_prelude.append(
                f'_Static_assert(_Generic(&{desc.symbol}, {fn_type}: 1, default: 0), '
                f'"{desc.symbol} must have exact adapter prototype");')
            thunk = f"bvm_manifest_adapter_{native.id}"
            stack_name = "bvm_manifest_stack"
            user_name = "bvm_manifest_user"
            cells_name = f"bvm_manifest_cells_{native.id}"
            native_prelude.append(
                f"static int {thunk}(struct bvm_native_stack *{stack_name}, "
                f"void *{user_name});")
            cells_decl = (f"    uint32_t {cells_name}[{len(native.args)}];\n"
                          if native.args else "")
            index_name = f"bvm_manifest_i_{native.id}"
            pop_loop = (
                f"    for (size_t {index_name} = {len(native.args)}u; "
                f"{index_name} > 0u; --{index_name}) {{\n"
                f"        if (!bvm_native_pop({stack_name}, "
                f"&{cells_name}[{index_name} - 1u])) {{ return -1; }}\n"
                "    }\n" if native.args else ""
            )
            native_prelude.append(
                f"""static int {thunk}(struct bvm_native_stack *{stack_name}, void *{user_name})
{{
    (void){stack_name};
{cells_decl}\
{pop_loop}\
""")
            args = []
            for i, scalar in enumerate(native.args):
                local = f"bvm_manifest_arg_{native.id}_{i}"
                if scalar is Scalar.BOOL:
                    native_prelude.append(
                        f"    if ({cells_name}[{i}u] > 1u) {{ return -1; }}\n"
                        f"    bool {local} = {cells_name}[{i}u] == 1u;")
                elif scalar is Scalar.I32:
                    native_prelude.append(
                        f"    int32_t {local} = bvm_cell_as_i32({cells_name}[{i}u]);")
                else:
                    native_prelude.append(f"    uint32_t {local} = {cells_name}[{i}u];")
                args.append(local)
            for i, (obj, c_type) in enumerate(zip(native.object_args, object_types)):
                local = f"bvm_manifest_object_{native.id}_{i}"
                mode = "read" if obj.rights == bvm_package.READ else "write"
                native_prelude.append(
                    f"    {c_type}{local} = bvm_native_{mode}_object("
                    f"{stack_name}, {i}u, UINT32_C({obj.type_id}));\n"
                    f"    if ({local} == NULL) {{ return -1; }}")
                args.insert(obj.position, local)
            if native.text_arg:
                local = f"bvm_manifest_text_{native.id}"
                native_prelude.append(
                    f"    const char *{local} = bvm_native_read_text({stack_name});\n"
                    f"    if ({local} == NULL) {{ return -1; }}")
                args.append(local)
            call_args = ", ".join((user_name, *args))
            if native.result is None:
                native_prelude.append(f"    ({desc.symbol})({call_args});\n    return 0;\n}}")
            else:
                result_name = f"bvm_manifest_result_{native.id}"
                cell_name = f"bvm_manifest_cell_{native.id}"
                native_prelude.append(
                    f"    {_c_type(native.result)} {result_name} = "
                    f"({desc.symbol})({call_args});")
                if native.result is Scalar.BOOL:
                    native_prelude.append(
                        f"    uint32_t {cell_name} = {result_name} ? 1u : 0u;")
                else:
                    native_prelude.append(
                        f"    uint32_t {cell_name} = (uint32_t){result_name};")
                native_prelude.append(
                    f"    return bvm_native_push({stack_name}, {cell_name}) ? 1 : -1;\n}}")
            call = thunk
        if linked is not None:
            linked_rows.append(f"    {{.call = {call}, .args = {len(native.args)}u, "
                               f".results = {int(native.result is not None)}u}},")
            continue
        typelist = f"bvm_manifest_native_types_{native.id}"
        types = (*native.args, *((native.result,) if native.result is not None else ()))
        if types:
            native_prelude.append(
                f"static const uint8_t {typelist}[] = {{{_c_literal_types(types)}}};")
        native_rows_code.append(
            f"{native.id}u, {int(native.effects)}u, "
            f"{{{len(native.args)}u, {int(native.result is not None)}u, "
            f"{typelist if types else 'NULL'}}}, {call}")
    if machine:
        users = machine_users or {}
        rows = "\n".join(f"    {{{row}, {users.get(desc.native.id, 'NULL')}}},"
                         for row, desc in zip(native_rows_code, native_rows))
        registry = (f"static const struct bvm_native_authority bvm_manifest_natives[] = {{\n"
                    f"{rows}\n}};\n" if native_rows else "")
        return "", "\n".join(native_prelude) + "\n" + registry
    if linked is not None:
        name, report, _ = embedded
        return header, (f'#include "{name}.h"\n#include "{declarations}"\n'
                        '#ifndef BVM_TRUSTED_EMBEDDED\n'
                        '#error "linked behavior requires BVM_TRUSTED_EMBEDDED"\n'
                        '#endif\n\n' + "\n".join(native_prelude)
                        + _linked_definition(name, manifest, report, linked, linked_rows))
    visibility = "static " if embedded is not None else ""
    source = f"""#include "bvm_manifest.h"
#include "{declarations}"
#include "bvm.h"

{chr(10).join(entries)}
{visibility}const struct bvm_entry_authority bvm_manifest_entries[BVM_MANIFEST_ENTRY_COUNT] = {{
{chr(10).join(entry_rows)}
}};

{chr(10).join(native_prelude)}

"""
    if embedded is not None:
        name, report, grants = embedded
        return header, (source + '#ifdef BVM_TRUSTED_EMBEDDED\n'
                        '#error "package embedding requires target verification"\n#endif\n'
                        + _embedded_definition(name, report, grants, native_rows_code))
    source += """\
bool bvm_manifest_bind_natives(struct bvm_native_authority *bvm_manifest_out,
                               size_t bvm_manifest_count,
                               void *const bvm_manifest_users[])
{
    if (bvm_manifest_count != BVM_MANIFEST_NATIVE_COUNT ||
        (bvm_manifest_count != 0u && bvm_manifest_out == NULL)) { return false; }
"""
    if native_rows:
        source += "    size_t bvm_manifest_ordinal = 0u;\n"
    else:
        source += "    (void)bvm_manifest_users;\n"
    for row in native_rows_code:
        source += (
            "    bvm_manifest_out[bvm_manifest_ordinal] = (struct bvm_native_authority){"
            f"{row}, bvm_manifest_users == NULL ? NULL : "
            "bvm_manifest_users[bvm_manifest_ordinal]};\n"
            "    ++bvm_manifest_ordinal;\n")
    source += """    return true;
}
"""
    return header, source


def _linked_definition(name, manifest, report, linked, native_rows):
    package, analysis, slots = linked
    contracts = {e.id: e for e in manifest.entries}
    code_start = analysis.entries[0].code_offset
    code = ", ".join(f"0x{byte:02x}" for byte in package[code_start:])
    entries = "\n".join(
        f"    {{{e.id}u, bvm_manifest_code + {e.code_offset - code_start}u, "
        f"{e.code_length}u, {e.stack_cells}u, {int(contracts[e.id].profile)}u, "
        f"{len(contracts[e.id].args)}u}},"
        for e in analysis.entries)
    stack = (f"static uint32_t bvm_manifest_stack[{report.stack_cells}u];\n"
             if report.stack_cells else "")
    data = ("static uint32_t bvm_manifest_data[] = {"
            + ", ".join(f"{slot.initial.bits}u" for slot in slots) + "};\n" if slots else "")
    natives = ("static const struct bvm_native bvm_manifest_natives[] = {\n"
               + "\n".join(native_rows) + "\n};\n" if native_rows else "")
    return f"""
static const uint8_t bvm_manifest_code[] = {{{code}}};
static const struct bvm_linked_entry bvm_manifest_linked_entries[] = {{
{entries}
}};
{stack}{data}{natives}static const struct bvm_behavior_config bvm_manifest_config = {{
    .entries = bvm_manifest_linked_entries,
    .entry_count = {len(analysis.entries)}u,
    .natives = {"bvm_manifest_natives" if native_rows else "NULL"},
    .native_count = {len(native_rows)}u,
    .stack = {"bvm_manifest_stack" if stack else "NULL"},
    .data = {"bvm_manifest_data" if slots else "NULL"},
    .data_cells = {len(slots)}u,
}};

struct bvm_behavior {name} = {{.config = &bvm_manifest_config}};
"""


def _check_linked_package(manifest, compiled, grants):
    wire_type = {Scalar.BOOL: bvm_package.Type.BOOL, Scalar.I32: bvm_package.Type.I32,
                 Scalar.U32: bvm_package.Type.U32}

    def signature(args, results):
        return bvm_package.Signature(tuple(wire_type[t] for t in args),
                                     tuple(wire_type[t] for t in results))

    entries = tuple(bvm_package.EntryContract(
        e.id, bvm_package.Profile[e.profile.name], signature(e.args, e.results), e.fuel_ceiling)
        for e in manifest.entries)
    natives = {
        n.id: bvm_package.NativeContract(
            n.id, bvm_package.Effect[n.effects.name],
            signature(n.args, () if n.result is None else (n.result,)))
        for n in (row.native for row in manifest.natives)
    }
    r = compiled.report
    provisioning = bvm_package.Provisioning(
        manifest.interface_id, entries, natives, frozenset(grants), r.package_bytes,
        r.stack_cells, r.data_cells, r.binding_slots, r.verifier_scratch_bytes)
    return bvm_package.analyze(compiled.data, provisioning)


def _embedded_definition(name, report, grants, native_rows):
    sizes = (("stack", "uint32_t", report.stack_cells),
             ("data", "uint32_t", report.data_cells),
             ("bindings", "const struct bvm_native_authority *", report.binding_slots),
             ("scratch", "uint8_t", report.verifier_scratch_bytes))
    storage = "\n".join(f"static {typ} bvm_manifest_{key}[{size}u];"
                        for key, typ, size in sizes if size)
    pointers = {key: f"bvm_manifest_{key}" if size else "NULL" for key, _, size in sizes}
    rows = "\n".join(f"    {{{row}, NULL}}," for row in native_rows)
    registry = (f"static const struct bvm_native_authority bvm_manifest_natives[] = {{\n"
                f"{rows}\n}};\n" if rows else "")
    grant_array = ("static const uint32_t bvm_manifest_grants[] = {"
                   + ", ".join(f"{ident}u" for ident in grants) + "};\n" if grants else "")
    return f"""
#include "{name}.h"

static const uint8_t bvm_manifest_package[] = {{
#include "package.inc"
}};
{storage}
{registry}{grant_array}static const struct bvm_behavior_config bvm_manifest_config = {{
    .bytes = bvm_manifest_package,
    .size = sizeof(bvm_manifest_package),
    .authority = {{
        .interface_id = BVM_MANIFEST_INTERFACE_ID,
        .entries = bvm_manifest_entries,
        .entry_count = BVM_MANIFEST_ENTRY_COUNT,
        .natives = {"bvm_manifest_natives" if rows else "NULL"},
        .native_count = BVM_MANIFEST_NATIVE_COUNT,
        .grants = {"bvm_manifest_grants" if grants else "NULL"},
        .grant_count = {len(grants)}u,
        .package_limit = sizeof(bvm_manifest_package),
    }},
    .storage = {{
        .stack = {pointers["stack"]}, .stack_capacity = {report.stack_cells}u,
        .data = {pointers["data"]}, .data_capacity = {report.data_cells}u,
        .bindings = {pointers["bindings"]}, .binding_capacity = {report.binding_slots}u,
    }},
    .scratch = {pointers["scratch"]},
    .scratch_size = {report.verifier_scratch_bytes}u,
}};

struct bvm_behavior {name} = {{.config = &bvm_manifest_config}};
"""


def _report_json(compiled) -> bytes:
    report = compiled.report
    data = {
        "binding_slots": report.binding_slots,
        "data_cells": report.data_cells,
        "entries": [{"code_bytes": e.code_bytes, "fuel": e.fuel,
                     "id": e.id, "instruction_count": e.instruction_count,
                     "stack_cells": e.stack_cells} for e in report.entries],
        "package_bytes": report.package_bytes,
        "persistent_cells": report.persistent_cells,
        "private_cells": report.private_cells,
        "stack_cells": report.stack_cells,
        "verifier_scratch_bytes": report.verifier_scratch_bytes,
    }
    if report.argument_cells is not None:
        data["argument_cells"] = report.argument_cells
    if report.location_slots is not None:
        data["location_slots"] = report.location_slots
        data["object_arguments"] = report.object_arguments
    if report.selection_slots is not None:
        data["selection_slots"] = report.selection_slots
    if report.text_bytes is not None:
        data["text_bytes"] = report.text_bytes
        data["text_scopes"] = report.text_scopes
    if report.scope_depth is not None:
        data["native_lifetimes"] = {
            "registers": [{"type_id": typ, "local": local, "persistent": persistent}
                          for typ, local, persistent in report.owned_registers],
            "scope_depth": report.scope_depth, "enter_plans": report.enter_plans,
            "object_call_sites": report.object_call_sites,
            "persistent_defaults": report.persistent_defaults,
        }
    if report.sleep is not None:
        data["msleep"] = {
            "sleep_native_id": report.sleep.sleep_native_id,
            "max_call_ms": report.sleep.max_call_ms,
            "max_invocation_ms": report.sleep.max_invocation_ms,
            "sleep_calls": report.sleep_calls,
            "reservation_ms": report.sleep_reservation_ms,
        }
    return (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def _declaration_include(value: str) -> str:
    if (type(value) is not str or not value or value.startswith("/")
            or "\\" in value or any(c in value for c in '"\r\n')):
        raise ManifestError("declarations must be a portable relative C header path")
    components = value.split("/")
    if any(component in ("", ".", "..") or not _HEADER_COMPONENT.fullmatch(component)
           for component in components):
        raise ManifestError("declarations must be a portable relative C header path")
    return value


def build(source_path: str | Path, declarations: str,
          output_dir: str | Path, tier: str = "builtins", *,
          embedded_instance: str | None = None, grants: tuple[int, ...] = (),
          trusted_embedded: bool = False, trim_discarded_reloads: bool = False):
    outputs, warnings = analyze_build(
        source_path, declarations, tier, embedded_instance=embedded_instance,
        grants=grants, trusted_embedded=trusted_embedded,
        trim_discarded_reloads=trim_discarded_reloads)
    write_outputs(output_dir, outputs)
    return warnings


def analyze_build(source_path: str | Path, declarations: str,
                  tier: str = "builtins", *,
                  embedded_instance: str | None = None, grants: tuple[int, ...] = (),
                  trusted_embedded: bool = False,
                  trim_discarded_reloads: bool = False) -> tuple[tuple[Output, ...], list]:
    """Run every check of build() and return its files without writing them."""
    if trusted_embedded and embedded_instance is None:
        raise ManifestError("--trusted-embedded requires --embedded-instance")
    declarations = _declaration_include(declarations)
    try:
        text = read_source(source_path)
    except (OSError, UnicodeError) as exc:
        raise ManifestError(f"cannot read Lizp source: {exc}") from exc
    source_name = Path(source_path).as_posix()
    manifest, source = parse_bindings(text, source_name, infer_default=embedded_instance is not None,
                                      infer_native_ids=trusted_embedded and not grants)
    manifest, behavior, warnings = _source_signatures(
        manifest, source, tier, source_name=source_name)
    compiled = emit_package(behavior, trim_discarded_reloads=trim_discarded_reloads)
    fuel_by_id = {entry.id: entry.fuel for entry in compiled.report.entries}
    entries = []
    for entry in manifest.entries:
        fuel = fuel_by_id[entry.id]
        ceiling = entry.fuel_ceiling
        if ceiling is None:
            entry = replace(entry, fuel_ceiling=fuel)
        elif fuel > ceiling:
            raise ManifestError(f"entry {entry.id} fuel {fuel} exceeds ceiling {ceiling}")
        entries.append(entry)
    manifest = replace(manifest, entries=tuple(entries))
    embedded = None
    linked = None
    selectors: dict[str, int] = {}
    if embedded_instance is not None:
        if not re.fullmatch(r"bvm_behavior_[a-z][a-z0-9_]*", embedded_instance, re.ASCII):
            raise ManifestError("embedded instance must be a bvm_behavior_ C identifier")
        if not any(entry.id == 0 for entry in manifest.entries):
            raise ManifestError("embedded execution requires a default entry")
        imported = {native.id for native in behavior.imports}
        granted = imported if trusted_embedded and not grants else set(grants)
        registered = {row.native.id for row in manifest.natives}
        if len(set(grants)) != len(grants) or not granted <= registered:
            raise ManifestError("embedded grants must be unique registered native IDs")
        if not imported <= granted:
            raise ManifestError("embedded package imports an ungranted native")
        if any(row.symbol == embedded_instance for row in manifest.natives):
            raise ManifestError("embedded instance conflicts with a native binding symbol")
        for entry in manifest.entries:
            if entry.name is None:
                continue
            selector = f"{embedded_instance.upper()}_ENTRY_{entry.name.upper().replace('-', '_')}"
            if selector in selectors:
                raise ManifestError(f"entry names collide as C selector {selector}")
            selectors[selector] = entry.id
        embedded = (embedded_instance, compiled.report, sorted(granted))
        if trusted_embedded:
            linked = (compiled.data, _check_linked_package(manifest, compiled, granted), behavior.slots)
    elif grants:
        raise ManifestError("--grant requires --embedded-instance")
    header, c_source = generate_c(manifest, declarations, embedded=embedded, linked=linked)
    outputs: list[Output] = [
        ("package.bvmp", compiled.data, None),
        ("package.inc", ", ".join(f"0x{byte:02x}" for byte in compiled.data), "ascii"),
        ("resources.json", _report_json(compiled), None),
        ("bvm_manifest.h", header, "utf-8"),
        ("bvm_manifest.c", c_source, "utf-8"),
    ]
    if embedded_instance is not None:
        guard = embedded_instance.upper() + "_H"
        defines = "".join(f"#define {name} UINT32_C({ident})\n"
                          for name, ident in selectors.items())
        if defines:
            defines += "\n"
        outputs.append((
            f"{embedded_instance}.h",
            f'#ifndef {guard}\n#define {guard}\n\n#include "bvm_behavior.h"\n\n'
            f"{defines}extern struct bvm_behavior {embedded_instance};\n\n#endif\n",
            "ascii"))
    return tuple(outputs), warnings
