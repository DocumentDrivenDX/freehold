import json, pathlib, subprocess, time, urllib.request, threading, re
ROOT=pathlib.Path(__file__).resolve().parents[2]
OUT=pathlib.Path(__file__).resolve().parent
BASE='http://127.0.0.1:18082'
records={'context':131072,'mtp':False,'samples':[]}
def snap(label,pid=None):
    item={'label':label,'time':time.time()}
    for name,cmd in [('pressure',['memory_pressure','-Q']),('swap',['sysctl','vm.swapusage'])]+([('rss',['ps','-o','rss=','-p',str(pid)])] if pid else []):
        r=subprocess.run(cmd,capture_output=True,text=True);item[name]=r.stdout.strip()
    if pid and label in ('ready','after_long_prompt'):
        r=subprocess.run(['footprint','-p',str(pid),'-f','bytes'],capture_output=True,text=True,timeout=30)
        (OUT/f'footprint-{label}.txt').write_text(r.stdout+r.stderr)
    records['samples'].append(item)
def request(path,body=None):
    req=urllib.request.Request(BASE+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=1800) as r:return json.load(r)
snap('before')
log=(OUT/'server.log').open('w')
p=subprocess.Popen(['./ds4-server','-m','gguf/Qwen3.8-Flash-Next-Q4.gguf','--metal','--ctx','131072','--port','18082'],cwd=ROOT/'ds4',stdout=log,stderr=log)
stop=threading.Event()
def monitor():
    while not stop.wait(5):
        snap('running',p.pid)
        (OUT/'progress.json').write_text(json.dumps(records,indent=2))
thread=threading.Thread(target=monitor,daemon=True);thread.start()
try:
    for _ in range(240):
        if p.poll() is not None:raise RuntimeError('server exited')
        try:request('/v1/models');break
        except OSError:time.sleep(1)
    else:raise RuntimeError('startup timed out')
    snap('ready',p.pid)
    prompt='''Implement class LRUCache in Python using only the standard library. Constructor takes nonnegative capacity; get(key) returns value or -1 and refreshes recency; put(key,value) updates or inserts and evicts least recently used. Zero capacity stores nothing. Return ONLY a JSON object with keys markers (array of all three CONTRACT_MARKER values in document order) and code (complete executable Python source). Use the reference appendix below as background.\nCONTRACT_MARKER: cedar-4829\n'''
    lines=[f'# Reference entry {i:04d}: cache operations preserve insertion order and update existing keys.\n' for i in range(6000)]
    lines.insert(3000,'CONTRACT_MARKER: quartz-7316\n')
    prompt+=''.join(lines)+'\nCONTRACT_MARKER: harbor-9052\nNow implement the contract at the beginning and return the requested JSON.'
    (OUT/'prompt.txt').write_text(prompt)
    started=time.monotonic()
    response=request('/v1/chat/completions',{'model':'qwen3.8-flash-next-chat','temperature':0,'max_tokens':2048,'messages':[{'role':'user','content':prompt}]})
    records['seconds']=time.monotonic()-started
    (OUT/'response.json').write_text(json.dumps(response,indent=2))
    records['usage']=response.get('usage')
    content=response['choices'][0]['message']['content'].strip()
    if content.startswith('```'):content=re.sub(r'^```(?:json)?\s*|\s*```$','',content)
    answer=json.loads(content)
    assert answer['markers']==['cedar-4829','quartz-7316','harbor-9052'],answer['markers']
    assert records['usage']['prompt_tokens']>65536, records['usage']
    assert response['choices'][0]['finish_reason']=='stop'
    code=answer['code']
    tests='''
c=LRUCache(2)
c.put(1,1);c.put(2,2);assert c.get(1)==1
c.put(3,3);assert c.get(2)==-1
c.put(1,10);c.put(4,4);assert c.get(3)==-1;assert c.get(1)==10;assert c.get(4)==4
c=LRUCache(0);c.put('x',3);assert c.get('x')==-1
c=LRUCache(1);c.put('x',1);c.put('x',2);assert c.get('x')==2
c.put('y',3);assert c.get('x')==-1;assert c.get('y')==3
print('All LRU checks passed')
'''
    (OUT/'generated-check.py').write_text(code+'\n'+tests)
    check=subprocess.run(['python3','-I',str(OUT/'generated-check.py')],capture_output=True,text=True,timeout=15)
    records['coding_check']={'returncode':check.returncode,'stdout':check.stdout,'stderr':check.stderr}
    assert check.returncode==0,check.stderr
    records['passed']=True
    snap('after_long_prompt',p.pid)
except Exception as e:
    records['passed']=False;records['error']=repr(e)
finally:
    stop.set();thread.join(timeout=10)
    p.terminate()
    try:p.wait(timeout=30)
    except subprocess.TimeoutExpired:p.kill();p.wait()
    log.close();snap('after_exit')
    records['allocation_lines']=[l for l in (OUT/'server.log').read_text().splitlines() if 'memory' in l or 'ctx=' in l]
    (OUT/'result.json').write_text(json.dumps(records,indent=2))
    print(json.dumps({k:v for k,v in records.items() if k!='samples'},indent=2))
