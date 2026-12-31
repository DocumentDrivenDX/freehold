"""Merge this workspace's tested Qwen model into user client catalogs."""
import datetime, json, os, pathlib, platform, shutil
import yaml
ROOT=pathlib.Path(__file__).resolve().parents[1]
USER=pathlib.Path.home()
import importlib.util
ENGINE=os.environ.get('FREEHOLD_ENGINE') or ('omlx' if platform.system()=='Darwin' else 'ds4')
if ENGINE=='omlx':
    spec=importlib.util.spec_from_file_location('omlx_config',ROOT/'ops/omlx-config.py')
    CONFIG=importlib.util.module_from_spec(spec);spec.loader.exec_module(CONFIG)
    PIN=CONFIG.PIN;CATALOG=CONFIG.catalog()
    ENTRIES=[(e['id'],e['label'],True) for e in CATALOG]
    PROVIDER='omlx';MODEL=CHAT=CATALOG[0]['id']
    BASE='http://%s:%s/v1'%(PIN['server']['host'],PIN['server']['port'])
    KEY=os.environ.get('FREEHOLD_OMLX_API_KEY',PIN['server']['api_key'])
    WINDOW=PIN['agent']['context_window'];OUT=PIN['agent']['max_tokens']
    TITLE='oMLX (local NemoChonk and Qwen4 oQ4e MTP)'
    A=PIN['agent']
    PI_SETTINGS={'compaction':{'enabled':True,'reserveTokens':A['compaction_reserve_tokens'],'keepRecentTokens':A['compaction_keep_recent_tokens']},'httpIdleTimeoutMs':A['http_idle_timeout_ms']}
    OC_OPTIONS={'timeout':A['request_timeout_ms'],'headerTimeout':A['http_idle_timeout_ms'],'chunkTimeout':A['http_idle_timeout_ms']}
    OC_TOP={'compaction':{'auto':True,'buffer':A['compaction_reserve_tokens'],'keep':{'tokens':A['compaction_keep_recent_tokens']}}}
else:
    PROVIDER='dwarfstar4'
    MODEL='qwen3.8-flash-next-reasoner'
    CHAT='qwen3.8-flash-next-chat'
    BASE='http://127.0.0.1:18000/v1'
    KEY='ds4-local';WINDOW=131072;OUT=8192
    TITLE='DwarfStar4 (local Qwen Q4K)'
    ENTRIES=[(MODEL,'Qwen3.8 Flash Next Q4K (DS4, reasoning)',True),(CHAT,'Qwen3.8 Flash Next Q4K (DS4, chat)',False)]
    PI_SETTINGS={};OC_OPTIONS={};OC_TOP={}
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
models=[{'id':id,'name':name,'reasoning':reason,'input':['text'],'contextWindow':WINDOW,'maxTokens':OUT,'cost':{'input':0,'output':0,'cacheRead':0,'cacheWrite':0}} for id,name,reason in ENTRIES]
d.setdefault('providers',{})[PROVIDER]={'baseUrl':BASE,'api':'openai-completions','apiKey':KEY,'compat':{'supportsStore':False,'supportsDeveloperRole':False,'supportsReasoningEffort':True,'supportsStrictMode':False,'maxTokensField':'max_tokens'},'models':models}
savej(pi,d)
p=USER/'.pi/agent/settings.json';d=loadj(p);d.update(defaultProvider=PROVIDER,defaultModel=MODEL,defaultThinkingLevel='high');d.update(PI_SETTINGS);savej(p,d)
def write_opencode(path):
    d=loadj(path)
    d.setdefault('provider',{})[PROVIDER]={'npm':'@ai-sdk/openai-compatible','name':TITLE,'options':{'baseURL':BASE,'apiKey':KEY,**OC_OPTIONS},'models':{m['id']:{'name':m['name'],'reasoning':m['reasoning'],'tool_call':True,'limit':{'context':WINDOW,'output':OUT},'options':{'temperature':1,'topP':0.95},**({'interleaved':{'field':'reasoning_content'}} if m['reasoning'] else {})} for m in models}}
    d['model']=PROVIDER+'/'+MODEL;d['small_model']=PROVIDER+'/'+CHAT;d.update(OC_TOP)
    savej(path,d)
write_opencode(USER/'.config/opencode/config.json')
opencode_json=USER/'.config/opencode/opencode.json'
if opencode_json.exists(): write_opencode(opencode_json)
p=USER/'.omnigent/config.yaml';d=(yaml.safe_load(p.read_text()) if p.exists() else None) or {}
providers=d.setdefault('providers',{})
for v in providers.values():
    if v.get('default')=='pi':v.pop('default')
    elif isinstance(v.get('default'),list) and 'pi' in v['default']:
        v['default']=[x for x in v['default'] if x!='pi']
providers[PROVIDER]={'kind':'local','default':'pi','openai':{'base_url':BASE,'auth_command':'printf %s'%KEY,'wire_api':'chat','models':{'default':MODEL,'chat':CHAT},'context_window':WINDOW,'max_output_tokens':OUT,'pricing':{'input_per_million':0,'output_per_million':0,'cache_read_per_million':0,'cache_write_per_million':0}}}
d['opencode_model']=PROVIDER+'/'+MODEL
bindings=d.setdefault('inference',{}).setdefault('harnesses',{})
for harness in ['pi','pi-native']:bindings[harness]={'provider':PROVIDER,'default_model':MODEL}
save(p,yaml.safe_dump(d,sort_keys=False).encode())
print('Backups suffix:', '.before-qwen-'+STAMP)
