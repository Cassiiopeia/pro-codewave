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

from procodewave import llm_cli  # noqa: E402
from procodewave.core.pipeline import run_review  # noqa: E402

real_run = llm_cli._run


def shown(args, prompt, cwd):
    print('=== prompt chars', len(prompt))
    try:
        out = real_run(args, prompt, cwd)
    except Exception as error:
        print('=== raised', type(error).__name__, error, getattr(error, 'error_output', '')[-600:])
        raise
    print('=== raw output', len(out), 'chars')
    print(out[:4000])
    return out


llm_cli._run = shown
for sample in sorted(p for p in (root / 'bench/python/adversarial').iterdir() if p.is_dir())[:1]:
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        bench.materialize_sample(sample, work)
        result = run_review(work, 'HEAD~1', 'HEAD', should_use_llm=True, llm_opts={'engine': 'copilot-cli'})
        print('=====', sample.name, result.llm and {k: v for k, v in result.llm.items() if k != 'markdown'})
        print((result.llm or {}).get('markdown', '')[:1500])
