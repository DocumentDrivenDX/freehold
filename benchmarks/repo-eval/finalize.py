"""Finish validation after the sequential Qwen supervisor releases all models."""
import json,os,subprocess,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
PROJECT=ROOT.parent.parent
pid=int(sys.argv[1])
while True:
 try:os.kill(pid,0)
 except ProcessLookupError:break
 time.sleep(3)
if len(list((ROOT/'results').glob('*/*/result.json')))!=6:raise SystemExit('Incomplete model batch; inspect pipeline.log')
for command,label in [([sys.executable,str(ROOT/'check_full_flask.py')],'full-regression'),([sys.executable,str(PROJECT/'benchmarks/check_server.py'),'--qwen'],'qwen-api'),([sys.executable,str(PROJECT/'benchmarks/check_server.py'),'--qwen','--mtp'],'qwen-api-mtp')]:
 print('Starting',label,flush=True)
 with (ROOT/(label+'-process.log')).open('w') as f:subprocess.run(command,cwd=PROJECT,stdout=f,stderr=subprocess.STDOUT,check=True)
subprocess.run([sys.executable,str(ROOT/'summarize.py')],cwd=PROJECT,check=True)
p=PROJECT/'benchmarks/candidate-models.json';d=json.loads(p.read_text())
for m in d['models']:
 if m['ds4_download_target']=='glm53-q2':m['status']='throughput_and_repository_pilot_tested'
 if m['ds4_download_target']=='qwen38-q4k':m['status']='checksum_verified_api_and_repository_pilot_tested';m['artifact_revision']='d600fe1a43d2e1cdcadb85144ce3142f66f9eefe'
d['repository_pilot_report']='benchmarks/repo-eval/REPORT.md';d['best_model_established']=False
p.write_text(json.dumps(d,indent=2)+'\n')
p=PROJECT/'README.md';s=p.read_text().replace('Flash Next Q4K and a resource-qualified DeepSeek V4.1 Flash Q2 are the primary\nuntested comparators. No best-model coding-quality result has been established.','Flash Next Q4K has now been tested in the matched repository pilot below. A\nresource-qualified DeepSeek V4.1 Flash Q2 remains untested. No overall best-model\ncoding-quality result has been established.')
s+='''\n## Qwen Q4K and matched repository comparison\n\nQwen3.8-Flash-Next Q4K is installed at\n`ds4/gguf/Qwen3.8-Flash-Next-Q4.gguf` (177,280,286,720 bytes); its complete\npublished SHA-256 is verified in `benchmarks/repo-eval/verified-qwen.json`.\nThe pinned artifact metadata is `benchmarks/qwen-model.json`. DS4 keeps its\n95.37 GiB original BF16 n-gram table on SSD; resident weights are about 69.74 GiB.\nThe existing default-model symlink still selects GLM.\n\nFrom any repository, invoke the native coding agent using the absolute path:\n\n```sh\n/Volumes/Samsung/Projects/model-serving/agent-qwen.sh\n```\n\nTo serve Qwen instead, stop the agent or other model server first and run:\n\n```sh\n./serve-qwen.sh\n# Optional speculative decoding (verified separately from coding quality):\n./serve-qwen.sh --mtp\n```\n\nThe chat alias is `qwen3.8-flash-next-chat`; the reasoning alias is\n`qwen3.8-flash-next-reasoner`. Ordinary and MTP tool-call round trips and\nstreaming API checks passed. The repository benchmark uses ordinary decoding.\n\nSee `benchmarks/repo-eval/REPORT.md` for all six measured attempts on three\nreal Flask/pytest SWE-bench Lite tasks; `PROTOCOL.md` and `config.json` there\nrecord identical agent, settings, budgets, base snapshots, and acceptance tests.\nAll patches, traces, JUnit XML, and test logs are retained. This small public-task\npilot is not an overall best-model claim. To regenerate the report:\n\n```sh\n.venv/bin/python benchmarks/repo-eval/summarize.py\n```\n\nThe final report also includes supplementary full Flask checks and Qwen serving\nchecks. Raw records remain available if regenerating the core table.\n'''
p.write_text(s)
(ROOT/'complete.json').write_text(json.dumps({'complete':True,'finished_at_unix':time.time()},indent=2)+'\n')
print('Final checks and reports complete.',flush=True)
