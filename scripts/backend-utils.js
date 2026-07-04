const { execSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const http = require('http');

function syncModelCatalog(root) {
  const src = path.join(root, 'backend', 'data', 'model_catalog.json');
  const dst = path.join(root, 'app', 'data', 'model_catalog.json');
  if (!fs.existsSync(src)) return;
  fs.mkdirSync(path.dirname(dst), { recursive: true });
  fs.copyFileSync(src, dst);
}

function getListenerPids(port) {
  try {
    return execSync(`lsof -tiTCP:${port} -sTCP:LISTEN`, { encoding: 'utf8' })
      .trim()
      .split('\n')
      .filter(Boolean)
      .map(Number);
  } catch {
    return [];
  }
}

function probe(url) {
  return new Promise((resolve) => {
    const req = http.get(url, (res) => {
      res.resume();
      resolve(res.statusCode);
    });
    req.on('error', () => resolve(0));
    req.setTimeout(1500, () => {
      req.destroy();
      resolve(0);
    });
  });
}

async function ensureFreshBackend(port, host = '127.0.0.1') {
  const healthUrl = `http://${host}:${port}/api/health`;
  const healthCode = await probe(healthUrl);
  if (healthCode === 200) return;

  const pids = getListenerPids(port);
  if (!pids.length) return;

  const catalogCode = await probe(`http://${host}:${port}/api/models/catalog`);
  const profilesCode = await probe(`http://${host}:${port}/api/profiles`);
  if (catalogCode === 200 && profilesCode === 200) return;

  console.warn(
    `Port ${port} is in use but backend API is stale (catalog=${catalogCode || 'error'}, profiles=${profilesCode || 'error'}). Restarting backend...`
  );
  pids.forEach((pid) => {
    try {
      process.kill(pid, 'SIGTERM');
    } catch (_) {
      /* already exited */
    }
  });
  await new Promise((r) => setTimeout(r, 500));
}

async function isBackendHealthy(port, host = '127.0.0.1') {
  return (await probe(`http://${host}:${port}/api/health`)) === 200;
}

module.exports = { syncModelCatalog, ensureFreshBackend, isBackendHealthy, getListenerPids, probe };
