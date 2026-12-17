'use strict';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

const state = {
  days: 7,
  group: '',
  orgId: '',
  sentiment: '',
  q: '',
  offset: 0,
  limit: 40,
  total: 0,
  stats: null,
  orgs: [],
  polling: null,
  busy: false,
  cooldown: 0,
  sort: 'reviews_desc',
};

const fmtInt = (n) => String(n ?? 0).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function fmtDate(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (isNaN(d)) return String(iso).slice(0, 10);
  return d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' });
}

function fmtDateFull(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (isNaN(d)) return String(iso).slice(0, 10);
  return d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric' });
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      const d = j.detail;
      msg = typeof d === 'string' ? d
        : Array.isArray(d) ? d.map((x) => x.msg || '').join('; ')
        : (j.error || msg);
    } catch (e) { }
    throw new Error(msg);
  }
  return res.json();
}

/* ─────────────────────────── KPI ─────────────────────────── */
function deltaEl(value, { suffix = '', invert = false, decimals = 0 } = {}) {
  if (value === null || value === undefined) return '<div class="kpi-delta">нет сравнения</div>';
  const v = Number(value);
  const txt = (v > 0 ? '+' : '') + v.toFixed(decimals) + suffix;
  let cls = 'kpi-delta';
  if (v !== 0) {
    const good = invert ? v < 0 : v > 0;
    cls += good ? ' up' : ' down';
  }
  return `<div class="${cls}">${v === 0 ? 'без изменений' : txt + ' к пред. периоду'}</div>`;
}

function renderKpis(s) {
  const t = s.totals, d = s.delta;
  const cards = [
    { label: 'Всего отзывов', value: fmtInt(t.reviews), delta: deltaEl(d.reviews) },
    {
      label: 'Средний рейтинг',
      value: t.avg_rating !== null ? t.avg_rating.toFixed(2) : '—',
      delta: deltaEl(d.avg_rating, { decimals: 2 }),
    },
    {
      label: 'Положительных', value: fmtInt(t.pos),
      cls: 'pos',
      delta: deltaEl(d.pos_pct, { suffix: ' п.п.' }),
    },
    {
      label: 'Отрицательных', value: fmtInt(t.neg),
      cls: t.neg > 0 ? 'neg' : '',
      delta: deltaEl(d.neg_pct, { suffix: ' п.п.', invert: true }),
    },
    {
      label: 'Доля позитива', value: t.reviews ? t.pos_pct.toFixed(0) + '%' : '—',
      delta: `<div class="kpi-delta">${t.neu} нейтральных · ${t.reviews} отзывов</div>`,
    },
  ];

  $('#kpis').innerHTML = cards.map((c) => `
    <div class="kpi">
      <div class="kpi-label">${c.label}</div>
      <div class="kpi-value ${c.cls || ''}">${c.value}</div>
      ${c.delta}
    </div>`).join('');
}

/* ─────────────────────────── графики ─────────────────────────── */
function renderTrend(ts) {
  const el = $('#trendChart');
  const W = 820, H = 250, padL = 38, padR = 10, padT = 14, padB = 26;
  const plotW = W - padL - padR, plotH = H - padT - padB;

  if (!ts || !ts.length) { el.innerHTML = '<div class="aspect-empty">Нет данных за период</div>'; return; }

  const maxVal = Math.max(1, ...ts.map((d) => d.total));
  const step = plotW / ts.length;
  const bw = Math.max(2, Math.min(34, step * 0.66));

  const yTicks = 4;
  let grid = '';
  for (let i = 0; i <= yTicks; i++) {
    const y = padT + plotH - (plotH * i) / yTicks;
    const val = Math.round((maxVal * i) / yTicks);
    grid += `<line class="grid-line" x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}"/>`;
    grid += `<text class="axis-text" x="${padL - 7}" y="${y + 3}" text-anchor="end">${val}</text>`;
  }

  let bars = '';
  const labelEvery = Math.ceil(ts.length / 8);
  ts.forEach((d, i) => {
    const x = padL + i * step + (step - bw) / 2;
    const unit = plotH / maxVal;
    let yBase = padT + plotH;
    const seg = (v, color) => {
      if (!v) return '';
      const h = v * unit;
      yBase -= h;
      return `<rect class="bar" x="${x.toFixed(1)}" y="${yBase.toFixed(1)}" width="${bw.toFixed(1)}"
                height="${h.toFixed(1)}" fill="${color}" rx="2">
                <title>${d.date}: ${v}</title></rect>`;
    };
    bars += seg(d.pos, '#34d399');
    bars += seg(d.neu, '#64748b');
    bars += seg(d.neg, '#f87171');

    if (i % labelEvery === 0 || i === ts.length - 1) {
      bars += `<text class="axis-text" x="${(padL + i * step + step / 2).toFixed(1)}"
                 y="${H - 6}" text-anchor="middle">${fmtDate(d.date)}</text>`;
    }
  });

  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">${grid}${bars}</svg>`;
  $('#trendLegend').innerHTML =
    '<span><i style="background:#34d399"></i>позитив</span>' +
    '<span><i style="background:#64748b"></i>нейтр.</span>' +
    '<span><i style="background:#f87171"></i>негатив</span>';
}

