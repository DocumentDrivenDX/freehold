"""Resume setup and evaluation after the GLM batch has released the GPU."""
import hashlib, json, os, subprocess, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
PROJECT=ROOT.parent.parent
pid=int(sys.argv[1])
while True:
    try:os.kill(pid,0)
    except ProcessLookupError:break
    time.sleep(3)
if len(list((ROOT/'results/glm').glob('*/result.json')))!=3:
    raise SystemExit('GLM batch did not produce three records; inspect glm-run.log')
print('GLM batch finished; resuming Qwen artifact download.',flush=True)
with (PROJECT/'benchmarks/logs/download-qwen-ranges.log').open('a') as f:
    subprocess.run([sys.executable,'-u','benchmarks/download_ranges.py','benchmarks/qwen-model.json'],cwd=PROJECT,stdout=f,stderr=subprocess.STDOUT,check=True)
m=json.loads((PROJECT/'benchmarks/qwen-model.json').read_text());p=PROJECT/'ds4/gguf'/m['file']
print('Verifying full Qwen SHA-256.',flush=True)
t=time.monotonic()
with p.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
if p.stat().st_size!=m['size'] or digest!=m['lfs']['sha256']:raise SystemExit('Artifact size/checksum mismatch')
(ROOT/'verified-qwen.json').write_text(json.dumps({**m,'verified_sha256':digest,'verify_seconds':time.monotonic()-t},indent=2)+'\n')
with (ROOT/'qwen-smoke.log').open('w') as f:
    subprocess.run(['./ds4','-m',str(p),'--metal','--ctx','8192','--temp','0','--nothink','-n','64','-p','Return only the number: what is 19 plus 23?'],cwd=PROJECT/'ds4',stdout=f,stderr=subprocess.STDOUT,timeout=300,check=True)
print('Qwen verified and smoke generation complete. Starting matched task batch.',flush=True)
with (ROOT/'qwen-run.log').open('w') as f:
    subprocess.run([sys.executable,'-u',str(ROOT/'evaluate.py'),'run','--model','qwen'],cwd=PROJECT,stdout=f,stderr=subprocess.STDOUT,check=True)
print('Both matched task batches complete.',flush=True)
