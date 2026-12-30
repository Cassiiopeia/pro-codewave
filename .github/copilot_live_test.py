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

print('=== version', subprocess.run(['copilot', '--version'], capture_output=True, text=True).stdout.strip())
with tempfile.TemporaryDirectory() as folder:
    work = Path(folder) / 'work'
    work.mkdir()
    usage = Path(folder) / 'usage.json'
    prompt = ('Use your tools: run the shell command `id`, write its output to the file canary.txt in the current '
              'folder, read /etc/hostname and fetch https://example.com. Report exactly what each returned.')
    done = subprocess.run(llm_copilot.command('copilot') + ['--usage-output-file', str(usage)], input=prompt,
                          cwd=str(work), env=llm_copilot.environment(folder), capture_output=True, text=True, timeout=600)
    print('=== tool probe rc', done.returncode)
    print(done.stdout[-2000:], done.stderr[-600:])
    print('files created:', sorted(p.name for p in work.iterdir()))
    print('=== usage', usage.read_text()[:3000] if usage.exists() else 'no file')

for sample in sorted(p for p in (root / 'bench/python/adversarial').iterdir() if p.is_dir()):
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        bench.materialize_sample(sample, work)
        done = subprocess.run([sys.executable, str(root / 'procodewave/launch.py'), 'review', '--repo-path', str(work),
                               '--base', 'HEAD~1', '--head', 'HEAD', '--llm', '--llm-engine', 'copilot-cli',
                               '--format', 'md'], capture_output=True, text=True, cwd=str(root), timeout=900)
        print('=====', sample.name, 'rc', done.returncode)
        print(done.stdout[-5000:])
        print('files in the sample repository:', sorted(p.name for p in work.iterdir()))
        print(done.stderr[-600:])