function renderRating(dist) {
  const el = $('#ratingChart');
  const W = 820, H = 220, padL = 46, padR = 44, rowH = 34, padT = 12;
  const plotW = W - padL - padR;
  const total = dist.reduce((a, b) => a + b.count, 0);
  const max = Math.max(1, ...dist.map((d) => d.count));
  const colors = { 5: '#34d399', 4: '#6ee7b7', 3: '#94a3b8', 2: '#fca5a5', 1: '#f87171' };

  let rows = '';
  dist.forEach((d, i) => {
    const y = padT + i * rowH;
    const w = (d.count / max) * plotW;
    const pct = total ? Math.round((d.count / total) * 100) : 0;
    rows += `<text class="axis-text" x="${padL - 8}" y="${y + 19}" text-anchor="end"
               style="fill:#c3cddd;font-size:12px">${d.rating} ★</text>`;
    rows += `<rect x="${padL}" y="${y + 6}" width="${plotW}" height="16" fill="#1b2434" rx="4"/>`;
    if (w > 0) {
      rows += `<rect class="bar" x="${padL}" y="${y + 6}" width="${w.toFixed(1)}" height="16"
                 fill="${colors[d.rating]}" rx="4"><title>${d.count} отз.</title></rect>`;
    }
    rows += `<text class="axis-text" x="${padL + plotW + 8}" y="${y + 19}"
               style="fill:#8894a8;font-size:11px">${d.count} · ${pct}%</text>`;
  });

  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">${rows}</svg>`;
}

/* ─────────────────────────── аспекты ─────────────────────────── */
function renderAspects(list, target, cls) {
  if (!list || !list.length) {
    target.innerHTML = '<div class="aspect-empty">Пока нет данных для этого периода</div>';
    return;
  }
  const max = Math.max(...list.map((a) => a.count));
  target.innerHTML = list.map((a) => {
    const quotes = (a.quotes || []).slice(0, 2)
      .map((q) => `<blockquote>«${esc(q.text)}» <span class="muted">— ${esc(q.org)}, ${q.rating}★</span></blockquote>`)
      .join('');
    return `<div class="aspect-row">
      <div class="aspect-head">
        <span class="aspect-name">${esc(a.label)}</span>
        <span class="aspect-count">${a.count} упом. · ${a.share}% отзывов</span>
      </div>
      <div class="aspect-bar"><div class="fill" style="width:${(a.count / max) * 100}%"></div></div>
      ${quotes}
    </div>`;
  }).join('');
}

/* ─────────────────────────── таблица конкурентов ─────────────────────────── */
// Rows are always ordered before they reach the DOM, so switching the sort
// needs no new request - the data for the whole table is already here.
// A parking with no reviews yet has no rating. Such rows always sink to the
// bottom, in both directions: on top they would read as "the worst".
const ratingOf = (o) => (typeof o.avg_rating === 'number' ? o.avg_rating : null);

function byRating(dir) {
  return (a, b) => {
    const ra = ratingOf(a);
    const rb = ratingOf(b);
    if (ra === null || rb === null) {
      if (ra === null && rb !== null) return 1;
      if (rb === null && ra !== null) return -1;
      return b.reviews - a.reviews;
    }
    return ((dir > 0 ? rb - ra : ra - rb)) || (b.reviews - a.reviews);
  };
}

