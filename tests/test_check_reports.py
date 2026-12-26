import contextlib
import importlib.util
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('check_reports', REPO / 'benchmarks/check_reports.py')
check_reports = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_reports)


class CheckReportsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in check_reports.tracked_benchmarks(REPO):
            if (REPO / name).is_file():
                (self.root / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO / name, self.root / name)
        subprocess.run(['git', 'init', '-q'], cwd=str(self.root), check=True)
        subprocess.run(['git', 'add', '-A'], cwd=str(self.root), check=True)

    def test_committed_reports_match_their_generators(self):
        self.assertEqual(check_reports.check(self.root), [])

    def test_hand_edited_report_is_reported(self):
        for name in check_reports.OUTPUTS:
            with self.subTest(output=name):
                original = (self.root / name).read_text()
                (self.root / name).write_text(original + 'hand edit\n')
                try:
                    with contextlib.redirect_stdout(io.StringIO()) as diff:
                        drift = check_reports.check(self.root)
                finally:
                    (self.root / name).write_text(original)
                self.assertEqual(drift, [name])
                self.assertIn('-hand edit', diff.getvalue())

    def test_generator_that_stops_writing_an_output_is_reported(self):
        generator = self.root / 'benchmarks/summarize.py'
        source = generator.read_text()
        write = "(ROOT / 'REPORT.md').write_text('\\n'.join(lines))"
        self.assertIn(write, source)
        generator.write_text(source.replace(write, 'pass'))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            drift = check_reports.check(self.root)
        self.assertEqual(drift, ['benchmarks/REPORT.md'])
        self.assertIn('not written by its generator', output.getvalue())

if __name__ == '__main__':
    unittest.main()
