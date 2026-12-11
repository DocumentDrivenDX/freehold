#!/usr/bin/env python3
"""Summarize measured results without treating an incomplete batch as a score."""
from datetime import datetime
import json,re
from pathlib import Path
import xml.etree.ElementTree as ET
ROOT=Path(__file__).resolve().parent
TASKS=json.loads((ROOT/'tasks.json').read_text())
rows=[]
for model in ['glm','qwen']:
 for task in TASKS:
  p=ROOT/'results'/model/task['instance_id'];record=p/'result.json'
  if not record.exists():continue
  r=json.loads(record.read_text());starts={};tokens=seconds=0
  for line in (p/'trace.log').open(errors='replace'):
   m=re.search(r'prefill sync done tool_round=(\d+)',line)
   if m:starts[int(m[1])]=datetime.strptime(line[:23],'%Y-%m-%d %H:%M:%S.%f')
   m=re.search(r'generation finished tool_round=(\d+) generated=(\d+)',line)
   if m and int(m[1]) in starts:
    dt=(datetime.strptime(line[:23],'%Y-%m-%d %H:%M:%S.%f')-starts[int(m[1])]).total_seconds()
    if dt>0:tokens+=int(m[2]);seconds+=dt
  r['observed_generation_tps']=tokens/seconds if seconds else None
  r['generation_seconds']=seconds
  finished=re.findall(r'generation finished tool_round=\d+ generated=(\d+) carried=(\d+) context_limited=(\d+)',(p/'trace.log').read_text(errors='replace'))
  r['final_continuation_cap_reached']=bool(finished and int(finished[-1][0])+int(finished[-1][1])>=8192 and finished[-1][2]=='0')
  if r['stop_reason']=='completed' and r['final_continuation_cap_reached']:r['stop_reason']='per_continuation_cap'
  xml=ET.parse(p/'acceptance.xml').getroot()
  r['acceptance_failures']=[{'name':c.attrib.get('classname','')+'::'+c.attrib.get('name',''),'message':(c.find('failure').attrib.get('message','') if c.find('failure') is not None else c.find('error').attrib.get('message',''))} for c in xml.findall('.//testcase') if c.find('failure') is not None or c.find('error') is not None]
  rows.append(r)
complete=len(rows)==6
(ROOT/'summary.json').write_text(json.dumps({'complete':complete,'records':rows},indent=2)+'\n')
lines=['# Qwen Q4K versus GLM Q2: real repository pilot','',f'Status: {"complete" if complete else "in progress; incomplete batches must not be compared as final scores"}.','',
 'Measured on this Mac Studio: M2 Ultra, 60 GPU cores, 192 GiB unified memory, macOS 27.0.1, DS4 `fc80bd6`. Same native DS4 agent, three pinned SWE-bench Lite tasks, one attempt per model/task. See [protocol](PROTOCOL.md) and [recorded configuration](config.json).','',
 '| Task | Model | Resolved | Acceptance | Active agent time | Initialization | Tokens in completed rounds | Decode t/s | Stop |',
 '| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |']
for r in rows:
 g=r['grading'];passed=g['tests']-g['failed']-g['errors']-g['skipped']
 active=r.get('agent_seconds_excluding_initialization');init=r.get('model_initialization_seconds')
 lines.append(f'| {r["instance_id"]} | {r["model"]} | {"yes" if r["resolved"] else "no"} | {passed}/{g["tests"]} | {active:.1f}s | {init:.1f}s | {r["completed_round_tokens"]} | {r["observed_generation_tps"]:.2f} | {r["stop_reason"]} |')
if complete:
 lines+=['','| Model | Accepted source fixes | Normal agent finishes | Acceptance cases passed | Total active time |','| --- | ---: | ---: | ---: | ---: |']
 for model in ['glm','qwen']:
  rs=[r for r in rows if r['model']==model]
  passed=sum(r['grading']['tests']-r['grading']['failed']-r['grading']['errors']-r['grading']['skipped'] for r in rs)
  lines.append(f'| {model} | {sum(r["resolved"] for r in rs)}/3 | {sum(r["stop_reason"]=="completed" and r["agent_returncode"]==0 for r in rs)}/3 | {passed}/192 | {sum(r["agent_seconds_excluding_initialization"] for r in rs):.1f}s |')
