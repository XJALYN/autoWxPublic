const { app, BrowserWindow, shell } = require('electron');
const path = require('path');
const fs = require('fs');
const { spawn } = require('child_process');
const http = require('http');

const API_PORT = process.env.AUTOWECHAT_API_PORT || '17890';
const API_HOST = process.env.AUTOWECHAT_API_HOST || '127.0.0.1';
const ROOT = path.join(__dirname, '..');
const { syncModelCatalog, ensureFreshBackend, isBackendHealthy } = require('../scripts/backend-utils');
let pythonProcess = null;
let mainWindow = null;

function getAppIconPath() {
  const iconDir = path.join(ROOT, 'build', 'icons');
  if (process.platform === 'win32') {
    const ico = path.join(iconDir, 'icon.ico');
    if (fs.existsSync(ico)) return ico;
  }
  const png = path.join(iconDir, 'icon.png');
  if (fs.existsSync(png)) return png;
  return undefined;
}

function getPythonCommand() {
  const venvPython =
    process.platform === 'win32'
      ? path.join(ROOT, '.venv', 'Scripts', 'python.exe')
      : path.join(ROOT, '.venv', 'bin', 'python3');
  if (fs.existsSync(venvPython)) return venvPython;
  return process.platform === 'win32' ? 'python' : 'python3';
}

function startBackend() {
  return new Promise(async (resolve, reject) => {
    syncModelCatalog(ROOT);
    try {
      await ensureFreshBackend(Number(API_PORT), API_HOST);
    } catch (err) {
      reject(err);
      return;
    }

    if (await isBackendHealthy(Number(API_PORT), API_HOST)) {
      resolve();
      return;
    }

    const env = {
      ...process.env,
      AUTOWECHAT_DATA_DIR: path.join(ROOT, 'data'),
      AUTOWECHAT_API_PORT: API_PORT,
      PYTHONPATH: ROOT,
    };

    pythonProcess = spawn(getPythonCommand(), ['-m', 'backend.main'], {
      cwd: ROOT,
      env,
      stdio: ['ignore', 'pipe', 'pipe'],
    });

    pythonProcess.stdout.on('data', (d) => {
      if (process.env.AUTOWECHAT_DEBUG) process.stdout.write(d);
    });
    pythonProcess.stderr.on('data', (d) => {
      if (process.env.AUTOWECHAT_DEBUG) process.stderr.write(d);
    });
    pythonProcess.on('error', reject);

    waitForBackend(40, 250).then(resolve).catch(reject);
  });
}

function waitForBackend(retries, delayMs) {
  return new Promise((resolve, reject) => {
    let attempts = 0;
    const check = () => {
      const req = http.get(`http://${API_HOST}:${API_PORT}/api/health`, (res) => {
        res.resume();
        if (res.statusCode === 200) resolve();
        else retry();
      });
      req.on('error', retry);
      req.setTimeout(1000, () => {
        req.destroy();
        retry();
      });
    };
    const retry = () => {
      attempts += 1;
      if (attempts >= retries) reject(new Error('Backend failed to start'));
      else setTimeout(check, delayMs);
    };
    check();
  });
}

function createWindow() {
  const iconPath = getAppIconPath();
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 840,
    minWidth: 960,
    minHeight: 640,
    backgroundColor: '#0e0e10',
    titleBarStyle: process.platform === 'darwin' ? 'hiddenInset' : 'default',
    ...(iconPath ? { icon: iconPath } : {}),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.loadURL(`http://${API_HOST}:${API_PORT}/`);
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });
}

function stopBackend() {
  if (pythonProcess && !pythonProcess.killed) {
    pythonProcess.kill('SIGTERM');
    pythonProcess = null;
  }
}

app.whenReady().then(async () => {
  try {
    const iconPath = getAppIconPath();
    if (process.platform === 'darwin' && iconPath) {
      app.dock.setIcon(iconPath);
    }
    await startBackend();
    createWindow();
  } catch (err) {
    console.error('Failed to start:', err.message);
    app.quit();
  }
});

app.on('window-all-closed', () => {
  stopBackend();
  if (process.platform !== 'darwin') app.quit();
});

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0) createWindow();
});

app.on('before-quit', stopBackend);

process.on('exit', stopBackend);
