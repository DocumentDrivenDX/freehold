import json
import os
import platform
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GIT_ENV = {
    'GIT_CONFIG_GLOBAL': os.devnull,
    'GIT_CONFIG_NOSYSTEM': '1',
    'GIT_AUTHOR_NAME': 'test',
    'GIT_AUTHOR_EMAIL': 'test@example.invalid',
    'GIT_COMMITTER_NAME': 'test',
    'GIT_COMMITTER_EMAIL': 'test@example.invalid',
}
INHERITED_GIT_VARIABLES = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE',
                           'GIT_OBJECT_DIRECTORY', 'GIT_COMMON_DIR')
PATCH = '''diff --git a/server.c b/server.c
--- a/server.c
+++ b/server.c
@@ -1 +1 @@
-int tool_types = 0;
+int tool_types = 1;
'''


class BootstrapRerunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        home = self.tmp / 'home'
        home.mkdir()
        self.env = {key: value for key, value in os.environ.items()
                    if key not in INHERITED_GIT_VARIABLES}
        self.env.update(GIT_ENV, HOME=str(home), GIT_ALLOW_PROTOCOL='file')
        self.upstream = self.tmp / 'upstream'
        self.upstream.mkdir()
        self.git(self.upstream, 'init', '-q', '-b', 'main')
        (self.upstream / 'server.c').write_text('int tool_types = 0;\n')
        self.git(self.upstream, 'add', 'server.c')
        self.git(self.upstream, 'commit', '-q', '-m', 'pinned')
        self.pinned = self.git(self.upstream, 'rev-parse', 'HEAD')
        (self.upstream / 'later.c').write_text('int later;\n')
        self.git(self.upstream, 'add', 'later.c')
        self.git(self.upstream, 'commit', '-q', '-m', 'later')
        self.later = self.git(self.upstream, 'rev-parse', 'HEAD')

        self.root = self.tmp / 'checkout'
        for sub in ('ops', 'benchmarks', '.venv/bin', 'shim'):
            (self.root / sub).mkdir(parents=True)
        shutil.copy(REPO / 'bootstrap.sh', self.root / 'bootstrap.sh')
        shutil.copy(REPO / 'ops/backend.sh', self.root / 'ops/backend.sh')
        (self.root / 'benchmarks/m5-comparison.json').write_text(
            json.dumps({'ds4_commit': self.pinned}))
        (self.root / 'benchmarks/dwarfstar-glm-tool-types.patch').write_text(PATCH)
        self.log = self.root / 'calls.log'
        for path, body in ((self.root / '.venv/bin/python', 'echo "python $*" >> "$LOG"\n'),
                           (self.root / 'shim/make', 'echo "make $*" >> "$LOG"\n')):
            path.write_text('#!/bin/sh\n' + body)
            path.chmod(0o755)
        self.git(self.tmp, 'clone', '-q', str(self.upstream), str(self.root / 'ds4'))
        self.ds4 = self.root / 'ds4'

    def git(self, cwd, *args):
        return subprocess.run(['git', *args], cwd=str(cwd), env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def bootstrap(self):
        if self.log.exists():
            self.log.unlink()
        backend = 'metal' if platform.system() == 'Darwin' else 'cuda'
        env = dict(self.env, PATH=f'{self.root / "shim"}:{self.env["PATH"]}',
                   MODEL_SERVING_BACKEND=backend, LOG=str(self.log))
        proc = subprocess.run(['/bin/sh', str(self.root / 'bootstrap.sh')], cwd=str(self.root),
                              env=env, capture_output=True, text=True, timeout=120)
        calls = self.log.read_text().splitlines() if self.log.exists() else []
        return proc, calls

    def ds4_state(self):
        return (self.git(self.ds4, 'rev-parse', 'HEAD'),
                (self.ds4 / 'server.c').read_text(),
                self.git(self.ds4, 'status', '--porcelain'))

    def test_first_run_checks_out_pin_patches_and_builds(self):
        proc, calls = self.bootstrap()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('Applied GLM tool-type patch', proc.stdout)
        head, source, _ = self.ds4_state()
        self.assertEqual(head, self.pinned)
        self.assertEqual(source, 'int tool_types = 1;\n')
        self.assertTrue(any(call.startswith('make -C ds4') for call in calls))
        self.assertIn('python -m pip install -r requirements.txt', calls)

    def test_rerun_leaves_a_patched_checkout_unchanged(self):
        self.assertEqual(self.bootstrap()[0].returncode, 0)
        before = self.ds4_state()
        proc, calls = self.bootstrap()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('GLM tool-type patch already applied', proc.stdout)
        self.assertEqual(self.ds4_state(), before)
        self.assertTrue(any(call.startswith('make -C ds4') for call in calls))

    def test_clean_checkout_at_another_commit_moves_to_the_pin(self):
        self.git(self.ds4, 'checkout', '-q', self.later)
        proc, _ = self.bootstrap()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        head, source, _ = self.ds4_state()
        self.assertEqual(head, self.pinned)
        self.assertEqual(source, 'int tool_types = 1;\n')

    def test_dirty_checkout_at_another_commit_is_left_untouched(self):
        self.git(self.ds4, 'checkout', '-q', self.later)
        (self.ds4 / 'later.c').write_text('int local_edit;\n')
        before = self.ds4_state()
        proc, calls = self.bootstrap()
        self.assertEqual(proc.returncode, 1)
        self.assertIn('with local changes', proc.stderr)
        self.assertEqual(self.ds4_state(), before)
        self.assertEqual((self.ds4 / 'later.c').read_text(), 'int local_edit;\n')
        self.assertEqual(calls, [])

    def test_patch_that_does_not_apply_stops_before_build(self):
        (self.ds4 / 'server.c').write_text('int tool_types = 2;\n')
        self.git(self.ds4, 'commit', '-q', '-am', 'diverged')
        (self.root / 'benchmarks/m5-comparison.json').write_text(
            json.dumps({'ds4_commit': self.git(self.ds4, 'rev-parse', 'HEAD')}))
        proc, calls = self.bootstrap()
        self.assertEqual(proc.returncode, 1)
        self.assertIn('does not apply', proc.stderr)
        self.assertEqual(calls, [])


    def test_missing_ds4_cannot_reach_the_network(self):
        shutil.rmtree(self.ds4)
        proc, calls = self.bootstrap()
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("transport 'https' not allowed", proc.stderr)
        self.assertFalse((self.ds4 / '.git').exists())
        self.assertEqual(calls, [])

    def test_inherited_git_hook_variables_do_not_leak_into_bootstrap(self):
        hook_env = {'GIT_DIR': str(self.upstream / '.git'),
                    'GIT_WORK_TREE': str(self.upstream),
                    'GIT_INDEX_FILE': str(self.upstream / '.git/index')}
        with mock.patch.dict(os.environ, hook_env):
            self.setUp()
            proc, _ = self.bootstrap()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.ds4_state()[0], self.pinned)
        self.assertEqual(self.git(self.upstream, 'rev-parse', 'HEAD'), self.later)

if __name__ == '__main__':
    unittest.main()
