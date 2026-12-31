import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

import yaml

OPS = pathlib.Path(__file__).resolve().parents[1] / "ops"


GATEWAY = {
    "FREEHOLD_GATEWAY_URL": "http://gateway.example:4000/v1",
    "FREEHOLD_GATEWAY_FALLBACK_URL": "http://192.0.2.10:4000/v1",
}


def run(script, home, extra=None):
    return subprocess.run(
        [sys.executable, str(OPS / script)],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin", "FREEHOLD_ENGINE": "ds4", **(extra or {})},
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

    def test_local_installer_omlx_matches_the_server(self):
        result = run("install-local-model.py", self.home, {"FREEHOLD_ENGINE": "omlx"})
        self.assertEqual(result.returncode, 0, result.stderr)
        pin = json.loads((OPS.parent / "benchmarks/omlx-model.json").read_text())
        model_id = pin["default_served_id"]
        self.assertTrue(model_id.startswith("NemoChonk"))
        base = "http://%s:%s/v1" % (pin["server"]["host"], pin["server"]["port"])
        pi = json.loads((self.home / ".pi/agent/models.json").read_text())["providers"]["omlx"]
        entry = pi["models"][0]
        self.assertEqual((pi["baseUrl"], entry["id"]), (base, model_id))
        self.assertEqual([m["id"] for m in pi["models"]], [model_id, pin["model"]["served_id"]])
        self.assertEqual(entry["contextWindow"], pin["model_settings"]["max_context_window"])
        self.assertEqual(entry["maxTokens"], pin["agent"]["max_tokens"])
        settings = json.loads((self.home / ".pi/agent/settings.json").read_text())
        self.assertEqual(settings["compaction"]["reserveTokens"], pin["agent"]["compaction_reserve_tokens"])
        self.assertEqual(settings["httpIdleTimeoutMs"], pin["agent"]["http_idle_timeout_ms"])
        oc = json.loads((self.home / ".config/opencode/config.json").read_text())
        provider = oc["provider"]["omlx"]
        self.assertEqual(provider["options"]["baseURL"], base)
        self.assertEqual(provider["models"][model_id]["limit"],
                         {"context": pin["model_settings"]["max_context_window"], "output": pin["agent"]["max_tokens"]})
        self.assertIn(pin["model"]["served_id"], provider["models"])
        self.assertEqual(oc["model"], "omlx/" + model_id)
        self.assertTrue(oc["compaction"]["auto"])

    def test_local_installer_updates_existing_opencode_json(self):
        path = self.home / ".config/opencode/opencode.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"provider": {"other": {"npm": "keep"}}, "model": "other/keep"}))
        result = run("install-local-model.py", self.home, {"FREEHOLD_ENGINE": "omlx"})
        self.assertEqual(result.returncode, 0, result.stderr)
        oc = json.loads(path.read_text())
        self.assertIn("other", oc["provider"])
        self.assertIn("omlx", oc["provider"])
        self.assertEqual(oc["provider"]["omlx"]["options"]["baseURL"], "http://127.0.0.1:18080/v1")

    def test_gateway_installer_without_omnigent(self):
        result = run("install-gateway-model.py", self.home, GATEWAY)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.check_configs(["gateway", "gateway-fallback"])

    def test_gateway_installer_refuses_without_url_and_writes_nothing(self):
        result = run("install-gateway-model.py", self.home, {"FREEHOLD_GATEWAY_FALLBACK_URL": GATEWAY["FREEHOLD_GATEWAY_FALLBACK_URL"]})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FREEHOLD_GATEWAY_URL", result.stderr)
        self.assertEqual(list(self.home.rglob("*")), [])

    def test_gateway_installer_omits_fallback_when_unset(self):
        extra = {"FREEHOLD_GATEWAY_URL": GATEWAY["FREEHOLD_GATEWAY_URL"], "FREEHOLD_GATEWAY_NAME": "lab"}
        result = run("install-gateway-model.py", self.home, extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.check_configs(["lab"])
        pi = json.loads((self.home / ".pi/agent/models.json").read_text())
        oc = json.loads((self.home / ".config/opencode/config.json").read_text())
        og = yaml.safe_load((self.home / ".omnigent/config.yaml").read_text())
        for providers in (pi["providers"], oc["provider"], og["providers"]):
            self.assertEqual(sorted(providers), ["lab"])
        self.assertEqual(pi["providers"]["lab"]["baseUrl"], GATEWAY["FREEHOLD_GATEWAY_URL"])

    def test_gateway_installer_keeps_unrelated_provider_as_legacy(self):
        cfg = self.home / ".config/opencode/config.json"
        cfg.parent.mkdir(parents=True)
        old = {"options": {"baseURL": "http://127.0.0.1:8080/v1"}}
        cfg.write_text(json.dumps({"provider": {"gateway": old}}))
        result = run("install-gateway-model.py", self.home, GATEWAY)
        self.assertEqual(result.returncode, 0, result.stderr)
        providers = json.loads(cfg.read_text())["provider"]
        self.assertEqual(providers["gateway-legacy"], old)
        self.assertEqual(providers["gateway"]["options"]["baseURL"], GATEWAY["FREEHOLD_GATEWAY_URL"])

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
