"""Process-local KCONFIG_FUNCTIONS bridge for the pinned Zephyr frontend."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import importlib
import os
from pathlib import Path
import sys

import __main__
import kconfiglib

from lizp_zephyr_kconfig import check_snapshot_target, stage_snapshot


_FRONTEND_SHA256 = "7a63cea1542186546437e2655a1c91bbddb26a35393c1317a53d9ba65584696c"
_MODEL_SHA256 = "dd2e0aa56d16e3e08e24928477b31a6f34c73fd7159a001aabc6b2702cb99a43"


def _take_request() -> dict:
    request = {key: os.environ.pop(f"LIZP_CP5_{key}", "") for key in ("BUILD", "CONFIG", "GENERATION", "REDACT")}
    for key in ("PYTHONPATH", "KCONFIG_FUNCTIONS", "PYTHONDONTWRITEBYTECODE"):
        original = os.environ.pop(f"LIZP_CP5_ORIGINAL_{key}", "")
        if original:
            os.environ[key] = original[1:]
        else:
            os.environ.pop(key, None)
    # The bridge is already imported. Remove its added entry, unless the
    # equivalent entry already came from the caller's PYTHONPATH.
    path = str(Path(__file__).resolve().parent)
    original_paths = os.environ.get("PYTHONPATH", "").split(os.pathsep)
    if path in sys.path and not any(os.path.abspath(entry) == path for entry in original_paths):
        sys.path.remove(path)
    return request


def _base_functions() -> dict:
    name = os.environ.get("KCONFIG_FUNCTIONS", "kconfigfunctions")
    if name == __name__:
        raise SystemExit("recursive Lizp Kconfig function hook")
    try:
        original = importlib.import_module(name).functions
    except Exception:
        raise SystemExit("cannot preserve the configured Kconfig function module") from None
    if not isinstance(original, Mapping):
        raise SystemExit("configured Kconfig function module has no functions mapping")
    for key, entry in original.items():
        if not isinstance(key, str) or not key or not isinstance(entry, (tuple, list)) or len(entry) != 3:
            raise SystemExit("configured Kconfig function module has an invalid function entry")
        function, minimum, maximum = entry
        if (
            not callable(function)
            or type(minimum) is not int
            or minimum < 0
            or (maximum is not None and (type(maximum) is not int or maximum < minimum))
        ):
            raise SystemExit("configured Kconfig function module has an invalid function entry")
    return dict(original)


def _qualified_frontend():
    root = os.environ.get("ZEPHYR_BASE")
    if not root:
        return None
    frontend = Path(root).resolve() / "scripts" / "kconfig" / "kconfig.py"
    if Path(getattr(__main__, "__file__", "")).resolve() != frontend:
        return None
    model = frontend.with_name("kconfiglib.py")
    if (
        Path(kconfiglib.__file__).resolve() != model
        or hashlib.sha256(frontend.read_bytes()).hexdigest() != _FRONTEND_SHA256
        or hashlib.sha256(model.read_bytes()).hexdigest() != _MODEL_SHA256
    ):
        return None
    return __main__.main.__code__


def _install_writer(request: dict) -> None:
    frontend = _qualified_frontend()
    if frontend is None:
        return
    original = kconfiglib.Kconfig.write_config

    def write_config(kconf, filename=None, *args, **kwargs):
        # Auxiliary model calls and Zephyr's diagnostic evaluation to devnull
        # must leave the hook armed for the actual .config write.
        caller = sys._getframe(1)
        if caller.f_code is not frontend or filename == os.devnull:
            return original(kconf, filename, *args, **kwargs)
        kconfiglib.Kconfig.write_config = original
        static = kconf.syms.get("LIZP_STATIC")
        if static is None or not static.nodes:
            return original(kconf, filename, *args, **kwargs)
        if static.orig_type != kconfiglib.BOOL:
            raise SystemExit("LIZP_STATIC must be a Boolean Kconfig symbol")
        if static.str_value != "y":
            return original(kconf, filename, *args, **kwargs)

        # This is the argument object already parsed by the pinned frontend.
        # Do not reparse argv or infer the current inputs from .config.
        options = caller.f_locals["args"]
        config = Path(options.config_out)
        if filename != options.config_out or config.parent.resolve() / config.name != Path(request["CONFIG"]):
            raise SystemExit("Lizp Kconfig frontend does not belong to the prepared image")
        build = Path(request["BUILD"])
        try:
            check_snapshot_target(build, [
                config, Path(options.config_out + ".old"), Path(options.config_out + "-trace.json"),
                Path(options.config_out + "-trace.pickle"), Path(options.header_out),
                Path(options.kconfig_list_out), config.with_name(".cmake.dotconfig.checksum"),
                *(Path(path) for path in options.configs_in),
                *(Path(kconf.srctree) / source for source in kconf.kconfig_filenames),
            ])
        except (OSError, RuntimeError, ValueError):
            raise SystemExit("Lizp Kconfig snapshot would not be safe to publish") from None

        # Zephyr has already evaluated and validated this model. Stage before
        # the real .config write so producer failure cannot leave new .config
        # bytes under the previous fragment checksum.
        board = os.environ.get("BOARD", "")
        if revision := os.environ.get("BOARD_REVISION"):
            board += f"@{revision}"
        if qualifiers := os.environ.get("BOARD_QUALIFIERS"):
            board += f"/{qualifiers}"
        try:
            raw = bytes.fromhex(request["REDACT"]).decode("ascii")
        except ValueError:
            raise SystemExit("redaction selector does not name an exact defined v1 key") from None
        try:
            stage_snapshot(
                kconf, board=board, redactions=raw.split(";") if raw else [],
                build=build, generation=request["GENERATION"],
            )
        except ValueError as exc:
            # The model converter uses value-free diagnostics.
            raise SystemExit(f"Lizp Kconfig: {exc}") from None
        except (OSError, RuntimeError):
            raise SystemExit("Lizp Kconfig snapshot could not be staged") from None
        return original(kconf, filename, *args, **kwargs)

    kconfiglib.Kconfig.write_config = write_config


_request = _take_request()
functions = _base_functions()
if _request["BUILD"]:
    _install_writer(_request)
