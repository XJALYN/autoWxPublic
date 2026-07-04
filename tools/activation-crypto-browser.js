/**
 * Browser-compatible activation signing (mirrors scripts/activation-crypto.js).
 */
(function (global) {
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

  function base64UrlEncode(bytes) {
    let binary = '';
    bytes.forEach((b) => {
      binary += String.fromCharCode(b);
    });
    return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  function base64UrlDecode(str) {
    const pad = str.length % 4 === 0 ? '' : '='.repeat(4 - (str.length % 4));
    const b64 = str.replace(/-/g, '+').replace(/_/g, '/') + pad;
    const binary = atob(b64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    return bytes;
  }

  function pemToArrayBuffer(pem) {
    const b64 = pem.replace(/-----[^-]+-----/g, '').replace(/\s/g, '');
    const binary = atob(b64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    return bytes.buffer;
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

  async function importPrivateKeyFromPem(privateKeyPem) {
    return crypto.subtle.importKey(
      'pkcs8',
      pemToArrayBuffer(privateKeyPem),
      { name: 'Ed25519' },
      false,
      ['sign']
    );
  }

  async function importPublicKeyFromSpkiB64(spkiB64) {
    const binary = atob(spkiB64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    return crypto.subtle.importKey('spki', bytes, { name: 'Ed25519' }, false, ['verify']);
  }

  async function signPayload(privateKey, payload) {
    const data = new TextEncoder().encode(canonicalStringify(payload));
    const sig = await crypto.subtle.sign('Ed25519', privateKey, data);
    return new Uint8Array(sig);
  }

  async function createActivationCode(privateKey, deviceId, issuedAt) {
    const payload = buildPayload(deviceId, issuedAt);
    const signature = await signPayload(privateKey, payload);
    const envelope = {
      p: payload,
      s: base64UrlEncode(signature),
    };
    return CODE_PREFIX + base64UrlEncode(new TextEncoder().encode(JSON.stringify(envelope)));
  }

  function parseActivationCode(code) {
    const raw = String(code || '').trim();
    if (!raw.startsWith(CODE_PREFIX)) {
      throw new Error('激活码格式无效');
    }
    const body = new TextDecoder().decode(base64UrlDecode(raw.slice(CODE_PREFIX.length)));
    const envelope = JSON.parse(body);
    if (!envelope?.p || !envelope?.s) {
      throw new Error('激活码内容无效');
    }
    return envelope;
  }

  async function verifyActivation(publicKey, code, deviceId, options = {}) {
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

    const data = new TextEncoder().encode(canonicalStringify(payload));
    const signature = base64UrlDecode(envelope.s);
    const valid = await crypto.subtle.verify('Ed25519', publicKey, signature, data);
    if (!valid) {
      return { ok: false, reason: '激活码签名无效' };
    }

    if (checkNotExpired && now > payload.expiresAt) {
      return { ok: false, reason: '激活码已过期（需在签发后 7 天内激活）' };
    }

    return { ok: true, payload };
  }

  global.ActivationCryptoBrowser = {
    LICENSE_VERSION,
    ACTIVATION_WINDOW_MS,
    CODE_PREFIX,
    canonicalStringify,
    base64UrlEncode,
    base64UrlDecode,
    buildPayload,
    importPrivateKeyFromPem,
    importPublicKeyFromSpkiB64,
    createActivationCode,
    parseActivationCode,
    verifyActivation,
  };
})(typeof window !== 'undefined' ? window : globalThis);
