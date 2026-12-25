"""Merge remote gateway catalogs; leave existing global model defaults unchanged."""
import datetime,json,os,pathlib,shutil
import yaml
URL=os.environ.get('FREEHOLD_GATEWAY_URL','').strip()
if not URL:raise SystemExit('FREEHOLD_GATEWAY_URL is not set; export the gateway base URL, e.g. http://<host>:4000/v1. No files changed.')
NAME=os.environ.get('FREEHOLD_GATEWAY_NAME','').strip() or 'gateway'
FALLBACK=os.environ.get('FREEHOLD_GATEWAY_FALLBACK_URL','').strip()
KEY='FREEHOLD_GATEWAY_API_KEY'
USER=pathlib.Path.home()
STAMP=datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
MODEL='qwen3.8-27b'
BASES={NAME:URL,**({NAME+'-fallback':FALLBACK} if FALLBACK else {})}
def save(path,obj,json_format=True):
    path=path.resolve();path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():shutil.copy2(path,path.with_name(path.name+'.before-gateway-'+STAMP))
    path.write_text(json.dumps(obj,indent=2)+'\n' if json_format else yaml.safe_dump(obj,sort_keys=False));path.chmod(0o600)
    print('Updated',path)
def load(path):return json.loads(path.read_text()) if path.exists() else {}
def label(provider):return NAME+(' fallback' if provider!=NAME else '')
p=USER/'.pi/agent/models.json';d=load(p)
for provider,base in BASES.items():
    d.setdefault('providers',{})[provider]={'baseUrl':base,'api':'openai-completions','apiKey':'$'+KEY,'authHeader':True,'compat':{'supportsStore':False,'supportsDeveloperRole':False,'supportsReasoningEffort':False,'supportsStrictMode':False,'maxTokensField':'max_tokens'},'models':[{'id':MODEL,'name':'Qwen3.8 27B ('+label(provider)+')','reasoning':True,'input':['text'],'contextWindow':65536,'maxTokens':32768,'cost':{'input':0,'output':0,'cacheRead':0,'cacheWrite':0}}]}
save(p,d)
p=USER/'.config/opencode/config.json';d=load(p);providers=d.setdefault('provider',{})
if NAME in providers and providers[NAME].get('options',{}).get('baseURL') not in BASES.values():
    if NAME+'-legacy' in providers:raise SystemExit(NAME+'-legacy already exists; refusing to replace a provider')
    providers[NAME+'-legacy']=providers[NAME]
for provider,base in BASES.items():
    providers[provider]={'npm':'@ai-sdk/openai-compatible','name':label(provider)+' gateway','options':{'baseURL':base,'apiKey':'{env:'+KEY+'}'},'models':{MODEL:{'name':'Qwen3.8 27B ('+label(provider)+')','reasoning':True,'tool_call':True,'interleaved':{'field':'reasoning_content'},'limit':{'context':65536,'output':32768}}}}
save(p,d)
p=USER/'.omnigent/config.yaml';d=(yaml.safe_load(p.read_text()) if p.exists() else None) or {}
for provider,base in BASES.items():
    d.setdefault('providers',{})[provider]={'kind':'local','openai':{'base_url':base,'api_key_ref':'env:'+KEY,'wire_api':'chat','models':{'default':MODEL},'context_window':65536,'max_output_tokens':32768,'pricing':{'input_per_million':0,'output_per_million':0,'cache_read_per_million':0,'cache_write_per_million':0}}}
save(p,d,False)
print('Gateway routes use',KEY+'; no global defaults changed.')