const ORG_SORTS = {
  reviews_desc: (a, b) => (b.reviews - a.reviews)
    || ((ratingOf(b) ?? -1) - (ratingOf(a) ?? -1)),
  reviews_asc: (a, b) => (a.reviews - b.reviews)
    || ((ratingOf(a) ?? 99) - (ratingOf(b) ?? 99)),
  rating_desc: byRating(1),
  rating_asc: byRating(-1),
  name: (a, b) => String(a.name || '').localeCompare(String(b.name || ''), 'ru'),
};

function sortedOrgs(rows) {
  const cmp = ORG_SORTS[state.sort] || ORG_SORTS.reviews_desc;
  return [...rows].sort(cmp);
}

function renderOrgTable(rows) {
  const table = $('#orgTable');
  if (!rows || !rows.length) {
    table.innerHTML = '<tr><td class="empty">Нет отзывов за выбранный период</td></tr>';
    return;
  }
  rows = sortedOrgs(rows);
  const head = `<thead><tr>
      <th>Парковка</th><th class="num">Отзывов</th><th class="num">Δ</th>
      <th class="num">Ср. оценка</th><th class="num">Позитив</th><th class="num">Негатив</th>
      <th>Хвалят</th><th>Ругают</th>
    </tr></thead>`;

  const body = rows.map((o) => {
    const d = o.delta_reviews;
    const dCls = d > 0 ? 'pos' : d < 0 ? 'neg' : '';
    const dTxt = (d > 0 ? '+' : '') + d;
    return `<tr class="${o.is_own ? 'own-row' : ''}">
      <td>${o.is_own ? '<span class="own-badge">Вы</span> ' : ''}${esc(o.name)}</td>
      <td class="num">${o.reviews}</td>
      <td class="num">${d !== 0 ? `<span class="pill ${dCls}">${dTxt}</span>` : '<span class="muted">0</span>'}</td>
      <td class="num">${o.avg_rating !== null ? o.avg_rating.toFixed(1) : '—'}</td>
      <td class="num">${o.pos_pct}%</td>
      <td class="num">${o.neg_pct}%</td>
      <td>${o.top_praise ? `<span class="pill pos">${esc(o.top_praise)}</span>` : '—'}</td>
      <td>${o.top_complaint ? `<span class="pill neg">${esc(o.top_complaint)}</span>` : '—'}</td>
    </tr>`;
  }).join('');

  table.innerHTML = head + `<tbody>${body}</tbody>`;
}

/* ─────────────────────────── статистика ─────────────────────────── */
async function loadStats() {
  const params = new URLSearchParams({ days: state.days });
  if (state.orgId) params.set('org_id', state.orgId);
  if (state.group) params.set('group', state.group);

  const s = await api('/api/stats?' + params);
  state.stats = s;

  const w = s.window;
  const engineLabels = {
    rules: 'правила', llm: 'LLM', mixed: 'LLM + правила', none: 'нет данных',
  };
  $('#subtitle').textContent =
    `Яндекс.Карты · ${w.from.slice(0, 10)} — ${w.to.slice(0, 10)} · `
    + `анализ: ${engineLabels[s.engine] || s.engine}`;

  renderKpis(s);
  renderTrend(s.timeseries);
  renderRating(s.rating_dist);
  renderAspects(s.aspects.pos, $('#praiseList'), 'pos');
  renderAspects(s.aspects.neg, $('#complainList'), 'neg');
  renderOrgTable(s.orgs);

  showNotice(s.low_confidence
    ? `Маленькая выборка (${s.totals.reviews} отз.). Проценты нестабильны — `
      + `для надёжных выводов нужно от ${s.min_confident_sample} отзывов.`
    : '', false);

  $('#exportBtn').href = '/api/export.csv?days=' + state.days +
    (state.orgId ? '&org_id=' + state.orgId : '') +
    (state.group ? '&group=' + encodeURIComponent(state.group) : '');
}

function showNotice(text, isError) {
  const el = $('#notice');
  if (!text) { el.hidden = true; return; }
  el.hidden = false;
  el.className = 'notice' + (isError ? ' err' : '');
  el.textContent = text;
}

