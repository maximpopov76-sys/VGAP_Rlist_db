'use strict';

/* =========================================================================
 * Utilities
 * ========================================================================= */

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const HTML_ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

function esc(value) {
  if (value === null || value === undefined) return '';
  return String(value).replace(/[&<>"']/g, (ch) => HTML_ESCAPES[ch]);
}

function dash(value) {
  return value === null || value === undefined || value === '' ? '—' : String(value);
}

function toNum(value) {
  if (value === null || value === undefined || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function fmtNum(value) {
  const n = toNum(value);
  if (n === null) return dash(value);
  return n.toLocaleString('ru-RU');
}

function asList(value) {
  if (Array.isArray(value)) {
    return value.filter((item) => item !== null && item !== undefined && item !== '');
  }
  if (value === null || value === undefined || value === '') return [];
  return [value];
}

function listText(value, separator = '; ') {
  return asList(value).map(String).join(separator);
}

function personLabel(person) {
  const name = person.display_name || person.name || 'Без имени';
  return person.distinguisher ? `${name} (${person.distinguisher})` : name;
}

function playerCell(name, distinguisher, flag) {
  const parts = [`<span class="player-name">${esc(dash(name))}</span>`];
  if (distinguisher) parts.push(`<span class="distinguisher">${esc(distinguisher)}</span>`);
  if (flag) parts.push(`<span class="badge">${esc(flag)}</span>`);
  return parts.join(' ');
}

function lastGameText(entry) {
  if (entry.last_game) return String(entry.last_game);
  if (entry.last_game_year !== null && entry.last_game_year !== undefined) {
    const month = entry.last_game_month !== null && entry.last_game_month !== undefined
      ? String(entry.last_game_month).padStart(2, '0')
      : '';
    return month ? `${entry.last_game_year}.${month}` : String(entry.last_game_year);
  }
  return '—';
}

function debounce(fn, ms) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

/* ---------- small HTML builders ---------- */

function loadingState(text) {
  return `<div class="state loading">${esc(text)}</div>`;
}

function emptyState(text) {
  return `<div class="state empty">${esc(text)}</div>`;
}

function errorState(text, retry) {
  const button = retry
    ? `<button type="button" class="btn small" data-retry="${esc(retry)}">Повторить</button>`
    : '';
  return `<div class="state error"><div>${esc(text)}</div>${button}</div>`;
}

function num(value) {
  return { text: dash(value), cls: 'num' };
}

function htmlCell(html, cls) {
  return { html, cls: cls || '' };
}

function table(headers, rows, options = {}) {
  const head = headers.map((header) => {
    const label = typeof header === 'string' ? header : header.label;
    const cls = typeof header === 'object' && header.cls ? ` class="${esc(header.cls)}"` : '';
    return `<th${cls}>${esc(label)}</th>`;
  }).join('');

  const body = rows.map((row) => {
    const cells = row.map((cell) => {
      if (cell && typeof cell === 'object' && Object.prototype.hasOwnProperty.call(cell, 'html')) {
        return `<td${cell.cls ? ` class="${esc(cell.cls)}"` : ''}>${cell.html}</td>`;
      }
      if (cell && typeof cell === 'object' && Object.prototype.hasOwnProperty.call(cell, 'text')) {
        return `<td${cell.cls ? ` class="${esc(cell.cls)}"` : ''}>${esc(cell.text)}</td>`;
      }
      return `<td>${esc(cell)}</td>`;
    }).join('');
    return `<tr>${cells}</tr>`;
  }).join('');

  const cls = options.cls ? ` ${esc(options.cls)}` : '';
  return `<div class="table-wrap${cls}"><table class="data-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

/* =========================================================================
 * API
 * ========================================================================= */

async function api(path, params) {
  const query = new URLSearchParams();
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== null && value !== '') query.set(key, String(value));
    }
  }
  const suffix = query.toString();
  const response = await fetch(suffix ? `${path}?${suffix}` : path, {
    headers: { Accept: 'application/json' },
  });

  const raw = await response.text();
  let payload = null;
  if (raw) {
    try {
      payload = JSON.parse(raw);
    } catch (error) {
      payload = null;
    }
  }

  if (!response.ok) {
    const message = payload && (payload.error || payload.message)
      ? (payload.error || payload.message)
      : `HTTP ${response.status}`;
    throw new Error(message);
  }
  if (payload === null) throw new Error('Сервер вернул пустой или не-JSON ответ');
  return payload;
}

/* =========================================================================
 * Tabs
 * ========================================================================= */

const TABS = ['search', 'best', 'timeline', 'famehall', 'history', 'about'];

function tabFromHash() {
  const name = (window.location.hash || '').replace(/^#/, '');
  return TABS.includes(name) ? name : 'search';
}

function activateTab(name, updateHash = true) {
  if (!TABS.includes(name)) name = 'search';
  $$('.tab-panel').forEach((panel) => { panel.hidden = panel.dataset.panel !== name; });
  $$('.tab').forEach((link) => {
    const active = link.dataset.tab === name;
    link.classList.toggle('active', active);
    link.setAttribute('aria-selected', String(active));
  });
  if (updateHash) {
    try {
      window.history.replaceState(null, '', `#${name}`);
    } catch (error) {
      window.location.hash = name;
    }
  }
  if (name === 'famehall') ensureFamehall();
  if (name === 'history') ensureHistory();
}

/* =========================================================================
 * Header statistics
 * ========================================================================= */

async function loadStats() {
  const box = $('#stats');
  try {
    const stats = await api('/api/stats');
    box.innerHTML = renderStats(stats);
  } catch (error) {
    box.innerHTML = `<span class="stats-error" title="${esc(error.message)}">Статистика недоступна</span>`;
  }
}

function statChip(text, title) {
  const attr = title ? ` title="${esc(title)}"` : '';
  return `<span class="stat-chip"${attr}>${esc(text)}</span>`;
}

function renderStats(stats) {
  const chips = [];
  chips.push(statChip(`${fmtNum(stats.snapshots_count)} срезов`, 'Уникальные срезы архива'));
  if (stats.first_date || stats.last_date) {
    chips.push(statChip(`${dash(stats.first_date)} — ${dash(stats.last_date)}`, 'Диапазон дат срезов'));
  }
  if (stats.first_version !== null && stats.first_version !== undefined) {
    chips.push(statChip(`версии ${dash(stats.first_version)}–${dash(stats.last_version)}`, 'Диапазон версий R-LIST'));
  }
  chips.push(statChip(`игроков: ${fmtNum(stats.persons_count)}`, 'Уникальные персоны'));
  chips.push(statChip(`R-LIST: ${fmtNum(stats.rlist_entries_count)}`, 'Записи R-LIST во всех срезах'));
  chips.push(statChip(`FameHall: ${fmtNum(stats.famehall_entries_count)}`, 'Записи FameHall во всех срезах'));
  if (toNum(stats.nlist_entries_count)) {
    chips.push(statChip(`N-LIST: ${fmtNum(stats.nlist_entries_count)}`, 'Записи N-LIST (новички с одной партией)'));
  }
  chips.push(statChip(`HISTORY: ${fmtNum(stats.history_games_count)} партий`, 'Записи партий в HISTORY; уникальных: ' + fmtNum(stats.unique_games_count)));
  if (stats.latest_snapshot) {
    chips.push(statChip(
      `последний срез: v${dash(stats.latest_snapshot.version)} · ${dash(stats.latest_snapshot.snapshot_date)}`,
      'Самый свежий срез в базе',
    ));
  }
  return chips.join('');
}

/* =========================================================================
 * Snapshots / version selects
 * ========================================================================= */

let snapshotsPromise = null;
let snapshotsCache = null;

async function loadSnapshots() {
  if (snapshotsCache) return snapshotsCache;
  if (!snapshotsPromise) {
    snapshotsPromise = api('/api/snapshots')
      .then((data) => {
        snapshotsCache = (data.snapshots || [])
          .slice()
          .sort((a, b) => (toNum(a.version) ?? 0) - (toNum(b.version) ?? 0));
        return snapshotsCache;
      })
      .catch((error) => {
        snapshotsPromise = null;
        throw error;
      });
  }
  return snapshotsPromise;
}

async function fillVersionSelect(select, kind) {
  if (select.dataset.filled === '1') return true;
  select.disabled = true;
  select.innerHTML = '<option>Загрузка срезов…</option>';
  try {
    const snapshots = await loadSnapshots();
    if (!snapshots.length) throw new Error('Список срезов пуст');
    select.innerHTML = snapshots.map((snapshot) => {
      let extra = '';
      if (kind === 'famehall' && snapshot.famehall_count !== undefined) {
        extra = ` · FameHall: ${snapshot.famehall_count}`;
      } else if (kind === 'history' && snapshot.history_games_count !== undefined) {
        extra = ` · партий: ${snapshot.history_games_count}`;
      }
      return `<option value="${esc(snapshot.version)}">Версия ${esc(snapshot.version)} — ${esc(dash(snapshot.snapshot_date))}${esc(extra)}</option>`;
    }).join('');
    select.value = String(snapshots[snapshots.length - 1].version);
    select.dataset.filled = '1';
    select.disabled = false;
    return true;
  } catch (error) {
    select.innerHTML = '<option value="">Срезы недоступны</option>';
    select.disabled = true;
    return false;
  }
}

/* =========================================================================
 * Search tab (historical slice)
 * ========================================================================= */

const SEARCH_LIMIT = 5000;

const state = {
  search: { q: '', personId: null, persons: [], data: null },
  best: { q: '', data: null },
  timeline: { q: '', persons: [], selected: null, selectedName: '', data: null },
  famehall: { version: null, q: '', data: null, loading: false },
  history: { version: null, snapshot: null, games: null, selectedGame: null },
};

let famehallRequest = 0;

function bindSearch() {
  $('#search-form').addEventListener('submit', (event) => {
    event.preventDefault();
    state.search.personId = null;
    runSearch();
  });

  $('#search-results').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-action]');
    if (button) handlePersonAction(button);
  });

  $('#search-results').addEventListener('change', (event) => {
    if (event.target.id !== 'search-person-filter') return;
    state.search.personId = event.target.value ? Number(event.target.value) : null;
    runSearch();
  });
}

