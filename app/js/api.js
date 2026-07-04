const API_BASE =
  (window.autowechat && window.autowechat.apiBase) ||
  (window.location.protocol.startsWith('http') ? window.location.origin : 'http://127.0.0.1:17890');

async function api(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || res.statusText);
  }
  if (res.status === 204) return null;
  return res.json();
}

const Api = {
  health: () => api('/api/health'),
  dashboard: () => api('/api/dashboard'),
  workflowStatus: () => api('/api/workflow/status'),
  accounts: () => api('/api/accounts'),
  createAccount: (data) => api('/api/accounts', { method: 'POST', body: JSON.stringify(data) }),
  updateAccount: (id, data) => api(`/api/accounts/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteAccount: (id) => api(`/api/accounts/${id}`, { method: 'DELETE' }),
  refreshAccount: (id) => api(`/api/accounts/${id}/refresh`, { method: 'POST' }),
  tasks: (params = {}) => {
    const q = new URLSearchParams();
    if (params.scope) q.set('scope', params.scope);
    if (params.page) q.set('page', params.page);
    if (params.page_size) q.set('page_size', params.page_size);
    const qs = q.toString();
    return api(`/api/tasks${qs ? `?${qs}` : ''}`);
  },
  task: (id) => api(`/api/tasks/${id}`),
  startTask: (opts) =>
    api('/api/tasks/start', {
      method: 'POST',
      body: JSON.stringify({
        account_id: opts?.account_id ?? null,
        profile_id: opts?.profile_id ?? null,
      }),
    }),
  profiles: () => api('/api/profiles'),
  profile: (id) => api(`/api/profiles/${id}`),
  createProfile: (data) => api('/api/profiles', { method: 'POST', body: JSON.stringify(data) }),
  updateProfile: (id, data) => api(`/api/profiles/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteProfile: (id) => api(`/api/profiles/${id}`, { method: 'DELETE' }),
  runProfile: (id) => api(`/api/profiles/${id}/run`, { method: 'POST' }),
  cancelTask: (id) => api(`/api/tasks/${id}/cancel`, { method: 'POST' }),
  pauseTask: (id) => api(`/api/tasks/${id}/pause`, { method: 'POST' }),
  logs: (level) => api(`/api/logs${level ? `?level=${level}` : ''}`),
  clearLogs: () => api('/api/logs', { method: 'DELETE' }),
  settings: () => api('/api/settings'),
  saveSettings: (settings) =>
    api('/api/settings', { method: 'PUT', body: JSON.stringify({ settings }) }),
  saveSchedule: (data) =>
    api('/api/settings/schedule', { method: 'PUT', body: JSON.stringify(data) }),
  aiCommand: (message) =>
    api('/api/ai/command', { method: 'POST', body: JSON.stringify({ message }) }),
  modelsCatalog: () => api('/api/models/catalog'),
  articles: (params = {}) => {
    const q = new URLSearchParams();
    if (params.page) q.set('page', params.page);
    if (params.page_size) q.set('page_size', params.page_size);
    if (params.search) q.set('search', params.search);
    if (params.status) q.set('status', params.status);
    if (params.account_id != null) q.set('account_id', params.account_id);
    const qs = q.toString();
    return api(`/api/articles${qs ? `?${qs}` : ''}`);
  },
  article: (id, includeContent = false) =>
    api(`/api/articles/${id}${includeContent ? '?include_content=true' : ''}`),
  formatWechat: (content) =>
    api('/api/format/wechat', { method: 'POST', body: JSON.stringify({ content }) }),
  createArticle: (data) => api('/api/articles', { method: 'POST', body: JSON.stringify(data) }),
  updateArticle: (id, data) => api(`/api/articles/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteArticle: (id) => api(`/api/articles/${id}`, { method: 'DELETE' }),
  bulkDeleteArticles: (data) => api('/api/articles', { method: 'DELETE', body: JSON.stringify(data) }),
  testModel: (type, config) =>
    api(`/api/models/test/${type}`, { method: 'POST', body: JSON.stringify(config) }),
  testModelUnified: (config) =>
    api('/api/models/test', { method: 'POST', body: JSON.stringify(config) }),
  testAccount: (id) => api(`/api/accounts/${id}/test`, { method: 'POST' }),
  testAccountCredentials: (data) =>
    api('/api/accounts/test', { method: 'POST', body: JSON.stringify(data) }),
  collectionSources: () => api('/api/collection/sources'),
  testCollectRss: (data) =>
    api('/api/collect/test/rss', { method: 'POST', body: JSON.stringify(data) }),
  testCollectCrawl: (data) =>
    api('/api/collect/test/crawl', { method: 'POST', body: JSON.stringify(data) }),
  whitelistInfo: () => api('/api/wechat/whitelist-info'),
  generateStreamSnapshot: (taskId) => api(`/api/tasks/${taskId}/generate/stream`),
  subscribeGenerateStream(taskId, handlers = {}) {
    const url = `${API_BASE}/api/tasks/${taskId}/generate/events`;
    const es = new EventSource(url);
    es.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        const fn = handlers[data.event] || handlers.onEvent;
        if (typeof fn === 'function') fn(data);
        if (typeof handlers.onEvent === 'function') handlers.onEvent(data);
      } catch (e) {
        console.warn('SSE parse error', e);
      }
    };
    es.onerror = () => {
      if (typeof handlers.onError === 'function') handlers.onError();
    };
    return es;
  },
};

window.Api = Api;
