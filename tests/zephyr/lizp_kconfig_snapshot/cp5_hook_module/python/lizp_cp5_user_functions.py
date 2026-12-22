"""Test-only user KCONFIG_FUNCTIONS module chained by the CP5 bridge."""

import os
from pathlib import Path
import sys

import kconfigfunctions
import kconfiglib


_auxiliary_written = False


def cp5_user_probe(kconf, name):
    global _auxiliary_written
    tools = str(Path(__file__).resolve().parents[5] / "tools")
    original_paths = os.environ["CP5_TEST_EXPECT_PYTHONPATH"].split(os.pathsep)
    tools_expected = any(os.path.abspath(entry) == tools for entry in original_paths)
    if (
        any(key in os.environ for key in ("LIZP_CP5_BUILD", "LIZP_CP5_CONFIG", "LIZP_CP5_GENERATION", "LIZP_CP5_REDACT"))
        or os.environ["KCONFIG_FUNCTIONS"] != __name__
        or os.environ.get("PYTHONPATH") != os.environ["CP5_TEST_EXPECT_PYTHONPATH"]
        or os.environ.get("PYTHONDONTWRITEBYTECODE", "") != os.environ.get("CP5_TEST_EXPECT_BYTECODE", "")
        or (tools in sys.path) != tools_expected
    ):
        raise RuntimeError("Lizp changed the original Kconfig evaluation environment")
    if not _auxiliary_written:
        _auxiliary_written = True
        auxiliary_dir = Path(os.environ["KCONFIG_CONFIG"]).parent / "cp5-auxiliary-kconfig"
        auxiliary_dir.mkdir(parents=True, exist_ok=True)
        root = auxiliary_dir / "Kconfig"
        config = auxiliary_dir / "empty.conf"
        root.write_text(
            'mainmenu "auxiliary Kconfig model"\nconfig AUX_ONLY\n    bool\n    default y\n',
            encoding="utf-8",
        )
        config.write_text("", encoding="ascii")
        auxiliary = kconfiglib.Kconfig(str(root), warn_to_stderr=False)
        auxiliary.load_config(str(config))
        auxiliary.write_config(str(auxiliary_dir / ".config"))
        try:
            auxiliary.write_config(str(auxiliary_dir / "missing" / ".config"))
        except OSError:
            pass
        else:
            raise RuntimeError("auxiliary Kconfig writer unexpectedly succeeded")
    return "y"


functions = dict(kconfigfunctions.functions)
functions["cp5_user_probe"] = (cp5_user_probe, 0, 0)
