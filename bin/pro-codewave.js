#!/usr/bin/env node
'use strict';
const { spawnSync } = require('child_process');
const path = require('path');
const fs = require('fs');

const root = path.resolve(__dirname, '..');
const args = process.argv.slice(2);
// Windows finds python.exe of the current (scanned) folder first, so pick it from PATH here
function resolve(name) {
  if (process.platform !== 'win32') return name;
  for (const dir of (process.env.PATH || '').split(path.delimiter)) {
    if (!path.isAbsolute(dir) || path.resolve(dir) === process.cwd()) continue;
    const full = path.join(dir, name + '.exe');
    if (fs.existsSync(full)) return full;
  }
  return null;
}

const launcher = path.join(root, 'procodewave', 'launch.py');
const candidates = process.platform === 'win32'
  ? [['python', []], ['py', ['-3']], ['python3', []]]
  : [['python3', []], ['python', []]];

const env = Object.assign({}, process.env);
// empty and relative entries point into the scanned folder
env.PYTHONPATH = [root, ...(env.PYTHONPATH || '').split(path.delimiter).filter(path.isAbsolute)].join(path.delimiter);
env.PYTHONUTF8 = env.PYTHONUTF8 || '1';

for (const [name, pre] of candidates) {
  const cmd = resolve(name);
  if (!cmd) continue;
  const probe = spawnSync(cmd, [...pre, '-I', '-c', 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'], { stdio: 'ignore' });
  if (probe.error || probe.status !== 0) continue;
  const r = spawnSync(cmd, [...pre, launcher, ...args], { stdio: 'inherit', env });
  if (r.error) { console.error('[procodewave] ' + r.error.message); process.exit(1); }
  process.exit(r.status === null ? 1 : r.status);
}
console.error('[procodewave] Python 3.9+ not found. Install one of python3 / python / py -3.');
console.error('  Offline network: install Python from your package mirror and run again. Online: https://www.python.org/downloads/');
process.exit(127);
