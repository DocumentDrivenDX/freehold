import json, os, subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parent
for task in json.loads((ROOT/'tasks.json').read_text()):
    name=task['instance_id']; repo=ROOT/'repos'/name; env=ROOT/'envs'/name
    subprocess.run(['uv','venv','--python','3.11',str(env)],check=True)
    deps=['setuptools==68.0.0','pytest==7.4.0','Werkzeug==2.2.3','Jinja2==3.1.2','itsdangerous==2.1.2','click==8.1.7','MarkupSafe==2.1.3','blinker==1.6.2','python-dotenv==1.0.0','asgiref==3.7.2'] if task['repo']=='pallets/flask' else ['attrs==23.1.0','hypothesis==6.82.6','iniconfig==2.0.0','packaging==23.1','pluggy==1.2.0','py==1.11.0','tomli==2.0.1','exceptiongroup==1.1.3','pexpect==4.8.0','xmlschema==2.3.1','setuptools==68.0.0']
    e=dict(os.environ,SETUPTOOLS_SCM_PRETEND_VERSION='8.0.0.dev0')
    subprocess.run(['uv','pip','install','--python',str(env/'bin/python'),*deps,'-e',str(repo)],check=True,env=e)
    with (ROOT/f'{name}-dependencies.txt').open('w') as f:subprocess.run(['uv','pip','freeze','--python',str(env/'bin/python')],stdout=f,check=True)
