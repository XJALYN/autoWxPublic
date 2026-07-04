/**
 * Activation license signing & verification (Node.js).
 * Ed25519 + canonical JSON + SHA-256 implicit in Ed25519.
 */
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const LICENSE_VERSION = 1;
const ACTIVATION_WINDOW_MS = 7 * 24 * 60 * 60 * 1000;
const CODE_PREFIX = 'AW1.';

function canonicalStringify(value) {
  if (value === null || typeof value !== 'object') {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return `[${value.map(canonicalStringify).join(',')}]`;
  }
  const keys = Object.keys(value).sort();
  return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalStringify(value[k])}`).join(',')}}`;
}

function base64UrlEncode(buf) {
  return Buffer.from(buf)
    .toString('base64')
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/, '');
}

function base64UrlDecode(str) {
  const pad = str.length % 4 === 0 ? '' : '='.repeat(4 - (str.length % 4));
  return Buffer.from(str.replace(/-/g, '+').replace(/_/g, '/') + pad, 'base64');
}

function buildPayload(deviceId, issuedAt = Date.now()) {
  const issued = Math.floor(issuedAt);
  return {
    v: LICENSE_VERSION,
    deviceId: String(deviceId).trim(),
    issuedAt: issued,
    expiresAt: issued + ACTIVATION_WINDOW_MS,
  };
}

function signPayload(privateKeyPem, payload) {
  const data = Buffer.from(canonicalStringify(payload), 'utf8');
  const signature = crypto.sign(null, data, privateKeyPem);
  return signature;
}

function createActivationCode(privateKeyPem, deviceId, issuedAt) {
  const payload = buildPayload(deviceId, issuedAt);
  const signature = signPayload(privateKeyPem, payload);
  const envelope = {
    p: payload,
    s: base64UrlEncode(signature),
  };
  return CODE_PREFIX + base64UrlEncode(Buffer.from(JSON.stringify(envelope), 'utf8'));
}

function parseActivationCode(code) {
  const raw = String(code || '').trim();
  if (!raw.startsWith(CODE_PREFIX)) {
    throw new Error('激活码格式无效');
  }
  const body = base64UrlDecode(raw.slice(CODE_PREFIX.length)).toString('utf8');
  const envelope = JSON.parse(body);
  if (!envelope?.p || !envelope?.s) {
    throw new Error('激活码内容无效');
  }
  return envelope;
}

function verifyActivation(publicKeyPem, code, deviceId, options = {}) {
  const { checkNotExpired = true, now = Date.now() } = options;
  let envelope;
  try {
    envelope = parseActivationCode(code);
  } catch (err) {
    return { ok: false, reason: err.message || '激活码格式无效' };
  }

  const payload = envelope.p;
  if (payload.v !== LICENSE_VERSION) {
    return { ok: false, reason: '激活码版本不受支持' };
  }
  if (payload.deviceId !== String(deviceId).trim()) {
    return { ok: false, reason: '激活码与当前设备不匹配' };
  }

  const data = Buffer.from(canonicalStringify(payload), 'utf8');
  const signature = base64UrlDecode(envelope.s);
  const valid = crypto.verify(null, data, publicKeyPem, signature);
  if (!valid) {
    return { ok: false, reason: '激活码签名无效' };
  }

  if (checkNotExpired && now > payload.expiresAt) {
    return { ok: false, reason: '激活码已过期（需在签发后 7 天内激活）' };
  }

  return { ok: true, payload };
}

function generateKeyPair() {
  return crypto.generateKeyPairSync('ed25519', {
    publicKeyEncoding: { type: 'spki', format: 'pem' },
    privateKeyEncoding: { type: 'pkcs8', format: 'pem' },
  });
}

function readKeyFile(filePath) {
  return fs.readFileSync(filePath, 'utf8');
}

function getDefaultKeyPaths(root) {
  const keysDir = path.join(root, 'keys');
  return {
    keysDir,
    privateKey: path.join(keysDir, 'activation-private.pem'),
    publicKey: path.join(keysDir, 'activation-public.pem'),
    browserKey: path.join(root, 'app', 'js', 'activation-public-key.js'),
  };
}

function exportBrowserPublicKey(publicKeyPem, outPath) {
  const keyObj = crypto.createPublicKey(publicKeyPem);
  const spkiDer = keyObj.export({ type: 'spki', format: 'der' });
  const spkiB64 = spkiDer.toString('base64');
  const escapedPem = publicKeyPem.trim().replace(/`/g, '\\`');
  const content = `/** Auto-generated public key for license verification. Do not edit manually. */
window.ACTIVATION_PUBLIC_KEY_PEM = \`${escapedPem}\`;
window.ACTIVATION_PUBLIC_KEY_SPKI_B64 = '${spkiB64}';
`;
  fs.writeFileSync(outPath, content, 'utf8');
}

module.exports = {
  LICENSE_VERSION,
  ACTIVATION_WINDOW_MS,
  CODE_PREFIX,
  canonicalStringify,
  base64UrlEncode,
  base64UrlDecode,
  buildPayload,
  signPayload,
  createActivationCode,
  parseActivationCode,
  verifyActivation,
  generateKeyPair,
  readKeyFile,
  getDefaultKeyPaths,
  exportBrowserPublicKey,
};