async function runSearch() {
  const input = $('#search-q');
  const q = input.value.trim();
  const personId = state.search.personId;
  if (!q && !personId) {
    input.focus();
    return;
  }

  const box = $('#search-results');
  const submit = $('#search-form button[type="submit"]');
  submit.disabled = true;
  box.innerHTML = loadingState('Ищу в R-LIST, FameHall и N-LIST…');

  try {
    const data = await api('/api/search', {
      q: q || undefined,
      person_id: personId || undefined,
      limit: SEARCH_LIMIT,
    });
    if (!personId || !state.search.persons.length) {
      state.search.persons = data.persons || [];
    }
    state.search.q = q;
    state.search.data = data;
    renderSearch(data, q || `person_id=${personId}`);
  } catch (error) {
    box.innerHTML = errorState(`Не удалось выполнить поиск: ${error.message}`, 'search');
  } finally {
    submit.disabled = false;
  }
}

function searchPersonCard(person) {
  const selected = String(person.person_id) === String(state.search.personId);
  const addresses = listText(person.addresses);
  const stats = [
    ['Появлений', fmtNum(person.appearances)],
    ['Первый срез', dash(person.first_date)],
    ['Последний срез', dash(person.last_date)],
    ['Лучшее место', person.best_rank !== null && person.best_rank !== undefined ? `#${person.best_rank}` : '—'],
    ['Лучший рейтинг', fmtNum(person.best_rating)],
    ['Макс. рейтинг', fmtNum(person.max_rating)],
    ['Место в последнем', person.latest_rank !== null && person.latest_rank !== undefined ? `#${person.latest_rank}` : '—'],
    ['FameHall', fmtNum(person.famehall_appearances)],
  ];
  const nlistAppearances = toNum(person.nlist_appearances);
  if (nlistAppearances) {
    stats.push(['N-LIST', fmtNum(nlistAppearances)]);
  }
  if (person.famehall_last_game) {
    stats.push(['Последняя партия в FameHall', person.famehall_last_game]);
  }
  const statsHtml = stats
    .map(([key, value]) => `<div><dt>${esc(key)}</dt><dd>${esc(value)}</dd></div>`)
    .join('');
  const name = person.display_name || 'Без имени';

  return `<article class="person-card${selected ? ' selected' : ''}">
    <header class="person-card-head">
      <h3>${esc(name)}</h3>
      ${person.distinguisher ? `<span class="distinguisher">${esc(person.distinguisher)}</span>` : ''}
      <span class="person-id">ID ${esc(person.person_id)}</span>
    </header>
    ${addresses ? `<p class="person-address">${esc(addresses)}</p>` : ''}
    <dl class="person-stats">${statsHtml}</dl>
    <div class="person-actions">
      <button type="button" class="btn small" data-action="timeline" data-person-id="${esc(person.person_id)}" data-name="${esc(name)}">График</button>
      <button type="button" class="btn small ghost" data-action="best" data-name="${esc(name)}">Лучшее место</button>
    </div>
  </article>`;
}

function searchFilterHtml(persons) {
  const current = state.search.personId;
  const options = persons.map((person) => {
    const selected = String(person.person_id) === String(current) ? ' selected' : '';
    return `<option value="${esc(person.person_id)}"${selected}>${esc(personLabel(person))}</option>`;
  }).join('');
  const hint = current
    ? 'Показаны вхождения выбранной персоны: запрос повторяется с person_id.'
    : 'Можно отфильтровать вхождения по конкретной персоне.';
  return `<div class="filter-row">
    <label for="search-person-filter">Персона:</label>
    <select id="search-person-filter">
      <option value="">Все персоны (${persons.length})</option>
      ${options}
    </select>
    <span class="muted small">${esc(hint)}</span>
  </div>`;
}

