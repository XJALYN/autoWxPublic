/**
 * Client-side license verification & activation gate.
 */
(function () {
  const STORAGE_KEY = 'autowechat.activation';
  const CLOCK_SKEW_MS = 60 * 60 * 1000;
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

  function base64UrlDecode(str) {
    const pad = str.length % 4 === 0 ? '' : '='.repeat(4 - (str.length % 4));
    const b64 = str.replace(/-/g, '+').replace(/_/g, '/') + pad;
    const binary = atob(b64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    return bytes;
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

  let cachedPublicKey = null;

  async function importPublicKey() {
    if (cachedPublicKey) return cachedPublicKey;
    const spkiB64 = window.ACTIVATION_PUBLIC_KEY_SPKI_B64;
    if (!spkiB64) {
      throw new Error('未配置公钥，请联系开发者');
    }
    const binary = atob(spkiB64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    cachedPublicKey = await crypto.subtle.importKey(
      'spki',
      bytes,
      { name: 'Ed25519' },
      false,
      ['verify']
    );
    return cachedPublicKey;
  }

  async function verifyCode(code, deviceId, options = {}) {
    const { checkNotExpired = true, now = Date.now() } = options;
    let envelope;
    try {
      envelope = parseActivationCode(code);
    } catch (err) {
      return { ok: false, reason: err.message || '激活码格式无效' };
    }

    const payload = envelope.p;
    if (payload.v !== 1) {
      return { ok: false, reason: '激活码版本不受支持' };
    }
    if (payload.deviceId !== String(deviceId).trim()) {
      return { ok: false, reason: '激活码与当前设备不匹配' };
    }

    const data = new TextEncoder().encode(canonicalStringify(payload));
    const signature = base64UrlDecode(envelope.s);

    try {
      const publicKey = await importPublicKey();
      const valid = await crypto.subtle.verify('Ed25519', publicKey, signature, data);
      if (!valid) {
        return { ok: false, reason: '激活码签名无效' };
      }
    } catch (err) {
      return { ok: false, reason: '激活码验证失败' };
    }

    if (checkNotExpired && now > payload.expiresAt) {
      return { ok: false, reason: '激活码已过期（需在签发后 7 天内激活）' };
    }

    return { ok: true, payload };
  }

  function loadStored() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return null;
      return JSON.parse(raw);
    } catch {
      return null;
    }
  }

  function saveStored(record) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(record));
  }

  function clearStored() {
    localStorage.removeItem(STORAGE_KEY);
  }

  async function verifyStoredLicense(deviceId) {
    const stored = loadStored();
    if (!stored?.code) {
      return { ok: false, reason: '尚未激活' };
    }

    const now = Date.now();
    if (stored.lastVerifiedAt && now + CLOCK_SKEW_MS < stored.lastVerifiedAt) {
      return { ok: false, reason: '系统时间异常，请校准后重试' };
    }

    const result = await verifyCode(stored.code, deviceId, { checkNotExpired: false });
    if (!result.ok) {
      return result;
    }

    const activatedAt = stored.activatedAt || stored.lastVerifiedAt || now;
    if (activatedAt > result.payload.expiresAt) {
      return { ok: false, reason: '激活已超过有效期（需在签发后 7 天内完成激活）' };
    }

    saveStored({
      code: stored.code,
      activatedAt,
      lastVerifiedAt: now,
    });

    return { ok: true, payload: result.payload, activatedAt };
  }

  async function activateWithCode(code, deviceId) {
    const trimmed = String(code || '').trim();
    if (!trimmed) {
      return { ok: false, reason: '请输入激活码' };
    }

    const now = Date.now();
    const stored = loadStored();
    if (stored?.lastVerifiedAt && now + CLOCK_SKEW_MS < stored.lastVerifiedAt) {
      return { ok: false, reason: '系统时间异常，请校准后重试' };
    }

    const result = await verifyCode(trimmed, deviceId, { checkNotExpired: true, now });
    if (!result.ok) return result;

    saveStored({
      code: trimmed,
      activatedAt: now,
      lastVerifiedAt: now,
    });

    return { ok: true, payload: result.payload };
  }

  function getDeviceId() {
    if (window.autowechat?.deviceId) {
      return window.autowechat.deviceId;
    }
    const KEY = 'autowechat.deviceId';
    let id = localStorage.getItem(KEY);
    if (!id) {
      id = crypto.randomUUID().replace(/-/g, '').slice(0, 32);
      localStorage.setItem(KEY, id);
    }
    return id;
  }

  function copyText(text) {
    if (navigator.clipboard?.writeText) {
      return navigator.clipboard.writeText(text);
    }
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
    return Promise.resolve();
  }

  function setStatus(el, message, type) {
    if (!el) return;
    el.textContent = message || '';
    el.className = 'text-sm mt-3 min-h-[1.25rem]';
    if (type === 'error') el.classList.add('text-red-400');
    else if (type === 'success') el.classList.add('text-green-400');
    else el.classList.add('text-gray-400');
  }

  function showApp() {
    document.getElementById('activation-gate')?.classList.add('hidden');
    document.getElementById('app-shell')?.classList.remove('hidden');
    document.dispatchEvent(new CustomEvent('app:activated'));
  }

  function showGate() {
    document.getElementById('activation-gate')?.classList.remove('hidden');
    document.getElementById('app-shell')?.classList.add('hidden');
  }

  async function boot() {
    const gate = document.getElementById('activation-gate');
    const deviceEl = document.getElementById('activation-device-id');
    const inputEl = document.getElementById('activation-code-input');
    const statusEl = document.getElementById('activation-status');
    const submitBtn = document.getElementById('activation-submit');
    const copyBtn = document.getElementById('activation-copy-device');

    const deviceId = getDeviceId();
    if (deviceEl) deviceEl.textContent = deviceId;

    copyBtn?.addEventListener('click', async () => {
      try {
        await copyText(deviceId);
        setStatus(statusEl, '设备 ID 已复制', 'success');
      } catch {
        setStatus(statusEl, '复制失败，请手动选择复制', 'error');
      }
    });

    submitBtn?.addEventListener('click', async () => {
      submitBtn.disabled = true;
      setStatus(statusEl, '正在验证…', 'info');
      const result = await activateWithCode(inputEl?.value, deviceId);
      if (result.ok) {
        setStatus(statusEl, '激活成功', 'success');
        showApp();
      } else {
        setStatus(statusEl, result.reason, 'error');
      }
      submitBtn.disabled = false;
    });

    inputEl?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') submitBtn?.click();
    });

    showGate();
    const check = await verifyStoredLicense(deviceId);
    if (check.ok) {
      showApp();
    } else if (check.reason !== '尚未激活') {
      setStatus(statusEl, check.reason, 'error');
    }
  }

  window.Activation = {
    getDeviceId,
    verifyStoredLicense,
    activateWithCode,
    isActive: () => {
      const gate = document.getElementById('activation-gate');
      return gate?.classList.contains('hidden');
    },
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
