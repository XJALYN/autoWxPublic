/**
 * Collection source catalog — browse & add RSS/crawl URLs from GET /api/collection/sources
 */
(function () {
  let catalog = null;
  let filterQuery = '';
  let filterCategory = '';

  const TYPE_BADGE = {
    rss: { text: 'RSS', cls: 'bg-green-500/10 text-green-400' },
    crawl: { text: '爬虫', cls: 'bg-orange-500/10 text-orange-400' },
  };

  function escapeHtml(s) {
    const d = document.createElement('div');
    d.textContent = s == null ? '' : String(s);
    return d.innerHTML;
  }

  function appendUrlToTextarea(textareaId, url) {
    const el = document.getElementById(textareaId);
    if (!el) return false;
    const trimmed = (url || '').trim();
    if (!trimmed) return false;
    const lines = el.value.split('\n').map((s) => s.trim()).filter(Boolean);
    if (lines.includes(trimmed)) return false;
    lines.push(trimmed);
    el.value = lines.join('\n');
    el.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  }

  function addSource(source) {
    const targetId = source.type === 'crawl' ? 'crawl-urls-input' : 'rss-feeds-input';
    const added = appendUrlToTextarea(targetId, source.url);
    if (added && source.type === 'crawl') {
      const crawlToggle = document.querySelector('[data-target="crawl-body"]');
      if (crawlToggle && !crawlToggle.classList.contains('on')) {
        crawlToggle.click();
      }
    }
    return added;
  }

  async function copyUrl(url) {
    try {
      await navigator.clipboard.writeText(url);
      return true;
    } catch {
      const ta = document.createElement('textarea');
      ta.value = url;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      document.body.removeChild(ta);
      return ok;
    }
  }

  function allSources() {
    if (!catalog?.categories) return [];
    return catalog.categories.flatMap((cat) =>
      (cat.sources || []).map((s) => ({ ...s, categoryName: cat.name, categoryId: cat.id }))
    );
  }

  function filteredSources() {
    const q = filterQuery.trim().toLowerCase();
    return allSources().filter((s) => {
      if (filterCategory && s.category !== filterCategory && s.categoryId !== filterCategory) {
        return false;
      }
      if (!q) return true;
      const hay = `${s.name} ${s.url} ${s.description || ''} ${s.categoryName || ''}`.toLowerCase();
      return hay.includes(q);
    });
  }

  function renderCategoryTabs() {
    const container = document.getElementById('collection-sources-category-tabs');
    if (!container || !catalog?.categories) return;

    const totalCount = allSources().length;
    const tabCls =
      'collection-source-tab shrink-0 px-3 py-1.5 text-xs text-gray-400 rounded-lg border border-transparent transition-all duration-200 hover:text-white';

    const tabs = [
      `<button type="button" class="${tabCls}${filterCategory ? '' : ' active'}" data-category="">全部 (${totalCount})</button>`,
    ];

    catalog.categories.forEach((cat) => {
      const count = (cat.sources || []).length;
      const active = filterCategory === cat.id ? ' active' : '';
      tabs.push(
        `<button type="button" class="${tabCls}${active}" data-category="${escapeHtml(cat.id)}">${escapeHtml(cat.name)} (${count})</button>`
      );
    });

    container.innerHTML = tabs.join('');
  }

  function renderStats(visible, total) {
    const el = document.getElementById('collection-sources-stats');
    if (!el) return;
    if (visible === total) {
      el.textContent = `共 ${total} 个数据源 · ${catalog?.categories?.length || 0} 个分类`;
    } else {
      el.textContent = `显示 ${visible} / ${total} 个数据源`;
    }
  }

  function renderList() {
    const container = document.getElementById('collection-sources-list');
    if (!container) return;

    const sources = filteredSources();
    const total = allSources().length;
    renderStats(sources.length, total);

    if (!sources.length) {
      container.innerHTML = '<div class="text-xs text-gray-500 py-6 text-center">没有匹配的数据源</div>';
      return;
    }

    container.innerHTML = `
      <div class="rounded-lg border border-gray-800 bg-[#0e0e10]/50 divide-y divide-gray-800/80">
        ${sources.map(renderRow).join('')}
      </div>
    `;
  }

  function renderRow(source) {
    const badge = TYPE_BADGE[source.type] || TYPE_BADGE.rss;
    return `
      <div class="collection-source-row flex flex-wrap items-center gap-2 px-4 py-2.5 hover:bg-[#1a1a1e]/60 transition-colors" data-url="${escapeHtml(source.url)}">
        <div class="flex-1 min-w-[180px]">
          <div class="flex items-center gap-2 flex-wrap">
            <span class="text-sm text-white">${escapeHtml(source.name)}</span>
            <span class="inline-flex items-center font-medium text-[10px] rounded px-1.5 py-0.5 ${badge.cls}">${badge.text}</span>
          </div>
          <div class="text-xs text-gray-500 mt-0.5 truncate max-w-full" title="${escapeHtml(source.url)}">${escapeHtml(source.url)}</div>
          ${source.description ? `<div class="text-[11px] text-gray-600 mt-0.5">${escapeHtml(source.description)}</div>` : ''}
        </div>
        <div class="flex items-center gap-1.5 shrink-0">
          <button type="button" class="collection-source-copy h-8 px-2.5 text-xs rounded-lg bg-[#1a1a1e] text-gray-300 border border-gray-700 hover:bg-[#232329] hover:text-white transition-colors" data-url="${escapeHtml(source.url)}" title="复制 URL">复制</button>
          <button type="button" class="collection-source-add h-8 px-2.5 text-xs rounded-lg bg-[#5e6ad2]/10 text-[#5e6ad2] border border-[#5e6ad2]/30 hover:bg-[#5e6ad2]/20 transition-colors" data-url="${escapeHtml(source.url)}" data-type="${escapeHtml(source.type)}">添加到采集</button>
        </div>
      </div>
    `;
  }

  function wireEvents() {
    const search = document.getElementById('collection-sources-search');
    const categoryTabs = document.getElementById('collection-sources-category-tabs');
    const list = document.getElementById('collection-sources-list');

    search?.addEventListener('input', () => {
      filterQuery = search.value;
      renderList();
    });

    categoryTabs?.addEventListener('click', (e) => {
      const tab = e.target.closest('.collection-source-tab');
      if (!tab) return;
      filterCategory = tab.dataset.category || '';
      categoryTabs.querySelectorAll('.collection-source-tab').forEach((t) => t.classList.remove('active'));
      tab.classList.add('active');
      renderList();
    });

    list?.addEventListener('click', async (e) => {
      const copyBtn = e.target.closest('.collection-source-copy');
      if (copyBtn) {
        const url = copyBtn.dataset.url;
        const ok = await copyUrl(url);
        if (typeof window.__collectionSourcesToast === 'function') {
          window.__collectionSourcesToast(ok ? '已复制 URL' : '复制失败', ok ? 'success' : 'error');
        }
        return;
      }

      const addBtn = e.target.closest('.collection-source-add');
      if (addBtn) {
        const source = { url: addBtn.dataset.url, type: addBtn.dataset.type };
        const added = addSource(source);
        if (typeof window.__collectionSourcesToast === 'function') {
          window.__collectionSourcesToast(
            added ? '已添加到采集列表，请点击「保存设置」' : '该 URL 已在列表中',
            added ? 'success' : 'info'
          );
        }
        if (added) {
          addBtn.textContent = '已添加';
          addBtn.disabled = true;
          addBtn.classList.add('opacity-60', 'cursor-not-allowed');
        }
      }
    });
  }

  async function init() {
    try {
      const data = await Api.collectionSources();
      catalog = data;
    } catch (err) {
      console.warn('CollectionSourcesUI: API failed, trying static fallback', err);
      try {
        const res = await fetch('data/collection_sources.json');
        if (res.ok) catalog = await res.json();
      } catch (e2) {
        console.warn('CollectionSourcesUI: static fallback failed', e2);
      }
    }

    if (!catalog?.categories?.length) {
      const container = document.getElementById('collection-sources-list');
      if (container) {
        container.innerHTML = '<div class="text-xs text-red-400/80 py-4 text-center">数据源目录加载失败，请确认后端已启动</div>';
      }
      return;
    }

    renderCategoryTabs();
    renderList();
    wireEvents();
  }

  window.CollectionSourcesUI = { init, addSource };
})();
