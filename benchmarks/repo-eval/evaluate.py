#!/usr/bin/env python3
"""Matched native-DS4-agent evaluation on pinned SWE-bench Lite tasks."""
import argparse, hashlib, json, os, re, signal, subprocess, time, shutil
from pathlib import Path
import xml.etree.ElementTree as ET
ROOT=Path(__file__).resolve().parent
PROJECT=ROOT.parent.parent
TASKS=json.loads((ROOT/'tasks.json').read_text())
BASE_COMMITS=json.loads((ROOT/'base-commits.json').read_text())
MODELS={'glm':'GLM-5.3-Flash-Q2.gguf','qwen':'Qwen3.8-Flash-Next-Q4.gguf'}
POLICY='''Work in the repository supplied as your working directory. Solve the issue below by inspecting and editing the source and running relevant focused tests. Prefer tests for the changed area rather than the full suite. Use the preinstalled Python environment on PATH (python -m pytest). Do not install dependencies, use the network, inspect other directories, or consult upstream solutions. Do not change existing tests, test configuration, or dependency metadata. You may add new tests. Finish with a brief description of your change and the tests you ran.\n\nIssue:\n'''

def command(args,repo,**kw):
    return subprocess.run(args,cwd=repo,check=True,**kw)

def clean(repo):
    command(['git','reset','--hard',BASE_COMMITS[repo.name]],repo,stdout=subprocess.DEVNULL)
    command(['git','clean','-fd'],repo,stdout=subprocess.DEVNULL)
    cache=repo/'.pytest_cache'
    if cache.is_symlink():cache.unlink()
    elif cache.is_dir():shutil.rmtree(cache)

def apply(repo,patch):command(['git','apply','--whitespace=nowarn','-'],repo,input=patch.encode())

def environment(task,out):
    env=dict(os.environ)
    env['PATH']=str(ROOT/'envs'/task['instance_id']/'bin')+os.pathsep+env['PATH']
    env['PYTEST_DISABLE_PLUGIN_AUTOLOAD']='1'
    env['PYTHONDONTWRITEBYTECODE']='1'
    # Keep agent session caches isolated; remove external tools from its prompt by instruction.
    env['HOME']=str(out/'home'); Path(env['HOME']).mkdir(parents=True,exist_ok=True)
    return env

def grade(task,repo,out,label):
    out.mkdir(parents=True,exist_ok=True)
    selectors=sorted({x.split('::')[0] for x in json.loads(task['FAIL_TO_PASS'])+json.loads(task['PASS_TO_PASS'])})
    cmd=[str(ROOT/'envs'/task['instance_id']/'bin/python'),'-m','pytest','-q','--tb=short',f'--junitxml={out/(label+".xml")}',*selectors]
    start=time.monotonic()
    with (out/(label+'.log')).open('w') as f:
        p=subprocess.run(cmd,cwd=repo,env=environment(task,out),stdout=f,stderr=subprocess.STDOUT,timeout=300)
    xml=ET.parse(out/(label+'.xml')).getroot()
    cases=xml.findall('.//testcase')
    result={'returncode':p.returncode,'seconds':time.monotonic()-start,'tests':len(cases),'failed':sum(c.find('failure') is not None for c in cases),'errors':sum(c.find('error') is not None for c in cases),'skipped':sum(c.find('skipped') is not None for c in cases),'command':cmd}
    (out/(label+'.json')).write_text(json.dumps(result,indent=2)+'\n')
    return result

def preflight(task):
    repo=ROOT/'repos'/task['instance_id'];out=ROOT/'preflight'/task['instance_id']
    clean(repo)
    try:
        apply(repo,task['test_patch'])
        base=grade(task,repo,out,'base')
        apply(repo,task['patch'])
        gold=grade(task,repo,out,'reference')
        expected=len(json.loads(task['FAIL_TO_PASS']))
        ok=base['failed']==expected and base['errors']==0 and base['skipped']==0 and gold['returncode']==0 and gold['skipped']==0
        if not ok: raise RuntimeError(f'Invalid task environment: {base} / {gold}')
        print(task['instance_id'],'preflight PASS',base,gold,flush=True)
    finally: clean(repo)