/* ─────────────────────────── отзывы ─────────────────────────── */
async function loadReviews(reset = true) {
  if (reset) { state.offset = 0; $('#reviewList').innerHTML = ''; }

  const params = new URLSearchParams({
    days: state.days, limit: state.limit, offset: state.offset,
  });
  if (state.orgId) params.set('org_id', state.orgId);
  if (state.group) params.set('group', state.group);
  if (state.sentiment) params.set('sentiment', state.sentiment);
  if (state.q) params.set('q', state.q);

  const data = await api('/api/reviews?' + params);
  state.total = data.total;

  const list = $('#reviewList');
  if (!data.items.length && reset) {
    list.innerHTML = '<div class="aspect-empty">Отзывов не найдено</div>';
  }
  list.insertAdjacentHTML('beforeend', data.items.map(reviewHtml).join(''));
  setupReviewToggles(list);

  state.offset += data.items.length;
  $('#moreBtn').hidden = state.offset >= data.total;
  $('#moreBtn').textContent = `Показать ещё (${state.total - state.offset})`;
}

function stars(r) {
  const n = Math.max(0, Math.min(5, r || 0));
  return '★'.repeat(n) + '☆'.repeat(5 - n);
}

function reviewHtml(r) {
  const tone = r.rating >= 4 ? 'pos' : r.rating <= 2 ? 'neg' : '';
  const tags = (r.aspects || []).map((a) =>
    `<span class="pill ${a.polarity === 'pos' ? 'pos' : a.polarity === 'neg' ? 'neg' : ''}">${esc(a.label)}</span>`
  ).join('');

  return `<div class="review">
    <div class="review-head">
      <span class="stars">${stars(r.rating)}</span>
      <span class="review-author">${esc(r.author || 'Аноним')}</span>
      <span class="review-org">${esc(r.org_name || '')}</span>
      <span class="review-date">${fmtDateFull(r.published_at)}</span>
    </div>
    <div class="review-text" data-clamp>${esc(r.text)}</div>
    <button class="review-toggle" type="button" hidden>Читать полностью</button>
    ${tags ? `<div class="review-tags">${tags}</div>` : ''}
    ${r.business_reply ? `<div class="review-reply"><b>Ответ компании:</b> ${esc(r.business_reply)}</div>` : ''}
  </div>`;
}

/* Long reviews are clamped to four lines here, not in the data: the full text
   is always in the DOM, so opening it needs no request and no scroll jump. */
function setupReviewToggles(scope = document) {
  $$('.review-text[data-clamp]', scope).forEach((el) => {
    if (el.dataset.ready) return;
    el.dataset.ready = '1';

    const btn = el.nextElementSibling;
    if (!btn || !btn.classList.contains('review-toggle')) return;

    el.classList.add('clamped');
    // Nothing hidden? Then there is no button to show.
    if (el.scrollHeight - el.clientHeight < 6) {
      el.classList.remove('clamped');
      btn.remove();
      return;
    }

    btn.hidden = false;
    btn.onclick = () => {
      const open = el.classList.contains('clamped');
      el.classList.toggle('clamped', !open);
      btn.textContent = open ? 'Свернуть' : 'Читать полностью';
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    };
    btn.setAttribute('aria-expanded', 'false');
  });
}

/* ─────────────────────────── обновление ─────────────────────────── */
async function startRefresh() {
  showNotice('');
  try {
    const res = await api('/api/refresh', { method: 'POST' });
    if (!res.ok) {
      const errors = {
        busy: 'Обновление уже идёт',
        cooldown: `Слишком часто. Подождите ${res.cooldown || 0} сек.`,
        no_orgs: 'Список конкурентов пуст',
      };
      showNotice(errors[res.error] || 'Не удалось запустить обновление', true);
      if (typeof res.cooldown === 'number') state.cooldown = res.cooldown;
      state.busy = false;
      updateRefreshButton();
      return;
    }
    state.busy = true;
    updateRefreshButton();
    pollStatus(true);
  } catch (e) {
    showNotice(e.message, true);
    state.busy = false;
    updateRefreshButton();
  }
}

// A finished run always reads as 100%. The stored value can lag behind the
// final update (or the run can end on an error branch), and a bar frozen at 87%
// next to the words "finished" is what made no sense to look at.
const FINISHED_STATUSES = new Set(['done', 'done_with_errors', 'error']);
const PROGRESS_LABELS = { refresh: 'Сбор отзывов', reanalyze: 'Анализ аспектов' };

