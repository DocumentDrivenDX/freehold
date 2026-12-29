import hashlib
import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def load(relative):
    return json.loads((REPO / relative).read_text())


def exec_line(relative):
    lines = (REPO / relative).read_text().splitlines()
    start = next(index for index, line in enumerate(lines) if line.startswith('exec ./ds4-'))
    joined = []
    for line in lines[start:]:
        joined.append(line.rstrip('\\').strip())
        if not line.endswith('\\'):
            break
    return ' '.join(joined)


def script_gguf(relative):
    text = (REPO / relative).read_text()
    assigned = re.search(r'^GGUF=gguf/(\S+\.gguf)$', text, re.MULTILINE)
    if assigned and '-m "$GGUF"' in exec_line(relative):
        return assigned.group(1)
    match = re.search(r' -m gguf/(\S+\.gguf) ', exec_line(relative))
    return match.group(1) if match else None


def script_ctx(relative):
    match = re.search(r' --ctx (\d+) ', exec_line(relative))
    return int(match.group(1)) if match else None


class PinAgreementTests(unittest.TestCase):
    def test_m5_comparison_model_matches_qwen_model(self):
        self.assertEqual(load('benchmarks/m5-comparison.json')['model'],
                         load('benchmarks/qwen-model.json'))

    def test_verified_qwen_record_matches_qwen_model(self):
        pinned = load('benchmarks/qwen-model.json')
        verified = load('benchmarks/repo-eval/verified-qwen.json')
        for key, value in pinned.items():
            self.assertEqual(verified[key], value, key)
        self.assertEqual(verified['verified_sha256'], pinned['lfs']['sha256'])

    def test_verified_glm_record_matches_glm_model(self):
        pinned = load('benchmarks/model.json')
        verified = load('benchmarks/results/verified-model.json')
        for key, value in pinned.items():
            self.assertEqual(verified[key], value, key)

    def test_context_script_hashes_match_files(self):
        scripts = load('benchmarks/m5-comparison.json')['context_scripts']
        self.assertTrue(scripts)
        for relative, digest in scripts.items():
            with self.subTest(script=relative):
                actual = hashlib.sha256((REPO / relative).read_bytes()).hexdigest()
                self.assertEqual(actual, digest)

    def test_launchers_name_the_pinned_files(self):
        qwen = load('benchmarks/qwen-model.json')['file']
        glm = load('benchmarks/model.json')['file']
        for script, expected in (('serve-qwen.sh', qwen), ('agent-qwen.sh', qwen),
                                 ('serve-glm.sh', glm)):
            with self.subTest(script=script):
                self.assertEqual(script_gguf(script), expected)

    def test_launchers_use_the_interactive_default_context(self):
        expected = load('benchmarks/m5-comparison.json')['interactive_default_context']
        for script in ('serve-qwen.sh', 'agent-qwen.sh'):
            with self.subTest(script=script):
                self.assertEqual(script_ctx(script), expected)

    def test_repository_context_matches_the_evaluator_config(self):
        self.assertEqual(load('benchmarks/m5-comparison.json')['repository_context'],
                         load('benchmarks/repo-eval/config.json')['context'])

    def test_pinned_sizes_agree(self):
        for relative in ('benchmarks/qwen-model.json', 'benchmarks/model.json'):
            with self.subTest(pin=relative):
                pin = load(relative)
                self.assertEqual(pin['size'], pin['lfs']['size'])
                self.assertRegex(pin['lfs']['sha256'], r'^[0-9a-f]{64}$')
                self.assertRegex(pin['revision'], r'^[0-9a-f]{40}$')

    def test_ds4_commit_is_a_full_sha(self):
        self.assertRegex(load('benchmarks/m5-comparison.json')['ds4_commit'],
                         r'^[0-9a-f]{40}$')


