import json
import os
import plistlib
import sys
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def stub(directory, name, body):
    path = Path(directory) / name
    path.write_text('#!/bin/sh\n' + body)
    path.chmod(0o755)
    return path


class Sandbox:
    def __init__(self, case):
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.log = self.root / 'calls.log'

    def link(self, *names):
        for name in names:
            os.symlink(shutil.which(name, path='/usr/bin:/bin'), self.bin / name)

    def run(self, argv, env=None, cwd=None):
        environment = {'PATH': str(self.bin), 'HOME': str(self.root), 'LOG': str(self.log)}
        environment.update(env or {})
        return subprocess.run(argv, env=environment, cwd=str(cwd or self.root),
                              capture_output=True, text=True, timeout=30)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []


class BackendDetectionTests(unittest.TestCase):
    def detect(self, system, tools=(), env=None):
        box = Sandbox(self)
        stub(box.bin, 'uname', f'echo {system}\n')
        stub(box.bin, 'nproc', 'echo 7\n')
        stub(box.bin, 'sysctl', 'echo 9\n')
        for name, body in tools:
            stub(box.bin, name, body)
        script = ('. "$1"; ds4_detect_backend || exit $?; '
                  'printf "%s %s %s" "$DS4_BACKEND" "$DS4_GPU_FLAG" "$DS4_JOBS"')
        return box.run(['/bin/sh', '-c', script, 'sh', str(REPO / 'ops/backend.sh')], env)

    def test_macos_selects_metal(self):
        proc = self.detect('Darwin')
        self.assertEqual((proc.returncode, proc.stdout), (0, 'metal --metal 9'), proc.stderr)

    def test_macos_never_probes_for_cuda_or_rocm(self):
        probes = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, probes)
        tools = [(name, f': > "{probes}/{name}"; exit 0\n')
                 for name in ('nvidia-smi', 'rocminfo', 'hipcc', 'nvcc')]
        proc = self.detect('Darwin', tools)
        self.assertEqual((proc.returncode, proc.stdout), (0, 'metal --metal 9'), proc.stderr)
        self.assertEqual(sorted(path.name for path in probes.iterdir()), [])

    def test_linux_with_visible_nvidia_gpu_selects_cuda(self):
        proc = self.detect('Linux', [('nvidia-smi', 'exit 0\n'), ('rocminfo', 'exit 0\n')])
        self.assertEqual((proc.returncode, proc.stdout), (0, 'cuda --cuda 7'), proc.stderr)

    def test_linux_with_rocm_and_no_visible_nvidia_gpu_selects_rocm(self):
        for tools in ([('rocminfo', 'exit 0\n')], [('hipcc', 'exit 0\n')],
                      [('nvidia-smi', 'exit 1\n'), ('rocminfo', 'exit 0\n')]):
            with self.subTest(tools=[name for name, _ in tools]):
                proc = self.detect('Linux', tools)
                self.assertEqual((proc.returncode, proc.stdout), (0, 'rocm --rocm 7'), proc.stderr)

    def test_nvcc_without_visible_gpu_is_refused(self):
        proc = self.detect('Linux', [('nvcc', 'exit 0\n'), ('nvidia-smi', 'exit 1\n')])
        self.assertEqual(proc.returncode, 1)
        self.assertIn('MODEL_SERVING_BACKEND=cuda', proc.stderr)

    def test_no_toolchain_is_refused(self):
        proc = self.detect('Linux')
        self.assertEqual(proc.returncode, 1)
        self.assertIn('no Metal, CUDA, or ROCm toolchain', proc.stderr)

    def test_override_selects_backend(self):
        proc = self.detect('Linux', env={'MODEL_SERVING_BACKEND': 'cuda'})
        self.assertEqual((proc.returncode, proc.stdout), (0, 'cuda --cuda 7'), proc.stderr)
        proc = self.detect('Linux', [('nvidia-smi', 'exit 0\n')],
                           env={'MODEL_SERVING_BACKEND': 'rocm'})
        self.assertEqual((proc.returncode, proc.stdout), (0, 'rocm --rocm 7'), proc.stderr)

    def test_override_rejects_impossible_or_unknown_backends(self):
        for system, backend in (('Linux', 'metal'), ('Darwin', 'cuda'),
                                ('Darwin', 'rocm'), ('Linux', 'vulkan')):
            with self.subTest(system=system, backend=backend):
                proc = self.detect(system, env={'MODEL_SERVING_BACKEND': backend})
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout, '')


