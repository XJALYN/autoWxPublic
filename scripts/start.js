#!/usr/bin/env node
const { spawn, execSync } = require('child_process');
const path = require('path');
const fs = require('fs');

const ROOT = path.join(__dirname, '..');
const isDev = process.argv.includes('--dev');
const { syncModelCatalog, ensureFreshBackend, isBackendHealthy } = require('./backend-utils');

function run(cmd, args, opts = {}) {
  return spawn(cmd, args, { stdio: 'inherit', cwd: ROOT, ...opts });
}

function ensureVenv() {
  const venvDir = path.join(ROOT, '.venv');
  const python =
    process.platform === 'win32'
      ? path.join(venvDir, 'Scripts', 'python.exe')
      : path.join(venvDir, 'bin', 'python3');

  if (!fs.existsSync(python)) {
    console.log('Creating Python venv...');
    execSync('python3 -m venv .venv', { cwd: ROOT, stdio: 'inherit' });
    execSync(`${python} -m pip install -r backend/requirements.txt`, {
      cwd: ROOT,
      stdio: 'inherit',
    });
  }
  return python;
}

async function main() {
  const electronPath = path.join(ROOT, 'node_modules', 'electron');
  if (!fs.existsSync(electronPath)) {
    console.log('Electron 未检测到，将使用浏览器模式启动（跳过 npm install 以避免下载超时）。');
  }

  const apiPort = Number(process.env.AUTOWECHAT_API_PORT || 17890);
  const apiHost = process.env.AUTOWECHAT_API_HOST || '127.0.0.1';

  syncModelCatalog(ROOT);
  await ensureFreshBackend(apiPort, apiHost);

  const python = ensureVenv();
  const env = {
    ...process.env,
    AUTOWECHAT_DATA_DIR: path.join(ROOT, 'data'),
    AUTOWECHAT_API_PORT: String(apiPort),
    PYTHONPATH: ROOT,
  };

  let backend = null;
  if (await isBackendHealthy(apiPort, apiHost)) {
    console.log(`Backend already running on http://${apiHost}:${apiPort}, reusing existing instance.`);
  } else {
    backend = run(python, ['-m', 'backend.main'], { env });
  }

  const waitOn = () =>
    new Promise((resolve, reject) => {
      const http = require('http');
      let n = 0;
      const tick = () => {
        const req = http.get(`http://${apiHost}:${apiPort}/api/health`, (res) => {
          res.resume();
          if (res.statusCode === 200) resolve();
          else setTimeout(tick, 200);
        });
        req.on('error', () => {
          n += 1;
          if (n > 60) reject(new Error('Backend timeout'));
          else setTimeout(tick, 200);
        });
      };
      tick();
    });

  waitOn()
    .then(() => {
      const electronPath = path.join(ROOT, 'node_modules', 'electron');
      const hasElectron = fs.existsSync(electronPath);

      if (isDev || !hasElectron) {
        if (!hasElectron) {
          console.warn('Electron 未安装（多为网络超时），已切换浏览器模式。');
          console.warn('网络恢复后执行: npm install');
        }
        const url = `http://${apiHost}:${apiPort}/`;
        console.log(`Backend ready. Open ${url}`);
        try {
          const openCmd =
            process.platform === 'darwin' ? 'open' : process.platform === 'win32' ? 'start' : 'xdg-open';
          spawn(openCmd, [url], { stdio: 'ignore', detached: true }).unref();
        } catch (_) {
          /* user can open manually */
        }
        console.log('Press Ctrl+C to stop backend.');
        return;
      }

      const electron = require('electron');
      const child = run(electron, ['.'], { env });
      child.on('exit', () => {
        backend?.kill();
        process.exit(0);
      });
    })
    .catch((err) => {
      console.error(err);
      backend?.kill();
      process.exit(1);
    });

  process.on('SIGINT', () => {
    backend?.kill();
    process.exit(0);
  });
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
