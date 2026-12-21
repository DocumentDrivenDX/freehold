"""Manage Qwen as a detached process (avoids launchd external-volume restrictions)."""
import argparse,json,os,pathlib,signal,subprocess,time,urllib.request
ROOT=pathlib.Path(__file__).resolve().parents[1]
STATE=ROOT/'.cache/qwen-service.json'
LOG=ROOT/'logs/qwen-service.log'

def _startup_phase(cmd):
    # serve-qwen.sh hashes/verifies the weight before exec ds4-server, so the
    # recorded PID can be the shell wrapper or its verify_weight.py child while
    # nothing yet listens on port 18000. Both count as running until the server
    # takes over, which keeps double-start blocked through the whole startup.
    return 'serve-qwen.sh' in cmd or 'verify_weight.py' in cmd

def running():
    if not STATE.exists():return None
    try:data=json.loads(STATE.read_text())
    except (OSError,ValueError):return None
    p=subprocess.run(['ps','-p',str(data['pid']),'-o','command='],capture_output=True,text=True)
    if p.returncode!=0:return None
    if 'ds4-server' in p.stdout and '18000' in p.stdout:return data
    if _startup_phase(p.stdout):return data
    return None

def stop(active):
    pid=int(active['pid'])
    # The service was started with start_new_session, so its pid leads the
    # process group: signal the whole group to take down serve-qwen.sh, any
    # verify_weight.py child, and the eventual ds4-server together. Fall back
    # to the bare pid if the group is gone or the pid was reused.
    try:os.killpg(pid,signal.SIGTERM)
    except OSError:
        try:os.kill(pid,signal.SIGTERM)
        except ProcessLookupError:pass
    print('Stopping',pid)

def main(argv=None):
    p=argparse.ArgumentParser();p.add_argument('action',choices=['start','stop','status']);args=p.parse_args(argv)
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
        if active:stop(active)
        else:print('Not running')
    else:
        print(json.dumps({'running':bool(active),'process':active}))

if __name__=='__main__':
    main()