"""Manage Qwen as a detached process (avoids launchd external-volume restrictions)."""
import argparse,json,os,pathlib,re,signal,subprocess,time,urllib.request
ROOT=pathlib.Path(__file__).resolve().parents[1]
STATE=ROOT/'.cache/qwen-service.json'
LOG=ROOT/'logs/qwen-service.log'

def _ps(pid,field):
    # Fixed locale and zone keep lstart comparable between invocations.
    p=subprocess.run(['ps','-ww','-p',str(pid),'-o',field+'='],capture_output=True,text=True,
                     env=dict(os.environ,LC_ALL='C',TZ='UTC'))
    return p.stdout.strip() if p.returncode==0 else ''

def start_time(pid):
    """Identity that changes when a pid is reused; None if it cannot be read."""
    try:
        # Field 22; split after the last ')' because the command name may hold spaces.
        return pathlib.Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[19]
    except (OSError,IndexError):
        return _ps(pid,'lstart') or None

def _is_service_command(cmd):
    # serve-qwen.sh hashes/verifies the weight before exec ds4-server, so the
    # recorded PID can be the shell wrapper or a verify_weight.py process while
    # nothing yet listens on port 18000. Both count as running until the server
    # takes over, which keeps double-start blocked through the whole startup.
    # Every form is anchored to this checkout.
    root=re.escape(str(ROOT))
    if re.match(rf'(?:\S*/)?(?:ba|da)?sh {root}/serve-qwen\.sh(?: |$)',cmd):return True
    if re.match(rf'(?:.*/)?[Pp]ython[0-9.]* {root}/ops/verify_weight\.py {root}/ds4/',cmd):return True
    # ds4-server runs as ./ds4-server; the KV cache path ties it to this checkout.
    return bool(re.match(rf'(?:\./|{root}/ds4/)ds4-server ',cmd)
                and re.search(r' --port 18000(?: |$)',cmd)
                and re.search(rf' --kv-disk-dir {root}/\.cache/kv-qwen38(?: |$)',cmd))

def is_service(data):
    pid=data['pid']
    if not _is_service_command(_ps(pid,'command')):return False
    # State files from before start_time was recorded rely on the command alone.
    recorded=data.get('start_time')
    return recorded is None or start_time(pid)==recorded

def load_state():
    try:data=json.loads(STATE.read_text())
    except (OSError,ValueError):return None
    if isinstance(data,int):data={'pid':data}  # plain-PID state file
    try:data=dict(data,pid=int(data['pid']))
    except (KeyError,TypeError,ValueError):return None
    return data if data['pid']>1 else None

def discard_stale_state():
    try:STATE.unlink()
    except FileNotFoundError:pass

def running():
    if not STATE.exists():return None
    data=load_state()
    if data and is_service(data):return data
    discard_stale_state()
    return None

def stop(active):
    pid=int(active['pid'])
    # Without a recorded start_time a matching command line cannot prove this
    # is the process we started, so leave it and the state file to the user.
    if not active.get('start_time'):
        raise SystemExit(f'Refusing to signal PID {pid}: {STATE} is a legacy state file with no '
                         'start_time to verify it. Check the process and stop it manually, '
                         f'then remove {STATE}.')
    # Check identity again right before signaling: the process may have exited
    # and the pid been reused since running() looked.
    if not is_service(dict(active,pid=pid)):
        discard_stale_state()
        print('Not running; removed stale state')
        return
    # The service was started with start_new_session, so its pid leads the
    # process group: signal the whole group to take down serve-qwen.sh, any
    # verify_weight.py child, and the eventual ds4-server together. Fall back
    # to the bare pid if the group is gone.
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
        tmp=STATE.with_suffix('.tmp')
        # start_new_session makes the child its own group leader, so pgid == pid.
        tmp.write_text(json.dumps({'pid':proc.pid,'pgid':proc.pid,'start_time':start_time(proc.pid),
                                   'started':time.time(),'log':str(LOG)})+'\n')
        tmp.replace(STATE)  # atomic, so status never sees (and discards) a partial file
        print('Started Qwen PID',proc.pid,'log:',LOG)
    elif args.action=='stop':
        if active:stop(active)
        else:print('Not running')
    else:
        print(json.dumps({'running':bool(active),'process':active}))

if __name__=='__main__':
    main()