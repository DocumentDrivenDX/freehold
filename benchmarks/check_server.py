#!/usr/bin/env python3
"""Exercise local API generation and a harmless tool round trip."""
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'benchmarks/results'
MTP = '--mtp' in sys.argv
QWEN = '--qwen' in sys.argv
MODEL_ALIAS = 'qwen3.8-flash-next-chat' if QWEN else 'glm-5.3-flash-chat'
MODEL_FILE = 'gguf/Qwen3.8-Flash-Next-Q4.gguf' if QWEN else 'gguf/GLM-5.3-Flash-Q2.gguf'
if QWEN:
    OUT = OUT / 'api-qwen'
    OUT.mkdir(exist_ok=True)
if MTP:
    OUT = OUT / 'api-mtp'
OUT.mkdir(exist_ok=True)
BASE = 'http://127.0.0.1:18080'


def request(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers={'Content-Type': 'application/json'})
    start = time.monotonic()
    with urllib.request.urlopen(req, timeout=180) as response:
        result = json.load(response)
    return {'seconds': time.monotonic() - start, 'response': result}


def stream_benchmark(index):
    body = {'model': MODEL_ALIAS, 'temperature': 0, 'max_tokens': 512,
            'stream': True, 'stream_options': {'include_usage': True},
            'messages': [{'role': 'user', 'content': (ROOT / 'benchmarks/coding-prompt.txt').read_text()}]}
    req = urllib.request.Request(BASE + '/v1/chat/completions', data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    started = time.monotonic()
    first_content = None
    chunks = []
    usage = None
    with urllib.request.urlopen(req, timeout=180) as response:
        for raw in response:
            line = raw.decode().strip()
            if not line.startswith('data: '):
                continue
            if line == 'data: [DONE]':
                break
            chunk = json.loads(line[6:])
            chunks.append(chunk)
            if chunk.get('usage'):
                usage = chunk['usage']
            if first_content is None and any(c.get('delta', {}).get('content') for c in chunk.get('choices', [])):
                first_content = time.monotonic()
    finished = time.monotonic()
    (OUT / f'api-stream-{index}.json').write_text(json.dumps(chunks, indent=2) + '\n')
    count = (usage or {}).get('completion_tokens', 0)
    return {'ttft_seconds': None if first_content is None else first_content - started,
            'total_seconds': finished - started, 'usage': usage,
            'observed_decode_tps': ((count - 1) / (finished - first_content))
                if first_content is not None and count > 1 else None}


def main():
    records = {}
    with (OUT / 'server.log').open('w') as log:
        server = subprocess.Popen([
            './ds4-server', '-m', MODEL_FILE, '--metal',
            '--ctx', '32768', '--port', '18080',
            '--kv-disk-dir', str(ROOT / ('.cache/kv-qwen38-benchmark' if QWEN else '.cache/kv-glm53-benchmark')),
            '--kv-disk-space-mb', '1024'] + (['--mtp'] if MTP else []), cwd=ROOT / 'ds4', stdout=log, stderr=log)
        try:
            for _ in range(180):
                if server.poll() is not None:
                    raise RuntimeError('Server exited during startup')
                try:
                    records['models'] = request('/v1/models')
                    break
                except OSError:
                    time.sleep(1)
            else:
                raise RuntimeError('Server did not become ready')
            common = {'model': MODEL_ALIAS, 'temperature': 0, 'max_tokens': 128}
            messages = [{'role': 'user', 'content': 'Call add_numbers with a=19 and b=23. Use the tool before answering.'}]
            tools = [{'type': 'function', 'function': {'name': 'add_numbers',
                      'description': 'Add two integers.', 'parameters': {'type': 'object',
                      'properties': {'a': {'type': 'integer'}, 'b': {'type': 'integer'}},
                      'required': ['a', 'b']}}}]
            records['tool_call'] = request('/v1/chat/completions', {**common, 'messages': messages, 'tools': tools})
            assistant = records['tool_call']['response']['choices'][0]['message']
            calls = assistant.get('tool_calls', [])
            if len(calls) != 1 or calls[0]['function']['name'] != 'add_numbers':
                raise RuntimeError('Expected one add_numbers tool call')
            args = json.loads(calls[0]['function']['arguments'])
            if args != {'a': 19, 'b': 23}:
                raise RuntimeError(f'Incorrect tool arguments: {args}')
            messages += [assistant, {'role': 'tool', 'tool_call_id': calls[0]['id'], 'content': '42'}]
            records['tool_result'] = request('/v1/chat/completions', {**common, 'messages': messages, 'tools': tools})
            answer = records['tool_result']['response']['choices'][0]['message'].get('content', '')
            if '42' not in (answer or ''):
                raise RuntimeError('Tool-result answer did not contain 42')
            records['passed'] = True
            records['streaming_benchmarks'] = [stream_benchmark(i) for i in range(1, 4)]
        except Exception as error:
            records['passed'] = False
            records['error'] = str(error)
        finally:
            server.terminate()
            try:
                server.wait(timeout=30)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
            (OUT / 'server-check.json').write_text(json.dumps(records, indent=2) + '\n')
    print(json.dumps({'server_check_passed': records.get('passed'), 'error': records.get('error')}))
    if not records.get('passed'):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
