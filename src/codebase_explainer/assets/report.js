/* Codebase Explainer report: theme, citations, copy, search, file jump and the module map. */
(function () {
  'use strict';

  var DATA = {};
  try {
    DATA = JSON.parse(document.getElementById('report-data').textContent || '{}');
  } catch (e) {
    DATA = {};
  }

  var reduceMotion = false;
  try {
    reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch (e) {}

  function $(selector, root) { return (root || document).querySelector(selector); }
  function $$(selector, root) { return Array.prototype.slice.call((root || document).querySelectorAll(selector)); }
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  function scrollBehavior() { return reduceMotion ? 'auto' : 'smooth'; }
  function flash(node) {
    if (!node) return;
    node.classList.remove('flash');
    void node.offsetWidth;
    node.classList.add('flash');
  }

  /* ------------------------------------------------------------------ theme */

  var themeRoot = document.documentElement;
  var themeBtn = $('#theme-toggle');
  function applyTheme(theme) {
    themeRoot.setAttribute('data-theme', theme === 'dark' ? 'dark' : 'light');
    if (themeBtn) {
      themeBtn.setAttribute('aria-label', theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme');
    }
  }
  applyTheme(themeRoot.getAttribute('data-theme') || 'light');
  if (themeBtn) {
    themeBtn.addEventListener('click', function () {
      var next = themeRoot.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      try { localStorage.setItem('cbx-theme', next); } catch (e) {}
      applyTheme(next);
    });
  }

  /* ------------------------------------------------------------------ citations */

  var citeDialog = $('#cite-dialog');
  function openCitation(button) {
    if (!citeDialog) return;
    var file = button.getAttribute('data-file') || '';
    var start = button.getAttribute('data-start') || '';
    var end = button.getAttribute('data-end') || start;
    var label = file + ':' + (String(start) === String(end) ? start : start + '-' + end);
    $('#cite-title').textContent = label;
    $('#cite-code').textContent = button.getAttribute('data-excerpt') || '(no excerpt available)';
    $('#cite-context').textContent = 'Inclusive lines ' + start + '–' + end + ' of the analysed checkout. Long lines are shortened in this preview.';
    if (typeof citeDialog.showModal === 'function') {
      if (!citeDialog.open) citeDialog.showModal();
    } else {
      citeDialog.setAttribute('open', '');
    }
  }
  function closeCitation() {
    if (!citeDialog) return;
    if (typeof citeDialog.close === 'function' && citeDialog.open) citeDialog.close();
    else citeDialog.removeAttribute('open');
  }
  document.addEventListener('click', function (event) {
    var button = event.target.closest ? event.target.closest('.cite') : null;
    if (button) {
      event.preventDefault();
      openCitation(button);
    }
  });
  if (citeDialog) {
    var citeClose = $('#cite-close');
    if (citeClose) citeClose.addEventListener('click', closeCitation);
    citeDialog.addEventListener('click', function (event) {
      if (event.target === citeDialog) closeCitation();
    });
    citeDialog.addEventListener('cancel', function () { citeDialog.removeAttribute('open'); });
  }

  /* ------------------------------------------------------------------ copy buttons */

  function fallbackCopy(text) {
    var area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.top = '-1000px';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(area);
    return ok;
  }
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).then(function () { return true; }).catch(function () { return fallbackCopy(text); });
    }
    return Promise.resolve(fallbackCopy(text));
  }
  document.addEventListener('click', function (event) {
    var button = event.target.closest ? event.target.closest('.copy-btn') : null;
    if (!button) return;
    var original = button.getAttribute('data-label') || button.textContent;
    button.setAttribute('data-label', original);
    copyText(button.getAttribute('data-copy') || '').then(function (ok) {
      button.textContent = ok ? 'Copied' : 'Select and copy';
      button.classList.toggle('is-copied', ok);
      window.setTimeout(function () {
        button.textContent = original;
        button.classList.remove('is-copied');
      }, 1600);
    });
  });

  /* ------------------------------------------------------------------ contents menu */

  $$('.toc-panel a').forEach(function (link) {
    link.addEventListener('click', function () {
      var details = link.closest('details');
      if (details) details.open = false;
    });
  });
  document.addEventListener('click', function (event) {
    var details = $('.toc');
    if (details && details.open && !details.contains(event.target)) details.open = false;
  });

  /* ------------------------------------------------------------------ file index jumps */

  var fileRows = {};
  $$('[data-file-path]').forEach(function (row) { fileRows[row.getAttribute('data-file-path')] = row; });
  function jumpToFile(path) {
    var row = fileRows[path];
    if (!row) return false;
    row.scrollIntoView({ behavior: scrollBehavior(), block: 'center' });
    flash(row);
    return true;
  }
  document.addEventListener('click', function (event) {
    var button = event.target.closest ? event.target.closest('[data-jump-file]') : null;
    if (!button) return;
    if (jumpToFile(button.getAttribute('data-jump-file') || '')) event.preventDefault();
  });
  $$('[data-jump-file]').forEach(function (button) {
    if (!fileRows[button.getAttribute('data-jump-file')]) {
      button.disabled = true;
      button.title = 'This path is outside the analysed file index; its source citation may still be available in the text.';
    }
  });

  /* ------------------------------------------------------------------ graph (declared early for search) */

  var selectModule = function () {};
  var moduleById = {};
  var modules = (DATA.modules || []).slice();
  modules.forEach(function (module) { moduleById[module.id] = module; });

  /* ------------------------------------------------------------------ search */

  var searchInput = $('#search');
  var resultsBox = $('#search-results');
  var searchItems = [];
  var activeResult = -1;
  var currentResults = [];

  function compact(value) { return String(value === undefined || value === null ? '' : value).replace(/\s+/g, ' ').trim(); }
  function snippet(text, tokens) {
    text = compact(text);
    if (text.length <= 150) return text;
    var lower = text.toLowerCase();
    var at = -1;
    for (var i = 0; i < tokens.length; i++) {
      var found = lower.indexOf(tokens[i]);
      if (found !== -1 && (at === -1 || found < at)) at = found;
    }
    var start = Math.max(0, at - 48);
    var end = Math.min(text.length, start + 150);
    return (start > 0 ? '…' : '') + text.slice(start, end) + (end < text.length ? '…' : '');
  }
  function buildSearchIndex() {
    var narrative = DATA.narrative || {};
    var files = (DATA.repository && DATA.repository.files) || [];
    var byPath = {};
    files.forEach(function (file) { byPath[file.path] = file; });
    function add(type, title, sub, text, target, value) {
      text = compact(text);
      if (!title || !text) return;
      searchItems.push({
        type: type, title: compact(title), sub: compact(sub), text: text, target: target, value: value,
        haystack: (title + ' ' + sub + ' ' + text).toLowerCase(),
        titleLower: compact(title).toLowerCase()
      });
    }
    function addClaimText(claim) { return claim && claim.text ? claim.text : ''; }

    modules.forEach(function (module) {
      var summary = module.summary || {};
      var parts = [addClaimText(summary.purpose)];
      (summary.responsibilities || []).forEach(function (claim) { parts.push(addClaimText(claim)); });
      (summary.key_files || []).forEach(function (path) {
        var file = byPath[path];
        if (file && file.summary) parts.push(path + ': ' + addClaimText(file.summary.purpose));
      });
      if (module.group) parts.push('group ' + module.group);
      add('Module', module.name, module.group || 'single package', parts.join(' '), 'module', module.id);
    });

    files.forEach(function (file) {
      if (!file.summary) return;
      var summary = file.summary;
      var parts = [addClaimText(summary.purpose)];
      (summary.key_points || []).forEach(function (claim) { parts.push(addClaimText(claim)); });
      add('File', file.path, file.language + ' · rank ' + file.rank + (file.is_entry_point ? ' · entry point' : '') + (file.is_test ? ' · test' : ''), parts.join(' '), 'file', file.path);
    });

    var overviewParts = [addClaimText(narrative.overview)];
    (narrative.audience || []).forEach(function (claim) { overviewParts.push(addClaimText(claim)); });
    (narrative.tech_stack || []).forEach(function (claim) { overviewParts.push(addClaimText(claim)); });
    add('Section', 'Overview: what this project is', 'who it is for and the tech stack', overviewParts.join(' '), 'section', '#overview');

    (narrative.start_here || []).forEach(function (item) {
      add('Start here', item.file, 'reading order #' + item.order, addClaimText(item.why), 'file', item.file);
    });
    (narrative.glossary || []).forEach(function (entry) {
      add('Glossary', entry.term, 'project term', addClaimText(entry.definition), 'section', '#glossary');
    });
    (narrative.data_flow || []).forEach(function (flow) {
      var flowParts = [addClaimText(flow.summary)];
      (flow.steps || []).forEach(function (step) { flowParts.push(step.file ? step.file + ': ' + step.text : step.text); });
      add('Flow', flow.title || 'Data flow', 'traced request or command', flowParts.join(' '), 'section', '#data-flow');
    });
    (narrative.where_to_add || []).forEach(function (entry) {
      add('Add X', entry.task, entry.where || 'extension point', addClaimText(entry.how), 'section', '#extend');
    });
    var runbook = DATA.runbook || {};
    ['install', 'run', 'build', 'test'].forEach(function (key) {
      (runbook[key] || []).forEach(function (claim) {
        add('Command', claim.text, key + ' command', 'Runbook command from the repository: ' + claim.text + ' (' + key + ')', 'section', '#runbook-' + key);
      });
    });
    searchItems.sort(function (a, b) { return a.title.localeCompare(b.title); });
  }

  function closeResults() {
    if (!resultsBox) return;
    resultsBox.hidden = true;
    resultsBox.innerHTML = '';
    searchInput.setAttribute('aria-expanded', 'false');
    searchInput.removeAttribute('aria-activedescendant');
    activeResult = -1;
    currentResults = [];
  }

  function setActive(index) {
    var options = $$('.search-result', resultsBox);
    if (!options.length) return;
    activeResult = (index + options.length) % options.length;
    options.forEach(function (option, i) {
      option.classList.toggle('is-active', i === activeResult);
      option.setAttribute('aria-selected', i === activeResult ? 'true' : 'false');
    });
    var active = options[activeResult];
    if (active) {
      searchInput.setAttribute('aria-activedescendant', active.id);
      active.scrollIntoView({ block: 'nearest' });
    }
  }

  function runSearch() {
    if (!searchInput || !resultsBox) return;
    var query = searchInput.value.trim();
    if (!query) { closeResults(); return; }
    var tokens = query.toLowerCase().split(/\s+/).filter(Boolean);
    var matches = [];
    searchItems.forEach(function (item) {
      var ok = true;
      for (var i = 0; i < tokens.length; i++) {
        if (item.haystack.indexOf(tokens[i]) === -1) { ok = false; break; }
      }
      if (!ok) return;
      var score = 0;
      if (item.titleLower === query.toLowerCase()) score += 100;
      else if (item.titleLower.indexOf(query.toLowerCase()) === 0) score += 60;
      else if (item.titleLower.indexOf(tokens[0]) !== -1) score += 30;
      if (item.sub.toLowerCase().indexOf(tokens[0]) !== -1) score += 10;
      if (item.type === 'Module') score += 6;
      if (item.type === 'Start here') score += 5;
      score -= Math.min(item.title.length, 80) / 80;
      matches.push({ item: item, score: score });
    });
    matches.sort(function (a, b) { return b.score - a.score || a.item.title.localeCompare(b.item.title); });
    currentResults = matches.slice(0, 14).map(function (match) { return match.item; });

    resultsBox.innerHTML = '';
    resultsBox.hidden = false;
    searchInput.setAttribute('aria-expanded', 'true');
    activeResult = -1;
    if (!currentResults.length) {
      resultsBox.appendChild(el('p', 'result-empty', 'No summary mentions “' + query + '”. Try a shorter word, a file name, or a symbol from the code.'));
      searchInput.removeAttribute('aria-activedescendant');
      return;
    }
    var count = el('p', 'search-count', currentResults.length + (matches.length > currentResults.length ? ' of ' + matches.length : '') + ' match' + (matches.length === 1 ? '' : 'es') + ' · use ↑ ↓ and Enter');
    resultsBox.appendChild(count);
    currentResults.forEach(function (item, index) {
      var button = el('button', 'search-result');
      button.type = 'button';
      button.id = 'search-opt-' + index;
      button.setAttribute('role', 'option');
      button.setAttribute('aria-selected', 'false');
      button.setAttribute('data-index', String(index));
      var top = el('span', 'result-top');
      top.appendChild(el('span', 'result-type', item.type));
      top.appendChild(el('span', 'result-title', item.title));
      button.appendChild(top);
      if (item.sub) button.appendChild(el('span', 'result-snippet', item.sub));
      button.appendChild(el('span', 'result-snippet', snippet(item.text, tokens)));
      resultsBox.appendChild(button);
    });
  }

  function openResult(item) {
    if (!item) return;
    closeResults();
    if (item.target === 'module') {
      var mobile = window.innerWidth <= 1020;
      if (mobile) {
        selectModule(item.value, { scrollPanel: true });
      } else {
        selectModule(item.value, { scrollPanel: false });
        var mapSection = $('#map');
        if (mapSection) mapSection.scrollIntoView({ behavior: scrollBehavior(), block: 'start' });
      }
      return;
    }
    if (item.target === 'file') {
      jumpToFile(item.value);
      return;
    }
    var element = item.value ? $(item.value) : null;
    if (element) {
      element.scrollIntoView({ behavior: scrollBehavior(), block: 'start' });
      flash(element);
    }
  }

  if (searchInput && resultsBox) {
    buildSearchIndex();
    searchInput.addEventListener('input', runSearch);
    searchInput.addEventListener('focus', function () { if (searchInput.value.trim()) runSearch(); });
    searchInput.addEventListener('keydown', function (event) {
      if (event.key === 'ArrowDown') {
        if (!currentResults.length) return;
        event.preventDefault();
        if (resultsBox.hidden) runSearch();
        setActive(activeResult + 1);
      } else if (event.key === 'ArrowUp') {
        if (!currentResults.length) return;
        event.preventDefault();
        setActive(activeResult - 1);
      } else if (event.key === 'Enter') {
        if (!resultsBox.hidden && currentResults.length) {
          event.preventDefault();
          openResult(currentResults[activeResult >= 0 ? activeResult : 0]);
        }
      } else if (event.key === 'Escape') {
        closeResults();
        searchInput.blur();
      }
    });
    resultsBox.addEventListener('click', function (event) {
      var option = event.target.closest ? event.target.closest('.search-result') : null;
      if (!option) return;
      var index = parseInt(option.getAttribute('data-index'), 10);
      if (!isNaN(index)) openResult(currentResults[index]);
    });
    resultsBox.addEventListener('mousemove', function (event) {
      var option = event.target.closest ? event.target.closest('.search-result') : null;
      if (!option) return;
      var index = parseInt(option.getAttribute('data-index'), 10);
      if (!isNaN(index) && index !== activeResult) setActive(index);
    });
    document.addEventListener('click', function (event) {
      if (resultsBox.hidden) return;
      if (!resultsBox.contains(event.target) && event.target !== searchInput) closeResults();
    });
    document.addEventListener('keydown', function (event) {
      var tag = (event.target && event.target.tagName || '').toLowerCase();
      var typing = tag === 'input' || tag === 'textarea' || tag === 'select' || (event.target && event.target.isContentEditable);
      if (event.key === '/' && !typing && !event.metaKey && !event.ctrlKey && !event.altKey) {
        event.preventDefault();
        searchInput.focus();
        searchInput.select();
      }
    });
  }

  /* ------------------------------------------------------------------ graph */

  (function initGraph() {
    var svg = $('#module-graph');
    var stage = $('#graph-stage');
    var panel = $('#module-panel');
    var legend = $('#graph-legend');
    var empty = $('#graph-empty');
    var hint = $('#graph-hint');
    if (!svg || !stage || !panel) return;

    if (!modules.length) {
      svg.style.display = 'none';
      if (empty) empty.hidden = false;
      if (hint) hint.hidden = true;
      var legendEmpty = legend;
      if (legendEmpty) legendEmpty.textContent = '';
      selectModule = function () {};
      return;
    }

    var NS = 'http://www.w3.org/2000/svg';
    var NODE_W = 184, NODE_H = 62, COL_GAP = 78, ROW_GAP = 22, PAD = 34;
    var MIN_K = 0.2, MAX_K = 3.5;
    var groups = [];
    modules.forEach(function (module) {
      var group = module.group || '';
      if (groups.indexOf(group) === -1) groups.push(group);
    });
    var groupIndex = {};
    groups.forEach(function (group, index) { groupIndex[group] = index; });

    function colorVar(module) { return 'var(--group-' + (groupIndex[module.group || ''] % 8) + ')'; }
    function truncate(text, max) {
      var chars = Array.from ? Array.from(String(text)) : String(text).split('');
      return chars.length > max ? chars.slice(0, max - 1).join('') + '…' : chars.join('');
    }

    // Legend.
    if (legend) {
      if (groups.length === 1 && !groups[0]) {
        legend.appendChild(el('span', 'legend-item', modules.length + ' modules'));
      } else {
        groups.forEach(function (group, index) {
          var item = el('span', 'legend-item');
          var dot = el('span', 'legend-dot');
          dot.style.background = 'var(--group-' + (index % 8) + ')';
          item.appendChild(dot);
          item.appendChild(document.createTextNode(group || 'single package'));
          legend.appendChild(item);
        });
      }
    }

    // Dependencies between existing modules.
    var outgoing = {}, incoming = {};
    modules.forEach(function (module) { outgoing[module.id] = []; incoming[module.id] = []; });
    var flatEdges = [];
    modules.forEach(function (module) {
      var deps = module.depends_on || {};
      Object.keys(deps).forEach(function (targetId) {
        if (!moduleById[targetId] || targetId === module.id) return;
        var weight = Number(deps[targetId]) || 1;
        outgoing[module.id].push({ id: targetId, weight: weight });
        incoming[targetId].push({ id: module.id, weight: weight });
        flatEdges.push({ source: module.id, target: targetId, weight: weight });
      });
    });

    // Layout: layered by import depth, or a grid when there are no edges.
    var positions = {};
    var width = 0, height = 0;
    if (!flatEdges.length) {
      var cols = Math.max(1, Math.ceil(Math.sqrt(modules.length * 1.6)));
      var rows = Math.ceil(modules.length / cols);
      width = PAD * 2 + cols * NODE_W + (cols - 1) * COL_GAP;
      height = PAD * 2 + rows * NODE_H + (rows - 1) * ROW_GAP;
      modules.forEach(function (module, index) {
        var column = index % cols, row = Math.floor(index / cols);
        positions[module.id] = { x: PAD + column * (NODE_W + COL_GAP), y: PAD + row * (NODE_H + ROW_GAP) };
      });
    } else {
      var level = {};
      var byScore = modules.slice().sort(function (a, b) { return (b.score || 0) - (a.score || 0) || a.id.localeCompare(b.id); });
      function bfs(seedId, startLevel) {
        level[seedId] = startLevel;
        var queue = [seedId];
        while (queue.length) {
          var current = queue.shift();
          outgoing[current].forEach(function (edge) {
            if (level[edge.id] === undefined) {
              level[edge.id] = level[current] + 1;
              queue.push(edge.id);
            }
          });
        }
      }
      byScore.forEach(function (module) {
        if (incoming[module.id].length === 0 && level[module.id] === undefined) bfs(module.id, 0);
      });
      var nextSeedLevel = 0;
      byScore.forEach(function (module) {
        if (level[module.id] === undefined) {
          // A cycle or component with no root: seed it in its own column block.
          bfs(module.id, nextSeedLevel);
          var reach = 0;
          modules.forEach(function (m) { if (level[m.id] !== undefined) reach = Math.max(reach, level[m.id]); });
          nextSeedLevel = reach + 1;
        }
      });
      var columns = {};
      var maxLevel = 0;
      modules.forEach(function (module) {
        var lv = level[module.id] || 0;
        maxLevel = Math.max(maxLevel, lv);
        (columns[lv] = columns[lv] || []).push(module);
      });
      var maxRows = 0;
      Object.keys(columns).forEach(function (key) {
        columns[key].sort(function (a, b) {
          var ga = groupIndex[a.group || ''], gb = groupIndex[b.group || ''];
          return ga - gb || (b.score || 0) - (a.score || 0) || a.id.localeCompare(b.id);
        });
        maxRows = Math.max(maxRows, columns[key].length);
      });
      var usable = [];
      for (var lvIndex = 0; lvIndex <= maxLevel; lvIndex++) { if (columns[lvIndex]) usable.push(lvIndex); }
      var colIndex = {};
      usable.forEach(function (lv, index) { colIndex[lv] = index; });
      width = PAD * 2 + usable.length * NODE_W + (usable.length - 1) * COL_GAP;
      height = PAD * 2 + maxRows * NODE_H + (maxRows - 1) * ROW_GAP;
      usable.forEach(function (lv) {
        var column = columns[lv];
        var totalHeight = column.length * NODE_H + (column.length - 1) * ROW_GAP;
        var yStart = PAD + (height - PAD * 2 - totalHeight) / 2;
        column.forEach(function (module, row) {
          positions[module.id] = { x: PAD + colIndex[lv] * (NODE_W + COL_GAP), y: yStart + row * (NODE_H + ROW_GAP) };
        });
      });
    }

    function svgNode(tag, attrs) {
      var node = document.createElementNS(NS, tag);
      if (attrs) Object.keys(attrs).forEach(function (key) { node.setAttribute(key, attrs[key]); });
      return node;
    }

    svg.innerHTML = '';
    svg.setAttribute('viewBox', '0 0 ' + Math.max(1, stage.clientWidth || 800) + ' ' + Math.max(1, stage.clientHeight || 480));
    var defs = svgNode('defs');
    ['arrow', 'arrow-active'].forEach(function (id) {
      var marker = svgNode('marker', { id: id, viewBox: '0 0 10 10', refX: '8.6', refY: '5', markerWidth: '7', markerHeight: '7', orient: 'auto-start-reverse' });
      var path = svgNode('path', { d: 'M0 0 L10 5 L0 10 z', 'class': 'edge-arrow' + (id === 'arrow-active' ? ' is-active' : '') });
      marker.appendChild(path);
      defs.appendChild(marker);
    });
    svg.appendChild(defs);

    var viewport = svgNode('g', { id: 'graph-viewport' });
    svg.appendChild(viewport);
    var edgeLayer = svgNode('g', { 'class': 'edges' });
    viewport.appendChild(edgeLayer);
    var nodeLayer = svgNode('g', { 'class': 'nodes' });
    viewport.appendChild(nodeLayer);

    var edgeEls = {};
    flatEdges.forEach(function (edge) {
      var a = positions[edge.source], b = positions[edge.target];
      if (!a || !b) return;
      var d;
      if (b.x >= a.x + NODE_W) {
        var sx = a.x + NODE_W, sy = a.y + NODE_H / 2, tx = b.x - 2, ty = b.y + NODE_H / 2;
        var dx = Math.max(26, (tx - sx) * 0.48);
        d = 'M ' + sx + ' ' + sy + ' C ' + (sx + dx) + ' ' + sy + ', ' + (tx - dx) + ' ' + ty + ', ' + tx + ' ' + ty;
      } else {
        // Back edge (cycle): leave from the bottom and enter the target from below.
        var sx2 = a.x + NODE_W / 2, sy2 = a.y + NODE_H;
        var tx2 = b.x + NODE_W / 2, ty2 = b.y + NODE_H + 2;
        var dip = 46 + Math.min(Math.abs(a.y - b.y), 140) * 0.12;
        d = 'M ' + sx2 + ' ' + sy2 + ' C ' + sx2 + ' ' + (sy2 + dip) + ', ' + tx2 + ' ' + (ty2 + dip) + ', ' + tx2 + ' ' + ty2;
      }
      var strokeWidth = 1.1 + Math.min(2.4, Math.log(edge.weight + 1) * 0.85);
      var path = svgNode('path', {
        d: d, 'class': 'edge', 'data-source': edge.source, 'data-target': edge.target,
        'stroke-width': strokeWidth.toFixed(2), 'marker-end': 'url(#arrow)'
      });
      edgeLayer.appendChild(path);
      edgeEls[edge.source + '->' + edge.target] = path;
    });

    var nodeEls = {};
    modules.forEach(function (module) {
      var pos = positions[module.id];
      if (!pos) return;
      var g = svgNode('g', {
        'class': 'node', 'data-id': module.id, tabindex: '0', role: 'button',
        'aria-label': 'Module ' + module.name + ', ' + module.files.length + ' files. Select to read its field note.',
        transform: 'translate(' + pos.x + ' ' + pos.y + ')'
      });
      var box = svgNode('rect', { 'class': 'node-box', x: '0', y: '0', width: NODE_W, height: NODE_H, rx: '11' });
      g.appendChild(box);
      var strip = svgNode('rect', { x: '1', y: '10', width: '4.5', height: NODE_H - 20, rx: '2.2', fill: colorVar(module) });
      g.appendChild(strip);
      var label = svgNode('text', { 'class': 'node-label', x: '16', y: '26' });
      label.textContent = truncate(module.name, 23);
      g.appendChild(label);
      var subText = module.files.length + ' file' + (module.files.length === 1 ? '' : 's');
      if (groups.length > 1 && module.group) subText += ' · ' + module.group;
      var sub = svgNode('text', { 'class': 'node-sub', x: '16', y: '44' });
      sub.textContent = truncate(subText, 30);
      g.appendChild(sub);
      var title = svgNode('title');
      title.textContent = module.name + ' — ' + module.files.length + ' files';
      g.appendChild(title);
      nodeLayer.appendChild(g);
      nodeEls[module.id] = g;
    });

    // Pan / zoom state.
    var tx = 0, ty = 0, k = 1;
    var selectedId = null;
    var userAdjusted = false;
    function clamp(value, low, high) { return Math.max(low, Math.min(high, value)); }
    function apply() { viewport.setAttribute('transform', 'translate(' + tx.toFixed(2) + ' ' + ty.toFixed(2) + ') scale(' + k.toFixed(4) + ')'); }
    function fit() {
      var w = stage.clientWidth || 800, h = stage.clientHeight || 480;
      k = clamp(Math.min((w - 28) / width, (h - 28) / height, 1.35), MIN_K, 1.35);
      tx = (w - width * k) / 2;
      ty = Math.max(8, (h - height * k) / 2);
      userAdjusted = false;
      apply();
    }
    function zoomAt(px, py, factor) {
      var nextK = clamp(k * factor, MIN_K, MAX_K);
      if (nextK === k) return;
      tx = px - (px - tx) * (nextK / k);
      ty = py - (py - ty) * (nextK / k);
      k = nextK;
      userAdjusted = true;
      apply();
    }

    // Pointer drag and two-finger pinch.
    var pointers = {};
    var drag = null;
    var pinch = null;
    var moved = false;
    var suppressClick = false;
    function pointerList() { return Object.keys(pointers).map(function (id) { return pointers[id]; }); }
    function distance(a, b) { return Math.sqrt(Math.pow(a.x - b.x, 2) + Math.pow(a.y - b.y, 2)); }
    function midpoint(a, b) { return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }; }
    function startPinch() {
      var pts = pointerList();
      if (pts.length < 2) return;
      var a = pts[0], b = pts[1], c = midpoint(a, b);
      pinch = { dist: Math.max(1, distance(a, b)), k: k, tx: tx, ty: ty, cx: c.x, cy: c.y };
      drag = null;
    }
    stage.addEventListener('pointerdown', function (event) {
      if (event.pointerType === 'mouse' && event.button !== 0) return;
      pointers[event.pointerId] = { x: event.clientX, y: event.clientY };
      try { stage.setPointerCapture(event.pointerId); } catch (e) {}
      if (Object.keys(pointers).length === 1) {
        moved = false;
        drag = { id: event.pointerId, x: event.clientX, y: event.clientY, tx: tx, ty: ty };
      } else {
        startPinch();
      }
    });
    stage.addEventListener('pointermove', function (event) {
      if (!pointers[event.pointerId]) return;
      pointers[event.pointerId] = { x: event.clientX, y: event.clientY };
      if (pinch && Object.keys(pointers).length >= 2) {
        var pts = pointerList(), p1 = pts[0], p2 = pts[1];
        var factor = distance(p1, p2) / pinch.dist;
        var nextK = clamp(pinch.k * factor, MIN_K, MAX_K);
        var center = midpoint(p1, p2);
        tx = center.x - (pinch.cx - pinch.tx) * (nextK / pinch.k);
        ty = center.y - (pinch.cy - pinch.ty) * (nextK / pinch.k);
        k = nextK;
        moved = true;
        userAdjusted = true;
        stage.classList.add('is-dragging');
        apply();
        return;
      }
      if (!drag || drag.id !== event.pointerId) return;
      var dx = event.clientX - drag.x, dy = event.clientY - drag.y;
      if (!moved && Math.abs(dx) + Math.abs(dy) > 4) moved = true;
      if (moved) {
        stage.classList.add('is-dragging');
        tx = drag.tx + dx;
        ty = drag.ty + dy;
        userAdjusted = true;
        apply();
      }
    });
    function endPointer(event) {
      if (!pointers[event.pointerId]) return;
      delete pointers[event.pointerId];
      try { stage.releasePointerCapture(event.pointerId); } catch (e) {}
      if (Object.keys(pointers).length < 2) pinch = null;
      if (Object.keys(pointers).length === 0) {
        if (moved) {
          suppressClick = true;
          window.setTimeout(function () { suppressClick = false; }, 80);
        }
        drag = null;
        stage.classList.remove('is-dragging');
      } else if (Object.keys(pointers).length === 1) {
        var rest = pointerList()[0];
        drag = { id: event.pointerId, x: rest.x, y: rest.y, tx: tx, ty: ty };
      }
    }
    stage.addEventListener('pointerup', endPointer);
    stage.addEventListener('pointercancel', endPointer);
    stage.addEventListener('wheel', function (event) {
      event.preventDefault();
      var rect = stage.getBoundingClientRect();
      // Trackpad pinch arrives as ctrl+wheel with small deltas.
      var intensity = event.ctrlKey ? 0.01 : 0.0013;
      zoomAt(event.clientX - rect.left, event.clientY - rect.top, Math.exp(-event.deltaY * intensity));
    }, { passive: false });

    nodeLayer.addEventListener('click', function (event) {
      if (suppressClick) return;
      var node = event.target.closest ? event.target.closest('.node') : null;
      if (node) selectModule(node.getAttribute('data-id'), { scrollPanel: window.innerWidth <= 1020 });
    });
    nodeLayer.addEventListener('keydown', function (event) {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      var node = event.target.closest ? event.target.closest('.node') : null;
      if (!node) return;
      event.preventDefault();
      selectModule(node.getAttribute('data-id'), { scrollPanel: window.innerWidth <= 1020 });
    });

    var zoomIn = $('#zoom-in'), zoomOut = $('#zoom-out'), zoomFit = $('#zoom-fit');
    if (zoomIn) zoomIn.addEventListener('click', function () { zoomAt(stage.clientWidth / 2, stage.clientHeight / 2, 1.25); });
    if (zoomOut) zoomOut.addEventListener('click', function () { zoomAt(stage.clientWidth / 2, stage.clientHeight / 2, 1 / 1.25); });
    if (zoomFit) zoomFit.addEventListener('click', fit);
    svg.addEventListener('keydown', function (event) {
      if (event.key === '+' || event.key === '=') { event.preventDefault(); zoomAt(stage.clientWidth / 2, stage.clientHeight / 2, 1.2); }
      else if (event.key === '-') { event.preventDefault(); zoomAt(stage.clientWidth / 2, stage.clientHeight / 2, 1 / 1.2); }
      else if (event.key === '0') { event.preventDefault(); fit(); }
    });

    /* ---- field note panel ---- */

    function citationButton(citation) {
      var button = el('button', 'cite');
      button.type = 'button';
      var start = citation.start_line, end = citation.end_line;
      var label = citation.file + ':' + (start === end ? start : start + '-' + end);
      button.setAttribute('data-file', citation.file);
      button.setAttribute('data-start', String(start));
      button.setAttribute('data-end', String(end));
      button.setAttribute('data-excerpt', citation.excerpt || '');
      button.setAttribute('aria-label', 'Show source excerpt from ' + label);
      button.textContent = label;
      return button;
    }
    function claimElement(claim, className) {
      var p = el('p', 'claim' + (className ? ' ' + className : ''));
      if (!claim || !claim.text) {
        p.classList.add('claim-missing');
        p.textContent = 'No verified statement was kept for this item.';
        return p;
      }
      p.appendChild(document.createTextNode(claim.text));
      if (claim.status === 'uncertain') {
        var flag = el('span', 'flag', 'Uncertain');
        if (claim.note) flag.title = claim.note;
        p.appendChild(flag);
        if (claim.note) {
          p.appendChild(document.createTextNode(' '));
          p.appendChild(el('span', 'claim-note', 'Verifier: ' + claim.note));
        }
      }
      var cites = el('span', 'cites');
      (claim.citations || []).forEach(function (citation) { cites.appendChild(citationButton(citation)); });
      if (cites.childNodes.length) p.appendChild(cites);
      return p;
    }
    function fileByPath(path) {
      var files = (DATA.repository && DATA.repository.files) || [];
      for (var i = 0; i < files.length; i++) if (files[i].path === path) return files[i];
      return null;
    }
    function renderPanel(module) {
      panel.innerHTML = '';
      panel.appendChild(el('p', 'panel-kicker', 'Field note'));
      panel.appendChild(el('p', 'panel-group', module.group || 'single package'));
      panel.appendChild(el('h3', 'panel-title', module.name));
      var meta = el('div', 'panel-meta');
      meta.appendChild(el('span', 'badge', module.files.length + ' file' + (module.files.length === 1 ? '' : 's')));
      var depCount = Object.keys(module.depends_on || {}).length;
      meta.appendChild(el('span', 'badge', depCount + ' module dependenc' + (depCount === 1 ? 'y' : 'ies')));
      meta.appendChild(el('span', 'badge', 'score ' + Number(module.score || 0).toFixed(2)));
      panel.appendChild(meta);

      var summary = module.summary;
      var purposeSection = el('div', 'panel-section');
      purposeSection.appendChild(el('h4', 'panel-subtitle', 'What it does'));
      if (summary && summary.purpose && summary.purpose.text) {
        purposeSection.appendChild(claimElement(summary.purpose, 'panel-purpose'));
      } else {
        purposeSection.appendChild(el('p', 'panel-empty-dep', 'No verified summary is available for this module.'));
      }
      panel.appendChild(purposeSection);

      if (summary && summary.responsibilities && summary.responsibilities.length) {
        var respSection = el('div', 'panel-section');
        respSection.appendChild(el('h4', 'panel-subtitle', 'Responsibilities'));
        var list = el('ul', 'plain-list');
        summary.responsibilities.forEach(function (claim) {
          var li = el('li');
          li.appendChild(claimElement(claim));
          list.appendChild(li);
        });
        respSection.appendChild(list);
        panel.appendChild(respSection);
      }

      var keySection = el('div', 'panel-section');
      keySection.appendChild(el('h4', 'panel-subtitle', 'Key files'));
      var keyFiles = (summary && summary.key_files && summary.key_files.length) ? summary.key_files : module.files.slice(0, 4);
      keyFiles.forEach(function (path) {
        var record = fileByPath(path);
        var block = el('div', 'key-file');
        var link = el('button', 'key-file-path', path);
        link.type = 'button';
        if (fileRows[path]) {
          link.addEventListener('click', function () { jumpToFile(path); });
        } else {
          link.disabled = true;
          link.title = 'This file is outside the analysed file index.';
        }
        block.appendChild(link);
        if (record) {
          block.appendChild(el('span', 'key-file-meta', record.language + ' · ' + record.line_count + ' lines · rank ' + record.rank + (record.is_entry_point ? ' · entry point' : '') + (record.is_test ? ' · test' : '')));
          if (record.summary && record.summary.purpose && record.summary.purpose.text) {
            block.appendChild(el('p', 'key-file-purpose', record.summary.purpose.text));
          }
        }
        keySection.appendChild(block);
      });
      panel.appendChild(keySection);

      var depSection = el('div', 'panel-section');
      depSection.appendChild(el('h4', 'panel-subtitle', 'Depends on'));
      var outChips = el('div', 'dep-chips');
      var outIds = Object.keys(module.depends_on || {}).filter(function (id) { return moduleById[id]; });
      if (outIds.length) {
        outIds.sort(function (a, b) { return (module.depends_on[b] || 0) - (module.depends_on[a] || 0) || a.localeCompare(b); });
        outIds.forEach(function (id) {
          var chip = el('button', 'dep-chip');
          chip.type = 'button';
          chip.appendChild(document.createTextNode(moduleById[id].name));
          chip.appendChild(el('small', '', String(module.depends_on[id] || 0)));
          chip.setAttribute('aria-label', 'Open module ' + moduleById[id].name);
          chip.addEventListener('click', function () { selectModule(id, { scrollPanel: false }); });
          outChips.appendChild(chip);
        });
      } else {
        outChips.appendChild(el('p', 'panel-empty-dep', 'No local module imports were resolved.'));
      }
      depSection.appendChild(outChips);
      panel.appendChild(depSection);

      var inSection = el('div', 'panel-section');
      inSection.appendChild(el('h4', 'panel-subtitle', 'Used by'));
      var inChips = el('div', 'dep-chips');
      var incomingMods = incoming[module.id] || [];
      if (incomingMods.length) {
        incomingMods.slice().sort(function (a, b) { return b.weight - a.weight || a.id.localeCompare(b.id); }).forEach(function (edge) {
          var chip = el('button', 'dep-chip');
          chip.type = 'button';
          chip.appendChild(document.createTextNode(moduleById[edge.id].name));
          chip.appendChild(el('small', '', String(edge.weight)));
          chip.setAttribute('aria-label', 'Open module ' + moduleById[edge.id].name);
          chip.addEventListener('click', function () { selectModule(edge.id, { scrollPanel: false }); });
          inChips.appendChild(chip);
        });
      } else {
        inChips.appendChild(el('p', 'panel-empty-dep', 'No module imports this one directly.'));
      }
      inSection.appendChild(inChips);
      panel.appendChild(inSection);
    }

    selectModule = function (id, options) {
      options = options || {};
      var module = moduleById[id];
      if (!module) return;
      selectedId = id;
      modules.forEach(function (other) {
        var node = nodeEls[other.id];
        if (!node) return;
        var linked = other.id === id || (module.depends_on || {})[other.id] !== undefined || (other.depends_on || {})[id] !== undefined;
        node.classList.toggle('is-selected', other.id === id);
        node.classList.toggle('is-dim', !linked);
      });
      Object.keys(edgeEls).forEach(function (key) {
        var parts = key.split('->');
        var active = parts[0] === id || parts[1] === id;
        var path = edgeEls[key];
        path.classList.toggle('is-active', active);
        path.classList.toggle('is-dim', !active);
        path.setAttribute('marker-end', active ? 'url(#arrow-active)' : 'url(#arrow)');
      });
      renderPanel(module);
      if (options.scrollPanel) {
        panel.scrollIntoView({ behavior: scrollBehavior(), block: 'start' });
      }
    };

    // Initial state and resize handling.
    fit();
    var defaultModule = modules.slice().sort(function (a, b) { return (b.score || 0) - (a.score || 0) || a.id.localeCompare(b.id); })[0];
    if (defaultModule) selectModule(defaultModule.id, { scrollPanel: false });

    var resizeTimer = null;
    function handleResize() {
      svg.setAttribute('viewBox', '0 0 ' + Math.max(1, stage.clientWidth || 800) + ' ' + Math.max(1, stage.clientHeight || 480));
      if (!userAdjusted) fit();
    }
    window.addEventListener('resize', function () {
      window.clearTimeout(resizeTimer);
      resizeTimer = window.setTimeout(handleResize, 150);
    });
    if (typeof ResizeObserver !== 'undefined') {
      var observer = new ResizeObserver(function () {
        window.clearTimeout(resizeTimer);
        resizeTimer = window.setTimeout(handleResize, 150);
      });
      observer.observe(stage);
    }
  })();
})();