function renderSearch(data, queryLabel) {
  const box = $('#search-results');
  const persons = state.search.persons.length ? state.search.persons : (data.persons || []);
  const entries = data.entries || [];
  const famehall = data.famehall_entries || [];
  const nlist = data.nlist_entries || [];
  const entriesTotal = toNum(data.entries_total) ?? entries.length;
  const famehallTotal = toNum(data.famehall_total) ?? famehall.length;
  const nlistTotal = toNum(data.nlist_total) ?? nlist.length;

  if (!persons.length && !entries.length && !famehall.length && !nlist.length && !nlistTotal) {
    box.innerHTML = emptyState(`По запросу «${queryLabel}» ничего не найдено.`);
    return;
  }

  const parts = [];
  parts.push(`<div class="result-head">
    <h2>Результаты поиска</h2>
    <p>Запрос: «${esc(queryLabel)}»${persons.length ? ` · персон: ${persons.length}` : ''}</p>
  </div>`);

  if (persons.length) {
    parts.push(`<section class="result-section">
      <h3>Персоны <span class="count">${persons.length}</span></h3>
      <div class="card-grid">${persons.map(searchPersonCard).join('')}</div>
    </section>`);
  }

  if (persons.length > 1 || state.search.personId) {
    parts.push(searchFilterHtml(persons));
  }

  const entriesWarning = entriesTotal > entries.length
    ? `<div class="notice warn">Показано ${fmtNum(entries.length)} из ${fmtNum(entriesTotal)} вхождений R-LIST (лимит ответа). Уточните имя или выберите персону, чтобы увидеть все её вхождения.</div>`
    : '';

  const rlistHeading = `Вхождения в R-LIST <span class="count">${entries.length}${entriesTotal > entries.length ? ` из ${entriesTotal}` : ''}</span>`;
  if (entries.length) {
    const rows = entries.map((entry) => [
      dash(entry.snapshot_date),
      num(entry.snapshot_version),
      num(entry.rank),
      htmlCell(playerCell(entry.name, entry.distinguisher, entry.flag), 'cell-player'),
      { text: dash(entry.address), cls: 'cell-address' },
      num(entry.games),
      num(entry.rating),
    ]);
    parts.push(`<section class="result-section">
      <h3>${rlistHeading}</h3>
      ${entriesWarning}
      ${table([
        'Дата среза',
        { label: 'Версия', cls: 'num' },
        { label: 'Место', cls: 'num' },
        'Игрок',
        'FIDO/e-mail',
        { label: 'Партий', cls: 'num' },
        { label: 'Рейтинг', cls: 'num' },
      ], rows)}
    </section>`);
  } else {
    parts.push(`<section class="result-section">
      <h3>${rlistHeading}</h3>
      ${emptyState('В R-LIST не найден.')}
    </section>`);
  }

  if (famehall.length) {
    const anyLastGame = famehall.some((entry) => entry.last_game || (entry.last_game_year !== null && entry.last_game_year !== undefined));
    const headers = [
      'Дата среза',
      { label: 'Версия', cls: 'num' },
      { label: 'Место в FameHall', cls: 'num' },
      'Игрок',
      'Адрес',
      { label: 'Партий', cls: 'num' },
      { label: 'Рейтинг', cls: 'num' },
    ];
    if (anyLastGame) headers.push('Последняя партия');

    const rows = famehall.map((entry) => {
      const row = [
        dash(entry.snapshot_date),
        num(entry.snapshot_version),
        num(entry.rank),
        htmlCell(playerCell(entry.name, entry.distinguisher), 'cell-player'),
        { text: dash(entry.address), cls: 'cell-address' },
        num(entry.games),
        num(entry.rating),
      ];
      if (anyLastGame) row.push(lastGameText(entry));
      return row;
    });

    const famehallWarning = famehallTotal > famehall.length
      ? `<div class="notice warn">Показано ${fmtNum(famehall.length)} из ${fmtNum(famehallTotal)} вхождений FameHall (лимит ответа).</div>`
      : '';

    parts.push(`<section class="result-section">
      <h3>Вхождения в FameHall <span class="count">${famehall.length}${famehallTotal > famehall.length ? ` из ${famehallTotal}` : ''}</span></h3>
      ${famehallWarning}
      ${table(headers, rows)}
    </section>`);
  }

  if (nlist.length || nlistTotal > 0) {
    const nlistRows = nlist.map((entry) => [
      dash(entry.snapshot_date),
      num(entry.snapshot_version),
      num(entry.rank),
      htmlCell(playerCell(entry.name, entry.distinguisher, entry.flag), 'cell-player'),
      { text: dash(entry.address), cls: 'cell-address' },
      num(entry.games),
      num(entry.rating),
    ]);
    const nlistWarning = nlistTotal > nlist.length
      ? `<div class="notice warn">Показано ${fmtNum(nlist.length)} из ${fmtNum(nlistTotal)} вхождений N-LIST (лимит ответа).</div>`
      : '';
    const nlistContent = nlist.length
      ? table([
        'Дата среза',
        { label: 'Версия', cls: 'num' },
        { label: 'Место', cls: 'num' },
        'Игрок',
        'Адрес/FIDO',
        { label: 'Партий', cls: 'num' },
        { label: 'Рейтинг', cls: 'num' },
      ], nlistRows)
      : emptyState('Записи N-LIST не получены.');
    parts.push(`<section class="result-section">
      <h3>N-LIST (ранние листы новичков) <span class="count">${nlist.length}${nlistTotal > nlist.length ? ` из ${nlistTotal}` : ''}</span></h3>
      <p class="muted small">N-LIST встречается в четырёх ранних срезах 87/97/98/99: новички с одной партией.</p>
      ${nlistWarning}
      ${nlistContent}
    </section>`);
  }

  box.innerHTML = parts.join('');
}

/* =========================================================================
 * Best rank tab
 * ========================================================================= */

function bindBest() {
  $('#best-form').addEventListener('submit', (event) => {
    event.preventDefault();
    runBest();
  });
  $('#best-results').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-action]');
    if (button) handlePersonAction(button);
  });
}

async function runBest() {
  const q = $('#best-q').value.trim();
  if (!q) {
    $('#best-q').focus();
    return;
  }
  const box = $('#best-results');
  box.innerHTML = loadingState('Ищу лучшие места…');
  try {
    const data = await api('/api/best', { q });
    state.best.q = q;
    state.best.data = data;
    renderBest(data, q);
  } catch (error) {
    box.innerHTML = errorState(`Не удалось выполнить поиск: ${error.message}`, 'best');
  }
}

function bestPersonCard(match) {
  const name = match.display_name || 'Без имени';
  const addresses = listText(match.addresses) || match.address || '';
  const snapshotDate = dash(match.best_snapshot_date);
  const version = dash(match.best_snapshot_version);
  const year = match.best_year !== null && match.best_year !== undefined ? String(match.best_year) : '';
  const rank = match.best_rank !== null && match.best_rank !== undefined ? `#${match.best_rank}` : '#—';

  return `<article class="best-card">
    <div class="best-rank">${esc(rank)}</div>
    <div class="best-body">
      <h3>${esc(name)}${match.distinguisher ? ` <span class="distinguisher">${esc(match.distinguisher)}</span>` : ''}</h3>
      ${addresses ? `<p class="person-address">${esc(addresses)}</p>` : ''}
      <p class="best-meta">Срез ${esc(snapshotDate)} · версия ${esc(version)}${year ? ` · год ${esc(year)}` : ''}</p>
      <div class="best-figures">
        <span>Рейтинг <strong>${esc(fmtNum(match.best_rating))}</strong></span>
        <span>Партий <strong>${esc(fmtNum(match.games))}</strong></span>
        <span>Появлений <strong>${esc(fmtNum(match.appearances))}</strong></span>
        <span>FameHall <strong>${esc(fmtNum(match.famehall_appearances))}</strong></span>
      </div>
      <div class="person-actions">
        <button type="button" class="btn small" data-action="timeline" data-person-id="${esc(match.person_id)}" data-name="${esc(name)}">График</button>
      </div>
    </div>
  </article>`;
}

