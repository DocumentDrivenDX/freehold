"""Check Pi installer snapshots without touching a real profile."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("installer", Path(__file__).with_name("install-pi-router.py"))
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class InstallerTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.profile = self.root / "profile"
        self.profile.mkdir()
        patcher = patch.object(Path, "home", return_value=self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.old_umask = os.umask(0o077)
        self.addCleanup(os.umask, self.old_umask)
        self.state = installer.local_state(self.profile)
        self.key = self.root / "input.key"
        self.key.write_bytes(b"new-fixture")
        stream = contextlib.redirect_stdout(io.StringIO())
        stream.__enter__()
        self.addCleanup(stream.__exit__, None, None, None)

    def install(self):
        installer.install(self.profile, "http://100.64.0.1:18440/v1", self.key)
        return next((self.state / "router-backups").iterdir())

    def test_symlinks_modes_and_exact_restore(self):
        before = {}
        for name, data in (("models.json", b'{"providers":{"other":{}}}\n'),
                           ("settings.json", b'{"unrelated":true}\n')):
            target = self.root / name
            target.write_bytes(data)
            target.chmod(0o640)
            (self.profile / name).symlink_to(target)
            before[name] = data
        snapshot = self.install()
        self.install()
        self.assertEqual(1, len(list(snapshot.parent.iterdir())))
        # A home dotfiles tree may become a Git worktree after installation.
        (self.root / ".git").mkdir()
        self.assertEqual(self.state, installer.local_state(self.profile, check=False))
        installer.restore(self.profile, self.state, snapshot)
        for name, data in before.items():
            path = self.profile / name
            self.assertTrue(path.is_symlink())
            self.assertEqual(data, path.read_bytes())
            self.assertEqual(0o640, path.stat().st_mode & 0o777)
        self.assertFalse((self.profile / "extensions").exists())
        self.assertFalse((self.state / installer.KEY_NAME).exists())

    def test_rollback_refuses_missing_backup_and_subsequent_edits(self):
        models = self.profile / "models.json"
        models.write_bytes(b'{"providers":{"other":{}}}\n')
        snapshot = self.install()
        applied = models.read_bytes()
        saved = snapshot / "models.json"
        data = saved.read_bytes()
        saved.unlink()
        with self.assertRaisesRegex(ValueError, "missing models.json"):
            installer.restore(self.profile, self.state, snapshot)
        self.assertEqual(applied, models.read_bytes())
        saved.write_bytes(data)
        models.write_bytes(b'{"providers":{"newer":{}}}\n')
        with self.assertRaisesRegex(ValueError, "changed since installation"):
            installer.restore(self.profile, self.state, snapshot)
        self.assertIn("newer", models.read_text())

    def test_light_model_survives_reinstall_and_retired_key_is_removed(self):
        self.install()
        settings = (self.profile / "settings.json").read_bytes()
        path = self.profile / "models.json"
        stale = json.loads(path.read_text())
        stale["providers"][installer.PROVIDER]["models"][0]["contextWindow"] = 32768
        stale["providers"][installer.PROVIDER]["models"][0]["maxTokens"] = 4096
        path.write_text(json.dumps(stale))
        installer.update_qwen4_limits(self.profile)
        installer.add_model(self.profile, "light-fixture", "Light fixture", 65536, 8192, "qwen-chat-template")
        installer.install(self.profile, "http://100.64.0.1:18440/v1", self.key)
        models = json.loads((self.profile / "models.json").read_text())
        catalog = models["providers"][installer.PROVIDER]["models"]
        self.assertEqual([installer.MODEL, "light-fixture"], [m["id"] for m in catalog])
        self.assertEqual((114688, 8192), (catalog[0]["contextWindow"], catalog[0]["maxTokens"]))
        self.assertEqual(settings, (self.profile / "settings.json").read_bytes())

        legacy = self.profile / installer.KEY_NAME
        legacy.write_bytes(b"new-fixture\n")
        retired = hashlib.sha256(b"new-fixture").hexdigest()
        with self.assertRaisesRegex(ValueError, "has not been rotated"):
            installer.retire_profile_key(self.profile, retired)
        new = self.root / "rotated.key"
        new.write_bytes(b"rotated-fixture")
        installer.rotate_key(self.profile, new)
        self.assertTrue(legacy.exists())
        with self.assertRaisesRegex(ValueError, "does not match"):
            installer.retire_profile_key(self.profile, "wrong")
        installer.retire_profile_key(self.profile, retired)
        self.assertFalse(legacy.exists())
        self.assertEqual(b"rotated-fixture\n", (self.state / installer.KEY_NAME).read_bytes())


if __name__ == "__main__":
    unittest.main()
