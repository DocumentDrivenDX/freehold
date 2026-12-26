#!/usr/bin/env python3
"""Focused unit tests for the weight-integrity gate and install-gateway-model fix.

Uses tiny synthetic files in temp directories only: no real weights, no
network access, and the install-gateway-model test runs against an isolated
HOME so the real ~/.pi is never touched. It needs the packages in
requirements.txt, so run it with:
    make test
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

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

    def test_invalid_or_empty_sha256_rejected_without_touching_files(self):
        path = self._write('w.gguf', BAD)
        for bad in ('', 'abc123', 'z' * 64, GOOD_SHA[:-1], GOOD_SHA + '0'):
            self.assertEqual(vw.main([str(path), '--sha256', bad]), 2, repr(bad))
            self.assertTrue(path.exists(), 'invalid --sha256 must not delete the file')
            self.assertFalse(vw.sidecar_path(path).exists())
        ok, detail = vw.check(path, '')
        self.assertFalse(ok)
        self.assertIn('invalid sha256', detail)
        self.assertTrue(path.exists())

    def test_corrupt_json_sidecar_recovers_via_full_hash(self):
        path = self._write('w.gguf', GOOD)
        vw.sidecar_path(path).write_text('{not json at all')
        ok, detail = vw.check(path, GOOD_SHA)
        self.assertTrue(ok, detail)
        record = json.loads(vw.sidecar_path(path).read_text())
        self.assertEqual(record['sha256'], GOOD_SHA)

    def test_file_changed_during_hash_fails_without_sidecar(self):
        path = self._write('w.gguf', GOOD)
        real_read = os.read
        appended = []

        def read_then_append(fd, n):
            data = real_read(fd, n)
            if data and not appended:  # mutate the file exactly once, mid-hash
                appended.append(True)
                with open(str(path), 'ab') as handle:
                    handle.write(b'append-during-hash')
            return data

        with mock.patch.object(os, 'read', read_then_append):
            with self.assertRaises(vw.FileChangedDuringHash):
                vw.sha256_file_stable(path)
            appended.clear()  # re-arm the one-shot tamper for the next hash
            ok, detail = vw.check(path, GOOD_SHA)
        self.assertFalse(ok)
        self.assertIn('changed', detail)
        self.assertTrue(path.exists(), 'a changed file must not be deleted by verification')
        self.assertFalse(vw.sidecar_path(path).exists(),
                         'no sidecar may be recorded for a file that changed mid-hash')

    def test_symlink_mismatch_removes_only_the_link(self):
        real_dir = self.dir / 'real'
        real_dir.mkdir()
        real = real_dir / 'target.gguf'
        real.write_bytes(BAD)
        link = self.dir / 'link.gguf'
        link.symlink_to(real)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            ok, detail = vw.check(link, GOOD_SHA)
        self.assertFalse(ok)
        self.assertIn('mismatch', detail)
        self.assertFalse(link.is_symlink(), 'the symlink itself must be removed')
        self.assertTrue(real.exists(), 'the symlink target must be left untouched')
        self.assertEqual(real.read_bytes(), BAD)
        self.assertIn('symlink', err.getvalue())
        self.assertIn('untouched', err.getvalue())

    def test_symlinked_sidecar_unlinked_not_followed(self):
        weight = self._write('w.gguf', BAD)
        secret = self._write('secret.bin', b'keep-me')
        vw.sidecar_path(weight).symlink_to(secret)
        vw.delete_corrupt(weight)
        self.assertFalse(weight.exists())
        self.assertFalse(vw.sidecar_path(weight).is_symlink())
        self.assertTrue(secret.exists())
        self.assertEqual(secret.read_bytes(), b'keep-me')

    def test_symlinked_sidecar_is_not_trusted(self):
        path = self._write('w.gguf', BAD)
        stat = path.stat()
        forged = self._write('forged.json', json.dumps(
            {'sha256': GOOD_SHA, 'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns}).encode())
        vw.sidecar_path(path).symlink_to(forged)
        self.assertFalse(vw.sidecar_is_valid(path, GOOD_SHA))
        ok, detail = vw.check(path, GOOD_SHA, delete_on_mismatch=False)
        self.assertFalse(ok, detail)
        self.assertIn('mismatch', detail)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs mkfifo')
    def test_fifo_sidecar_is_invalid_without_hanging(self):
        path = self._write('w.gguf', GOOD)
        os.mkfifo(str(vw.sidecar_path(path)))
        self.assertIsNone(vw.read_sidecar(path))

    def test_read_only_dir_sidecar_warning_but_exit_zero(self):
        if hasattr(os, 'geteuid') and os.geteuid() == 0:
            self.skipTest('root ignores directory permissions')
        ro = self.dir / 'ro'
        ro.mkdir()
        path = ro / 'w.gguf'
        path.write_bytes(GOOD)
        ro.chmod(0o555)
        self.addCleanup(ro.chmod, 0o755)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = vw.main([str(path), '--sha256', GOOD_SHA])
        self.assertEqual(rc, 0, 'hash passed; sidecar failure must not fail verification')
        self.assertIn('could not write sidecar', err.getvalue())
        self.assertFalse(vw.sidecar_path(path).exists())
        self.assertEqual([p.name for p in ro.iterdir()], ['w.gguf'],
                         'temp files must be cleaned up')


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
        self.assertFalse((self.root / 'ds4/gguf/W.gguf.ranges.json').exists(),
                         'range state must not survive a failed download')
        self.assertFalse((self.root / 'ds4/gguf/W.gguf.ranged-part').exists(),
                         'partial file must not survive a failed download')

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

    def test_leftover_ranges_json_without_part_is_cleaned(self):
        state = self.root / 'ds4/gguf/W.gguf.ranges.json'
        state.write_text('[0]')
        rc = dr.main(['benchmarks/model.json', '--sha256', GOOD_SHA])
        self.assertEqual(rc, 0)
        self.assertEqual(self.target.read_bytes(), GOOD)
        self.assertFalse(state.exists(), 'leftover range state must be removed')
        self.assertFalse((self.root / 'ds4/gguf/W.gguf.ranged-part').exists())

    def test_corrupt_delete_clears_part_and_state(self):
        self.target.write_bytes(b'\xcc' * len(GOOD))  # same size, wrong content
        part = self.root / 'ds4/gguf/W.gguf.ranged-part'
        part.write_bytes(b'stale-partial')
        state = self.root / 'ds4/gguf/W.gguf.ranges.json'
        state.write_text('[0]')
        rc = dr.main(['benchmarks/model.json', '--sha256', GOOD_SHA])
        self.assertEqual(rc, 0)
        self.assertEqual(self.target.read_bytes(), GOOD)
        self.assertFalse(part.exists())
        self.assertFalse(state.exists())
        self.assertTrue(vw.sidecar_is_valid(self.target, GOOD_SHA))

    def test_complete_artifact_early_return_removes_leftovers(self):
        leftovers = [self.root / 'ds4/gguf/W.gguf.ranges.json',
                     self.root / 'ds4/gguf/W.gguf.ranged-part']
        self._forbid_network()
        # no digest; full hash (writes the sidecar); sidecar fast path; no digest again
        for args in ([], ['--sha256', GOOD_SHA], ['--sha256', GOOD_SHA], []):
            with self.subTest(args=args):
                if not self.target.exists():
                    self.target.write_bytes(GOOD)
                for path in leftovers:
                    path.write_text('[0]')
                self.assertEqual(dr.main(['benchmarks/model.json', *args]), 0)
                self.assertEqual([p for p in leftovers if p.exists()], [])

    def test_invalid_or_empty_sha256_never_touches_files(self):
        self.target.write_bytes(GOOD)
        state = self.root / 'ds4/gguf/W.gguf.ranges.json'
        state.write_text('[0]')
        for bad in ('', 'abc', 'z' * 64):
            rc = dr.main(['benchmarks/model.json', '--sha256', bad])
            self.assertEqual(rc, 2, repr(bad))
            self.assertEqual(self.target.read_bytes(), GOOD, 'file must survive')
            self.assertTrue(state.exists(), 'state must survive an invalid --sha256')
        self.assertEqual(self.network_calls, [], 'invalid --sha256 must not reach the network')


class InstallGatewayModelTests(unittest.TestCase):
    def test_pi_apikey_uses_env_expansion_syntax(self):
        with tempfile.TemporaryDirectory() as home:
            home_path = Path(home)
            (home_path / '.omnigent').mkdir()
            (home_path / '.omnigent/config.yaml').write_text('{}\n')
            env = dict(os.environ, HOME=str(home_path),
                       FREEHOLD_GATEWAY_URL='http://gateway.example:4000/v1',
                       FREEHOLD_GATEWAY_FALLBACK_URL='http://192.0.2.10:4000/v1')
            env.pop('FREEHOLD_GATEWAY_NAME', None)
            proc = subprocess.run(
                [sys.executable, str(REPO / 'ops/install-gateway-model.py')],
                env=env, cwd=str(REPO), capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            models = json.loads((home_path / '.pi/agent/models.json').read_text())
            for provider in ('gateway', 'gateway-fallback'):
                self.assertEqual(models['providers'][provider]['apiKey'],
                                 '$FREEHOLD_GATEWAY_API_KEY')
            opencode = json.loads((home_path / '.config/opencode/config.json').read_text())
            for provider in ('gateway', 'gateway-fallback'):
                self.assertEqual(opencode['provider'][provider]['options']['apiKey'],
                                 '{env:FREEHOLD_GATEWAY_API_KEY}')
            omnigent_text = (home_path / '.omnigent/config.yaml').read_text()
            for provider in ('gateway', 'gateway-fallback'):
                self.assertIn(provider + ':', omnigent_text)
            self.assertIn('api_key_ref: env:FREEHOLD_GATEWAY_API_KEY', omnigent_text)


class ServeScriptGateTests(unittest.TestCase):
    """serve-qwen.sh / serve-glm.sh / agent-qwen.sh arg inspection and weight gating, via stubs."""

    SERVERS = (
        ('serve-qwen.sh', 'benchmarks/qwen-model.json', 'Qwen3.8-Flash-Next-Q4.gguf'),
        ('serve-glm.sh', 'benchmarks/model.json', 'GLM-5.3-Flash-Q2.gguf'),
    )
    SCRIPTS = SERVERS + (
        ('agent-qwen.sh', 'benchmarks/qwen-model.json', 'Qwen3.8-Flash-Next-Q4.gguf'),
    )
    WEIGHT = b'gate-test-weight-bytes'
    WEIGHT_SHA = hashlib.sha256(WEIGHT).hexdigest()

    def _build(self, script_name):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for sub in ('ops', 'benchmarks', 'ds4/gguf'):
            (root / sub).mkdir(parents=True)
        shutil.copy(REPO / script_name, root / script_name)
        (root / script_name).chmod(0o755)
        shutil.copy(REPO / 'ops/verify_weight.py', root / 'ops/verify_weight.py')
        shutil.copy(REPO / 'ops/gate.sh', root / 'ops/gate.sh')
        (root / 'ops/backend.sh').write_text(
            'ds4_detect_backend() { DS4_GPU_FLAG=--test-backend; }\n')
        for binary in ('ds4-server', 'ds4-agent'):
            stub = root / 'ds4' / binary
            stub.write_text('#!/bin/sh\n'
                            'printf "%s\\n" "$@" > "$(dirname -- "$0")/../server-args.log"\n')
            stub.chmod(0o755)
        return root

    def _meta_and_weight(self, root, meta_rel, gguf_name, content=WEIGHT):
        (root / meta_rel).write_text(json.dumps({'lfs': {'sha256': self.WEIGHT_SHA}}))
        path = root / 'ds4/gguf' / gguf_name
        if content is not None:
            path.write_bytes(content)
        return path

    def _run(self, root, script_name, args=()):
        proc = subprocess.run(['/bin/sh', str(root / script_name), *args],
                              capture_output=True, text=True, cwd=str(root), timeout=60)
        log = root / 'server-args.log'
        return proc, (log.read_text() if log.exists() else None)

    def test_help_and_version_skip_the_gate_even_without_weights(self):
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            with self.subTest(script=script_name):
                root = self._build(script_name)
                (root / meta_rel).write_text(json.dumps({'lfs': {'sha256': self.WEIGHT_SHA}}))
                # The default weight file is deliberately absent.
                for flag in ('--help', '-h', '--version'):
                    proc, logged = self._run(root, script_name, [flag])
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertIn(flag, (logged or '').split())
                    self.assertNotIn('refusing', proc.stderr)

    def test_custom_model_override_skips_gate_with_note(self):
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            with self.subTest(script=script_name):
                root = self._build(script_name)
                self._meta_and_weight(root, meta_rel, gguf_name, content=None)
                for args, tail in ((['-m', 'other.gguf'], 'other.gguf'),
                                   (['--model', 'elsewhere.gguf'], 'elsewhere.gguf'),
                                   (['--model=third.gguf'], 'third.gguf')):
                    proc, logged = self._run(root, script_name, args)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertIn('unverified', proc.stderr)
                    self.assertIn(tail, logged or '')
                    self.assertNotIn('refusing', proc.stderr)

    def test_missing_or_corrupt_default_weight_blocks_start(self):
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            with self.subTest(script=script_name):
                root = self._build(script_name)
                self._meta_and_weight(root, meta_rel, gguf_name, content=None)
                proc, logged = self._run(root, script_name)
                self.assertEqual(proc.returncode, 1)
                self.assertIn('refusing to start', proc.stderr)
                self.assertIsNone(logged, 'ds4-server must not run when the gate refuses')
                # Corrupt but present: same refusal, file kept for inspection.
                corrupt = root / 'ds4/gguf' / gguf_name
                corrupt.write_bytes(b'corrupt-content')
                proc, logged = self._run(root, script_name)
                self.assertEqual(proc.returncode, 1)
                self.assertTrue(corrupt.exists(), '--no-delete keeps the corrupt file')

    def test_valid_default_weight_passes_the_gate(self):
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            with self.subTest(script=script_name):
                root = self._build(script_name)
                weight = self._meta_and_weight(root, meta_rel, gguf_name)
                proc, logged = self._run(root, script_name)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn(gguf_name, logged or '')
                self.assertTrue(vw.sidecar_is_valid(weight, self.WEIGHT_SHA))
                # An override that resolves to the default GGUF is still gated.
                proc, logged = self._run(root, script_name, ['-m', str(weight)])
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_servers_bind_localhost_port_18000(self):
        for script_name, meta_rel, gguf_name in self.SERVERS:
            with self.subTest(script=script_name):
                root = self._build(script_name)
                self._meta_and_weight(root, meta_rel, gguf_name)
                proc, logged = self._run(root, script_name)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                args = (logged or '').splitlines()
                self.assertEqual(args[args.index('--host') + 1], '127.0.0.1')
                self.assertEqual(args[args.index('--port') + 1], '18000')

    def test_override_pointing_at_default_still_gated(self):
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            with self.subTest(script=script_name):
                root = self._build(script_name)
                weight = self._meta_and_weight(root, meta_rel, gguf_name, content=b'corrupt')
                for override in (f'gguf/{gguf_name}', f'./gguf/{gguf_name}', str(weight)):
                    proc, logged = self._run(root, script_name, ['-m', override])
                    self.assertEqual(proc.returncode, 1, f'override {override}: {proc.stderr}')
                    self.assertIn('refusing to start', proc.stderr)
                    self.assertNotIn('unverified', proc.stderr)

    def _assert_refused(self, proc, logged):
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn('refusing to start', proc.stderr)
        self.assertNotIn('unverified', proc.stderr)
        self.assertIsNone(logged, 'ds4-server must not run when the gate refuses')

    def test_ds4_relative_override_from_repo_root_is_gated(self):
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            with self.subTest(script=script_name):
                root = self._build(script_name)
                self._meta_and_weight(root, meta_rel, gguf_name, content=b'corrupt')
                proc = subprocess.run(
                    [f'./{script_name}', '-m', f'gguf/{gguf_name}'],
                    capture_output=True, text=True, cwd=str(root), timeout=60)
                log = root / 'server-args.log'
                self._assert_refused(proc, log.read_text() if log.exists() else None)

    def test_symlink_alias_to_default_is_gated(self):
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            with self.subTest(script=script_name):
                root = self._build(script_name)
                weight = self._meta_and_weight(root, meta_rel, gguf_name, content=b'corrupt')
                (root / 'ds4/alias.gguf').symlink_to(weight)
                self._assert_refused(*self._run(root, script_name, ['-m', 'alias.gguf']))

    def test_missing_default_passed_explicitly_is_gated(self):
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            for gguf_dir_exists in (True, False):
                with self.subTest(script=script_name, gguf_dir_exists=gguf_dir_exists):
                    root = self._build(script_name)
                    weight = self._meta_and_weight(root, meta_rel, gguf_name, content=None)
                    if not gguf_dir_exists:
                        weight.parent.rmdir()
                    for override in (f'gguf/{gguf_name}', f'./gguf/{gguf_name}', str(weight)):
                        self._assert_refused(
                            *self._run(root, script_name, ['-m', override]))

    def test_real_custom_model_still_starts(self):
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            with self.subTest(script=script_name):
                root = self._build(script_name)
                self._meta_and_weight(root, meta_rel, gguf_name, content=b'corrupt')
                (root / 'ds4/gguf/custom.gguf').write_bytes(b'custom-model')
                proc, logged = self._run(root, script_name, ['-m', 'gguf/custom.gguf'])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn('unverified', proc.stderr)
                self.assertIn('gguf/custom.gguf', logged or '')


    def test_flag_shaped_option_values_do_not_subvert_the_gate(self):
        cases = (
            ['--api-key', '--help'], ['--host', '-h'], ['--alias', '--version'],
            ['--host', '-m'], ['--trace', '--model=other.gguf'],
            ['-p', '-m', 'other.gguf'], ['--ctx-size', '--help'],
            ['--listen', '-h', '--version'], ['--', '--help'],
            ['--', '-m', 'other.gguf'],
        )
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            root = self._build(script_name)
            self._meta_and_weight(root, meta_rel, gguf_name, content=b'corrupt')
            for args in cases:
                with self.subTest(script=script_name, args=args):
                    self._assert_refused(*self._run(root, script_name, args))

    def test_real_flags_after_option_values_still_apply(self):
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            root = self._build(script_name)
            self._meta_and_weight(root, meta_rel, gguf_name, content=b'corrupt')
            for args in (['--host', 'h', '--help'], ['-t', '4', '-m', 'other.gguf'],
                         ['-m', 'other.gguf', '--', 'x']):
                with self.subTest(script=script_name, args=args):
                    proc, _ = self._run(root, script_name, args)
                    self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_dangling_alias_of_missing_default_is_gated(self):
        for script_name, meta_rel, gguf_name in self.SCRIPTS:
            with self.subTest(script=script_name):
                root = self._build(script_name)
                weight = self._meta_and_weight(root, meta_rel, gguf_name, content=None)
                (root / 'ds4/alias.gguf').symlink_to(weight)
                (root / 'ds4/chain.gguf').symlink_to('alias.gguf')
                for override in ('alias.gguf', 'chain.gguf', str(root / 'ds4/alias.gguf')):
                    self._assert_refused(*self._run(root, script_name, ['-m', override]))


class MidHashMutationTests(unittest.TestCase):
    """No sidecar may vouch for bytes that were not the ones hashed."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / 'w.gguf'
        self.target.write_bytes(GOOD)

    @contextlib.contextmanager
    def _mutate_mid_hash(self):
        real_read = os.read
        mutated = []

        def read_then_append(fd, n):
            data = real_read(fd, n)
            if data and not mutated:
                mutated.append(True)
                with open(str(self.target), 'ab') as handle:
                    handle.write(b'x')
            return data

        with mock.patch.object(os, 'read', read_then_append), \
                contextlib.redirect_stderr(io.StringIO()):
            yield

    def test_existing_artifact_mutated_mid_hash_fails_without_sidecar(self):
        root = self.target.parent
        (root / 'ds4/gguf').mkdir(parents=True)
        self.target = self.target.rename(root / 'ds4/gguf/w.gguf')
        meta = root / 'model.json'
        meta.write_text(json.dumps({'repo': 'synthetic/test', 'revision': 'deadbeef',
                                    'file': 'w.gguf', 'size': len(GOOD)}))
        with mock.patch.object(dr, 'ROOT', root), \
                mock.patch.object(dr, 'download') as download, \
                self._mutate_mid_hash():
            self.assertEqual(dr.main([str(meta), '--sha256', GOOD_SHA]), 1)
        download.assert_not_called()
        self.assertTrue(self.target.exists())
        self.assertFalse(vw.sidecar_path(self.target).exists())

    def test_downloaded_artifact_mutated_mid_hash_is_removed(self):
        with self._mutate_mid_hash():
            self.assertFalse(dr.finalize(self.target, GOOD_SHA))
        self.assertFalse(self.target.exists())
        self.assertFalse(vw.sidecar_path(self.target).exists())

    def test_sidecar_records_the_hashed_stat(self):
        real_stable = vw.sha256_file_stable

        def hash_then_mutate(path):
            result = real_stable(path)
            self.target.write_bytes(GOOD + b'x')  # changes after the stability check
            return result

        for verify in (lambda: vw.check(self.target, GOOD_SHA),
                       lambda: dr.finalize(self.target, GOOD_SHA),
                       lambda: dr.check_existing(self.target, len(GOOD), GOOD_SHA)):
            self.target.write_bytes(GOOD)
            with contextlib.suppress(FileNotFoundError):
                vw.sidecar_path(self.target).unlink()
            with mock.patch.object(vw, 'sha256_file_stable', hash_then_mutate), \
                    contextlib.redirect_stdout(io.StringIO()):
                verify()
            record = json.loads(vw.sidecar_path(self.target).read_text())
            self.assertEqual(record['size'], len(GOOD))
            self.assertFalse(vw.sidecar_is_valid(self.target, GOOD_SHA))


