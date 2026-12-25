import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

import yaml

OPS = pathlib.Path(__file__).resolve().parents[1] / "ops"


def run(script, home):
    return subprocess.run(
        [sys.executable, str(OPS / script)],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )


class ClientInstallerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)

    def check_configs(self, local_keys):
        pi = json.loads((self.home / ".pi/agent/models.json").read_text())
        oc = json.loads((self.home / ".config/opencode/config.json").read_text())
        og = yaml.safe_load((self.home / ".omnigent/config.yaml").read_text())
        for key in local_keys:
            self.assertIn(key, pi["providers"])
            self.assertIn(key, oc["provider"])
            self.assertIn(key, og["providers"])

    def test_local_installer_without_omnigent(self):
        result = run("install-local-model.py", self.home)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.check_configs(["dwarfstar4"])

    def test_hel_installer_without_omnigent(self):
        result = run("install-hel-model.py", self.home)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.check_configs(["hel", "hel-ip"])

    def test_local_installer_clears_previous_default(self):
        cfg = self.home / ".omnigent/config.yaml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(yaml.safe_dump({"providers": {"other": {"kind": "local", "default": "pi"}}}))
        result = run("install-local-model.py", self.home)
        self.assertEqual(result.returncode, 0, result.stderr)
        providers = yaml.safe_load(cfg.read_text())["providers"]
        self.assertNotIn("default", providers["other"])
        self.assertEqual(providers["dwarfstar4"]["default"], "pi")
        self.assertEqual(len(list(cfg.parent.glob("config.yaml.before-qwen-*"))), 1)


if __name__ == "__main__":
    unittest.main()
