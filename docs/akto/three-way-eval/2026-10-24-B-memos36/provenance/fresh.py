"""Recreate ScopeWeaver + its Postgres from scratch so no task, finding or memory carries over."""
import json, shutil, subprocess, time
from pathlib import Path
import sw
HERE = Path(__file__).parent
PROFILE = {'name': 'B qwen3.5:4b-q4_K_M', 'format': 'ollama', 'base_url': 'http://ollama.internal:11434', 'model': 'qwen3.5:4b-q4_K_M',
           'context_window_k': 32, 'thinking_type': 'disabled', 'max_tokens': 4096, 'llm_max_concurrent': 1, 'streaming': True, 'is_default': True}
SETTINGS = {'llm_record': True, 'traffic_capture': True}
def dc(*a):
    subprocess.run(['docker', 'compose', *a], cwd=HERE, check=True, capture_output=True)
def fresh():
    dc('rm', '-sfv', 'scopeweaver', 'postgres')
    shutil.rmtree(HERE / 'data', ignore_errors=True); (HERE / 'data').mkdir()
    (HERE / 'private/sw-admin.json').unlink(missing_ok=True)
    dc('up', '-d', 'postgres', 'scopeweaver', 'ui-relay')
    for _ in range(90):
        try:
            if sw.call('GET', '/api/auth/status')[0] == 200: break
        except Exception: pass
        time.sleep(2)
    t = sw.token()
    s, b = sw.call('POST', '/api/llm/profiles', PROFILE, t); assert s == 200, (s, b)
    s, b = sw.call('POST', '/api/llm/profiles/active', {'id': b['id']}, t); assert s == 200, (s, b)
    s, b = sw.call('PUT', '/api/settings', SETTINGS, t); assert s == 200, (s, b)
    s, b = sw.call('GET', '/api/tasks', None, t)
    n = len(b if isinstance(b, list) else b.get('tasks', []))
    assert n == 0, ('instance not empty', n)
if __name__ == '__main__':
    fresh(); print('fresh ok')