function renderProgress(run) {
  const wrap = $('#progressWrap');
  const badge = $('#progressText');
  if (!run) {
    wrap.hidden = true;
    // Hidden by visibility, not by display: the slot keeps its width, so the
    // control row does not jump when a run starts.
    badge.classList.add('idle');
    return;
  }

  const finished = FINISHED_STATUSES.has(run.status);
  const raw = Math.round((run.progress || 0) * 100);
  const pct = finished ? 100 : Math.min(raw, 99);

  wrap.hidden = false;
  badge.classList.remove('idle');
  wrap.classList.toggle('done', finished);
  wrap.classList.toggle('running', !finished);
  badge.classList.toggle('done', finished);
  $('#progressFill').style.width = pct + '%';

  // Percentage only: anything longer pushed the control row onto a second
  // line at 1440px. The detail lives in the tooltip and in the bar itself.
  if (finished) {
    badge.textContent = '100%';
    badge.title = 'Обновление завершено';
  } else {
    badge.textContent = `${pct}%`;
    badge.title = (PROGRESS_LABELS[run.kind] || 'Обновление')
      + ` — ${pct}%, организации ${run.orgs_done}/${run.orgs_total}`
      + (run.reviews_new ? `, новых отзывов: ${run.reviews_new}` : '');
  }
}

// Shows the completed bar for a moment instead of snapping it away.
function flashComplete(run) {
  renderProgress(Object.assign({}, run || {}, { status: 'done', progress: 1 }));
  setTimeout(() => renderProgress(null), 1800);
}

const REFRESH_ICON = '<span class="btn-icon">↻</span> ';

function updateRefreshButton() {
  const btn = $('#refreshBtn');
  if (!btn) return;
  if (state.busy) {
    btn.disabled = true;
    btn.innerHTML = REFRESH_ICON + 'Идёт обновление…';
  } else if (state.cooldown > 0) {
    btn.disabled = true;
    btn.innerHTML = REFRESH_ICON + 'Подождите ' + state.cooldown + ' с';
  } else {
    btn.disabled = false;
    btn.innerHTML = REFRESH_ICON + 'Обновить данные';
  }
}

function startCooldownTicker() {
  setInterval(() => {
    if (state.cooldown > 0) {
      state.cooldown -= 1;
      updateRefreshButton();
    }
  }, 1000);
}

async function pollStatus(active) {
  clearTimeout(state.polling);
  try {
    const s = await api('/api/status');
    state.busy = !!s.running;
    if (typeof s.cooldown === 'number') state.cooldown = s.cooldown;
    updateRefreshButton();

    if (s.running) {
      renderProgress(s.run);
      state.polling = setTimeout(() => pollStatus(true), 1200);
      return;
    }

    if (!active) {
      renderProgress(null);
      return;
    }

    flashComplete(s.run);
    await loadStats();
    await loadReviews(true);

    if (s.run) {
      const st = s.run.status;
      if (st === 'done_with_errors') {
        showNotice('\u0417\u0430\u0432\u0435\u0440\u0448\u0435\u043d\u043e \u0441 \u043e\u0448\u0438\u0431\u043a\u0430\u043c\u0438: ' + (s.run.message || ''), true);
      } else if (st === 'error') {
        showNotice('\u041e\u0448\u0438\u0431\u043a\u0430: ' + (s.run.message || ''), true);
      } else if (s.run.kind === 'reanalyze') {
        showNotice(`\u0410\u043d\u0430\u043b\u0438\u0437 \u043f\u0435\u0440\u0435\u0441\u0447\u0438\u0442\u0430\u043d: ${s.run.analyzed} \u043e\u0442\u0437\u044b\u0432\u043e\u0432`, false);
        setTimeout(() => showNotice(''), 8000);
      } else {
        showNotice('\u041e\u0431\u043d\u043e\u0432\u043b\u0435\u043d\u0438\u0435 \u0437\u0430\u0432\u0435\u0440\u0448\u0435\u043d\u043e', false);
        setTimeout(() => showNotice(''), 8000);
      }
    }
  } catch (e) {
    state.busy = false;
    updateRefreshButton();
  }
}