function renderBest(data, q) {
  const box = $('#best-results');
  const matches = (data.matches || []).slice().sort((a, b) => {
    const rankA = toNum(a.best_rank) ?? Infinity;
    const rankB = toNum(b.best_rank) ?? Infinity;
    if (rankA !== rankB) return rankA - rankB;
    const ratingA = toNum(a.best_rating) ?? -Infinity;
    const ratingB = toNum(b.best_rating) ?? -Infinity;
    if (ratingA !== ratingB) return ratingB - ratingA;
    return String(a.best_snapshot_date || '').localeCompare(String(b.best_snapshot_date || ''));
  });
  const matchCount = toNum(data.match_count) ?? matches.length;

  if (!matches.length) {
    box.innerHTML = emptyState(`По запросу «${q}» никого не найдено.`);
    return;
  }

  box.innerHTML = `<div class="result-head">
      <h2>Лучшие места</h2>
      <p>Запрос: «${esc(q)}» · найдено: ${fmtNum(matchCount)}${matchCount > matches.length ? ` (показано ${matches.length})` : ''}</p>
    </div>
    <div class="card-grid">${matches.map(bestPersonCard).join('')}</div>`;
}

/* =========================================================================
 * Timeline tab
 * ========================================================================= */

function bindTimeline() {
  $('#timeline-form').addEventListener('submit', (event) => {
    event.preventDefault();
    searchTimelinePersons();
  });
  $('#timeline-persons').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-person-id]');
    if (!button) return;
    loadTimeline(button.dataset.personId, button.dataset.name || '');
  });
}

async function searchTimelinePersons() {
  const q = $('#timeline-q').value.trim();
  if (!q) {
    $('#timeline-q').focus();
    return;
  }
  const box = $('#timeline-persons');
  box.innerHTML = loadingState('Ищу игроков…');
  try {
    const data = await api('/api/search', { q, limit: 200 });
    state.timeline.q = q;
    state.timeline.persons = data.persons || [];
    if (!state.timeline.persons.length) {
      box.innerHTML = emptyState(`По запросу «${q}» персоны не найдены.`);
      return;
    }
    renderTimelinePicks();
  } catch (error) {
    box.innerHTML = errorState(`Не удалось найти игроков: ${error.message}`, 'timeline-search');
  }
}

function renderTimelinePicks() {
  const box = $('#timeline-persons');
  const persons = state.timeline.persons;
  const selected = state.timeline.selected;

  if (!persons.length) {
    if (selected) {
      box.innerHTML = `<div class="pick-label">Выбрана персона:</div>
        <div class="pick-list"><span class="pick active static">
          <span class="pick-name">${esc(state.timeline.selectedName || `ID ${selected}`)}</span>
          <span class="pick-meta">person_id ${esc(selected)}</span>
        </span></div>`;
    } else {
      box.innerHTML = '';
    }
    return;
  }

  const buttons = persons.map((person) => {
    const active = String(person.person_id) === String(selected);
    const meta = `${fmtNum(person.appearances)} появлений · лучший рейтинг ${fmtNum(person.best_rating)}`;
    return `<button type="button" class="pick${active ? ' active' : ''}" data-person-id="${esc(person.person_id)}" data-name="${esc(person.display_name || '')}">
      <span class="pick-name">${esc(person.display_name || 'Без имени')}</span>
      ${person.distinguisher ? `<span class="distinguisher">${esc(person.distinguisher)}</span>` : ''}
      <span class="pick-meta">${esc(meta)}</span>
    </button>`;
  }).join('');

  box.innerHTML = `<div class="pick-label">Найдено персон: ${persons.length}. Выберите игрока:</div>
    <div class="pick-list">${buttons}</div>`;
}

async function loadTimeline(personId, name) {
  const out = $('#timeline-output');
  state.timeline.selected = personId;
  state.timeline.selectedName = name || '';
  renderTimelinePicks();
  out.innerHTML = loadingState('Строю график…');
  try {
    const data = await api('/api/timeline', { person_id: personId });
    state.timeline.data = data;
    renderTimeline(data);
  } catch (error) {
    out.innerHTML = errorState(`Не удалось загрузить график: ${error.message}`, 'timeline');
  }
}

function timelinePersonCard(person, famehallLast) {
  const addresses = listText(person.addresses);
  const stats = [
    ['Появлений', fmtNum(person.appearances)],
    ['Первый срез', dash(person.first_date)],
    ['Последний срез', dash(person.last_date)],
    ['Лучшее место', person.best_rank !== null && person.best_rank !== undefined ? `#${person.best_rank}` : '—'],
    ['Лучший рейтинг', fmtNum(person.best_rating)],
    ['Макс. рейтинг', fmtNum(person.max_rating)],
    ['Место в последнем', person.latest_rank !== null && person.latest_rank !== undefined ? `#${person.latest_rank}` : '—'],
    ['Появлений в FameHall', fmtNum(person.famehall_appearances)],
  ];
  const nlistAppearances = toNum(person.nlist_appearances);
  if (nlistAppearances) {
    stats.push(['Появлений в N-LIST', fmtNum(nlistAppearances)]);
  }
  const statsHtml = stats
    .map(([key, value]) => `<div><dt>${esc(key)}</dt><dd>${esc(value)}</dd></div>`)
    .join('');

  const famehallHtml = famehallLast ? `<div class="famehall-last">
      <h4>FameHall</h4>
      <p>Последняя партия: <strong>${esc(dash(famehallLast.last_game))}</strong> · рейтинг <strong>${esc(fmtNum(famehallLast.rating))}</strong> · партий <strong>${esc(fmtNum(famehallLast.games))}</strong></p>
      <p class="muted small">Последний срез FameHall: версия ${esc(dash(famehallLast.snapshot_version))} · ${esc(dash(famehallLast.snapshot_date))}</p>
    </div>` : '';

  return `<article class="person-card wide">
    <header class="person-card-head">
      <h2>${esc(person.display_name || 'Без имени')}</h2>
      ${person.distinguisher ? `<span class="distinguisher">${esc(person.distinguisher)}</span>` : ''}
      <span class="person-id">ID ${esc(dash(person.person_id))}</span>
    </header>
    ${addresses ? `<p class="person-address">${esc(addresses)}</p>` : ''}
    <dl class="person-stats">${statsHtml}</dl>
    ${famehallHtml}
  </article>`;
}

function movementTable(series) {
  const rows = series.map((point) => {
    const rankHtml = point.flag
      ? `${esc(dash(point.rank))} <span class="badge">${esc(point.flag)}</span>`
      : esc(dash(point.rank));
    return [
      dash(point.snapshot_date),
      num(point.version),
      htmlCell(rankHtml, 'num'),
      num(point.rating),
      { text: dash(point.address), cls: 'cell-address' },
      num(point.games),
    ];
  });
  return table([
    'Дата среза',
    { label: 'Версия', cls: 'num' },
    { label: 'Место', cls: 'num' },
    { label: 'Рейтинг', cls: 'num' },
    'Адрес',
    { label: 'Партий', cls: 'num' },
  ], rows);
}

