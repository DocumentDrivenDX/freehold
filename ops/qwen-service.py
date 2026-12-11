"""Manage Qwen as a detached process (avoids launchd external-volume restrictions)."""
import argparse,json,os,pathlib,signal,subprocess,time,urllib.request
ROOT=pathlib.Path(__file__).resolve().parents[1]
STATE=ROOT/'.cache/qwen-service.json'
LOG=ROOT/'logs/qwen-service.log'
def running():
    if not STATE.exists():return None
    data=json.loads(STATE.read_text())
    p=subprocess.run(['ps','-p',str(data['pid']),'-o','command='],capture_output=True,text=True)
    return data if p.returncode==0 and 'ds4-server' in p.stdout and '18000' in p.stdout else None
p=argparse.ArgumentParser();p.add_argument('action',choices=['start','stop','status']);args=p.parse_args()
active=running()
if args.action=='start':
    if active:print('Already running:',active['pid']);raise SystemExit(0)
    try:
        urllib.request.urlopen('http://127.0.0.1:18000/v1/models',timeout=2)
    except OSError:pass
    else:raise SystemExit('Port 18000 already serves a model; refusing to start another.')
    LOG.parent.mkdir(exist_ok=True);STATE.parent.mkdir(exist_ok=True)
    with LOG.open('a') as log:
        proc=subprocess.Popen(['/bin/sh',str(ROOT/'serve-qwen.sh')],cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
    STATE.write_text(json.dumps({'pid':proc.pid,'started':time.time(),'log':str(LOG)})+'\n')
    print('Started Qwen PID',proc.pid,'log:',LOG)
elif args.action=='stop':
    if active:os.kill(active['pid'],signal.SIGTERM);print('Stopping',active['pid'])
    else:print('Not running')
else:
    print(json.dumps({'running':bool(active),'process':active}))