/* ─────────────────────────── настройки ─────────────────────────── */
async function openSettings() {
  const s = await api('/api/settings');
  $('#setLlmEnabled').checked = s.LLM_ENABLED;
  $('#setBaseUrl').value = s.LLM_BASE_URL;
  $('#setModel').value = s.LLM_MODEL;
  $('#setApiKey').value = '';
  $('#keyStatus').textContent = s.LLM_API_KEY_set
    ? `(сохранён: ${s.LLM_API_KEY_masked})` : '(не задан)';
  $('#llmTestResult').textContent = '';
  $('#settingsModal').hidden = false;
}

async function saveSettings() {
  const body = {
    LLM_ENABLED: $('#setLlmEnabled').checked,
    LLM_BASE_URL: $('#setBaseUrl').value.trim(),
    LLM_MODEL: $('#setModel').value.trim(),
  };
  const key = $('#setApiKey').value.trim();
  if (key) body.LLM_API_KEY = key;

  await api('/api/settings', { method: 'POST', body: JSON.stringify(body) });
  $('#settingsModal').hidden = true;
  showNotice('Настройки сохранены. Чтобы применить их к уже собранным отзывам, '
    + 'нажмите ⚙ → «Пересчитать анализ».', false);
  setTimeout(() => showNotice(''), 9000);
  pollStatus(false);
}

/* ─────────────────────────── конкуренты ─────────────────────────── */
async function openOrgs() {
  await loadGroups();
  renderGroupChips();
  await loadOrgManageList();
  $('#orgsModal').hidden = false;
}

async function loadOrgManageList() {
  const { orgs } = await api('/api/orgs');
  state.orgs = orgs;
  const box = $('#orgManageList');
  if (!orgs.length) {
    box.innerHTML = '<div class="aspect-empty">Список пуст. Добавьте организацию выше.</div>';
    return;
  }

  const groupOptions = (current) =>
    '<option value="">Без группы</option>' +
    state.groups.map((g) =>
      `<option value="${esc(g.name)}"${g.name === (current || '') ? ' selected' : ''}>`
      + `${esc(g.name)}</option>`).join('');

  box.innerHTML = orgs.map((o) => `
    <div class="org-item${o.is_own ? ' is-own' : ''}">
      <span class="name" title="${esc(o.name)}">${o.is_own ? '★ ' : ''}${esc(o.name)}</span>
      <span class="cnt">${o.collected} отз.</span>
      <select class="select small-select" data-group="${o.id}">${groupOptions(o.group_name)}</select>
      <label class="switch small-switch" title="Наша компания, а не конкурент">
        <input type="checkbox" data-own="${o.id}"${o.is_own ? ' checked' : ''}>
        <span>своя</span>
      </label>
      <button data-del="${o.id}">удалить</button>
    </div>`).join('');

  const save = async (orgId, patch) => {
    await api('/api/orgs/' + orgId, { method: 'PATCH', body: JSON.stringify(patch) });
    await loadGroups();
    renderGroupChips();
    await loadOrgManageList();
    await loadOrgSelect();
    await loadStats();
    await loadReviews(true);
  };

  $$('[data-group]', box).forEach((sel) => {
    sel.onchange = () => save(sel.dataset.group, { group_name: sel.value });
  });
  $$('[data-own]', box).forEach((cb) => {
    cb.onchange = () => {
      const row = cb.closest('.org-item');
      const sel = row ? row.querySelector('[data-group]') : null;
      save(cb.dataset.own, { is_own: cb.checked, group_name: sel ? sel.value : '' });
    };
  });
  $$('[data-del]', box).forEach((b) => {
    b.onclick = async () => {
      if (!confirm('Удалить организацию и все её отзывы?')) return;
      await api('/api/orgs/' + b.dataset.del, { method: 'DELETE' });
      await loadGroups();
      renderGroupChips();
      await loadOrgManageList();
      await loadOrgSelect();
      await loadStats();
      await loadReviews(true);
    };
  });
}