function renderTimeline(data) {
  const out = $('#timeline-output');
  const person = data.person || {};
  const series = (data.series || []).slice().sort((a, b) => (toNum(a.version) ?? 0) - (toNum(b.version) ?? 0));
  const top3 = data.top3 || [];
  const famehallLast = person.famehall_last || null;

  const seriesWarning = series.length
    ? ''
    : '<div class="notice">В R-LIST у этой персоны нет записей (возможно, она есть только в FameHall). На графике останутся только линии топ-3 финального среза.</div>';

  out.innerHTML = `
    ${timelinePersonCard(person, famehallLast)}
    <section class="chart-card">
      <div class="chart-head">
        <h2>Динамика рейтинга</h2>
        <p class="muted small">Ось X — дата среза (линейно по времени), ось Y — рейтинг. Линия рвётся там, где игрока не было в срезе. Наведите на точку или сфокусируйте её с клавиатуры, чтобы увидеть детали.</p>
      </div>
      ${seriesWarning}
      <div class="chart-wrap">
        <div id="rating-chart" class="chart"></div>
        <div id="chart-tooltip" class="chart-tooltip" hidden></div>
      </div>
      <div id="chart-legend" class="legend"></div>
      ${top3.length ? '' : '<div class="notice">Топ-3 последнего R-LIST отсутствует в ответе.</div>'}
    </section>
    <section class="result-section">
      <h3>Движение по срезам <span class="count">${series.length}</span></h3>
      ${series.length ? movementTable(series) : emptyState('Записей в R-LIST нет.')}
    </section>`;

  const chartEl = $('#rating-chart');
  const tooltipEl = $('#chart-tooltip');
  const legendEl = $('#chart-legend');

  chartState = {
    container: chartEl,
    tooltip: tooltipEl,
    data: {
      person,
      series,
      top3,
      snapshots: data.snapshots || [],
    },
    drawnWidth: 0,
  };
  drawChart(chartState);
  legendEl.innerHTML = legendHtml(chartState.data);
  bindChartEvents(chartEl, tooltipEl);
  observeChart(chartEl);
}

function legendHtml(data) {
  const items = [];
  const person = data.person || {};
  const series = data.series || [];
  const last = series.length ? series[series.length - 1] : null;
  const finalRating = last ? ` · финальный рейтинг ${fmtNum(last.rating)}` : '';
  items.push(`<span class="legend-item legend-player"><span class="legend-swatch"></span>Вы: ${esc(person.display_name || 'игрок')}${person.distinguisher ? ` (${esc(person.distinguisher)})` : ''}${esc(finalRating)}</span>`);

  (data.top3 || []).forEach((top, index) => {
    items.push(`<span class="legend-item legend-top-${index + 1}"><span class="legend-swatch"></span>Топ-${index + 1} R-LIST (финал): ${esc(top.display_name || '?')}${top.distinguisher ? ` (${esc(top.distinguisher)})` : ''} · ${esc(fmtNum(top.final_rating))}</span>`);
  });

  return items.join('');
}

/* =========================================================================
 * SVG chart
 * ========================================================================= */

const chartTops = ['1', '2', '3'];
let chartState = null;
let chartObserver = null;
let chartRaf = 0;

function parseTime(dateStr) {
  if (!dateStr) return null;
  const text = String(dateStr);
  const iso = text.length <= 10 ? `${text}T00:00:00Z` : text;
  const time = Date.parse(iso);
  return Number.isFinite(time) ? time : null;
}

function shortDate(dateStr) {
  return dateStr ? String(dateStr).slice(0, 7) : '';
}

function niceTicks(min, max, count) {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [];
  if (min === max) {
    min -= 10;
    max += 10;
  }
  const span = max - min;
  const rough = span / Math.max(1, count);
  const magnitude = Math.pow(10, Math.floor(Math.log10(rough)));
  const normalized = rough / magnitude;
  const stepFactor = normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 2.5 ? 2.5 : normalized <= 5 ? 5 : 10;
  const step = stepFactor * magnitude;
  const start = Math.ceil(min / step) * step;
  const ticks = [];
  for (let value = start; value <= max + step * 1e-9; value += step) {
    ticks.push(Math.round(value * 1e6) / 1e6);
  }
  return ticks;
}

function observeChart(container) {
  if (!('ResizeObserver' in window)) return;
  if (chartObserver) chartObserver.disconnect();
  chartObserver = new ResizeObserver(scheduleChartRedraw);
  chartObserver.observe(container.parentElement || container);
}

function scheduleChartRedraw() {
  cancelAnimationFrame(chartRaf);
  chartRaf = requestAnimationFrame(() => {
    if (!chartState || !chartState.container || !chartState.container.isConnected) return;
    const width = Math.floor(chartState.container.clientWidth || 0);
    if (!width || width === chartState.drawnWidth) return;
    drawChart(chartState);
  });
}

window.addEventListener('resize', scheduleChartRedraw);