class BootstrapGateTests(unittest.TestCase):
    """bootstrap.sh fails fast on an empty or missing published SHA-256."""

    def _build(self, meta):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'ops').mkdir()
        (root / 'benchmarks').mkdir()
        (root / 'ds4/.git').mkdir(parents=True)  # pretend ds4 is already cloned
        shutil.copy(REPO / 'bootstrap.sh', root / 'bootstrap.sh')
        (root / 'bootstrap.sh').chmod(0o755)
        shutil.copy(REPO / 'ops/backend.sh', root / 'ops/backend.sh')
        (root / 'benchmarks/m5-comparison.json').write_text(json.dumps({'ds4_commit': 'stubcommit'}))
        (root / 'benchmarks/qwen-model.json').write_text(json.dumps(meta))
        (root / 'benchmarks/dwarfstar-glm-tool-types.patch').write_text('')
        # Stub venv python so the pip/ensurepip steps become no-ops.
        venv_py = root / '.venv/bin/python'
        venv_py.parent.mkdir(parents=True)
        venv_py.write_text('#!/bin/sh\nexit 0\n')
        venv_py.chmod(0o755)
        # git/make stubs so clone/patch/build stay offline and instant.
        shim = root / 'shim'
        shim.mkdir()
        (shim / 'git').write_text(
            '#!/bin/sh\ncase "$*" in\n'
            '  *"rev-parse HEAD"*) echo stubcommit ;;\n'
            '  *"status --porcelain"*) exit 0 ;;\n'
            '  *"apply --reverse --check"*) exit 1 ;;\n'
            '  *) exit 0 ;;\nesac\n')
        (shim / 'make').write_text('#!/bin/sh\nexit 0\n')
        for name in ('git', 'make'):
            (shim / name).chmod(0o755)
        return root

    def _run(self, root, flag='--with-qwen'):
        env = dict(os.environ,
                   PATH=f'{root / "shim"}:{os.environ["PATH"]}',
                   MODEL_SERVING_BACKEND='cuda')
        return subprocess.run(['/bin/sh', str(root / 'bootstrap.sh'), flag],
                              capture_output=True, text=True, cwd=str(root),
                              env=env, timeout=120)

    def test_empty_published_sha_fails_fast_before_download(self):
        root = self._build({'file': 'W.gguf', 'lfs': {'sha256': ''}})
        proc = self._run(root)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('no lfs.sha256', proc.stderr)
        self.assertFalse((root / 'ds4/gguf/W.gguf').exists(),
                         'no download may be attempted without a published sha')

    def test_missing_lfs_block_fails_fast(self):
        root = self._build({'file': 'W.gguf'})
        proc = self._run(root)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse((root / 'ds4/gguf/W.gguf').exists())