lines+=['','Token counts and decode rates cover completed continuations; a continuation cut off mid-generation by the wall limit is not counted. Measured decode t/s includes thinking and tool syntax. It is computed from trace events between prefill completion and generation completion, excluding prefill and tool execution. Active agent time includes prefill, generation, tools, and its own tests; initialization ends when the agent trace is created after engine open. Cache state was not controlled, so initialization is not a cold-load comparison.','',
 'The original issue for Flask config loading proposes a mode argument, whereas the benchmark acceptance test calls `text=False`. A different working API can fail that test; read the source patch and failure message before interpreting this as inability to load TOML. In this GLM run, the saved patch also passes `mode="b"` directly to `open()`; its own added binary-loading tests failed with `ValueError`, independently of the canonical API mismatch.','',
 'Only three public historical tasks, one seed, fixed GLM-then-Qwen batch order, focused regression suites, and different quantizations. These results cannot establish an overall best coding model or an official SWE-bench score. The interrupted incompatible-dependency setup attempt is excluded.','',
 'All model attempts, source diffs, traces, grading logs, and JUnit XML are under `results/<model>/<task>/`. Acceptance tests were restored and independently applied after each run; agent-generated tests do not count toward the score. Accepted source fixes can include budget-stopped attempts; this does not establish that the complete agent patch, including its added tests and docs, is ready to merge.','']
for r in rows:
 if r['acceptance_failures']:
  lines+=['## '+r['model']+' / '+r['instance_id'],'']
  for f in r['acceptance_failures']:lines.append('- '+f['name']+': '+f['message'].replace('\n',' ')[:600])
  lines.append('')
memory_path=ROOT/'runtime-memory.json'
if memory_path.exists():
 memory=json.loads(memory_path.read_text())
 lines+=['## Runtime allocation at 32K context','','| Model | Resident weights | Planned model + KV + buffers |','| --- | ---: | ---: |']
 for model,record in memory.items():lines.append(f'| {model} | {record["resident_weights_gib"]:.2f} GiB | {record["planned_total_gib"]:.2f} GiB |')
 lines+=['','These are DS4 allocation plans, not measured peak process or system memory. Qwen additionally stores its 95.37 GiB BF16 n-gram table on SSD, read on demand; the file is 165.11 GiB. Native per-model prefill defaults are retained.','']
full_path=ROOT/'full-flask.json'
if full_path.exists():
 lines+=['## Supplementary full Flask suites','','| Model | Task | Passed | Failed | Errors | Existing skips |','| --- | --- | ---: | ---: | ---: | ---: |']
 for r in json.loads(full_path.read_text()):
  passed=r['tests']-r['failed']-r['errors']-r['skipped']
  lines.append(f'| {r["model"]} | {r["task"]} | {passed} | {r["failed"]} | {r["errors"]} | {r["skipped"]} |')
 lines+=['','These supplementary checks ran after all agent attempts; they do not change the focused-task score. Both original full Flask suites had two optional-dependency skips.','']
api_paths=[('ordinary',ROOT.parent/'results/api-qwen/server-check.json'),('MTP',ROOT.parent/'results/api-qwen/api-mtp/server-check.json')]
if any(path.exists() for _,path in api_paths):
 lines+=['## Qwen serving validation','']
 for label,path in api_paths:
  if not path.exists():continue
  record=json.loads(path.read_text())
  rates=[x['observed_decode_tps'] for x in record.get('streaming_benchmarks',[])]
  observed=', '.join(f'{rate:.2f}' for rate in rates if rate is not None)
  lines.append(f'- {label}: check passed = {record.get("passed",False)}; observed streaming decode rates: {observed} tokens/s.')
  if record.get('error'):lines.append('  Error: '+record['error'])
 lines+=['','Serving checks use the earlier fixed LRU prompt, temperature zero, 512 output tokens, three streams. They verify API functionality and measure throughput; they are not additional repository successes. MTP was disabled for every repository attempt.','']
(ROOT/'REPORT.md').write_text('\n'.join(lines))
print(json.dumps({'complete':complete,'records':len(rows),'resolved':{m:sum(r['resolved'] for r in rows if r['model']==m) for m in ['glm','qwen']}},indent=2))
