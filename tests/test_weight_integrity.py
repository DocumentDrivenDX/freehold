#!/usr/bin/env python3
"""Focused unit tests for the weight-integrity gate and install-hel-model fix.

Uses tiny synthetic files in temp directories only: no real weights, no
network access, and the install-hel-model test runs against an isolated
HOME so the real ~/.pi is never touched. Run with:
    python3 -m unittest discover -s tests -v
"""
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load(name, relpath):
    spec = importlib.util.spec_from_file_location(name, REPO / relpath)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


vw = _load('verify_weight', 'ops/verify_weight.py')
dr = _load('download_ranges', 'benchmarks/download_ranges.py')

GOOD = b'good-weight-bytes' * 4  # 72 bytes, synthetic
BAD = b'bad-weight-bytes!!' * 4  # same 72-byte size as GOOD, wrong content
GOOD_SHA = hashlib.sha256(GOOD).hexdigest()
BAD_SHA = hashlib.sha256(BAD).hexdigest()


class VerifyWeightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def _write(self, name, content):
        path = self.dir / name
        path.write_bytes(content)
        return path

    def test_full_hash_then_valid_sidecar_fast_path(self):
        path = self._write('w.gguf', GOOD)
        ok, detail = vw.check(path, GOOD_SHA)
        self.assertTrue(ok, detail)
        self.assertIn('sidecar written', detail)
        record = json.loads(vw.sidecar_path(path).read_text())
        self.assertEqual(record['sha256'], GOOD_SHA)
        self.assertEqual(record['size'], len(GOOD))
        stat = path.stat()
        self.assertEqual(record['mtime_ns'], stat.st_mtime_ns)
        # Second run must take the fast path without re-hashing.
        real_sha = vw.sha256_file
        calls = []
        vw.sha256_file = lambda p: calls.append(p) or real_sha(p)
        try:
            ok, detail = vw.check(path, GOOD_SHA)
        finally:
            vw.sha256_file = real_sha
        self.assertTrue(ok)
        self.assertIn('fast path', detail)
        self.assertEqual(calls, [], 'fast path must not re-hash the file')

    def test_tampered_file_with_stale_sidecar_refused_and_deleted(self):
        path = self._write('w.gguf', GOOD)
        vw.write_verified_sidecar(path, GOOD_SHA)
        path.write_bytes(BAD)  # tamper; mtime changes so the sidecar goes stale
        ok, detail = vw.check(path, GOOD_SHA)
        self.assertFalse(ok)
        self.assertIn('mismatch', detail)
        self.assertFalse(path.exists(), 'corrupt file must be deleted')
        self.assertFalse(vw.sidecar_path(path).exists(), 'stale sidecar must be deleted')

    def test_no_delete_keeps_corrupt_file(self):
        path = self._write('w.gguf', BAD)
        ok, _ = vw.check(path, GOOD_SHA, delete_on_mismatch=False)
        self.assertFalse(ok)
        self.assertTrue(path.exists())

    def test_missing_file_reports_missing(self):
        ok, detail = vw.check(self.dir / 'absent.gguf', GOOD_SHA)
        self.assertFalse(ok)
        self.assertTrue(detail.startswith('missing'))
        self.assertEqual(vw.main([str(self.dir / 'absent.gguf'), '--sha256', GOOD_SHA]), 2)

    def test_cli_exit_codes(self):
        good = self._write('good.gguf', GOOD)
        bad = self._write('bad.gguf', BAD)
        self.assertEqual(vw.main([str(good), '--sha256', GOOD_SHA]), 0)
        self.assertEqual(vw.main([str(bad), '--sha256', GOOD_SHA]), 1)

    def test_size_mismatch_is_rejected(self):
        path = self._write('w.gguf', GOOD)
        ok, detail = vw.check(path, GOOD_SHA, expected_size=len(GOOD) + 1)
        self.assertFalse(ok)
        self.assertIn('size mismatch', detail)
        self.assertFalse(path.exists())


