"""Single-writer host experiment. The target never reads this ledger."""
from dataclasses import dataclass, replace
import json
from pathlib import Path
import secrets
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from frontends.lizp.reader import ListNode, Literal, Symbol, read


@dataclass(frozen=True)
class Request:
    scope: str
    name: str
    contract: str
    renamed_from: str | None = None


@dataclass(frozen=True)
class Entry:
    scope: str
    name: str
    contract: str
    number: int
    previous: tuple[str, ...] = ()
    retired: bool = False


def encode(entries, session=None):
    lines = ["(lizp-lock 1" if session is None else f"(lizp-dev 1 {session}"]
    for e in sorted(entries, key=lambda e: (e.scope, e.number)):
        state = "reserved" if e.retired else "active"
        fields = (e.scope, e.number, e.name, e.contract, *e.previous)
        lines.append(f"  ({state} " + " ".join(json.dumps(x, ensure_ascii=False) for x in fields) + ")")
    return ("\n".join(lines) + ")\n").encode()


def parse(data, dev):
    match read(data.decode(), "lizp.lock"):
        case [ListNode((Symbol("lizp-lock"), Literal(version), *rows))] \
                if not dev and type(version) is int and version == 1:
            session = None
        case [ListNode((Symbol("lizp-dev"), Literal(version), Literal(session), *rows))] \
                if dev and type(version) is int and version == 1 and \
                type(session) is int and 0x80000002 <= session <= 0xffffffff:
            pass
        case _:
            raise ValueError("unsupported lizp.lock")
    entries = []
    names, numbers = set(), set()
    for row in rows:
        match row:
            case ListNode((Symbol(state), Literal(scope), Literal(number), Literal(name),
                           Literal(contract), *old)) if state in ("active", "reserved"):
                pass
            case _:
                raise ValueError("invalid lock row")
        if not all(isinstance(n, Literal) for n in old):
            raise ValueError("invalid rename history")
        previous = tuple(n.value for n in old)
        if not all(isinstance(s, str) and s for s in (scope, name, contract, *previous)):
            raise ValueError("invalid lock strings")
        if type(number) is not int or not 1 <= number <= 0x7fffffff or (scope, number) in numbers:
            raise ValueError("invalid or duplicate ID")
        numbers.add((scope, number))
        for alias in (name, *previous):
            if (scope, alias) in names:
                raise ValueError("duplicate name in history")
            names.add((scope, alias))
        entries.append(Entry(scope, name, contract, number, previous, state == "reserved"))
    return entries, session


def decode(data):
    return parse(data, False)[0]


class HistoryConflict(ValueError):
    """A valid declaration set may need a new disposable session."""


def resolve(entries, requests, retire=()):
    current = {(e.scope, e.name): e for e in entries}
    reserved = {(e.scope, name) for e in entries for name in e.previous}
    requested = {(r.scope, r.name) for r in requests}
    if len(requested) != len(requests):
        raise ValueError("duplicate declaration")
    for key in retire:
        if key in requested or key not in current or current[key].retired:
            raise ValueError(f"cannot retire {key}")
        current[key] = replace(current[key], retired=True)

    ids = {}
    for r in sorted(requests, key=lambda r: (r.scope, r.name)):
        key = r.scope, r.name
        entry = current.get(key)
        if key in reserved or (entry and entry.retired):
            raise HistoryConflict(f"reserved name {key}")
        if r.renamed_from:
            source = r.scope, r.renamed_from
            if source in requested:
                raise ValueError(f"rename source still declared: {source}")
            if entry:
                if entry.previous[-1:] != (r.renamed_from,):
                    raise HistoryConflict(f"rename collision: {key}")
            else:
                old = current.pop(source, None)
                if not old or old.retired:
                    raise HistoryConflict(f"unknown rename source: {source}")
                entry = replace(old, name=r.name, previous=(*old.previous, old.name))
                reserved.add(source)
        if not entry:
            last = max((e.number for e in current.values() if e.scope == r.scope), default=0)
            entry = Entry(r.scope, r.name, r.contract, last + 1)
        if entry.contract != r.contract:
            raise HistoryConflict(f"incompatible {key}: {entry.contract} -> {r.contract}")
        current[key] = entry
        ids[key] = entry.number
    return list(current.values()), ids


def development(entries, session, requests):
    # This trial has one trait. Keep its temporary interface identity in
    # the same atomic file as its bindings, outside the tracked ID range.
    traits = [r.name for r in requests if r.scope == "traits"]
    if len(traits) != 1:
        raise ValueError("dev fixture requires one trait")
    prior = [e.name for e in entries if e.scope == "traits" and not e.retired]
    if session is not None and prior == traits:
        try:
            updated, ids = resolve(entries, requests)
            return updated, ids, session
        except HistoryConflict:
            # Retry from clean declarations only. Errors independent of
            # history (e.g. two names claiming one source) still fail.
            pass
    # A clean checkout can already contain :renamed-from annotations.
    # Reserve those previous names without importing any published IDs.
    old = [Request(r.scope, r.renamed_from, r.contract) for r in requests if r.renamed_from]
    seed, _ = resolve([], old)
    updated, ids = resolve(seed, requests)
    new = 0x80000002 + secrets.randbelow(0x7ffffffe)
    if new == session:
        new = 0x80000002 if new == 0xffffffff else new + 1
    return updated, ids, new


def build(path, mode, requests, generate, *, retire=(), build_dir=None):
    """Validate and generate before publishing anything to the lockfile."""
    if mode == "scratch":
        if retire:
            raise ValueError("scratch builds have no history")
        # No old names to resolve, and no replacements allowed in this mode.
        _, ids = resolve([], [replace(r, renamed_from=None) for r in requests])
        return generate(ids, True)
    if mode not in ("auto", "frozen", "dev"):
        raise ValueError("unknown build mode")
    dev = mode == "dev"
    if dev:
        if build_dir is None or retire:
            raise ValueError("dev needs a build directory and no permanent retirements")
        local = build_dir / "lizp.lock"
        if local.resolve() == path.resolve():
            raise ValueError("dev must not use the application lock")
        build_dir.mkdir(parents=True, exist_ok=True)
        path = local
    original = path.read_bytes() if path.exists() else None
    if original is None and mode == "frozen":
        raise ValueError("missing lizp.lock")
    entries, session = parse(original, dev) if original is not None else ([], None)
    if dev:
        entries, ids, session = development(entries, session, requests)
        trait = next(key for key in ids if key[0] == "traits")
        ids[trait] = session
    else:
        entries, ids = resolve(entries, requests, retire)
    candidate = encode(entries, session)
    parse(candidate, dev)  # Also enforce reader limits on newly generated files.
    if candidate != original and mode == "frozen":
        raise ValueError("stale lizp.lock")
    result = generate(ids, False)
    if candidate != original:
        temp = NamedTemporaryFile(dir=path.parent, delete=False)
        try:
            with temp:
                temp.write(candidate)
            Path(temp.name).replace(path)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    return result