function drawChart(st) {
  const container = st.container;
  if (!container || !container.isConnected) return;

  const width = Math.max(300, Math.floor(container.clientWidth || (container.parentElement && container.parentElement.clientWidth) || 640));
  st.drawnWidth = width;
  const height = Math.round(Math.max(260, Math.min(460, width * 0.48)));
  const margin = { top: 20, right: 22, bottom: 46, left: 62 };
  const plotW = width - margin.left - margin.right;
  const plotH = height - margin.top - margin.bottom;

  const data = st.data;
  const series = (data.series || []).slice().sort((a, b) => (toNum(a.version) ?? 0) - (toNum(b.version) ?? 0));
  const top3 = data.top3 || [];

  let snapshots = (data.snapshots || []).slice().sort((a, b) => (toNum(a.version) ?? 0) - (toNum(b.version) ?? 0));
  if (!snapshots.length) {
    const seen = new Map();
    series.forEach((point) => seen.set(point.version, { version: point.version, snapshot_date: point.snapshot_date }));
    top3.forEach((top) => (top.series || []).forEach((point) => {
      if (!seen.has(point.version)) seen.set(point.version, { version: point.version, snapshot_date: point.snapshot_date });
    }));
    snapshots = Array.from(seen.values()).sort((a, b) => (toNum(a.version) ?? 0) - (toNum(b.version) ?? 0));
  }

  const hasTopSeries = top3.some((top) => (top.series || []).length);
  if (!series.length && !hasTopSeries) {
    container.innerHTML = emptyState('Нет данных для графика.');
    return;
  }

  const indexByVersion = new Map(snapshots.map((snapshot, index) => [snapshot.version, index]));
  const timeByVersion = new Map(snapshots.map((snapshot) => [snapshot.version, parseTime(snapshot.snapshot_date)]));

  // X axis is real time, not ordinal snapshot numbers:
  //   x = (date - minDate) / (maxDate - minDate) * plotW
  // minDate/maxDate come from the snapshot_date values of the snapshots array.
  const times = snapshots.map((snapshot) => parseTime(snapshot.snapshot_date)).filter((time) => time !== null);
  const useTime = times.length >= 2;
  const xMin = useTime ? Math.min(...times) : 0;
  const xMax = useTime ? Math.max(...times) : Math.max(1, snapshots.length - 1);
  const xSpan = xMax - xMin || 1;
  const x = (value) => margin.left + ((value - xMin) / xSpan) * plotW;

  function xFor(point) {
    const time = parseTime(point.snapshot_date) ?? (point.version !== undefined ? timeByVersion.get(point.version) : null);
    if (useTime && time !== null && time !== undefined) return x(time);
    const index = indexByVersion.get(point.version);
    if (index !== undefined) {
      const ratio = snapshots.length <= 1 ? 0.5 : index / (snapshots.length - 1);
      return margin.left + ratio * plotW;
    }
    return margin.left;
  }

  const gaps = [];
  for (let i = 1; i < snapshots.length; i += 1) {
    const prev = parseTime(snapshots[i - 1].snapshot_date);
    const next = parseTime(snapshots[i].snapshot_date);
    if (prev !== null && next !== null && next > prev) gaps.push(next - prev);
  }
  gaps.sort((a, b) => a - b);
  const medianGap = gaps.length ? gaps[Math.floor(gaps.length / 2)] : null;

  function adjacent(a, b) {
    const indexA = indexByVersion.get(a.version);
    const indexB = indexByVersion.get(b.version);
    if (indexA !== undefined && indexB !== undefined) return indexB - indexA === 1;
    const timeA = parseTime(a.snapshot_date);
    const timeB = parseTime(b.snapshot_date);
    if (timeA !== null && timeB !== null && medianGap) return (timeB - timeA) <= medianGap * 1.8;
    return true;
  }

  function runs(points) {
    const result = [];
    let run = [];
    let prev = null;
    points.forEach((point) => {
      if (prev && !adjacent(prev, point)) {
        if (run.length) result.push(run);
        run = [];
      }
      run.push(point);
      prev = point;
    });
    if (run.length) result.push(run);
    return result;
  }

  function coords(points) {
    return points.map((point) => ({
      point,
      cx: xFor(point),
      cy: y(Number(point.rating)),
    }));
  }

  function pathFor(points) {
    const usable = points.filter((point) => toNum(point.rating) !== null);
    const segments = [];
    runs(usable).forEach((run) => {
      run.forEach((point, index) => {
        const px = xFor(point).toFixed(1);
        const py = y(Number(point.rating)).toFixed(1);
        if (!segments.length || index === 0) {
          segments.push(`M${px},${py}`);
        } else {
          segments.push(`L${px},${py}`);
        }
      });
      segments.push(null); // force a new M for the next run
    });
    return segments.filter((segment) => segment !== null).join(' ');
  }

  const ratings = [];
  series.forEach((point) => { const value = toNum(point.rating); if (value !== null) ratings.push(value); });
  top3.forEach((top) => (top.series || []).forEach((point) => {
    const value = toNum(point.rating);
    if (value !== null) ratings.push(value);
  }));

  let yMin = ratings.length ? Math.min(...ratings) : 0;
  let yMax = ratings.length ? Math.max(...ratings) : 100;
  if (yMin === yMax) {
    yMin -= 10;
    yMax += 10;
  }
  const padding = Math.max(4, (yMax - yMin) * 0.08);
  yMin = Math.floor(yMin - padding);
  yMax = Math.ceil(yMax + padding);
  const ySpan = yMax - yMin || 1;
  function y(value) {
    return margin.top + plotH - ((value - yMin) / ySpan) * plotH;
  }

  const yTicks = niceTicks(yMin, yMax, Math.max(3, Math.min(6, Math.floor(plotH / 55))));
  const parts = [];

  parts.push(`<svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="График рейтинга по срезам">`);

  yTicks.forEach((tick) => {
    const py = y(tick);
    parts.push(`<line class="grid-line" x1="${margin.left}" y1="${py.toFixed(1)}" x2="${(margin.left + plotW).toFixed(1)}" y2="${py.toFixed(1)}"></line>`);
    parts.push(`<text class="tick-label" x="${margin.left - 8}" y="${(py + 3.5).toFixed(1)}" text-anchor="end">${esc(fmtNum(tick))}</text>`);
  });

  const tickCount = Math.max(2, Math.min(7, Math.floor(plotW / 90)));
  const tickIndexes = [];
  for (let i = 0; i < tickCount; i += 1) {
    const index = Math.round((i * (snapshots.length - 1)) / Math.max(1, tickCount - 1));
    if (!tickIndexes.includes(index)) tickIndexes.push(index);
  }
  tickIndexes.forEach((index) => {
    const snapshot = snapshots[index];
    if (!snapshot) return;
    const px = xFor({ version: snapshot.version, snapshot_date: snapshot.snapshot_date });
    parts.push(`<line class="grid-line faint" x1="${px.toFixed(1)}" y1="${margin.top}" x2="${px.toFixed(1)}" y2="${(margin.top + plotH).toFixed(1)}"></line>`);
    const tickLabel = plotW >= 700 ? String(snapshot.snapshot_date) : shortDate(snapshot.snapshot_date);
    parts.push(`<text class="tick-label" x="${px.toFixed(1)}" y="${(margin.top + plotH + 18).toFixed(1)}" text-anchor="middle">${esc(tickLabel)}</text>`);
  });

  parts.push(`<line class="axis-line" x1="${margin.left}" y1="${margin.top + plotH}" x2="${margin.left + plotW}" y2="${margin.top + plotH}"></line>`);
  parts.push(`<line class="axis-line" x1="${margin.left}" y1="${margin.top}" x2="${margin.left}" y2="${margin.top + plotH}"></line>`);
  parts.push(`<text class="axis-label" x="${(margin.left + plotW / 2).toFixed(1)}" y="${height - 8}" text-anchor="middle">Дата среза</text>`);
  parts.push(`<text class="axis-label" transform="translate(14 ${(margin.top + plotH / 2).toFixed(1)}) rotate(-90)" text-anchor="middle">Рейтинг</text>`);

  top3.forEach((top, index) => {
    const topSeries = (top.series || []).slice().sort((a, b) => (toNum(a.version) ?? 0) - (toNum(b.version) ?? 0));
    const colorIndex = chartTops[index] || '1';
    const path = pathFor(topSeries);
    if (path) {
      parts.push(`<path class="series-top series-top-${colorIndex}" d="${path}"></path>`);
    }
    runs(topSeries.filter((point) => toNum(point.rating) !== null)).forEach((run) => {
      if (run.length !== 1) return;
      const point = run[0];
      parts.push(`<circle class="top-dot top-dot-${colorIndex}" cx="${xFor(point).toFixed(1)}" cy="${y(Number(point.rating)).toFixed(1)}" r="2"></circle>`);
    });
  });

  const playerPoints = series.filter((point) => toNum(point.rating) !== null);
  const playerPath = pathFor(playerPoints);
  if (playerPath) parts.push(`<path class="series-player" d="${playerPath}"></path>`);

  const pointData = [];
  playerPoints.forEach((point) => {
    const index = pointData.length;
    pointData.push(point);
    const aria = `${dash(point.snapshot_date)}: место ${dash(point.rank)}, рейтинг ${dash(point.rating)}`;
    parts.push(`<circle class="point-player" cx="${xFor(point).toFixed(1)}" cy="${y(Number(point.rating)).toFixed(1)}" r="3.2" data-point="${index}" tabindex="0" role="button" aria-label="${esc(aria)}"></circle>`);
  });

  parts.push('</svg>');
  container.innerHTML = parts.join('');
  container.__pointData = pointData;
}