class FakeResponse:
    def __init__(self, data, content_range):
        self._data = data
        self.status = 206
        self.headers = {'Content-Range': content_range}

    def read(self, n=-1):
        if n is None or n < 0:
            chunk, self._data = self._data, b''
            return chunk
        chunk, self._data = self._data[:n], self._data[n:]
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class DownloadRangesTests(unittest.TestCase):
    """Exercises main() end-to-end against a fake ranged HTTP server."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'benchmarks').mkdir()
        self.meta = self.root / 'benchmarks/model.json'
        self.meta.write_text(json.dumps({
            'repo': 'synthetic/test', 'revision': 'deadbeef',
            'file': 'W.gguf', 'size': len(GOOD),
        }))
        self.target = self.root / 'ds4/gguf/W.gguf'
        self.target.parent.mkdir(parents=True, exist_ok=True)
        self._real_root = dr.ROOT
        self._real_urlopen = dr.URLOPEN
        self.network_calls = []
        dr.ROOT = self.root
        dr.URLOPEN = self._fake_urlopen
        self.addCleanup(self._restore)

    def _restore(self):
        dr.ROOT = self._real_root
        dr.URLOPEN = self._real_urlopen

    def _fake_urlopen(self, request, timeout=None):
        self.network_calls.append(request)
        rng = request.headers['Range']  # bytes=low-high
        low, high = (int(x) for x in rng.split('=', 1)[1].split('-', 1))
        size = len(GOOD)
        if high >= size:
            raise AssertionError('test fixture only serves one full-file range')
        return FakeResponse(GOOD[low:high + 1], f'bytes {low}-{high}/{size}')

    def _forbid_network(self):
        def forbid(request, timeout=None):
            raise AssertionError('network must not be used on the fast path')
        dr.URLOPEN = forbid

    def test_corrupt_same_size_file_deleted_and_refetched(self):
        self.target.write_bytes(BAD)  # same size as GOOD, wrong content
        rc = dr.main(['benchmarks/model.json', '--sha256', GOOD_SHA])
        self.assertEqual(rc, 0)
        self.assertEqual(self.target.read_bytes(), GOOD)
        self.assertTrue(vw.sidecar_is_valid(self.target, GOOD_SHA))
        self.assertTrue(self.network_calls, 'corrupt file must trigger a re-download')

    def test_valid_sidecar_fast_path_skips_network(self):
        self.target.write_bytes(GOOD)
        vw.write_verified_sidecar(self.target, GOOD_SHA)
        self._forbid_network()
        rc = dr.main(['benchmarks/model.json', '--sha256', GOOD_SHA])
        self.assertEqual(rc, 0)
        self.assertEqual(self.network_calls, [])

    def test_tampered_file_with_stale_sidecar_is_refused_then_healed(self):
        self.target.write_bytes(GOOD)
        vw.write_verified_sidecar(self.target, GOOD_SHA)
        self.target.write_bytes(BAD)  # tamper: sidecar now stale
        rc = dr.main(['benchmarks/model.json', '--sha256', GOOD_SHA])
        self.assertEqual(rc, 0)
        self.assertEqual(self.target.read_bytes(), GOOD)
        self.assertTrue(vw.sidecar_is_valid(self.target, GOOD_SHA))
        # Direct refusal semantics: without deletion the corrupt file stays.
        self.target.write_bytes(BAD)
        ok, detail = vw.check(self.target, GOOD_SHA, delete_on_mismatch=False)
        self.assertFalse(ok)
        self.assertIn('mismatch', detail)
        self.assertTrue(self.target.exists())

    def test_post_download_hash_mismatch_deletes_and_fails(self):
        def bad_server(request, timeout=None):
            self.network_calls.append(request)
            rng = request.headers['Range']
            low, high = (int(x) for x in rng.split('=', 1)[1].split('-', 1))
            return FakeResponse(BAD[low:high + 1], f'bytes {low}-{high}/{len(GOOD)}')

        dr.URLOPEN = bad_server
        rc = dr.main(['benchmarks/model.json', '--sha256', GOOD_SHA])
        self.assertEqual(rc, 1)
        self.assertFalse(self.target.exists(), 'mismatched download must be deleted')
        self.assertFalse(vw.sidecar_path(self.target).exists())

    def test_backwards_compatible_without_sha256(self):
        rc = dr.main(['benchmarks/model.json'])
        self.assertEqual(rc, 0)
        self.assertEqual(self.target.read_bytes(), GOOD)
        self.assertFalse(vw.sidecar_path(self.target).exists(),
                         'no sidecar required when --sha256 is omitted')

    def test_existing_wrong_size_triggers_download(self):
        self.target.write_bytes(GOOD[:10])
        rc = dr.main(['benchmarks/model.json', '--sha256', GOOD_SHA])
        self.assertEqual(rc, 0)
        self.assertEqual(self.target.read_bytes(), GOOD)


class InstallHelModelTests(unittest.TestCase):
    def test_pi_apikey_uses_env_expansion_syntax(self):
        with tempfile.TemporaryDirectory() as home:
            home_path = Path(home)
            (home_path / '.omnigent').mkdir()
            (home_path / '.omnigent/config.yaml').write_text('{}\n')
            env = dict(os.environ, HOME=str(home_path))
            proc = subprocess.run(
                [sys.executable, str(REPO / 'ops/install-hel-model.py')],
                env=env, cwd=str(REPO), capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            models = json.loads((home_path / '.pi/agent/models.json').read_text())
            for provider in ('hel', 'hel-ip'):
                self.assertEqual(models['providers'][provider]['apiKey'],
                                 '$HEL_GATEWAY_API_KEY')
            opencode = json.loads((home_path / '.config/opencode/config.json').read_text())
            for provider in ('hel', 'hel-ip'):
                self.assertEqual(opencode['provider'][provider]['options']['apiKey'],
                                 '{env:HEL_GATEWAY_API_KEY}')
            import yaml
            omnigent = yaml.safe_load((home_path / '.omnigent/config.yaml').read_text())
            for provider in ('hel', 'hel-ip'):
                self.assertEqual(omnigent['providers'][provider]['openai']['api_key_ref'],
                                 'env:HEL_GATEWAY_API_KEY')


if __name__ == '__main__':
    unittest.main()