class BackendMakeTests(unittest.TestCase):
    def make(self, backend, env=None):
        box = Sandbox(self)
        stub(box.bin, 'make', 'printf "%s\\n" "$*" >> "$LOG"\n')
        script = '. "$1"; DS4_BACKEND=$2; DS4_JOBS=3; ds4_make'
        proc = box.run(['/bin/sh', '-c', script, 'sh', str(REPO / 'ops/backend.sh'), backend], env)
        return proc, box.calls()

    def test_targets_follow_backend_and_overrides(self):
        cases = (
            ('metal', {}, '-C ds4 -j 3'),
            ('cuda', {}, '-C ds4 -j 3 cuda-generic'),
            ('cuda', {'CUDA_ARCH': 'sm_90'}, '-C ds4 -j 3 cuda CUDA_ARCH=sm_90'),
            ('cuda', {'MODEL_SERVING_CUDA_TARGET': 'spark', 'CUDA_ARCH': 'sm_90'},
             '-C ds4 -j 3 cuda-spark'),
            ('rocm', {}, '-C ds4 -j 3 rocm'),
            ('rocm', {'ROCM_ARCH': 'gfx942'}, '-C ds4 -j 3 rocm ROCM_ARCH=gfx942'),
        )
        for backend, env, expected in cases:
            with self.subTest(backend=backend, env=env):
                proc, calls = self.make(backend, env)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(calls, [expected])

    def test_make_without_detection_is_refused(self):
        proc, calls = self.make('')
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(calls, [])


class MacWireLimitTests(unittest.TestCase):
    def run_script(self, args, system='Darwin'):
        box = Sandbox(self)
        stub(box.bin, 'uname', f'echo {system}\n')
        stub(box.bin, 'sysctl', 'if [ "$1" = -n ]; then echo 0; else echo "set $1" >> "$LOG"; fi\n')
        stub(box.bin, 'sudo', 'exec "$@"\n')
        proc = box.run(['/bin/sh', str(REPO / 'ops/mac-wire-limit.sh'), *args])
        return proc, box.calls()

    def test_show_only_changes_nothing(self):
        proc, calls = self.run_script([])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('iogpu.wired_limit_mb=0', proc.stdout)
        self.assertEqual(calls, [])

    def test_apply_defaults_to_96_gib(self):
        proc, calls = self.run_script(['--apply'])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(calls, ['set iogpu.wired_limit_mb=98304'])

    def test_apply_accepts_explicit_mebibytes(self):
        for value in ('65536', '0'):
            with self.subTest(value=value):
                proc, calls = self.run_script(['--apply', value])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(calls, [f'set iogpu.wired_limit_mb={value}'])

    def test_apply_rejects_non_numeric_limits(self):
        for value in ('64G', '-1', '1.5'):
            with self.subTest(value=value):
                proc, calls = self.run_script(['--apply', value])
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(calls, [])

    def test_unknown_argument_prints_usage(self):
        proc, calls = self.run_script(['--bogus'])
        self.assertEqual(proc.returncode, 2)
        self.assertIn('Usage:', proc.stderr)
        self.assertEqual(calls, [])

    def test_help_prints_usage_on_any_host_without_reading_the_limit(self):
        for system in ('Darwin', 'Linux'):
            with self.subTest(system=system):
                box = Sandbox(self)
                box.link('cat')
                stub(box.bin, 'uname', f'echo {system}\n')
                stub(box.bin, 'sysctl', 'echo "read $*" >> "$LOG"\n')
                proc = box.run(['/bin/sh', str(REPO / 'ops/mac-wire-limit.sh'), '--help'])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn('Usage: ops/mac-wire-limit.sh', proc.stdout)
                self.assertEqual(box.calls(), [])

    def test_non_macos_is_refused(self):
        proc, calls = self.run_script(['--apply'], system='Linux')
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(calls, [])


class LocalCodeTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        self.box.link('dirname', 'cat')
        self.checkout = self.box.root / 'checkout'
        self.checkout.mkdir()
        shutil.copy(REPO / 'local-code', self.checkout / 'local-code')
        stub(self.checkout, 'agent-qwen.sh',
             'pwd >> "$LOG"; for arg in "$@"; do printf "arg:%s\\n" "$arg" >> "$LOG"; done\n')
        self.repo = self.box.root / 'target repo'
        self.repo.mkdir()

    def run_launcher(self, args, cwd=None):
        proc = self.box.run(['/bin/sh', str(self.checkout / 'local-code'), *args], cwd=cwd)
        return proc, self.box.calls()

    def test_help_alone_prints_usage_without_launching(self):
        proc, calls = self.run_launcher(['--help'])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('Usage: local-code', proc.stdout)
        self.assertEqual(calls, [])

    def test_directory_argument_becomes_the_working_directory(self):
        proc, calls = self.run_launcher([str(self.repo), '-p', 'hi there'])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([str(Path(calls[0]).resolve()), *calls[1:]],
                         [str(self.repo.resolve()), 'arg:-p', 'arg:hi there'])

    def test_options_without_directory_run_in_the_current_directory(self):
        proc, calls = self.run_launcher(['--help', 'extra'], cwd=self.repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([str(Path(calls[0]).resolve()), *calls[1:]],
                         [str(self.repo.resolve()), 'arg:--help', 'arg:extra'])

    def test_directory_then_help_forwards_help(self):
        proc, calls = self.run_launcher([str(self.repo), '--help'])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([str(Path(calls[0]).resolve()), *calls[1:]],
                         [str(self.repo.resolve()), 'arg:--help'])

    def test_missing_directory_exits_2_without_launching(self):
        proc, calls = self.run_launcher([str(self.box.root / 'absent')])
        self.assertEqual(proc.returncode, 2)
        self.assertIn('directory does not exist', proc.stderr)
        self.assertEqual(calls, [])


class Qwen4HelpTests(unittest.TestCase):
    TOOLS = ('docker', 'nvidia-smi', 'curl', 'git', 'python3', 'pi', 'timeout', 'stdbuf')

    def setUp(self):
        self.box = Sandbox(self)
        self.box.link('dirname', 'cat')
        for tool in self.TOOLS:
            stub(self.box.bin, tool, 'echo "' + tool + ' $*" >> "$LOG"\n')

    def run_script(self, name, args):
        env = {'FREEHOLD_QWEN4_HOME': str(self.box.root / 'home')}
        return self.box.run(['/bin/bash', str(REPO / 'qwen4-3090ti' / name), *args], env=env)

    def test_help_prints_usage_and_runs_no_tools(self):
        for name in ('serve.sh', 'pi-local.sh', 'agent-bench.sh'):
            for flag in ('--help', '-h'):
                with self.subTest(script=name, flag=flag):
                    proc = self.run_script(name, [flag])
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertIn('Usage: qwen4-3090ti/' + name, proc.stdout)
                    self.assertEqual(self.box.calls(), [])
                    self.assertFalse((self.box.root / 'home').exists())

    def test_pi_local_help_alone_does_not_reach_pi(self):
        proc = self.run_script('pi-local.sh', ['--help'])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.box.calls(), [])

    def test_pi_local_help_with_other_arguments_is_passed_to_pi(self):
        for args in (['--help', '--other'], ['--other', '--help'], ['-h', 'x']):
            with self.subTest(args=args):
                proc = self.run_script('pi-local.sh', args)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertNotIn('Usage:', proc.stdout)
                self.assertEqual(self.box.calls()[-1],
                                 'pi --model club/qwen4-35b-a3b --thinking low ' + ' '.join(args))


class AgentQwenTests(unittest.TestCase):
    def test_agent_runs_from_ds4_with_backend_flag_and_caller_directory(self):
        box = Sandbox(self)
        box.link('dirname')
        checkout = box.root / 'checkout'
        (checkout / 'ops').mkdir(parents=True)
        (checkout / 'ds4').mkdir()
        shutil.copy(REPO / 'agent-qwen.sh', checkout / 'agent-qwen.sh')
        (checkout / 'ops/backend.sh').write_text('ds4_detect_backend() { DS4_GPU_FLAG=--stub; }\n')
        (checkout / 'ops/gate.sh').write_text('ds4_weight_gate() { echo "gate $*" >> "$LOG"; }\n')
        stub(checkout / 'ds4', 'ds4-agent',
             'pwd >> "$LOG"; for arg in "$@"; do printf "%s\\n" "$arg" >> "$LOG"; done\n')
        workdir = box.root / 'work'
        workdir.mkdir()
        proc = box.run(['/bin/sh', str(checkout / 'agent-qwen.sh'), '-p', 'go'], cwd=workdir)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        calls = box.calls()
        self.assertEqual(calls[0], 'gate local-code gguf/Qwen3.8-Flash-Next-Q4.gguf '
                                   'benchmarks/qwen-model.json -p go')
        self.assertEqual(str(Path(calls[1]).resolve()), str((checkout / 'ds4').resolve()))
        args = calls[2:]
        self.assertEqual(args[args.index('-m') + 1], 'gguf/Qwen3.8-Flash-Next-Q4.gguf')
        self.assertIn('--stub', args)
        self.assertEqual(args[args.index('--chdir') + 1], str(workdir.resolve()))
        self.assertEqual(args[-2:], ['-p', 'go'])