class BootstrapUpfrontValidationTests(unittest.TestCase):
    """A bad digest stops bootstrap.sh before any setup side effect."""

    _build = BootstrapGateTests._build
    _run = BootstrapGateTests._run

    def test_invalid_digest_fails_before_clone_build_or_install(self):
        good = {'file': 'W.gguf', 'lfs': {'sha256': GOOD_SHA}}
        for flag, meta_name in (('--with-qwen', 'qwen-model.json'), ('--with-glm', 'model.json')):
            for sha in ('', 'abc123', 'z' * 64, GOOD_SHA + '0', None):
                with self.subTest(flag=flag, sha=sha):
                    root = self._build(good)
                    (root / 'ds4/.git').rmdir()
                    bad = {'file': 'W.gguf'} if sha is None else {'file': 'W.gguf', 'lfs': {'sha256': sha}}
                    (root / 'benchmarks' / meta_name).write_text(json.dumps(bad))
                    for name in ('git', 'make'):
                        (root / 'shim' / name).write_text(
                            f'#!/bin/sh\ntouch "{root}/side-effect"\n')
                    (root / '.venv/bin/python').write_text(
                        f'#!/bin/sh\ntouch "{root}/side-effect"\n')
                    proc = self._run(root, flag)
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertIn('no lfs.sha256', proc.stderr)
                    self.assertFalse((root / 'side-effect').exists())

    def test_raw_json_digest_value_is_validated_before_setup(self):
        good = {'file': 'W.gguf', 'lfs': {'sha256': GOOD_SHA}}
        for flag, meta_name in (('--with-qwen', 'qwen-model.json'), ('--with-glm', 'model.json')):
            for sha in (int('1' * 64), GOOD_SHA + '\n'):
                with self.subTest(flag=flag, sha=sha):
                    root = self._build(good)
                    (root / 'ds4/.git').rmdir()
                    (root / 'benchmarks' / meta_name).write_text(
                        json.dumps({'file': 'W.gguf', 'lfs': {'sha256': sha}}))
                    for name in ('git', 'make'):
                        (root / 'shim' / name).write_text(
                            f'#!/bin/sh\ntouch "{root}/side-effect"\n')
                    (root / '.venv/bin/python').write_text(
                        f'#!/bin/sh\ntouch "{root}/side-effect"\n')
                    proc = self._run(root, flag)
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertIn('no lfs.sha256', proc.stderr)
                    self.assertFalse((root / 'side-effect').exists())


