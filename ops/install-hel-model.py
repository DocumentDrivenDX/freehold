"""Merge hel gateway catalogs; leave existing global model defaults unchanged."""
import datetime,json,pathlib,shutil
import yaml
USER=pathlib.Path.home()
STAMP=datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
MODEL='qwen3.8-27b'
BASES={'hel':'http://hel.zubron-orfe.ts.net:4000/v1','hel-ip':'http://100.109.167.61:4000/v1'}
def save(path,obj,json_format=True):
    path=path.resolve();path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():shutil.copy2(path,path.with_name(path.name+'.before-hel-'+STAMP))
    path.write_text(json.dumps(obj,indent=2)+'\n' if json_format else yaml.safe_dump(obj,sort_keys=False));path.chmod(0o600)
    print('Updated',path)
def load(path):return json.loads(path.read_text()) if path.exists() else {}
p=USER/'.pi/agent/models.json';d=load(p)
for provider,base in BASES.items():
    d.setdefault('providers',{})[provider]={'baseUrl':base,'api':'openai-completions','apiKey':'$HEL_GATEWAY_API_KEY','authHeader':True,'compat':{'supportsStore':False,'supportsDeveloperRole':False,'supportsReasoningEffort':False,'supportsStrictMode':False,'maxTokensField':'max_tokens'},'models':[{'id':MODEL,'name':'Qwen3.8 27B (hel'+(' IP fallback' if provider=='hel-ip' else '')+')','reasoning':True,'input':['text'],'contextWindow':65536,'maxTokens':32768,'cost':{'input':0,'output':0,'cacheRead':0,'cacheWrite':0}}]}
save(p,d)
p=USER/'.config/opencode/config.json';d=load(p);providers=d.setdefault('provider',{})
# Preserve the previous, unrelated llama-server endpoint under an explicit ID.
if 'hel' in providers and providers['hel'].get('options',{}).get('baseURL') not in BASES.values():
    if 'hel-legacy' in providers:raise SystemExit('hel-legacy already exists; refusing to replace a provider')
    providers['hel-legacy']=providers['hel']
for provider,base in BASES.items():
    providers[provider]={'npm':'@ai-sdk/openai-compatible','name':'hel gateway'+(' (IP fallback)' if provider=='hel-ip' else ''),'options':{'baseURL':base,'apiKey':'{env:HEL_GATEWAY_API_KEY}'},'models':{MODEL:{'name':'Qwen3.8 27B (hel)','reasoning':True,'tool_call':True,'interleaved':{'field':'reasoning_content'},'limit':{'context':65536,'output':32768}}}}
save(p,d)
p=USER/'.omnigent/config.yaml';d=(yaml.safe_load(p.read_text()) if p.exists() else None) or {}
for provider,base in BASES.items():
    d.setdefault('providers',{})[provider]={'kind':'local','openai':{'base_url':base,'api_key_ref':'env:HEL_GATEWAY_API_KEY','wire_api':'chat','models':{'default':MODEL},'context_window':65536,'max_output_tokens':32768,'pricing':{'input_per_million':0,'output_per_million':0,'cache_read_per_million':0,'cache_write_per_million':0}}}
save(p,d,False)
print('Both routes use HEL_GATEWAY_API_KEY; no global defaults changed.')