function pointTooltipHtml(point) {
  const rows = [
    ['Место', point.rank !== null && point.rank !== undefined ? `#${point.rank}` : '—'],
    ['Рейтинг', fmtNum(point.rating)],
    ['Адрес', dash(point.address)],
    ['Партий', fmtNum(point.games)],
  ];
  const rowsHtml = rows.map(([key, value]) => `<div class="tt-row"><span>${esc(key)}:</span> <strong>${esc(value)}</strong></div>`).join('');
  return `<div class="tt-title">${esc(dash(point.snapshot_date))} · версия ${esc(dash(point.version))}</div>${rowsHtml}`;
}

function positionTooltip(tooltip, wrap, event, anchor) {
  const rect = wrap.getBoundingClientRect();
  let baseX = rect.width / 2;
  let baseY = rect.height / 2;
  if (event && (event.clientX || event.clientY)) {
    baseX = event.clientX - rect.left;
    baseY = event.clientY - rect.top;
  } else if (anchor) {
    const anchorRect = anchor.getBoundingClientRect();
    baseX = anchorRect.left + anchorRect.width / 2 - rect.left;
    baseY = anchorRect.top - rect.top;
  }

  tooltip.hidden = false;
  const tooltipW = tooltip.offsetWidth;
  const tooltipH = tooltip.offsetHeight;
  let left = baseX + 14;
  let top = baseY - 12;
  if (left + tooltipW > rect.width - 8) left = baseX - tooltipW - 14;
  left = Math.max(8, Math.min(left, rect.width - tooltipW - 8));
  top = Math.max(8, Math.min(top, rect.height - tooltipH - 8));
  tooltip.style.left = `${left}px`;
  tooltip.style.top = `${top}px`;
}

function bindChartEvents(container, tooltip) {
  const wrap = container.closest('.chart-wrap') || container;

  const show = (event) => {
    const target = event.target;
    if (!target || !target.closest) return;
    const circle = target.closest('circle[data-point]');
    if (!circle) return;
    const point = (container.__pointData || [])[Number(circle.dataset.point)];
    if (!point) return;
    tooltip.innerHTML = pointTooltipHtml(point);
    positionTooltip(tooltip, wrap, event, circle);
  };

  container.addEventListener('mouseover', show);
  container.addEventListener('focusin', show);
  container.addEventListener('click', (event) => {
    const target = event.target;
    const circle = target && target.closest ? target.closest('circle[data-point]') : null;
    if (circle) {
      show(event);
    } else {
      tooltip.hidden = true;
    }
  });
  container.addEventListener('mouseout', (event) => {
    const target = event.target;
    const circle = target && target.closest ? target.closest('circle[data-point]') : null;
    if (!circle) return;
    const related = event.relatedTarget;
    if (related && related.closest && related.closest('circle[data-point]')) return;
    tooltip.hidden = true;
  });
  container.addEventListener('mouseleave', () => { tooltip.hidden = true; });
  container.addEventListener('focusout', () => { tooltip.hidden = true; });
}

/* =========================================================================
 * Shared person actions
 * ========================================================================= */

function handlePersonAction(button) {
  const action = button.dataset.action;
  const personId = button.dataset.personId;
  const name = button.dataset.name || '';

  if (action === 'timeline' && personId) {
    activateTab('timeline');
    if (name) $('#timeline-q').value = name;
    loadTimeline(personId, name);
  } else if (action === 'best' && name) {
    activateTab('best');
    $('#best-q').value = name;
    runBest();
  }
}

/* =========================================================================
 * FameHall tab
 * ========================================================================= */

function bindFamehall() {
  $('#famehall-form').addEventListener('submit', (event) => {
    event.preventDefault();
    loadFamehall();
  });
  $('#famehall-version').addEventListener('change', () => loadFamehall());
  const debounced = debounce(() => {
    const select = $('#famehall-version');
    if (select.dataset.filled === '1' && select.value) loadFamehall();
  }, 450);
  $('#famehall-q').addEventListener('input', debounced);
}

async function ensureFamehall(force = false) {
  const select = $('#famehall-version');
  const ok = await fillVersionSelect(select, 'famehall');
  if (!ok) {
    $('#famehall-output').innerHTML = errorState(
      'Не удалось получить список срезов. Проверьте, что сервер и база данных доступны.',
      'famehall',
    );
    return;
  }
  if (!force && state.famehall.data) return;
  await loadFamehall();
}

async function loadFamehall() {
  const select = $('#famehall-version');
  const version = select.value;
  if (!version) return;

  const token = ++famehallRequest;
  const q = $('#famehall-q').value.trim();
  const out = $('#famehall-output');
  state.famehall.loading = true;
  out.innerHTML = loadingState('Загрузка FameHall…');

  try {
    const data = await api('/api/famehall', { version, q });
    if (token !== famehallRequest) return;
    state.famehall.version = version;
    state.famehall.q = q;
    state.famehall.data = data;
    renderFamehall(data, q);
  } catch (error) {
    if (token !== famehallRequest) return;
    state.famehall.data = null;
    out.innerHTML = errorState(`Не удалось загрузить FameHall: ${error.message}`, 'famehall');
  } finally {
    if (token === famehallRequest) state.famehall.loading = false;
  }
}

function renderFamehall(data, q) {
  const out = $('#famehall-output');
  const snapshot = data.snapshot || {};
  const entries = data.entries || [];
  const total = toNum(data.total) ?? entries.length;
  const hasLast = Boolean(data.has_last_game_dates) ||
    entries.some((entry) => entry.last_game || (entry.last_game_year !== null && entry.last_game_year !== undefined));

  const filterInfo = q
    ? `По фильтру «${esc(q)}» найдено <strong>${fmtNum(entries.length)}</strong> из <strong>${fmtNum(total)}</strong> записей среза.`
    : `Записей в FameHall: <strong>${fmtNum(entries.length)}</strong>.`;

  const head = `<div class="result-head">
    <h2>FameHall · версия ${esc(dash(snapshot.version))} · ${esc(dash(snapshot.snapshot_date))}</h2>
    <p>${filterInfo} R-LIST: ${fmtNum(snapshot.rlist_count)} · FameHall: ${fmtNum(snapshot.famehall_count)} · партий HISTORY: ${fmtNum(snapshot.history_games_count)}.${snapshot.source_archive ? ` Источник: ${esc(snapshot.source_archive)}.` : ''}</p>
  </div>`;

  if (!entries.length) {
    out.innerHTML = head + emptyState(
      q ? `По фильтру «${q}» ничего не найдено.` : 'В этом срезе FameHall отсутствует или пуст.',
    );
    return;
  }

  const lastGameNotice = hasLast
    ? ''
    : '<div class="notice">В этом срезе нет колонки «Последняя партия»: она появляется с версии 249 (2003-11-03).</div>';

  const headers = [
    { label: 'Место', cls: 'num' },
    'Игрок',
    'Адрес',
    { label: 'Партий', cls: 'num' },
    { label: 'Рейтинг', cls: 'num' },
  ];
  if (hasLast) headers.push('Последняя партия');

  const rows = entries.map((entry) => {
    const row = [
      num(entry.rank),
      htmlCell(playerCell(entry.name, entry.distinguisher), 'cell-player'),
      { text: dash(entry.address), cls: 'cell-address' },
      num(entry.games),
      num(entry.rating),
    ];
    if (hasLast) row.push(lastGameText(entry));
    return row;
  });

  out.innerHTML = head + lastGameNotice + table(headers, rows);
}

/* =========================================================================
 * History tab
 * ========================================================================= */

