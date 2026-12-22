"""Stage snapshot v1 from the live Kconfig model and publish it after configure."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys


_KEY = re.compile(r"[A-Za-z0-9_]{1,248}", re.ASCII)
_FILE_MAX = 8_388_608
_SYMBOL_MAX = 32_768


def _is_v1_key(name: str) -> bool:
    return _KEY.fullmatch(name) is not None and not name.startswith("CONFIG_")


def _valid_string(value: str, limit: int) -> bool:
    if len(value) > limit or "\x00" in value:
        return False
    try:
        return len(value.encode("utf-8")) <= limit
    except UnicodeEncodeError:
        return False


def snapshot_data(kconf, board: str, redactions: list[str]) -> dict:
    """Read declared types, values and eligibility from one resolved Kconfig object."""
    from kconfiglib import BOOL, HEX, INT, STRING, TRISTATE

    if not board or not _valid_string(board, 256):
        raise ValueError("board target is invalid for snapshot v1")
    kinds = {BOOL: "bool", INT: "int", HEX: "hex", STRING: "string"}
    defined = {sym.name: sym for sym in kconf.unique_defined_syms if _is_v1_key(sym.name)}
    if len(defined) > _SYMBOL_MAX:
        raise ValueError("resolved symbol count exceeds snapshot v1 limit")
    redacted = set(redactions)
    if redacted - defined.keys():
        raise ValueError("redaction selector does not name an exact defined v1 key")

    symbols = {}
    for key, sym in defined.items():
        declared = sym.orig_type
        if declared not in kinds:
            symbols[key] = {
                "type": "tristate" if declared == TRISTATE else "other",
                "state": "unsupported",
            }
            continue

        kind = kinds[declared]
        reason = None
        if key in redacted:
            reason = "redacted"
        elif declared != BOOL and not sym.config_string:
            reason = "inactive"
        else:
            raw = sym.str_value
            if declared == BOOL:
                if raw not in ("y", "n"):
                    raise ValueError(f"unexpected resolved bool representation for {key}")
                value = raw == "y"
            elif declared == STRING:
                if not _valid_string(raw, 768):
                    reason = "invalid-string"
                value = raw
            elif not raw:
                reason = "inactive"
            else:
                base, low, high = (10, -(2**31), 2**31 - 1) if declared == INT else (16, 0, 2**32 - 1)
                try:
                    value = int(raw, base)
                except ValueError:
                    raise ValueError(f"unexpected resolved {kind} representation for {key}") from None
                if not low <= value <= high:
                    reason = "out-of-range"
        if reason is None:
            symbols[key] = {"type": kind, "state": "resolved", "value": value}
        else:
            symbols[key] = {"type": kind, "state": "unavailable", "reason": reason}
    return {"version": 1, "configuration": {"board": board}, "symbols": symbols}


def snapshot_bytes(data: dict) -> bytes:
    return (json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def _same_file(first: Path, second: Path) -> bool:
    try:
        return first.samefile(second)
    except FileNotFoundError:
        return False


def _reject_aliases(output: Path, protected_paths: list[Path]) -> None:
    for path in protected_paths:
        if path.resolve(strict=False) == output or _same_file(path, output):
            raise ValueError("snapshot destination aliases a Kconfig input or Zephyr output")


def check_snapshot_target(build: Path, protected_paths: list[Path]) -> Path:
    output = build.resolve(strict=True) / "lizp-static" / "lizp_kconfig.json"
    if output.parent.is_symlink() or output.is_symlink():
        raise ValueError("snapshot destination must not use symlinks")
    _reject_aliases(output, protected_paths)
    return output


def _stage_dir(build: Path, generation: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", generation):
        raise ValueError("invalid configure nonce")
    return build.resolve(strict=True) / f".lizp-cp5-{generation}"


def _write_private(path: Path, content: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as stream:
        if os.name == "posix":
            os.fchmod(stream.fileno(), 0o600)
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def stage_snapshot(kconf, *, board: str, redactions: list[str], build: Path, generation: str) -> None:
    content = snapshot_bytes(snapshot_data(kconf, board, redactions))
    if len(content) > _FILE_MAX:
        raise ValueError("snapshot exceeds snapshot v1 byte limit")
    stage = _stage_dir(build, generation)
    stage.mkdir(mode=0o700)  # Exclusive: cannot adopt an existing request.
    if os.name == "posix":
        stage.chmod(0o700)
    _write_private(stage / "snapshot.json", content)
    _write_private(stage / "sha256", hashlib.sha256(content).hexdigest().encode("ascii"))


def _file_mode(path: Path, expected: int | None = None) -> os.stat_result:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("expected a regular snapshot file")
    if expected is not None and os.name == "posix" and stat.S_IMODE(info.st_mode) != expected:
        raise ValueError("staged snapshot file is not private")
    return info


def _read_bounded(path: Path, limit: int, *, private: bool = False) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("expected a regular snapshot file")
        if private and os.name == "posix" and stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError("staged snapshot file is not private")
        if info.st_size > limit:
            raise ValueError("snapshot file exceeds its byte limit")
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("snapshot file exceeds its byte limit")
        return data


def finalize_staged_snapshot(
    *, build: Path, generation: str, board: str, protected_paths: list[Path]
) -> None:
    """After successful Zephyr resolution, publish exactly one public file."""
    output = check_snapshot_target(build, protected_paths)
    stage = _stage_dir(build, generation)
    info = stage.lstat()
    if not stat.S_ISDIR(info.st_mode) or (os.name == "posix" and stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("expected a private staging directory")
    pending, digest_file = stage / "snapshot.json", stage / "sha256"
    if set(os.listdir(stage)) != {pending.name, digest_file.name}:
        raise ValueError("snapshot staging directory has unexpected contents")
    for path in (pending, digest_file):
        _file_mode(path, 0o600)
        _reject_aliases(path, [output, *protected_paths])
    content = _read_bounded(pending, _FILE_MAX, private=True)
    digest = _read_bounded(digest_file, 64, private=True)
    if digest != hashlib.sha256(content).hexdigest().encode("ascii"):
        raise ValueError("staged snapshot has changed since extraction")
    snapshot = json.loads(content)
    if snapshot.get("configuration") != {"board": board}:
        raise ValueError("staged snapshot board differs from the configured image")

    try:
        previous = _file_mode(output)
    except FileNotFoundError:
        previous = None
    same = (
        previous is not None
        and (os.name != "posix" or stat.S_IMODE(previous.st_mode) == 0o600)
        and previous.st_size == len(content)
        and _read_bounded(output, len(content)) == content
    )
    if not same:
        output.parent.mkdir(mode=0o700, exist_ok=True)
        os.replace(pending, output)

    # Once published, cleanup cannot turn success into a failed configure.
    # If housekeeping fails, the nonce will not be reused on a later run.
    for name in (pending, digest_file):
        try:
            name.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        stage.rmdir()
    except OSError:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Finalize a staged Lizp Kconfig snapshot")
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--generation", required=True)
    parser.add_argument("--board", required=True)
    parser.add_argument("--protect", type=Path, action="append", default=[])
    args = parser.parse_args()
    try:
        finalize_staged_snapshot(
            build=args.build, generation=args.generation, board=args.board, protected_paths=args.protect
        )
    except (OSError, RuntimeError, ValueError, AttributeError):
        # Do not echo filesystem errors or decoder context from private data.
        print("Lizp Kconfig snapshot could not be safely published from this configure", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