class OmlxDispatchTests(unittest.TestCase):
    def run_agent(self, backend, env=None):
        box = Sandbox(self)
        box.link('dirname')
        checkout = box.root / 'checkout'
        (checkout / 'ops').mkdir(parents=True)
        shutil.copy(REPO / 'agent-qwen.sh', checkout / 'agent-qwen.sh')
        (checkout / 'ops/backend.sh').write_text(
            f'ds4_detect_backend() {{ DS4_BACKEND={backend}; DS4_GPU_FLAG=--stub; }}\n')
        (checkout / 'ops/gate.sh').write_text('ds4_weight_gate() { echo "gate" >> "$LOG"; }\n')
        stub(checkout, 'agent-omlx.sh', 'echo "omlx $*" >> "$LOG"\n')
        (checkout / 'ds4').mkdir()
        stub(checkout / 'ds4', 'ds4-agent', 'echo "ds4-agent" >> "$LOG"\n')
        proc = box.run(['/bin/sh', str(checkout / 'agent-qwen.sh'), '-p', 'go'], env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return box.calls()

    def test_metal_defaults_to_omlx(self):
        self.assertEqual(self.run_agent('metal'), ['omlx -p go'])

    def test_metal_ds4_is_opt_in(self):
        self.assertEqual(self.run_agent('metal', {'FREEHOLD_ENGINE': 'ds4'}), ['gate', 'ds4-agent'])

    def test_cuda_and_rocm_keep_ds4(self):
        for backend in ('cuda', 'rocm'):
            with self.subTest(backend=backend):
                self.assertEqual(self.run_agent(backend), ['gate', 'ds4-agent'])


class OmlxServeTests(unittest.TestCase):
    def test_serve_omlx_binds_localhost_port_18080(self):
        box = Sandbox(self)
        box.link('dirname', 'python3', 'mkdir', 'ln', 'cat', 'head')
        checkout = box.root / 'checkout'
        (checkout / 'ops').mkdir(parents=True)
        (checkout / 'benchmarks').mkdir()
        shutil.copy(REPO / 'serve-omlx.sh', checkout / 'serve-omlx.sh')
        shutil.copy(REPO / 'benchmarks/omlx-model.json', checkout / 'benchmarks/omlx-model.json')
        shutil.copy(REPO / 'benchmarks/nemochonk-model.json', checkout / 'benchmarks/nemochonk-model.json')
        shutil.copy(REPO / 'ops/omlx-config.py', checkout / 'ops/omlx-config.py')
        models = box.root / 'models'
        for served in ('NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp', 'Qwen4-35B-A3B-oQ4e-mtp'):
            (models / served).mkdir(parents=True)
            (models / served / 'config.json').write_text('{}\n')
        stub(box.bin, 'uname', 'echo Darwin\n')
        stub(box.bin, 'curl', 'exit 1\n')
        stub(box.bin, 'omlx', 'printf "%s\\n" "$@" >> "$LOG"\n')
        stub(box.bin, 'tmutil', 'exit 0\n')
        proc = box.run(['/bin/sh', str(checkout / 'serve-omlx.sh')],
                       env={'FREEHOLD_OMLX_MODELS': str(models),
                            'FREEHOLD_OMLX_BASE': str(box.root / 'base')})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        args = box.calls()
        self.assertEqual(args[args.index('--host') + 1], '127.0.0.1')
        self.assertEqual(args[args.index('--port') + 1], '18080')
        self.assertEqual(args[args.index('--api-key') + 1], 'freehold-local')
        self.assertEqual(args[args.index('--memory-guard-gb') + 1], '96')
        served = sorted(p.name for p in (box.root / 'base/serve').iterdir())
        self.assertEqual(served, ['NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp', 'Qwen4-35B-A3B-oQ4e-mtp'])

    def test_serve_omlx_detach_leaves_the_launching_process_group(self):
        box = Sandbox(self)
        box.link('dirname', 'python3', 'mkdir', 'ln', 'cat', 'sleep', 'kill', 'head')
        checkout = box.root / 'checkout'
        (checkout / 'ops').mkdir(parents=True)
        (checkout / 'benchmarks').mkdir()
        shutil.copy(REPO / 'serve-omlx.sh', checkout / 'serve-omlx.sh')
        shutil.copy(REPO / 'benchmarks/omlx-model.json', checkout / 'benchmarks/omlx-model.json')
        shutil.copy(REPO / 'benchmarks/nemochonk-model.json', checkout / 'benchmarks/nemochonk-model.json')
        shutil.copy(REPO / 'ops/omlx-config.py', checkout / 'ops/omlx-config.py')
        models = box.root / 'models'
        for served in ('NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp', 'Qwen4-35B-A3B-oQ4e-mtp'):
            (models / served).mkdir(parents=True)
            (models / served / 'config.json').write_text('{}\n')
        base = box.root / 'base'
        stub(box.bin, 'uname', 'echo Darwin\n')
        stub(box.bin, 'curl', f'[ -s "{base}/server.log" ] && exit 0\nexit 1\n')
        stub(box.bin, 'omlx', 'printf "%s\\n" "$@"\nwhile :; do sleep 1; done\n')
        stub(box.bin, 'tmutil', 'exit 0\n')
        proc = box.run(['/bin/sh', str(checkout / 'serve-omlx.sh'), '--detach'],
                       env={'FREEHOLD_OMLX_MODELS': str(models),
                            'FREEHOLD_OMLX_BASE': str(base)})
        pidfile = base / 'omlx.pid'

        def stop():
            if not pidfile.exists():
                return
            try:
                os.kill(int(pidfile.read_text()), 15)
            except ProcessLookupError:
                pass

        self.addCleanup(stop)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        args = (base / 'server.log').read_text().splitlines()
        self.assertEqual(args[args.index('--host') + 1], '127.0.0.1')
        self.assertEqual(args[args.index('--port') + 1], '18080')
        pid = int(pidfile.read_text())
        self.assertNotEqual(os.getpgid(pid), os.getpgid(0))
        os.kill(pid, 0)


class OmlxServiceTests(unittest.TestCase):
    def test_plist_is_rendered_for_the_current_user_without_secrets(self):
        with tempfile.TemporaryDirectory() as home:
            proc = subprocess.run(
                ['/bin/sh', str(REPO / 'ops/omlx-service.sh'), 'render'],
                env={'HOME': home, 'PATH': '/usr/bin:/bin', 'FREEHOLD_OMLX_BIN': '/opt/homebrew/bin/omlx'},
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            plist = plistlib.loads(proc.stdout.encode())
            self.assertEqual(plist['Label'], 'dev.freehold.omlx')
            args = plist['ProgramArguments']
            self.assertEqual(args[args.index('--model-dir') + 1], home + '/.omlx/serve/oQ4e')
            self.assertEqual(args[args.index('--host') + 1], '127.0.0.1')
            self.assertEqual(args[args.index('--port') + 1], '18080')
            self.assertNotIn('--api-key', args)
            self.assertTrue(plist['RunAtLoad'] and plist['KeepAlive'])
            self.assertEqual(plist['ThrottleInterval'], 10)
        template = (REPO / 'ops/omlx-launchd.plist.template').read_text()
        self.assertNotIn('/Users/', template)

    def test_service_settings_are_idempotent_and_back_up(self):
        with tempfile.TemporaryDirectory() as base:
            base = Path(base)
            (base / 'settings.json').write_text(json.dumps(
                {'auth': {'api_key': 'keep-me'}, 'model': {'single_model_mode': True}}))
            command = [sys.executable, str(REPO / 'ops/omlx-config.py'), 'service-settings', str(base)]
            first = subprocess.run(command, capture_output=True, text=True)
            second = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual((first.stdout.strip(), second.stdout.strip()), ('changed', 'unchanged'))
            settings = json.loads((base / 'settings.json').read_text())
            self.assertEqual(settings['auth'], {'api_key': 'keep-me'})
            self.assertFalse(settings['model']['single_model_mode'])
            self.assertEqual(settings['memory']['memory_guard_custom_ceiling_gb'], 96.0)
            self.assertEqual(settings['idle_timeout']['idle_timeout_seconds'], 300)
            self.assertEqual(len(list(base.glob('settings.json.bak-*'))), 1)
            models = json.loads((base / 'model_settings.json').read_text())['models']
            self.assertEqual(sorted(models), ['NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp', 'Qwen4-35B-A3B-oQ4e-mtp'])
            for entry in models.values():
                self.assertEqual((entry['mtp_adaptive_max_depth'], entry['max_context_window'], entry['max_tokens']),
                                 (3, 262144, 32768))


if __name__ == '__main__':
    unittest.main()
