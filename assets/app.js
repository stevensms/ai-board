/* AI 榜单与定价 — 从 data/board.json 渲染；交互状态放在 URL（?board=&sort=&q=&page=）。
   行为逐条移植自 CC 门户 leaderboards.html：表头点击切换升/降序（表头不带箭头，当前列蓝色高亮 + aria-sort）、
   AA 榜输入即搜（350ms 防抖，Esc 重置，忽略 IME）、快捷标签、页码（10 个相邻页 + 首末页）、关注行仅首页无搜索时显示。 */
(function () {
  'use strict';
  var sheet = document.getElementById('sheet');
  var tabsEl = document.getElementById('tabs');
  var doc = null;
  var chinaOrgs = [];
  var state = { board: 'text', sort: 'rank', q: '', page: 1 };
  var timer = null;

  var RANKING_FIELDS = ['input', 'output', 'intelligence', 'rank'];
  var AA_FIELDS = ['intelligence', 'speed', 'input', 'output'];
  var PRICING_FIELDS = ['input', 'output', 'intelligence', 'cost', 'or_speed', 'or_latency'];

  function isPricing(b) { return b === 'prices' || b === 'azure'; }
  function isAA(b) { return b === 'aa'; }
  function defaultSort(b) { return isPricing(b) ? '' : (isAA(b) ? '-intelligence' : 'rank'); }
  function allowedFields(b) { return isPricing(b) ? PRICING_FIELDS : (isAA(b) ? AA_FIELDS : RANKING_FIELDS); }
  function knownBoards() {
    if (!doc) return ['text'];
    return doc.tabs.map(function (t) { return t[0]; }).concat(doc.price_tabs.map(function (t) { return t[0]; }));
  }

  function esc(s) {
    return String(s === null || s === undefined ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function url(o) {
    o = o || {};
    var board = o.board || state.board;
    var sort = 'sort' in o ? o.sort : state.sort;
    var q = 'q' in o ? o.q : state.q;
    var page = 'page' in o ? o.page : state.page;
    var p = new URLSearchParams();
    p.set('board', board);
    if (sort && sort !== defaultSort(board)) p.set('sort', sort);
    if (board === 'aa' && q) p.set('q', q);
    if (page > 1) p.set('page', page);
    return '?' + p.toString();
  }

  function push() { history.replaceState(null, '', url()); }

  function readURL() {
    var p = new URLSearchParams(location.search);
    var boards = knownBoards();
    var b = p.get('board') || 'text';
    state.board = boards.indexOf(b) >= 0 ? b : 'text';
    var s = p.get('sort') || '';
    state.sort = s && allowedFields(state.board).indexOf(s.replace(/^-/, '')) >= 0 ? s : defaultSort(state.board);
    var q = (p.get('q') || '').trim().slice(0, 80);
    state.q = isAA(state.board) ? q : '';
    var page = parseInt(p.get('page'), 10);
    state.page = page > 0 ? page : 1;
  }

  function parseNum(v) {
    if (v === null || v === undefined || v === '') return null;
    var n = parseFloat(String(v).replace(/,/g, ''));
    return isNaN(n) ? null : n;
  }

  function sortRows(rows, sort) {
    if (!sort) return rows;
    var desc = sort.charAt(0) === '-';
    var col = sort.replace(/^-/, '');
    var known = [], unknown = [];
    rows.forEach(function (r) { (parseNum(r[col]) === null ? unknown : known).push(r); });
    known.sort(function (a, b) { var d = parseNum(a[col]) - parseNum(b[col]); return desc ? -d : d; });
    return known.concat(unknown);
  }

  function aaTerms(q) {
    var out = [];
    (q.match(/"[^"]+"|[^\s,，、"]+/g) || []).forEach(function (t) {
      t = t.replace(/^"|"$/g, '').trim().toLowerCase();
      if (t && out.indexOf(t) < 0) out.push(t);
    });
    return out;
  }

  function aaView() {
    var d = doc.boards.aa;
    var rows = d.rows.slice();
    var q = state.q.trim();
    var terms = aaTerms(q);
    if (terms.length) {
      rows = rows.filter(function (r) {
        if (terms.indexOf('china') >= 0 && chinaOrgs.indexOf(r.org.toLowerCase()) >= 0) return true;
        var text = (r.name + ' ' + r.org + ' ' + r.id).toLowerCase();
        return terms.some(function (t) { return t !== 'china' && text.indexOf(t) >= 0; });
      });
    } else {
      q = '';
    }
    rows = sortRows(rows, state.sort);
    var total = rows.length;
    var pages = Math.max(1, Math.ceil(total / doc.top));
    var page = Math.min(Math.max(1, state.page), pages);
    var slice = rows.slice((page - 1) * doc.top, page * doc.top);
    var watch = [];
    if (page === 1 && !q && d.watch && d.watch.length) {
      var onPage = {};
      slice.forEach(function (r) { onPage[r.id] = true; });
      watch = d.watch.filter(function (r) { return !onPage[r.id]; });
    }
    return { rows: slice, total: total, pages: pages, page: page, watch: watch, q: q };
  }

  function num(v) { return v === null || v === undefined || v === '' ? '—' : esc(v); }

  function warn(text) { return '<div class="ai-warning" role="status">' + text + '</div>'; }
  function empty(text) { return '<div class="ai-empty" role="status">' + text + '</div>'; }

  function modelCell(row) {
    return '<th class="ai-model" scope="row">' + esc(row.name) + '<small>' + esc(row.org) + '</small></th>';
  }

  function rangeCell(row) {
    return '<td class="ai-range"><span class="ai-track" tabindex="0" role="img" aria-label="评分区间 ' +
      esc(row.low) + ' 至 ' + esc(row.high) + '"><i style="left:' + row.low_pos + '%;right:calc(100% - ' + row.high_pos +
      '%)"></i><b style="left:' + row.score_pos + '%"></b><span>' + esc(row.low) + ' – ' + esc(row.high) + '</span></span></td>';
  }

  function sortLink(field, title, b) {
    var active = !!state.sort && state.sort.replace(/^-/, '') === field;
    var next = active ? (state.sort.charAt(0) === '-' ? field : '-' + field) : field;
    var label = '按' + title + (state.sort === field ? '降' : '升') + '序排列';
    return '<th scope="col" class="ai-' + field + '"' + (active ? ' aria-sort="' + (state.sort.charAt(0) === '-' ? 'descending' : 'ascending') + '"' : '') +
      '><a href="' + url({ board: b, sort: next, page: 1 }) + '" data-sort="' + next + '" aria-label="' + label + '">' + title + '</a></th>';
  }

  function tabsHTML() {
    var h = doc.tabs.map(function (t) {
      return '<a href="' + url({ board: t[0], sort: defaultSort(t[0]), q: '', page: 1 }) + '" data-board="' + t[0] + '"' +
        (state.board === t[0] ? ' aria-current="page"' : '') + '>' + esc(t[1]) + '</a>';
    }).join('');
    h += '<a href="' + url({ board: 'prices', sort: '', q: '', page: 1 }) + '" data-board="prices"' +
      (isPricing(state.board) ? ' aria-current="page"' : '') + '>模型定价</a>';
    return h;
  }

  function footerHTML(b, d) {
    var h = '<footer class="ai-foot">';
    if (!d.pricing) {
      h += '<span><a href="https://lmarena.ai/leaderboard" rel="noopener" target="_blank">Arena</a>（数据：<a href="https://huggingface.co/datasets/lmarena-ai/leaderboard-dataset" rel="noopener" target="_blank">HF 数据集</a> · <a href="https://creativecommons.org/licenses/by/4.0/" rel="noopener" target="_blank">CC BY 4.0</a>，节选）' +
        (d.ranking && d.ranking.time ? '采集于 ' + esc(d.ranking.time) : '') + '</span>';
    }
    h += '<span><a href="' + (b === 'azure' ? 'https://prices.azure.com/api/retail/prices?$filter=serviceName%20eq%20%27Foundry%20Models%27' : 'https://openrouter.ai/models') + '" rel="noopener" target="_blank">' + esc(d.channel) + '</a>' +
      (d.prices && d.prices.time ? ' 采集于 ' + esc(d.prices.time) : '') + '</span>';
    if (d.pricing) h += '<span>实测：<a href="https://openrouter.ai/rankings" rel="noopener" target="_blank">OpenRouter Rankings</a>（p50，真实流量）</span>';
    h += '<span>AA 指数：<a href="https://artificialanalysis.ai/" rel="noopener" target="_blank">Artificial Analysis</a>（经 OpenRouter，部分模型）</span>';
    return h + '</footer>';
  }

  function rankingSheetHTML(b) {
    var d = doc.boards[b];
    var rows = sortRows(d.rows.slice(), state.sort);
    var h = '<section class="ai-sheet" aria-label="' + esc(d.label) + '">';
    h += '<div class="ai-caption"><div><h2>Arena ' + esc(d.label) + '榜' + (rows.length ? ' · 前 ' + doc.top + ' 名' : '') + '</h2>' +
      (d.ranking && d.ranking.published ? '<time>' + esc(d.ranking.published) + '</time>' : '') + '</div>' +
      '<span>OpenRouter 单价（美元 / 百万 token）</span></div>';
    if (d.ranking && d.ranking.stale) h += warn('榜单未及时更新，当前显示上次成功采集的排名。');
    if (d.prices && d.prices.stale) h += warn(esc(d.channel) + ' 价格未及时更新，当前显示上次成功采集的单价。');
    else if (!d.prices || !d.prices.time) { if (rows.length) h += warn('暂未获取到单价，排名仍可查看。'); }
    if (rows.length) {
      h += '<table aria-label="' + esc(d.label) + '榜单与单价"><thead><tr>' +
        sortLink('rank', '排名', b) + '<th class="ai-model" scope="col">模型</th>' +
        '<th scope="col" class="ai-score">评分</th>' +
        '<th scope="col" class="ai-range"><div class="ai-scale"><span>' + esc(d.scale_min) + '</span><span>评分区间</span><span>' + esc(d.scale_max) + '</span></div></th>' +
        '<th class="ai-samples" scope="col">' + (b === 'agent' ? '会话数' : '票数') + '</th>' +
        sortLink('input', '输入', b) + sortLink('output', '输出', b) + sortLink('intelligence', 'AA 指数', b) +
        '</tr></thead><tbody>';
      rows.forEach(function (row) {
        h += '<tr><td class="ai-rank">' + num(row.rank) + '</td>' + modelCell(row) +
          '<td class="ai-score">' + num(row.score) + '<small class="ai-compact">' + num(row.samples) + (b === 'agent' ? ' 次' : ' 票') + '</small></td>' +
          rangeCell(row) +
          '<td class="ai-samples muted">' + num(row.samples) + '</td>' +
          '<td class="ai-number">' + num(row.input) + '</td><td class="ai-number">' + num(row.output) + '</td>' +
          '<td class="ai-number">' + num(row.intelligence) + '</td></tr>';
      });
      h += '</tbody></table>';
    } else {
      h += empty('暂未获取到' + esc(d.label) + '榜单。请先查看其他分榜，或在下次同步后刷新。');
    }
    return h + footerHTML(b, d) + '</section>';
  }

  function pricingSheetHTML(b) {
    var d = doc.boards[b];
    var rows = sortRows(d.rows.slice(), state.sort);
    var h = '<section class="ai-sheet" aria-label="' + esc(d.label) + '">';
    h += '<div class="ai-caption"><nav class="ai-source" aria-label="价格来源">' +
      doc.price_tabs.map(function (t) {
        return '<a href="' + url({ board: t[0], sort: '', q: '', page: 1 }) + '" data-board="' + t[0] + '"' +
          (state.board === t[0] ? ' aria-current="page"' : '') + '>' + esc(t[1]) + '</a>';
      }).join('') + '</nav>' +
      '<div>' + (d.prices && d.prices.time ? '<time>' + esc(d.prices.time) + ' 采集</time>' : '') +
      '<span>美元 / 百万 token</span><span>估算用量：输入 10 万，输出 2 万</span><span>实测：OpenRouter p50（tok/s · 秒）</span></div></div>';
    if (d.prices && d.prices.stale) h += warn(esc(d.channel) + ' 价格未及时更新，当前显示上次成功采集的单价。');
    if (rows.length) {
      h += '<table class="ai-pricing" aria-label="' + esc(d.label) + '模型定价"><thead><tr>' +
        '<th class="ai-model" scope="col">模型</th>' +
        sortLink('input', '输入', b) + sortLink('output', '输出', b) + sortLink('cost', '估算费用', b) +
        sortLink('or_speed', '实测速度', b) + sortLink('or_latency', '实测延迟', b) + sortLink('intelligence', 'AA 指数', b) +
        '</tr></thead><tbody>';
      rows.forEach(function (row) {
        h += '<tr>' + modelCell(row) +
          '<td class="ai-number">' + num(row.input) + '</td><td class="ai-number">' + num(row.output) + '</td>' +
          '<td class="ai-number"><strong>' + num(row.cost) + '</strong></td>' +
          '<td class="ai-number">' + num(row.or_speed) + '</td><td class="ai-number">' + num(row.or_latency) + '</td>' +
          '<td class="ai-number">' + num(row.intelligence) + '</td></tr>';
      });
      h += '</tbody></table>';
    } else {
      h += empty('暂未获取到' + esc(d.label) + '价格。请先查看其他渠道，或在下次同步后刷新。');
    }
    return h + footerHTML(b, d) + '</section>';
  }

  function aaCountHTML(view) {
    if (!view.total) return '';
    var s = ' · ';
    if (view.q) s += (view.q === 'china' ? '中国主流' : '「' + esc(view.q) + '」') + '匹配 ' + view.total + ' 个';
    else s += view.total + ' 个模型';
    if (view.pages > 1) s += '（第 ' + view.page + ' / ' + view.pages + ' 页）';
    return s;
  }

  function chipsHTML() {
    return doc.chips.map(function (c) {
      return '<a class="ai-chip" data-q="' + esc(c[0]) + '" href="' + url({ board: 'aa', sort: state.sort, q: c[0], page: 1 }) + '"' +
        (state.q === c[0] ? ' aria-current="page"' : '') + '>' + esc(c[1]) + '</a>';
    }).join('');
  }

  function pageNumberHTML(n, view) {
    var label = (n === view.pages ? '最后一页，' : '') + '第 ' + n + ' 页';
    if (n === view.page) return '<span aria-current="page" aria-label="' + label + '">' + n + '</span>';
    return '<a href="' + url({ board: 'aa', page: n }) + '" data-page="' + n + '" aria-label="' + label + '"' +
      (n === view.pages ? ' class="last-page"' : '') + '>' + (n === view.pages ? '末页 ' : '') + n + '</a>';
  }

  function aaResultsHTML(view) {
    var d = doc.boards.aa;
    if (!view.rows.length) {
      if (view.q && d.ranking && d.ranking.time) {
        return empty('没有匹配「' + esc(view.q) + '」的模型。<a href="?board=aa">查看全部</a>');
      }
      return empty('AA 数据尚未生成（配置 AA_API_KEY 后，等待下一次刷新）。');
    }
    var h = '<table aria-label="AA 智力榜"><thead><tr>' +
      '<th class="ai-rank" scope="col">排名</th><th class="ai-model" scope="col">模型</th>' +
      sortLink('intelligence', '智力', 'aa') + sortLink('speed', '速度', 'aa') +
      sortLink('input', '输入', 'aa') + sortLink('output', '输出', 'aa') + '</tr></thead><tbody>';
    function aaRow(row) {
      return '<tr><td class="ai-rank">' + num(row.rank) + '</td>' + modelCell(row) +
        '<td class="ai-score">' + num(row.intelligence) + '</td>' +
        '<td class="ai-number">' + num(row.speed) + '</td>' +
        '<td class="ai-number">' + num(row.input) + '</td><td class="ai-number">' + num(row.output) + '</td></tr>';
    }
    view.rows.forEach(function (row) { h += aaRow(row); });
    if (view.watch.length) {
      h += '<tr class="ai-divider"><th colspan="6" scope="row">关注 · 中国模型（显示全榜真实名次，不占主榜位次）</th></tr>';
      view.watch.forEach(function (row) { h += aaRow(row); });
    }
    h += '</tbody></table>';
    h += '<nav class="ai-pager" aria-label="分页">';
    if (view.pages > 1) {
      var start = Math.max(1, Math.min(view.page - 4, view.pages - 9));
      var nums = {};
      nums[1] = true; nums[view.pages] = true;
      for (var n = start; n < Math.min(start + 10, view.pages + 1); n++) nums[n] = true;
      var parts = '', prev = 0;
      Object.keys(nums).map(Number).sort(function (a, b) { return a - b; }).forEach(function (n) {
        if (n === prev + 2) parts += pageNumberHTML(n - 1, view);
        else if (n > prev + 2) parts += '<span aria-hidden="true">…</span>';
        parts += pageNumberHTML(n, view);
        prev = n;
      });
      h += '<div class="ai-page-numbers">' + parts + '</div>';
    }
    h += (view.page > 1 ? '<a href="' + url({ board: 'aa', page: view.page - 1 }) + '" data-page="' + (view.page - 1) + '">← 上一页</a>' : '<span>← 上一页</span>');
    h += '<span>第 ' + view.page + ' / ' + view.pages + ' 页 · 共 ' + view.total + ' 个模型</span>';
    h += (view.page < view.pages ? '<a href="' + url({ board: 'aa', page: view.page + 1 }) + '" data-page="' + (view.page + 1) + '">下一页 →</a>' : '<span>下一页 →</span>');
    h += '</nav>';
    return h;
  }

  function aaSheetHTML(view) {
    var d = doc.boards.aa;
    var h = '<section class="ai-sheet" aria-label="AA 榜">';
    h += '<div class="ai-caption"><div><h2>Artificial Analysis 智力榜<span id="aa-count">' + aaCountHTML(view) + '</span></h2>' +
      (d.ranking && d.ranking.time ? '<time>' + esc(d.ranking.time) + ' 采集</time>' : '') + '</div>' +
      '<span>速度 = 平均输出 tok/s · 单价（美元 / 百万 token）</span></div>';
    if (d.ranking && d.ranking.time) {
      h += '<form class="ai-search" id="aa-search-form" method="get" role="search">' +
        '<input type="search" name="q" value="' + esc(state.q) + '" maxlength="80" placeholder="输入即搜索：deepseek gemini muse" aria-label="搜索模型" aria-keyshortcuts="Escape" autocomplete="off" enterkeyhint="search">' +
        '<button type="submit">搜索</button>' +
        '<a id="aa-clear" href="' + url({ board: 'aa', sort: state.sort }) + '"' + (state.q ? '' : ' style="display:none"') + '>清除</a>' +
        '</form><div class="ai-search-tip">用空格或逗号比较多个模型或厂商，双引号匹配短语。Esc 清除搜索。</div>' +
        '<div class="ai-chips" aria-label="快捷搜索"><span class="ai-chips-label">快捷：</span>' + chipsHTML() + '</div>';
    }
    if (d.ranking && d.ranking.stale) h += warn('AA 数据未及时更新，当前显示上次成功采集的结果。');
    h += '<div id="aa-results">' + aaResultsHTML(view) + '</div>';
    h += '<footer class="ai-foot"><span>数据：<a href="https://artificialanalysis.ai/leaderboards/models" rel="noopener" target="_blank">Artificial Analysis</a>（官方 API 免费档）' +
      (d.ranking && d.ranking.time ? ' · ' + esc(d.ranking.time) : '') + '</span>' +
      '<span>更多 AA 榜：<a href="https://artificialanalysis.ai/agents/coding-agents" rel="noopener" target="_blank">编程代理</a> · ' +
      '<a href="https://artificialanalysis.ai/leaderboards/providers" rel="noopener" target="_blank">推理服务商</a> · ' +
      '<a href="https://artificialanalysis.ai/image/leaderboard/text-to-image" rel="noopener" target="_blank">图像</a> · ' +
      '<a href="https://artificialanalysis.ai/video/leaderboard/text-to-video" rel="noopener" target="_blank">视频</a> · ' +
      '<a href="https://artificialanalysis.ai/text-to-speech/models" rel="noopener" target="_blank">语音</a></span></footer>';
    return h + '</section>';
  }

  function render() {
    tabsEl.innerHTML = tabsHTML();
    if (isAA(state.board)) {
      var view = aaView();
      state.page = view.page;
      sheet.innerHTML = aaSheetHTML(view);
    } else if (isPricing(state.board)) {
      sheet.innerHTML = pricingSheetHTML(state.board);
    } else {
      sheet.innerHTML = rankingSheetHTML(state.board);
    }
  }

  function syncAAControls() {
    var form = document.getElementById('aa-search-form');
    if (!form) return;
    var input = form.querySelector('input[name=q]');
    var clear = document.getElementById('aa-clear');
    var value = input ? input.value.trim().toLowerCase() : '';
    document.querySelectorAll('.ai-chip').forEach(function (chip) {
      if (chip.getAttribute('data-q') === value) chip.setAttribute('aria-current', 'page');
      else chip.removeAttribute('aria-current');
    });
    if (clear) clear.style.display = (input && input.value) ? '' : 'none';
  }

  function softAA() {
    var view = aaView();
    state.page = view.page;
    var results = document.getElementById('aa-results');
    if (!results) { render(); return; }
    results.innerHTML = aaResultsHTML(view);
    var count = document.getElementById('aa-count');
    if (count) count.innerHTML = aaCountHTML(view);
    syncAAControls();
  }

  function aaSearch() {
    var form = document.getElementById('aa-search-form');
    var input = form && form.querySelector('input[name=q]');
    if (!input) return;
    clearTimeout(timer);
    state.q = input.value.trim().slice(0, 80);
    state.page = 1;
    softAA();
    push();
  }

  document.addEventListener('click', function (e) {
    var a = e.target && e.target.closest ? e.target.closest('a') : null;
    if (!a) return;
    if (a.classList.contains('ai-chip')) {
      e.preventDefault();
      var form = document.getElementById('aa-search-form');
      var input = form && form.querySelector('input[name=q]');
      if (input) input.value = a.getAttribute('data-q') || '';
      state.q = a.getAttribute('data-q') || '';
      state.page = 1;
      softAA();
      push();
      return;
    }
    if (a.id === 'aa-clear') {
      e.preventDefault();
      var f2 = document.getElementById('aa-search-form');
      var i2 = f2 && f2.querySelector('input[name=q]');
      if (i2) { i2.value = ''; i2.focus(); }
      state.q = '';
      state.page = 1;
      softAA();
      push();
      return;
    }
    if (a.hasAttribute('data-board')) {
      e.preventDefault();
      var b = a.getAttribute('data-board');
      state.board = b;
      state.sort = defaultSort(b);
      state.q = '';
      state.page = 1;
      render();
      push();
      return;
    }
    if (a.hasAttribute('data-page')) {
      e.preventDefault();
      state.page = parseInt(a.getAttribute('data-page'), 10) || 1;
      if (isAA(state.board)) { softAA(); push(); } else { render(); push(); }
      return;
    }
    if (a.hasAttribute('data-sort')) {
      e.preventDefault();
      state.sort = a.getAttribute('data-sort');
      state.page = 1;
      if (isAA(state.board)) { softAA(); push(); } else { render(); push(); }
      return;
    }
  });

  document.addEventListener('submit', function (e) {
    if (!e.target || e.target.id !== 'aa-search-form') return;
    e.preventDefault();
    aaSearch();
  });

  document.addEventListener('input', function (e) {
    if (!e.target || e.target.name !== 'q' || !e.target.closest || !e.target.closest('#aa-search-form')) return;
    var input = e.target;
    clearTimeout(timer);
    timer = setTimeout(function () {
      state.q = input.value.trim().slice(0, 80);
      state.page = 1;
      softAA();
      push();
    }, 350);
  });

  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229 || e.repeat) return;
    var form = document.getElementById('aa-search-form');
    if (!form) return;
    if (!form.contains(e.target) && !(e.target.closest && e.target.closest('.ai-chip'))) return;
    var input = form.querySelector('input[name=q]');
    if (!input.value && !state.q) return;
    e.preventDefault();
    clearTimeout(timer);
    input.value = '';
    input.focus();
    state.q = '';
    state.page = 1;
    softAA();
    push();
  });

  function init() {
    chinaOrgs = doc.china_orgs || [];
    readURL();
    render();
    push();
  }

  fetch('data/board.json', { cache: 'no-cache' })
    .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
    .then(function (data) { doc = data; init(); })
    .catch(function () {
      sheet.innerHTML = '<div class="ai-empty" role="status">数据加载失败，请稍后刷新重试。</div>';
    });
})();