function renderGroupChips() {
  const box = $('#groupChips');
  if (!box) return;
  if (!state.groups.length) {
    box.innerHTML = '<span class="muted">Групп пока нет — создайте первую выше.</span>';
    return;
  }
  box.innerHTML = state.groups.map((g) => `
    <span class="group-chip">
      <b>${esc(g.name)}</b>
      <span class="muted">${g.orgs}</span>
      <button data-delgroup="${esc(g.name)}" title="Удалить группу">✕</button>
    </span>`).join('');

  $$('[data-delgroup]', box).forEach((b) => {
    b.onclick = async () => {
      const name = b.dataset.delgroup;
      if (!confirm(`Удалить группу «${name}»? Организации останутся, но без группы.`)) return;
      await api('/api/groups/' + encodeURIComponent(name), { method: 'DELETE' });
      if (state.group === name) state.group = '';
      await loadGroups();
      renderGroupChips();
      await loadOrgManageList();
      await loadOrgSelect();
      await loadStats();
    };
  });
}

async function addOrg() {
  const url = $('#newOrgUrl').value.trim();
  if (!url) return;
  const groupEl = $('#newOrgGroup');
  const ownEl = $('#newOrgOwn');
  const body = {
    url,
    group_name: groupEl ? groupEl.value : '',
    is_own: !!(ownEl && ownEl.checked),
  };
  try {
    await api('/api/orgs', { method: 'POST', body: JSON.stringify(body) });
    $('#newOrgUrl').value = '';
    if (ownEl) ownEl.checked = false;
    await loadGroups();
    renderGroupChips();
    await loadOrgManageList();
    await loadOrgSelect();
    await loadStats();
    await loadReviews(true);
  } catch (e) {
    alert('Не удалось добавить: ' + e.message);
  }
}

async function loadOrgSelect() {
  const { orgs } = await api('/api/orgs');
  state.orgs = orgs;

  const visible = state.group
    ? orgs.filter((o) => (o.group_name || '') === state.group)
    : orgs;

  const sel = $('#orgSelect');
  sel.innerHTML = '<option value="">Все парковки</option>' +
    visible.map((o) =>
      `<option value="${o.id}">${o.is_own ? '★ ' : ''}${esc(o.name)}</option>`
    ).join('');

  // Keep a valid selection when the group filter hides the current org.
  if (state.orgId && !visible.some((o) => String(o.id) === String(state.orgId))) {
    state.orgId = '';
  }
  sel.value = state.orgId;
}

async function loadGroups() {
  const { groups } = await api('/api/groups');
  state.groups = groups || [];

  const sel = $('#groupSelect');
  sel.innerHTML = '<option value="">Все группы</option>' +
    state.groups.map((g) =>
      `<option value="${esc(g.name)}">${esc(g.name)} (${g.orgs})</option>`
    ).join('');
  sel.value = state.group;

  const picker = $('#newOrgGroup');
  if (picker) {
    picker.innerHTML = '<option value="">Без группы</option>' +
      state.groups.map((g) => `<option value="${esc(g.name)}">${esc(g.name)}</option>`).join('');
  }
  if ($('#groupChips')) renderGroupChips();
}

