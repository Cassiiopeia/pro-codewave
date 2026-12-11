#!/usr/bin/env node
'use strict';
const { spawnSync } = require('child_process');
const path = require('path');

const root = path.resolve(__dirname, '..');
const args = process.argv.slice(2);
const candidates = process.platform === 'win32'
  ? [['python', []], ['py', ['-3']], ['python3', []]]
  : [['python3', []], ['python', []]];

const env = Object.assign({}, process.env);
env.PYTHONPATH = env.PYTHONPATH ? root + path.delimiter + env.PYTHONPATH : root;
env.PYTHONUTF8 = env.PYTHONUTF8 || '1';

for (const [cmd, pre] of candidates) {
  const probe = spawnSync(cmd, [...pre, '-c', 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)'], { stdio: 'ignore' });
  if (probe.error || probe.status !== 0) continue;
  const r = spawnSync(cmd, [...pre, '-m', 'procodewave', ...args], { stdio: 'inherit', env });
  if (r.error) { console.error('[procodewave] ' + r.error.message); process.exit(1); }
  process.exit(r.status === null ? 1 : r.status);
}
console.error('[procodewave] Python 3.8+ 를 찾을 수 없습니다. python3 / python / py -3 중 하나를 설치하세요.');
console.error('  내부망: 패키지 미러에서 Python 설치 후 다시 실행하세요. 외부망: https://www.python.org/downloads/');
process.exit(127);