function bindHistory() {
  $('#history-form').addEventListener('submit', (event) => {
    event.preventDefault();
    loadHistory();
  });
  $('#history-version').addEventListener('change', () => loadHistory());
  $('#history-list').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-game-no]');
    if (!button) return;
    loadGame(button.dataset.gameNo);
  });
}

async function ensureHistory(force = false) {
  const select = $('#history-version');
  const ok = await fillVersionSelect(select, 'history');
  if (!ok) {
    $('#history-list').innerHTML = errorState(
      'Не удалось получить список срезов. Проверьте, что сервер и база данных доступны.',
      'history',
    );
    return;
  }
  if (!force && state.history.games) return;
  await loadHistory();
}

let historyRequest = 0;

async function loadHistory() {
  const select = $('#history-version');
  const version = select.value;
  if (!version) return;

  const token = ++historyRequest;
  const list = $('#history-list');
  const detail = $('#history-detail');
  list.innerHTML = loadingState('Загрузка списка партий…');
  detail.innerHTML = '<div class="state idle">Выберите партию в списке.</div>';
  state.history.selectedGame = null;

  try {
    const data = await api('/api/history', { version });
    if (token !== historyRequest) return;
    state.history.version = version;
    state.history.snapshot = data.snapshot || {};
    state.history.games = data.games || [];
    renderHistoryList(data);
  } catch (error) {
    if (token !== historyRequest) return;
    state.history.games = null;
    list.innerHTML = errorState(`Не удалось загрузить HISTORY: ${error.message}`, 'history');
  }
}

function historyGameItem(game) {
  return `<button type="button" class="game-item" data-game-no="${esc(game.game_no)}">
    <span class="game-item-top">
      <span class="game-no">№ ${esc(dash(game.game_no))}</span>
      <span class="game-date">${esc(dash(game.finished_date))}</span>
    </span>
    <span class="game-item-mid">GM: ${esc(dash(game.game_master))} · ID: ${esc(dash(game.game_id))}</span>
    <span class="game-item-bottom">
      <span>ср. рейтинг ${esc(fmtNum(game.avg_rating))}</span>
      <span>${esc(fmtNum(game.players_count))} игроков</span>
    </span>
  </button>`;
}

function renderHistoryList(data) {
  const list = $('#history-list');
  const games = data.games || [];
  const snapshot = data.snapshot || {};

  if (!games.length) {
    list.innerHTML = emptyState('В этом срезе партий нет.');
    return;
  }

  list.innerHTML = `<div class="history-list-head">
      <strong>Версия ${esc(dash(snapshot.version))}</strong>
      <span class="muted small">${esc(dash(snapshot.snapshot_date))} · партий: ${games.length}</span>
    </div>
    <div class="game-list" role="list">
      ${games.map(historyGameItem).join('')}
    </div>`;
}

async function loadGame(gameNo) {
  const version = $('#history-version').value;
  if (!version) return;

  state.history.selectedGame = String(gameNo);
  $$('#history-list .game-item').forEach((button) => {
    button.classList.toggle('active', button.dataset.gameNo === String(gameNo));
  });

  const detail = $('#history-detail');
  detail.innerHTML = loadingState('Загрузка партии…');

  try {
    const data = await api('/api/history', { version, game_no: gameNo });
    renderGame(data);
    if (window.matchMedia('(max-width: 900px)').matches) {
      detail.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  } catch (error) {
    detail.innerHTML = errorState(`Не удалось загрузить партию: ${error.message}`, 'game');
  }
}

function renderGame(data) {
  const detail = $('#history-detail');
  const game = data.game;
  if (!game) {
    detail.innerHTML = emptyState('Данные партии не найдены.');
    return;
  }

  const players = (game.players || []).slice().sort((a, b) => (toNum(a.player_order) ?? 0) - (toNum(b.player_order) ?? 0));

  const playerRows = players.map((player) => {
    const oldRating = toNum(player.old_rating);
    const newRating = toNum(player.new_rating);
    const delta = oldRating !== null && newRating !== null ? newRating - oldRating : null;
    let deltaCell = num('');
    if (delta !== null) {
      const cls = delta > 0 ? 'delta-pos' : delta < 0 ? 'delta-neg' : 'delta-zero';
      const sign = delta > 0 ? '+' : '';
      deltaCell = { text: `${sign}${delta}`, cls: `num delta ${cls}` };
    }
    return [
      htmlCell(`<span class="player-order">${esc(dash(player.player_order))}</span> ${esc(dash(player.player_name))}`, 'cell-player'),
      num(player.old_rating),
      num(player.game_rating),
      num(player.new_rating),
      deltaCell,
    ];
  });

  const playersTable = playerRows.length
    ? table([
      'Игрок',
      { label: 'Старый рейтинг', cls: 'num' },
      { label: 'Игровой рейтинг', cls: 'num' },
      { label: 'Новый рейтинг', cls: 'num' },
      { label: 'Дельта', cls: 'num' },
    ], playerRows)
    : emptyState('Список игроков пуст.');

  detail.innerHTML = `<article class="game-card">
    <header class="game-card-head">
      <h2>Партия № ${esc(dash(game.game_no))}</h2>
      <span class="badge">GM: ${esc(dash(game.game_master))}</span>
    </header>
    <dl class="game-meta">
      <div><dt>ID партии</dt><dd>${esc(dash(game.game_id))}</dd></div>
      <div><dt>Дата окончания</dt><dd>${esc(dash(game.finished_date))}</dd></div>
      <div><dt>Средний рейтинг</dt><dd>${esc(fmtNum(game.avg_rating))}</dd></div>
      <div><dt>Игроков</dt><dd>${esc(fmtNum(players.length))}</dd></div>
    </dl>
    ${playersTable}
  </article>`;
}

/* =========================================================================
 * Retry buttons
 * ========================================================================= */

function bindRetries() {
  document.addEventListener('click', (event) => {
    const button = event.target.closest('[data-retry]');
    if (!button) return;
    const kind = button.dataset.retry;

    if (kind === 'search') {
      runSearch();
    } else if (kind === 'best') {
      runBest();
    } else if (kind === 'timeline') {
      if (state.timeline.selected) loadTimeline(state.timeline.selected, state.timeline.selectedName);
    } else if (kind === 'timeline-search') {
      searchTimelinePersons();
    } else if (kind === 'famehall') {
      const select = $('#famehall-version');
      if (select.dataset.filled === '1' && select.value) loadFamehall();
      else ensureFamehall(true);
    } else if (kind === 'history') {
      const select = $('#history-version');
      if (select.dataset.filled === '1' && select.value) loadHistory();
      else ensureHistory(true);
    } else if (kind === 'game' && state.history.selectedGame) {
      loadGame(state.history.selectedGame);
    }
  });
}

/* =========================================================================
 * Init
 * ========================================================================= */

function bindTabs() {
  $$('.tab').forEach((link) => {
    link.addEventListener('click', (event) => {
      event.preventDefault();
      activateTab(link.dataset.tab, true);
    });
  });
  window.addEventListener('hashchange', () => activateTab(tabFromHash(), false));
}

function init() {
  bindTabs();
  bindSearch();
  bindBest();
  bindTimeline();
  bindFamehall();
  bindHistory();
  bindRetries();
  loadStats();
  loadSnapshots().catch(() => {});
  activateTab(tabFromHash(), false);
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}
