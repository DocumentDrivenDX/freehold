import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PROFILE_PY = REPO / 'qwen4-3090ti' / 'profile.py'
PIN_JSON = REPO / 'benchmarks' / 'qengine-qwen4.json'


def load_profile_module():
    spec = importlib.util.spec_from_file_location('freehold_qwen4_profile', PROFILE_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ProfileSelectionTests(unittest.TestCase):
    def setUp(self):
        self.profile = load_profile_module()

    def test_fleet_gpu_names_classify(self):
        cases = {
            'NVIDIA GeForce RTX 3090 Ti': 'rtx-3090-ti',
            'NVIDIA GeForce RTX 3090': 'rtx-3090',
            'NVIDIA GeForce RTX 5090 Laptop GPU': 'rtx-5090-laptop',
            'NVIDIA GeForce RTX 5080': 'rtx-5080',
            'NVIDIA GeForce RTX 3060': 'rtx-3060',
        }
        for gpu_name, expected in cases.items():
            with self.subTest(gpu_name=gpu_name):
                self.assertEqual(self.profile.choose(gpu_name), expected)

    def test_unknown_gpu_falls_back_to_rtx_3090_ti(self):
        self.assertEqual(self.profile.choose('NVIDIA GeForce GTX 1050 Ti'), 'rtx-3090-ti')
        self.assertEqual(self.profile.choose(''), 'rtx-3090-ti')

    def test_ti_match_precedes_bare_3090(self):
        names = list(json.loads(PIN_JSON.read_text())['profiles'])
        self.assertLess(names.index('rtx-3090-ti'), names.index('rtx-3090'))

    def test_explicit_selection_wins_over_detection(self):
        saved = os.environ.get('FREEHOLD_QWEN4_PROFILE')
        os.environ['FREEHOLD_QWEN4_PROFILE'] = 'rtx-3060'
        try:
            self.assertEqual(self.profile.choose('NVIDIA GeForce RTX 5090 Laptop GPU'), 'rtx-3060')
        finally:
            os.environ.pop('FREEHOLD_QWEN4_PROFILE', None)
            if saved is not None:
                os.environ['FREEHOLD_QWEN4_PROFILE'] = saved

    def test_unknown_explicit_profile_is_rejected(self):
        saved = os.environ.get('FREEHOLD_QWEN4_PROFILE')
        os.environ['FREEHOLD_QWEN4_PROFILE'] = 'rtx-4090'
        try:
            with self.assertRaises(SystemExit):
                self.profile.choose('NVIDIA GeForce RTX 3090 Ti')
        finally:
            os.environ.pop('FREEHOLD_QWEN4_PROFILE', None)
            if saved is not None:
                os.environ['FREEHOLD_QWEN4_PROFILE'] = saved

    def test_small_vram_profiles_disable_the_drafter(self):
        pin = json.loads(PIN_JSON.read_text())
        for name in ('rtx-5080', 'rtx-3060'):
            with self.subTest(profile=name):
                self.assertEqual(pin['profiles'][name]['flash_dflash'], 0)

    def test_cli_emits_dflash_for_the_rtx_3060(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, str(PROFILE_PY), 'NVIDIA GeForce RTX 3060'],
                capture_output=True, text=True, timeout=30,
                env={'PATH': '/usr/bin:/bin', 'HOME': tmp},
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        self.assertIn('FREEHOLD_QWEN4_PROFILE=rtx-3060', out)
        self.assertIn('FLASH_DFLASH=0', out)
        self.assertIn('FLASH_MAX_SEQS=1', out)
        self.assertIn('FLASH_KV_ARCHIVE_GB=4', out)


if __name__ == '__main__':
    unittest.main()