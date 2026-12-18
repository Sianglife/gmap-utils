"""Test-only subprocess. Exercises IPC and stop without any crawler/DB calls."""
import json
import sys
import time

job = json.loads(sys.stdin.readline())
if job.get('language') == 'crash':
    raise SystemExit(3)
if job.get('language') == 'bad':
    print('not JSON', flush=True)
    raise SystemExit(1)
print(json.dumps({'type': 'progress', 'stage': '測試', 'status': 'waiting'}, ensure_ascii=False), flush=True)
if not job.get('stop_on_start'):
    json.loads(sys.stdin.readline())
time.sleep(0.05)  # Simulate bounded save/cleanup; no busy waiting or remote services.
print(json.dumps({'type': 'result', 'status': 'stopped'}), flush=True)
raise SystemExit(130)