def run(task,model):
    repo=ROOT/'repos'/task['instance_id'];out=ROOT/'results'/model/task['instance_id']
    if (out/'result.json').exists():
        print('Already recorded:',model,task['instance_id'],flush=True);return
    out.mkdir(parents=True,exist_ok=True);clean(repo)
    prompt=POLICY+task['problem_statement']
    (out/'prompt.txt').write_text(prompt)
    trace=out/'trace.log'
    cmd=[str(PROJECT/'ds4/ds4-agent'),'-m',str(PROJECT/'ds4/gguf'/MODELS[model]),'--metal','--ctx','32768','--think','--temp','1','--top-p','0.95','--min-p','0','--seed','42','--tokens','8192','--non-interactive','--chdir',str(repo),'--prompt-file',str(out/'prompt.txt'),'--trace',str(trace)]
    start=time.monotonic();launch_wall=time.time();stop_reason='completed';token_budget=12000;round_budget=40;wall_budget=900
    with (out/'agent.log').open('w') as log:
        p=subprocess.Popen(cmd,cwd=PROJECT/'ds4',env=environment(task,out),stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            while p.poll() is None:
                time.sleep(1)
                text=trace.read_text(errors='replace') if trace.exists() else ''
                completed=[int(x) for x in re.findall(r'generation finished tool_round=\d+ generated=(\d+)',text)]
                rounds=[int(x) for x in re.findall(r'prefill tool_round=(\d+)',text)]
                if sum(completed)>=token_budget:stop_reason='generation_budget_between_rounds'
                elif rounds and max(rounds)>=round_budget:stop_reason='tool_round_budget'
                elif time.monotonic()-start>=wall_budget:stop_reason='wall_budget'
                else:continue
                os.killpg(p.pid,signal.SIGTERM)
                try:p.wait(timeout=10)
                except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
                break
            rc=p.wait()
        finally:
            if p.poll() is None:os.killpg(p.pid,signal.SIGKILL);p.wait()
    elapsed=time.monotonic()-start
    text=trace.read_text(errors='replace') if trace.exists() else ''
    # Include staged, committed, and newly created files relative to the immutable base.
    command(['git','add','--intent-to-add','.'],repo)
    base=BASE_COMMITS[repo.name]
    patch=subprocess.check_output(['git','diff',base,'--binary'],cwd=repo)
    (out/'agent.patch').write_bytes(patch)
    status=subprocess.check_output(['git','status','--porcelain'],cwd=repo).decode();(out/'status.txt').write_text(status)
    # Grade only tracked non-test source changes. Original tests/config are restored,
    # then the independent benchmark test patch is applied after the agent exits.
    changed=subprocess.check_output(['git','diff',base,'--name-only'],cwd=repo).decode().splitlines()
    source=[p for p in changed if p.startswith('src/') and not p.endswith('_version.py')]
    source_patch=subprocess.check_output(['git','diff',base,'--binary','--',*source],cwd=repo) if source else b''
    (out/'source.patch').write_bytes(source_patch)
    clean(repo)
    if source_patch:apply(repo,source_patch.decode())
    apply(repo,task['test_patch'])
    result={'model':model,'instance_id':task['instance_id'],'seconds_including_load':elapsed,'agent_returncode':rc,'stop_reason':stop_reason,'command':cmd,'source_files':source,'all_modified_files':changed,'completed_round_tokens':sum(int(x) for x in re.findall(r'generation finished tool_round=\d+ generated=(\d+)',text)),'tool_rounds':len(re.findall(r'generation finished tool_round=',text)),'grading':grade(task,repo,out,'acceptance')}
    result['model_initialization_seconds']=max(0,trace.stat().st_birthtime-launch_wall) if trace.exists() else None
    result['agent_seconds_excluding_initialization']=elapsed-result['model_initialization_seconds'] if trace.exists() else None
    result['resolved']=bool(source) and result['grading']['returncode']==0 and result['grading']['skipped']==0
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    clean(repo)
    print(model,task['instance_id'],json.dumps(result),flush=True)

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('action',choices=['preflight','run']);a.add_argument('--model',choices=MODELS);a.add_argument('--task');opts=a.parse_args()
    for task in TASKS:
        if opts.task and task['instance_id']!=opts.task:continue
        if opts.action=='preflight':preflight(task)
        else:
            if not opts.model:a.error('--model required')
            run(task,opts.model)
