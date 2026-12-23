"""Find the lizpc invocations that compile a file (spec/lizp-commands-v1.md)."""

from dataclasses import dataclass
import json
import os
import stat

from ..macros import MACRO_TIERS
from ..static_prelude import PreludeOptions, revision_valid

FILE_NAME = "lizp_commands.json"


@dataclass(frozen=True)
class Command:
    directory: str
    arguments: tuple[str, ...]
    inputs: tuple[str, ...]
    origin: str

    @property
    def uses_static_macros(self) -> bool:
        return (
            "--emit=static" in self.arguments
            or ("--emit", "static") in zip(self.arguments, self.arguments[1:]))

    @property
    def uses_prelude(self) -> bool:
        return self.uses_static_macros and "--no-prelude" not in self.arguments


@dataclass(frozen=True)
class StaticComposition:
    directory: str
    sources: tuple[str, ...]
    out_dir: str
    origin: str
    kconfig: str | None = None
    tier: str = "builtins"
    prelude: PreludeOptions = PreludeOptions(False)

    @property
    def uses_prelude(self) -> bool:
        return self.prelude.enabled

    @property
    def uses_static_macros(self) -> bool:
        return True

    @property
    def identity(self) -> tuple[str, str]:
        return self.origin, _real(self.out_dir)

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
        path.encode("utf-8")
        os.fsencode(path)
    except UnicodeError:
        return False
    return True


def stamp(path: str):
    """A read dependency's identity and change times, not just mtime."""
    try:
        info = os.stat(path)
    except OSError as error:
        return error.errno,
    return (_real(path), info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_ctime_ns, info.st_mtime_ns)


def load(path: str) -> tuple[tuple[BuildContext, ...], tuple[str, ...]]:
    """Read valid build contexts and report each rejected part of the database."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return (), (f"{path}: expected a regular commands file",)
            with open(fd, encoding="utf-8", closefd=False) as stream:
                data = json.load(stream)
        finally:
            os.close(fd)
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        return (), (f"{path}: cannot read: {exc}",)
    version = data.get("version") if isinstance(data, dict) else None
    if type(version) is not int or version != 1:
        description = f" {version}" if type(version) is int else " (expected integer 1)"
        return (), (f"{path}: unsupported version{description}",)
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
                or not entry["sources"] or not all(map(_absolute, entry["sources"]))
                or entry.get("tier", "builtins") not in MACRO_TIERS
                or type(entry.get("prelude", False)) is not bool
                or (not revision_valid(entry.get("prelude_revision")) if entry.get("prelude", False)
                    else "prelude_revision" in entry)
                or ("kconfig" in entry and not _absolute(entry["kconfig"]))):
            problems.append(f"{path}: static composition {index} is malformed and was skipped")
            continue
        composition = StaticComposition(entry["directory"], tuple(entry["sources"]),
                                        entry["out_dir"], path, entry.get("kconfig"), entry.get("tier", "builtins"),
                                        PreludeOptions(entry.get("prelude", False), entry.get("prelude_revision")))
        if composition.identity in seen_outputs:
            problems.append(f"{path}: static composition {index} repeats an output directory and was skipped")
            continue
        seen_outputs.add(composition.identity)
        commands.append(composition)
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
    """Reuse unchanged databases during discovery."""

    def __init__(self):
        self._files: dict[str, tuple[tuple[BuildContext, ...], tuple[str, ...]]] = {}
        self._stamps: dict[str, tuple] = {}

    def _load(self, path: str) -> tuple[tuple[BuildContext, ...], tuple[str, ...]]:
        revision = stamp(path)
        if self._stamps.get(path) != revision:
            self._stamps[path] = revision
            self._files[path] = load(path)
        return self._files[path]

    def revision(self, path: str) -> tuple:
        return self._stamps[path]

    def commands_for(self, file: str, roots=(), configured=()) -> tuple[list[BuildContext], list[str]]:
        """Ordinary commands from the nearest match, compositions from all matches."""
        file = _real(file)
        found, problems = [], []
        ordinary_found = False
        for path in candidates(file, roots, configured):
            commands, rejected = self._load(path)
            problems.extend(rejected)
            ordinary = [command for command in commands
                        if isinstance(command, Command) and file in command.inputs]
            if not ordinary_found and ordinary:
                found.extend(ordinary)
                ordinary_found = True
            found.extend(command for command in commands
                         if isinstance(command, StaticComposition) and file in command.inputs)
        return found, problems
