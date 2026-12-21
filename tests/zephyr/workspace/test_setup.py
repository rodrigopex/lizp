"""Offline bootstrap checks using west and tiny local Git repositories."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml


SOURCE = Path(__file__).resolve().parent


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.project = self.root / "bvm"
        self.seed = self.project / "tests/zephyr/workspace"
        self.seed.mkdir(parents=True)
        shutil.copyfile(SOURCE / "setup.sh", self.seed / "setup.sh")
        shutil.copyfile(SOURCE / "west.yml", self.seed / "west.yml")
        self.workspace = self.project / "ws"
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        WEST_CONFIG_GLOBAL=os.devnull, WEST_CONFIG_SYSTEM=os.devnull)
        self.env.pop("WEST_CONFIG_LOCAL", None)
        self.env.pop("ZEPHYR_BASE", None)

    def command(self, *args, cwd=None, check=True):
        return subprocess.run(args, cwd=cwd or self.project, env=self.env,
                              check=check, capture_output=True, text=True)

    def bootstrap(self):
        return self.command("sh", str(self.seed / "setup.sh"), check=False)

    def repository(self, name, files):
        repo = self.root / name
        repo.mkdir()
        self.command("git", "init", "-q", cwd=repo)
        commit = ("git", "-c", "user.name=BVM Test", "-c", "user.email=bvm@example.invalid",
                  "commit", "-qm")
        self.command(*commit, "Initial", "--allow-empty", cwd=repo)
        for path, text in files.items():
            (repo / path).write_text(text, encoding="utf-8")
        self.command("git", "add", ".", cwd=repo)
        self.command(*commit, "Fixture", cwd=repo)
        return repo.as_uri(), self.command("git", "rev-parse", "HEAD", cwd=repo).stdout.strip()

    def use_local_repositories(self, allowlist=True):
        cmsis_url, cmsis_rev = self.repository("cmsis", {"fixture": "cmsis_6"})
        nordic_url, nordic_rev = self.repository("nordic", {"fixture": "hal_nordic"})
        zephyr_url, zephyr_rev = self.repository("zephyr", {"west.yml": f"""\
manifest:
  projects:
    - name: cmsis_6
      url: {cmsis_url}
      revision: {cmsis_rev}
      path: modules/hal/cmsis_6
    - name: hal_nordic
      url: {nordic_url}
      revision: {nordic_rev}
      path: modules/hal/nordic
    - name: extra
      url: {cmsis_url}
      revision: {cmsis_rev}
"""})
        manifest = yaml.safe_load((SOURCE / "west.yml").read_text(encoding="utf-8"))
        zephyr = manifest["manifest"]["projects"][0]
        zephyr.update(url=zephyr_url, revision=zephyr_rev)
        if not allowlist:
            zephyr["import"] = True
        (self.seed / "west.yml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
        return {
            "zephyr": zephyr_rev,
            "modules/hal/cmsis_6": cmsis_rev,
            "modules/hal/nordic": nordic_rev,
        }

    def test_depth_one_bootstrap_ignores_inherited_zephyr_base(self):
        pins = self.use_local_repositories()
        inherited = self.root / "other"
        (inherited / ".west").mkdir(parents=True)
        (inherited / "zephyr").mkdir()
        self.env["ZEPHYR_BASE"] = str(inherited / "zephyr")
        result = self.bootstrap()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for path, pin in pins.items():
            repo = self.workspace / path
            self.assertEqual(self.command("git", "rev-parse", "HEAD", cwd=repo).stdout.strip(), pin)
            self.assertEqual(self.command("git", "rev-list", "--count", "HEAD", cwd=repo).stdout.strip(), "1")
        self.assertFalse((self.workspace / "extra").exists())

    def test_unexpected_import_is_rejected_before_fetching_modules(self):
        self.use_local_repositories(allowlist=False)
        result = self.bootstrap()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("Unexpected west project set", result.stderr)
        self.assertTrue((self.workspace / "zephyr").is_dir())
        self.assertFalse((self.workspace / "extra").exists())
        self.assertFalse((self.workspace / "modules").exists())

    def test_parent_workspace_rejected_without_creating_ws(self):
        (self.root / ".west").mkdir()
        result = self.bootstrap()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("inside an existing west workspace", result.stderr)
        self.assertFalse(self.workspace.exists())

    def test_failed_init_can_be_retried(self):
        self.use_local_repositories()
        real_path = self.env["PATH"]
        shims = self.root / "shims"
        shims.mkdir()
        west = shims / "west"
        west.write_text("""#!/bin/sh
case "$1" in
    init) mkdir .west; : > .west/config; exit 1 ;;
    *) PATH="$REAL_PATH" exec west "$@" ;;
esac
""", encoding="utf-8")
        west.chmod(0o755)
        self.env.update(REAL_PATH=real_path, PATH=f"{shims}{os.pathsep}{real_path}")
        result = self.bootstrap()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.workspace.exists(), result.stdout + result.stderr)
        self.env["PATH"] = real_path
        result = self.bootstrap()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
