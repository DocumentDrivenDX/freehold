"""Supplementary full Flask regression checks, after all agent attempts end."""
import importlib.util,json,subprocess,xml.etree.ElementTree as ET
from pathlib import Path
ROOT=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('evaluation',ROOT/'evaluate.py');e=importlib.util.module_from_spec(spec);spec.loader.exec_module(e)
if len(list((ROOT/'results').glob('*/*/result.json')))!=6:raise SystemExit('All six agent attempts must finish first')
records=[]
for model in ['glm','qwen']:
 for task in e.TASKS:
  if task['repo']!='pallets/flask':continue
  repo=ROOT/'repos'/task['instance_id'];out=ROOT/'results'/model/task['instance_id']
  e.clean(repo)
  try:
   patch=(out/'source.patch').read_text()
   if patch:e.apply(repo,patch)
   e.apply(repo,task['test_patch'])
   xml=out/'full-flask.xml'
   with (out/'full-flask.log').open('w') as f:p=subprocess.run([str(ROOT/'envs'/task['instance_id']/'bin/python'),'-m','pytest','tests','-q','--tb=short',f'--junitxml={xml}'],cwd=repo,env=e.environment(task,out),stdout=f,stderr=subprocess.STDOUT,timeout=300)
   cases=ET.parse(xml).getroot().findall('.//testcase')
   r={'model':model,'task':task['instance_id'],'returncode':p.returncode,'tests':len(cases),'failed':sum(c.find('failure') is not None for c in cases),'errors':sum(c.find('error') is not None for c in cases),'skipped':sum(c.find('skipped') is not None for c in cases)};records.append(r)
   print(r,flush=True)
  finally:e.clean(repo)
(ROOT/'full-flask.json').write_text(json.dumps(records,indent=2)+'\n')
