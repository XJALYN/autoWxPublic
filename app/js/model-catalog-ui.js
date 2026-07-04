/**
 * Model catalog UI — provider/model cascade from GET /api/models/catalog
 */
(function () {
  let catalog = null;

  const CATEGORY_MAP = { text: 'text', reason: 'reasoning', image: 'image' };

  const EMPTY_CATALOG = {
    text: { cloud: [], local: [] },
    reasoning: { cloud: [], local: [] },
    image: { cloud: [], local: [] },
  };

  function apiBase() {
    return (
      (window.autowechat && window.autowechat.apiBase) ||
      (window.location.protocol.startsWith('http') ? window.location.origin : 'http://127.0.0.1:17890')
    );
  }

  function root(modelType) {
    return document.getElementById(`model-${modelType}`);
  }

  function fieldsEl(modelType, env) {
    return root(modelType)?.querySelector(`.${modelType}-${env}-fields`);
  }

  function fieldSelect(modelType, env, name) {
    return fieldsEl(modelType, env)?.querySelector(`[data-field="${name}"]`);
  }

  function getCategory(modelType) {
    return CATEGORY_MAP[modelType] || modelType;
  }

  function fillSelect(select, options, selectedValue) {
    if (!select) return;
    select.innerHTML = '';
    options.forEach((opt) => {
      const el = document.createElement('option');
      el.value = opt.value;
      el.textContent = opt.label;
      select.appendChild(el);
    });
    if (selectedValue && [...select.options].some((o) => o.value === selectedValue)) {
      select.value = selectedValue;
    } else if (select.options.length) {
      select.selectedIndex = 0;
    }
  }

  function ensureModelDatalist(input, modelType, env) {
    if (!input) return null;
    let datalistId = input.getAttribute('list');
    if (!datalistId) {
      datalistId = `model-suggestions-${modelType}-${env}`;
      input.setAttribute('list', datalistId);
    }
    let datalist = document.getElementById(datalistId);
    if (!datalist) {
      datalist = document.createElement('datalist');
      datalist.id = datalistId;
      input.insertAdjacentElement('afterend', datalist);
    }
    return datalist;
  }

  function fillModelInput(input, modelType, env, options, selectedValue) {
    if (!input) return;
    const datalist = ensureModelDatalist(input, modelType, env);
    if (datalist) {
      datalist.innerHTML = '';
      options.forEach((opt) => {
        const el = document.createElement('option');
        el.value = opt.value;
        if (opt.label && opt.label !== opt.value) {
          el.label = opt.label;
        }
        datalist.appendChild(el);
      });
    }
    if (selectedValue) {
      input.value = selectedValue;
    } else if (!input.value.trim() && options.length) {
      input.value = options[0].value;
    }
  }

  function providerOptions(providers) {
    return (providers || []).map((p) => ({ value: p.id, label: p.name }));
  }

  function modelOptionsForProvider(providers, providerId) {
    const provider = (providers || []).find((p) => p.id === providerId);
    if (!provider) return [];
    return (provider.models || []).map((m) => ({
      value: m.id,
      label: m.name || m.id,
    }));
  }

  function defaultUrlForProvider(providers, providerId) {
    const provider = (providers || []).find((p) => p.id === providerId);
    return provider?.default_url || '';
  }

  function resolveProviderId(modelType, env, value) {
    if (!value) return '';
    const section = catalog?.[getCategory(modelType)]?.[env] || [];
    const byId = section.find((p) => p.id === value);
    if (byId) return byId.id;
    const byName = section.find((p) => p.name === value || p.name.toLowerCase() === value.toLowerCase());
    return byName?.id || value;
  }

  function getEnv(modelType) {
    const r = root(modelType);
    if (!r) return 'local';
    const active = [...r.querySelectorAll('.model-env-btn')].find(
      (btn) => btn.classList.contains('text-white') && !btn.classList.contains('text-gray-400')
    );
    return active?.dataset.env || 'local';
  }

  function populateProviders(modelType, env, selected) {
    const section = catalog?.[getCategory(modelType)]?.[env] || [];
    const select = fieldSelect(modelType, env, 'provider');
    const resolved = resolveProviderId(modelType, env, selected);
    fillSelect(select, providerOptions(section), resolved);
    return select?.value || resolved;
  }

  function populateModels(modelType, env, providerId, selectedModel) {
    const section = catalog?.[getCategory(modelType)]?.[env] || [];
    const input = fieldSelect(modelType, env, 'model');
    const models = modelOptionsForProvider(section, providerId);
    fillModelInput(input, modelType, env, models, selectedModel);
    return input?.value?.trim() || selectedModel || '';
  }

  function syncBaseUrl(modelType, providerId) {
    const section = catalog?.[getCategory(modelType)]?.local || [];
    const url = defaultUrlForProvider(section, providerId);
    const input = fieldSelect(modelType, 'local', 'base_url');
    if (input && url && !input.dataset.userEdited) {
      input.value = url;
    }
  }

  function refreshCascade(modelType, env) {
    const providerId = populateProviders(modelType, env, fieldSelect(modelType, env, 'provider')?.value);
    populateModels(modelType, env, providerId, fieldSelect(modelType, env, 'model')?.value);
    if (env === 'local') syncBaseUrl(modelType, providerId);
  }

  function bindModelType(modelType) {
    ['local', 'cloud'].forEach((env) => {
      fieldSelect(modelType, env, 'provider')?.addEventListener('change', () => {
        const providerId = fieldSelect(modelType, env, 'provider')?.value;
        const modelInput = fieldSelect(modelType, env, 'model');
        if (modelInput) modelInput.value = '';
        populateModels(modelType, env, providerId, null);
        if (env === 'local') syncBaseUrl(modelType, providerId);
        document.dispatchEvent(new CustomEvent('model-catalog-change', { detail: { modelType } }));
      });
      const modelField = fieldSelect(modelType, env, 'model');
      modelField?.addEventListener('change', () => {
        document.dispatchEvent(new CustomEvent('model-catalog-change', { detail: { modelType } }));
      });
      modelField?.addEventListener('input', () => {
        document.dispatchEvent(new CustomEvent('model-catalog-change', { detail: { modelType } }));
      });
    });

    const urlInput = fieldSelect(modelType, 'local', 'base_url');
    urlInput?.addEventListener('input', () => {
      urlInput.dataset.userEdited = '1';
    });
  }

  function applySettings(modelType, settings) {
    const prefix =
      modelType === 'text' ? 'models.text' : modelType === 'reason' ? 'models.reason' : 'models.image';
    const env = settings[`${prefix}_env`] || 'local';
    const engine = settings[`${prefix}_engine`] || '';
    const provider = settings[`${prefix}_provider`] || '';
    const model = settings[`${prefix}_model`] || '';
    const baseUrl = settings[`${prefix}_base_url`] || '';
    const apiKey = settings[`${prefix}_api_key`] || '';

    const r = root(modelType);
    if (r) {
      r.querySelectorAll('.model-env-btn').forEach((btn) => {
        const active = btn.dataset.env === env;
        btn.classList.toggle('bg-[#232329]', active);
        btn.classList.toggle('text-white', active);
        btn.classList.toggle('border-[#5e6ad2]', active);
        btn.classList.toggle('text-gray-400', !active);
        btn.classList.toggle('border-transparent', !active);
      });
      r.querySelectorAll(`.${modelType}-local-fields`).forEach((el) => el.classList.toggle('hidden', env !== 'local'));
      r.querySelectorAll(`.${modelType}-cloud-fields`).forEach((el) => el.classList.toggle('hidden', env !== 'cloud'));
    }

    const providerValue = env === 'local' ? engine : provider;
    const resolvedProvider = populateProviders(modelType, env, providerValue);
    populateModels(modelType, env, resolvedProvider, model);

    if (env === 'local') {
      const urlInput = fieldSelect(modelType, 'local', 'base_url');
      if (urlInput) {
        if (baseUrl) {
          urlInput.value = baseUrl;
          urlInput.dataset.userEdited = '1';
        } else {
          delete urlInput.dataset.userEdited;
          syncBaseUrl(modelType, resolvedProvider);
        }
      }
    }

    const apiKeyInput = fieldSelect(modelType, 'cloud', 'api_key');
    if (apiKeyInput && apiKey) apiKeyInput.value = apiKey;
  }

  function collectSettings(modelType) {
    const prefix =
      modelType === 'text' ? 'models.text' : modelType === 'reason' ? 'models.reason' : 'models.image';
    const env = getEnv(modelType);
    const provider = fieldSelect(modelType, env, 'provider')?.value?.trim() || '';
    const model = fieldSelect(modelType, env, 'model')?.value?.trim() || '';
    const baseUrl = fieldSelect(modelType, 'local', 'base_url')?.value?.trim() || '';
    const apiKey = fieldSelect(modelType, 'cloud', 'api_key')?.value?.trim() || '';

    const out = {
      [`${prefix}_env`]: env,
      [`${prefix}_model`]: model,
      [`${prefix}_base_url`]: baseUrl,
      [`${prefix}_api_key`]: apiKey,
    };
    if (env === 'local') {
      out[`${prefix}_engine`] = provider;
      out[`${prefix}_provider`] = '';
    } else {
      out[`${prefix}_provider`] = provider;
      out[`${prefix}_engine`] = '';
    }
    return out;
  }

  async function loadCatalog() {
    try {
      const res = await Api.modelsCatalog();
      if (res?.catalog?.text) return res.catalog;
    } catch (e) {
      console.warn('Model catalog API unavailable, trying static fallback', e);
    }

    try {
      const res = await fetch(`${apiBase()}/data/model_catalog.json`);
      if (res.ok) {
        const data = await res.json();
        if (data?.text) {
          console.info('Loaded model catalog from static fallback');
          return data;
        }
      }
    } catch (e) {
      console.warn('Static model catalog fallback failed', e);
    }

    console.error('Model catalog unavailable — provider dropdowns will be empty until backend restarts');
    return { ...EMPTY_CATALOG };
  }

  async function init() {
    catalog = await loadCatalog();

    ['text', 'reason', 'image'].forEach((modelType) => {
      refreshCascade(modelType, 'local');
      refreshCascade(modelType, 'cloud');
      bindModelType(modelType);
    });

    document.querySelectorAll('.model-env-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const modelType = btn.dataset.model;
        setTimeout(() => {
          const env = btn.dataset.env;
          refreshCascade(modelType, env);
          document.dispatchEvent(new CustomEvent('model-catalog-change', { detail: { modelType } }));
        }, 0);
      });
    });
  }

  window.ModelCatalogUI = {
    init,
    applySettings,
    collectSettings,
    getCatalog: () => catalog,
    getEnv,
  };
})();
