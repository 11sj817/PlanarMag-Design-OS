/* PlanarMag Design OS · V1 科研工作台 — 前端逻辑（本地离线，无外部依赖）
 * 所有结果均来自后端 API；界面不伪造数据、不隐藏失败/UNVERIFIED。
 * 硬件始终 NOT_RELEASED。所有动态文本通过 textContent/DOM 节点写入（不使用 HTML 字符串注入）。
 */
(function () {
  'use strict';

  if (window.__PMDOS_STUDIO_BOOTED__) return;
  window.__PMDOS_STUDIO_BOOTED__ = true;

  var SVG_NS = 'http:' + '//www.w3.org/2000/svg';
  var ACTIVE_JOB_STATUSES = ['PENDING', 'RUNNING', 'PAUSED', 'BLOCKED'];
  var TERMINAL_JOB_STATUSES = ['SUCCEEDED', 'FAILED', 'CANCELLED'];

  var state = {
    project: null,
    projectDirty: false,
    projectSource: 'none',
    projectRevision: 0,
    versions: [],
    versionsRequest: 0,
    applied: null,
    draft: null,
    comparisons: [],
    health: null,
    bootstrap: null,
    existing: null,
    existingError: null,
    cores: null,
    coresMaterialOptions: '',
    literature: null,
    literatureLoaded: false,
    benchmarksLoaded: false,
    datasetsLoaded: false,
    modelsLoaded: false,
    l4TemplateLoaded: false,
    activePanel: 'project',
    selectedJobId: null,
    currentJob: null,
    jobs: [],
    jobPollTimer: null,
    jobListTick: 0,
    jobLogsNext: 0,
    jobLogsJobId: null,
    jobLogsText: '',
    geometryData: null,
    previewUrls: [],
    optimizeData: null,
    reranked: [],
    optimizeBusy: false,
    optimizeSelected: null,
    optimizeSelectedIndex: null,
    optimizeAxes: { x: null, y: null },
    previewPanelActive: false
  };

  // ------------------------------------------------------------------
  // DOM helpers (safe DOM construction only)
  // ------------------------------------------------------------------
  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function appendChildren(node, children) {
    for (var i = 0; i < children.length; i++) {
      var c = children[i];
      if (c === null || c === undefined || c === false) continue;
      if (Array.isArray(c)) { appendChildren(node, c); continue; }
      if (c instanceof Node) { node.appendChild(c); continue; }
      node.appendChild(document.createTextNode(String(c)));
    }
  }

  function h(tag, props) {
    var node = document.createElement(tag);
    var rest = Array.prototype.slice.call(arguments, 2);
    if (props && typeof props === 'object' && !(props instanceof Node) && !Array.isArray(props)) {
      var keys = Object.keys(props);
      for (var i = 0; i < keys.length; i++) {
        var k = keys[i];
        var v = props[k];
        if (v === null || v === undefined || v === false) continue;
        if (k === 'class' || k === 'className') node.className = v;
        else if (k === 'text') node.textContent = String(v);
        else if (k === 'style' && typeof v === 'object') { Object.keys(v).forEach(function (sk) { node.style[sk] = v[sk]; }); }
        else if (k === 'dataset' && typeof v === 'object') { Object.keys(v).forEach(function (dk) { node.dataset[dk] = v[dk]; }); }
        else if (k.indexOf('on') === 0 && typeof v === 'function') node.addEventListener(k.slice(2).toLowerCase(), v);
        else if (k === 'attrs' && typeof v === 'object') {
          Object.keys(v).forEach(function (ak) { if (v[ak] !== null && v[ak] !== undefined && v[ak] !== false) node.setAttribute(ak, String(v[ak])); });
        } else if (v === true) node.setAttribute(k, '');
        else node.setAttribute(k, String(v));
      }
    } else if (props !== null && props !== undefined) {
      rest.unshift(props);
    }
    appendChildren(node, rest);
    return node;
  }

  function svgEl(tag, attrs) {
    var node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        node.setAttribute(k, String(v));
      });
    }
    var rest = Array.prototype.slice.call(arguments, 2);
    for (var i = 0; i < rest.length; i++) {
      var c = rest[i];
      if (c === null || c === undefined || c === false) continue;
      if (c instanceof Node) node.appendChild(c);
      else node.appendChild(document.createTextNode(String(c)));
    }
    return node;
  }

  function clear(node) { if (node) { while (node.firstChild) node.removeChild(node.firstChild); } return node; }

  function deepClone(obj) { return JSON.parse(JSON.stringify(obj)); }
  function sleep(ms) { return new Promise(function (resolve) { setTimeout(resolve, ms); }); }

  // ------------------------------------------------------------------
  // Formatting & status helpers
  // ------------------------------------------------------------------
  function clip(s, n) {
    s = (s === null || s === undefined) ? '' : String(s);
    return s.length > n ? s.slice(0, n) + '…' : s;
  }

  function formatValue(v) {
    if (v === null || v === undefined) return '—';
    if (typeof v === 'boolean') return v ? 'true' : 'false';
    if (typeof v === 'number') {
      if (!Number.isFinite(v)) return String(v);
      var a = Math.abs(v);
      if (a !== 0 && (a >= 1e7 || a < 1e-5)) return v.toExponential(4);
      return String(Number(v.toPrecision(7)));
    }
    if (typeof v === 'string') return clip(v, 400);
    if (Array.isArray(v)) {
      var allPrimitive = v.every(function (x) { return x === null || typeof x !== 'object'; });
      if (allPrimitive) return clip(v.map(formatValue).join(', '), 400);
      return '[数组 ' + v.length + ' 项]';
    }
    if (typeof v === 'object') {
      try { return clip(JSON.stringify(v) || '{}', 300); } catch (e) { return '[对象]'; }
    }
    return clip(String(v), 300);
  }

  function statusKind(value) {
    var s = String(value === null || value === undefined ? '' : value).toUpperCase();
    if (!s) return 'neutral';
    if (/FAIL|ERROR|CANCELLED|NOT_IMPLEMENTED|INVALID_INPUT|PARSE_ERROR|NO_REPORT|NOT_FOUND/.test(s)) return 'bad';
    if (/UNVERIFIED|WARN|PARTIAL|BLOCKED|PENDING|PAUSED|DRY_RUN|PLANNED|DESIGN_ONLY|NOT_RELEASED|SKIPPED|NOT_APPROVED|NO_FEASIBLE/.test(s)) return 'warn';
    if (s === 'PASS' || s === 'OK' || s === 'SUCCEEDED' || s === 'VERIFIED' || s === 'EXPORTED' || s === 'SAVED' || s === 'PARSED' || s === 'READY' || /^PASS_/.test(s)) return 'ok';
    if (/HIGH_FIDELITY_REVIEW_REQUIRED/.test(s)) return 'warn';
    if (/VERIFIED_LIVE|RELEASED_RESEARCH/.test(s)) return 'ok';
    return 'neutral';
  }

  function makeBadge(value, kind) {
    var text = (value === null || value === undefined || value === '') ? '—' : String(value);
    return h('span', { class: 'badge ' + (kind || statusKind(value)), text: text });
  }

  function getPath(obj, path) {
    if (!obj || typeof obj !== 'object') return undefined;
    var parts = String(path).split('.');
    var cur = obj;
    for (var i = 0; i < parts.length; i++) {
      if (cur === null || cur === undefined || typeof cur !== 'object') return undefined;
      cur = cur[parts[i]];
    }
    return cur;
  }

  function getPathLoose(row, key) {
    if (!row || typeof row !== 'object') return undefined;
    if (Object.prototype.hasOwnProperty.call(row, key)) return row[key];
    if (String(key).indexOf('.') >= 0) return getPath(row, key);
    return undefined;
  }

  function setPath(obj, path, value) {
    if (!obj || typeof obj !== 'object') return;
    var parts = String(path).split('.');
    var cur = obj;
    for (var i = 0; i < parts.length - 1; i++) {
      var k = parts[i];
      if (!cur[k] || typeof cur[k] !== 'object' || Array.isArray(cur[k])) cur[k] = {};
      cur = cur[k];
    }
    cur[parts[parts.length - 1]] = value;
  }

  function trimNumber(n) {
    if (typeof n !== 'number' || !Number.isFinite(n)) return '';
    return String(Number(n.toPrecision(8)));
  }

  // ------------------------------------------------------------------
  // API layer
  // ------------------------------------------------------------------
  function ApiError(message, opts) {
    this.name = 'ApiError';
    this.message = message;
    opts = opts || {};
    this.status = opts.status || 0;
    this.code = opts.code || 'ERROR';
    this.payload = opts.payload || null;
  }
  ApiError.prototype = Object.create(Error.prototype);
  ApiError.prototype.constructor = ApiError;

  async function api(path, opts) {
    opts = opts || {};
    var method = opts.method || 'GET';
    var timeout = opts.timeout || 25000;
    var expect = opts.expect || 'json';
    var ctrl = new AbortController();
    var timer = setTimeout(function () { ctrl.abort(); }, timeout);
    var init = { method: method, signal: ctrl.signal, cache: 'no-store', headers: { 'Accept': expect === 'json' ? 'application/json' : '*/*' } };
    if (opts.body !== undefined && opts.body !== null) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    var resp;
    try {
      resp = await fetch(path, init);
    } catch (err) {
      clearTimeout(timer);
      if (err && err.name === 'AbortError') throw new ApiError('请求超时（' + Math.round(timeout / 1000) + ' s）：' + path, { code: 'TIMEOUT' });
      throw new ApiError('无法连接后端：' + path + '（请确认本地 Studio 服务已启动）', { code: 'NETWORK' });
    }
    clearTimeout(timer);
    var text = '';
    try { text = await resp.text(); } catch (e) { text = ''; }
    var payload = null;
    if (expect === 'json' && text) {
      try { payload = JSON.parse(text); } catch (e) { payload = null; }
    }
    if (!resp.ok) {
      var detail = '';
      if (payload && typeof payload === 'object') {
        if (Array.isArray(payload.errors) && payload.errors.length) detail = payload.errors.join('; ');
        if (!detail) detail = payload.error || payload.detail || payload.message || '';
      }
      if (!detail) detail = clip(text, 240);
      if (resp.status === 404 || resp.status === 501 || resp.status === 503) {
        throw new ApiError('后端未实现/不可用（HTTP ' + resp.status + '）' + (detail ? '：' + detail : ''), { status: resp.status, code: 'NOT_IMPLEMENTED', payload: payload });
      }
      var prefix = resp.status === 400 ? '请求参数错误（HTTP 400）' : '请求失败（HTTP ' + resp.status + '）';
      throw new ApiError(prefix + (detail ? '：' + detail : ''), { status: resp.status, code: 'HTTP_' + resp.status, payload: payload });
    }
    if (expect === 'json') {
      if (payload === null) {
        if (!text) return {};
        throw new ApiError('后端返回了非 JSON 响应（' + path + '）', { status: resp.status, code: 'BAD_JSON' });
      }
      return payload;
    }
    return text;
  }

  async function rawFetch(path, opts) {
    opts = opts || {};
    var timeout = opts.timeout || 12000;
    var ctrl = new AbortController();
    var timer = setTimeout(function () { ctrl.abort(); }, timeout);
    try {
      var resp = await fetch(path, { signal: ctrl.signal, cache: 'no-store' });
      var ct = (resp.headers.get('content-type') || '').toLowerCase();
      if (!resp.ok) { clearTimeout(timer); return { ok: false, status: resp.status, contentType: ct }; }
      if (opts.as === 'text') {
        var text = await resp.text();
        clearTimeout(timer);
        return { ok: true, status: resp.status, contentType: ct, text: text };
      }
      var blob = await resp.blob();
      clearTimeout(timer);
      return { ok: true, status: resp.status, contentType: ct, blob: blob };
    } catch (err) {
      clearTimeout(timer);
      return { ok: false, status: 0, error: err && err.name === 'AbortError' ? 'TIMEOUT' : 'NETWORK' };
    }
  }

  function errorNode(err) {
    var isMissing = err && (err.code === 'NOT_IMPLEMENTED' || /后端未实现\/不可用/.test(String(err.message || '')));
    var card = h('div', { class: 'result-card error-box' });
    card.appendChild(h('div', { class: 'error-title', text: isMissing ? '后端未实现/不可用' : '请求失败' }));
    card.appendChild(h('div', { class: 'error-detail', text: err && err.message ? err.message : String(err) }));
    if (err && err.payload) card.appendChild(jsonDetails(err.payload, '错误响应 JSON'));
    return card;
  }

  function showError(area, err) {
    if (!area) return;
    clear(area);
    area.appendChild(errorNode(err));
  }

  function beginLoading(area, text) {
    if (!area) return;
    clear(area);
    area.appendChild(h('div', { class: 'loading' }, h('span', { class: 'spinner', attrs: { 'aria-hidden': 'true' } }), h('span', { text: text || '正在请求后端…' })));
  }

  function showBanner(text, kind) {
    var b = $('#global-banner');
    if (!b) return;
    clear(b);
    b.className = 'banner' + (kind === 'bad' ? ' bad' : kind === 'ok' ? ' ok' : '');
    b.textContent = text;
  }

  function hideBanner() {
    var b = $('#global-banner');
    if (b) { b.className = 'banner hidden'; b.textContent = ''; }
  }

  function bindClick(id, handler, areaId) {
    var btn = document.getElementById(id);
    if (!btn) return;
    btn.addEventListener('click', async function () {
      if (btn.disabled) return;
      btn.disabled = true;
      btn.classList.add('is-busy');
      try {
        await handler(btn);
      } catch (err) {
        if (areaId && document.getElementById(areaId)) showError(document.getElementById(areaId), err);
        else showBanner(err && err.message ? err.message : String(err), 'bad');
      } finally {
        btn.disabled = false;
        btn.classList.remove('is-busy');
      }
    });
  }

  // ------------------------------------------------------------------
  // Shared render helpers
  // ------------------------------------------------------------------
  function resultHeader(data, extraPairs) {
    var row = h('div', { class: 'status-row' });
    if (data && typeof data === 'object' && !Array.isArray(data)) {
      if ('ok' in data) row.appendChild(makeBadge(data.ok ? 'ok' : 'ok=false', data.ok ? 'ok' : 'bad'));
      if (data.status !== undefined && data.status !== null) row.appendChild(makeBadge(String(data.status)));
      if (data.hardware !== undefined && data.hardware !== null) row.appendChild(makeBadge(String(data.hardware)));
      if (data.status === 'NOT_IMPLEMENTED') row.appendChild(makeBadge('后端未实现/不可用', 'bad'));
    } else if (Array.isArray(data)) {
      row.appendChild(makeBadge('数组 ' + data.length + ' 项'));
    } else {
      row.appendChild(makeBadge(formatValue(data)));
    }
    (extraPairs || []).forEach(function (p) {
      if (p && p[0] !== null && p[0] !== undefined && p[0] !== '') row.appendChild(makeBadge(p[0], p[1]));
    });
    return row;
  }

  function warningsNode(warnings, title) {
    if (!Array.isArray(warnings) || warnings.length === 0) return null;
    return h('div', { class: 'result-card warn-box' },
      h('h4', { text: (title || '警告 / 未验证提示') + '（' + warnings.length + '）' }),
      h('ul', { class: 'note-list warnings' }, warnings.map(function (w) { return h('li', { text: clip(typeof w === 'string' ? w : JSON.stringify(w), 1000) }); }))
    );
  }

  function listNode(title, items, cls) {
    if (!Array.isArray(items) || items.length === 0) return null;
    return h('div', { class: 'result-card' },
      h('h4', { text: title + '（' + items.length + '）' }),
      h('ul', { class: 'note-list ' + (cls || '') }, items.map(function (w) { return h('li', { text: clip(typeof w === 'string' ? w : JSON.stringify(w), 900) }); }))
    );
  }

  function cardsNode(obj, opts) {
    opts = opts || {};
    var exclude = opts.exclude || ['ok', 'status', 'hardware', 'warnings'];
    var grid = h('div', { class: 'card-grid' });
    var count = 0;
    var shown = 0;
    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return null;
    Object.keys(obj).forEach(function (k) {
      var v = obj[k];
      if (exclude.indexOf(k) >= 0) return;
      if (v !== null && typeof v === 'object') return;
      count++;
      if (opts.limit && shown >= opts.limit) return;
      shown++;
      var kind = statusKind(v);
      var cls = 'stat-card' + (kind === 'bad' ? ' bad' : kind === 'ok' ? ' good' : '');
      var valNode = h('div', { class: 'stat-value' });
      if (typeof v === 'boolean' && k === 'ok') valNode.appendChild(makeBadge(v ? 'ok' : 'ok=false', v ? 'ok' : 'bad'));
      else if (typeof v === 'string' && ['status', 'state', 'hardware', 'method', 'data_tier', 'validation_status'].indexOf(k) >= 0) valNode.appendChild(makeBadge(v));
      else valNode.textContent = formatValue(v);
      grid.appendChild(h('div', { class: cls }, h('div', { class: 'stat-label', text: k }), valNode));
    });
    return count ? grid : null;
  }

  function jsonDetails(obj, label) {
    var text;
    try { text = JSON.stringify(obj, null, 2); } catch (err) { text = '[无法序列化：' + (err && err.message) + ']'; }
    if (typeof text !== 'string') text = String(text);
    if (text.length > 260000) text = text.slice(0, 260000) + '\n…（已截断，完整内容以后端返回/文件为准）';
    return h('details', { class: 'json-view' },
      h('summary', { text: label || '原始 JSON（完整响应）' }),
      h('pre', { text: text })
    );
  }

  function renderTable(rows, opts) {
    opts = opts || {};
    if (!Array.isArray(rows)) return h('div', { class: 'table-note', text: opts.emptyText || '无数据' });
    if (rows.length === 0) return h('div', { class: 'table-note', text: opts.emptyText || '（空表：0 条记录）' });
    var cols = opts.columns;
    var data = rows;
    if (!cols) {
      var first = null;
      for (var i = 0; i < rows.length; i++) { if (rows[i] && typeof rows[i] === 'object' && !Array.isArray(rows[i])) { first = rows[i]; break; } }
      if (!first) {
        cols = [{ key: null, label: '值' }];
        data = rows.map(function (r) { return { value: r }; });
      } else {
        var keys = Object.keys(first);
        var scalar = keys.filter(function (k) { return first[k] === null || typeof first[k] !== 'object'; });
        var chosen = scalar.slice(0, 8);
        if (chosen.length < 2) chosen = keys.slice(0, 8);
        cols = chosen.map(function (k) { return { key: k, label: k }; });
      }
    }
    var maxRows = opts.maxRows || 25;
    var shown = data.slice(0, maxRows);
    var table = h('table', { class: 'data-table' });
    var trh = h('tr');
    cols.forEach(function (col) { trh.appendChild(h('th', { text: col.label || col.key || '' })); });
    table.appendChild(h('thead', {}, trh));
    var tbody = h('tbody');
    shown.forEach(function (row) {
      var tr = h('tr');
      if (opts.rowClass) { var c = opts.rowClass(row); if (c) tr.classList.add(c); }
      if (opts.onRowClick) {
        tr.classList.add('clickable');
        tr.addEventListener('click', function () { opts.onRowClick(row); });
      }
      cols.forEach(function (col) {
        var val = col.key === null ? row : (typeof col.get === 'function' ? col.get(row) : getPathLoose(row, col.key));
        var td;
        if (typeof col.render === 'function') td = h('td', {}, col.render(row));
        else if (col.badge) td = h('td', {}, makeBadge(val === null || val === undefined ? '—' : String(val).toUpperCase(), statusKind(val)));
        else td = h('td', { text: formatValue(val) });
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    var out = h('div', {}, h('div', { class: 'table-wrap' }, table));
    if (data.length > maxRows) out.appendChild(h('div', { class: 'table-note', text: '仅显示前 ' + maxRows + ' 行，共 ' + data.length + ' 行；完整数据见下方原始 JSON。' }));
    return out;
  }

  function treeNode(key, value, depth, opts) {
    opts = opts || {};
    var maxDepth = opts.maxDepth || 3;
    var maxRows = opts.maxRows || 12;
    if (value === null || value === undefined || typeof value !== 'object') {
      return h('div', { class: 'kv-inline' }, h('strong', { text: key + ': ' }), h('span', { text: formatValue(value) }));
    }
    if (Array.isArray(value)) {
      if (value.length === 0) return null;
      var allSimple = value.every(function (x) { return typeof x === 'string' || typeof x === 'number' || typeof x === 'boolean'; });
      if (allSimple) {
        if (['warnings', 'limitations', 'assumptions', 'errors', 'missing', 'notes', 'reasons', 'not_covered', 'covered', 'suggestions'].indexOf(key) >= 0) {
          return h('div', {}, h('div', { class: 'tree-title', text: key + '（' + value.length + '）' }),
            h('ul', { class: 'note-list' }, value.map(function (x) { return h('li', { text: clip(String(x), 700) }); })));
        }
        if (value.length <= 12 && value.every(function (x) { return String(x).length < 60; })) {
          return h('div', {}, h('div', { class: 'tree-title', text: key + '（' + value.length + '）' }),
            h('div', { class: 'chips' }, value.map(function (x) { return h('span', { class: 'chip', text: String(x) }); })));
        }
        return h('div', {}, h('div', { class: 'tree-title', text: key + '（' + value.length + '）' }),
          h('div', { class: 'kv-inline' }, h('span', { text: clip(value.join(', '), 700) })));
      }
      var allObjects = value.every(function (x) { return x && typeof x === 'object' && !Array.isArray(x); });
      if (allObjects) {
        var det = h('details', { class: 'tree-section', open: depth <= 1 ? true : null },
          h('summary', { text: key + '（' + value.length + ' 项）' }),
          renderTable(value, { maxRows: depth >= maxDepth ? 6 : maxRows }));
        return det;
      }
      return h('details', { class: 'tree-section' }, h('summary', { text: key + '（' + value.length + ' 项）' }), jsonDetails(value, '展开 JSON'));
    }
    // plain object
    var keys = Object.keys(value);
    if (keys.length === 0) return null;
    var flatKeys = keys.filter(function (k) { return value[k] === null || typeof value[k] !== 'object'; });
    var complexKeys = keys.filter(function (k) { return value[k] !== null && typeof value[k] === 'object'; });
    var body = [];
    var cards = cardsNode(value, { exclude: ['ok', 'status', 'hardware', 'warnings', 'error'], limit: opts.cardLimit || 14 });
    if (cards) body.push(cards);
    flatKeys.forEach(function (k) {
      if (['ok', 'status', 'hardware', 'error'].indexOf(k) >= 0) return;
      if (/warning|limitation|missing|reason|note|advice|detail|message/i.test(k) && typeof value[k] === 'string' && value[k]) {
        body.push(h('div', { class: 'table-note', text: k + ': ' + clip(value[k], 500) }));
      }
    });
    if (depth >= maxDepth) {
      body.push(jsonDetails(value, '展开 JSON（' + keys.length + ' 字段）'));
      return depth === 0 ? h('div', { class: 'tree-group' }, body) : h('details', { class: 'tree-section' }, h('summary', { text: key + '（' + keys.length + ' 字段）' }), body);
    }
    complexKeys.forEach(function (k) {
      var child = treeNode(k, value[k], depth + 1, opts);
      if (child) body.push(child);
    });
    if (depth === 0) return h('div', { class: 'tree-group' }, body);
    return h('details', { class: 'tree-section', open: depth <= 1 ? true : null },
      h('summary', { text: key + '（' + keys.length + ' 字段）' }), body);
  }

  function renderGeneric(container, data, opts) {
    if (!container) return;
    opts = opts || {};
    clear(container);
    var isObj = data && typeof data === 'object' && !Array.isArray(data);
    var cardCls = 'result-card' + (isObj && data.ok === false ? ' warn-box' : '');
    var card = h('div', { class: cardCls });
    card.appendChild(resultHeader(data, opts.extraBadges));
    if (isObj && data.status === 'NOT_IMPLEMENTED') {
      card.appendChild(h('div', { class: 'result-card error-box' },
        h('div', { class: 'error-title', text: '后端未实现/不可用' }),
        h('div', { class: 'error-detail', text: String(data.error || data.detail || '后端模块缺失或端点未实现') })));
    } else if (isObj && data.error) {
      card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端返回错误/失败' }), h('div', { class: 'error-detail', text: String(data.error) })));
    }
    var wn = warningsNode(isObj ? data.warnings : null);
    if (wn) card.appendChild(wn);
    var tree = treeNode(isObj ? '响应' : '列表', data, 0, { maxDepth: opts.maxDepth || 3, maxRows: opts.maxRows || 12, cardLimit: opts.cardLimit || 14 });
    if (tree) card.appendChild(tree);
    if (opts.showRaw !== false) card.appendChild(jsonDetails(data));
    container.appendChild(card);
  }

  function downloadsNode(data) {
    if (!data || typeof data !== 'object') return null;
    var src = data.downloads || data.download_urls || null;
    if (!src || typeof src !== 'object') return null;
    var links = [];
    Object.keys(src).forEach(function (k) {
      var v = src[k];
      if (typeof v === 'string' && /^(\.?\/)/.test(v)) links.push(h('a', { href: v, download: '', text: '下载 ' + k }));
    });
    if (!links.length) return null;
    return h('div', { class: 'chips' }, links);
  }

  function checksNode(checks) {
    if (!Array.isArray(checks) || checks.length === 0) return null;
    var rows = checks.map(function (c) {
      c = (c && typeof c === 'object') ? c : { detail: String(c) };
      return {
        name: c.name || c.id || c.check || c.title || '',
        id: c.id || c.check || '',
        status: c.status || (c.ok === true ? 'PASS' : (c.ok === false ? 'FAIL' : '')),
        detail: c.detail || c.message || c.description || ''
      };
    });
    return h('div', {},
      h('h4', { text: '检查项（' + rows.length + '）' }),
      renderTable(rows, {
        maxRows: 80,
        columns: [
          { key: 'name', label: '检查' },
          { key: 'id', label: 'ID' },
          { key: 'status', label: '状态', badge: true },
          { key: 'detail', label: '详情' }
        ]
      }));
  }

  function extractArray(data, keys) {
    if (Array.isArray(data)) return data;
    if (!data || typeof data !== 'object') return null;
    for (var i = 0; i < keys.length; i++) {
      if (Array.isArray(data[keys[i]])) return data[keys[i]];
    }
    return null;
  }

  // ------------------------------------------------------------------
  // Project form & project panel
  // ------------------------------------------------------------------
  var PROJECT_FIELDS = [
    { group: '项目与工况（顶层字段）', fields: [
      { path: 'id', label: '项目 ID', type: 'text' },
      { path: 'name', label: '项目名称', type: 'text' },
      { path: 'topology', label: '拓扑', type: 'select', options: ['LLC', 'generic'] },
      { path: 'input_voltage_v', label: '输入电压 Vin', unit: 'V', type: 'number', step: 'any' },
      { path: 'output_voltage_v', label: '输出电压 Vout', unit: 'V', type: 'number', step: 'any' },
      { path: 'output_power_w', label: '输出功率 Pout', unit: 'W', type: 'number', step: 'any' },
      { path: 'frequency_hz', label: '开关频率 f', unit: 'Hz', type: 'number', step: 'any' },
      { path: 'efficiency_target', label: '效率目标 η', unit: '0–1', type: 'number', step: '0.01' },
      { path: 'ambient_c', label: '环境温度', unit: '°C', type: 'number', step: 'any' },
      { path: 'max_temp_c', label: '最高允许温度', unit: '°C', type: 'number', step: 'any' }
    ] },
    { group: '磁芯（project.core）', fields: [
      { path: 'core.core_id', label: '磁芯 ID', type: 'text' },
      { path: 'core.material', label: '磁芯材料', type: 'text' },
      { path: 'core.shape', label: '磁芯形状', type: 'text' },
      { path: 'core.ae_m2', label: '有效截面积 Ae', unit: 'mm²', scale: 1e6, type: 'number', step: 'any' },
      { path: 'core.le_m', label: '有效磁路长度 le', unit: 'mm', scale: 1e3, type: 'number', step: 'any' },
      { path: 'core.ve_m3', label: '有效体积 Ve', unit: 'mm³', scale: 1e9, type: 'number', step: 'any' },
      { path: 'core.aw_m2', label: '窗口面积 Aw', unit: 'mm²', scale: 1e6, type: 'number', step: 'any' },
      { path: 'core.gap_m', label: '总气隙 gap', unit: 'mm', scale: 1e3, type: 'number', step: 'any' },
      { path: 'core.mu_r', label: '相对磁导率 μr', unit: '1', type: 'number', step: 'any' },
      { path: 'core.bmax_t', label: '磁通密度上限 Bmax', unit: 'T', type: 'number', step: 'any' },
      { path: 'core.temp_c', label: '磁芯损耗温度', unit: '°C', type: 'number', step: 'any' }
    ] },
    { group: '绕组与层叠（project.winding）', fields: [
      { path: 'winding.sequence', label: '层序 sequence', type: 'text', placeholder: 'SPPS' },
      { path: 'winding.layer_count', label: '铜层数（按层序）', unit: '层', type: 'number', readonly: true },
      { path: 'winding.primary_series_parallel', label: '原边连接', type: 'select', options: ['series', 'parallel'] },
      { path: 'winding.secondary_series_parallel', label: '副边连接', type: 'select', options: ['series', 'parallel'] },
      { path: 'winding.primary_turns', label: '原边总匝数 Np', unit: '匝', type: 'number', step: '1', integer: true, min: '1' },
      { path: 'winding.secondary_turns', label: '副边总匝数 Ns', unit: '匝', type: 'number', step: '1', integer: true, min: '1' },
      { path: 'winding.windings.P.turns_per_layer', label: '原边每层匝数', unit: '匝/层', type: 'number', step: '1', integer: true, min: '1' },
      { path: 'winding.windings.S.turns_per_layer', label: '副边每层匝数', unit: '匝/层', type: 'number', step: '1', integer: true, min: '1' },
      { path: 'winding.foil_thickness_m', label: '铜厚（箔厚）', unit: 'µm', scale: 1e6, type: 'number', step: 'any' },
      { path: 'winding.foil_width_m', label: '请求箔宽（实际见几何）', unit: 'mm', scale: 1e3, type: 'number', step: 'any' },
      { path: 'pcb_geometry.clamp_track_width', label: '窗口不足时', type: 'select', options: ['true', 'false'], boolean: true, defaultValue: true },
      { path: 'winding.dielectric_thickness_m', label: '层间介质厚度', unit: 'mm', scale: 1e3, type: 'number', defaultValue: 0.0002, step: 'any' },
      { path: 'winding.copper_temperature_c', label: '铜温度', unit: '°C', type: 'number', defaultValue: 20, step: 'any' },
      { path: 'winding.mean_turn_length_m', label: '平均匝长 MLT', unit: 'mm', scale: 1e3, type: 'number', step: 'any' },
      { path: 'winding.primary_current_rms_a', label: '原边电流 RMS', unit: 'A', type: 'number', step: 'any' },
      { path: 'winding.secondary_current_rms_a', label: '副边电流 RMS', unit: 'A', type: 'number', step: 'any' },
      { path: 'winding.parallel_primary', label: '原边并联支路', unit: '路', type: 'number', readonly: true },
      { path: 'winding.parallel_secondary', label: '副边并联支路', unit: '路', type: 'number', readonly: true }
    ] },
    { group: '过孔（project.vias）', fields: [
      { path: 'vias.primary_count', label: '原边每处换层并联孔数', unit: '个', type: 'number', step: '1', integer: true, min: '1', defaultValue: 1 },
      { path: 'vias.count', label: '副边总孔数', unit: '个', type: 'number', step: '1', integer: true, min: '1' },
      { path: 'vias.finished_diameter_m', label: '成品孔径', unit: 'mm', scale: 1e3, type: 'number', step: 'any' },
      { path: 'vias.plating_m', label: '镀层厚度', unit: 'µm', scale: 1e6, type: 'number', step: 'any' },
      { path: 'vias.length_m', label: '通孔长度（按叠层）', unit: 'mm', scale: 1e3, type: 'number', readonly: true },
      { path: 'vias.pitch_m', label: '过孔间距', unit: 'mm', scale: 1e3, type: 'number', step: 'any' },
      { path: 'vias.bank_orientation', label: '副边孔排布', type: 'select', options: ['single_row', 'double_row'], defaultValue: 'double_row' },
      { path: 'vias.feed_position', label: '端接引入位置', type: 'select', options: ['center', 'end'], defaultValue: 'center' },
      { path: 'vias.feed_width_m', label: '端接引入宽度', unit: 'mm', scale: 1e3, type: 'number', step: 'any', placeholder: '随实际箔宽', optional: true },
      { path: 'vias.arrangement', label: '排列方式', type: 'select', options: ['rectangular', 'staggered', 'arc', 'concentrated', 'distributed'] },
      { path: 'vias.layers', label: '跨层', type: 'text' }
    ] },
    { group: '热与约束（project.thermal / project.constraints）', fields: [
      { path: 'thermal.rth_core_ambient_k_per_w', label: '磁芯→环境热阻', unit: 'K/W', type: 'number', step: 'any' },
      { path: 'thermal.rth_winding_ambient_k_per_w', label: '绕组→环境热阻', unit: 'K/W', type: 'number', step: 'any' },
      { path: 'constraints.max_footprint_m', label: '最大占地', unit: 'm', type: 'number', step: 'any' },
      { path: 'constraints.max_height_m', label: '最大高度', unit: 'm', type: 'number', step: 'any' },
      { path: 'constraints.bmax_t', label: 'Bmax 约束', unit: 'T', type: 'number', step: 'any' },
      { path: 'constraints.j_max_a_mm2', label: '电流密度上限', unit: 'A/mm²', type: 'number', step: 'any' },
      { path: 'constraints.via_peak_j_proxy_limit_a_mm2', label: '孔壁峰值估算上限', unit: 'A/mm²',
        type: 'number', step: 'any', optional: true, placeholder: '留空按所选算法默认值' }
    ] }
  ];

  function fallbackProject() {
    return {
      schema_version: '1.0.0',
      id: 'V1-STUDIO-DEMO-LOCAL-TEMPLATE',
      name: '本地示例模板（未从后端加载）',
      description: '仅作为后端不可用时的表单编辑模板；不是后端返回数据，也不产生任何伪造结果。',
      study_status: 'TEACHING_EXAMPLE',
      hardware: 'NOT_RELEASED',
      topology: 'LLC',
      input_voltage_v: 48.0,
      output_voltage_v: 12.0,
      output_power_w: 100.0,
      frequency_hz: 200000.0,
      efficiency_target: 0.96,
      ambient_c: 40.0,
      max_temp_c: 100.0,
      constraints: { bmax_t: 0.30, j_max_a_mm2: 20.0, max_footprint_m: 0.03, max_height_m: 0.012 },
      core: {
        core_id: 'EXAMPLE-E-CORE-01', shape: 'E', material: '3C95', temp_c: 100.0,
        ae_m2: 0.00013, le_m: 0.074, ve_m3: 9.6e-6, aw_m2: 0.00010, bmax_t: 0.30, gap_m: 0.0002, mu_r: 2300.0,
        data_status: 'TEACHING_EXAMPLE_ASSUMPTION', source: 'parametric teaching example; not a vendor datasheet'
      },
      winding: {
        sequence: 'SPPS', layer_sequence: 'SPPS', layer_count: 4, layers: 4,
        primary_turns: 4, secondary_turns: 1, primary_turns_total: 4, secondary_turns_total: 1,
        parallel_primary: 1, parallel_secondary: 2, mean_turn_length_m: 0.055,
        primary_current_rms_a: 2.170, secondary_current_rms_a: 8.333,
        windings: { P: { connection: 'series', turns_per_layer: 2, expected_turns: 4 }, S: { connection: 'parallel', turns_per_layer: 1, expected_turns: 1 } },
        foil_thickness_m: 7.0e-5, foil_width_m: 0.006, sigma_s_m: 58000000.0,
        layer_currents_a: { P1: 2.170, P2: 2.170, S1: 4.1665, S2: 4.1665 },
        current_direction: { P1: 1, P2: 1, S1: -1, S2: -1 },
        dot_polarity: { P1: 1, P2: 1, S1: 1, S2: 1 },
        center_tap: false, rectifier: 'full_bridge'
      },
      vias: {
        primary_count: 1, count: 6, type: 'plated_through_hole', finished_diameter_m: 0.0003, plating_m: 2.5e-5,
        length_m: 0.00088, sigma_s_m: 58000000.0, pitch_m: 0.0010, arrangement: 'rectangular', layers: '1-4',
        allow_direct_copper: true, location_preference: 'near_core_leg'
      },
      terminations: { primary: 'interior_series', secondary: 'dual_side_distributed', sr_pads: true, output_cap: false },
      thermal: { rth_core_ambient_k_per_w: null, rth_winding_ambient_k_per_w: null, cooling: 'natural', explicit_thermal_inputs: false },
      optimization: { population: 24, generations: 12, seed: 20261230 }
    };
  }

  function extractProject(data) {
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
    if (data.project && typeof data.project === 'object' && !Array.isArray(data.project)) return data.project;
    if ('input_voltage_v' in data || 'output_voltage_v' in data || 'core' in data || 'winding' in data || 'id' in data || 'name' in data) return data;
    return null;
  }

  function currentProject() {
    return state.project || fallbackProject();
  }

  function stackThickness(winding) {
    var count = winding.layer_count || winding.layers;
    var dielectric = winding.dielectric_thickness_m ?? 0.0002;
    if (!Number.isInteger(count) || count <= 0 || !(winding.foil_thickness_m > 0) || !(dielectric > 0)) return null;
    return count * winding.foil_thickness_m + (count - 1) * dielectric;
  }

  var OPTION_LABELS = { series: '串联', parallel: '并联', center: '中心', end: '端部',
    single_row: '单排', double_row: '双排', true: '自动适配箔宽', false: '固定箔宽，超限淘汰' };

  function fieldValue(project, field) {
    var value = getPath(project, field.path) ?? field.defaultValue;
    if (field.path === 'pcb_geometry.clamp_track_width') {
      value = project.pcb_geometry?.clamp_track_width ?? project.geometry?.clamp_track_width ?? true;
    }
    if (field.path === 'winding.dielectric_thickness_m') {
      value = project.pcb_geometry?.dielectric_thickness_m ?? project.geometry?.dielectric_thickness_m ?? value;
    }
    if (field.path === 'vias.length_m' && project.vias?.type === 'plated_through_hole' && !project.design_schema) {
      value = stackThickness(project.winding || {});
    }
    if (value === undefined || value === null) return '';
    return typeof value === 'number' && field.scale ? trimNumber(value * field.scale) : String(value);
  }

  // Keep the editable fields in sync. The server resolves actual geometries and rejects invalid splits.
  function syncAliases(project, path) {
    var w = project.winding;
    if (path === 'frequency_hz') project.switching_frequency_hz = project.frequency_hz;
    if (path === 'core.temp_c') project.core.temperature_c = project.core.temp_c;
    if (path === 'core.aw_m2' && 'window_area_m2' in project.core) project.core.window_area_m2 = project.core.aw_m2;
    if (path.startsWith('thermal.rth_')) {
      var t = project.thermal;
      t.explicit_thermal_inputs = t.rth_core_ambient_k_per_w > 0 && t.rth_winding_ambient_k_per_w > 0;
    }
    if (!w || !path.startsWith('winding.')) return;
    var aliases = {
      'winding.foil_width_m': ['track_width_m', 'copper_width_m'],
      'winding.foil_thickness_m': ['copper_thickness_m'],
      'winding.dielectric_thickness_m': ['dielectric_thickness_m', 'layer_spacing_m', 'interlayer_dielectric_m']
    };
    if (aliases[path]) {
      [project.geometry, project.pcb_geometry, w].forEach(function (source) {
        if (!source) return;
        aliases[path].forEach(function (key) {
          if (Number.isFinite(source[key])) source[key] = getPath(project, path);
        });
      });
    }
    if (path === 'winding.sequence') {
      var oldCount = w.layer_count;
      w.sequence = w.sequence.trim().toUpperCase();
      w.layer_sequence = w.sequence;
      w.layer_count = w.layers = w.sequence.length;
      if (project.vias?.layers === '1-' + oldCount) project.vias.layers = '1-' + w.layer_count;
    }
    if (project.vias?.type === 'plated_through_hole' &&
        ['winding.sequence', 'winding.foil_thickness_m', 'winding.dielectric_thickness_m'].includes(path)) {
      project.vias.length_m = stackThickness(w);
    }
    if (!/sequence|turns|series_parallel|current_rms_a/.test(path)) return;
    var sequence = w.sequence || w.layer_sequence || '';
    if (!/^[PS]+$/.test(sequence) || !sequence.includes('P') || !sequence.includes('S')) return;
    var currents = {}, directions = {}, dots = {};
    w.windings = w.windings || {};
    ['P', 'S'].forEach(function (side) {
      var sideKey = side === 'P' ? 'primary' : 'secondary';
      var config = w.windings[side] || {};
      var count = sequence.split(side).length - 1;
      var connection = w[sideKey + '_series_parallel'] || config.connection || (side === 'P' ? 'series' : 'parallel');
      var branches = connection === 'parallel' ? count : 1;
      var seriesCount = count / branches;
      var totalKey = sideKey + '_turns';
      if (path === 'winding.windings.' + side + '.turns_per_layer') {
        w[totalKey] = config.turns_per_layer === null ? null : config.turns_per_layer * seriesCount;
      }
      var turns = w[totalKey] === undefined ? w[totalKey + '_total'] : w[totalKey];
      w[sideKey + '_series_parallel'] = config.connection = connection;
      w['parallel_' + sideKey] = branches;
      w[totalKey] = w[totalKey + '_total'] = config.expected_turns = turns;
      config.turns_per_layer = turns == null ? null : turns / seriesCount;
      w.windings[side] = config;
      var current = w[sideKey + '_current_rms_a'];
      for (var i = 1; i <= count; i++) {
        var name = side + i;
        if (Number.isFinite(current)) currents[name] = current / branches;
        directions[name] = w.current_direction?.[name] ?? (side === 'P' ? 1 : -1);
        dots[name] = w.dot_polarity?.[name] ?? 1;
      }
    });
    w.layer_currents_a = currents;
    w.current_direction = directions;
    w.dot_polarity = dots;
  }

  function invalidateProjectResults() {
    state.projectRevision++;
    state.geometryData = null;
    revokePreviewUrls();
    clear($('#geometry-previews'));
    ['project', 'winding', 'geometry', 'vias', 'terminations', 'theory', 'losses', 'thermal',
      'femm', 'maxwell', 'plecs', 'report', 'kicad'].forEach(function (name) { clear($('#result-' + name)); });
  }

  // Requests outlive a tab or selection. Ignore a late response if the displayed design changed.
  async function requestForProject(path, options) {
    var revision = state.projectRevision;
    var body = Object.assign({ project: currentProject() }, options.body);
    try {
      var data = await api(path, Object.assign({}, options, { body: body }));
      return revision === state.projectRevision ? data : null;
    } catch (err) {
      if (revision === state.projectRevision) throw err;
      return null;
    }
  }

  function renderProjectForm() {
    var host = $('#project-form-fields');
    if (!host) return;
    clear(host);
    var proj = currentProject();
    PROJECT_FIELDS.forEach(function (group) {
      var fs = h('fieldset', { class: 'fieldset' }, h('legend', { text: group.group }));
      var grid = h('div', { class: 'field-grid' });
      group.fields.forEach(function (f) {
        var id = 'pf-' + f.path.replace(/\./g, '-');
        var val = fieldValue(proj, f);
        var input;
        if (f.type === 'select') {
          input = h('select', { id: id });
          var opts = f.options.slice();
          if (val && opts.indexOf(val) < 0) opts.push(val);
          opts.forEach(function (o) {
            var opt = h('option', { value: o, text: OPTION_LABELS[o] || o });
            if (o === val) opt.selected = true;
            input.appendChild(opt);
          });
          input.value = val;
          input.addEventListener('change', function () { applyField(f, input.value); });
        } else {
          input = h('input', { id: id, type: f.type, readonly: f.readonly, autocomplete: 'off', placeholder: f.placeholder || '', step: f.step || null, min: f.min || null });
          if (f.type === 'number') input.setAttribute('inputmode', 'decimal');
          input.value = val;
          input.addEventListener('change', function () { applyField(f, input.value); });
        }
        var label = h('label', { for: id }, h('span', { text: f.label }), f.unit ? h('span', { class: 'unit', text: f.unit }) : null);
        grid.appendChild(h('div', { class: 'form-field' }, label, input));
      });
      fs.appendChild(grid);
      host.appendChild(fs);
    });
  }

  function applyField(f, rawValue) {
    if (f.readonly || !state.project) return;
    var value;
    if (f.type === 'number') {
      var s = String(rawValue === null || rawValue === undefined ? '' : rawValue).trim();
      if (s === '') value = f.defaultValue ?? null;
      else {
        var n = Number(s);
        if (!Number.isFinite(n) || (f.integer && !Number.isInteger(n)) || (f.min && n < Number(f.min))) {
          showBanner(f.label + ' 超出输入范围，已恢复先前数值。', 'bad');
          document.getElementById('pf-' + f.path.split('.').join('-')).value = fieldValue(state.project, f);
          return;
        }
        value = f.scale ? n / f.scale : n;
      }
    } else {
      value = f.boolean ? rawValue === 'true' : rawValue;
    }
    if (value === null && f.optional) {
      var parts = f.path.split('.');
      var key = parts.pop();
      var parent = getPath(state.project, parts.join('.'));
      if (parent) delete parent[key];
    }
    else setPath(state.project, f.path, value);
    syncAliases(state.project, f.path);
    PROJECT_FIELDS.forEach(function (group) {
      group.fields.forEach(function (field) {
        var input = document.getElementById('pf-' + field.path.split('.').join('-'));
        if (input) input.value = fieldValue(state.project, field);
      });
    });
    invalidateProjectResults();
    state.applied = null;
    state.projectSource = 'form';
    updateProjectSourceState('当前表单');
    hideBanner();
    markProjectDirty();
  }

  function markProjectDirty() {
    state.projectDirty = true;
    renderDesignStrip();
    var el = $('#project-save-state');
    if (el) el.textContent = '表单已修改（尚未保存到后端；直接运行设计将使用当前表单值）';
  }

  function updateProjectSourceState(text) {
    var el = $('#project-source-state');
    if (el) el.textContent = text;
  }

  function scaled(value, scale) {
    return Number.isFinite(value) ? formatValue(value * scale) : '—';
  }

  function renderDesignStrip() {
    var strip = clear($('#active-design'));
    var project = currentProject();
    var w = project.winding || {};
    var source = state.applied;
    strip.classList.toggle('hidden', !state.project);
    if (!state.project) return;
    strip.appendChild(h('strong', { text: source ? source.label : project.id || project.name }));
    var info = [w.sequence || w.layer_sequence, formatValue(w.primary_turns) + ':' + formatValue(w.secondary_turns) + ' 匝',
      scaled(project.frequency_hz, 0.001) + ' kHz', '原边 ' + (project.vias?.primary_count ?? 1) + ' 孔/处',
      '副边 ' + formatValue(project.vias?.count) + ' 孔'];
    if (source?.geometry_hash) info.push('几何 ' + source.geometry_hash.slice(0, 12));
    if (source?.layout_hash) info.push('布线 ' + source.layout_hash.slice(0, 12));
    strip.appendChild(h('span', { class: 'design-context', title: source?.geometry_hash, text: info.join(' · ') }));
    if (state.projectDirty) strip.appendChild(makeBadge('未保存', 'warn'));
    if (state.draft) strip.appendChild(h('button', { type: 'button', class: 'btn small', text: '恢复载入前表单', onclick: restoreDraft }));
  }

  function replaceProject(project, source, applied) {
    invalidateProjectResults();
    state.project = deepClone(project);
    state.projectSource = source;
    state.projectDirty = !!applied;
    state.applied = applied || null;
    if (!applied) state.draft = null;
    renderProjectForm();
    renderDesignStrip();
    updateProjectSourceState(applied ? applied.label : '项目来源 · ' + source);
    $('#project-save-state').textContent = applied ? '已载入表单，保存后写入独立版本。' : '';
    hideBanner();
  }

  function rememberDraft() {
    if (state.draft) return;
    state.draft = { project: deepClone(currentProject()), dirty: state.projectDirty, source: state.projectSource, applied: state.applied };
  }

  function restoreDraft() {
    var draft = state.draft;
    if (!draft) return;
    state.draft = null;
    replaceProject(draft.project, draft.source, draft.applied);
    state.projectDirty = draft.dirty;
    $('#project-save-state').textContent = draft.dirty ? '已恢复载入前的未保存表单。' : '';
    renderDesignStrip();
    switchPanel('project');
  }

  function renderVersionChanges() {
    var host = clear($('#version-changes'));
    var version = state.versions[$('#version-select').selectedIndex];
    $('#btn-load-version').disabled = !version?.project;
    if (!version) {
      host.textContent = '保存项目后可在此查看版本差异。';
      return;
    }
    var changes = Array.isArray(version.changes) ? version.changes : [];
    host.appendChild(renderTable(changes, { maxRows: changes.length, emptyText: '该版本没有可比较的变更。', columns: [
      { key: 'path', label: '参数或结果（SI 原始字段）' },
      { key: 'before', label: '上一版本' }, { key: 'after', label: '所选版本' },
      { label: '差值', get: function (r) { return Number.isFinite(r.before) && Number.isFinite(r.after) ? r.after - r.before : null; } }
    ] }));
    host.appendChild(jsonDetails(version, '版本项目与原始差异'));
  }

  async function loadVersions(showLatest) {
    var request = ++state.versionsRequest;
    var select = $('#version-select');
    $('#btn-load-version').disabled = true;
    try {
      var data = await api('/api/versions');
      if (request !== state.versionsRequest) return;
      if (data.ok === false || !Array.isArray(data.versions)) throw new Error(data.error || '版本记录格式异常');
      state.versions = data.versions;
      clear(select);
      state.versions.forEach(function (v) {
        select.appendChild(h('option', { value: v.id, text: [v.created_utc, v.id, v.project?.id].filter(Boolean).join(' · ') }));
      });
      select.selectedIndex = state.versions.length ? 0 : -1;
      $('#version-count').textContent = '（' + state.versions.length + '）';
      renderVersionChanges();
    } catch (err) {
      if (request !== state.versionsRequest) return;
      state.versions = [];
      clear(select);
      $('#version-count').textContent = '（读取失败）';
      showError($('#version-changes'), err);
    }
    if (showLatest) $('#version-history').open = true;
  }

  function loadVersion() {
    var version = state.versions[$('#version-select').selectedIndex];
    if (!version?.project) return;
    rememberDraft();
    replaceProject(version.project, 'version', { label: '版本 ' + version.id, geometry_hash: version.geometry_hash });
    return runDesignAll();
  }

  async function loadProjectFromServer(useBootstrapFallback) {
    var revision = state.projectRevision;
    updateProjectSourceState('正在读取项目…');
    try {
      var data = await api('/api/project', { timeout: 25000 });
      if (revision !== state.projectRevision) return false;
      var proj = extractProject(data);
      if (!proj) throw new ApiError('后端 /api/project 返回格式无法识别', { code: 'BAD_FORMAT' });
      replaceProject(proj, 'backend');
      updateProjectSourceState('项目来源：GET /api/project（' + (proj.id || proj.name || '未命名') + '）');
      $('#project-save-state').textContent = '';
      hideBanner();
      return true;
    } catch (err) {
      if (useBootstrapFallback !== false) {
        try {
          var boot = await api('/api/bootstrap', { timeout: 120000 });
          var proj2 = extractProject(boot && boot.project ? boot.project : boot);
          if (proj2) {
            if (revision !== state.projectRevision) return false;
            replaceProject(proj2, 'bootstrap');
            state.bootstrap = boot;
            updateProjectSourceState('项目来源：GET /api/bootstrap（' + (proj2.id || proj2.name || '未命名') + '）');
            hideBanner();
            return true;
          }
        } catch (err2) { /* fall through to local template */ }
      }
      if (state.project) {
        showBanner('读取项目失败，已保留当前表单。' + err.message, 'bad');
        return false;
      }
      replaceProject(fallbackProject(), 'local-template');
      updateProjectSourceState('项目来源：本地示例模板（未从后端加载）');
      showBanner('无法从后端加载项目（' + (err && err.message ? err.message : err) + '）。已载入本地示例模板仅供编辑；所有计算结果必须由后端返回，界面不会伪造数据。请确认后端已启动后点击“重新加载”。', 'warn');
      return false;
    }
  }

  async function saveProject() {
    var area = $('#result-project');
    var revision = state.projectRevision;
    beginLoading(area, '正在保存项目（POST /api/project）…');
    try {
      var data = await api('/api/project', { method: 'POST', body: currentProject(), timeout: 30000 });
      if (data.ok) loadVersions(true);
      if (revision !== state.projectRevision) {
        showBanner('保存请求已返回，当前表单在请求期间已变更。请在版本记录中核对。');
        return;
      }
      clear(area);
      var card = h('div', { class: 'result-card' + (data && data.ok === false ? ' warn-box' : '') });
      card.appendChild(resultHeader(data));
      if (data && data.ok) {
        if (data.project && typeof data.project === 'object') {
          state.project = data.project;
          renderProjectForm();
        }
        state.projectDirty = false;
        state.projectSource = 'backend';
        state.draft = null;
        renderDesignStrip();
        updateProjectSourceState('当前方案已保存');
        $('#project-save-state').textContent = '';
        card.appendChild(h('div', { class: 'table-note', text: '项目已保存到后端：' + (data.saved_to || '（后端未返回保存路径）') }));
      } else {
        card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '保存失败（后端校验未通过）' }), h('div', { class: 'error-detail', text: JSON.stringify((data && (data.errors || data.validation || data.error)) || '未知错误') })));
      }
      if (data && data.validation && typeof data.validation === 'object') card.appendChild(checksNode(Array.isArray(data.validation.errors) && data.validation.errors.length ? data.validation.errors.map(function (e) { return { id: 'validation', status: 'FAIL', detail: e }; }) : [{ id: 'validation', status: data.validation.ok ? 'PASS' : 'FAIL', detail: data.validation.ok ? '后端项目校验通过' : '后端项目校验未通过' }]));
      card.appendChild(jsonDetails(data));
      area.appendChild(card);
      if (data && data.ok) loadBootstrapSummarySilent();
    } catch (err) {
      showError(area, err);
    }
  }

  async function runDesignAll() {
    var area = $('#result-project');
    var revision = state.projectRevision;
    beginLoading(area, '正在运行全部确定性设计（POST /api/design/all）…');
    try {
      var data = await requestForProject('/api/design/all', { method: 'POST', timeout: 120000 });
      if (!data) return;
      var geometry = data.geometry;
      var copper = data.losses?.summary;
      if (state.applied?.geometry_hash && geometry?.geometry_hash !== state.applied.geometry_hash) {
        var reason = geometry?.geometry_hash ? '重算几何与候选哈希不一致' : '重算未返回几何哈希';
        showBanner(reason + '，请检查 PCB 几何和原始响应。', 'bad');
      } else if (copper?.geometry_hash && copper.geometry_hash !== geometry?.geometry_hash) {
        showBanner('损耗与 PCB 几何哈希不一致，请核对输入与重算结果。', 'bad');
      } else if (state.applied?.layout_hash && copper?.layout_hash !== state.applied.layout_hash) {
        showBanner('损耗未匹配已选布线哈希，请核对重算结果。', 'bad');
      } else if (state.applied) {
        var statuses = Object.values(data.stages || {});
        var failed = statuses.some(function (s) { return statusKind(s) === 'bad'; });
        var message = [state.applied.label, '几何 ' + formatValue(geometry?.status), '损耗 ' + formatValue(data.losses?.status)];
        if (state.applied.geometry_hash) message.push('几何哈希一致');
        showBanner(message.join(' · '), failed || data.ok === false ? 'bad' : 'neutral');
      }
      var renderers = { winding: renderWinding, vias: renderVias, terminations: renderTerminations,
        theory: renderTheory, losses: renderLosses, thermal: renderThermal };
      Object.keys(renderers).forEach(function (name) {
        if (data[name]) renderers[name](data[name]);
      });
      if (geometry) {
        await displayGeometry(geometry);
        if (revision !== state.projectRevision) return;
      }
      clear(area);
      var card = h('div', { class: 'result-card' });
      card.appendChild(resultHeader(data));
      if (data && data.stages && typeof data.stages === 'object') {
        var rows = Object.keys(data.stages).map(function (k) { return { stage: k, status: data.stages[k] }; });
        card.appendChild(h('h4', { text: '阶段状态' }));
        card.appendChild(renderTable(rows, { columns: [{ key: 'stage', label: '阶段' }, { key: 'status', label: '状态', badge: true }], maxRows: 20 }));
      }
      var wn = warningsNode(data && data.warnings);
      if (wn) card.appendChild(wn);
      var tree = treeNode('design_all', data, 0, { maxDepth: 2, maxRows: 8, cardLimit: 10 });
      if (tree) card.appendChild(tree);
      card.appendChild(jsonDetails(data));
      area.appendChild(card);
    } catch (err) {
      if (revision !== state.projectRevision) return;
      if (state.applied) showBanner('方案已载入，重算失败。' + err.message, 'bad');
      showError(area, err);
    }
  }

  async function loadEnvironment() {
    var area = $('#project-env');
    beginLoading(area, '正在检查环境（GET /api/environment）…');
    var data = await api('/api/environment', { timeout: 60000 });
    renderGeneric(area, data, { maxDepth: 2, maxRows: 12, cardLimit: 12 });
  }

  async function loadBootstrapSummary() {
    var area = $('#project-env');
    beginLoading(area, '正在读取服务概况（GET /api/bootstrap）…');
    try {
      var data = await api('/api/bootstrap', { timeout: 120000 });
      state.bootstrap = data;
      renderBootstrap(data, false);
      if (!state.projectDirty && state.projectSource === 'local-template' && data && data.project) {
        var proj = extractProject(data.project);
        if (proj) {
          replaceProject(proj, 'bootstrap');
          updateProjectSourceState('项目来源：GET /api/bootstrap（' + (proj.id || '未命名') + '）');
          hideBanner();
        }
      }
    } catch (err) {
      showError(area, err);
    }
  }

  async function loadBootstrapSummarySilent() {
    try {
      var data = await api('/api/bootstrap', { timeout: 120000 });
      state.bootstrap = data;
      var area = $('#project-env');
      if (area && state.activePanel === 'project') renderBootstrap(data, true);
    } catch (err) { /* non-blocking */ }
  }

  function renderBootstrap(data, compact) {
    var area = $('#project-env');
    if (!area) return;
    clear(area);
    var card = h('div', { class: 'result-card info-box' });
    card.appendChild(h('h4', { text: '服务概况（/api/bootstrap）' }));
    card.appendChild(resultHeader(data, []));
    var env = data && data.environment ? data.environment : null;
    if (env && typeof env === 'object') {
      card.appendChild(h('div', { class: 'kv-inline' }, h('strong', { text: '环境检查：' }), makeBadge(env.status || (env.ok ? 'OK' : 'UNKNOWN'))));
      var envCards = cardsNode(env, { exclude: ['ok', 'status', 'hardware', 'checks', 'warnings', 'diagnostics'], limit: compact ? 6 : 10 });
      if (envCards) card.appendChild(envCards);
    }
    var jc = data && data.job_counts ? data.job_counts : null;
    if (jc && typeof jc === 'object') card.appendChild(h('div', { class: 'kv-inline' }, h('strong', { text: '任务计数：' }), h('span', { text: formatValue(jc) })));
    var subs = ['cores', 'datasets', 'literature', 'benchmarks'];
    var statusRow = h('div', { class: 'status-row' });
    subs.forEach(function (k) {
      if (data && data[k] && typeof data[k] === 'object') {
        statusRow.appendChild(h('span', { class: 'muted', text: k + '：' }));
        statusRow.appendChild(makeBadge(data[k].status || (data[k].ok ? 'OK' : 'UNKNOWN')));
      }
    });
    if (statusRow.childNodes.length) card.appendChild(statusRow);
    if (!compact) {
      var tree = treeNode('bootstrap', data, 0, { maxDepth: 2, maxRows: 8, cardLimit: 12 });
      if (tree) card.appendChild(tree);
      card.appendChild(jsonDetails(data, '服务概况原始 JSON（完整响应）'));
    }
    area.appendChild(card);
  }

  async function refreshHealth() {
    var b = $('#backend-status');
    try {
      var hdata = await api('/api/health', { timeout: 8000 });
      state.health = hdata;
      if (b) {
        b.classList.remove('bad');
        b.classList.add('ok');
        b.textContent = '后端在线' + (hdata && hdata.version ? ' · v' + hdata.version : '') + (hdata && hdata.hardware ? ' · ' + hdata.hardware : '');
      }
    } catch (err) {
      if (b) {
        b.classList.remove('ok');
        b.classList.add('bad');
        b.textContent = '后端不可用（' + clip(err && err.message ? err.message : '连接失败', 70) + '）';
      }
    }
  }

  // ------------------------------------------------------------------
  // Winding panel
  // ------------------------------------------------------------------
  async function runWinding() {
    var area = $('#result-winding');
    beginLoading(area, '正在运行绕组设计（POST /api/design/winding）…');
    var data = await requestForProject('/api/design/winding', { method: 'POST', timeout: 45000 });
    if (data) renderWinding(data);
  }

  function renderWinding(data) {
    var area = $('#result-winding');
    clear(area);
    var card = h('div', { class: 'result-card' });
    card.appendChild(resultHeader(data, [['来源 POST /api/design/winding', 'neutral']]));
    if (data && data.status === 'NOT_IMPLEMENTED') card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || '') })));
    if (data && data.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '错误' }), h('div', { class: 'error-detail', text: String(data.error) })));
    var summary = cardsNode(data && (data.summary || data.coil), { exclude: ['status', 'ok', 'hardware', 'per_layer', 'missing'], limit: 14 });
    if (summary) card.appendChild(summary);
    var layers = extractArray(data, ['layers']);
    if (layers) {
      card.appendChild(h('h4', { text: '层表（' + layers.length + ' 层，SI 原始字段）' }));
      card.appendChild(renderTable(layers, { maxRows: 24, columns: [
        { key: 'order', label: '序' }, { key: 'name', label: '层' }, { key: 'side', label: '侧' }, { key: 'winding_id', label: '绕组' },
        { key: 'turns', label: '匝数' }, { key: 'start_net', label: '起点网络' }, { key: 'end_net', label: '终点网络' },
        { key: 'current_direction', label: '电流方向' }, { key: 'current_share', label: '电流占比' }, { key: 'voltage_share', label: '电压占比' },
        { key: 'copper_thickness_m', label: '铜厚(m)' }, { key: 'copper_width_m', label: '铜宽(m)' }, { key: 'current_rms_a', label: '电流RMS(A)' }
      ] }));
    }
    var conns = extractArray(data, ['connections']);
    if (conns && conns.length) {
      card.appendChild(h('h4', { text: '层间连接（' + conns.length + '）' }));
      card.appendChild(renderTable(conns, { maxRows: 20, columns: [
        { key: 'id', label: 'ID' }, { key: 'kind', label: '类型' }, { key: 'type', label: '连接方式' },
        { key: 'net_from', label: '从' }, { key: 'net_to', label: '到' }, { key: 'layers', label: '层' }
      ] }));
    }
    var dowell = data && data.dowell && typeof data.dowell === 'object' ? data.dowell : null;
    if (dowell) {
      var dcards = cardsNode(dowell, { exclude: ['inputs', 'notes', 'assumptions', 'classical', 'layer_resolved'], limit: 8 });
      if (dcards) { card.appendChild(h('h4', { text: 'Dowell 1-D 摘要' })); card.appendChild(dcards); }
    }
    var chk = checksNode(data && data.checks);
    if (chk) card.appendChild(chk);
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    var ln = listNode('假设', data && data.assumptions, 'limitations');
    if (ln) card.appendChild(ln);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  // ------------------------------------------------------------------
  // Geometry panel
  // ------------------------------------------------------------------
  function revokePreviewUrls() {
    state.previewUrls.forEach(function (u) { try { URL.revokeObjectURL(u); } catch (e) { /* ignore */ } });
    state.previewUrls = [];
  }

  function makePreviewImgFromBlob(blob) {
    var url = URL.createObjectURL(blob);
    state.previewUrls.push(url);
    return h('img', { src: url, alt: '几何预览图' });
  }

  function makePreviewImgFromSvgText(svgText) {
    return makePreviewImgFromBlob(new Blob([svgText], { type: 'image/svg+xml' }));
  }

  function previewPlaceholder(text) {
    return h('div', { class: 'preview-placeholder muted', text: text });
  }

  function renderInlinePreviews(previews) {
    var host = $('#geometry-previews');
    if (!host) return;
    revokePreviewUrls();
    clear(host);
    var inline = previews?.inline || previews;
    var added = 0;
    if (inline) {
      if (inline.winding_png) {
        var routed = h('div', { class: 'preview-card' }, h('h4', { text: '实际布线与端口 · 各层同尺度' }));
        routed.appendChild(h('img', { src: 'data:image/png;base64,' + inline.winding_png, alt: '各层走线、孔组与端口' }));
        host.appendChild(routed);
        added++;
      } else if (typeof inline.layers_top_svg === 'string' && inline.layers_top_svg.indexOf('<svg') >= 0) {
        var c1 = h('div', { class: 'preview-card' }, h('h4', {}, h('span', { text: '几何俯视图（内联 SVG）' }), h('span', { class: 'muted', text: 'layers_top_svg' })));
        c1.appendChild(makePreviewImgFromSvgText(inline.layers_top_svg));
        host.appendChild(c1);
        added++;
      }
      if (typeof inline.cross_section_svg === 'string' && inline.cross_section_svg.indexOf('<svg') >= 0) {
        var c2 = h('div', { class: 'preview-card' }, h('h4', {}, h('span', { text: '层叠剖面图（内联 SVG）' }), h('span', { class: 'muted', text: 'cross_section_svg' })));
        c2.appendChild(makePreviewImgFromSvgText(inline.cross_section_svg));
        host.appendChild(c2);
        added++;
      }
    }
    if (!added) host.appendChild(previewPlaceholder('本次响应未包含内联 SVG 预览；可点击“刷新服务端预览”读取 /api/geometry/preview.svg 与 preview.png。'));
  }

  async function loadServerGeometryPreviews(showLoading) {
    var host = $('#geometry-previews');
    if (!host) return;
    if (!state.geometryData?.ok) return runGeometry();
    var generation = state.geometryData;
    if (showLoading) {
      revokePreviewUrls();
      clear(host);
      host.appendChild(h('div', { class: 'preview-placeholder muted' }, h('span', { class: 'spinner', attrs: { 'aria-hidden': 'true' } }), h('span', { text: ' 正在读取服务端预览…' })));
    }
    // Work on a detached fragment, only replace if something usable was returned
    var frag = [];
    var svgRes = await rawFetch('/api/geometry/preview.svg', { as: 'text', timeout: 15000 });
    if (generation !== state.geometryData) return;
    var pngRes = await rawFetch('/api/geometry/preview.png', { as: 'blob', timeout: 15000 });
    if (generation !== state.geometryData) return;
    if (svgRes.ok && svgRes.text && svgRes.text.indexOf('<svg') >= 0) {
      var c1 = h('div', { class: 'preview-card' }, h('h4', {}, h('span', { text: '服务端几何预览（SVG）' }), h('span', { class: 'muted', text: 'GET /api/geometry/preview.svg' })));
      c1.appendChild(makePreviewImgFromSvgText(svgRes.text));
      frag.push(c1);
    }
    if (pngRes.ok && pngRes.contentType && pngRes.contentType.indexOf('image/') === 0 && pngRes.blob && pngRes.blob.size > 0) {
      var c2 = h('div', { class: 'preview-card' }, h('h4', {}, h('span', { text: '服务端几何预览（PNG）' }), h('span', { class: 'muted', text: 'GET /api/geometry/preview.png' })));
      c2.appendChild(makePreviewImgFromBlob(pngRes.blob));
      frag.push(c2);
    }
    if (frag.length) {
      clear(host);
      frag.forEach(function (n) { host.appendChild(n); });
      if (!pngRes.ok) host.appendChild(h('div', { class: 'preview-card' }, h('h4', { text: 'PNG 预览' }), h('div', { class: 'table-note', text: '服务端未返回 PNG（状态 ' + (pngRes.status || pngRes.error || '不可用') + '），已显示 SVG 回退预览。' })));
    } else if (showLoading || !state.geometryData || !state.geometryData.previews) {
      if (showLoading) {
        clear(host);
        host.appendChild(previewPlaceholder('服务端暂无可用的 /api/geometry/preview.svg 或 preview.png（可能尚未生成几何，或后端未实现预览端点）。请先点击“生成几何并导出”。'));
      }
    }
  }

  async function appendServerPngPreview() {
    var generation = state.geometryData;
    var host = $('#geometry-previews');
    if (!host) return;
    if (host.querySelector('img[data-kind="server-png"]')) return;
    var res = await rawFetch('/api/geometry/preview.png', { as: 'blob', timeout: 15000 });
    if (generation !== state.geometryData) return;
    if (res.ok && res.contentType && res.contentType.indexOf('image/') === 0 && res.blob && res.blob.size > 0) {
      var card = h('div', { class: 'preview-card' }, h('h4', {}, h('span', { text: '服务端 PNG 预览' }), h('span', { class: 'muted', text: 'GET /api/geometry/preview.png' })));
      var img = makePreviewImgFromBlob(res.blob);
      img.dataset.kind = 'server-png';
      card.appendChild(img);
      host.appendChild(card);
    }
  }

  async function runGeometry() {
    var area = $('#result-geometry');
    beginLoading(area, '正在生成几何（POST /api/design/geometry）…');
    var data = await requestForProject('/api/design/geometry', { method: 'POST', timeout: 90000 });
    if (data) await displayGeometry(data);
  }

  async function displayGeometry(data) {
    state.geometryData = data;
    renderGeometryResult(data);
    if (data.ok && data.previews) {
      renderInlinePreviews(data.previews);
      if (!$('#geometry-previews img')) await loadServerGeometryPreviews(true);
      else if (!state.applied && !state.projectDirty) await appendServerPngPreview();
    } else {
      revokePreviewUrls();
      var host = $('#geometry-previews');
      clear(host);
      host.appendChild(previewPlaceholder('未生成几何预览：' + (data && data.geometry ? '响应未包含预览数据' : 'geometry 为空（见下方检查项/错误）')));
    }
  }

  function renderGeometryResult(data) {
    var area = $('#result-geometry');
    clear(area);
    var card = h('div', { class: 'result-card' });
    var counts = data && data.check_counts && typeof data.check_counts === 'object' ? data.check_counts : null;
    var extra = [];
    if (counts) extra.push(['PASS ' + (counts.pass !== undefined ? counts.pass : '?') + ' / WARN ' + (counts.warn !== undefined ? counts.warn : '?') + ' / FAIL ' + (counts.fail !== undefined ? counts.fail : '?'), statusKind((counts.fail || 0) > 0 ? 'FAIL' : ((counts.warn || 0) > 0 ? 'WARN' : 'PASS'))]);
    card.appendChild(resultHeader(data, extra));
    if (data && data.status === 'NOT_IMPLEMENTED') card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || '') })));
    if (data && data.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '错误' }), h('div', { class: 'error-detail', text: String(data.error) })));
    var geom = data && data.geometry && typeof data.geometry === 'object' ? data.geometry : null;
    if (!geom) {
      card.appendChild(h('div', { class: 'result-card warn-box' }, h('div', { class: 'error-title', text: '未返回几何对象（geometry=null）' }), h('div', { class: 'error-detail', text: '请检查参数/检查项错误后修正并重试；界面不会用占位图冒充几何。' })));
    } else {
      var gcards = h('div', { class: 'card-grid' });
      function gcard(label, val) { gcards.appendChild(h('div', { class: 'stat-card' }, h('div', { class: 'stat-label', text: label }), h('div', { class: 'stat-value', text: formatValue(val) }))); }
      gcard('project_id', geom.project_id);
      gcard('shape', geom.shape);
      gcard('layer_count', geom.layer_stack ? geom.layer_stack.layer_count : null);
      gcard('sequence', geom.layer_stack ? geom.layer_stack.sequence : null);
      gcard('board width_mm', geom.board ? geom.board.width_mm : (geom.overall_bbox_mm ? geom.overall_bbox_mm.width_mm : null));
      gcard('board depth_mm', geom.board ? geom.board.depth_mm : (geom.overall_bbox_mm ? geom.overall_bbox_mm.depth_mm : null));
      gcard('stack thickness_mm', geom.stackup && geom.stackup.total_thickness_mm !== undefined ? geom.stackup.total_thickness_mm : (geom.overall_bbox_mm ? geom.overall_bbox_mm.height_mm : null));
      gcard('geometry hash', data.geometry_hash || geom.hash);
      gcard('via count', Array.isArray(geom.vias) ? geom.vias.length : null);
      card.appendChild(gcards);
      var layers = extractArray(geom, ['layers']);
      if (layers) {
        var requested = currentProject().winding?.foil_width_m;
        if (Number.isFinite(requested) && layers.some(function (r) { return Math.abs(r.track_width_m - requested) > 1e-12; })) {
          var widths = layers.map(function (r) { return r.winding_layer + ' ' + scaled(r.track_width_m, 1000); });
          card.appendChild(h('div', { class: 'governance-note', text: '已自动适配箔宽。请求 ' + scaled(requested, 1000) + ' mm，实际宽度（mm） ' + widths.join(' · ') }));
        }
        card.appendChild(h('h4', { text: '层表 / 层叠（' + layers.length + ' 层）' }));
        card.appendChild(renderTable(layers, { maxRows: 24, columns: [
          { key: 'order', label: '序' }, { key: 'name', label: '层' }, { key: 'winding_layer', label: '绕组层' }, { key: 'side', label: '侧' },
          { key: 'net', label: '网络' },
          { label: '匝数', get: function (r) { return r.turns !== undefined ? r.turns : (r.spiral ? r.spiral.turns : null); } },
          { label: '铜厚 mm', get: function (r) { return r.thickness_mm !== undefined ? r.thickness_mm : (typeof r.thickness_m === 'number' ? r.thickness_m * 1e3 : null); } },
          { label: '线宽 mm', get: function (r) { return r.track_width_mm !== undefined ? r.track_width_mm : (typeof r.track_width_m === 'number' ? r.track_width_m * 1e3 : null); } },
          { label: '间距 mm', get: function (r) { return r.spacing_mm !== undefined ? r.spacing_mm : (typeof r.spacing_m === 'number' ? r.spacing_m * 1e3 : null); } },
          { key: 'polygon_count', label: '多边形数' }, { key: 'current_direction', label: '电流方向' }, { key: 'dot_polarity', label: '同名端' }
        ] }));
      }
      var vias = extractArray(geom, ['vias']);
      if (vias && vias.length) {
        card.appendChild(h('h4', { text: '过孔几何（' + vias.length + ' 个）' }));
        card.appendChild(renderTable(vias, { maxRows: 12, columns: [
          { key: 'via_id', label: 'ID' }, { key: 'net', label: '网络' }, { key: 'x_mm', label: 'x mm' }, { key: 'y_mm', label: 'y mm' },
          { key: 'finished_diameter_mm', label: '成品孔径 mm' }, { key: 'pad_diameter_mm', label: '焊盘 mm' }, { key: 'barrel_length_m', label: '孔壁长 m' }
        ] }));
      }
      var files = data.files && typeof data.files === 'object' ? data.files : null;
      if (files && Object.keys(files).length) {
        var fileRows = [];
        if (files.out_dir) fileRows.push({ kind: 'out_dir', path: files.out_dir });
        if (files.relative && typeof files.relative === 'object') Object.keys(files.relative).forEach(function (k) { fileRows.push({ kind: k, path: String(files.out_dir || '') + '/' + files.relative[k] }); });
        if (fileRows.length) card.appendChild(renderTable(fileRows, { columns: [{ key: 'kind', label: '文件类别' }, { key: 'path', label: '后端返回路径' }], maxRows: 12 }));
      }
    }
    var chk = checksNode(data && data.checks);
    if (chk) card.appendChild(chk);
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    var ln = listNode('显式假设（assumptions）', data && data.assumptions, 'limitations');
    if (ln) card.appendChild(ln);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  // ------------------------------------------------------------------
  // Via panel
  // ------------------------------------------------------------------
  async function runVias() {
    var area = $('#result-vias');
    beginLoading(area, '正在运行过孔设计（POST /api/design/vias）…');
    var data = await requestForProject('/api/design/vias', { method: 'POST', timeout: 60000 });
    if (data) renderVias(data);
  }

  function renderVias(data) {
    var area = $('#result-vias');
    clear(area);
    var card = h('div', { class: 'result-card' });
    card.appendChild(resultHeader(data));
    if (data && data.status === 'NOT_IMPLEMENTED') card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || '') })));
    if (data && data.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '错误' }), h('div', { class: 'error-detail', text: String(data.error) })));
    var sel = data && data.selected && typeof data.selected === 'object' ? data.selected : null;
    if (sel) {
      card.appendChild(h('h4', { text: '推荐/基线段过孔候选（selected）' }));
      var selCard = h('div', { class: 'card-grid' });
      ['candidate_id', 'type', 'count', 'arrangement', 'location', 'layers', 'finished_diameter_mm', 'pad_diameter_mm', 'plating_um', 'r_dc_single_mohm', 'r_group_effective_mohm', 'loss_total_dc_w', 'j_peak_est_a_mm2', 'feasible', 'weighted_score', 'is_pareto'].forEach(function (k) {
        if (sel[k] === undefined) return;
        var valNode = h('div', { class: 'stat-value' }, (k === 'feasible' || k === 'is_pareto') ? makeBadge(sel[k] ? 'true' : 'false', sel[k] ? 'ok' : 'warn') : formatValue(sel[k]));
        selCard.appendChild(h('div', { class: 'stat-card' }, h('div', { class: 'stat-label', text: k }), valNode));
      });
      card.appendChild(selCard);
    }
    var cands = extractArray(data, ['candidates']);
    if (cands) {
      var search = data.search && typeof data.search === 'object' ? data.search : null;
      card.appendChild(h('h4', { text: '候选过孔阵列（' + cands.length + ' 个' + (search && search.feasible !== undefined ? '；可行 ' + search.feasible + ' 个' : '') + '；Pareto ' + (Array.isArray(data.pareto_front_ids) ? data.pareto_front_ids.length : (data.pareto_front_count || 0)) + '）' }));
      card.appendChild(renderTable(cands, { maxRows: 20, columns: [
        { key: 'candidate_id', label: '候选 ID' }, { key: 'source', label: '来源' }, { key: 'count', label: '数量' }, { key: 'arrangement', label: '排列' },
        { key: 'location', label: '位置' }, { key: 'r_group_effective_mohm', label: 'R_group (mΩ)' }, { key: 'loss_total_dc_w', label: 'DC 损耗 (W)' },
        { key: 'j_peak_est_a_mm2', label: 'J_peak 估计 (A/mm²)' }, { key: 'feasible', label: '可行' }, { key: 'weighted_score', label: '加权分' }, { key: 'is_pareto', label: 'Pareto', badge: true }
      ] }));
    } else if (!Array.isArray(data && data.candidates)) {
      card.appendChild(h('div', { class: 'table-note', text: '响应中未包含 candidates 列表。' }));
    }
    var chk = checksNode(data && data.checks);
    if (chk) card.appendChild(chk);
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    var ln = listNode('限制与未验证边界（limitations）', data && data.limitations, 'limitations');
    if (ln) card.appendChild(ln);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  // ------------------------------------------------------------------
  // Termination panel
  // ------------------------------------------------------------------
  async function runTerminations() {
    var area = $('#result-terminations');
    beginLoading(area, '正在运行端接设计（POST /api/design/terminations）…');
    var data = await requestForProject('/api/design/terminations', { method: 'POST', timeout: 60000 });
    if (data) renderTerminations(data);
  }

  function renderTerminations(data) {
    var area = $('#result-terminations');
    clear(area);
    var card = h('div', { class: 'result-card' });
    card.appendChild(resultHeader(data));
    if (data && data.status === 'NOT_IMPLEMENTED') card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || '') })));
    if (data && data.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '错误' }), h('div', { class: 'error-detail', text: String(data.error) })));
    var sel = data && data.selected && typeof data.selected === 'object' ? data.selected : null;
    if (sel) {
      card.appendChild(h('h4', { text: '选定端接方案（selected）' }));
      var grid = h('div', { class: 'card-grid' });
      ['scheme_id', 'secondary', 'primary', 'status', 'confidence'].forEach(function (k) {
        if (sel[k] === undefined) return;
        var vNode = h('div', { class: 'stat-value' }, k === 'status' ? makeBadge(sel[k]) : (k === 'confidence' && typeof sel[k] === 'string' ? makeBadge(sel[k]) : h('span', { text: formatValue(sel[k]) })));
        grid.appendChild(h('div', { class: 'stat-card' }, h('div', { class: 'stat-label', text: k }), vNode));
      });
      card.appendChild(grid);
      if (sel.rationale) card.appendChild(listNode('选择理由（rationale）', Array.isArray(sel.rationale) ? sel.rationale : [String(sel.rationale)], ''));
      if (Array.isArray(sel.unverified) && sel.unverified.length) {
        var unv = sel.unverified.map(function (u) { return typeof u === 'string' ? u : JSON.stringify(u); });
        card.appendChild(listNode('未验证项（unverified）', unv, 'limitations'));
      }
    }
    var schemes = extractArray(data, ['schemes']);
    if (schemes) {
      card.appendChild(h('h4', { text: '候选端接方案（' + schemes.length + ' 个）' }));
      card.appendChild(renderTable(schemes, { maxRows: 15, columns: [
        { key: 'id', label: '方案' }, { key: 'name', label: '名称' }, { key: 'domain', label: '对象' },
        { key: 'matches_project_termination', label: '匹配项目声明' }, { key: 'current_a', label: '电流 (A)' },
        { key: 'resistance', label: '电阻' }, { key: 'loss', label: '损耗' }, { key: 'status', label: '状态', badge: true },
        { label: '评分', get: function (r) { return (r.score && typeof r.score === 'object') ? (r.score.total !== undefined ? r.score.total : r.score.weighted_total) : r.score; } }
      ] }));
    }
    var comps = extractArray(data, ['comparisons']);
    if (comps && comps.length) {
      card.appendChild(h('details', { class: 'tree-section' }, h('summary', { text: '方案对照（comparisons，' + comps.length + ' 项）' }), renderTable(comps, { maxRows: 10 })));
    }
    var chk = checksNode(data && data.checks);
    if (chk) card.appendChild(chk);
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    var ln = listNode('显式假设（assumptions）', data && data.assumptions, 'limitations');
    if (ln) card.appendChild(ln);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  // ------------------------------------------------------------------
  // Theory / losses / thermal
  // ------------------------------------------------------------------
  async function runTheory() {
    var area = $('#result-theory');
    beginLoading(area, '正在计算理论记录（POST /api/design/theory）…');
    var data = await requestForProject('/api/design/theory', { method: 'POST', timeout: 45000 });
    if (data) renderTheory(data);
  }

  function renderTheory(data) {
    var area = $('#result-theory');
    clear(area);
    var card = h('div', { class: 'result-card' });
    card.appendChild(resultHeader(data));
    if (data && data.status === 'NOT_IMPLEMENTED') card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || '') })));
    if (data && data.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '错误' }), h('div', { class: 'error-detail', text: String(data.error) })));
    var summary = cardsNode(data && data.summary, { exclude: ['ok', 'status', 'hardware'], limit: 16 });
    if (summary) { card.appendChild(h('h4', { text: '摘要' })); card.appendChild(summary); }
    var records = extractArray(data, ['records']);
    if (records) {
      var counts = { VALID: 0, WARN: 0, UNVERIFIED: 0, FAIL: 0, INFO: 0 };
      records.forEach(function (r) { var s = String(r && r.status || '').toUpperCase(); if (s in counts) counts[s]++; });
      card.appendChild(h('h4', { text: '理论记录表（' + records.length + ' 条：VALID ' + counts.VALID + ' / WARN ' + counts.WARN + ' / UNVERIFIED ' + counts.UNVERIFIED + (counts.FAIL ? ' / FAIL ' + counts.FAIL : '') + '）' }));
      card.appendChild(renderTable(records, { maxRows: 80, columns: [
        { key: 'id', label: '记录 ID' }, { key: 'group', label: '分组' }, { key: 'name', label: '名称' }, { key: 'symbol', label: '符号' },
        { label: '数值', get: function (r) { return r.display_value !== undefined && r.display_value !== null ? r.display_value : r.value; } },
        { label: '单位', get: function (r) { return r.display_unit || r.unit || ''; } },
        { key: 'status', label: '状态', badge: true },
        { key: 'formula', label: '公式/口径' },
        { key: 'note', label: '说明' }
      ] }));
    }
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    var ln = listNode('限制（limitations）', data && data.limitations, 'limitations');
    if (ln) card.appendChild(ln);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  async function runLosses() {
    var area = $('#result-losses');
    beginLoading(area, '正在分析损耗（POST /api/design/losses）…');
    var data = await requestForProject('/api/design/losses', { method: 'POST', timeout: 60000 });
    if (data) renderLosses(data);
  }

  function renderLosses(data) {
    var area = $('#result-losses');
    clear(area);
    var card = h('div', { class: 'result-card' });
    card.appendChild(resultHeader(data));
    if (data && data.status === 'NOT_IMPLEMENTED') card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || '') })));
    if (data && data.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '错误' }), h('div', { class: 'error-detail', text: String(data.error) })));
    var summary = data && data.summary && typeof data.summary === 'object' ? data.summary : null;
    if (summary) {
      card.appendChild(h('h4', { text: '绕组铜损' }));
      card.appendChild(cardsNode({
        '直流铜损 (W)': summary.p_dc_total_w,
        '交流工况铜损 (W)': summary.p_cu_total_w ?? summary.p_cu_w,
        '损耗比 (AC/DC)': summary.f_r_total,
        '原边实际宽 (mm)': scaled(summary.actual_width_m?.P, 1e3),
        '副边实际宽 (mm)': scaled(summary.actual_width_m?.S, 1e3),
        '铜温度 (°C)': summary.copper_temperature_c,
        '计算方法': summary.copper_model_method,
        '频谱来源': summary.harmonics_source
      }));
      card.appendChild(jsonDetails(summary, '完整铜损与材料参数'));
    }
    var layers = extractArray(data, ['layer_table', 'layers']);
    if (layers) {
      card.appendChild(h('h4', { text: '逐层几何与损耗（' + layers.length + ' 层）' }));
      card.appendChild(renderTable(layers, { maxRows: 32, columns: [
        { key: 'layer_id', label: '层' }, { key: 'side', label: '侧' }, { key: 'turns', label: '匝' },
        { label: '路径 (mm)', get: function (r) { return scaled(r.length_m, 1e3); } },
        { label: '箔宽 (mm)', get: function (r) { return scaled(r.width_m, 1e3); } },
        { label: '铜厚 (µm)', get: function (r) { return scaled(r.thickness_m, 1e6); } },
        { label: 'RMS (A)', get: function (r) { return r.current_rms_a ?? r.i_rms_a; } },
        { key: 'direction', label: '方向' }, { key: 'j_a_mm2', label: 'J (A/mm²)' },
        { key: 'r_dc_ohm', label: 'Rdc (Ω)' }, { key: 'p_dc_w', label: 'Pdc (W)' },
        { key: 'p_total_w', label: '铜损 (W)' }, { key: 'p_harmonic_total_w', label: '含谐波 (W)' }, { key: 'f_r', label: 'F_R' }
      ] }));
    }
    var core = data && data.core && typeof data.core === 'object' ? data.core : null;
    if (core) {
      card.appendChild(h('h4', { text: '磁芯损耗（core）' }));
      var cc = h('div', { class: 'result-card' }, resultHeader(core));
      var ccards = cardsNode(core, { exclude: ['ok', 'status', 'hardware', 'warnings', 'reasons', 'missing'], limit: 10 });
      if (ccards) cc.appendChild(ccards);
      var creasons = listNode('磁芯损耗未计算/警告原因', (core.reasons || []).concat(core.missing ? core.missing.map(function (m) { return '缺失：' + m; }) : []), 'limitations');
      if (creasons) cc.appendChild(creasons);
      card.appendChild(cc);
    }
    var gap = data && data.gap && typeof data.gap === 'object' ? data.gap : null;
    if (gap) {
      card.appendChild(h('h4', { text: '气隙边缘效应（gap）' }));
      var gcards = cardsNode(gap, { exclude: ['ok', 'status', 'hardware', 'unverified_items', 'design_guidance'], limit: 10 });
      if (gcards) card.appendChild(gcards);
      var gl = listNode('气隙模型未验证提示', gap.unverified_items, 'limitations');
      if (gl) card.appendChild(gl);
    }
    var comps = extractArray(data, ['comparison_table']);
    if (comps && comps.length) {
      card.appendChild(h('h4', { text: '既有 L2/L3 证据只读对照（' + comps.length + ' 行；不重新求解）' }));
      card.appendChild(renderTable(comps, { maxRows: 12 }));
    }
    var chk = checksNode(data && data.checks);
    if (chk) card.appendChild(chk);
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    var ln = listNode('限制（limitations）', data && data.limitations, 'limitations');
    if (ln) card.appendChild(ln);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  async function runThermal() {
    var area = $('#result-thermal');
    beginLoading(area, '正在分析热网络（POST /api/design/thermal）…');
    var data = await requestForProject('/api/design/thermal', { method: 'POST', timeout: 90000 });
    if (data) renderThermal(data);
  }

  function renderThermal(data) {
    var area = $('#result-thermal');
    clear(area);
    var card = h('div', { class: 'result-card' });
    card.appendChild(resultHeader(data));
    if (data && data.status === 'NOT_IMPLEMENTED') card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || '') })));
    if (data && data.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '错误' }), h('div', { class: 'error-detail', text: String(data.error) })));
    var res = data && data.result && typeof data.result === 'object' ? data.result : null;
    if (res) {
      card.appendChild(h('h4', { text: '热结果（result）' }));
      var rc = cardsNode(res, { exclude: ['ok', 'status', 'hardware', 'nodes', 'edges'], limit: 16 });
      if (rc) card.appendChild(rc);
      if (data.hotspot && typeof data.hotspot === 'object') {
        var hc = cardsNode(data.hotspot, { exclude: ['ok', 'status', 'node_temperatures_c'], limit: 12 });
        if (hc) { card.appendChild(h('h4', { text: '热点（hotspot）' })); card.appendChild(hc); }
      }
      var reasons = data.solve_not_executed_reasons;
      if (Array.isArray(reasons) && reasons.length) card.appendChild(listNode('热网络未求解原因', reasons, 'limitations'));
    } else {
      var reasons2 = data && data.solve_not_executed_reasons;
      if (Array.isArray(reasons2) && reasons2.length) card.appendChild(listNode('热网络未求解原因', reasons2, 'limitations'));
    }
    var nodes = data && data.nodes && typeof data.nodes === 'object' && !Array.isArray(data.nodes) ? data.nodes : null;
    if (nodes) {
      var nodeRows = Object.keys(nodes).map(function (k) { var n = nodes[k]; return (n && typeof n === 'object') ? Object.assign({ node: k }, n) : { node: k, temperature_c: n }; });
      card.appendChild(h('h4', { text: '节点（nodes）' }));
      card.appendChild(renderTable(nodeRows, { maxRows: 12 }));
    }
    var iters = extractArray(data, ['iterations']);
    if (iters && iters.length) {
      card.appendChild(h('h4', { text: '电热迭代记录（' + iters.length + ' 次）' }));
      card.appendChild(renderTable(iters, { maxRows: 20 }));
    }
    var chk = checksNode(data && data.checks);
    if (chk) card.appendChild(chk);
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    var miss = listNode('缺失输入（missing）', data && data.missing, 'limitations');
    if (miss) card.appendChild(miss);
    var ln = listNode('限制（limitations）', data && data.limitations, 'limitations');
    if (ln) card.appendChild(ln);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  async function runTheoryAll() {
    var revision = state.projectRevision;
    await runTheory();
    if (revision === state.projectRevision) await runLosses();
    if (revision === state.projectRevision) await runThermal();
  }

  // ------------------------------------------------------------------
  // Core library
  // ------------------------------------------------------------------
  async function loadCores() {
    var area = $('#result-cores');
    beginLoading(area, '正在查询磁芯库（GET /api/cores）…');
    var q = ($('#cores-q') && $('#cores-q').value ? $('#cores-q').value.trim() : '');
    var mat = ($('#cores-material') && $('#cores-material').value) || '';
    var params = new URLSearchParams();
    if (q) params.set('q', q);
    if (mat) params.set('material', mat);
    var qs = params.toString();
    var data = await api('/api/cores' + (qs ? '?' + qs : ''), { timeout: 45000 });
    state.cores = data;
    renderCores(data);
  }

  function renderCores(data) {
    var area = $('#result-cores');
    clear(area);
    // populate material filter options
    var msel = $('#cores-material');
    if (msel && data && Array.isArray(data.materials)) {
      var names = data.materials.map(function (m) { return typeof m === 'string' ? m : (m && (m.material || m.name || m.id)) ? String(m.material || m.name || m.id) : ''; }).filter(function (x) { return x; });
      var sig = names.join('|');
      if (sig !== state.coresMaterialOptions) {
        var current = msel.value;
        clear(msel);
        msel.appendChild(h('option', { value: '', text: '全部材料' }));
        names.forEach(function (n) { msel.appendChild(h('option', { value: n, text: n })); });
        if (current && names.indexOf(current) >= 0) msel.value = current;
        state.coresMaterialOptions = sig;
      }
    }
    var card = h('div', { class: 'result-card' });
    card.appendChild(resultHeader(data));
    if (data && data.status === 'NOT_IMPLEMENTED') card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || '') })));
    if (data && data.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '错误' }), h('div', { class: 'error-detail', text: String(data.error) })));
    var cores = extractArray(data, ['cores']);
    if (cores) {
      card.appendChild(h('h4', { text: '磁芯记录（' + cores.length + ' 条' + (data.count !== undefined ? '；count=' + data.count : '') + '）' }));
      card.appendChild(renderTable(cores, { maxRows: 30 }));
    }
    if (data && Array.isArray(data.materials)) {
      card.appendChild(h('details', { class: 'tree-section' }, h('summary', { text: '材料列表（' + data.materials.length + ' 条）' }), renderTable(data.materials, { maxRows: 14 })));
    }
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  // ------------------------------------------------------------------
  // Solver panels: existing evidence + job submission
  // ------------------------------------------------------------------
  async function loadExisting(force) {
    if (state.existing && !force) { renderExistingAll(); return; }
    state.existingError = null;
    ['existing-femm', 'existing-maxwell', 'existing-plecs'].forEach(function (id) {
      var c = document.getElementById(id);
      if (c) beginLoading(c, '正在读取 /api/existing（只读已有证据与预检）…');
    });
    try {
      var data = await api('/api/existing', { timeout: 120000 });
      state.existing = data;
      renderExistingAll();
    } catch (err) {
      state.existingError = err;
      ['existing-femm', 'existing-maxwell', 'existing-plecs'].forEach(function (id) {
        var c = document.getElementById(id);
        if (c) showError(c, err);
      });
    }
  }

  function renderExistingAll() {
    renderExistingSection('existing-femm', 'femm', 'femm_preflight', true);
    renderExistingSection('existing-maxwell', 'maxwell', 'maxwell_preflight', false);
    renderExistingSection('existing-plecs', 'plecs', 'plecs_preflight', false);
  }

  function renderExistingSection(containerId, key, preflightKey, includeFullRaw) {
    var c = document.getElementById(containerId);
    if (!c) return;
    clear(c);
    var data = state.existing;
    if (!data || typeof data !== 'object') {
      if (state.existingError) c.appendChild(errorNode(state.existingError));
      else c.appendChild(h('div', { class: 'muted', text: '尚无已有证据数据。' }));
      return;
    }
    var head = h('div', { class: 'result-card info-box' });
    head.appendChild(resultHeader(data));
    head.appendChild(h('div', { class: 'table-note', text: '来源：GET /api/existing（只读导入既有求解证据与预检；本页面不重新求解、不修改任何结果状态）。' + (data.generated_utc ? ' 生成时间：' + data.generated_utc : '') }));
    head.appendChild(h('div', { class: 'table-note', text: '状态口径：SOLVED_UNVERIFIED / BLOCKED / UNVERIFIED / NOT_RELEASED / FAILED 均按后端原值显示与着色，不升级为已放行。' }));
    c.appendChild(head);
    var sec = data[key];
    if (sec === undefined || sec === null) {
      c.appendChild(h('div', { class: 'result-card warn-box' }, h('div', { class: 'error-title', text: '返回中未包含 ' + key + ' 字段' }), h('div', { class: 'error-detail', text: '后端可能尚未实现该部分，界面不伪造已有证据。' })));
    } else if (typeof sec !== 'object') {
      c.appendChild(h('div', { class: 'result-card' }, h('div', { text: key + ': ' + formatValue(sec) })));
    } else {
      var box = h('div', { class: 'result-card' + (sec.ok === false ? ' warn-box' : '') });
      box.appendChild(resultHeader(sec, [['已有证据（只读）', 'neutral']]));
      if (sec.status === 'NOT_IMPLEMENTED') box.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(sec.error || '') })));
      else if (sec.error) box.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '该证据部分返回错误' }), h('div', { class: 'error-detail', text: String(sec.error) })));
      var wn = warningsNode(sec.warnings);
      if (wn) box.appendChild(wn);
      var tree = treeNode(key, sec, 0, { maxDepth: 2, maxRows: 8, cardLimit: 12 });
      if (tree) box.appendChild(tree);
      box.appendChild(jsonDetails(sec, key + ' 原始 JSON'));
      c.appendChild(box);
    }
    var pre = data[preflightKey];
    if (pre && typeof pre === 'object') {
      var pbox = h('div', { class: 'result-card' });
      pbox.appendChild(resultHeader(pre, [['预检 ' + preflightKey, 'neutral']]));
      if (pre.error) pbox.appendChild(h('div', { class: 'error-detail', text: String(pre.error) }));
      var pwn = warningsNode(pre.warnings);
      if (pwn) pbox.appendChild(pwn);
      var pchk = checksNode(pre.checks);
      if (pchk) pbox.appendChild(pchk);
      var ptree = treeNode(preflightKey, pre, 0, { maxDepth: 2, maxRows: 8, cardLimit: 8 });
      if (ptree) pbox.appendChild(ptree);
      pbox.appendChild(jsonDetails(pre, preflightKey + ' 原始 JSON'));
      c.appendChild(pbox);
    } else {
      c.appendChild(h('div', { class: 'result-card' }, h('div', { class: 'table-note', text: '未返回预检字段 ' + preflightKey + '。' })));
    }
    if (key === 'maxwell' && data.maxwell_design && typeof data.maxwell_design === 'object') {
      var md = data.maxwell_design;
      var mbox = h('div', { class: 'result-card' });
      mbox.appendChild(resultHeader(md, [['maxwell_design 导入结果', 'neutral']]));
      var mwn = warningsNode(md.warnings);
      if (mwn) mbox.appendChild(mwn);
      var mtree = treeNode('maxwell_design', md, 0, { maxDepth: 2, maxRows: 8, cardLimit: 10 });
      if (mtree) mbox.appendChild(mtree);
      mbox.appendChild(jsonDetails(md, 'maxwell_design 原始 JSON'));
      c.appendChild(mbox);
    }
    if (includeFullRaw) {
      c.appendChild(h('details', { class: 'json-view' }, h('summary', { text: '/api/existing 完整响应 JSON（含全部求解器与预检）' }), h('pre', { text: (function () { try { var s = JSON.stringify(data, null, 2); return s.length > 300000 ? s.slice(0, 300000) + '\n…（已截断）' : s; } catch (e) { return '[无法序列化]'; } })() })));
    }
  }

  function jobSummaryCards(job) {
    var grid = h('div', { class: 'card-grid' });
    ['id', 'kind', 'status', 'attempts', 'round', 'created_at', 'started_at', 'finished_at', 'updated_at', 'timeout_s', 'workdir'].forEach(function (k) {
      if (job[k] === undefined || job[k] === null || job[k] === '') return;
      var vNode = h('div', { class: 'stat-value' }, k === 'status' ? makeBadge(job[k]) : h('span', { text: formatValue(job[k]) }));
      grid.appendChild(h('div', { class: 'stat-card' }, h('div', { class: 'stat-label', text: k }), vNode));
    });
    return grid;
  }

  function renderJobSubmission(area, data, kind) {
    clear(area);
    var card = h('div', { class: 'result-card' + (data && data.ok === false ? ' warn-box' : '') });
    card.appendChild(resultHeader(data, [['kind=' + kind, 'neutral']]));
    var job = data && data.job && typeof data.job === 'object' ? data.job : null;
    if (!job) {
      card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: data && data.status === 'NOT_IMPLEMENTED' ? '后端未实现/不可用' : '任务未创建' }), h('div', { class: 'error-detail', text: String((data && (data.error || data.detail)) || '后端未返回 job 对象') })));
    } else {
      card.appendChild(h('div', { class: 'table-note', text: (data.cache_hit ? '命中缓存：复用了既有成功任务。' : (data.reused ? '复用已有活动任务（未重复创建）。' : '任务已提交到后端任务引擎。')) + ' 任务在当前后端执行；结果与状态以任务日志为准，本页面不伪造求解结果。' }));
      card.appendChild(jobSummaryCards(job));
      if (job.error) card.appendChild(h('div', { class: 'error-detail', text: '任务错误：' + String(job.error) }));
      card.appendChild(h('div', { class: 'chips' }, h('button', { type: 'button', class: 'btn small', text: '在任务日志中查看该任务', onclick: function () { switchPanel('jobs'); loadJobsList(true).then(function () { selectJob(job.id); }); } })));
    }
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  async function submitSolverJob(panel, kind) {
    var revision = state.projectRevision;
    var area = $('#result-' + panel);
    beginLoading(area, '正在提交任务（POST /api/jobs，kind=' + kind + '）…');
    var params = { project: currentProject(), allow_live: !!$('#' + panel + '-allow-live')?.checked };
    if (panel === 'femm' && $('#femm-model').value === 'winding') {
      params.options = { kinds: ['ac_eddy_current'], ac_mode: 'winding' };
    }
    if (panel === 'maxwell') params.stage = $('#maxwell-stage').value;
    var data = await api('/api/jobs', { method: 'POST', body: { kind: kind, params: params }, timeout: 30000 });
    if (revision === state.projectRevision) renderJobSubmission(area, data, kind);
    else showBanner('此前方案的 ' + panel + ' 任务已返回，详情见任务日志。');
  }

  // ------------------------------------------------------------------
  // Optimization + Pareto chart (native SVG)
  // ------------------------------------------------------------------
  async function waitForJob(jobId, onProgress, timeoutMs, returnOnHold) {
    var started = Date.now();
    var limit = timeoutMs || 600000;
    while (Date.now() - started < limit) {
      var data;
      try { data = await api('/api/jobs/' + encodeURIComponent(jobId), { timeout: 15000 }); }
      catch (err) {
        if (onProgress) onProgress(null, '任务状态查询失败：' + err.message);
        await sleep(2000);
        continue;
      }
      var job = data && data.job ? data.job : data;
      if (onProgress) onProgress(job, null);
      if (job && TERMINAL_JOB_STATUSES.indexOf(job.status) >= 0) return job;
      if (returnOnHold && (job?.status === 'BLOCKED' || job?.status === 'PAUSED')) return job;
      await sleep(2000);
    }
    throw new ApiError('等待任务完成超时：' + jobId + '（请到“任务日志”查看）', { code: 'JOB_TIMEOUT' });
  }

  function extractOptimizePayload(data) {
    var src = data;
    if (src && src.job && src.job.result && typeof src.job.result === 'object' && !src.candidates) src = src.job.result;
    if (src && src.result && typeof src.result === 'object' && !src.candidates && !src.pareto) src = src.result;
    var candidates = (src && Array.isArray(src.candidates)) ? src.candidates.filter(function (c) { return c && typeof c === 'object'; }) : [];
    var pareto = (src && Array.isArray(src.pareto)) ? src.pareto : [];
    return { candidates: candidates, pareto: pareto, raw: src || {} };
  }

  function candidateId(c, idx) {
    if (!c || typeof c !== 'object') return '#' + idx;
    return String(c.id !== undefined ? c.id : (c.candidate_id !== undefined ? c.candidate_id : (c.name !== undefined ? c.name : '#' + idx)));
  }

  function candidateObjectiveValue(c, key) {
    if (!c || typeof c !== 'object') return null;
    var v = getPathLoose(c, key);
    return (typeof v === 'number' && Number.isFinite(v)) ? v : null;
  }

  function collectObjectiveKeys(candidates) {
    var counts = {};
    candidates.forEach(function (c) {
      var seen = {};
      ['objectives', 'metrics', 'scores', 'summary'].forEach(function (sub) {
        if (c && c[sub] && typeof c[sub] === 'object' && !Array.isArray(c[sub])) {
          Object.keys(c[sub]).forEach(function (k) {
            if (typeof c[sub][k] === 'number' && Number.isFinite(c[sub][k])) seen[sub + '.' + k] = true;
          });
        }
      });
      if (c && typeof c === 'object') {
        Object.keys(c).forEach(function (k) {
          if (typeof c[k] === 'number' && Number.isFinite(c[k]) && !/^(generation|index|rank|seed|id|count)$/i.test(k)) seen[k] = true;
        });
      }
      Object.keys(seen).forEach(function (k) { counts[k] = (counts[k] || 0) + 1; });
    });
    var keys = Object.keys(counts).filter(function (k) { return counts[k] >= Math.max(1, Math.ceil(candidates.length * 0.5)); });
    if (!keys.length) keys = Object.keys(counts);
    var preferred = keys.filter(function (k) { return /loss|p_total|temperature|volume|resistance|r_dc|r_ac|cost|mass|area/i.test(k); });
    var rest = keys.filter(function (k) { return preferred.indexOf(k) < 0; });
    return preferred.concat(rest).slice(0, 16);
  }

  function paretoIdSet(pareto, candidates) {
    var set = {};
    if (!Array.isArray(pareto)) return set;
    pareto.forEach(function (p, i) {
      if (p && typeof p === 'object') set[candidateId(p, i)] = true;
      else set[String(p)] = true;
    });
    return set;
  }

  function isPareto(c, idx, paretoIds) {
    if (!c || c.feasible === false || statusKind(c.evaluation_status) === 'bad') return false;
    var id = candidateId(c, idx);
    if (paretoIds[id]) return true;
    return c && (c.is_pareto === true || c.pareto === true || c.on_pareto === true);
  }

  function showSearchStatus(job, message) {
    var status = clear($('#auto-design-status'));
    var row = h('div', { class: 'design-actions' });
    if (job) {
      row.appendChild(h('button', { type: 'button', class: 'btn small', text: '任务日志 · ' + job.id, onclick: function () {
        switchPanel('jobs');
        selectJob(job.id);
      } }));
      row.appendChild(h('span', { text: '任务执行' }));
      row.appendChild(makeBadge(job.status));
    }
    row.appendChild(h('span', { text: message || job?.blocked_reason || job?.error || '' }));
    status.appendChild(row);
  }

  function showOptimization(data, study) {
    state.optimizeData = data;
    state.reranked = Array.isArray(study?.reranked) ? study.reranked : [];
    state.optimizeSelected = null;
    state.optimizeSelectedIndex = null;
    state.optimizeAxes = { x: null, y: null };
    clear($('#auto-design-result'));
    if (study) renderAutoDesign(study);
    renderOptimize(data);
  }

  async function runOptimize(automatic) {
    if (state.optimizeBusy) return;
    if (automatic) switchPanel('optimize');
    var controls = ['btn-optimize', 'btn-auto-optimize', 'btn-auto-design'];
    state.optimizeBusy = true;
    controls.forEach(function (id) { document.getElementById(id).disabled = true; });
    var area = clear($('#result-optimize'));
    clear($('#auto-design-result'));
    clear($('#pareto-detail'));
    clear($('#pareto-chart'));
    beginLoading($('#auto-design-status'), automatic ? '正在提交候选筛选、FEMM 复核及归档任务…' : '正在运行优化…');
    var options = {
      algorithm: $('#opt-algorithm').value,
      evaluator: automatic ? 'studio' : $('#opt-evaluator').value,
      population: Number($('#opt-population').value),
      generations: Number($('#opt-generations').value),
      seed: Number($('#opt-seed').value)
    };
    var job;
    try {
      var body = { project: currentProject(), options: options };
      if (options.algorithm === 'peak_screen') {
        body.project = JSON.parse(JSON.stringify(body.project));
        var preset = await api('/api/peak-screen');
        body.options = preset.options;
        body.max_cases = preset.max_cases;
        body.project.constraints = body.project.constraints || {};
        if (body.project.constraints.via_peak_j_proxy_limit_a_mm2 == null) {
          body.project.constraints.via_peak_j_proxy_limit_a_mm2 = preset.peak_limit;
        }
      }
      if (automatic) body.execute = true;
      var data = await api(automatic ? '/api/auto-design' : '/api/optimize', {
        method: 'POST', body: body, timeout: automatic ? 30000 : 180000
      });
      job = data.job;
      if (job?.id) {
        if (!TERMINAL_JOB_STATUSES.includes(job.status)) {
          job = await waitForJob(job.id, function (pending, error) {
            showSearchStatus(pending || job, error || pending?.progress_message);
          }, 600000, true);
        }
        showSearchStatus(job);
        if (job.status !== 'SUCCEEDED') {
          area.appendChild(jsonDetails(job, '任务状态与诊断'));
          return;
        }
        data = job.result;
      } else clear($('#auto-design-status'));
      if (!data || (automatic && !data.optimization)) {
        throw new ApiError(data?.error || '后端缺少优化结果，请在任务日志中核对。', { payload: data });
      }
      if (automatic) showOptimization(data.optimization, data);
      else showOptimization(data);
    } catch (err) {
      if (job) showSearchStatus(job, '可从任务日志重新打开结果。');
      else clear($('#auto-design-status'));
      showError(area, err);
    } finally {
      state.optimizeBusy = false;
      controls.forEach(function (id) { document.getElementById(id).disabled = false; });
    }
  }

  function renderAutoDesign(study) {
    var results = Array.isArray(study.solver) ? study.solver : [];
    var reranked = state.reranked;
    var card = h('div', { class: 'result-card' }, h('div', { class: 'design-actions' },
      h('h3', { text: 'FEMM 二维交流复核' }), makeBadge(study.status),
      h('span', { text: reranked.length + ' 项进入复排' })));
    if (study.error) card.appendChild(h('div', { class: 'error-detail', text: study.error }));
    if (study.selected?.id) card.appendChild(h('div', { class: 'table-note', text: '任务选中方案 · ' + study.selected.id }));
    card.appendChild(renderTable(results, { maxRows: results.length, emptyText: '无求解记录。', columns: [
      { key: 'id', label: '候选' }, { key: 'status', label: '物理校验', badge: true },
      { key: 'copper_loss_w', label: '二维折算铜损 (W)' }, { key: 'eligible_for_rerank', label: '复排准入' },
      { label: '诊断', get: function (r) { return r.error || r.reason || r.validation; } }
    ] }));
    if (reranked.length) {
      card.appendChild(h('h4', { text: '仿真复排 · 原始解析前沿见下图' }));
      card.appendChild(renderTable(reranked, { maxRows: reranked.length, columns: [
        { key: 'id', label: '候选' }, { key: 'copper_loss_w', label: '二维折算铜损 (W)' },
        { key: 'conduction_loss_w', label: '导通损耗 (W)' },
        { key: 'via_peak_j_proxy_a_mm2', label: '导轨峰值估计 (A/mm²)' }, { key: 'geometry_hash', label: '几何哈希' },
        { label: '操作', render: function (row) {
          var matching = study.optimization.candidates?.find(function (c) {
            return c.id === row.id && c.geometry_hash && c.geometry_hash === row.geometry_hash;
          });
          return h('button', { type: 'button', class: 'btn small', text: '载入方案', disabled: !canApply(matching),
            onclick: function () { selectCandidate(matching, study.optimization.candidates.indexOf(matching)); } });
        } }
      ] }));
    }
    if (study.archive) card.appendChild(h('div', { class: 'table-note', text: '归档 · ' + formatValue(study.archive) }));
    card.appendChild(jsonDetails(study, '自动设计任务响应'));
    $('#auto-design-result').appendChild(card);
  }

  function renderOptimize(data) {
    var payload = extractOptimizePayload(data);
    var candidates = payload.candidates;
    var keys = collectObjectiveKeys(candidates);
    if (!state.optimizeAxes.x || keys.indexOf(state.optimizeAxes.x) < 0) state.optimizeAxes.x = keys[0] || null;
    if (!state.optimizeAxes.y || keys.indexOf(state.optimizeAxes.y) < 0) state.optimizeAxes.y = keys[1] || keys[0] || null;
    drawParetoChart(data, payload, keys);
    var selectedIndex = state.optimizeSelectedIndex;
    if (candidates[selectedIndex]) renderCandidateDetail(candidates[selectedIndex], selectedIndex, paretoIdSet(payload.pareto, candidates));
    else clear($('#pareto-detail'));
    // main result
    var area = $('#result-optimize');
    clear(area);
    var card = h('div', { class: 'result-card' + (data && data.ok === false ? ' warn-box' : '') });
    card.appendChild(resultHeader(data, [['候选 ' + candidates.length + ' 个', 'neutral']]));
    card.appendChild(h('div', { class: 'table-note', text: '高精度复核提示：优化结果仅为 L0/L1 近似评估器筛选，候选必须经 FEMM / Maxwell / PLECS 与低能量实验复核；硬件 NOT_RELEASED。' }));
    if (data && data.status === 'NOT_IMPLEMENTED') card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || '优化器模块未实现或不可用') })));
    else if (data && data.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '优化返回错误/失败' }), h('div', { class: 'error-detail', text: String(data.error) })));
    if (candidates.length) {
      var paretoSet = paretoIdSet(payload.pareto, candidates);
      var rows = candidates.map(function (c, i) { return Object.assign({ _idx: i, _id: candidateId(c, i), _pareto: isPareto(c, i, paretoSet) ? 'PARETO' : 'dominated', _feasible: c.feasible === false ? 'false' : (c.feasible === true ? 'true' : (c.feasible === undefined ? '' : String(c.feasible))) }, c); });
      var cols = [{ key: '_id', label: '候选 ID' }, { key: '_pareto', label: 'Pareto', badge: true }];
      if (rows.some(function (r) { return r._feasible !== ''; })) cols.push({ key: '_feasible', label: '可行' });
      keys.slice(0, 5).forEach(function (k) { cols.push({ key: k, label: k, get: function (r) { return candidateObjectiveValue(r, k); } }); });
      card.appendChild(h('h4', { text: '候选表（点击可行方案载入）' }));
      card.appendChild(renderTable(rows, { maxRows: 100, columns: cols, onRowClick: function (r) {
        selectCandidate(candidates[r._idx], r._idx);
      } }));
    } else if (!(data && data.status === 'NOT_IMPLEMENTED')) {
      card.appendChild(h('div', { class: 'table-note', text: '没有可载入的候选。' }));
    }
    if (Array.isArray(data?.rejected) && data.rejected.length) {
      card.appendChild(h('details', { class: 'tree-section' }, h('summary', { text: '淘汰方案与原因（' + (data.rejected_count ?? data.rejected.length) + '）' }),
        renderTable(data.rejected, { columns: [ { key: 'id', label: '候选' }, { key: 'violation', label: '超限量' },
          { label: '原因', get: function (row) {
            return row.error || (row.failed_constraints?.length ? row.failed_constraints : row.reasons);
          } }
        ] })));
    }
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    var files = data && data.files && typeof data.files === 'object' && Object.keys(data.files).length ? data.files : null;
    if (files) {
      var frows = Object.keys(files).map(function (k) { return { key: k, value: typeof files[k] === 'string' ? files[k] : formatValue(files[k]) }; });
      card.appendChild(h('h4', { text: '后端返回的优化产物' }));
      card.appendChild(renderTable(frows, { columns: [{ key: 'key', label: '类别' }, { key: 'value', label: '路径/值' }], maxRows: 15 }));
    }
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  function drawParetoChart(data, payload, keys) {
    var host = $('#pareto-chart');
    if (!host) return;
    clear(host);
    var candidates = payload.candidates;
    var paretoSet = paretoIdSet(payload.pareto, candidates);
    if (!candidates.length) {
      var msg;
      if (data && data.status === 'NOT_IMPLEMENTED') msg = '后端优化器未实现/不可用，暂无 Pareto 图。';
      else if (data && data.status === 'NO_FEASIBLE_CANDIDATE') msg = '本次搜索中所有候选均被淘汰。下方可核对超限项。';
      else if (data && data.ok === false) msg = '优化未成功（' + (data.status || 'ERROR') + '），暂无 Pareto 图：' + (data.error || '详见下方信息');
      else msg = '暂无可绘制的优化候选。运行优化后在此显示 Pareto 散点图。';
      host.appendChild(h('div', { class: 'preview-placeholder muted', text: msg }));
      return;
    }
    if (!keys.length) {
      host.appendChild(h('div', { class: 'preview-placeholder muted', text: '候选中未找到数值目标字段，无法绘制散点图；请查看下方候选表与原始 JSON。' }));
      return;
    }
    var xKey = state.optimizeAxes.x || keys[0];
    var yKey = state.optimizeAxes.y || keys[1] || keys[0];
    var controls = h('div', { class: 'chart-controls' });
    var selector = h('select', {}, h('option', { value: '', text: '选择候选编号' }));
    candidates.forEach(function (c, i) {
      var option = h('option', { value: i, text: candidateId(c, i) + (isPareto(c, i, paretoSet) ? ' · Pareto' : '') });
      option.selected = i === state.optimizeSelectedIndex;
      selector.appendChild(option);
    });
    selector.addEventListener('change', function () {
      if (selector.value === '') return;
      var index = Number(selector.value);
      selectCandidate(candidates[index], index);
    });
    controls.appendChild(h('label', { class: 'field-inline' }, h('span', { text: '载入方案' }), selector));
    function axisSelect(label, current, onchange) {
      var sel = h('select', {});
      keys.forEach(function (k) { var o = h('option', { value: k, text: k }); if (k === current) o.selected = true; sel.appendChild(o); });
      sel.addEventListener('change', function () { onchange(sel.value); });
      return h('label', { class: 'field-inline' }, h('span', { text: label }), sel);
    }
    controls.appendChild(axisSelect('X 轴目标', xKey, function (v) { state.optimizeAxes.x = v; renderOptimize(state.optimizeData); }));
    controls.appendChild(axisSelect('Y 轴目标', yKey, function (v) { state.optimizeAxes.y = v; renderOptimize(state.optimizeData); }));
    host.appendChild(controls);

    var points = [];
    candidates.forEach(function (c, i) {
      var xv = candidateObjectiveValue(c, xKey);
      var yv = candidateObjectiveValue(c, yKey);
      if (xv === null || yv === null) return;
      points.push({ idx: i, x: xv, y: yv, c: c, id: candidateId(c, i), pareto: isPareto(c, i, paretoSet), feasible: c.feasible !== false });
    });
    if (!points.length) {
      host.appendChild(h('div', { class: 'preview-placeholder muted', text: '所选坐标轴下没有可绘制的数值点。' }));
      return;
    }
    var minX = Math.min.apply(null, points.map(function (p) { return p.x; }));
    var maxX = Math.max.apply(null, points.map(function (p) { return p.x; }));
    var minY = Math.min.apply(null, points.map(function (p) { return p.y; }));
    var maxY = Math.max.apply(null, points.map(function (p) { return p.y; }));
    function padRange(lo, hi) {
      if (lo === hi) { var d = Math.abs(lo) > 0 ? Math.abs(lo) * 0.1 : 1; return [lo - d, hi + d]; }
      var m = (hi - lo) * 0.08;
      return [lo - m, hi + m];
    }
    var xr = padRange(minX, maxX);
    var yr = padRange(minY, maxY);
    var W = 800, H = 400, ML = 78, MR = 26, MT = 22, MB = 62;
    var plotW = W - ML - MR, plotH = H - MT - MB;
    function sx(v) { return ML + (v - xr[0]) / (xr[1] - xr[0]) * plotW; }
    function sy(v) { return MT + plotH - (v - yr[0]) / (yr[1] - yr[0]) * plotH; }
    var svg = svgEl('svg', { viewBox: '0 0 ' + W + ' ' + H, class: 'chart-svg', role: 'group', 'aria-label': 'Pareto 散点图：' + xKey + ' vs ' + yKey });
    svg.appendChild(svgEl('rect', { x: ML, y: MT, width: plotW, height: plotH, fill: '#fbfdff', stroke: '#d8e1ec' }));
    for (var t = 0; t <= 5; t++) {
      var frac = t / 5;
      var gx = ML + frac * plotW, gy = MT + plotH - frac * plotH;
      var xval = xr[0] + frac * (xr[1] - xr[0]);
      var yval = yr[0] + frac * (yr[1] - yr[0]);
      svg.appendChild(svgEl('line', { x1: gx, y1: MT, x2: gx, y2: MT + plotH, stroke: '#e7edf4', 'stroke-width': 1 }));
      svg.appendChild(svgEl('line', { x1: ML, y1: gy, x2: ML + plotW, y2: gy, stroke: '#e7edf4', 'stroke-width': 1 }));
      svg.appendChild(svgEl('text', { x: gx, y: MT + plotH + 18, 'text-anchor': 'middle', 'font-size': 11, fill: '#5b6b7d' }, formatValue(Number(xval.toPrecision(4)))));
      svg.appendChild(svgEl('text', { x: ML - 8, y: gy + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#5b6b7d' }, formatValue(Number(yval.toPrecision(4)))));
    }
    svg.appendChild(svgEl('line', { x1: ML, y1: MT + plotH, x2: ML + plotW, y2: MT + plotH, stroke: '#8fa3b8', 'stroke-width': 1.2 }));
    svg.appendChild(svgEl('line', { x1: ML, y1: MT, x2: ML, y2: MT + plotH, stroke: '#8fa3b8', 'stroke-width': 1.2 }));
    svg.appendChild(svgEl('text', { x: ML + plotW / 2, y: H - 14, 'text-anchor': 'middle', 'font-size': 12.5, 'font-weight': 700, fill: '#223a55' }, 'X 目标：' + xKey));
    var yLabel = svgEl('text', { x: 16, y: MT + plotH / 2, 'text-anchor': 'middle', 'font-size': 12.5, 'font-weight': 700, fill: '#223a55', transform: 'rotate(-90 16 ' + (MT + plotH / 2) + ')' }, 'Y 目标：' + yKey);
    svg.appendChild(yLabel);
    var selectedId = state.optimizeSelected;
    points.forEach(function (p) {
      var cx = sx(p.x), cy = sy(p.y);
      var isSel = selectedId !== null && selectedId !== undefined && p.id === selectedId;
      var fill = p.pareto ? '#0d8a8f' : (p.feasible ? '#9fb2c6' : '#e7c9c9');
      var stroke = p.pareto ? '#07555a' : (p.feasible ? '#6f8398' : '#b37070');
      var g = svgEl('g', { role: 'button', tabindex: 0, 'data-candidate': p.id, 'aria-label': (canApply(p.c) ? '载入方案 ' : '查看详情 ') + p.id });
      if (isSel) g.appendChild(svgEl('circle', { cx: cx, cy: cy, r: 12, fill: 'none', stroke: '#1c4f86', 'stroke-width': 2, 'stroke-dasharray': '3 2' }));
      var dot = svgEl('circle', { cx: cx, cy: cy, r: p.pareto ? 7 : 5.5, fill: fill, stroke: stroke, 'stroke-width': 1.4 });
      dot.appendChild(svgEl('title', {}, p.id + ' | ' + xKey + '=' + formatValue(p.x) + ' | ' + yKey + '=' + formatValue(p.y) + (p.pareto ? ' | PARETO' : '')));
      g.appendChild(dot);
      g.addEventListener('click', function () { selectCandidate(p.c, p.idx); });
      g.addEventListener('keydown', function (e) {
        if (e.key !== 'Enter' && e.key !== ' ') return;
        e.preventDefault();
        selectCandidate(p.c, p.idx);
        $('#pareto-detail button')?.focus();
      });
      svg.appendChild(g);
    });
    host.appendChild(svg);
    host.appendChild(h('div', { class: 'chart-legend' },
      h('span', {}, h('span', { class: 'legend-dot', style: { background: '#0d8a8f' } }), 'Pareto 前沿（' + points.filter(function (p) { return p.pareto; }).length + '）'),
      h('span', {}, h('span', { class: 'legend-dot', style: { background: '#9fb2c6' } }), '被支配候选（' + points.filter(function (p) { return !p.pareto && p.feasible; }).length + '）'),
      h('span', {}, h('span', { class: 'legend-dot', style: { background: '#e7c9c9' } }), '不可行候选（' + points.filter(function (p) { return !p.feasible; }).length + '）'),
      h('span', { class: 'muted', text: '点击可行散点载入方案；原表单可恢复。' })
    ));
  }

  function canApply(candidate) {
    var project = candidate?.project;
    return !!(candidate?.feasible === true && typeof candidate.geometry_hash === 'string' && candidate.geometry_hash && project?.winding && project.core && project.vias &&
      statusKind(candidate.evaluation_status) !== 'bad');
  }

  function applyCandidate(candidate) {
    if (!canApply(candidate)) return;
    rememberDraft();
    replaceProject(candidate.project, 'candidate', { label: '候选 ' + candidateId(candidate),
      geometry_hash: candidate.geometry_hash, layout_hash: candidate.layout_hash });
    showBanner('正在重算 ' + candidateId(candidate) + ' 的几何、损耗和热模型…');
    return runDesignAll();
  }

  function selectCandidate(candidate, index) {
    state.optimizeSelected = candidateId(candidate, index);
    state.optimizeSelectedIndex = index;
    var payload = extractOptimizePayload(state.optimizeData);
    renderCandidateDetail(candidate, index, paretoIdSet(payload.pareto, payload.candidates));
    drawParetoChart(state.optimizeData, payload, collectObjectiveKeys(payload.candidates));
    $('#pareto-detail').scrollIntoView({ block: 'nearest' });
    return applyCandidate(candidate);
  }

  var COMPARISON_FIELDS = [
    ['原边匝数', 'project.winding.primary_turns'], ['副边匝数', 'project.winding.secondary_turns'],
    ['层序', 'project.winding.sequence'], ['磁芯', 'project.core.core_id'], ['材料', 'project.core.material'],
    ['截面积 (mm²)', 'project.core.ae_m2', 1e6], ['气隙 (mm)', 'project.core.gap_m', 1e3],
    ['频率 (kHz)', 'project.frequency_hz', 1e-3], ['原边 RMS (A)', 'project.winding.primary_current_rms_a'],
    ['副边 RMS (A)', 'project.winding.secondary_current_rms_a'], ['铜厚 (µm)', 'project.winding.foil_thickness_m', 1e6],
    ['请求箔宽 (mm)', 'project.winding.foil_width_m', 1e3], ['原边实际宽 (mm)', 'metrics.primary_width_m', 1e3],
    ['副边实际宽 (mm)', 'metrics.secondary_width_m', 1e3], ['板厚 (mm)', 'metrics.board_thickness_m', 1e3],
    ['原边每处孔数', 'project.vias.primary_count'], ['副边总孔数', 'project.vias.count'],
    ['孔径 (mm)', 'project.vias.finished_diameter_m', 1e3], ['孔铜 (µm)', 'project.vias.plating_m', 1e6],
    ['孔距 (mm)', 'project.vias.pitch_m', 1e3], ['排列', 'project.vias.arrangement'],
    ['副边孔排布', 'project.vias.bank_orientation'], ['引入位置', 'project.vias.feed_position'], ['引入宽度 (mm)', 'project.vias.feed_width_m', 1e3],
    ['原边孔 J (A/mm²)', 'metrics.j_via_primary_a_mm2'], ['副边孔 J (A/mm²)', 'metrics.j_via_secondary_a_mm2'],
    ['孔壁峰值 J 估计 (A/mm²)', 'metrics.via_peak_j_proxy_a_mm2'],
    ['副边端接 J (A/mm²)', 'metrics.j_secondary_term_a_mm2'], ['孔电流峰均比估计', 'metrics.via_peak_to_mean'],
    ['原边箔 J (A/mm²)', 'metrics.j_foil_primary_a_mm2'], ['副边箔 J (A/mm²)', 'metrics.j_foil_secondary_a_mm2'],
    ['绕组直流铜损 (W)', 'metrics.p_cu_dc_w'], ['绕组铜损估计 (W)', 'metrics.p_cu_w'],
    ['FEMM 折算铜损 (W)', 'femm.copper_loss_w'], ['端接损耗 (W)', 'metrics.p_term_w'],
    ['磁芯损耗 (W)', 'metrics.core_loss_w'], ['磁芯损耗状态', 'metrics.core_loss_status'],
    ['筛选总损耗 (W)', 'metrics.total_loss_w'], ['温升 (K)', 'metrics.temperature_rise_k'],
    ['热评估', 'metrics.thermal_status'], ['几何哈希', 'geometry_hash'], ['布线哈希', 'layout_hash']
  ];

  function renderComparison() {
    var host = clear($('#candidate-comparison'));
    var candidates = state.comparisons;
    if (!candidates.length) return;
    var card = h('div', { class: 'result-card' }, h('h3', { text: '多方案对比' }));
    var columns = [{ key: 'label', label: '设计参数与结果' }];
    candidates.forEach(function (c, i) {
      columns.push({ label: candidateId(c) + ' · ' + c.geometry_hash.slice(0, 8), render: function (row) {
        if (row.values) return row.values[i];
        return h('div', { class: 'design-actions' },
          h('button', { type: 'button', class: 'btn small', text: '载入', onclick: function () { applyCandidate(c); } }),
          h('button', { type: 'button', class: 'btn small', text: '移除', onclick: function () { candidates.splice(i, 1); renderComparison(); } }));
      } });
    });
    var rows = COMPARISON_FIELDS.map(function (field) {
      var values = candidates.map(function (candidate) {
        var v = getPath(candidate, field[1]);
        return field[2] ? scaled(v, field[2]) : formatValue(v);
      });
      return { label: field[0], values: values, different: new Set(values).size > 1 };
    });
    rows.unshift({ label: '操作' });
    card.appendChild(h('div', { class: 'table-note', text: '深绿色标出差异。缺失项显示为 —，FEMM 仅列出复排准入结果。' }));
    card.appendChild(renderTable(rows, { columns: columns, maxRows: rows.length,
      rowClass: function (row) { return row.different ? 'metric-difference' : ''; }
    }));
    host.appendChild(card);
  }

  function compareCandidate(candidate) {
    var entry = deepClone(candidate);
    entry.femm = state.reranked.find(function (row) { return row.geometry_hash === entry.geometry_hash && row.id === entry.id; });
    var index = state.comparisons.findIndex(function (item) {
      return item.geometry_hash === entry.geometry_hash && JSON.stringify(item.project) === JSON.stringify(entry.project);
    });
    if (index < 0) state.comparisons.push(entry);
    else state.comparisons[index] = entry;
    renderComparison();
    $('#candidate-comparison').scrollIntoView({ block: 'start' });
  }

  function renderCandidateDetail(c, idx, paretoSet) {
    var host = $('#pareto-detail');
    if (!host) return;
    clear(host);
    if (!c) return;
    var card = h('div', { class: 'result-card info-box' });
    var actions = h('div', { class: 'design-actions' }, h('h3', { text: '候选 ' + candidateId(c, idx) + (isPareto(c, idx, paretoSet || {}) ? ' · Pareto' : '') }));
    card.appendChild(actions);
    if (canApply(c)) {
      actions.appendChild(h('button', { type: 'button', id: 'btn-apply-candidate', class: 'btn small primary', text: '载入并重算', onclick: function () { applyCandidate(c); } }));
      actions.appendChild(h('button', { type: 'button', id: 'btn-compare-candidate', class: 'btn small', text: '加入对比', onclick: function () { compareCandidate(c); } }));
      var m = c.metrics || {};
      var requested = c.project.winding.foil_width_m;
      if (Number.isFinite(m.primary_width_m) && Number.isFinite(m.secondary_width_m)) {
        var adapted = Math.abs(m.primary_width_m - requested) > 1e-12 || Math.abs(m.secondary_width_m - requested) > 1e-12;
        var widths = [adapted ? '箔宽已适配' : '箔宽', '请求 ' + scaled(requested, 1e3),
          '实际原边 ' + scaled(m.primary_width_m, 1e3), '实际副边 ' + scaled(m.secondary_width_m, 1e3)];
        card.appendChild(h('div', { class: adapted ? 'governance-note' : 'table-note', text: widths.join(' · ') + ' mm' }));
      }
      card.appendChild(cardsNode({ '直流铜损 (W)': m.p_cu_dc_w, '筛选总损耗 (W)': m.total_loss_w,
        '原边孔 J (A/mm²)': m.j_via_primary_a_mm2, '副边孔 J (A/mm²)': m.j_via_secondary_a_mm2,
        '孔壁峰值 J 估计 (A/mm²)': m.via_peak_j_proxy_a_mm2,
        '副边端接 J (A/mm²)': m.j_secondary_term_a_mm2, '孔电流峰均比估计': m.via_peak_to_mean,
        '板厚 (mm)': scaled(m.board_thickness_m, 1e3), '温升 (K)': m.temperature_rise_k }));
    } else card.appendChild(h('div', { class: 'table-note', text: '仅供查阅。载入需满足硬约束并带完整项目与几何哈希。' }));
    var warnings = warningsNode(c.warnings);
    if (warnings) card.appendChild(warnings);
    card.appendChild(jsonDetails(c, '候选原始 JSON'));
    host.appendChild(card);
  }

  // ------------------------------------------------------------------
  // Datasets / models / training
  // ------------------------------------------------------------------
  async function loadDatasets() {
    var area = $('#result-datasets');
    beginLoading(area, '正在读取数据集摘要（GET /api/datasets）…');
    var data = await api('/api/datasets', { timeout: 60000 });
    state.datasetsLoaded = true;
    renderGeneric(area, data, { maxDepth: 2, maxRows: 10, cardLimit: 14 });
  }

  async function loadModels() {
    var area = $('#result-models');
    beginLoading(area, '正在读取模型摘要（GET /api/models）…');
    var data = await api('/api/models', { timeout: 60000 });
    state.modelsLoaded = true;
    renderGeneric(area, data, { maxDepth: 2, maxRows: 10, cardLimit: 14 });
  }

  async function trainModel() {
    var area = $('#result-train');
    beginLoading(area, '正在请求训练（POST /api/models/train）…');
    var payload = {
      algorithm: ($('#train-algorithm') && $('#train-algorithm').value ? $('#train-algorithm').value.trim() : '') || 'gpr',
      quick: !!($('#train-quick') && $('#train-quick').checked)
    };
    var ds = $('#train-dataset') && $('#train-dataset').value ? $('#train-dataset').value.trim() : '';
    if (ds) payload.dataset = ds;
    var data = await api('/api/models/train', { method: 'POST', body: payload, timeout: 300000 });
    if (data && data.job && typeof data.job === 'object' && !data.result) {
      var job = await waitForJob(data.job.id, function (j, errText) {
        beginLoading(area, errText || ('后台训练任务 ' + data.job.id + '：' + (j ? j.status : '查询中') + '…'));
      }, 900000);
      data = job.status === 'SUCCEEDED' ? Object.assign({ ok: true, status: 'SUCCEEDED', job: job }, job.result && typeof job.result === 'object' ? job.result : { result: job.result }) : { ok: false, status: job.status, job: job, error: job.error || ('训练任务未成功：' + job.status) };
    }
    renderGeneric(area, data, { maxDepth: 3, maxRows: 12, cardLimit: 14 });
    state.modelsLoaded = false;
    try { await loadModels(); } catch (e) { /* refresh error is shown in models area */ }
  }

  // ------------------------------------------------------------------
  // Literature / benchmarks
  // ------------------------------------------------------------------
  async function loadLiterature(query) {
    var area = $('#result-literature');
    beginLoading(area, '正在读取文献目录（GET /api/literature' + (query ? '?q=' + clip(query, 30) : '') + '）…');
    var path = '/api/literature' + (query ? '?q=' + encodeURIComponent(query) : '');
    var data = await api(path, { timeout: 60000 });
    state.literature = data;
    state.literatureLoaded = true;
    renderLiterature(data, query);
  }

  function renderLiterature(data, query) {
    var area = $('#result-literature');
    clear(area);
    var card = h('div', { class: 'result-card' });
    card.appendChild(resultHeader(data, [['只读本地文献库', 'neutral']]));
    if (data && data.status === 'NOT_IMPLEMENTED') card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || '') })));
    if (data && data.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '错误' }), h('div', { class: 'error-detail', text: String(data.error) })));
    var stats = data && data.stats && typeof data.stats === 'object' ? data.stats : null;
    if (stats) {
      var sc = cardsNode(stats, { exclude: ['ok', 'status', 'hardware', 'evidence_hierarchy', 'known_gaps', 'priority_author_coverage', 'sources', 'warnings'], limit: 12 });
      if (sc) { card.appendChild(h('h4', { text: '本地文献库统计（stats）' })); card.appendChild(sc); }
      if (stats.evidence_hierarchy && typeof stats.evidence_hierarchy === 'object') {
        var eh = Object.keys(stats.evidence_hierarchy).map(function (k) { return { 类别: k, 数量: stats.evidence_hierarchy[k] }; });
        card.appendChild(h('details', { class: 'tree-section' }, h('summary', { text: '证据层级（evidence_hierarchy）' }), renderTable(eh, { maxRows: 20 })));
      }
      var kg = listNode('已知局限（known_gaps）', stats.known_gaps, 'limitations');
      if (kg) card.appendChild(kg);
    }
    var search = data && data.search && typeof data.search === 'object' ? data.search : null;
    if (search) {
      card.appendChild(h('h4', { text: '检索结果' + (query ? '：' + clip(query, 60) : '') }));
      var sbox = h('div', { class: 'result-card' });
      sbox.appendChild(resultHeader(search));
      var results = null;
      ['results', 'hits', 'items', 'records', 'matches'].some(function (k) { if (Array.isArray(search[k])) { results = search[k]; return true; } return false; });
      if (!results) results = extractArray(search, ['results']);
      if (results) {
        sbox.appendChild(renderTable(results, { maxRows: 20, columns: [
          { label: '标题', get: function (r) { return r.title || r.name || r.paper_title || r.record_id || ''; } },
          { label: '作者', get: function (r) { return r.authors || r.author || ''; } },
          { label: '年份', get: function (r) { return r.year !== undefined ? r.year : (r.published_year !== undefined ? r.published_year : ''); } },
          { label: '来源/会议', get: function (r) { return r.venue || r.journal || r.source || r.source_kind || ''; } },
          { label: '证据层级', get: function (r) { return r.evidence_tier || r.evidence_type || r.tier || ''; } },
          { label: '状态', get: function (r) { return r.status || r.verification_status || r.reproduction_status || ''; } },
          { label: 'DOI/ID', get: function (r) { return r.doi || r.record_id || r.id || r.case_id || ''; } }
        ] }));
      } else {
        var stree = treeNode('search', search, 0, { maxDepth: 2, maxRows: 8 });
        if (stree) sbox.appendChild(stree);
      }
      var swn = warningsNode(search.warnings);
      if (swn) sbox.appendChild(swn);
      sbox.appendChild(jsonDetails(search, 'search 原始 JSON'));
      card.appendChild(sbox);
    } else if (!stats) {
      var tree = treeNode('literature', data, 0, { maxDepth: 2, maxRows: 10 });
      if (tree) card.appendChild(tree);
    }
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  async function loadBenchmarks() {
    var area = $('#result-benchmarks');
    beginLoading(area, '正在读取基准事实（GET /api/benchmarks）…');
    var data = await api('/api/benchmarks', { timeout: 90000 });
    state.benchmarksLoaded = true;
    renderGeneric(area, data, { maxDepth: 2, maxRows: 8, cardLimit: 12 });
  }

  // ------------------------------------------------------------------
  // L4
  // ------------------------------------------------------------------
  async function loadL4Template() {
    var area = $('#result-l4-template');
    beginLoading(area, '正在读取 L4 模板（GET /api/l4/template）…');
    var data = await api('/api/l4/template', { timeout: 45000 });
    state.l4TemplateLoaded = true;
    renderGeneric(area, data, { maxDepth: 3, maxRows: 10, cardLimit: 14 });
  }

  async function importL4() {
    var area = $('#result-l4-import');
    var ta = $('#l4-record');
    var text = ta && ta.value ? ta.value.trim() : '';
    if (!text) {
      showError(area, new ApiError('请先在文本框中粘贴一条实验记录 JSON（未发送请求）。', { code: 'EMPTY_INPUT' }));
      return;
    }
    var record;
    try { record = JSON.parse(text); } catch (e) {
      showError(area, new ApiError('JSON 解析失败：' + (e && e.message ? e.message : e) + '（未发送请求）', { code: 'BAD_JSON' }));
      return;
    }
    beginLoading(area, '正在校验/导入 L4 记录（POST /api/l4/import）…');
    var data = await api('/api/l4/import', { method: 'POST', body: { record: record }, timeout: 45000 });
    renderGeneric(area, data, { maxDepth: 3, maxRows: 10, cardLimit: 14 });
  }

  // ------------------------------------------------------------------
  // Report / export / KiCad
  // ------------------------------------------------------------------
  async function exportReport() {
    var area = $('#result-report');
    beginLoading(area, '正在生成研究报告（POST /api/export/report；包含全部确定性设计阶段）…');
    var data = await requestForProject('/api/export/report', { method: 'POST', timeout: 240000 });
    if (data) renderReportResult(data);
  }

  function renderReportResult(data) {
    var area = $('#result-report');
    clear(area);
    var card = h('div', { class: 'result-card' + (data && data.ok === false ? ' warn-box' : '') });
    card.appendChild(resultHeader(data));
    if (data && data.status === 'NOT_IMPLEMENTED') card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || '') })));
    else if (data && data.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '报告导出失败/错误' }), h('div', { class: 'error-detail', text: String(data.error) })));
    if (data && data.out_dir) card.appendChild(h('div', { class: 'table-note', text: '后端输出目录：' + data.out_dir }));
    var files = data && data.files && typeof data.files === 'object' ? data.files : null;
    if (files && Object.keys(files).length) {
      var rows = Object.keys(files).map(function (k) { return { format: k, path: typeof files[k] === 'string' ? files[k] : formatValue(files[k]) }; });
      card.appendChild(h('h4', { text: '后端返回的导出文件（仅列出实际返回值）' }));
      card.appendChild(renderTable(rows, { columns: [{ key: 'format', label: '格式' }, { key: 'path', label: '路径' }], maxRows: 20 }));
    } else if (data && data.ok) {
      card.appendChild(h('div', { class: 'table-note', text: '后端未在 files 字段返回任何文件路径；界面不声称文件已生成。' }));
    }
    var dl = downloadsNode(data);
    if (dl) card.appendChild(dl);
    else if (data && data.ok && files) card.appendChild(h('div', { class: 'table-note', text: '后端未返回下载 URL：文件已由后端写入本地路径，本页面仅显示路径，不提供未返回的下载链接。' }));
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  async function exportKicad() {
    var area = $('#result-kicad');
    beginLoading(area, '正在导出 KiCad 研究板并运行 DRC（POST /api/export/kicad）…');
    var mode = $('#kicad-mode').value;
    var data = await requestForProject('/api/export/kicad', { method: 'POST', timeout: 300000, body: { mode: mode } });
    if (data) renderKicadResult(data, mode);
  }

  function renderKicadResult(data, mode) {
    var area = $('#result-kicad');
    clear(area);
    var card = h('div', { class: 'result-card' + (data && data.ok === false ? ' warn-box' : '') });
    card.appendChild(resultHeader(data, data && data.not_for_fabrication ? [['not_for_fabrication=true', 'warn']] : []));
    if (data && data.status === 'NOT_IMPLEMENTED') {
      card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '后端未实现/不可用' }), h('div', { class: 'error-detail', text: String(data.error || 'kicad_export 模块未实现') })));
    } else if (data && data.status === 'BLOCKED') {
      card.appendChild(h('div', { class: 'result-card warn-box' }, h('div', { class: 'error-title', text: 'KiCad 导出被阻塞（BLOCKED）' }), h('div', { class: 'error-detail', text: String(data.error || 'KiCad 工具不可用') }), h('div', { class: 'table-note', text: '未伪造任何板文件/DRC/预览。' })));
    } else if (data && data.status === 'PARTIAL' && mode === 'coupon') {
      card.appendChild(h('div', { class: 'result-card info-box' }, h('div', { class: 'error-title', text: 'PARTIAL：简化过孔阵列研究板（不是完整 SPPS PCB）' }),
        h('div', { class: 'table-note', text: '仅覆盖：单网络 VIA_GROUP 过孔阵列、F.Cu/B.Cu 行列互连、入口焊盘与馈线、板框、丝印 NOT FOR FABRICATION 标识' + (data.copper_layers === 4 || (data.coverage && data.coverage.copper_layer_count === 4) ? '，以及 4 层叠层（In1.Cu/In2.Cu 预留未布线）' : '') + '。未生成多网络 P/S 绕组布线、内层走线、磁芯/SR 焊盘、Gerber/钻孔发布包；DRC 仅为 EDA 规则检查，不构成制造放行。' })));
    } else if (data && data.error) {
      card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '导出失败/错误' }), h('div', { class: 'error-detail', text: String(data.error) })));
    }
    if (mode === 'winding') {
      card.appendChild(h('div', { class: 'table-note', text: '请求完整绕组研究板。请核对叠层、连通性和 DRC，规则检查不构成制造放行。' }));
      if (data.geometry_hash) card.appendChild(h('div', { class: 'table-note', text: '几何哈希 · ' + data.geometry_hash }));
      if (data.layout_hash) card.appendChild(h('div', { class: 'table-note', text: '布线哈希 · ' + data.layout_hash }));
      if (data.ok && ((state.applied?.geometry_hash && state.applied.geometry_hash !== data.geometry_hash) ||
          (state.applied?.layout_hash && state.applied.layout_hash !== data.layout_hash))) {
        card.appendChild(h('div', { class: 'error-title', text: '导出结果与当前候选的几何或布线哈希未匹配。' }));
      }
      var board = data.readback;
      if (board && Object.keys(board).length) {
        card.appendChild(h('h4', { text: 'KiCad 原生回读' }));
        card.appendChild(cardsNode({ '网络': formatValue(board.nets), '线段数': board.track_count,
          '过孔数': board.via_count, '未连接数': board.unconnected, '板厚 (mm)': scaled(board.board_thickness_nm, 1e-6),
          '孔铜目标 (µm)': scaled(board.plating_target_nm, 1e-3), 'KiCad 孔铜默认值 (µm)': scaled(board.pcbnew_default_plating_nm, 1e-3) }));
        if (board.checks) card.appendChild(jsonDetails(board.checks, '原生逐项检查'));
      }
    }
    if (data && data.run_dir) card.appendChild(h('div', { class: 'table-note', text: '本次运行目录（后端返回）：' + data.run_dir }));
    if (data && data.kicad_pcb) card.appendChild(h('div', { class: 'table-note', text: 'KiCad 研究板路径：' + data.kicad_pcb }));
    var drc = data && data.drc && typeof data.drc === 'object' ? data.drc : null;
    if (drc) {
      card.appendChild(h('h4', { text: 'DRC 结果（kicad-cli pcb drc；EDA 规则检查 ≠ 制造放行）' }));
      var grid = h('div', { class: 'card-grid' });
      function dcard(label, valueNode, cls) { grid.appendChild(h('div', { class: 'stat-card' + (cls || '') }, h('div', { class: 'stat-label', text: label }), h('div', { class: 'stat-value' }, valueNode))); }
      var vc = drc.violation_count;
      dcard('violations（违规数）', h('span', { text: vc === null || vc === undefined ? '—' : String(vc) }), vc === 0 ? ' good' : (vc ? ' bad' : ''));
      var uc = drc.unconnected_count;
      dcard('unconnected（未连接数）', h('span', { text: uc === null || uc === undefined ? '—' : String(uc) }), uc === 0 ? ' good' : (uc ? ' bad' : ''));
      dcard('drc_clean', drc.drc_clean === true ? makeBadge('true', 'ok') : (drc.drc_clean === false ? makeBadge('false', 'bad') : makeBadge('UNVERIFIED')));
      if (drc.status) dcard('DRC 状态', makeBadge(drc.status));
      if (drc.kicad_version) dcard('KiCad 版本', h('span', { text: String(drc.kicad_version) }));
      card.appendChild(grid);
      if (Array.isArray(drc.violations_sample) && drc.violations_sample.length) {
        card.appendChild(h('h4', { text: '违规样例（前 ' + drc.violations_sample.length + ' 条）' }));
        card.appendChild(renderTable(drc.violations_sample, { maxRows: 10 }));
      }
      if (Array.isArray(drc.unconnected_sample) && drc.unconnected_sample.length) {
        card.appendChild(h('h4', { text: '未连接样例（前 ' + drc.unconnected_sample.length + ' 条）' }));
        card.appendChild(renderTable(drc.unconnected_sample, { maxRows: 10 }));
      }
      if (drc.note) card.appendChild(h('div', { class: 'table-note', text: String(drc.note) }));
    } else if (data && data.ok) {
      card.appendChild(h('div', { class: 'table-note', text: '后端未返回 DRC 结果。' }));
    }
    var cov = data && data.coverage && typeof data.coverage === 'object' ? data.coverage : null;
    if (cov) {
      card.appendChild(h('h4', { text: '覆盖范围（coverage）' }));
      var cgrid = h('div', { class: 'card-grid' });
      [['copper_layers', cov.copper_layers], ['routed_layers', cov.routed_layers], ['reserved_layers', cov.reserved_layers], ['nets', cov.nets], ['via_source', cov.via_source], ['complete_spps_pcb', cov.complete_spps_pcb]].forEach(function (pair) {
        if (pair[1] === undefined) return;
        cgrid.appendChild(h('div', { class: 'stat-card' }, h('div', { class: 'stat-label', text: pair[0] }), h('div', { class: 'stat-value', text: formatValue(pair[1]) })));
      });
      card.appendChild(cgrid);
      var covList = listNode('已覆盖（covered）', cov.covered, '');
      if (covList) card.appendChild(covList);
      var notCov = listNode('未覆盖 / 限制（not_covered）', cov.not_covered, 'limitations');
      if (notCov) card.appendChild(notCov);
    }
    var files = data && data.files && typeof data.files === 'object' ? data.files : null;
    if (files) {
      var frows = [];
      Object.keys(files).forEach(function (key) {
        if (typeof files[key] === 'string' && files[key]) frows.push({ kind: key, path: files[key] });
      });
      if (Array.isArray(files.previews)) files.previews.forEach(function (p) { frows.push({ kind: 'preview_svg', path: String(p) }); });
      if (files.layer_svgs && typeof files.layer_svgs === 'object') Object.keys(files.layer_svgs).forEach(function (k) { if (!files.previews || files.previews.indexOf(files.layer_svgs[k]) < 0) frows.push({ kind: 'layer_svg ' + k, path: String(files.layer_svgs[k]) }); });
      if (Array.isArray(files.sidecars)) files.sidecars.forEach(function (p) { frows.push({ kind: 'sidecar', path: String(p) }); });
      if (frows.length) {
        card.appendChild(h('h4', { text: '后端返回的文件路径（' + frows.length + ' 项）' }));
        card.appendChild(renderTable(frows, { columns: [{ key: 'kind', label: '类别' }, { key: 'path', label: '路径（后端返回）' }], maxRows: 30 }));
        card.appendChild(h('div', { class: 'table-note', text: '以上路径由后端返回；本页面不提供未返回的下载链接，也不声称未列出的文件已生成。' }));
      }
    }
    var chk = checksNode(data && data.checks);
    if (chk) card.appendChild(chk);
    var wn = warningsNode(data && data.warnings);
    if (wn) card.appendChild(wn);
    card.appendChild(jsonDetails(data));
    area.appendChild(card);
  }

  // ------------------------------------------------------------------
  // Jobs panel
  // ------------------------------------------------------------------
  async function loadJobsList(showLoading) {
    var host = $('#jobs-list');
    if (showLoading) beginLoading(host, '正在读取任务列表（GET /api/jobs）…');
    var data = await api('/api/jobs', { timeout: 20000 });
    var jobs = (data && Array.isArray(data.jobs)) ? data.jobs : (Array.isArray(data) ? data : []);
    state.jobs = jobs;
    renderJobsList(jobs);
    if (!state.selectedJobId && jobs.length) {
      // auto-select the newest job on first view
      await selectJob(jobs[0].id);
    }
  }

  function renderJobsList(jobs) {
    var host = $('#jobs-list');
    clear(host);
    if (!jobs.length) {
      host.appendChild(h('div', { class: 'result-card' }, h('div', { class: 'table-note', text: '当前没有任务。可在 FEMM / Maxwell / PLECS 面板提交计划/任务，或由后端工作流创建。' })));
      return;
    }
    var rows = jobs.map(function (j) {
      return {
        id: j.id, kind: j.kind, status: j.status, attempts: (j.attempts !== undefined ? j.attempts : '') + '/' + (j.max_attempts !== undefined ? j.max_attempts : '?'),
        created_at: j.created_at || '', updated_at: j.updated_at || '', error: j.error || '', _job: j
      };
    });
    var wrap = renderTable(rows, {
      maxRows: 100,
      columns: [
        { key: 'id', label: '任务 ID' }, { key: 'kind', label: '类型' }, { key: 'status', label: '状态', badge: true },
        { key: 'attempts', label: '尝试' }, { key: 'created_at', label: '创建时间' }, { key: 'updated_at', label: '更新时间' }
      ],
      onRowClick: function (r) { selectJob(r.id); },
      rowClass: function (r) { return r.id === state.selectedJobId ? 'selected' : ''; }
    });
    host.appendChild(wrap);
  }

  async function selectJob(id) {
    state.selectedJobId = id;
    state.jobLogsNext = 0;
    state.jobLogsJobId = id;
    state.jobLogsText = '';
    var logsEl = $('#job-logs');
    if (logsEl) logsEl.textContent = '正在读取日志…';
    var msg = $('#job-control-msg');
    if (msg) msg.textContent = '';
    renderJobsList(state.jobs);
    try {
      await refreshSelectedJob(true);
    } catch (err) {
      var detail = $('#job-detail');
      showError(detail, err);
    }
  }

  function renderJobLogs(lines, reset) {
    var el = $('#job-logs');
    if (!el) return;
    if (reset) { state.jobLogsText = ''; }
    var chunk = '';
    (lines || []).forEach(function (ln) {
      if (ln === null || ln === undefined) return;
      if (typeof ln === 'string') { chunk += ln + '\n'; return; }
      var ts = ln.ts || ln.timestamp || ln.created_at || '';
      var lvl = ln.level || 'INFO';
      var msgText = ln.message !== undefined ? ln.message : (ln.msg !== undefined ? ln.msg : JSON.stringify(ln));
      chunk += '[' + ts + '] ' + String(lvl).toUpperCase() + ' ' + String(msgText) + '\n';
    });
    state.jobLogsText += chunk;
    if (state.jobLogsText.length > 240000) state.jobLogsText = '…（前部日志已截断）\n' + state.jobLogsText.slice(-200000);
    el.textContent = state.jobLogsText || '（暂无日志）';
    el.scrollTop = el.scrollHeight;
  }

  function renderJobProgress(job) {
    var bar = $('#job-progress-bar');
    var fill = $('#job-progress-fill');
    var text = $('#job-progress-text');
    if (!bar || !fill || !text) return;
    bar.classList.remove('indeterminate');
    if (!job) { fill.style.width = '0%'; text.textContent = '无活动任务'; return; }
    var status = String(job.status || '');
    var pct = null;
    if (typeof job.progress === 'number' && Number.isFinite(job.progress)) pct = Math.max(0, Math.min(1, job.progress > 1 ? job.progress / 100 : job.progress));
    else if (job.checkpoint && typeof job.checkpoint === 'object' && typeof job.checkpoint.progress === 'number') pct = Math.max(0, Math.min(1, job.checkpoint.progress > 1 ? job.checkpoint.progress / 100 : job.checkpoint.progress));
    if (status === 'SUCCEEDED') { fill.style.width = '100%'; text.textContent = '已完成（SUCCEEDED）'; }
    else if (status === 'FAILED') { fill.style.width = '100%'; text.textContent = '失败（FAILED）' + (job.error ? '：' + clip(job.error, 80) : ''); }
    else if (status === 'CANCELLED') { fill.style.width = '100%'; text.textContent = '已取消（CANCELLED）'; }
    else if (status === 'RUNNING') {
      if (pct !== null) { fill.style.width = Math.round(pct * 100) + '%'; text.textContent = '运行中（RUNNING）' + Math.round(pct * 100) + '%' + (job.pause_requested ? ' · 已请求暂停（等待协作暂停点）' : ''); }
      else { bar.classList.add('indeterminate'); fill.style.width = '40%'; text.textContent = '运行中（RUNNING）' + (job.pause_requested ? ' · 已请求暂停（等待协作暂停点）' : '') + ' · 后端未返回百分比进度'; }
    } else if (status === 'PAUSED') { if (pct !== null) fill.style.width = Math.round(pct * 100) + '%'; text.textContent = '已暂停（PAUSED）'; }
    else if (status === 'PENDING') { fill.style.width = pct !== null ? Math.round(pct * 100) + '%' : '0%'; text.textContent = '排队中（PENDING）' + (job.waiting_for && job.waiting_for.length ? ' · 等待：' + job.waiting_for.join(', ') : ''); }
    else if (status === 'BLOCKED') { fill.style.width = '0%'; text.textContent = '阻塞（BLOCKED）' + (job.blocked_reason ? '：' + clip(job.blocked_reason, 90) : ''); }
    else { fill.style.width = '0%'; text.textContent = '状态：' + status; }
  }

  function renderJobDetail(job, logs) {
    var host = $('#job-detail');
    clear(host);
    state.currentJob = job;
    var card = h('div', { class: 'result-card' + (job.status === 'FAILED' ? ' warn-box' : '') });
    card.appendChild(h('div', { class: 'status-row' }, makeBadge(job.status), makeBadge(job.kind || 'unknown', 'neutral'), makeBadge('attempts ' + (job.attempts !== undefined ? job.attempts : '?') + '/' + (job.max_attempts !== undefined ? job.max_attempts : '?'), 'neutral')));
    card.appendChild(jobSummaryCards(job));
    if (job.blocked_kind || job.blocked_reason) {
      card.appendChild(h('div', { class: 'result-card warn-box' }, h('div', { class: 'error-title', text: '资源/中断阻塞：' + String(job.blocked_kind || '') }), h('div', { class: 'error-detail', text: String(job.blocked_reason || '') })));
    }
    if (job.error) card.appendChild(h('div', { class: 'result-card error-box' }, h('div', { class: 'error-title', text: '任务错误' }), h('div', { class: 'error-detail', text: String(job.error) })));
    var diag = job.diagnosis && typeof job.diagnosis === 'object' ? job.diagnosis : null;
    if (diag) {
      var dbox = h('div', { class: 'result-card warn-box' }, h('h4', { text: '自动诊断（关键词启发式，不是根因证明）' }));
      if (diag.category || diag.code) dbox.appendChild(h('div', { class: 'status-row' }, diag.category ? makeBadge(String(diag.category), 'warn') : null, diag.code ? makeBadge(String(diag.code), 'neutral') : null));
      if (diag.advice) dbox.appendChild(h('div', { class: 'error-detail', text: String(diag.advice) }));
      if (Array.isArray(diag.suggestions) && diag.suggestions.length) dbox.appendChild(h('ul', { class: 'note-list' }, diag.suggestions.map(function (s) { return h('li', { text: clip(String(s), 500) }); })));
      dbox.appendChild(jsonDetails(diag, '诊断原始 JSON'));
      card.appendChild(dbox);
    }
    if (job.checkpoint !== null && job.checkpoint !== undefined) card.appendChild(jsonDetails(job.checkpoint, '检查点 checkpoint'));
    if (Array.isArray(job.receipts) && job.receipts.length) {
      card.appendChild(h('details', { class: 'tree-section' }, h('summary', { text: '尝试回执 receipts（' + job.receipts.length + '）' }),
        renderTable(job.receipts, { maxRows: 12, columns: [
          { key: 'round', label: '轮' }, { key: 'attempt', label: '尝试' }, { key: 'status', label: '状态', badge: true },
          { key: 'started_at', label: '开始' }, { key: 'finished_at', label: '结束' }, { key: 'elapsed_s', label: '耗时(s)' }, { key: 'error', label: '错误' }
        ] })));
    }
    if (job.result !== null && job.result !== undefined) {
      if (job.status === 'SUCCEEDED' && job.result.optimization) {
        card.appendChild(h('button', { type: 'button', class: 'btn primary', text: '打开优化与复核结果', disabled: state.optimizeBusy, onclick: function () {
          if (state.optimizeBusy) return;
          switchPanel('optimize');
          showSearchStatus(job);
          showOptimization(job.result.optimization, job.result);
        } }));
      }
      var rbox = h('details', { class: 'tree-section', open: job.status === 'SUCCEEDED' ? true : null }, h('summary', { text: '任务结果 result（' + job.status + '）' }));
      var rtree = treeNode('result', job.result, 0, { maxDepth: 2, maxRows: 8, cardLimit: 12 });
      if (rtree) rbox.appendChild(rtree);
      rbox.appendChild(jsonDetails(job.result, 'result 原始 JSON'));
      card.appendChild(rbox);
    }
    card.appendChild(jsonDetails(job, '任务 job 原始 JSON（不含日志）'));
    host.appendChild(card);
    renderJobProgress(job);
    // controls
    var nonTerminal = ACTIVE_JOB_STATUSES.indexOf(job.status) >= 0;
    var pauseBtn = $('#btn-job-pause'); var resumeBtn = $('#btn-job-resume'); var cancelBtn = $('#btn-job-cancel');
    if (pauseBtn) pauseBtn.disabled = !(job.status === 'PENDING' || job.status === 'RUNNING' || job.status === 'PAUSED');
    if (resumeBtn) resumeBtn.disabled = !(job.status === 'PAUSED' || job.status === 'BLOCKED' || (job.status === 'PENDING' && job.held));
    if (cancelBtn) cancelBtn.disabled = !nonTerminal;
    if (Array.isArray(logs) && logs.length) {
      renderJobLogs(logs, true);
      var lastId = logs[logs.length - 1] && logs[logs.length - 1].id;
      state.jobLogsNext = (typeof lastId === 'number') ? lastId : (logs.length || 0);
    } else if (logs && Array.isArray(logs) && logs.length === 0 && state.jobLogsJobId === job.id) {
      var el = $('#job-logs');
      if (el && !state.jobLogsText) el.textContent = '（暂无日志）';
    }
  }

  async function fetchJobLogsPage() {
    var id = state.selectedJobId;
    if (!id || state.jobLogsJobId !== id) return;
    var data = await api('/api/jobs/' + encodeURIComponent(id) + '/logs?after=' + encodeURIComponent(String(state.jobLogsNext || 0)), { timeout: 15000 });
    var lines = data && Array.isArray(data.lines) ? data.lines : [];
    if (lines.length) {
      renderJobLogs(lines, false);
      var last = lines[lines.length - 1];
      if (last && typeof last.id === 'number') state.jobLogsNext = last.id;
      else if (typeof data.next === 'number') state.jobLogsNext = data.next;
      else state.jobLogsNext = (state.jobLogsNext || 0) + lines.length;
    } else if (data && typeof data.next === 'number' && data.next > (state.jobLogsNext || 0)) {
      state.jobLogsNext = data.next;
    }
  }

  async function refreshSelectedJob(includeLogs) {
    var id = state.selectedJobId;
    if (!id) return;
    var data = await api('/api/jobs/' + encodeURIComponent(id), { timeout: 15000 });
    var job = data && data.job ? data.job : data;
    if (!job || typeof job !== 'object') throw new ApiError('任务详情格式无法识别', { code: 'BAD_FORMAT' });
    if (includeLogs) state.jobLogsText = '';
    renderJobDetail(job, includeLogs ? (data.logs || []) : null);
    if (includeLogs && state.jobLogsJobId === id) {
      var logs = data.logs || [];
      if (!logs.length) { var el = $('#job-logs'); if (el) el.textContent = '（暂无日志）'; state.jobLogsNext = 0; }
    }
  }

  async function jobAction(action) {
    var id = state.selectedJobId;
    var msg = $('#job-control-msg');
    if (!id) { if (msg) msg.textContent = '请先在任务列表中选择一个任务。'; return; }
    if (msg) msg.textContent = '正在请求 ' + action + ' …';
    try {
      var data = await api('/api/jobs/' + encodeURIComponent(id) + '/' + action, { method: 'POST', body: {}, timeout: 20000 });
      if (!data || data.ok === false) {
        if (msg) msg.textContent = '操作失败：' + String((data && (data.error || data.status)) || '后端返回 ok=false');
        if (data && data.job) renderJobDetail(data.job, null);
        return;
      }
      var job = data.job || data;
      if (msg) msg.textContent = '已请求 ' + action + '：当前状态 ' + (job && job.status ? job.status : '未知');
      if (job && job.id) renderJobDetail(job, null);
      await fetchJobLogsPage();
      state.jobListTick = 0;
    } catch (err) {
      if (msg) msg.textContent = '操作失败：' + err.message;
    }
  }

  function stopJobsPolling() {
    if (state.jobPollTimer) { clearInterval(state.jobPollTimer); state.jobPollTimer = null; }
  }

  function startJobsPolling() {
    stopJobsPolling();
    state.jobPollTimer = setInterval(async function () {
      if (state.activePanel !== 'jobs') { stopJobsPolling(); return; }
      try {
        if (state.selectedJobId) {
          await refreshSelectedJob(false);
          await fetchJobLogsPage();
        }
        state.jobListTick = (state.jobListTick || 0) + 1;
        if (state.jobListTick >= 4) {
          state.jobListTick = 0;
          var data = await api('/api/jobs', { timeout: 15000 });
          var jobs = (data && Array.isArray(data.jobs)) ? data.jobs : [];
          state.jobs = jobs;
          renderJobsList(jobs);
        }
      } catch (err) {
        var msg = $('#job-control-msg');
        if (msg) msg.textContent = '轮询失败：' + clip(err && err.message ? err.message : String(err), 90);
      }
    }, 2500);
  }

  // ------------------------------------------------------------------
  // Panel switching & initialization
  // ------------------------------------------------------------------
  function panelExists(name) { return !!document.getElementById('panel-' + name); }

  function onPanelShow(name) {
    if (name === 'jobs') {
      stopJobsPolling();
      loadJobsList(true).then(function () { startJobsPolling(); }).catch(function (err) { showError($('#jobs-list'), err); });
    } else {
      stopJobsPolling();
    }
    if (name === 'femm' || name === 'maxwell' || name === 'plecs') {
      loadExisting(false);
    }
    if (name === 'cores' && !state.cores) {
      loadCores().catch(function (err) { showError($('#result-cores'), err); });
    }
    if (name === 'dataml') {
      if (!state.datasetsLoaded) loadDatasets().catch(function (err) { showError($('#result-datasets'), err); });
      if (!state.modelsLoaded) loadModels().catch(function (err) { showError($('#result-models'), err); });
    }
    if (name === 'literature') {
      if (!state.literatureLoaded) loadLiterature('').catch(function (err) { showError($('#result-literature'), err); });
      if (!state.benchmarksLoaded) loadBenchmarks().catch(function (err) { showError($('#result-benchmarks'), err); });
    }
    if (name === 'l4' && !state.l4TemplateLoaded) {
      loadL4Template().catch(function (err) { showError($('#result-l4-template'), err); });
    }
  }

  function switchPanel(name, updateHash) {
    if (!panelExists(name)) name = 'project';
    state.activePanel = name;
    $$('.nav-item').forEach(function (b) { b.classList.toggle('active', b.dataset.panel === name); });
    $$('.panel').forEach(function (p) { p.classList.toggle('hidden', p.id !== 'panel-' + name); });
    if (updateHash !== false) {
      try { history.replaceState(null, '', '#/' + name); } catch (e) { /* ignore */ }
    }
    onPanelShow(name);
  }

  function panelFromHash() {
    var m = /^#\/([a-z0-9_]+)$/i.exec(location.hash || '');
    return m && panelExists(m[1]) ? m[1] : null;
  }

  function quickRun(kind) {
    if (kind === 'theory') return runTheory();
    if (kind === 'winding') return runWinding();
    if (kind === 'geometry') return runGeometry();
    if (kind === 'vias') return runVias();
    if (kind === 'terminations') return runTerminations();
    if (kind === 'losses') return runLosses();
    if (kind === 'thermal') return runThermal();
    return Promise.resolve();
  }

  function bindEvents() {
    $$('.nav-item').forEach(function (btn) {
      btn.addEventListener('click', function () { switchPanel(btn.dataset.panel); });
    });
    window.addEventListener('hashchange', function () {
      var name = panelFromHash();
      if (name && name !== state.activePanel) switchPanel(name, false);
    });
    $$('#quick-actions [data-quick]').forEach(function (btn) {
      btn.addEventListener('click', async function () {
        var kind = btn.dataset.quick;
        var target = (kind === 'theory' || kind === 'losses' || kind === 'thermal') ? 'theory' : kind;
        switchPanel(target);
        btn.disabled = true; btn.classList.add('is-busy');
        try { await quickRun(kind); }
        catch (err) {
          var areaMap = { theory: '#result-theory', losses: '#result-losses', thermal: '#result-thermal', winding: '#result-winding', geometry: '#result-geometry', vias: '#result-vias', terminations: '#result-terminations' };
          var area = $(areaMap[kind] || '#result-project');
          showError(area, err);
        } finally { btn.disabled = false; btn.classList.remove('is-busy'); }
      });
    });

    bindClick('btn-reload-project', async function () {
      var ok = await loadProjectFromServer(false);
      var area = $('#result-project');
      clear(area);
      var card = h('div', { class: 'result-card' + (ok ? '' : ' warn-box') });
      card.appendChild(h('div', { class: 'error-title', text: ok ? '已重新加载项目' : '重新加载失败' }));
      card.appendChild(h('div', { class: 'error-detail', text: ok ? ('项目来源：' + state.projectSource + '；ID：' + (currentProject().id || '—')) : '无法从后端读取 /api/project，请检查后端服务。' }));
      area.appendChild(card);
      if (ok) { refreshHealth(); loadVersions(false); }
    }, 'result-project');
    bindClick('btn-save-project', saveProject, 'result-project');
    bindClick('btn-refresh-versions', function () { return loadVersions(true); }, 'version-changes');
    bindClick('btn-load-version', loadVersion, 'version-changes');
    $('#version-select').addEventListener('change', renderVersionChanges);
    bindClick('btn-design-all', runDesignAll, 'result-project');
    bindClick('btn-env-refresh', loadEnvironment, 'project-env');
    bindClick('btn-load-bootstrap', loadBootstrapSummary, 'project-env');

    bindClick('btn-cores', loadCores, 'result-cores');
    var coresQ = $('#cores-q');
    if (coresQ) coresQ.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); var b = $('#btn-cores'); if (b) b.click(); } });

    bindClick('btn-winding', runWinding, 'result-winding');
    bindClick('btn-geometry', runGeometry, 'result-geometry');
    bindClick('btn-geometry-preview', async function () {
      if (state.applied || state.projectDirty) await runGeometry();
      else await loadServerGeometryPreviews(true);
    }, 'result-geometry');
    bindClick('btn-vias', runVias, 'result-vias');
    bindClick('btn-terminations', runTerminations, 'result-terminations');
    bindClick('btn-theory', runTheory, 'result-theory');
    bindClick('btn-losses', runLosses, 'result-losses');
    bindClick('btn-thermal', runThermal, 'result-thermal');
    bindClick('btn-theory-all', runTheoryAll, 'result-theory');

    bindClick('btn-femm-refresh', async function () { await loadExisting(true); }, 'result-femm');
    bindClick('btn-maxwell-refresh', async function () { await loadExisting(true); }, 'result-maxwell');
    bindClick('btn-plecs-refresh', async function () { await loadExisting(true); }, 'result-plecs');
    bindClick('btn-femm-submit', async function () { await submitSolverJob('femm', 'femm_sweep'); }, 'result-femm');
    bindClick('btn-maxwell-submit', async function () { await submitSolverJob('maxwell', 'maxwell_case'); }, 'result-maxwell');
    bindClick('btn-plecs-submit', async function () { await submitSolverJob('plecs', 'plecs_window'); }, 'result-plecs');

    bindClick('btn-optimize', function () { return runOptimize(false); }, 'result-optimize');
    bindClick('btn-auto-design', function () { return runOptimize(true); }, 'result-optimize');
    bindClick('btn-auto-optimize', function () { return runOptimize(true); }, 'result-optimize');

    bindClick('btn-datasets', loadDatasets, 'result-datasets');
    bindClick('btn-models', loadModels, 'result-models');
    bindClick('btn-train', trainModel, 'result-train');

    bindClick('btn-lit-search', async function () { await loadLiterature(($('#lit-q') && $('#lit-q').value ? $('#lit-q').value.trim() : '')); }, 'result-literature');
    var litQ = $('#lit-q');
    if (litQ) litQ.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); var b = $('#btn-lit-search'); if (b) b.click(); } });
    bindClick('btn-benchmarks', loadBenchmarks, 'result-benchmarks');

    bindClick('btn-l4-template', loadL4Template, 'result-l4-template');
    bindClick('btn-l4-import', importL4, 'result-l4-import');

    bindClick('btn-export-report', exportReport, 'result-report');
    bindClick('btn-export-kicad', exportKicad, 'result-kicad');

    bindClick('btn-jobs-refresh', async function () { await loadJobsList(true); }, 'jobs-list');
    bindClick('btn-job-pause', async function () { await jobAction('pause'); });
    bindClick('btn-job-resume', async function () { await jobAction('resume'); });
    bindClick('btn-job-cancel', async function () { await jobAction('cancel'); });
    bindClick('btn-job-refresh', async function () {
      if (!state.selectedJobId) { var msg = $('#job-control-msg'); if (msg) msg.textContent = '请先选择一个任务。'; return; }
      await refreshSelectedJob(true);
      await fetchJobLogsPage();
    });
  }

  async function init() {
    refreshHealth();
    var hashPanel = panelFromHash();
    await loadProjectFromServer(true);
    bindEvents();
    loadVersions(false);
    if (hashPanel && hashPanel !== 'project') switchPanel(hashPanel, false);
    else switchPanel('project', false);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { init().catch(function (err) { showBanner('初始化失败：' + (err && err.message ? err.message : err), 'bad'); }); });
  else init().catch(function (err) { showBanner('初始化失败：' + (err && err.message ? err.message : err), 'bad'); });
})();
