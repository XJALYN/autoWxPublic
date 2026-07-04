/**
 * Production UI controller — wires prototype UI to FastAPI backend.
 */
(function () {
  const STATUS_LABELS = {
    collected: { text: '已采集', cls: 'bg-gray-500/10 text-gray-400' },
    generated: { text: 'AI 改写完成', cls: 'bg-[#5e6ad2]/10 text-[#5e6ad2]' },
    quality_passed: { text: '质检通过', cls: 'bg-green-500/10 text-green-400' },
    published: { text: '已发布', cls: 'bg-green-500/10 text-green-400' },
    draft: { text: '草稿', cls: 'bg-yellow-500/10 text-yellow-400' },
    blocked: { text: '敏感词拦截', cls: 'bg-red-500/10 text-red-400' },
    failed: { text: '失败', cls: 'bg-red-500/10 text-red-400' },
  };

  const TASK_STATUS = {
    running: { text: '运行中', cls: 'bg-green-500/10 text-green-400' },
    queued: { text: '排队中', cls: 'bg-yellow-500/10 text-yellow-400' },
    completed: { text: '已完成', cls: 'bg-[#5e6ad2]/10 text-[#5e6ad2]' },
    failed: { text: '失败', cls: 'bg-red-500/10 text-red-400' },
    cancelled: { text: '已取消', cls: 'bg-gray-500/10 text-gray-400' },
  };

  let settingsCache = {};
  let profilesCache = [];
  let accountsCache = [];
  let pollTimer = null;
  let whitelistInfoCache = null;
  let expandedTasks = new Set();
  let generateStreamEs = null;
  let generateStreamTaskId = null;
  let generateStreamText = '';
  let articlesPage = 1;
  const ARTICLES_PAGE_SIZE = 20;
  let articlesTotal = 0;
  let articlesSearchTimer = null;
  let tasksHistoryPage = 1;
  let tasksHistoryPageSize = 15;
  let tasksHistoryTotal = 0;

  function $(sel) {
    return document.querySelector(sel);
  }

  /** Scoped to 任务监控 panel — never use bare table/tbody selectors here. */
  function getProfilesTableBody() {
    return document.querySelector('#panel-tasks #profiles-table-body');
  }

  function getActiveTasksContainer() {
    return document.querySelector('#panel-tasks #active-tasks-list');
  }

  function getTasksHistoryBody() {
    return document.querySelector('#panel-tasks #tasks-history-body');
  }

  let tasksPanelHooksReady = false;
  let pendingTasksPanelRefresh = false;
  let currentTasksTab = 'pipeline';

  function switchTasksTab(tabId) {
    currentTasksTab = tabId;
    document.querySelectorAll('#panel-tasks .tasks-tab').forEach((t) => t.classList.remove('active'));
    document.querySelectorAll('#panel-tasks .tasks-pane').forEach((p) => p.classList.remove('active'));
    document.querySelector(`#panel-tasks [data-tasks-tab="${tabId}"]`)?.classList.add('active');
    document.getElementById(`tasks-pane-${tabId}`)?.classList.add('active');
    if (tabId === 'pipeline') loadProfiles().catch(console.error);
    else loadTasks().catch(console.error);
  }

  function refreshTasksPanel() {
    loadProfiles().catch(console.error);
    loadTasks().catch(console.error);
  }

  document.addEventListener('app:panel-change', (e) => {
    const panel = e.detail?.panel;
    if (panel === 'accounts') loadAccounts().catch(console.error);
    else if (panel === 'tasks') {
      if (tasksPanelHooksReady) refreshTasksPanel();
      else pendingTasksPanelRefresh = true;
    } else if (panel === 'articles' && tasksPanelHooksReady) {
      loadArticles().catch(console.error);
    }
  });

  function badge(status) {
    const s = STATUS_LABELS[status] || { text: status, cls: 'bg-gray-500/10 text-gray-400' };
    return `<span class="inline-flex items-center font-medium text-xs rounded-md px-2 py-0.5 whitespace-nowrap shrink-0 ${s.cls}">${s.text}</span>`;
  }

  function stripHtmlExcerpt(text, maxLen = 80) {
    let raw = String(text || '').trim();
    if (!raw) return '';
    raw = raw
      .replace(/&nbsp;/gi, ' ')
      .replace(/&amp;/g, '&')
      .replace(/&lt;/g, '<')
      .replace(/&gt;/g, '>')
      .replace(/&quot;/g, '"')
      .replace(/&#39;/g, "'");
    if (/<[a-z][\s\S]*>/i.test(raw)) {
      raw = raw.replace(/<[^>]+>/g, ' ');
    }
    const clean = raw.replace(/\s+/g, ' ').trim();
    if (!clean) return '';
    if (clean.length <= maxLen) return clean;
    return clean.slice(0, maxLen - 1).trim() + '…';
  }

  function renderSourceBadge(source) {
    const label = String(source || '').trim() || '—';
    return `<span class="inline-flex items-center max-w-[140px] font-medium text-xs rounded-md px-2 py-0.5 bg-[#232329] text-gray-400 truncate" title="${escapeHtml(label)}">${escapeHtml(label)}</span>`;
  }

  function renderArticleExcerpt(preview) {
    const text = stripHtmlExcerpt(preview, 80);
    if (!text) return '';
    return `<div class="text-xs text-gray-500 mt-1 truncate max-w-md" title="${escapeHtml(text)}">${escapeHtml(text)}</div>`;
  }

  function taskBadge(status) {
    const s = TASK_STATUS[status] || { text: status, cls: 'bg-gray-500/10 text-gray-400' };
    return `<span class="inline-flex items-center font-medium text-xs rounded-md px-2 py-0.5 ${s.cls}">${s.text}</span>`;
  }

  function formatTime(iso) {
    if (!iso) return '—';
    try {
      const d = new Date(iso);
      const diff = Date.now() - d.getTime();
      if (diff < 60000) return '刚刚';
      if (diff < 3600000) return `${Math.floor(diff / 60000)} 分钟前`;
      if (diff < 86400000) return `${Math.floor(diff / 3600000)} 小时前`;
      return d.toLocaleDateString('zh-CN');
    } catch {
      return iso;
    }
  }

  function formatApiDetail(api) {
    if (api.detail) return api.detail;
    if (api.latency_ms != null && api.latency_ms > 0) return `${api.latency_ms}ms`;
    if (api.status === 'disabled') return '未启用';
    if (api.status === 'mock') return 'Mock 模式';
    return '—';
  }

  function truncateBlock(text, maxLen = 100) {
    const s = String(text || '');
    if (s.length <= maxLen) return `<span class="text-gray-300">${escapeHtml(s)}</span>`;
    return `<span class="text-gray-300 inline-block">
      <span class="truncate-short">${escapeHtml(s.slice(0, maxLen))}…</span>
      <span class="truncate-full hidden">${escapeHtml(s)}</span>
      <button type="button" class="text-[#5e6ad2] text-xs ml-1 expand-text-btn">展开</button>
    </span>`;
  }

  function renderCollectStep(detail) {
    if (!detail || !detail.items?.length) {
      return `<div class="text-xs text-gray-500">${detail?.count ? `已采集 ${detail.count} 篇` : '暂无采集数据'}</div>`;
    }
    const rows = detail.items
      .map(
        (it, i) => `<div class="py-1.5 border-b border-gray-800/50 last:border-0">
          <div class="text-xs text-white">${escapeHtml(it.title || '—')}</div>
          <div class="text-[11px] text-gray-500 mt-0.5">来源 ${escapeHtml(it.source || '—')} · ${truncateBlock(it.url, 60)}</div>
        </div>`
      )
      .join('');
    return `<div class="text-xs text-gray-400 mb-2">共 ${detail.count || detail.items.length} 篇 · 来源 ${escapeHtml(detail.source || '—')}</div>${rows}`;
  }

  function renderGenerateStep(detail) {
    const current = detail?.current;
    const isStreaming = current?.stream_status === 'streaming';
    const streamContent = current?.stream_text || (isStreaming ? generateStreamText : '') || '';
    const streaming = isStreaming
      ? `<div class="py-1.5 border-b border-[#5e6ad2]/30 last:border-0 bg-[#5e6ad2]/5 rounded-md px-2 mb-2">
            <div class="text-[11px] text-[#5e6ad2] mb-1">实时生成中 · ${escapeHtml(current?.original_title || '—')}</div>
            <pre class="text-xs text-gray-300 whitespace-pre-wrap break-words max-h-32 overflow-y-auto font-sans leading-relaxed generate-stream-live">${escapeHtml(streamContent)}</pre>
          </div>`
      : '';
    if (!detail?.items?.length && !streaming) {
      return `<div class="text-xs text-gray-500">模型: ${escapeHtml(detail?.model || '—')}</div>`;
    }
    const itemsHtml = (detail.items || [])
      .map(
        (it) => `<div class="py-1.5 border-b border-gray-800/50 last:border-0">
            <div class="text-[11px] text-gray-500">原标题</div>
            <div class="text-xs text-gray-400">${escapeHtml(it.original_title || '—')}</div>
            <div class="text-[11px] text-gray-500 mt-1">改写后</div>
            <div class="text-xs text-white">${escapeHtml(it.rewritten_title || '—')}</div>
            <div class="text-[11px] text-gray-500 mt-1">摘要</div>
            <div class="text-xs text-gray-300">${truncateBlock(it.summary)}</div>
          </div>`
      )
      .join('');
    return `<div class="text-xs text-gray-400 mb-2">模型 ${escapeHtml(detail.model || '—')}</div>${streaming}${itemsHtml}`;
  }

  function renderCoverStep(detail) {
    if (!detail?.items?.length) {
      const method = detail?.method || 'html';
      return `<div class="text-xs text-gray-500">方式: ${escapeHtml(method)} · 等待生成</div>`;
    }
    return detail.items
      .map(
        (it) => `<div class="py-1.5 border-b border-gray-800/50 last:border-0">
          <div class="text-xs text-white truncate">${escapeHtml(it.title || '—')}</div>
          <div class="text-[11px] text-gray-500 mt-1">${escapeHtml(it.template || '—')} · ${escapeHtml(it.method || it.source || '—')}</div>
          ${
            it.cover_url
              ? `<img src="${escapeHtml(it.cover_url)}" alt="封面" class="mt-2 w-full max-h-24 object-cover rounded border border-gray-800" loading="lazy" />`
              : '<div class="text-[11px] text-red-400/80 mt-1">封面未生成</div>'
          }
        </div>`
      )
      .join('');
  }

  function renderQualityStep(detail) {
    if (!detail?.items?.length) return '<div class="text-xs text-gray-500">暂无质检数据</div>';
    return detail.items
      .map(
        (it) => `<div class="py-1.5 border-b border-gray-800/50 last:border-0">
          <div class="flex items-center justify-between gap-2">
            <span class="text-xs text-white truncate">${escapeHtml(it.title || '—')}</span>
            <span class="text-xs shrink-0 ${it.passed ? 'text-green-400' : 'text-red-400'}">${it.passed ? '通过' : '未通过'}</span>
          </div>
          <div class="text-[11px] text-gray-500 mt-1">可读性 ${it.score ?? '—'} · ${it.sensitive_words?.length ? '敏感词: ' + escapeHtml(it.sensitive_words.join(', ')) : '无敏感词'}</div>
          ${it.reason ? `<div class="text-[11px] text-red-400/80 mt-0.5">${escapeHtml(it.reason)}</div>` : ''}
        </div>`
      )
      .join('');
  }

  function renderFooterStep(detail) {
    if (!detail?.items?.length) return '<div class="text-xs text-gray-500">等待文末增强</div>';
    return detail.items
      .map((it) => {
        const parts = [];
        if (it.follow_card_url) parts.push('关注卡');
        if (it.mindmap_url) parts.push('思维导图');
        const label = parts.length ? parts.join(' + ') : it.skipped ? '已跳过' : '—';
        return `<div class="py-1.5 border-b border-gray-800/50 last:border-0">
          <div class="text-xs text-white truncate">${escapeHtml(it.title || '—')}</div>
          <div class="text-[11px] text-gray-500 mt-1">${escapeHtml(label)}</div>
          ${it.follow_card_url ? `<img src="${escapeHtml(it.follow_card_url)}" alt="关注卡" class="mt-2 w-full max-h-20 object-contain rounded border border-gray-800" loading="lazy" />` : ''}
          ${it.mindmap_url ? `<img src="${escapeHtml(it.mindmap_url)}" alt="思维导图" class="mt-2 w-full max-h-20 object-contain rounded border border-gray-800" loading="lazy" />` : ''}
          ${it.error ? `<div class="text-[11px] text-red-400/80 mt-1">${escapeHtml(it.error)}</div>` : ''}
        </div>`;
      })
      .join('');
  }

  function renderPublishStep(detail) {
    if (!detail?.items?.length) return '<div class="text-xs text-gray-500">暂无发布数据</div>';
    return detail.items
      .map(
        (it) => `<div class="py-1.5 border-b border-gray-800/50 last:border-0">
          <div class="text-xs text-white">${escapeHtml(it.title || '—')}</div>
          <div class="text-[11px] text-gray-500 mt-1">账号 ${escapeHtml(it.account || '—')} · 状态 ${escapeHtml(it.status || '—')}${it.mock ? ' · <span class="text-yellow-400">Mock（未写入微信）</span>' : ''}</div>
          <div class="text-[11px] log-line text-gray-400 mt-0.5">draft_id: ${escapeHtml(it.draft_id || '—')}</div>
          ${it.error ? `<div class="text-[11px] text-red-400 mt-0.5">${escapeHtml(it.error)}</div>` : ''}
        </div>`
      )
      .join('');
  }

  const STEP_RENDERERS = {
    collect: { label: '① 采集', render: renderCollectStep },
    generate: { label: '② AI 生成', render: renderGenerateStep },
    cover: { label: '③ 封面生成', render: renderCoverStep },
    quality: { label: '④ 质量检查', render: renderQualityStep },
    footer: { label: '⑤ 文末增强', render: renderFooterStep },
    publish: { label: '⑥ 发布', render: renderPublishStep },
  };

  function renderStepDetailsCards(stepDetails, openFirst = false) {
    if (!stepDetails) return '';
    const keys = ['collect', 'generate', 'cover', 'quality', 'footer', 'publish'];
    const genBlock = stepDetails.generate || {};
    const genStreaming =
      genBlock.current?.stream_status === 'streaming' ||
      (genBlock.status === 'running' && !genBlock.items?.length);
    return keys
      .map((key, i) => {
        const meta = STEP_RENDERERS[key];
        const block = stepDetails[key] || {};
        const status = block.status || 'pending';
        const statusCls =
          status === 'done' ? 'text-green-400' : status === 'running' ? 'text-[#5e6ad2]' : 'text-gray-500';
        const shouldOpen = (openFirst && i === 0) || (key === 'generate' && genStreaming);
        return `<details class="step-detail-card" ${shouldOpen ? 'open' : ''}>
          <summary class="px-3 py-2 flex items-center justify-between text-xs">
            <span class="text-gray-300 font-medium">${meta.label}</span>
            <span class="${statusCls}">${status === 'done' ? '完成' : status === 'running' ? '进行中' : '等待'}</span>
          </summary>
          <div class="px-3 py-2 max-h-48 overflow-y-auto">${meta.render(block)}</div>
        </details>`;
      })
      .join('');
  }

  function renderWorkflowLiveDetail(wf) {
    const container = $('#workflow-live-detail');
    if (!container) return;
    const task = wf.active_task;
    const details = task?.step_details;
    const hasContent =
      details &&
      Object.values(details).some(
        (b) =>
          b?.items?.length ||
          b?.count ||
          b?.current?.stream_status === 'streaming' ||
          b?.status === 'running'
      );
    if (!task || !hasContent) {
      container.classList.add('hidden');
      container.innerHTML = '';
      return;
    }
    container.classList.remove('hidden');
    container.innerHTML = `
      <div class="text-xs text-gray-500 mb-2">任务 #${task.id} · ${escapeHtml(task.message || '')}</div>
      <div class="grid grid-cols-2 gap-2">${renderStepDetailsCards(details, true)}</div>`;
    restoreGenerateStreamDom();
  }

  function renderStagePreview(stage) {
    const d = stage.detail || {};
    const key = stage.key;
    if (key === 'collect' && d.items?.length) {
      const last = d.items[d.items.length - 1];
      return `<div class="text-[10px] text-gray-500 mt-2 truncate px-1">${d.count || d.items.length} 篇 · ${escapeHtml(last.title || '')}</div>`;
    }
    if (key === 'generate') {
      const current = d.current;
      if (current?.stream_status === 'streaming' || d.status === 'running') {
        const title = current?.original_title || '';
        return `<div class="text-[10px] text-[#5e6ad2] mt-2 px-1 truncate animate-pulse">生成中${title ? ' · ' + escapeHtml(title) : '…'}</div>`;
      }
      if (d.items?.length) {
        const last = d.items[d.items.length - 1];
        return `<div class="text-[10px] text-gray-500 mt-2 truncate px-1">${escapeHtml(last.rewritten_title || last.original_title || '')}</div>`;
      }
    }
    if (key === 'cover') {
      if (d.status === 'running') {
        const last = d.items?.[d.items.length - 1];
        return `<div class="text-[10px] text-[#5e6ad2] mt-2 px-1 truncate animate-pulse">封面生成中${last?.title ? ' · ' + escapeHtml(last.title) : '…'}</div>`;
      }
      if (d.items?.length) {
        const done = d.items.filter((x) => x.cover_url).length;
        return `<div class="text-[10px] text-gray-500 mt-2 px-1 truncate">${done}/${d.items.length} 完成 · ${escapeHtml(d.method || 'html')}</div>`;
      }
    }
    if (key === 'quality' && d.items?.length) {
      const passed = d.items.filter((x) => x.passed).length;
      return `<div class="text-[10px] text-gray-500 mt-2 px-1 truncate">${passed}/${d.items.length} 通过</div>`;
    }
    if (key === 'footer' && d.items?.length) {
      const done = d.items.filter((x) => x.follow_card_url || x.mindmap_url).length;
      return `<div class="text-[10px] text-gray-500 mt-2 px-1 truncate">${done}/${d.items.length} 已增强</div>`;
    }
    if (key === 'publish' && d.items?.length) {
      const last = d.items[d.items.length - 1];
      return `<div class="text-[10px] text-gray-500 mt-2 truncate px-1 log-line">${escapeHtml(last.draft_id || last.status || '')}</div>`;
    }
    if (d.model) return `<div class="text-[10px] text-gray-500 mt-2 px-1 truncate">${escapeHtml(d.model)}</div>`;
    if (d.source) return `<div class="text-[10px] text-gray-500 mt-2 px-1 truncate">${escapeHtml(d.source)}</div>`;
    return '';
  }

  function taskDuration(t) {
    if (!t.started_at || !t.finished_at) return '—';
    try {
      const secs = Math.round((new Date(t.finished_at) - new Date(t.started_at)) / 1000);
      if (secs < 60) return `${secs}s`;
      return `${Math.floor(secs / 60)}m ${secs % 60}s`;
    } catch {
      return '—';
    }
  }

  async function openArticlePanel(articleId) {
    const panel = $('#article-detail-panel');
    const backdrop = $('#article-panel-backdrop');
    const body = $('#article-panel-body');
    if (!panel || !body) return;
    body.innerHTML = '<div class="text-sm text-gray-500">加载中…</div>';
    panel.classList.add('open');
    backdrop?.classList.add('open');
    try {
      const art = await Api.article(articleId);
      body.innerHTML = renderArticlePanel(art);
    } catch (err) {
      body.innerHTML = `<div class="text-sm text-red-400">加载失败: ${escapeHtml(err.message)}</div>`;
    }
  }

  function closeArticlePanel() {
    $('#article-detail-panel')?.classList.remove('open');
    $('#article-panel-backdrop')?.classList.remove('open');
  }

  function renderArticlePanel(art) {
    const transitions = art.pipeline_detail?.transitions || [];
    const fromTask = art.pipeline_from_task || {};
    const timeline = transitions.length
      ? transitions
          .map(
            (tr) => `<div class="border-l-2 border-[#5e6ad2]/40 pl-3 py-2">
              <div class="text-xs text-[#5e6ad2] font-medium">${escapeHtml(tr.stage)} · ${escapeHtml(tr.status || '')}</div>
              <div class="text-[10px] text-gray-500 log-line">${escapeHtml(tr.at || '')}</div>
              ${tr.original_title ? `<div class="text-[11px] text-gray-500 mt-1">原: ${escapeHtml(tr.original_title)}</div>` : ''}
              ${tr.rewritten_title ? `<div class="text-xs text-white mt-0.5">${escapeHtml(tr.rewritten_title)}</div>` : ''}
              ${tr.summary ? `<div class="text-[11px] text-gray-400 mt-1">${escapeHtml(tr.summary)}</div>` : ''}
              ${tr.score != null ? `<div class="text-[11px] text-gray-500 mt-1">可读性 ${tr.score}${tr.sensitive_words?.length ? ' · 敏感词 ' + escapeHtml(tr.sensitive_words.join(', ')) : ''}</div>` : ''}
              ${tr.draft_id ? `<div class="text-[11px] log-line text-gray-400 mt-1">draft_id: ${escapeHtml(tr.draft_id)}</div>` : ''}
              ${tr.account ? `<div class="text-[11px] text-gray-500">账号 ${escapeHtml(tr.account)}</div>` : ''}
            </div>`
          )
          .join('')
      : '<div class="text-xs text-gray-500">暂无状态记录</div>';

    const stepCards = Object.keys(fromTask).length
      ? `<div class="mt-4"><div class="text-xs text-gray-500 mb-2">任务流水线快照</div>${renderStepDetailsCards(
          {
            collect: { ...fromTask.collect, status: 'done', items: fromTask.collect ? [fromTask.collect] : [] },
            generate: { ...fromTask.generate, status: 'done', items: fromTask.generate ? [fromTask.generate] : [] },
            cover: { ...fromTask.cover, status: 'done', items: fromTask.cover ? [fromTask.cover] : [] },
            quality: { ...fromTask.quality, status: 'done', items: fromTask.quality ? [fromTask.quality] : [] },
            footer: { ...fromTask.footer, status: 'done', items: fromTask.footer ? [fromTask.footer] : [] },
            publish: { ...fromTask.publish, status: 'done', items: fromTask.publish ? [fromTask.publish] : [] },
          },
          true
        )}</div>`
      : '';

    return `
      <div>
        <div class="text-base text-white font-medium">${escapeHtml(art.title)}</div>
        ${art.original_title && art.original_title !== art.title ? `<div class="text-xs text-gray-500 mt-1">原标题: ${escapeHtml(art.original_title)}</div>` : ''}
        <div class="flex items-center gap-2 mt-2">${badge(art.status)}<span class="text-xs text-gray-500">${escapeHtml(art.source || '—')}</span></div>
        ${art.content_preview ? `<div class="text-xs text-gray-400 mt-3 leading-relaxed">${escapeHtml(stripHtmlExcerpt(art.content_preview, 200))}</div>` : ''}
        ${art.task_id ? `<div class="text-[11px] text-gray-500 mt-2 log-line">task_id: ${art.task_id}</div>` : ''}
      </div>
      <div>
        <h3 class="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">状态流转</h3>
        ${timeline}
      </div>
      ${stepCards}`;
  }

  function setToggle(el, on) {
    if (!el) return;
    el.classList.toggle('on', on);
    el.setAttribute('aria-pressed', on);
    const target = el.dataset.target && document.getElementById(el.dataset.target);
    if (target) target.classList.toggle('disabled', !on);
  }

  function isToggleOn(el) {
    return el && el.classList.contains('on');
  }

  function updateGenerateStreamLive(text) {
    generateStreamText = text || '';
    document.querySelectorAll('.generate-stream-live').forEach((el) => {
      el.textContent = generateStreamText;
      el.scrollTop = el.scrollHeight;
    });
  }

  function restoreGenerateStreamDom() {
    if (generateStreamText) updateGenerateStreamLive(generateStreamText);
  }

  function stopGenerateStream() {
    if (generateStreamEs) {
      generateStreamEs.close();
      generateStreamEs = null;
    }
    generateStreamTaskId = null;
    generateStreamText = '';
  }

  function ensureGenerateStream(task) {
    if (!task || task.status !== 'running') {
      stopGenerateStream();
      return;
    }
    const gen = task.step_details?.generate;
    const isGenerating = gen?.status === 'running' || gen?.current?.stream_status === 'streaming';
    if (!isGenerating) {
      stopGenerateStream();
      return;
    }
    if (generateStreamTaskId === task.id && generateStreamEs) return;

    stopGenerateStream();
    generateStreamTaskId = task.id;
    if (gen?.current?.stream_text) updateGenerateStreamLive(gen.current.stream_text);

    generateStreamEs = Api.subscribeGenerateStream(task.id, {
      snapshot: (data) => {
        if (data.current?.stream_text) updateGenerateStreamLive(data.current.stream_text);
      },
      chunk: (data) => {
        if (data.stream_text) updateGenerateStreamLive(data.stream_text);
      },
      article_done: () => {},
      done: () => stopGenerateStream(),
      error: () => stopGenerateStream(),
      onError: () => {
        /* EventSource auto-reconnects; polling still updates DB state */
      },
    });
  }

  async function loadDashboard() {
    const [dash, wf] = await Promise.all([Api.dashboard(), Api.workflowStatus()]);
    const kpi = document.querySelectorAll('#panel-dashboard .grid.grid-cols-4.gap-4.mb-6 > div');
    if (kpi[0]) {
      kpi[0].querySelector('.text-3xl').textContent = dash.pending_publish;
      kpi[0].querySelector('.text-xs.text-\\[\\#5e6ad2\\]') &&
        (kpi[0].querySelector('.text-xs:last-child').textContent = `${dash.pending_publish} 篇待处理`);
    }
    if (kpi[1]) kpi[1].querySelector('.text-3xl').textContent = dash.published_today;
    if (kpi[2]) {
      kpi[2].querySelector('.text-3xl').textContent = dash.collected_today;
      const sub = kpi[2].querySelector('.text-xs.text-gray-500');
      if (sub) sub.textContent = `去重过滤 ${dash.dedup_filtered} 篇`;
    }
    if (kpi[3]) {
      kpi[3].querySelector('.text-3xl').textContent = `${dash.cpu_percent}%`;
      const sub = kpi[3].querySelector('.text-xs.text-yellow-400');
      if (sub)
        sub.textContent = `CPU · 并发 ${dash.concurrency.running}/${dash.concurrency.max}`;
    }

    const wfContainer = document.querySelector('#panel-dashboard .workflow-step')?.parentElement;
    if (wfContainer && wf.stages) {
      const statusMap = {
        running: { cls: 'bg-green-500/10 text-green-400', text: '运行中' },
        done: { cls: 'bg-green-500/10 text-green-400', text: '完成' },
        waiting: { cls: 'bg-yellow-500/10 text-yellow-400', text: '等待中' },
        idle: { cls: 'bg-[#232329] text-gray-300', text: '空闲' },
      };
      wfContainer.querySelectorAll('.workflow-step').forEach((el, i) => {
        const st = wf.stages[i];
        if (!st) return;
        const badge = el.querySelector('.mt-2.inline-flex');
        const m = statusMap[st.status] || statusMap.idle;
        if (badge) {
          badge.className = `mt-2 inline-flex items-center font-medium text-xs rounded-md px-2 py-0.5 ${m.cls}`;
          badge.textContent = m.text;
        }
        let preview = el.querySelector('.stage-preview');
        if (!preview) {
          preview = document.createElement('div');
          preview.className = 'stage-preview min-w-0';
          el.appendChild(preview);
        }
        preview.innerHTML = renderStagePreview(st);
      });
    }
    renderWorkflowLiveDetail(wf);
    ensureGenerateStream(wf.active_task);

    const recentList = $('#recent-articles-list') || document.querySelector('#panel-dashboard .space-y-3');
    if (recentList && dash.recent_articles) {
      recentList.innerHTML = dash.recent_articles
        .map(
          (a) => `
        <div class="flex items-center justify-between py-2 border-b border-gray-800 last:border-0 cursor-pointer hover:bg-[#232329]/50 rounded-lg px-1 -mx-1 transition-colors article-row" data-article-id="${a.id}">
          <div class="min-w-0 flex-1">
            <div class="text-sm text-white truncate">${escapeHtml(a.title)}</div>
            <div class="text-xs text-gray-500 mt-0.5">来源: ${escapeHtml(a.source || '—')}</div>
          </div>
          ${badge(a.status)}
        </div>`
        )
        .join('') || '<div class="text-sm text-gray-500">暂无文章</div>';
    }

    const apiList = document.querySelectorAll('#panel-dashboard .space-y-3')[1];
    if (apiList && dash.external_apis) {
      apiList.innerHTML = dash.external_apis
        .map((a) => {
          const color =
            a.status === 'ok' ? 'bg-green-400' : a.status === 'mock' ? 'bg-yellow-400' : 'bg-gray-500';
          return `<div class="flex items-center justify-between">
            <div class="flex items-center gap-2">
              <span class="w-2 h-2 rounded-lg ${color}"></span>
              <span class="text-sm text-gray-300">${escapeHtml(a.name)}</span>
            </div>
            <span class="text-xs text-gray-500">${escapeHtml(formatApiDetail(a))}</span>
          </div>`;
        })
        .join('');
    }
  }

  function accountAuthBadge(authType) {
    const isCookie = authType === 'cookie';
    return `<span class="inline-flex items-center font-medium text-xs rounded-md px-2 py-0.5 ${isCookie ? 'bg-yellow-500/10 text-yellow-400' : 'bg-[#5e6ad2]/10 text-[#5e6ad2]'}">${isCookie ? 'Cookie 登录' : 'AppID/Secret'}</span>`;
  }

  function accountStatusBadge(status) {
    if (status === 'active') {
      return '<span class="inline-flex items-center gap-1.5 font-medium text-xs rounded-md px-2 py-0.5 bg-green-500/10 text-green-400"><span class="w-1.5 h-1.5 rounded-lg bg-green-400 shrink-0"></span>正常</span>';
    }
    return '<span class="inline-flex items-center gap-1.5 font-medium text-xs rounded-md px-2 py-0.5 bg-yellow-500/10 text-yellow-400"><span class="w-1.5 h-1.5 rounded-lg bg-yellow-400 shrink-0"></span>Token 过期</span>';
  }

  function renderAccountAvatar(account) {
    const name = account.name || '?';
    const initial = escapeHtml(name[0]);
    if (account.avatar_url) {
      return `<img src="${escapeHtml(account.avatar_url)}" alt="${escapeHtml(name)}" class="w-9 h-9 rounded-lg object-cover border border-gray-800 bg-[#232329] shrink-0" loading="lazy" />`;
    }
    return `<div class="w-9 h-9 rounded-lg bg-[#5e6ad2]/15 border border-[#5e6ad2]/25 flex items-center justify-center text-[#5e6ad2] text-xs font-semibold shrink-0">${initial}</div>`;
  }

  function renderAccountActions(account) {
    const refreshBtn =
      account.status !== 'active'
        ? `<button type="button" data-action="refresh-account" data-id="${account.id}" class="account-action-btn account-action-btn--warn">刷新</button>`
        : '';
    return `<div class="inline-flex items-center justify-end gap-2.5 flex-wrap">
      <button type="button" data-action="test-account" data-id="${account.id}" class="account-action-btn account-action-btn--ghost">检测</button>
      <button type="button" data-action="edit-account" data-id="${account.id}" class="account-action-btn account-action-btn--accent">编辑</button>
      ${refreshBtn}
      <button type="button" data-action="delete-account" data-id="${account.id}" class="account-action-btn account-action-btn--danger">删除</button>
    </div>`;
  }

  function updateAccountStats(accounts) {
    const totalEl = $('#accounts-stat-total');
    const activeEl = $('#accounts-stat-active');
    const staleEl = $('#accounts-stat-stale');
    const countEl = $('#accounts-list-count');
    const activeCount = accounts.filter((a) => a.status === 'active').length;
    const staleCount = accounts.filter((a) => a.status !== 'active').length;
    if (totalEl) totalEl.textContent = accounts.length;
    if (activeEl) activeEl.textContent = activeCount;
    if (staleEl) staleEl.textContent = staleCount;
    if (countEl) countEl.textContent = accounts.length ? `共 ${accounts.length} 个` : '暂无账号';
  }

  async function loadAccounts() {
    const tbody = $('#accounts-table-body');
    let accounts = [];
    try {
      const data = await Api.accounts();
      accounts = Array.isArray(data?.accounts) ? data.accounts : [];
      accountsCache = accounts;
      updateAccountStats(accounts);
    } catch (err) {
      console.warn('loadAccounts failed', err);
      showToast('账号列表加载失败，请确认后端已启动', 'error');
      if (tbody) {
        tbody.innerHTML =
          '<tr><td colspan="6" class="px-6 py-8 text-center text-red-400/80">账号加载失败，请重启后端后重试</td></tr>';
      }
      return;
    }

    if (!tbody) {
      console.warn('loadAccounts: #accounts-table-body not found');
      return;
    }

    try {
      tbody.innerHTML =
        accounts
          .map(
            (a) => `
      <tr class="border-b border-gray-800 last:border-b-0 hover:bg-[#232329]/60 transition-colors duration-200 group">
        <td class="px-6 py-6 align-middle">
          <div class="flex items-center gap-3 min-w-0">
            ${renderAccountAvatar(a)}
            <div class="min-w-0 space-y-1">
              <div class="text-sm font-medium leading-snug text-white truncate group-hover:text-[#6b7bf2] transition-colors duration-200" title="${escapeHtml(a.name)}">${escapeHtml(a.name)}</div>
              ${a.account_slogan ? `<div class="text-[11px] leading-relaxed text-gray-500 truncate" title="${escapeHtml(a.account_slogan)}">${escapeHtml(a.account_slogan)}</div>` : ''}
            </div>
          </div>
        </td>
        <td class="px-6 py-6 align-middle whitespace-nowrap">${accountAuthBadge(a.auth_type)}</td>
        <td class="px-6 py-6 align-middle log-line text-gray-500 text-xs whitespace-nowrap">${escapeHtml(a.app_id_masked || '—')}</td>
        <td class="px-6 py-6 align-middle whitespace-nowrap">${accountStatusBadge(a.status)}</td>
        <td class="px-6 py-6 align-middle text-gray-500 text-xs whitespace-nowrap">${formatTime(a.last_refresh)}</td>
        <td class="px-6 py-6 align-middle text-right">${renderAccountActions(a)}</td>
      </tr>`
          )
          .join('') ||
        '<tr><td colspan="6" class="px-6 py-12 text-center"><div class="text-gray-500 text-sm">暂无账号</div><div class="text-xs text-gray-600 mt-1">点击右上角「添加账号」开始绑定</div></td></tr>';
    } catch (err) {
      console.warn('loadAccounts render failed', err);
      showToast('账号列表渲染失败', 'error');
      tbody.innerHTML =
        '<tr><td colspan="6" class="px-6 py-8 text-center text-red-400/80">账号渲染失败，请刷新页面</td></tr>';
    }
    populateProfileAccountSelect();
    populateStartTaskSelect();
    populateArticlesAccountFilter();
  }

  function profileSourceLabel(p) {
    const rss = (p.rss_feeds || []).length;
    const crawl = (p.crawl_urls || []).length;
    const parts = [];
    if (rss) parts.push(`RSS×${rss}`);
    if (crawl) parts.push(`爬虫×${crawl}`);
    return parts.length ? parts.join(' · ') : '全局配置';
  }

  const CRON_PRESET_OPTIONS = [
    { value: '', label: '不定时' },
    { value: '0 6 * * *', label: '每天 6:00' },
    { value: '0 8 * * *', label: '每天 8:00' },
    { value: '0 9 * * *', label: '每天 9:00' },
    { value: '0 12 * * *', label: '每天 12:00' },
    { value: '0 18 * * *', label: '每天 18:00' },
    { value: '0 21 * * *', label: '每天 21:00' },
    { value: '0 8 * * 1-5', label: '工作日 8:00' },
    { value: '0 12 * * 1-5', label: '工作日 12:00' },
    { value: '0 18 * * 1-5', label: '工作日 18:00' },
    { value: '0 8 * * 1', label: '每周一 8:00' },
    { value: '0 9 * * 1', label: '每周一 9:00' },
  ];

  function normalizeScheduleCron(cron) {
    if (!cron || cron === '—') return '';
    return String(cron).trim();
  }

  function scheduleCronLabel(cron) {
    const normalized = normalizeScheduleCron(cron);
    if (!normalized) return '—';
    const preset = CRON_PRESET_OPTIONS.find((o) => o.value === normalized);
    return preset ? preset.label : normalized;
  }

  function updateProfileScheduleCustomVisibility() {
    const preset = $('#profile-schedule-preset')?.value;
    const wrap = $('#profile-schedule-custom-wrap');
    if (!wrap) return;
    if (preset === 'custom') wrap.classList.remove('hidden');
    else wrap.classList.add('hidden');
  }

  function setProfileScheduleCron(cron) {
    const normalized = normalizeScheduleCron(cron);
    const sel = $('#profile-schedule-preset');
    const customInput = $('#profile-schedule-cron-custom');
    if (!sel) return;
    const known = CRON_PRESET_OPTIONS.some((o) => o.value === normalized);
    if (!normalized) {
      sel.value = '';
      if (customInput) customInput.value = '';
    } else if (known) {
      sel.value = normalized;
      if (customInput) customInput.value = '';
    } else {
      sel.value = 'custom';
      if (customInput) customInput.value = normalized;
    }
    updateProfileScheduleCustomVisibility();
  }

  function getProfileScheduleCronFromForm() {
    const preset = $('#profile-schedule-preset')?.value;
    if (!preset) return null;
    if (preset === 'custom') {
      const custom = $('#profile-schedule-cron-custom')?.value?.trim();
      return custom || null;
    }
    return preset;
  }

  function populateProfileAccountSelect(selectedId) {
    const sel = $('#profile-account');
    if (!sel) return;
    sel.innerHTML =
      '<option value="">请选择公众号</option>' +
      accountsCache
        .map((a) => `<option value="${a.id}"${selectedId === a.id ? ' selected' : ''}>${escapeHtml(a.name)}</option>`)
        .join('');
  }

  function populateStartTaskSelect() {
    const sel = $('#start-task-profile');
    if (!sel) return;
    const current = sel.value;
    const enabled = profilesCache.filter((p) => p.enabled);
    sel.innerHTML =
      (enabled.length
        ? '<option value="">默认流水线</option>'
        : '<option value="">请先创建流水线</option>') +
      enabled
        .map((p) => `<option value="${p.id}">${escapeHtml(p.name)} · ${escapeHtml(p.account_name || '')}</option>`)
        .join('');
    if (current && [...sel.options].some((o) => o.value === current)) {
      sel.value = current;
    } else if (enabled.length) {
      sel.value = String(enabled[0].id);
    }
  }

  function openProfileModal(profile) {
    const backdrop = $('#profile-modal-backdrop');
    const modal = $('#profile-modal');
    const title = $('#profile-modal-title');
    if (!modal) return;
    populateProfileAccountSelect(profile?.account_id);
    $('#profile-id').value = profile?.id || '';
    $('#profile-name').value = profile?.name || '';
    $('#profile-account').value = profile?.account_id || '';
    $('#profile-rss-feeds').value = (profile?.rss_feeds || []).join('\n');
    $('#profile-crawl-urls').value = (profile?.crawl_urls || []).join('\n');
    setProfileScheduleCron(profile?.schedule_cron);
    $('#profile-prompt-override').value = profile?.prompt_override || '';
    const footerFollow = $('#profile-footer-follow');
    if (footerFollow) {
      footerFollow.value =
        profile?.footer_follow_enabled === true ? '1' : profile?.footer_follow_enabled === false ? '0' : '';
    }
    const footerMindmap = $('#profile-footer-mindmap');
    if (footerMindmap) {
      footerMindmap.value =
        profile?.footer_mindmap_enabled === true ? '1' : profile?.footer_mindmap_enabled === false ? '0' : '';
    }
    const footerCardStyle = $('#profile-footer-card-style');
    if (footerCardStyle) footerCardStyle.value = profile?.footer_card_style || '';
    const toggle = $('#profile-enabled-toggle');
    if (toggle) setToggle(toggle, profile ? profile.enabled : true);
    if (title) title.textContent = profile ? '编辑流水线' : '新建流水线';
    backdrop?.classList.remove('hidden');
    modal.classList.remove('hidden');
  }

  function closeProfileModal() {
    $('#profile-modal-backdrop')?.classList.add('hidden');
    $('#profile-modal')?.classList.add('hidden');
  }

  async function loadProfiles() {
    const tbody = getProfilesTableBody();
    let profiles = [];
    try {
      const data = await Api.profiles();
      profiles = Array.isArray(data?.profiles) ? data.profiles : [];
      profilesCache = profiles;
      try {
        populateStartTaskSelect();
      } catch (err) {
        console.warn('populateStartTaskSelect failed', err);
      }
    } catch (err) {
      console.warn('loadProfiles failed', err);
      showToast('流水线加载失败，请确认后端已重启', 'error');
      if (tbody) {
        tbody.innerHTML =
          '<tr><td colspan="6" class="px-5 py-8 text-center text-red-400/80">流水线加载失败，请重启后端后重试</td></tr>';
      }
      return;
    }

    if (!tbody) {
      console.warn('loadProfiles: #panel-tasks #profiles-table-body not found');
      return;
    }

    const countEl = $('#tasks-tab-pipeline-badge');
    if (countEl) {
      if (profiles.length) {
        countEl.textContent = `共 ${profiles.length} 条`;
        countEl.classList.remove('hidden');
      } else {
        countEl.textContent = '';
        countEl.classList.add('hidden');
      }
    }

    try {
      tbody.innerHTML =
        profiles
          .map(
            (p) => `<tr class="border-b border-gray-800 hover:bg-[#232329]">
          <td class="px-5 py-3 text-white">${escapeHtml(p.name)}</td>
          <td class="px-5 py-3">${escapeHtml(p.account_name || '—')}</td>
          <td class="px-5 py-3 text-gray-500 text-xs">${escapeHtml(profileSourceLabel(p))}</td>
          <td class="px-5 py-3 text-gray-500 text-xs">${escapeHtml(scheduleCronLabel(p.schedule_cron))}</td>
          <td class="px-5 py-3">${p.enabled ? '<span class="inline-flex items-center font-medium text-xs rounded-md px-2 py-0.5 bg-green-500/10 text-green-400">启用</span>' : '<span class="inline-flex items-center font-medium text-xs rounded-md px-2 py-0.5 bg-gray-500/10 text-gray-400">停用</span>'}</td>
          <td class="px-5 py-4 text-right whitespace-nowrap">
            <button data-action="run-profile" data-id="${p.id}" class="text-xs text-green-400 hover:text-green-300 mr-3">运行</button>
            <button data-action="edit-profile" data-id="${p.id}" class="text-xs text-[#5e6ad2] hover:text-[#6b7bf2] mr-3">编辑</button>
            <button data-action="delete-profile" data-id="${p.id}" class="text-xs text-gray-500 hover:text-white">删除</button>
          </td>
        </tr>`
          )
          .join('') ||
        '<tr><td colspan="6" class="px-5 py-8 text-center text-gray-500">暂无流水线，点击「新建流水线」创建</td></tr>';
    } catch (err) {
      console.warn('loadProfiles render failed', err);
      showToast('流水线列表渲染失败', 'error');
      tbody.innerHTML =
        '<tr><td colspan="6" class="px-5 py-8 text-center text-red-400/80">流水线渲染失败，请刷新页面</td></tr>';
    }
  }

  async function saveProfileFromForm(e) {
    e.preventDefault();
    const id = $('#profile-id')?.value;
    const toggle = $('#profile-enabled-toggle');
    const data = {
      name: $('#profile-name')?.value?.trim(),
      account_id: parseInt($('#profile-account')?.value, 10),
      rss_feeds: ($('#profile-rss-feeds')?.value || '').split('\n').map((s) => s.trim()).filter(Boolean),
      crawl_urls: ($('#profile-crawl-urls')?.value || '').split('\n').map((s) => s.trim()).filter(Boolean),
      schedule_cron: getProfileScheduleCronFromForm(),
      prompt_override: $('#profile-prompt-override')?.value?.trim() || null,
      footer_follow_enabled: (() => {
        const v = $('#profile-footer-follow')?.value;
        if (v === '1') return true;
        if (v === '0') return false;
        return null;
      })(),
      footer_mindmap_enabled: (() => {
        const v = $('#profile-footer-mindmap')?.value;
        if (v === '1') return true;
        if (v === '0') return false;
        return null;
      })(),
      footer_card_style: $('#profile-footer-card-style')?.value || null,
      enabled: toggle?.dataset.on === 'true',
    };
    if (!data.name || !data.account_id) {
      alert('请填写流水线名称并选择目标账号');
      return;
    }
    try {
      if (id) await Api.updateProfile(parseInt(id, 10), data);
      else await Api.createProfile(data);
      closeProfileModal();
      await loadProfiles();
    } catch (err) {
      alert('保存流水线失败：' + (err.message || err));
    }
  }

  function populateArticlesAccountFilter() {
    const sel = $('#articles-account-filter');
    const editSel = $('#article-edit-account');
    if (!sel && !editSel) return;
    const options = accountsCache
      .map((a) => `<option value="${a.id}">${escapeHtml(a.name)}</option>`)
      .join('');
    if (sel) {
      const val = sel.value;
      sel.innerHTML = `<option value="">全部账号</option>${options}`;
      if (val) sel.value = val;
    }
    if (editSel) {
      const val = editSel.value;
      editSel.innerHTML = `<option value="">无</option>${options}`;
      if (val) editSel.value = val;
    }
  }

  function looksLikeHtml(content) {
    return /<(html|body|div|p|h[1-6]|section|article|span|ul|ol|li|table|thead|tbody|tr|td|th|br|strong|em|a|img|blockquote|pre|code)\b/i.test(
      content || ''
    );
  }

  function escapeSrcdoc(content) {
    return String(content || '')
      .replace(/&/g, '&amp;')
      .replace(/"/g, '&quot;');
  }

  function wrapHtmlForPreview(content) {
    const trimmed = String(content || '').trim();
    if (/<html[\s>]/i.test(trimmed)) return trimmed;
    return `<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
      *{box-sizing:border-box;}
      body{font-family:-apple-system,BlinkMacSystemFont,"Helvetica Neue","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
        padding:20px 16px 32px;line-height:1.75;color:#3f3f3f;margin:0 auto;max-width:100%;background:#fff;}
      img{max-width:100%;height:auto;}
      section{max-width:100%;}
    </style></head><body>${trimmed}</body></html>`;
  }

  async function formatContentForPreview(content) {
    const text = String(content || '').trim();
    if (!text) return '';
    if (text.includes('data-wechat-formatted')) return text;
    try {
      const res = await Api.formatWechat(text);
      return res.html || text;
    } catch {
      return text;
    }
  }

  function renderArticleContentHtml(content) {
    const text = String(content || '').trim();
    if (!text) return '<div class="text-sm text-gray-500">暂无正文</div>';
    return `<iframe sandbox="" title="文章预览" class="w-full min-h-[520px] bg-white rounded-lg border border-gray-700" srcdoc="${escapeSrcdoc(wrapHtmlForPreview(text))}"></iframe>`;
  }

  function renderCoverThumb(coverUrl, title) {
    const boxClass =
      'w-14 h-14 rounded-lg border border-gray-800 bg-[#232329] shrink-0 overflow-hidden';
    if (!coverUrl) {
      return `<div class="${boxClass} flex items-center justify-center text-[10px] text-gray-600">无</div>`;
    }
    const alt = escapeHtml(title || '封面');
    return `<div class="${boxClass}"><img src="${escapeHtml(coverUrl)}" alt="${alt}" class="block w-full h-full object-cover" loading="lazy" /></div>`;
  }

  async function loadArticles(page = articlesPage) {
    const tbody = $('#articles-table-body');
    const search = $('#articles-search')?.value?.trim() || '';
    const status = $('#articles-status-filter')?.value || '';
    const accountId = $('#articles-account-filter')?.value;
    articlesPage = page;
    try {
      const params = { page: articlesPage, page_size: ARTICLES_PAGE_SIZE };
      if (search) params.search = search;
      if (status) params.status = status;
      if (accountId) params.account_id = parseInt(accountId, 10);
      const data = await Api.articles(params);
      articlesTotal = data.total || 0;
      const articles = data.articles || [];
      if (tbody) {
        tbody.innerHTML =
          articles
            .map(
              (a) => `<tr class="border-b border-gray-800 hover:bg-[#232329]/60 transition-colors duration-200 group">
              <td class="px-4 py-4 align-middle w-[96px]">${renderCoverThumb(a.cover_url, a.title)}</td>
              <td class="px-4 py-3.5 align-middle min-w-0 max-w-md">
                <div class="text-sm text-white font-medium truncate group-hover:text-[#6b7bf2] transition-colors duration-200" title="${escapeHtml(a.title)}">${escapeHtml(a.title)}</div>
                ${renderArticleExcerpt(a.content_preview)}
              </td>
              <td class="px-4 py-3.5 align-middle w-[100px] max-w-[120px]">
                <span class="block text-sm text-gray-400 whitespace-nowrap truncate" title="${escapeHtml(a.account_name || '—')}">${escapeHtml(a.account_name || '—')}</span>
              </td>
              <td class="px-4 py-3.5 align-middle w-[120px]">${badge(a.status)}</td>
              <td class="px-4 py-3.5 align-middle w-[148px]">${renderSourceBadge(a.source)}</td>
              <td class="px-4 py-3.5 align-middle w-[100px] text-gray-500 text-xs whitespace-nowrap">${formatTime(a.created_at)}</td>
              <td class="px-4 py-3.5 align-middle text-right whitespace-nowrap w-[148px]">
                <button type="button" data-action="preview-article" data-id="${a.id}" class="text-xs text-[#5e6ad2] hover:text-[#6b7bf2] mr-3 transition-colors duration-200">预览</button>
                <button type="button" data-action="edit-article" data-id="${a.id}" class="text-xs text-gray-400 hover:text-white mr-3 transition-colors duration-200">编辑</button>
                <button type="button" data-action="delete-article" data-id="${a.id}" class="text-xs text-gray-500 hover:text-red-400 transition-colors duration-200">删除</button>
              </td>
            </tr>`
            )
            .join('') ||
          '<tr><td colspan="7" class="px-5 py-8 text-center text-gray-500">暂无文章，运行任务或点击「新建文章」</td></tr>';
      }
      updateArticlesPagination();
    } catch (err) {
      console.warn('loadArticles failed', err);
      if (tbody) {
        tbody.innerHTML =
          '<tr><td colspan="7" class="px-5 py-8 text-center text-red-400/80">文章加载失败，请重启后端后重试</td></tr>';
      }
    }
  }

  function updateArticlesPagination() {
    const totalPages = Math.max(1, Math.ceil(articlesTotal / ARTICLES_PAGE_SIZE));
    const info = $('#articles-page-info');
    if (info) info.textContent = `共 ${articlesTotal} 篇 · 第 ${articlesPage}/${totalPages} 页`;
    const prev = $('#articles-prev-page');
    const next = $('#articles-next-page');
    if (prev) prev.disabled = articlesPage <= 1;
    if (next) next.disabled = articlesPage >= totalPages;
  }

  async function openArticlePreview(id) {
    const articleId = Number(id);
    if (!Number.isFinite(articleId) || articleId <= 0) {
      alert('无效的文章 ID');
      return;
    }
    const backdrop = $('#article-preview-backdrop');
    const modal = $('#article-preview-modal');
    const titleEl = $('#article-preview-title');
    const body = $('#article-preview-body');
    if (!modal || !body) {
      alert('预览弹窗未加载，请刷新页面后重试');
      return;
    }
    if (titleEl) titleEl.textContent = '加载中…';
    body.innerHTML = '<div class="text-sm text-gray-500">加载中…</div>';
    backdrop?.classList.remove('hidden');
    modal.classList.remove('hidden');
    try {
      const art = await Api.article(articleId, true);
      if (titleEl) titleEl.textContent = art.title || '文章预览';
      const rawContent = art.content || art.content_preview || '';
      const previewContent = await formatContentForPreview(rawContent);
      body.innerHTML = `
        ${art.cover_url ? `<div class="mb-4"><img src="${escapeHtml(art.cover_url)}" alt="封面" class="w-full max-h-48 object-cover rounded-lg border border-gray-800" /></div>` : ''}
        <div class="flex items-center gap-2 mb-4">${badge(art.status)}<span class="text-xs text-gray-500">${escapeHtml(art.account_name || art.source || '—')}</span></div>
        ${art.summary ? `<div class="text-sm text-gray-400 mb-4 pb-4 border-b border-gray-800">${escapeHtml(art.summary)}</div>` : ''}
        ${renderArticleContentHtml(previewContent)}`;
    } catch (err) {
      if (titleEl) titleEl.textContent = '文章预览';
      body.innerHTML = `<div class="text-sm text-red-400">加载失败: ${escapeHtml(err.message || String(err))}</div>`;
    }
  }

  function closeArticlePreview() {
    $('#article-preview-backdrop')?.classList.add('hidden');
    $('#article-preview-modal')?.classList.add('hidden');
  }

  function openArticleEditModal(article) {
    const backdrop = $('#article-edit-backdrop');
    const modal = $('#article-edit-modal');
    populateArticlesAccountFilter();
    $('#article-edit-id').value = article?.id || '';
    $('#article-edit-name').value = article?.title || '';
    $('#article-edit-status').value = article?.status || 'draft';
    $('#article-edit-summary').value = article?.summary || '';
    $('#article-edit-content').value = article?.content || '';
    if (article?.account_id) $('#article-edit-account').value = String(article.account_id);
    else if ($('#article-edit-account')) $('#article-edit-account').value = '';
    $('#article-edit-title').textContent = article ? '编辑文章' : '新建文章';
    backdrop?.classList.remove('hidden');
    modal?.classList.remove('hidden');
  }

  async function openArticleEdit(id) {
    try {
      const art = await Api.article(id, true);
      openArticleEditModal(art);
    } catch (err) {
      alert('加载文章失败：' + (err.message || err));
    }
  }

  function closeArticleEditModal() {
    $('#article-edit-backdrop')?.classList.add('hidden');
    $('#article-edit-modal')?.classList.add('hidden');
  }

  async function saveArticleFromForm(e) {
    e.preventDefault();
    const id = $('#article-edit-id')?.value;
    const accountVal = $('#article-edit-account')?.value;
    const data = {
      title: $('#article-edit-name')?.value?.trim(),
      status: $('#article-edit-status')?.value || 'draft',
      summary: $('#article-edit-summary')?.value?.trim() || null,
      content: $('#article-edit-content')?.value || '',
      account_id: accountVal ? parseInt(accountVal, 10) : null,
    };
    if (!data.title) {
      alert('请填写文章标题');
      return;
    }
    try {
      if (id) await Api.updateArticle(parseInt(id, 10), data);
      else await Api.createArticle(data);
      closeArticleEditModal();
      await loadArticles();
    } catch (err) {
      alert('保存文章失败：' + (err.message || err));
    }
  }

  function taskProfileLabel(t) {
    if (t.profile_name) return escapeHtml(t.profile_name);
    if (t.account_name) return escapeHtml(t.account_name);
    return '—';
  }

  function renderTaskCard(t, expanded = false) {
    const stages = ['collect', 'generate', 'cover', 'quality', 'publish'];
    const labels = ['采集', 'AI 生成', '封面生成', '质量检查', '发布'];
    const bars = stages
      .map((s, i) => {
        const pct = t[`progress_${s}`] || 0;
        const color = pct >= 100 ? 'bg-green-400' : pct > 0 ? 'bg-[#5e6ad2]' : 'bg-gray-600';
        return `<div>
          <div class="flex justify-between text-xs mb-1"><span class="text-gray-400">${labels[i]}</span><span class="${pct > 0 ? 'text-[#5e6ad2]' : 'text-gray-500'}">${pct}%</span></div>
          <div class="h-1.5 bg-[#0e0e10] rounded-lg overflow-hidden"><div class="h-full ${color} rounded-lg" style="width:${pct}%"></div></div>
        </div>`;
      })
      .join('');

    const isActive = t.status === 'running' || t.status === 'queued';
    const isExpanded = expanded || expandedTasks.has(t.id);
    const detailsHtml = t.step_details ? renderStepDetailsCards(t.step_details, isActive) : '';
    return `<div class="bg-[#1a1a1e] rounded-lg border border-gray-800 p-5" data-task-id="${t.id}">
      <div class="flex items-center justify-between mb-4">
        <div class="flex items-center gap-3 cursor-pointer task-toggle" data-task-id="${t.id}">
          ${taskBadge(t.status)}
          <span class="text-sm font-medium text-white">任务 #${t.id}</span>
          <span class="text-xs text-gray-500">${t.trigger_type === 'cron' ? 'Cron 定时' : '手动触发'} · ${formatTime(t.created_at)}</span>
          ${t.profile_name ? `<span class="text-xs text-[#5e6ad2]">${escapeHtml(t.profile_name)}</span>` : ''}
          ${detailsHtml ? `<span class="text-xs text-gray-600">${isExpanded ? '▾' : '▸'} 详情</span>` : ''}
        </div>
        <div class="flex gap-2">
          ${isActive ? `<button data-action="pause-task" data-id="${t.id}" class="h-7 px-3 text-xs font-medium rounded-lg bg-[#1a1a1e] text-white border border-gray-700 hover:bg-[#232329]">暂停</button>` : ''}
          ${isActive ? `<button data-action="cancel-task" data-id="${t.id}" class="h-7 px-3 text-xs font-medium rounded-lg bg-red-500/10 text-red-400 border border-red-500/20 hover:bg-red-500/20">取消</button>` : ''}
        </div>
      </div>
      <div class="grid grid-cols-5 gap-3 mb-4">${bars}</div>
      <div class="text-xs text-gray-500 mb-3">${escapeHtml(t.message || '')} · 采集 ${t.collected_count || 0} · 发布 ${t.published_count || 0}${t.profile_name ? ' · 流水线 ' + escapeHtml(t.profile_name) : ''}${t.account_name ? ' · ' + escapeHtml(t.account_name) : ''}</div>
      ${detailsHtml ? `<div class="task-step-details space-y-2 ${isExpanded ? '' : 'hidden'}">${detailsHtml}</div>` : ''}
    </div>`;
  }

  function renderTaskHistoryRow(t) {
    return `<tr class="border-b border-gray-800 task-row-expandable hover:bg-[#232329]/40 transition-colors duration-200 cursor-pointer" data-task-id="${t.id}">
          <td class="px-5 py-3.5 align-middle log-line whitespace-nowrap">#${t.id}</td>
          <td class="px-5 py-3.5 align-middle text-xs min-w-0 max-w-[200px]">
            <span class="block truncate" title="${taskProfileLabel(t)}">${taskProfileLabel(t)}</span>
          </td>
          <td class="px-5 py-3.5 align-middle whitespace-nowrap">${t.trigger_type === 'cron' ? '定时' : '手动'}</td>
          <td class="px-5 py-3.5 align-middle whitespace-nowrap">${taskBadge(t.status)}</td>
          <td class="px-5 py-3.5 align-middle whitespace-nowrap tabular-nums">${t.collected_count || 0} / ${t.published_count || 0}</td>
          <td class="px-5 py-3.5 align-middle text-gray-500 whitespace-nowrap">${taskDuration(t)}</td>
          <td class="px-5 py-3.5 align-middle text-gray-500 whitespace-nowrap text-xs">${formatTime(t.created_at)}</td>
        </tr>
        <tr class="task-detail-row hidden border-b border-gray-800" data-task-detail="${t.id}">
          <td colspan="7" class="px-5 py-4 bg-[#0e0e10]">
            <div class="grid grid-cols-2 gap-2">${t.step_details ? renderStepDetailsCards(t.step_details, true) : '<span class="text-xs text-gray-500">无步骤详情</span>'}</div>
          </td>
        </tr>`;
  }

  function updateTasksHistoryPagination() {
    const totalPages = Math.max(1, Math.ceil(tasksHistoryTotal / tasksHistoryPageSize));
    const info = $('#tasks-history-page-info');
    if (info) {
      info.textContent =
        tasksHistoryTotal > 0
          ? `共 ${tasksHistoryTotal} 条 · 第 ${tasksHistoryPage}/${totalPages} 页`
          : '暂无历史记录';
    }
    const prev = $('#tasks-history-prev-page');
    const next = $('#tasks-history-next-page');
    if (prev) prev.disabled = tasksHistoryPage <= 1;
    if (next) next.disabled = tasksHistoryPage >= totalPages || tasksHistoryTotal === 0;
    const sizeSelect = $('#tasks-history-page-size');
    if (sizeSelect && String(sizeSelect.value) !== String(tasksHistoryPageSize)) {
      sizeSelect.value = String(tasksHistoryPageSize);
    }
  }

  async function loadTasks(historyPage = tasksHistoryPage) {
    tasksHistoryPage = historyPage;
    const pageSizeSelect = $('#tasks-history-page-size');
    if (pageSizeSelect) {
      const parsed = parseInt(pageSizeSelect.value, 10);
      if (Number.isFinite(parsed) && parsed > 0) tasksHistoryPageSize = parsed;
    }

    let active;
    let history;
    const historyRes = await Api.tasks({
      scope: 'history',
      page: tasksHistoryPage,
      page_size: tasksHistoryPageSize,
    });
    if (historyRes.total != null) {
      const activeRes = await Api.tasks({ scope: 'active' });
      active = activeRes.tasks || [];
      history = historyRes.tasks || [];
      tasksHistoryTotal = historyRes.total;
    } else {
      const { tasks } = await Api.tasks();
      active = tasks.filter((t) => t.status === 'running' || t.status === 'queued');
      const allHistory = tasks.filter((t) => t.status !== 'running' && t.status !== 'queued');
      tasksHistoryTotal = allHistory.length;
      const start = (tasksHistoryPage - 1) * tasksHistoryPageSize;
      history = allHistory.slice(start, start + tasksHistoryPageSize);
    }

    const totalPages = Math.max(1, Math.ceil(tasksHistoryTotal / tasksHistoryPageSize));
    if (tasksHistoryTotal > 0 && tasksHistoryPage > totalPages) {
      await loadTasks(totalPages);
      return;
    }

    const activeContainer = $('#active-tasks-list');
    if (activeContainer) {
      activeContainer.innerHTML =
        active.map(renderTaskCard).join('') ||
        '<div class="text-sm text-gray-500 bg-[#1a1a1e] rounded-lg border border-gray-800 p-5">暂无运行中任务</div>';
      restoreGenerateStreamDom();
    }

    const activeBadge = $('#tasks-tab-active-badge');
    if (activeBadge) {
      if (active.length) {
        activeBadge.textContent = String(active.length);
        activeBadge.classList.remove('hidden');
      } else {
        activeBadge.textContent = '';
        activeBadge.classList.add('hidden');
      }
    }

    const histBody = getTasksHistoryBody();
    if (histBody) {
      histBody.innerHTML =
        history.map(renderTaskHistoryRow).join('') ||
        '<tr><td colspan="7" class="px-5 py-10 text-center text-gray-500">暂无历史</td></tr>';
    }
    updateTasksHistoryPagination();
  }

  async function loadLogs() {
    const level = $('#log-filter')?.value || 'all';
    const { logs } = await Api.logs(level === 'all' ? null : level);
    const container = $('#log-container');
    if (!container) return;
    container.innerHTML = logs
      .map((l) => {
        const ts = l.created_at ? new Date(l.created_at).toLocaleTimeString('zh-CN', { hour12: false }) : '--:--:--';
        const colors = { info: 'text-blue-400', warn: 'text-yellow-400', error: 'text-red-400', debug: 'text-gray-400' };
        return `<div class="log-line text-gray-500 mb-1" data-level="${l.level}"><span class="text-gray-600">[${ts}]</span> <span class="${colors[l.level] || 'text-blue-400'}">${l.level.toUpperCase()}</span>  ${escapeHtml(l.module)} · ${escapeHtml(l.message)}</div>`;
      })
      .join('') || '<div class="log-line text-gray-500">暂无日志</div>';
    container.scrollTop = container.scrollHeight;
  }

  async function loadSettings() {
    const { settings } = await Api.settings();
    settingsCache = settings;

    setToggle(document.querySelector('[data-target="rss-body"]'), settings['collect.rss_enabled']);
    setToggle(document.querySelector('[data-target="crawl-body"]'), settings['collect.crawl_enabled']);
    setToggle($('#model-text .toggle-btn'), settings['models.text_enabled']);
    setToggle($('#model-reason .toggle-btn'), settings['models.reason_enabled']);
    setToggle($('#model-image .toggle-btn'), settings['models.image_enabled']);
    setToggle($('#scheduler-master'), settings['schedule.enabled']);

    const feeds = settings['collect.rss_feeds'] || [];
    const feedInput = document.querySelector('#rss-feeds-input');
    if (feedInput) feedInput.value = feeds.join('\n');

    const crawlUrls = settings['collect.crawl_urls'] || [];
    const crawlInput = document.querySelector('#crawl-urls-input');
    if (crawlInput) crawlInput.value = crawlUrls.join('\n');

    const playwright = document.querySelector('#collect-playwright');
    if (playwright) playwright.checked = !!settings['collect.playwright_enabled'];

    const weweRss = document.querySelector('#collect-wewe-rss');
    if (weweRss) weweRss.checked = !!settings['collect.wewe_rss_enabled'];

    const conc = settings['system.concurrency'] || 2;
    const range = document.querySelector('#settings-system input[type=range]');
    if (range) {
      range.value = conc;
      const val = $('#concurrency-val');
      if (val) val.textContent = conc;
    }

    const times = settings['schedule.times'] || [];
    const slots = $('#time-slots');
    if (slots) {
      slots.innerHTML = '';
      times.forEach((time) => addTimeSlotChip(time, true));
    }
    updateSchedulePreview();

    if (window.ModelCatalogUI) {
      ['text', 'reason', 'image'].forEach((t) => ModelCatalogUI.applySettings(t, settings));
    }

    const wechatBase = $('#wechat-api-base');
    if (wechatBase) {
      wechatBase.value = settings['publish.wechat_api_base'] || 'http://api.weixin.linquaner.com';
    }

    const coverPrompt = $('#cover-prompt-template');
    if (coverPrompt) {
      coverPrompt.value =
        settings['cover.prompt_template'] ||
        'Minimal editorial cover for article about {title}, clean modern style, no text';
    }
    const coverMethod = $('#cover-method');
    if (coverMethod) coverMethod.value = settings['cover.method'] || 'html';
    const coverStyle = $('#cover-html-style');
    if (coverStyle) coverStyle.value = settings['cover.html_style'] || 'auto';
    const coverRenderer = $('#cover-html-renderer');
    if (coverRenderer) coverRenderer.value = settings['cover.html_renderer'] || 'auto';

    setToggle($('#footer-follow-toggle'), settings['footer.follow_card_enabled']);
    setToggle($('#footer-mindmap-toggle'), settings['footer.mindmap_enabled']);
    const footerCardStyle = $('#footer-card-style');
    if (footerCardStyle) footerCardStyle.value = settings['footer.follow_card_style'] || 'simple';
    const footerMindmapStyle = $('#footer-mindmap-style');
    if (footerMindmapStyle) footerMindmapStyle.value = settings['footer.mindmap_style'] || 'tree';
  }

  function collectModelSettings() {
    if (!window.ModelCatalogUI) return {};
    return {
      ...ModelCatalogUI.collectSettings('text'),
      ...ModelCatalogUI.collectSettings('reason'),
      ...ModelCatalogUI.collectSettings('image'),
    };
  }

  function collectSettingsPatch() {
    const feeds = document.querySelector('#rss-feeds-input')?.value || '';
    const crawlUrls = document.querySelector('#crawl-urls-input')?.value || '';
    return {
      'collect.rss_enabled': isToggleOn(document.querySelector('[data-target="rss-body"]')),
      'collect.crawl_enabled': isToggleOn(document.querySelector('[data-target="crawl-body"]')),
      'collect.rss_feeds': feeds.split('\n').map((s) => s.trim()).filter(Boolean),
      'collect.crawl_urls': crawlUrls.split('\n').map((s) => s.trim()).filter(Boolean),
      'collect.playwright_enabled': !!document.querySelector('#collect-playwright')?.checked,
      'collect.wewe_rss_enabled': !!document.querySelector('#collect-wewe-rss')?.checked,
      'models.text_enabled': isToggleOn($('#model-text .toggle-btn')),
      'models.reason_enabled': isToggleOn($('#model-reason .toggle-btn')),
      'models.image_enabled': isToggleOn($('#model-image .toggle-btn')),
      'cover.prompt_template':
        document.querySelector('#cover-prompt-template')?.value?.trim() ||
        'Minimal editorial cover for article about {title}, clean modern style, no text',
      'cover.method': document.querySelector('#cover-method')?.value || 'html',
      'cover.html_style': document.querySelector('#cover-html-style')?.value || 'auto',
      'cover.html_renderer': document.querySelector('#cover-html-renderer')?.value || 'auto',
      'footer.follow_card_enabled': isToggleOn($('#footer-follow-toggle')),
      'footer.follow_card_style': document.querySelector('#footer-card-style')?.value || 'simple',
      'footer.mindmap_enabled': isToggleOn($('#footer-mindmap-toggle')),
      'footer.mindmap_style': document.querySelector('#footer-mindmap-style')?.value || 'tree',
      ...collectModelSettings(),
      'publish.wechat_api_base': document.querySelector('#wechat-api-base')?.value?.trim() || 'http://api.weixin.linquaner.com',
      'system.concurrency': parseInt(document.querySelector('#settings-system input[type=range]')?.value || '2', 10),
      'system.log_level': document.querySelector('#settings-system select')?.value || 'INFO',
    };
  }

  async function saveSettings() {
    const patch = collectSettingsPatch();
    await Api.saveSettings(patch);
    const schedule = collectSchedule();
    await Api.saveSchedule(schedule);
    settingsCache = { ...settingsCache, ...patch };
  }

  function showToast(message, type = 'info') {
    let container = $('#toast-container');
    if (!container) {
      container = document.createElement('div');
      container.id = 'toast-container';
      container.className = 'fixed bottom-6 right-6 z-[100] flex flex-col gap-2 pointer-events-none';
      document.body.appendChild(container);
    }
    const styles = {
      success: 'border-green-500/40 text-green-400',
      error: 'border-red-500/40 text-red-400',
      info: 'border-gray-700 text-gray-300',
    };
    const toast = document.createElement('div');
    toast.className = `toast pointer-events-auto px-4 py-3 rounded-lg border bg-[#232329] text-sm shadow-lg shadow-black/40 ${styles[type] || styles.info}`;
    toast.textContent = message;
    container.appendChild(toast);
    requestAnimationFrame(() => toast.classList.add('toast-visible'));
    setTimeout(() => {
      toast.classList.remove('toast-visible');
      setTimeout(() => toast.remove(), 200);
    }, 3000);
  }

  async function saveSettingsFromButton(btn) {
    if (btn.disabled) return;
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = '保存中…';
    try {
      await saveSettings();
      showToast('设置已保存', 'success');
    } catch (err) {
      showToast(`保存失败：${err.message || '请稍后重试'}`, 'error');
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  }

  function collectSchedule() {
    const enabled = isToggleOn($('#scheduler-master'));
    const times = [...document.querySelectorAll('#time-slots input[type=checkbox]:checked')].map((i) => i.dataset.time);
    const weekdays = [...document.querySelectorAll('.weekday-chip input:checked')].map((i) => parseInt(i.dataset.weekday, 10));
    return { enabled, times, weekdays: weekdays.length ? weekdays : [0, 1, 2, 3, 4, 5, 6] };
  }

  function addTimeSlotChip(time, checked = true) {
    const slots = $('#time-slots');
    if (!slots) return;
    if ([...slots.querySelectorAll('input')].some((i) => i.dataset.time === time)) return;
    const label = document.createElement('label');
    label.className = 'time-chip cursor-pointer';
    label.innerHTML = `<input type="checkbox" ${checked ? 'checked' : ''} class="sr-only" data-time="${time}" /><span class="inline-flex h-9 px-4 items-center text-sm rounded-lg border border-gray-700 text-gray-400 hover:border-gray-600">${time}</span>`;
    label.querySelector('input').addEventListener('change', () => {
      updateSchedulePreview();
      saveSettings().catch(console.error);
    });
    slots.appendChild(label);
  }

  function updateSchedulePreview() {
    const masterOn = isToggleOn($('#scheduler-master'));
    const times = [...document.querySelectorAll('#time-slots input[type=checkbox]:checked')].map((i) => i.dataset.time).sort();
    const weekdays = [...document.querySelectorAll('.weekday-chip input:checked')].map((i) => i.dataset.weekday);
    const summary = $('#schedule-summary');
    const preview = $('#schedule-preview');
    const cronOut = $('#cron-output');
    if (summary) summary.textContent = masterOn && times.length ? times.join(', ') : '未启用';
    if (!masterOn) {
      if (preview) preview.textContent = '定时任务已关闭，仅支持手动触发';
      if (cronOut) cronOut.value = '—';
      return;
    }
    if (!times.length) {
      if (preview) preview.textContent = '请选择至少一个执行时间点';
      if (cronOut) cronOut.value = '—';
      return;
    }
    const hours = times.map((t) => t.split(':')[0].replace(/^0/, '') || '0').join(',');
    const dayPart = weekdays.length === 7 ? '*' : weekdays.length ? weekdays.sort().join(',') : '*';
    if (cronOut) cronOut.value = `0 ${hours} * * ${dayPart}`;
    if (preview) preview.textContent = `下次: 明天 ${times[0]} · 完整工作流`;
  }

  function escapeHtml(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  async function copyToClipboard(text, btn) {
    try {
      await navigator.clipboard.writeText(text);
      const orig = btn.textContent;
      btn.textContent = '已复制';
      btn.classList.add('text-green-400');
      setTimeout(() => {
        btn.textContent = orig;
        btn.classList.remove('text-green-400');
      }, 1500);
    } catch {
      btn.textContent = '复制失败';
      setTimeout(() => {
        btn.textContent = '复制';
      }, 1500);
    }
  }

  function renderWhitelistHintHtml(info) {
    if (!info) return '';
    const ips = info.proxy_ips || [];
    const ipRows = ips.length
      ? ips
          .map(
            (ip) => `
          <span class="inline-flex items-center gap-2 h-8 pl-3 pr-2.5 rounded-lg bg-[#0e0e10] border border-gray-800 text-sm text-white log-line">
            ${escapeHtml(ip)}
            <button type="button" data-copy="${escapeHtml(ip)}" class="whitelist-copy text-xs text-[#5e6ad2] hover:text-[#6b7bf2] px-1">复制</button>
          </span>`
          )
          .join('')
      : '<span class="text-xs text-gray-500">未能解析 IP，请复制下方域名或稍后重试</span>';

    const allCopyValue = ips.length ? ips.join(',') : info.proxy_host;

    return `
      <div class="rounded-lg border border-[#5e6ad2]/30 bg-[#5e6ad2]/5 p-5">
        <div class="flex items-start gap-4">
          <div class="w-8 h-8 rounded-lg bg-[#5e6ad2]/15 flex items-center justify-center shrink-0 mt-0.5">
            <svg class="w-4 h-4 text-[#5e6ad2]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z"/></svg>
          </div>
          <div class="flex-1 min-w-0">
            <h3 class="text-sm font-semibold text-white">IP 白名单配置</h3>
            <p class="text-xs text-gray-400 mt-2 leading-relaxed">
              登录 <span class="text-gray-300">微信公众平台</span> → <span class="text-gray-300">设置与开发</span> → <span class="text-gray-300">基本配置</span> → <span class="text-gray-300">IP白名单</span> → 添加以下 IP
            </p>
            <div class="flex flex-wrap items-center gap-3 mt-4">${ipRows}</div>
            <div class="flex flex-wrap items-center gap-3 mt-3">
              <span class="inline-flex items-center gap-2 h-8 pl-3 pr-2.5 rounded-lg bg-[#0e0e10] border border-gray-800 text-xs text-gray-400">
                代理域名 <span class="text-white log-line">${escapeHtml(info.proxy_host)}</span>
                <button type="button" data-copy="${escapeHtml(info.proxy_host)}" class="whitelist-copy text-[#5e6ad2] hover:text-[#6b7bf2] px-1">复制</button>
              </span>
              <button type="button" data-copy="${escapeHtml(allCopyValue)}" class="whitelist-copy h-8 px-3.5 text-xs font-medium rounded-lg border border-[#5e6ad2]/30 text-[#5e6ad2] hover:bg-[#5e6ad2]/10 ml-0.5">${ips.length ? '复制全部 IP' : '复制域名'}</button>
            </div>
            <p class="text-xs text-gray-500 mt-3">${escapeHtml(info.hint)}</p>
          </div>
        </div>
      </div>`;
  }

  function renderWhitelistHints() {
    const html = renderWhitelistHintHtml(whitelistInfoCache);
    ['#wechat-whitelist-accounts', '#wechat-whitelist-publish'].forEach((sel) => {
      const el = $(sel);
      if (el) el.innerHTML = html;
    });
  }

  async function loadWhitelistInfo() {
    try {
      whitelistInfoCache = await Api.whitelistInfo();
    } catch {
      const base =
        document.querySelector('#wechat-api-base')?.value?.trim() ||
        settingsCache['publish.wechat_api_base'] ||
        'http://api.weixin.linquaner.com';
      whitelistInfoCache = {
        proxy_host: 'api.weixin.linquaner.com',
        proxy_base: base,
        proxy_ips: [],
        hint: `通过代理 ${base} 调用微信接口，需将代理服务器 IP 加入公众号白名单。`,
      };
    }
    renderWhitelistHints();
  }

  function wireWhitelistCopy() {
    document.addEventListener('click', (e) => {
      const btn = e.target.closest('.whitelist-copy');
      if (!btn?.dataset.copy) return;
      copyToClipboard(btn.dataset.copy, btn);
    });
  }

  function getModelEnv(modelType) {
    const root = $(`#model-${modelType}`);
    if (!root) return 'local';
    const active = [...root.querySelectorAll('.model-env-btn')].find(
      (btn) => btn.classList.contains('text-white') && !btn.classList.contains('text-gray-400')
    );
    return active?.dataset.env || 'local';
  }

  function collectModelTestConfig(modelType) {
    const root = $(`#model-${modelType}`);
    if (!root) return { env: 'local' };
    const env = getModelEnv(modelType);
    const fields = root.querySelector(`.${modelType}-${env}-fields`) || root;
    const read = (name) => fields.querySelector(`[data-field="${name}"]`)?.value?.trim() || '';
    return {
      env,
      provider: read('provider'),
      model: read('model'),
      base_url: read('base_url'),
      api_key: read('api_key'),
    };
  }

  function getTestStatusContainer(btn) {
    const flexRow = btn.closest('.flex');
    if (flexRow?.querySelector('.model-test-status, .collect-test-status')) return flexRow;
    const testRow = btn.closest('.model-test-row');
    if (testRow) return testRow;
    return btn.parentElement;
  }

  function showTestStatus(btn, result) {
    const row = getTestStatusContainer(btn);
    let statusEl = row?.querySelector('.model-test-status, .collect-test-status');
    if (!statusEl && row) {
      statusEl = document.createElement('span');
      statusEl.className = 'model-test-status text-xs min-w-0 break-words';
      row.appendChild(statusEl);
    }
    if (!statusEl) return;

    const latency = result.latency_ms != null ? ` · ${result.latency_ms}ms` : '';
    const detail = result.detail && result.detail !== 'mock' ? ` (${result.detail})` : '';
    statusEl.textContent = `${result.message}${latency}${detail}`;
    statusEl.className = `model-test-status collect-test-status text-xs min-w-0 break-words ${result.ok ? 'text-green-400' : 'text-red-400'}`;
    statusEl.title = result.detail && result.detail.length > 40 ? result.detail : '';
  }

  async function runModelTest(modelType, btn) {
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = '检测中…';
    const statusEl = getTestStatusContainer(btn)?.querySelector('.model-test-status');
    if (statusEl) {
      statusEl.textContent = '';
      statusEl.className = 'model-test-status text-xs min-w-0 break-words text-gray-500';
    }
    try {
      const config = collectModelTestConfig(modelType);
      const result = await Api.testModel(modelType, config);
      showTestStatus(btn, result);
    } catch (err) {
      showTestStatus(btn, { ok: false, message: '请求失败', detail: err.message });
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  }

  async function runAccountTest(id, btn) {
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = '检测中…';
    try {
      const result = await Api.testAccount(id);
      const latency = result.latency_ms != null ? ` · ${result.latency_ms}ms` : '';
      btn.textContent = result.ok ? `✓ ${result.message}${latency}` : `✗ ${result.message}`;
      btn.className = btn.className
        .replace(/text-\[#5e6ad2\]|text-green-400|text-red-400/g, '')
        .trim();
      btn.classList.add(result.ok ? 'text-green-400' : 'text-red-400');
      if (result.detail) btn.title = result.detail;
      setTimeout(() => {
        btn.textContent = label;
        btn.classList.remove('text-green-400', 'text-red-400');
        btn.classList.add('text-[#5e6ad2]');
        btn.title = '';
      }, 4000);
    } catch (err) {
      btn.textContent = '检测失败';
      btn.classList.add('text-red-400');
      setTimeout(() => {
        btn.textContent = label;
        btn.classList.remove('text-red-400');
        btn.classList.add('text-[#5e6ad2]');
      }, 3000);
    } finally {
      btn.disabled = false;
    }
  }

  function collectRssTestConfig() {
    const feeds = document.querySelector('#rss-feeds-input')?.value || '';
    return { feeds: feeds.split('\n').map((s) => s.trim()).filter(Boolean) };
  }

  function collectCrawlTestConfig() {
    const urls = document.querySelector('#crawl-urls-input')?.value || '';
    return {
      urls: urls.split('\n').map((s) => s.trim()).filter(Boolean),
      playwright_enabled: !!document.querySelector('#collect-playwright')?.checked,
      wewe_rss_enabled: !!document.querySelector('#collect-wewe-rss')?.checked,
      wewe_rss_base: settingsCache['collect.wewe_rss_base'] || 'http://127.0.0.1:4000',
      wewe_rss_feeds: settingsCache['collect.wewe_rss_feeds'] || [],
      wewe_rss_feed_id: settingsCache['collect.wewe_rss_feed_id'] || '',
    };
  }

  async function runCollectTest(kind, btn) {
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = '检测中…';
    const statusEl = getTestStatusContainer(btn)?.querySelector('.collect-test-status');
    if (statusEl) {
      statusEl.textContent = '';
      statusEl.className = 'collect-test-status text-xs min-w-0 break-words text-gray-500';
    }
    try {
      const config = kind === 'rss' ? collectRssTestConfig() : collectCrawlTestConfig();
      const result =
        kind === 'rss' ? await Api.testCollectRss(config) : await Api.testCollectCrawl(config);
      showTestStatus(btn, result);
    } catch (err) {
      showTestStatus(btn, { ok: false, message: '请求失败', detail: err.message });
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  }

  function wireCollectTests() {
    document.querySelector('#collect-test-rss')?.addEventListener('click', (e) => {
      runCollectTest('rss', e.currentTarget);
    });
    document.querySelector('#collect-test-crawl')?.addEventListener('click', (e) => {
      runCollectTest('crawl', e.currentTarget);
    });
  }

  function wireModelTests() {
    document.querySelectorAll('.model-test-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const modelType = btn.dataset.modelTest;
        if (modelType) runModelTest(modelType, btn);
      });
    });
  }

  function collectAccountFormData(form) {
    const authType = form.querySelector('[name="auth_type"]')?.value;
    return {
      name: form.querySelector('[name="name"]')?.value?.trim() || undefined,
      auth_type: authType === 'Cookie 登录' ? 'cookie' : 'appid',
      app_id: form.querySelector('[name="app_id"]')?.value?.trim() || undefined,
      app_secret: form.querySelector('[name="app_secret"]')?.value || undefined,
      cookie: form.querySelector('[name="cookie"]')?.value?.trim() || undefined,
      avatar_url: form.querySelector('[name="avatar_url"]')?.value?.trim() || undefined,
      qr_code_url: form.querySelector('[name="qr_code_url"]')?.value?.trim() || undefined,
      guide_text: form.querySelector('[name="guide_text"]')?.value?.trim() || undefined,
      account_slogan: form.querySelector('[name="account_slogan"]')?.value?.trim() || undefined,
    };
  }

  function syncAccountAuthFields(form) {
    const authType = form.querySelector('[name="auth_type"]')?.value;
    const isCookie = authType === 'Cookie 登录';
    form.querySelectorAll('[data-auth-field]').forEach((el) => {
      const field = el.dataset.authField;
      const show = field === 'cookie' ? isCookie : !isCookie;
      el.classList.toggle('hidden', !show);
      if (!show) {
        const input = el.querySelector('input, textarea');
        if (input) input.value = '';
      }
    });
  }

  function showAccountFormTestStatus(form, result) {
    const statusEl = form.querySelector('.account-test-status');
    if (!statusEl) return;
    const latency = result.latency_ms != null ? ` · ${result.latency_ms}ms` : '';
    const detail = result.detail && result.detail !== 'mock' ? ` (${result.detail})` : '';
    statusEl.textContent = `${result.message}${latency}${detail}`;
    statusEl.className = `account-test-status text-xs shrink-0 min-w-0 mr-auto ${result.ok ? 'text-green-400' : 'text-red-400'}`;
    statusEl.title = result.detail && result.detail.length > 40 ? result.detail : '';
  }

  async function runAccountFormTest(btn) {
    const form = btn.closest('form');
    if (!form) return;
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = '检测中…';
    const statusEl = form.querySelector('.account-test-status');
    if (statusEl) {
      statusEl.textContent = '';
      statusEl.className = 'account-test-status text-xs shrink-0 text-gray-500 mr-auto';
    }
    try {
      const result = await Api.testAccountCredentials(collectAccountFormData(form));
      showAccountFormTestStatus(form, result);
    } catch (err) {
      showAccountFormTestStatus(form, { ok: false, message: '请求失败', detail: err.message });
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  }

  let accountModalPreviousFocus = null;
  let accountModalKeydownBound = false;

  function getAccountModalFocusables() {
    const modal = $('#account-modal');
    if (!modal) return [];
    return [...modal.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')].filter(
      (el) => !el.disabled && el.offsetParent !== null
    );
  }

  function trapAccountModalFocus(e) {
    if (e.key !== 'Tab') return;
    const list = getAccountModalFocusables();
    if (!list.length) return;
    const first = list[0];
    const last = list[list.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  }

  function onAccountModalKeydown(e) {
    const modal = $('#account-modal');
    if (!modal || modal.classList.contains('hidden')) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      closeAccountModal();
      return;
    }
    trapAccountModalFocus(e);
  }

  function bindAccountModalKeydown() {
    if (accountModalKeydownBound) return;
    document.addEventListener('keydown', onAccountModalKeydown);
    accountModalKeydownBound = true;
  }

  function unbindAccountModalKeydown() {
    if (!accountModalKeydownBound) return;
    document.removeEventListener('keydown', onAccountModalKeydown);
    accountModalKeydownBound = false;
  }

  function openAccountModal() {
    const backdrop = $('#account-modal-backdrop');
    const modal = $('#account-modal');
    if (!modal) return;
    accountModalPreviousFocus = document.activeElement;
    backdrop?.classList.remove('hidden');
    modal.classList.remove('hidden');
    bindAccountModalKeydown();
    const firstInput = $('#account-form')?.querySelector('[name="name"]');
    requestAnimationFrame(() => firstInput?.focus());
  }

  function closeAccountModal() {
    $('#account-modal-backdrop')?.classList.add('hidden');
    $('#account-modal')?.classList.add('hidden');
    unbindAccountModalKeydown();
    if (accountModalPreviousFocus && typeof accountModalPreviousFocus.focus === 'function') {
      accountModalPreviousFocus.focus();
    }
    accountModalPreviousFocus = null;
  }

  function resetAccountForm() {
    const form = $('#account-form');
    if (!form) return;
    form.reset();
    const editId = $('#account-edit-id');
    if (editId) editId.value = '';
    const title = $('#account-form-title');
    if (title) title.textContent = '添加账号';
    const submitBtn = $('#account-form-submit');
    if (submitBtn) submitBtn.textContent = '保存';
    const secretInput = form.querySelector('[name="app_secret"]');
    if (secretInput) secretInput.placeholder = '••••••••';
    const cookieInput = form.querySelector('[name="cookie"]');
    if (cookieInput) cookieInput.placeholder = '从浏览器复制 Cookie 字符串';
    syncAccountAuthFields(form);
    const statusEl = form.querySelector('.account-test-status') || $('.account-test-status');
    if (statusEl) {
      statusEl.textContent = '';
      statusEl.className = 'account-test-status text-xs shrink-0 min-w-0 mr-auto';
    }
  }

  function openAccountEditForm(account) {
    const form = $('#account-form');
    if (!form || !account) return;
    resetAccountForm();
    const editId = $('#account-edit-id');
    if (editId) editId.value = String(account.id);
    const title = $('#account-form-title');
    if (title) title.textContent = '编辑账号';
    const submitBtn = $('#account-form-submit');
    if (submitBtn) submitBtn.textContent = '保存';
    form.querySelector('[name="name"]').value = account.name || '';
    const authSel = form.querySelector('[name="auth_type"]');
    if (authSel) authSel.value = account.auth_type === 'cookie' ? 'Cookie 登录' : 'AppID / AppSecret';
    syncAccountAuthFields(form);
    form.querySelector('[name="app_id"]').value = account.app_id || '';
    form.querySelector('[name="app_secret"]').value = '';
    form.querySelector('[name="app_secret"]').placeholder = '留空则不修改';
    form.querySelector('[name="cookie"]').value = '';
    form.querySelector('[name="cookie"]').placeholder = '留空则不修改';
    form.querySelector('[name="avatar_url"]').value = account.avatar_url || '';
    form.querySelector('[name="qr_code_url"]').value = account.qr_code_url || '';
    form.querySelector('[name="guide_text"]').value = account.guide_text || '';
    form.querySelector('[name="account_slogan"]').value = account.account_slogan || '';
    openAccountModal();
  }

  async function handleAccountForm(e) {
    e.preventDefault();
    const form = e.target;
    const data = collectAccountFormData(form);
    if (!data.name) return;
    const editId = parseInt($('#account-edit-id')?.value || '', 10);
    if (Number.isFinite(editId)) {
      await Api.updateAccount(editId, data);
      showToast('账号已更新', 'success');
    } else {
      await Api.createAccount(data);
      showToast('账号已添加', 'success');
    }
    resetAccountForm();
    closeAccountModal();
    await loadAccounts();
  }

  async function refreshAll() {
    const results = await Promise.allSettled([
      loadDashboard(),
      loadAccounts(),
      loadProfiles(),
      loadTasks(),
      loadArticles(),
      loadLogs(),
    ]);
    results.forEach((r) => {
      if (r.status === 'rejected') console.warn('Refresh failed:', r.reason);
    });
  }

  function startPolling() {
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(async () => {
      try {
        await loadDashboard();
        const tasksPanel = $('#panel-tasks');
        if (tasksPanel?.classList.contains('active')) {
          await loadProfiles();
          await loadTasks();
        }
        const logsPanel = $('#panel-logs');
        if (logsPanel?.classList.contains('active')) await loadLogs();
        const articlesPanel = $('#panel-articles');
        if (articlesPanel?.classList.contains('active')) await loadArticles();
      } catch (e) {
        console.warn('Poll error', e);
      }
    }, 3000);
  }

  function wireArticleLibrary() {
    if (wireArticleLibrary._wired) return;
    wireArticleLibrary._wired = true;

    $('#btn-create-article')?.addEventListener('click', () => openArticleEditModal(null));
    $('#btn-refresh-articles')?.addEventListener('click', () => loadArticles().catch(console.error));
    $('#articles-search')?.addEventListener('input', () => {
      clearTimeout(articlesSearchTimer);
      articlesSearchTimer = setTimeout(() => loadArticles(1).catch(console.error), 300);
    });
    $('#articles-status-filter')?.addEventListener('change', () => loadArticles(1).catch(console.error));
    $('#articles-account-filter')?.addEventListener('change', () => loadArticles(1).catch(console.error));
    $('#articles-prev-page')?.addEventListener('click', () => {
      if (articlesPage > 1) loadArticles(articlesPage - 1).catch(console.error);
    });
    $('#articles-next-page')?.addEventListener('click', () => {
      const totalPages = Math.max(1, Math.ceil(articlesTotal / ARTICLES_PAGE_SIZE));
      if (articlesPage < totalPages) loadArticles(articlesPage + 1).catch(console.error);
    });
    $('#article-preview-close')?.addEventListener('click', closeArticlePreview);
    $('#article-preview-backdrop')?.addEventListener('click', closeArticlePreview);
    $('#article-edit-close')?.addEventListener('click', closeArticleEditModal);
    $('#article-edit-cancel')?.addEventListener('click', closeArticleEditModal);
    $('#article-edit-backdrop')?.addEventListener('click', closeArticleEditModal);
    $('#article-edit-form')?.addEventListener('submit', (e) => saveArticleFromForm(e).catch(console.error));

    document.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-action="preview-article"], [data-action="edit-article"], [data-action="delete-article"]');
      if (!btn || !btn.closest('#panel-articles')) return;
      e.preventDefault();
      e.stopPropagation();
      const id = parseInt(btn.dataset.id, 10);
      if (!Number.isFinite(id)) return;
      try {
        if (btn.dataset.action === 'preview-article') await openArticlePreview(id);
        else if (btn.dataset.action === 'edit-article') await openArticleEdit(id);
        else if (btn.dataset.action === 'delete-article') {
          if (confirm('确定删除此文章？')) {
            await Api.deleteArticle(id);
            await loadArticles();
          }
        }
      } catch (err) {
        console.error('Article action failed', err);
        alert('操作失败：' + (err.message || err));
      }
    });
  }

  function wireTaskPanel() {
    if (wireTaskPanel._wired) return;
    wireTaskPanel._wired = true;

    document.querySelectorAll('#panel-tasks [data-tasks-tab]').forEach((tab) => {
      tab.addEventListener('click', () => {
        const tabId = tab.dataset.tasksTab;
        if (tabId && tabId !== currentTasksTab) switchTasksTab(tabId);
      });
    });

    $('#btn-add-profile')?.addEventListener('click', () => openProfileModal(null));
    $('#profile-modal-close')?.addEventListener('click', closeProfileModal);
    $('#profile-modal-cancel')?.addEventListener('click', closeProfileModal);
    $('#profile-modal-backdrop')?.addEventListener('click', closeProfileModal);
    $('#profile-form')?.addEventListener('submit', (e) => saveProfileFromForm(e).catch(console.error));
    $('#profile-enabled-toggle')?.addEventListener('click', function () {
      setToggle(this, this.dataset.on !== 'true');
    });
    $('#profile-schedule-preset')?.addEventListener('change', updateProfileScheduleCustomVisibility);

    $('#tasks-history-prev-page')?.addEventListener('click', () => {
      if (tasksHistoryPage > 1) loadTasks(tasksHistoryPage - 1).catch(console.error);
    });
    $('#tasks-history-next-page')?.addEventListener('click', () => {
      const totalPages = Math.max(1, Math.ceil(tasksHistoryTotal / tasksHistoryPageSize));
      if (tasksHistoryPage < totalPages) loadTasks(tasksHistoryPage + 1).catch(console.error);
    });
    $('#tasks-history-page-size')?.addEventListener('change', () => loadTasks(1).catch(console.error));

    document.querySelector('#panel-tasks')?.addEventListener('click', async (e) => {
      const profileBtn = e.target.closest('[data-action="run-profile"], [data-action="edit-profile"], [data-action="delete-profile"]');
      if (profileBtn) {
        const id = parseInt(profileBtn.dataset.id, 10);
        if (profileBtn.dataset.action === 'run-profile') {
          await Api.runProfile(id);
          await loadTasks();
          await loadDashboard();
        } else if (profileBtn.dataset.action === 'edit-profile') {
          const p = profilesCache.find((x) => x.id === id) || (await Api.profile(id));
          openProfileModal(p);
        } else if (profileBtn.dataset.action === 'delete-profile') {
          if (confirm('确定删除此流水线？')) {
            await Api.deleteProfile(id);
            await loadProfiles();
          }
        }
        return;
      }
      const expandBtn = e.target.closest('.task-toggle');
      if (expandBtn) {
        const id = parseInt(expandBtn.dataset.taskId, 10);
        if (expandedTasks.has(id)) expandedTasks.delete(id);
        else expandedTasks.add(id);
        await loadTasks();
        return;
      }
      const histRow = e.target.closest('.task-row-expandable');
      if (histRow && !e.target.closest('[data-action]')) {
        const id = histRow.dataset.taskId;
        const detailRow = document.querySelector(`tr[data-task-detail="${id}"]`);
        detailRow?.classList.toggle('hidden');
        return;
      }
      const btn = e.target.closest('[data-action]');
      if (!btn) return;
      const id = parseInt(btn.dataset.id, 10);
      try {
        if (btn.dataset.action === 'cancel-task') await Api.cancelTask(id);
        else if (btn.dataset.action === 'pause-task') await Api.pauseTask(id);
      } catch (err) {
        alert('操作失败：' + (err.message || err));
      }
      await loadTasks();
    });
  }

  async function init() {
    if (window.Activation && !window.Activation.isActive()) {
      await new Promise((resolve) => {
        document.addEventListener('app:activated', resolve, { once: true });
      });
    }

    wireArticleLibrary();
    wireTaskPanel();
    const isElectron = !!(window.autowechat && window.autowechat.platform);
    const footerRuntime = $('#footer-runtime');
    if (footerRuntime) {
      footerRuntime.textContent = isElectron
        ? 'Electron + Python · 本地一体化 · v1.0'
        : '浏览器模式 · Python 后端 · v1.0';
    }
    if (!isElectron) {
      $('#app-shell')?.classList.remove('m-2', 'rounded-xl', 'border');
    }

    try {
      await Api.health();
      document.querySelector('header .pulse-dot')?.parentElement &&
        (document.querySelector('header .inline-flex.items-center.gap-1\\.5').innerHTML =
          '<span class="w-1.5 h-1.5 rounded-lg bg-green-400 pulse-dot"></span> 本地运行中');
    } catch {
      document.querySelector('header span.text-xs.text-gray-500') &&
        (document.querySelectorAll('header .text-xs.text-gray-500')[1].textContent = '后端连接失败');
    }

    try {
      await ModelCatalogUI.init();
    } catch (err) {
      console.warn('ModelCatalogUI.init failed', err);
    }
    window.__collectionSourcesToast = showToast;
    try {
      await CollectionSourcesUI.init();
    } catch (err) {
      console.warn('CollectionSourcesUI.init failed', err);
    }
    try {
      await loadSettings();
    } catch (err) {
      console.warn('loadSettings failed', err);
      showToast('部分设置加载失败，请确认后端已启动', 'error');
    }
    await loadWhitelistInfo();
    wireModelTests();
    wireCollectTests();
    wireWhitelistCopy();

    document.addEventListener('model-catalog-change', () => {
      saveSettings().catch(console.error);
    });

    $('#btn-refresh-dashboard')?.addEventListener('click', () => refreshAll());
    $('#btn-start-task')?.addEventListener('click', async () => {
      const profileId = $('#start-task-profile')?.value;
      try {
        const opts = profileId ? { profile_id: parseInt(profileId, 10) } : {};
        await Api.startTask(opts);
        await loadTasks();
        await loadDashboard();
      } catch (err) {
        alert(err.message || '启动任务失败');
      }
    });

    $('#clear-logs')?.addEventListener('click', async () => {
      await Api.clearLogs();
      await loadLogs();
    });
    $('#log-filter')?.addEventListener('change', () => loadLogs());

    $('#add-time-slot')?.addEventListener('click', () => {
      const time = $('#custom-time')?.value?.slice(0, 5);
      if (time) {
        addTimeSlotChip(time, true);
        updateSchedulePreview();
        saveSettings().catch(console.error);
      }
    });

    $('#btn-save-settings')?.addEventListener('click', (e) => {
      saveSettingsFromButton(e.currentTarget);
    });

    document.querySelector('#settings-system input[type=range]')?.addEventListener('change', () => saveSettings());
    document.querySelectorAll('.toggle-btn').forEach((btn) => {
      btn.addEventListener('click', () => setTimeout(() => saveSettings().catch(console.error), 100));
    });
    document.querySelector('#rss-feeds-input')?.addEventListener('blur', () => saveSettings());
    document.querySelector('#crawl-urls-input')?.addEventListener('blur', () => saveSettings());
    document.querySelector('#collect-playwright')?.addEventListener('change', () => saveSettings());
    document.querySelector('#collect-wewe-rss')?.addEventListener('change', () => saveSettings());
    ['#cover-method', '#cover-html-style', '#cover-html-renderer', '#footer-card-style', '#footer-mindmap-style'].forEach((sel) => {
      document.querySelector(sel)?.addEventListener('change', () => saveSettings());
    });
    ['#footer-follow-toggle', '#footer-mindmap-toggle'].forEach((sel) => {
      document.querySelector(sel)?.addEventListener('click', () => setTimeout(() => saveSettings().catch(console.error), 100));
    });
    document.querySelector('#cover-prompt-template')?.addEventListener('blur', () => saveSettings());
    document.querySelector('#wechat-api-base')?.addEventListener('blur', async () => {
      await saveSettings();
      await loadWhitelistInfo();
    });

    document.querySelector('#panel-accounts')?.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-action]');
      if (!btn) return;
      const id = parseInt(btn.dataset.id, 10);
      if (btn.dataset.action === 'delete-account') {
        const account = accountsCache.find((a) => a.id === id);
        const label = account?.name || `账号 #${id}`;
        if (!confirm(`确定删除公众号「${label}」？\n\n删除后该账号的配置与凭证将永久移除，此操作不可恢复。`)) return;
        await Api.deleteAccount(id);
        await loadAccounts();
      } else if (btn.dataset.action === 'test-account') {
        await runAccountTest(id, btn);
      } else if (btn.dataset.action === 'edit-account') {
        const account = accountsCache.find((a) => a.id === id);
        if (account) openAccountEditForm(account);
      } else if (btn.dataset.action === 'refresh-account') {
        await Api.refreshAccount(id);
        await loadAccounts();
      }
    });

    $('#panel-dashboard')?.addEventListener('click', (e) => {
      const row = e.target.closest('.article-row');
      if (row?.dataset.articleId) openArticlePanel(parseInt(row.dataset.articleId, 10));
    });
    $('#article-panel-close')?.addEventListener('click', closeArticlePanel);
    $('#article-panel-backdrop')?.addEventListener('click', closeArticlePanel);
    document.addEventListener('click', (e) => {
      const btn = e.target.closest('.expand-text-btn');
      if (!btn) return;
      const wrap = btn.closest('.inline-block') || btn.parentElement;
      const shortEl = wrap?.querySelector('.truncate-short');
      const fullEl = wrap?.querySelector('.truncate-full');
      if (!shortEl || !fullEl) return;
      const expanded = !fullEl.classList.contains('hidden');
      if (expanded) {
        fullEl.classList.add('hidden');
        shortEl.classList.remove('hidden');
        btn.textContent = '展开';
      } else {
        shortEl.classList.add('hidden');
        fullEl.classList.remove('hidden');
        btn.textContent = '收起';
      }
    });

    const accountFormBody = $('#account-form-body');
    if (accountFormBody) {
      accountFormBody.innerHTML = `
            <div class="space-y-6">
            <div>
              <div class="text-xs font-semibold text-gray-400 mb-3">基础凭证</div>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div><label class="text-xs text-gray-500 block mb-1.5">公众号名称</label><input name="name" type="text" placeholder="输入名称" required class="w-full h-9 px-3 bg-[#0e0e10] rounded-lg border border-gray-800 text-white text-sm placeholder:text-gray-500 focus:outline-none focus:border-[#5e6ad2] focus:ring-1 focus:ring-[#5e6ad2]/20 transition-all duration-200" /></div>
                <div><label class="text-xs text-gray-500 block mb-1.5">认证方式</label><select name="auth_type" class="w-full h-9 px-3 bg-[#0e0e10] rounded-lg border border-gray-800 text-white text-sm focus:outline-none focus:border-[#5e6ad2] focus:ring-1 focus:ring-[#5e6ad2]/20 transition-all duration-200"><option>AppID / AppSecret</option><option>Cookie 登录</option></select></div>
                <div data-auth-field="appid"><label class="text-xs text-gray-500 block mb-1.5">AppID</label><input name="app_id" type="text" placeholder="wx_..." class="w-full h-9 px-3 bg-[#0e0e10] rounded-lg border border-gray-800 text-white text-sm placeholder:text-gray-500 focus:outline-none focus:border-[#5e6ad2] focus:ring-1 focus:ring-[#5e6ad2]/20 transition-all duration-200" /></div>
                <div data-auth-field="appid"><label class="text-xs text-gray-500 block mb-1.5">AppSecret <span class="text-[#5e6ad2]">🔒 加密存储</span></label><input name="app_secret" type="password" placeholder="••••••••" class="w-full h-9 px-3 bg-[#0e0e10] rounded-lg border border-gray-800 text-white text-sm placeholder:text-gray-500 focus:outline-none focus:border-[#5e6ad2] focus:ring-1 focus:ring-[#5e6ad2]/20 transition-all duration-200" /></div>
                <div data-auth-field="cookie" class="hidden sm:col-span-2"><label class="text-xs text-gray-500 block mb-1.5">Cookie <span class="text-[#5e6ad2]">🔒 加密存储</span></label><textarea name="cookie" rows="3" placeholder="从浏览器复制 Cookie 字符串" class="w-full px-3 py-2 bg-[#0e0e10] rounded-lg border border-gray-800 text-white text-sm placeholder:text-gray-500 focus:outline-none focus:border-[#5e6ad2] focus:ring-1 focus:ring-[#5e6ad2]/20 transition-all duration-200"></textarea></div>
              </div>
            </div>
            <div class="border-t border-gray-800 pt-5">
              <div class="text-xs font-semibold text-gray-400 mb-1">文末增强素材</div>
              <div class="text-xs text-gray-500 mb-3">可选 · 用于发布时文末关注卡与引导文案</div>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div><label class="text-xs text-gray-500 block mb-1.5">头像 URL</label><input name="avatar_url" type="url" placeholder="https://..." class="w-full h-9 px-3 bg-[#0e0e10] rounded-lg border border-gray-800 text-white text-sm placeholder:text-gray-500 focus:outline-none focus:border-[#5e6ad2] focus:ring-1 focus:ring-[#5e6ad2]/20 transition-all duration-200" /></div>
                <div><label class="text-xs text-gray-500 block mb-1.5">二维码 URL</label><input name="qr_code_url" type="url" placeholder="https://..." class="w-full h-9 px-3 bg-[#0e0e10] rounded-lg border border-gray-800 text-white text-sm placeholder:text-gray-500 focus:outline-none focus:border-[#5e6ad2] focus:ring-1 focus:ring-[#5e6ad2]/20 transition-all duration-200" /></div>
                <div class="sm:col-span-2"><label class="text-xs text-gray-500 block mb-1.5">引导文案</label><input name="guide_text" type="text" placeholder="长按识别二维码，关注公众号…" class="w-full h-9 px-3 bg-[#0e0e10] rounded-lg border border-gray-800 text-white text-sm placeholder:text-gray-500 focus:outline-none focus:border-[#5e6ad2] focus:ring-1 focus:ring-[#5e6ad2]/20 transition-all duration-200" /></div>
                <div class="sm:col-span-2"><label class="text-xs text-gray-500 block mb-1.5">账号 Slogan</label><input name="account_slogan" type="text" placeholder="每日精选科技资讯" class="w-full h-9 px-3 bg-[#0e0e10] rounded-lg border border-gray-800 text-white text-sm placeholder:text-gray-500 focus:outline-none focus:border-[#5e6ad2] focus:ring-1 focus:ring-[#5e6ad2]/20 transition-all duration-200" /></div>
              </div>
            </div>
            </div>`;
      const accountFormEl = $('#account-form');
      accountFormEl?.addEventListener('submit', handleAccountForm);
      accountFormEl?.querySelector('[name="auth_type"]')?.addEventListener('change', () => syncAccountAuthFields(accountFormEl));
      $('#account-test-btn')?.addEventListener('click', (e) => runAccountFormTest(e.currentTarget));
      $('#account-form-cancel')?.addEventListener('click', () => {
        resetAccountForm();
        closeAccountModal();
      });
      $('#account-modal-close')?.addEventListener('click', () => {
        resetAccountForm();
        closeAccountModal();
      });
      $('#account-modal-backdrop')?.addEventListener('click', () => {
        resetAccountForm();
        closeAccountModal();
      });
      $('#btn-add-account')?.addEventListener('click', () => {
        resetAccountForm();
        openAccountModal();
      });
      syncAccountAuthFields(accountFormEl);
    }

    wireAIAssistant();

    tasksPanelHooksReady = true;
    if (pendingTasksPanelRefresh || $('#panel-tasks')?.classList.contains('active')) {
      refreshTasksPanel();
      pendingTasksPanelRefresh = false;
    }

    await refreshAll();
    startPolling();
  }

  function wireAIAssistant() {
    const panel = $('#ai-panel');
    const fab = $('#ai-fab');
    const backdrop = $('#ai-backdrop');
    const form = $('#ai-form');
    const input = $('#ai-input');
    const messages = $('#ai-messages');

    fab?.addEventListener('click', () => {
      panel?.classList.toggle('open');
      backdrop?.classList.toggle('open');
      fab?.classList.toggle('open');
    });
    $('#ai-close')?.addEventListener('click', () => {
      panel?.classList.remove('open');
      backdrop?.classList.remove('open');
      fab?.classList.remove('open');
    });
    backdrop?.addEventListener('click', () => {
      panel?.classList.remove('open');
      backdrop?.classList.remove('open');
    });

    document.querySelectorAll('.ai-chip').forEach((chip) => {
      chip.addEventListener('click', () => {
        if (input) input.value = chip.dataset.prompt || '';
        form?.dispatchEvent(new Event('submit'));
      });
    });

    form?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const text = input?.value?.trim();
      if (!text) return;
      appendAiMsg('user', text);
      input.value = '';
      try {
        const res = await Api.aiCommand(text);
        appendAiMsg('assistant', res.message);
        if (res.panel) {
          document.querySelector(`.nav-item[data-panel="${res.panel}"]`)?.click();
        }
        if (res.settings_tab) {
          document.querySelector(`[data-settings-tab="${res.settings_tab}"]`)?.click();
        }
        if (res.action === 'start_task') {
          await loadTasks();
          await loadDashboard();
        }
        if (res.action === 'clear_logs') await loadLogs();
        if (res.action === 'refresh') await refreshAll();
      } catch (err) {
        appendAiMsg('assistant', '请求失败: ' + err.message);
      }
    });

    function appendAiMsg(role, text) {
      const wrap = document.createElement('div');
      wrap.className = 'ai-msg flex gap-2.5' + (role === 'user' ? ' flex-row-reverse' : '');
      if (role === 'user') {
        wrap.innerHTML = `<div class="flex-1 min-w-0 flex justify-end"><div class="bg-[#5e6ad2]/20 border border-[#5e6ad2]/30 rounded-lg rounded-tr-sm px-3 py-2.5 text-sm text-white max-w-[85%]">${escapeHtml(text)}</div></div>`;
      } else {
        wrap.innerHTML = `<div class="w-6 h-6 rounded-lg bg-[#5e6ad2]/20 flex items-center justify-center shrink-0 mt-0.5"><svg class="w-3.5 h-3.5 text-[#5e6ad2]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M9.813 15.904L9 18.75l-.813-2.846a4.5 4.5 0 00-3.09-3.09L2.25 12l2.846-.813a4.5 4.5 0 003.09-3.09L9 5.25l.813 2.846a4.5 4.5 0 003.09 3.09L15.75 12l-2.846.813a4.5 4.5 0 00-3.09 3.09z"/></svg></div><div class="flex-1 min-w-0"><div class="bg-[#232329] rounded-lg rounded-tl-sm px-3 py-2.5 text-sm text-gray-300 leading-relaxed whitespace-pre-line">${escapeHtml(text)}</div></div>`;
      }
      messages?.appendChild(wrap);
      if (messages) messages.scrollTop = messages.scrollHeight;
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