def _pid_gone(pid):
    """True when the pid no longer exists (zombies count as terminated)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    stat = Path('/proc') / str(pid) / 'stat'
    if stat.exists():
        return stat.read_text().split(') ', 1)[1].split()[0] == 'Z'
    return False


class QwenServiceTests(unittest.TestCase):
    """ops/qwen-service.py: startup-phase status, double-start block, group stop."""

    def _load_module(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'ops').mkdir()
        shutil.copy(REPO / 'ops/qwen-service.py', root / 'ops' / 'qwen-service.py')
        spec = importlib.util.spec_from_file_location(
            'qwen_service_mod', root / 'ops' / 'qwen-service.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod, root

    def _write_state(self, root, pid):
        state = root / '.cache/qwen-service.json'
        state.parent.mkdir(exist_ok=True)
        state.write_text(json.dumps({'pid': pid}) + '\n')
        return state

    def _service(self, root, *action):
        return subprocess.run([sys.executable, str(root / 'ops/qwen-service.py'), *action],
                              capture_output=True, text=True, cwd=str(root), timeout=30)

    def _ps_returns(self, mod, command, lstart='Mon Jan  1 00:00:00 2001', returncode=0):
        def fake(argv, **kwargs):
            out = lstart if argv[-1] == 'lstart=' else command
            return subprocess.CompletedProcess(argv, returncode, stdout=out + '\n')
        return mock.patch.object(mod.subprocess, 'run', side_effect=fake)

    def test_running_recognizes_only_this_checkouts_processes(self):
        mod, root = self._load_module()
        r = mod.ROOT
        kv = f'--kv-disk-dir {r}/.cache/kv-qwen38'
        cases = {
            f'/bin/sh {r}/serve-qwen.sh': True,
            f'python3 {r}/ops/verify_weight.py {r}/ds4/gguf/W.gguf --no-delete': True,
            f'./ds4-server -m gguf/Q.gguf --port 18000 {kv}': True,
            'sleep 60': False,
            '/bin/sh /elsewhere/serve-qwen.sh': False,
            f'/bin/sh {r}/serve-glm.sh': False,
            f'tail -f {r}/serve-qwen.sh': False,
            'python3 /elsewhere/ops/verify_weight.py /elsewhere/ds4/gguf/W.gguf': False,
            f'./ds4-server -m gguf/Q.gguf --port 18001 {kv}': False,
            f'./ds4-server -m gguf/Q.gguf --port 180001 {kv}': False,
            './ds4-server -m gguf/Q.gguf --port 18000': False,
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                state = self._write_state(root, 4242)
                with self._ps_returns(mod, command):
                    self.assertEqual(mod.running() is not None, expected)
                self.assertEqual(state.exists(), expected, 'stale state must be removed')
        self._write_state(root, 4242)
        with self._ps_returns(mod, '', returncode=1):
            self.assertIsNone(mod.running(), 'a dead recorded pid is not running')

    def test_plain_pid_state_file_still_works(self):
        mod, root = self._load_module()
        self._write_state(root, 4242).write_text('4242\n')
        with self._ps_returns(mod, f'/bin/sh {mod.ROOT}/serve-qwen.sh'):
            self.assertEqual(mod.running(), {'pid': 4242})

    def test_legacy_plain_pid_state_is_never_signaled_by_stop(self):
        mod, root = self._load_module()
        state = self._write_state(root, 4242)
        state.write_text('4242\n')
        with self._ps_returns(mod, f'/bin/sh {mod.ROOT}/serve-qwen.sh'), \
                mock.patch.object(mod.os, 'killpg') as killpg, \
                mock.patch.object(mod.os, 'kill') as kill:
            with self.assertRaises(SystemExit) as caught:
                mod.main(['stop'])
        self.assertIsInstance(caught.exception.code, str)  # message, exit status 1
        self.assertIn('manually', caught.exception.code)
        self.assertIn(str(mod.STATE), caught.exception.code)
        killpg.assert_not_called()
        kill.assert_not_called()
        self.assertEqual(state.read_text(), '4242\n')

    def test_reused_pid_is_never_signaled(self):
        mod, root = self._load_module()
        command = f'/bin/sh {mod.ROOT}/serve-qwen.sh'
        state = self._write_state(root, 4242)
        state.write_text(json.dumps({'pid': 4242, 'start_time': 'original'}))
        with self._ps_returns(mod, command), \
                mock.patch.object(mod, 'start_time', return_value='different'):
            self.assertIsNone(mod.running())
        self.assertFalse(state.exists())
        # The pid is reused between running() and stop().
        state.write_text(json.dumps({'pid': 4242, 'start_time': 'original'}))
        with self._ps_returns(mod, command), \
                mock.patch.object(mod, 'start_time', side_effect=['original', 'different']), \
                mock.patch.object(mod.os, 'killpg') as killpg, \
                mock.patch.object(mod.os, 'kill') as kill, \
                contextlib.redirect_stdout(io.StringIO()):
            mod.stop(mod.running())
        killpg.assert_not_called()
        kill.assert_not_called()
        self.assertFalse(state.exists())

    def test_stop_signals_group_then_falls_back_to_pid(self):
        mod, root = self._load_module()
        with mock.patch.object(mod, 'is_service', return_value=True), \
                contextlib.redirect_stdout(io.StringIO()):
            with mock.patch.object(mod.os, 'killpg') as killpg, \
                    mock.patch.object(mod.os, 'kill') as kill:
                mod.stop({'pid': 4242, 'start_time': 'recorded'})
                killpg.assert_called_once_with(4242, signal.SIGTERM)
                kill.assert_not_called()
            with mock.patch.object(mod.os, 'killpg', side_effect=OSError), \
                    mock.patch.object(mod.os, 'kill') as kill:
                mod.stop({'pid': '4242', 'start_time': 'recorded'})
                kill.assert_called_once_with(4242, signal.SIGTERM)

    def test_double_start_blocked_and_stop_kills_whole_group(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'ops').mkdir()
        shutil.copy(REPO / 'ops/qwen-service.py', root / 'ops' / 'qwen-service.py')
        stub = root / 'serve-qwen.sh'
        stub.write_text(
            '#!/bin/sh\n'
            'CACHE="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/.cache"\n'
            'sleep 30 &\n'
            'echo $! > "$CACHE/child.pid"\n'
            'wait\n')
        stub.chmod(0o755)
        started = self._service(root, 'start')
        if 'Port 18000' in started.stdout + started.stderr:
            self.skipTest('port 18000 is busy on this machine')
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn('Started Qwen PID', started.stdout)
        record = json.loads((root / '.cache/qwen-service.json').read_text())
        pid = record['pid']
        self.assertEqual(record['pgid'], pid)
        self.assertTrue(record['start_time'])
        child_pid_file = root / '.cache/child.pid'
        deadline = time.time() + 5
        while not child_pid_file.exists():
            self.assertLess(time.time(), deadline, 'stub never started its child')
            time.sleep(0.05)
        child_pid = int(child_pid_file.read_text().strip())

        status = self._service(root, 'status')
        self.assertTrue(json.loads(status.stdout)['running'],
                        'startup-phase serve-qwen.sh must count as running')

        again = self._service(root, 'start')
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('Already running', again.stdout)

        stopped = self._service(root, 'stop')
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertIn('Stopping', stopped.stdout)
        deadline = time.time() + 5
        while time.time() < deadline and not _pid_gone(pid):
            time.sleep(0.05)
        self.assertTrue(_pid_gone(pid), 'the service process group was not terminated by stop')
        self.assertTrue(_pid_gone(child_pid),
                        'the startup-phase child should die with the process group')

        status = self._service(root, 'status')
        self.assertFalse(json.loads(status.stdout)['running'])

if __name__ == '__main__':
    unittest.main()