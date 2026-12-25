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


if __name__ == '__main__':
    unittest.main()
