#!/usr/bin/env node
/** Ensures Python venv exists after npm install */
const { execSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const venv = path.join(ROOT, '.venv');
const python =
  process.platform === 'win32'
    ? path.join(venv, 'Scripts', 'python.exe')
    : path.join(venv, 'bin', 'python3');

try {
  if (!fs.existsSync(python)) {
    execSync('python3 -m venv .venv', { cwd: ROOT, stdio: 'inherit' });
  }
  execSync(`${python} -m pip install -q -r backend/requirements.txt`, {
    cwd: ROOT,
    stdio: 'inherit',
  });
  console.log('Python backend dependencies ready.');
} catch (e) {
  console.warn('Python setup skipped:', e.message);
}
