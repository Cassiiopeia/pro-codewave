"""Test branch only: what the real Copilot CLI does with our command (#128)"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / 'bench'))
import run as bench  # noqa: E402
from procodewave import llm_copilot  # noqa: E402

import json  # noqa: E402

with tempfile.TemporaryDirectory() as folder:
    prompt = ('Reply with exactly this markdown and nothing else:\n## 1. Title\n- **bold** `code`\n\n```python\nx = 1\n```')
    done = subprocess.run(llm_copilot.command('copilot') + ['--output-format', 'json'], input=prompt, cwd=folder,
                          env=llm_copilot.environment(folder), capture_output=True, text=True, timeout=600)
    print('=== json rc', done.returncode)
    for line in done.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            print('NOTJSON', line[:200])
            continue
        kind = event.get('type')
        if kind in ('assistant.message', 'result') or 'error' in str(kind):
            data = event.get('data') or event
            print('EVENT', kind, json.dumps({k: (v if k in ('content', 'exitCode', 'toolRequests', 'message', 'usage', 'phase') else '..') for k, v in data.items()})[:900])
        else:
            print('TYPE', kind)
