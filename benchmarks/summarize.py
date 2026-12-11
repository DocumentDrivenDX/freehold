#!/usr/bin/env python3
"""Summarize measured results; do not fill in missing runs."""
import csv
import json
from pathlib import Path
import re
import statistics

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'results'
rows = {}
for path in sorted(OUT.glob('sweep-*.csv')):
    for row in csv.DictReader(path.open()):
        rows.setdefault(int(row['ctx_tokens']), []).append(row)
summary = []
lines = ['# GLM-5.3-Flash Q2 on M2 Ultra', '',
         '192 GiB unified memory; 60 GPU cores; DwarfStar4 Metal, resident weights.', '',
         'Selection and freshness review: [model audit](MODEL_AUDIT.md). This report '
         'establishes throughput for one candidate; it does not establish the best coding agent.', '',
         '## Context sweep', '',
         'Raw public-domain text, warm weights, greedy 128-token decode per frontier. '
         'Prefill measures the new interval at each frontier, not a full cold prompt. '
         'These are throughput measurements, not coding accuracy scores.', '',
         '| Context | Runs | Median prefill t/s | Median generation t/s | Generation range t/s |',
         '| ---: | ---: | ---: | ---: | ---: |']
for context, samples in sorted(rows.items()):
    pp = [float(x['prefill_tps']) for x in samples]
    tg = [float(x['gen_tps']) for x in samples]
    item = {'context': context, 'runs': len(samples), 'median_prefill_tps': statistics.median(pp),
            'median_generation_tps': statistics.median(tg), 'generation_min': min(tg), 'generation_max': max(tg)}
    summary.append(item)
    lines.append(f'| {context:,} | {len(samples)} | {statistics.median(pp):.2f} | {statistics.median(tg):.2f} | {min(tg):.2f}–{max(tg):.2f} |')
environment = OUT / 'environment.json'
if environment.exists():
    env = json.loads(environment.read_text())
    lines += ['', 'Source commit: `' + env['commit'] + '`.', '',
              'The engine reported 93.64 GiB planned for resident weights plus the '
              '65,665-token allocation used in the sweeps. This is an allocation estimate, '
              'not a measured peak. macOS process RSS/footprint counters do not account for '
              'all mapped Metal model residency. Full `/usr/bin/time -l` records are retained '
              'in each run’s stderr log.']
memory = OUT / 'memory-during.txt'
if memory.exists():
    memory_lines = [line for line in memory.read_text().splitlines()
                    if line.startswith(('vm.swapusage:', 'System-wide memory free'))]
    lines += ['', 'System memory sample during the first 64K run:', '', '```text', '\n'.join(memory_lines), '```']
lines += ['', '## Coding prompt comparison', '',
          'Identical LRU-cache prompt; greedy, no thinking, 32K allocation, 1,024 output-token cap. '
          'Two repetitions with alternating mode order. Outputs may stop before the cap.', '',
          '| Mode | Run | Prefill t/s | Generation t/s | Process wall time s |',
          '| --- | ---: | ---: | ---: | ---: |']
for path in sorted(OUT.glob('coding-*.stderr')):
    match = re.findall(r'prefill: ([\d.]+) t/s, generation: ([\d.]+) t/s', path.read_text())
    if not match:
        continue
    mode, repeat = path.stem.split('-')[1:]
    data = json.loads(path.with_suffix('.json').read_text())
    pp, tg = match[-1]
    lines.append(f'| {mode} | {repeat} | {pp} | {tg} | {data["wall_seconds"]:.2f} |')
test_logs = list(OUT.glob('coding-*.tests.log'))
if test_logs:
    passed = sum('Ran 7 tests' in path.read_text() and '\nOK' in path.read_text() for path in test_logs)
    lines += ['', f'{passed} of {len(test_logs)} generated implementations passed their seven included '
              'unit tests. This is a small smoke check using model-generated tests, not an '
              'independent repository-level coding evaluation.']
lines += ['', '## Local server compatibility fix', '',
          'The initial API smoke check found that upstream GLM argument parsing returned '
          'integer-schema arguments as strings. A local patch restores JSON types only when '
          'the property explicitly declares a matching non-string type. Declared strings and '
          'undeclared arguments remain strings. The server parser/rendering/cache regression '
          'suite passes, including a new test for numbers, booleans, containers, null, and '
          'numeric-looking text. The inference engine is unchanged. Patch: '
          '`dwarfstar-glm-tool-types.patch`. Initial failure details are retained in '
          '`results/server-check-initial.stdout`.']
for mode, server_check in [('ordinary', OUT / 'server-check.json'), ('MTP', OUT / 'api-mtp/server-check.json')]:
    if not server_check.exists():
        continue
    api = json.loads(server_check.read_text())
    lines += ['', '## Serving API: ' + mode, '', f'Tool round trip passed: {api.get("passed", False)}.', '',
              'Repeated identical coding prompt, no thinking, 512 output-token cap. '
              'Client-observed decode excludes time before the first content chunk; transport and finalization remain included.', '',
              '| Request | TTFT s | Total s | Completion tokens | Observed decode t/s |',
              '| ---: | ---: | ---: | ---: | ---: |']
    for index, measurement in enumerate(api.get('streaming_benchmarks', []), 1):
        lines.append(f'| {index} | {measurement["ttft_seconds"]:.3f} | {measurement["total_seconds"]:.2f} | '
                     f'{measurement["usage"]["completion_tokens"]} | {measurement["observed_decode_tps"]:.2f} |')
    if api.get('error'):
        lines += ['', 'API check error: ' + api['error']]
    continuation = api.get('tool_result', {}).get('response', {}).get('usage', {})
    cached = continuation.get('prompt_tokens_details', {}).get('cached_tokens', 0)
    if cached:
        lines += ['', f'Tool-result continuation reused {cached} of '
                  f'{continuation["prompt_tokens"]} prompt tokens from the live prefix cache.']
lines += ['', 'Status: ' + ('completed' if (OUT / 'COMPLETE').exists() else 'in progress; results are partial'), '']
(ROOT / 'REPORT.md').write_text('\n'.join(lines))
(OUT / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
print('\n'.join(lines))