class OmlxPinTests(unittest.TestCase):
    def test_pin_is_complete_and_consistent(self):
        pin = load('benchmarks/omlx-model.json')
        model = pin['model']
        self.assertRegex(model['revision'], r'^[0-9a-f]{40}$')
        self.assertEqual(model['size'], sum(f['size'] for f in model['files'].values()))
        for name, meta in model['files'].items():
            with self.subTest(file=name):
                self.assertRegex(meta['sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(pin['model_settings']['max_context_window'], pin['agent']['context_window'])
        self.assertTrue(pin['model_settings']['mtp_enabled'])

    def test_launchers_read_the_pin(self):
        for script in ('serve-omlx.sh', 'agent-omlx.sh', 'ops/omlx-setup.sh'):
            with self.subTest(script=script):
                self.assertIn('omlx-model.json', (REPO / script).read_text())


class QenginePinTests(unittest.TestCase):
    def test_pin_is_complete_and_consistent(self):
        pin = load('benchmarks/qengine-qwen4.json')
        self.assertEqual(pin['engine']['version'], '2.7.1')
        self.assertIn('sha256:7023e1f96b50160f98aefdea8eb10ea19d5c52afef5d1b2f2652ca25cf37c16b',
                      pin['engine']['image'])
        self.assertEqual(pin['server']['host'], '127.0.0.1')
        self.assertEqual(pin['server']['port'], 8232)
        self.assertEqual(pin['gateway']['host'], '127.0.0.1')
        self.assertEqual(pin['gateway']['port'], 4000)
        self.assertEqual(pin['server']['max_context'], 262144)
        for section in ('model', 'drafter'):
            spec = pin[section]
            with self.subTest(section=section):
                self.assertRegex(spec['revision'], r'^[0-9a-f]{40}$')
                self.assertEqual(spec['size'], sum(item['size'] for item in spec['files'].values()))
                for name, meta in spec['files'].items():
                    self.assertRegex(meta['sha256'], r'^[0-9a-f]{64}$', name)
        self.assertEqual(pin['club_3090']['commit'],
                         '597045d768d12486cd30bf63d94b0c8ca07dde1e')

    def test_launcher_reads_the_pin_and_publishes_localhost(self):
        serve = (REPO / 'qwen4-3090ti' / 'serve.sh').read_text()
        lib = (REPO / 'qwen4-3090ti' / 'lib.sh').read_text()
        engine = (REPO / 'qwen4-3090ti' / 'engine.override.yml').read_text()
        gateway = (REPO / 'qwen4-3090ti' / 'gateway.override.yml').read_text()
        self.assertIn('qengine-qwen4.json', (REPO / 'qwen4-3090ti' / 'profile.py').read_text())
        self.assertIn('qengine-qwen4.json', (REPO / 'qwen4-3090ti' / 'fetch_weights.py').read_text())
        self.assertIn('fetch_weights.py', lib)
        self.assertIn('profile.py', serve)
        self.assertIn('127.0.0.1:8232:8080', engine)
        self.assertIn('127.0.0.1:4000:4000', gateway)
        self.assertNotIn('458752', serve)
        self.assertEqual(load('benchmarks/qengine-qwen4.json')['club_3090']['commit'],
                         '597045d768d12486cd30bf63d94b0c8ca07dde1e')


class NoPersonalDetailsTests(unittest.TestCase):
    SKIP_PREFIXES = ('benchmarks/research/',)
    HOST = 'vidar' + '.local'
    TAILNET = 'zubron' + '-orfe'
    BAD = re.compile(r'/Users/[A-Za-z0-9._-]+|hf_[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}'
                     r'|AKIA[0-9A-Z]{16}|BEGIN [A-Z ]*PRIVATE KEY|@synaptiq\.ai'
                     r'|\b' + re.escape(HOST) + r'\b|' + re.escape(TAILNET))

    def test_tracked_files_hold_no_home_paths_hosts_or_tokens(self):
        import subprocess
        tracked = subprocess.run(['git', 'ls-files'], cwd=REPO, capture_output=True,
                                 text=True).stdout.splitlines()
        for relative in tracked:
            if relative == 'ops/redact-paths.py' or relative.startswith(self.SKIP_PREFIXES):
                continue
            try:
                text = (REPO / relative).read_text()
            except (UnicodeDecodeError, OSError):
                continue
            with self.subTest(file=relative):
                self.assertIsNone(self.BAD.search(text))


if __name__ == '__main__':
    unittest.main()
