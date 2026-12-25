"""Merge this workspace's tested Qwen model into user client catalogs."""
import datetime, json, os, pathlib, shutil
import yaml
ROOT=pathlib.Path(__file__).resolve().parents[1]
USER=pathlib.Path.home()
PROVIDER='dwarfstar4'
MODEL='qwen3.8-flash-next-reasoner'
CHAT='qwen3.8-flash-next-chat'
BASE='http://127.0.0.1:18000/v1'
STAMP=datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
def save(path,data):
    path=path.resolve();path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():shutil.copy2(path,path.with_name(path.name+'.before-qwen-'+STAMP))
    path.write_bytes(data);path.chmod(0o600)
    print('Updated',path)
def loadj(path):return json.loads(path.read_text()) if path.exists() else {}
def savej(path,obj):save(path,(json.dumps(obj,indent=2)+'\n').encode())
pi=USER/'.pi/agent/models.json'
d=loadj(pi)
models=[{'id':id,'name':name,'reasoning':reason,'input':['text'],'contextWindow':131072,'maxTokens':8192,'cost':{'input':0,'output':0,'cacheRead':0,'cacheWrite':0}} for id,name,reason in [(MODEL,'Qwen3.8 Flash Next Q4K (DS4, reasoning)',True),(CHAT,'Qwen3.8 Flash Next Q4K (DS4, chat)',False)]]
d.setdefault('providers',{})[PROVIDER]={'baseUrl':BASE,'api':'openai-completions','apiKey':'ds4-local','compat':{'supportsStore':False,'supportsDeveloperRole':False,'supportsReasoningEffort':True,'supportsStrictMode':False,'maxTokensField':'max_tokens'},'models':models}
savej(pi,d)
p=USER/'.pi/agent/settings.json';d=loadj(p);d.update(defaultProvider=PROVIDER,defaultModel=MODEL,defaultThinkingLevel='high');savej(p,d)
p=USER/'.config/opencode/config.json';d=loadj(p)
d.setdefault('provider',{})[PROVIDER]={'npm':'@ai-sdk/openai-compatible','name':'DwarfStar4 (local Qwen Q4K)','options':{'baseURL':BASE,'apiKey':'ds4-local'},'models':{m['id']:{'name':m['name'],'reasoning':m['reasoning'],'tool_call':True,'limit':{'context':131072,'output':8192},'options':{'temperature':1,'topP':0.95},**({'interleaved':{'field':'reasoning_content'}} if m['reasoning'] else {})} for m in models}}
d['model']=PROVIDER+'/'+MODEL;d['small_model']=PROVIDER+'/'+CHAT
savej(p,d)
p=USER/'.omnigent/config.yaml';d=(yaml.safe_load(p.read_text()) if p.exists() else None) or {}
providers=d.setdefault('providers',{})
for v in providers.values():
    if v.get('default')=='pi':v.pop('default')
    elif isinstance(v.get('default'),list) and 'pi' in v['default']:
        v['default']=[x for x in v['default'] if x!='pi']
providers[PROVIDER]={'kind':'local','default':'pi','openai':{'base_url':BASE,'auth_command':'printf ds4-local','wire_api':'chat','models':{'default':MODEL,'chat':CHAT},'context_window':131072,'max_output_tokens':8192,'pricing':{'input_per_million':0,'output_per_million':0,'cache_read_per_million':0,'cache_write_per_million':0}}}
d['opencode_model']=PROVIDER+'/'+MODEL
# Bind both Pi surfaces explicitly while preserving other harness defaults.
bindings=d.setdefault('inference',{}).setdefault('harnesses',{})
for harness in ['pi','pi-native']:bindings[harness]={'provider':PROVIDER,'default_model':MODEL}
save(p,yaml.safe_dump(d,sort_keys=False).encode())
print('Backups suffix:', '.before-qwen-'+STAMP)