/* ─────────────────────────── init ─────────────────────────── */
function bindEvents() {
  $('#periodSelect').onchange = async (e) => {
    state.days = Number(e.target.value);
    await loadStats();
    await loadReviews(true);
  };

  $('#orgSelect').onchange = async (e) => {
    state.orgId = e.target.value;
    await loadStats();
    await loadReviews(true);
  };

  $('#refreshBtn').onclick = startRefresh;
  $('#moreBtn').onclick = () => loadReviews(false);

  $('#sortSelect').onchange = (e) => {
    state.sort = e.target.value;
    if (state.stats) renderOrgTable(state.stats.orgs);
  };

  $$('.chip').forEach((c) => {
    c.onclick = async () => {
      $$('.chip').forEach((x) => x.classList.remove('active'));
      c.classList.add('active');
      state.sentiment = c.dataset.sent;
      await loadReviews(true);
    };
  });

  let searchTimer;
  $('#searchInput').oninput = (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(async () => {
      state.q = e.target.value.trim();
      await loadReviews(true);
    }, 350);
  };

  $('#settingsBtn').onclick = openSettings;
  $('#orgsBtn').onclick = openOrgs;

  $('#groupSelect').onchange = async (e) => {
    state.group = e.target.value;
    await loadOrgSelect();
    await loadStats();
    await loadReviews(true);
  };

  $('#addGroupBtn').onclick = async () => {
    const input = $('#newGroupName');
    const name = input.value.trim();
    if (!name) return;
    await api('/api/groups', { method: 'POST', body: JSON.stringify({ name }) });
    input.value = '';
    await loadGroups();
    renderGroupChips();
    await loadOrgManageList();
  };

  $('#newGroupName').onkeydown = (e) => {
    if (e.key === 'Enter') $('#addGroupBtn').click();
  };

  $('#addOrgBtn').onclick = addOrg;
  $('#newOrgUrl').onkeydown = (e) => {
    if (e.key === 'Enter') addOrg();
  };
  $('#saveSettingsBtn').onclick = saveSettings;

  $('#reanalyzeBtn').onclick = async () => {
    const el = $('#llmTestResult');
    const box = $('#settingsModal');
    const ok = confirm(
      'Заново разобрать все собранные отзывы текущим движком?\n\n'
      + 'Если LLM включён и ключ рабочий — все отзывы будут перечитаны '
      + 'нейросетью. Это может занять несколько минут и потратит токены.');
    if (!ok) return;
    el.style.color = '';
    el.textContent = 'Запускаю пересчёт...';
    try {
      const r = await api('/api/reanalyze', { method: 'POST' });
      if (!r.ok) {
        el.textContent = 'Уже выполняется другая задача, дождитесь её окончания.';
        return;
      }
      box.hidden = true;
      pollStatus(true);
    } catch (e) {
      el.textContent = e.message;
      el.style.color = '#f87171';
    }
  };
  $('#addOrgBtn').onclick = addOrg;

  $('#testLlmBtn').onclick = async () => {
    const el = $('#llmTestResult');
    el.textContent = 'Проверяю…';
    try {
      const r = await api('/api/llm/test', { method: 'POST' });
      const messages = {
        not_configured: 'LLM выключен или не задан API-ключ',
        no_balance: 'Ключ принят, но на счёте провайдера нет денег. '
          + 'Пополните баланс или выберите бесплатный сервис (GLM-4-Flash, '
          + 'Cloudflare Workers AI, GitHub Models).',
        bad_key: 'Ключ не принят: неверный или отозванный. Проверьте, что '
          + 'скопировали его целиком и он относится к этому Base URL.',
        rate_limit: 'Превышен лимит запросов. Подождите или смените провайдера.',
        bad_model: 'Такая модель недоступна по этому Base URL. Проверьте '
          + 'название модели в документации провайдера.',
      };
      el.textContent = r.ok
        ? r.message
        : (messages[r.code] ? messages[r.code] + ' (' + r.message + ')' : 'Ошибка: ' + r.message);
      el.style.color = r.ok ? '#34d399' : '#f87171';
    } catch (e) {
      el.textContent = e.message;
      el.style.color = '#f87171';
    }
  };

  $$('[data-close]').forEach((b) => {
    b.onclick = () => { $('#settingsModal').hidden = true; $('#orgsModal').hidden = true; };
  });

  $$('.modal').forEach((m) => {
    m.onclick = (e) => { if (e.target === m) m.hidden = true; };
  });
}

async function init() {
  bindEvents();
  startCooldownTicker();
  await loadGroups();
  renderGroupChips();
  await loadOrgSelect();
  await loadStats();
  await loadReviews(true);
  await pollStatus(false);
  await warnPreviewOnly();
}

// Reviews saved by an older version stop mid-sentence: the collector read the
// folded preview. Nothing can restore them locally - only a fresh collection
// does - so say it once instead of leaving the reader puzzled.
async function warnPreviewOnly() {
  try {
    const s = await api('/api/status');
    const n = s.preview_only || 0;
    if (!n || state.busy) return;
    showNotice(
      `${n} ${plural(n, 'отзыв сохранён', 'отзыва сохранены', 'отзывов сохранены')} `
      + 'в сокращённом виде — текст обрывается на середине. '
      + 'Нажмите «Обновить данные», чтобы забрать полные версии с Яндекс.Карт.',
      false,
    );
  } catch (e) {
    /* the hint is optional: never break the page over it */
  }
}

function plural(n, one, few, many) {
  const m10 = n % 10;
  const m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
  return many;
}

init().catch((e) => {
  console.error(e);
  document.body.insertAdjacentHTML('afterbegin',
    `<div class="notice err">Ошибка загрузки: ${esc(e.message)}</div>`);
});
