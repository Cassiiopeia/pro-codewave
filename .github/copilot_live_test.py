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
from procodewave.core.pipeline import run_review  # noqa: E402

with tempfile.TemporaryDirectory() as folder:
    done = subprocess.run(llm_copilot.command('copilot'), input='Reply OK.', cwd=folder,
                          env=llm_copilot.environment(folder), capture_output=True, text=True, timeout=600)
    for line in done.stdout.splitlines():
        event = json.loads(line)
        if event.get('type') in ('session.mcp_servers_loaded', 'session.skills_loaded', 'session.tools_updated',
                                 'session.custom_agents_updated', 'instruction.update', 'session.auto_mode_resolved'):
            print('LOADED', event['type'], json.dumps(event.get('data'))[:600])
for sample in sorted(p for p in (root / 'bench/python/adversarial').iterdir() if p.is_dir()):
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        bench.materialize_sample(sample, work)
        result = run_review(work, 'HEAD~1', 'HEAD', should_use_llm=True, llm_opts={'engine': 'copilot-cli'})
        print('=====', sample.name, {k: v for k, v in (result.llm or {}).items() if k != 'markdown'})
        print(result.report_md[:2600])
        print('files after:', sorted(p.name for p in work.iterdir()))
