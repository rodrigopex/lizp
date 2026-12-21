"""Find the lizpc invocations that compile a file (spec/lizp-commands-v1.md)."""

from dataclasses import dataclass
import json
import os
from pathlib import Path

FILE_NAME = "lizp_commands.json"


@dataclass(frozen=True)
class Command:
    directory: str
    arguments: tuple[str, ...]
    inputs: tuple[str, ...]
    origin: str


@dataclass(frozen=True)
class StaticComposition:
    directory: str
    sources: tuple[str, ...]
    out_dir: str
    origin: str

    @property
    def inputs(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(map(_real, self.sources)))


BuildContext = Command | StaticComposition


def _real(path) -> str:
    return os.path.realpath(path)


def _strings(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _absolute(path) -> bool:
    if not isinstance(path, str) or "\0" in path or not os.path.isabs(path):
        return False
    try:
        os.fsencode(path)
    except UnicodeError:
        return False
    return True


def load(path: str) -> tuple[tuple[BuildContext, ...], tuple[str, ...]]:
    """Read valid build contexts and report each rejected part of the database."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        return (), (f"{path}: cannot read: {exc}",)
    if not isinstance(data, dict) or data.get("version") != 1:
        return (), (f"{path}: unsupported version {data.get('version') if isinstance(data, dict) else None!r}",)
    entries = data.get("commands")
    if not isinstance(entries, list):
        return (), (f"{path}: commands must be a list",)
    commands, problems = [], []
    for index, entry in enumerate(entries):
        if (not isinstance(entry, dict) or not _absolute(entry.get("directory"))
                or not _strings(entry.get("arguments"))
                or not _strings(entry.get("inputs"))
                or not all(map(_absolute, entry["inputs"]))):
            problems.append(f"{path}: command {index} is malformed and was skipped")
            continue
        commands.append(Command(entry["directory"], tuple(entry["arguments"]),
                                tuple(_real(item) for item in entry["inputs"]), path))
    compositions = data.get("static_compositions", [])
    if not isinstance(compositions, list):
        problems.append(f"{path}: static_compositions must be a list")
        return tuple(commands), tuple(problems)
    seen_outputs = set()
    for index, entry in enumerate(compositions):
        if (not isinstance(entry, dict) or not _absolute(entry.get("directory"))
                or not _absolute(entry.get("out_dir")) or not _strings(entry.get("sources"))
                or not entry["sources"] or not all(map(_absolute, entry["sources"]))):
            problems.append(f"{path}: static composition {index} is malformed and was skipped")
            continue
        if entry["out_dir"] in seen_outputs:
            problems.append(f"{path}: static composition {index} repeats an output directory and was skipped")
            continue
        seen_outputs.add(entry["out_dir"])
        commands.append(StaticComposition(entry["directory"], tuple(entry["sources"]),
                                          entry["out_dir"], path))
    return tuple(commands), tuple(problems)


def candidates(file: str, roots=(), configured=()) -> list[str]:
    """Commands files that may cover ``file``, nearest first.

    Configured directories come first. Otherwise walk up from the file to the
    nearest workspace root (or the filesystem root) and, at each level, look in
    ``build*/`` and in sysbuild's ``build*/*/``.
    """
    found = []

    def add(path):
        path = _real(path)
        if os.path.isfile(path) and path not in found:
            found.append(path)

    for directory in configured:
        add(os.path.join(directory, FILE_NAME))
    stop = {_real(root) for root in roots}
    directory = os.path.dirname(_real(file))
    while True:
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            names = []
        for name in names:
            build = os.path.join(directory, name)
            if not name.startswith("build") or not os.path.isdir(build):
                continue
            add(os.path.join(build, FILE_NAME))
            try:
                images = sorted(os.listdir(build))
            except OSError:
                images = []
            for image in images:
                add(os.path.join(build, image, FILE_NAME))
        parent = os.path.dirname(directory)
        if directory in stop or parent == directory:
            break
        directory = parent
    return found


class Contexts:
    """Cache commands files by modification time; reload them when they change."""

    def __init__(self):
        self._files: dict[str, tuple[int, tuple[BuildContext, ...], tuple[str, ...]]] = {}

    def _load(self, path: str) -> tuple[tuple[BuildContext, ...], tuple[str, ...]]:
        try:
            stamp = os.stat(path).st_mtime_ns
        except OSError:
            self._files.pop(path, None)
            return (), ()
        cached = self._files.get(path)
        if cached is None or cached[0] != stamp:
            cached = (stamp, *load(path))
            self._files[path] = cached
        return cached[1], cached[2]

    def commands_for(self, file: str, roots=(), configured=()) -> tuple[list[BuildContext], list[str]]:
        """Every command that reads ``file``, from the nearest commands file that has one."""
        file = _real(file)
        problems = []
        for path in candidates(file, roots, configured):
            commands, rejected = self._load(path)
            problems.extend(rejected)
            matching = [command for command in commands if file in command.inputs]
            if matching:
                return matching, problems
        return [], problems

    def compositions_at(self, path: str) -> set[StaticComposition]:
        """Current compositions in a database, including those not matching the active buffer."""
        contexts, _ = self._load(path)
        return {context for context in contexts if isinstance(context, StaticComposition)}
