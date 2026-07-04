const { contextBridge } = require('electron');
const crypto = require('crypto');
const os = require('os');

function getStableDeviceId() {
  const parts = [
    os.hostname(),
    os.platform(),
    os.arch(),
    os.cpus().map((c) => c.model).join(','),
    String(os.totalmem()),
  ];
  return crypto.createHash('sha256').update(parts.join('|')).digest('hex').slice(0, 32);
}

contextBridge.exposeInMainWorld('autowechat', {
  platform: process.platform,
  apiBase: `http://${process.env.AUTOWECHAT_API_HOST || '127.0.0.1'}:${process.env.AUTOWECHAT_API_PORT || '17890'}`,
  deviceId: getStableDeviceId(),
});
