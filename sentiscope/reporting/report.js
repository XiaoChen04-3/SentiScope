(() => {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const get = id => document.getElementById(id);
  const rawPayload = JSON.parse(get('data').textContent);

  const RULE_ORDER = [
    'optimism_up',
    'pessimism_down',
    'optimism_down',
    'pessimism_up',
    'expectation_action_gap',
    'attention_jump',
    'pre_recovery',
  ];

  const RULE_TITLES = {
    optimism_up: '乐观伴随上涨',
    pessimism_down: '悲观伴随下跌',
    optimism_down: '乐观与下跌并存',
    pessimism_up: '悲观与上涨并存',
    expectation_action_gap: '价格预期与自述交易背离',
    attention_jump: '讨论热度上升',
    pre_recovery: '低开后日内修复',
  };

  const METRIC_NAMES = {
    M001: '净情绪 S',
    M002: '净预期 E',
    M003: '自述交易倾向 B',
    M004: '标的日涨跌',
    M005: '开盘缺口',
    M006: '开盘至收盘',
    M007: '市场基准',
    M008: '相对市场变化',
    M009: '讨论条数',
  };

  const REASON_NAMES = {
    insufficient_s: '情绪样本不足',
    insufficient_e: '预期样本不足',
    insufficient_b: '行为样本不足',
    small_author_count: '可识别作者较少',
    author_coverage_low: '作者键覆盖不足',
    single_author_concentration: '单一作者占比较高',
    author_direction_flip: '作者降权后方向变化',
    benchmark_missing: '缺少市场或行业基准',
    benchmark_direction_reversal: '相对基准方向相反',
    fixture_only: '历史样例，仅展示事实',
    incomplete_window: '窗口不完整',
    time_unproven: '信息截止时间未证明',
    missing_calendar: '缺少交易日历',
    missing_target: '缺少标的行情',
    missing_sentiment: '缺少情绪样本',
  };

  const AGENT_STATUS_NAMES = {
    facts_only: '仅确定性事实',
    no_reviewable_events: '没有满足条件的事件',
    complete: '研究员已完成',
    review_pending: '独立审查待完成',
    packet_too_large: '研究包超过字符预算',
    offline_cache_miss: '离线缓存未命中',
    facts_only_model_error: '模型不可用，仅保留事实',
    validation_failed: '模型结果未通过校验',
    request_budget_exhausted: '请求预算已用完',
    'fixture facts only': '历史样例：仅确定性事实',
  };

  const MARKET_NAMES = {
    ok: '行情完整',
    missing_calendar: '整体日历覆盖不完整',
    missing_target: '整体标的行情覆盖不完整',
    missing_benchmark: '缺少比较基准',
    unsupported: '不支持的标的',
    not_ready: '行情未就绪',
    permission_denied: '行情权限不足',
    rate_limited: '行情接口限频',
    invalid: '行情数据无效',
    cache_only: '仅使用本地缓存',
    service_available: '行情服务可用',
    not_available: '行情源不可用',
    complete: '当日行情完整',
    missing_calendar_date: '当日缺少交易日历',
    not_trading_day: '非交易日',
    missing_target_bar: '当日缺少标的行情',
    missing_target_return: '当日缺少标的涨跌幅',
  };

  const GRAIN_LABELS = {
    cycle: '交易周期',
    half: '半日',
    hour: '小时',
    multi: '连续多日',
  };

  const METRIC_META = {
    S: { key: 'S', nKey: 'scored', label: '净情绪', short: '情绪', minKey: 's_min', fallbackMin: 10 },
    E: { key: 'E', nKey: 'E_n', label: '净预期', short: '预期', minKey: 'e_min', fallbackMin: 5 },
    B: { key: 'B', nKey: 'B_n', label: '净交易倾向', short: '交易', minKey: 'b_min', fallbackMin: 5 },
  };

  const state = {
    targetCode: null,
    tab: 'overview',
    metric: 'S',
    grain: 'cycle',
    windowId: null,
    eventId: null,
    detailMode: 'cycle',
    drawerStack: [],
    filters: { scope: 'all', keyword: '', sentiment: '', action: '', price: '', relation: '', day: '' },
  };

  const targets = Array.isArray(rawPayload.targets) && rawPayload.targets.length
    ? rawPayload.targets
    : [rawPayload];

  let current = targets[0];
  let idx = null;
  let lastTrigger = null;

  function add(parent, tag, text = '', cls = '') {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null && text !== '') node.textContent = String(text);
    if (cls) node.className = cls;
    parent.append(node);
    return node;
  }

  function svgEl(tag, attrs = {}) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== undefined && v !== null) node.setAttribute(k, String(v));
    }
    return node;
  }

  function button(parent, text, handler, cls = '') {
    const node = add(parent, 'button', text, cls);
    node.type = 'button';
    node.onclick = handler;
    return node;
  }

  function fmt(x, digits = 3) {
    if (x == null || !Number.isFinite(Number(x))) return '—';
    const n = Number(x);
    if (Object.is(n, -0)) return (0).toFixed(digits);
    return (n > 0 ? '+' : '') + n.toFixed(digits);
  }

  function fmtPct(x) {
    if (x == null || !Number.isFinite(Number(x))) return '—';
    const n = Number(x);
    return (n > 0 ? '+' : '') + n.toFixed(2) + '%';
  }

  function fmtPrice(x) {
    if (x == null || !Number.isFinite(Number(x))) return '—';
    return Number(x).toFixed(2);
  }

  function fmtVol(v) {
    if (v == null || !Number.isFinite(Number(v))) return '—';
    const n = Number(v);
    if (n >= 1e8) return (n / 1e8).toFixed(2) + '亿';
    if (n >= 1e4) return (n / 1e4).toFixed(1) + '万';
    return String(Math.round(n));
  }

  function tone(x) {
    if (x == null || !Number.isFinite(Number(x))) return '';
    const n = Number(x);
    return n > 0 ? 'pos' : n < 0 ? 'neg' : '';
  }

  function shortDay(s) {
    return s ? String(s).slice(5, 10).replace('-', '/') : '—';
  }

  function shortTime(s) {
    return s ? shortDay(s) + ' ' + String(s).slice(11, 16) : '—';
  }

  function thresholds(data) {
    const cfg = data.study?.manifest?.config || {};
    return {
      s_min: Number.isFinite(Number(cfg.s_min)) ? Number(cfg.s_min) : 10,
      e_min: Number.isFinite(Number(cfg.e_min)) ? Number(cfg.e_min) : 5,
      b_min: Number.isFinite(Number(cfg.b_min)) ? Number(cfg.b_min) : 5,
    };
  }

  function winSentiment(row) {
    if (!row) return null;
    return row.S_all != null ? row.S_all : row.S;
  }

  function winScored(row) {
    if (!row) return 0;
    return (row.S_all != null ? (row.all_scored ?? row.scored) : row.scored) ?? 0;
  }

  function winTotal(row) {
    if (!row) return 0;
    return (row.all_total != null ? row.all_total : row.total) ?? 0;
  }

  function metricVal(row, metricKey) {
    if (!row) return null;
    if (metricKey === 'S' || metricKey === 'S_all') return winSentiment(row);
    return row[metricKey];
  }

  function metricCount(row, metricKey) {
    if (!row) return 0;
    if (metricKey === 'S' || metricKey === 'S_all') return winScored(row);
    const meta = METRIC_META[metricKey];
    return Number((meta && row[meta.nKey]) ?? 0);
  }

  function isLowSample(row, metricKey, th) {
    if (!row) return false;
    const meta = METRIC_META[metricKey] || METRIC_META.S;
    const n = metricCount(row, metricKey);
    const min = th[meta.minKey] ?? meta.fallbackMin;
    return n > 0 && n < min;
  }

  function ruleTitle(event) {
    const rule = event?.rules?.[0];
    return RULE_TITLES[rule] || '其他研究事件';
  }

  function eligibilityLabel(el) {
    if (el === 'reviewable') return '可复核';
    if (el === 'blocked') return '已阻断';
    return '仅描述';
  }

  function eventSortKey(a, b) {
    const dCmp = (b.trade_date || '').localeCompare(a.trade_date || '');
    if (dCmp !== 0) return dCmp;
    const rA = RULE_ORDER.indexOf(a.rules?.[0]);
    const rB = RULE_ORDER.indexOf(b.rules?.[0]);
    const oA = rA === -1 ? 99 : rA;
    const oB = rB === -1 ? 99 : rB;
    if (oA !== oB) return oA - oB;
    return (a.event_id || '').localeCompare(b.event_id || '');
  }

  function indexTarget(data) {
    const study = data.study || {};
    const windows = Array.isArray(study.time_series) ? study.time_series : [];
    const windowMap = new Map();
    const eventsByWindow = new Map();
    for (const w of windows) {
      if (w.window_id) windowMap.set(w.window_id, w);
    }
    const rawEvents = Array.isArray(study.events) ? study.events.filter(e => !e.rules?.includes('pricing')) : [];
    rawEvents.sort(eventSortKey);
    const eventMap = new Map();
    for (const e of rawEvents) {
      if (e.event_id) eventMap.set(e.event_id, e);
      if (e.window_id) {
        if (!eventsByWindow.has(e.window_id)) eventsByWindow.set(e.window_id, []);
        eventsByWindow.get(e.window_id).push(e);
      }
      if (e.window?.window_id && !windowMap.has(e.window.window_id)) {
        windowMap.set(e.window.window_id, e.window);
      }
    }
    const messageMap = new Map();
    for (const m of data.messages || []) {
      if (m.uid) messageMap.set(m.uid, m);
    }
    const cycles = windows
      .filter(w => w.kind === 'cycle')
      .sort((a, b) => (a.trade_date || '').localeCompare(b.trade_date || ''));
    const completeCycles = cycles.filter(
      w => w.is_complete !== false && w.coverage_status !== 'partial' && w.coverage_status !== 'gap'
    );
    const browsableEvents = rawEvents.filter(e => e.eligibility !== 'blocked');
    const blockedEvents = rawEvents.filter(e => e.eligibility === 'blocked');

    // Default event selection priority (Section 3.2)
    const defaultEvt =
      browsableEvents.find(e => e.eligibility === 'reviewable' && e.agents?.researcher?.finding) ||
      browsableEvents.find(e => e.eligibility === 'reviewable') ||
      browsableEvents.find(e => e.eligibility === 'describe') ||
      null;

    const defaultWin = defaultEvt
      ? (windowMap.get(defaultEvt.window_id) || defaultEvt.window || null)
      : (completeCycles.at(-1) || cycles.at(-1) || null);

    const dailyJudgments = (Array.isArray(study.daily_judgments) ? study.daily_judgments.slice() : [])
      .sort((a, b) => (b.trade_date || '').localeCompare(a.trade_date || ''));
    const dailyMap = new Map();
    for (const dj of dailyJudgments) {
      if (dj.trade_date) dailyMap.set(dj.trade_date, dj);
    }

    return {
      windowMap,
      eventMap,
      eventsByWindow,
      messageMap,
      windows,
      cycles,
      completeCycles,
      allEvents: rawEvents,
      browsableEvents,
      blockedEvents,
      dailyJudgments,
      dailyMap,
      defaultEvt,
      defaultWin,
      thresholds: thresholds(data),
    };
  }

  function selectTarget(code, resetFilters = true) {
    const found = targets.find(t => t.code === code) || targets[0];
    current = found;
    state.targetCode = found.code;
    idx = indexTarget(found);
    state.eventId = idx.defaultEvt ? idx.defaultEvt.event_id : null;
    state.windowId = idx.defaultWin ? idx.defaultWin.window_id : null;
    state.segmentId = null;
    state.showAllWindows = false;
    const hasSessionBreaks = idx.windows.some(
      w => ['pre', 'half', 'lunch'].includes(w.kind) && ((w.total || 0) > 0 || w.is_complete !== false)
    );
    state.grain = hasSessionBreaks
      ? 'sessions'
      : (idx.cycles.length ? 'cycle' : 'days');
    if (resetFilters) {
      state.filters = { scope: 'all', keyword: '', sentiment: '', action: '', price: '', relation: '', day: '' };
      state.drawerStack = [];
      state.evidenceDay = '';
      state.activePairIdx = 0;
      const drawer = get('drawer');
      if (drawer?.open) drawer.close();
    }
    renderAll();
  }

  function renderIntro() {
    const titleBox = get('introTitle');
    titleBox.replaceChildren();
    const top = add(titleBox, 'div', '', 'flex');
    const displayName = current.name || current.code;
    add(top, 'h1', displayName);
    const isProxy = Boolean(current.study?.manifest?.is_proxy || current.code.startsWith('BK'));
    const codeText = isProxy ? current.code : (current.ts || current.code);
    add(top, 'b', codeText, 'sub');
    if (!isProxy && current.ts && current.code && !current.ts.startsWith(current.code.slice(2))) {
      add(top, 'b', current.code, 'sub');
    }

    const mode = current.study?.manifest?.mode;
    if (mode === 'fixture') {
      add(top, 'span', '历史样例', 'badge warn');
    } else if (mode === 'asof') {
      add(top, 'span', '按截止时间复算', 'badge tag');
    } else if (mode === 'review') {
      add(top, 'span', '回顾模式', 'badge');
    } else {
      add(top, 'span', '统计模式', 'badge');
    }

    const cov = current.coverage || {};
    const postsRange = cov.posts_range || [];
    const rangeStr = postsRange.length === 2
      ? postsRange[0].slice(0, 10) + ' 至 ' + postsRange[1].slice(0, 10)
      : (current.study?.manifest?.coverage?.length === 2
          ? current.study.manifest.coverage[0].slice(0, 10) + ' 至 ' + current.study.manifest.coverage[1].slice(0, 10)
          : '暂无覆盖时间');
    const parts = [
      rangeStr + '（北京时间）',
      cov.has_posts ? '雪球主帖' : (cov.has_replies ? '仅楼内回复' : '无原始主帖'),
      current.market ? (current.market + (current.ts ? ' ' + current.ts : '')) : '未配置行情',
    ];
    if (cov.market_last_date) parts.push('行情截至 ' + cov.market_last_date);
    if (cov.decision_at) parts.push('决策截止 ' + String(cov.decision_at).slice(0, 16).replace('T', ' '));
    add(titleBox, 'div', parts.join('　·　'), 'sub');

    const switcher = get('targetSwitcher');
    switcher.replaceChildren();
    add(switcher, 'span', '研究标的', 'sub');
    if (targets.length > 1) {
      const sel = add(switcher, 'select', '');
      sel.id = 'targetSelect';
      sel.setAttribute('aria-label', '选择研究标的');
      for (const t of targets) {
        sel.add(new Option((t.name || t.code) + ' · ' + t.code, t.code));
      }
      sel.value = current.code;
      sel.onchange = () => selectTarget(sel.value);
    } else {
      const pill = add(switcher, 'span', (current.name || current.code) + ' · ' + current.code, 'target-pill');
      pill.id = 'targetLabel';
    }
  }

  function buildSparkline(daysList, valueKey, countKey, color, label) {
    const svg = svgEl('svg', {
      viewBox: '0 0 102 40',
      role: 'img',
      'aria-label': label + ' 自然日走势',
    });
    const sorted = [...daysList].sort((a, b) => (a.day || '').localeCompare(b.day || ''));
    const pts = sorted.map((d, i) => {
      const raw = d[valueKey];
      const v = raw != null && Number.isFinite(Number(raw)) ? Number(raw) : null;
      return { i, day: d.day, v, n: countKey ? (d[countKey] ?? d.total ?? 0) : (d.total ?? 0) };
    });
    const valid = pts.filter(p => p.v !== null);
    if (!valid.length) return svg;

    const min = Math.min(...valid.map(p => p.v));
    const max = Math.max(...valid.map(p => p.v));
    const span = max - min;
    const denom = Math.max(1, pts.length - 1);
    const coords = pts.map(p => {
      const x = pts.length === 1 ? 51 : (p.i * 100) / denom;
      const y = p.v === null ? null : (span === 0 ? 20 : 33 - (28 * (p.v - min)) / span);
      return { ...p, x, y };
    });

    let pathD = '';
    const isolated = [];
    for (let i = 0; i < coords.length; i++) {
      const c = coords[i];
      if (c.y === null) continue;
      const prevNull = i === 0 || coords[i - 1].y === null;
      const nextNull = i === coords.length - 1 || coords[i + 1].y === null;
      if (prevNull && nextNull) {
        isolated.push(c);
      } else {
        pathD += (prevNull ? 'M' : 'L') + c.x.toFixed(1) + ' ' + c.y.toFixed(1) + ' ';
      }
    }

    if (valid.length === pts.length && pts.length > 1 && pathD) {
      const gid = 'spark_' + valueKey + '_' + (current.code || 't');
      const defs = svgEl('defs');
      const grad = svgEl('linearGradient', { id: gid, x1: '0', y1: '0', x2: '0', y2: '1' });
      grad.append(
        svgEl('stop', { offset: '0%', 'stop-color': color, 'stop-opacity': '0.21' }),
        svgEl('stop', { offset: '100%', 'stop-color': color, 'stop-opacity': '0' })
      );
      defs.append(grad);
      svg.append(defs);
      svg.append(svgEl('path', {
        d: pathD + 'L100 40 L0 40 Z',
        fill: `url(#${gid})`,
      }));
    }

    if (pathD) {
      svg.append(svgEl('path', {
        d: pathD.trim(),
        fill: 'none',
        stroke: color,
        'stroke-width': '2',
        'stroke-linejoin': 'round',
        'stroke-linecap': 'round',
      }));
    }

    for (const c of coords) {
      if (c.y === null) continue;
      const isIso = isolated.includes(c);
      const circle = svgEl('circle', {
        cx: c.x.toFixed(1),
        cy: c.y.toFixed(1),
        r: isIso ? '2.2' : '1.4',
        fill: color,
        opacity: isIso ? '1' : '0.01',
      });
      const tip = svgEl('title');
      tip.textContent = `${c.day}: ${valueKey === 'total' ? c.v + ' 条' : fmt(c.v)} (${c.n} 条)`;
      circle.append(tip);
      svg.append(circle);
    }
    return svg;
  }

  function renderStats() {
    const container = get('stats');
    container.replaceChildren();
    const ps = current.post_summary || current.overall || {};
    const pDays = Array.isArray(current.post_days) ? current.post_days : (current.days || []);
    const cov = current.coverage || {};
    const emptyReason = current.limits?.empty_post_reason;
    const cycleCount = cov.complete_cycle_count ?? idx.completeCycles.length;

    const cards = [
      {
        title: '全期主帖',
        val: ps.total != null ? String(ps.total) : '0',
        cls: '',
        sub: emptyReason || `${cycleCount} 个可配对交易周期`,
        key: 'total',
        countKey: 'total',
        color: '#3767e8',
      },
      {
        title: '净情绪 · S',
        val: fmt(ps.S),
        cls: tone(ps.S),
        sub: `${ps.scored ?? 0} 条情绪计分`,
        key: 'S',
        countKey: 'scored',
        color: '#7761db',
      },
      {
        title: '净预期 · E',
        val: fmt(ps.E),
        cls: tone(ps.E),
        sub: `${ps.E_n ?? 0} 条明确预期`,
        key: 'E',
        countKey: 'E_n',
        color: '#238fba',
      },
      {
        title: '净交易倾向 · B',
        val: fmt(ps.B),
        cls: tone(ps.B),
        sub: `${ps.B_n ?? 0} 条自述买卖`,
        key: 'B',
        countKey: 'B_n',
        color: '#078f7d',
      },
    ];

    for (const c of cards) {
      const cell = add(container, 'div', '', 'stat');
      add(cell, 'div', c.title, 'sub');
      add(cell, 'strong', c.val, c.cls);
      add(cell, 'small', c.sub);
      cell.append(buildSparkline(pDays, c.key, c.countKey, c.color, c.title));
    }
  }

  function renderNav() {
    const nav = get('nav');
    nav.replaceChildren();
    const tabs = [
      ['overview', '研究概览'],
      ['windows', '窗口明细'],
      ['authors', '作者对照'],
      ['evidence', '证据核查'],
    ];
    for (const [id, label] of tabs) {
      const active = state.tab === id;
      const btn = button(nav, label, () => {
        state.tab = id;
        renderNav();
        renderView();
      }, active ? 'on' : '');
      btn.id = 'tab-' + id;
      btn.setAttribute('role', 'tab');
      btn.setAttribute('aria-selected', String(active));
    }
  }

  function buildEventSummaryText(event, win) {
    const rule = event?.rules?.[0];
    const facts = event?.metric_facts || {};
    if (rule === 'expectation_action_gap') {
      const eFact = facts.M002 || {};
      const bFact = facts.M003 || {};
      const eVal = eFact.value ?? win?.E;
      const eN = eFact.denominator ?? win?.E_n ?? 0;
      const bVal = bFact.value ?? win?.B;
      const bN = bFact.denominator ?? win?.B_n ?? 0;
      const ptN = win?.price_trade_n;
      const ptDiff = win?.price_trade_diff;
      let base = `${eN} 条明确预期净值为 ${fmt(eVal)}，${bN} 条自述交易净值为 ${fmt(bVal)}。`;
      if (ptN === 0) {
        base += '两个汇总方向相反，没有同帖证据（price_trade_n = 0）。';
      } else if (ptN != null) {
        base += `同帖同时表达预期与交易 ${ptN} 条，其中方向相反 ${ptDiff ?? 0} 条。`;
      }
      return base;
    }
    if (rule === 'optimism_down' || rule === 'pessimism_up' || rule === 'optimism_up' || rule === 'pessimism_down') {
      const sFact = facts.M001 || {};
      const pFact = facts.M004 || {};
      const sN = sFact.denominator ?? win?.scored ?? 0;
      const sVal = sFact.value ?? win?.S;
      const pctVal = pFact.value ?? win?.pct_chg;
      return `计分主帖 ${sN} 条，净情绪 ${fmt(sVal)}；同期标的涨跌幅 ${fmtPct(pctVal)}` +
        (win?.close != null ? `（收盘 ${fmtPrice(win.close)}）` : '') + '。';
    }
    if (rule === 'attention_jump') {
      const tot = facts.M009?.value ?? win?.total ?? 0;
      const med = event.prior_10_hourly_median;
      const rate = event.current_hourly_rate;
      return `本周期主帖 ${tot} 条` +
        (rate != null && med != null ? `（约 ${Number(rate).toFixed(2)} 条/小时，前 10 周期中位数 ${Number(med).toFixed(2)} 条/小时）` : '') + '。';
    }
    if (rule === 'pre_recovery') {
      const eFact = facts.M002 || {};
      const gap = facts.M005?.value ?? win?.gap_pct;
      const intra = facts.M006?.value ?? win?.intraday_pct;
      return `前期跌幅 ${fmtPct(event.previous_pct_chg)}，盘前净预期 ${fmt(eFact.value ?? event.pre_E)}（${eFact.denominator ?? event.pre_E_n ?? 0} 条），开盘缺口 ${fmtPct(gap)}，日内 ${fmtPct(intra)}。`;
    }
    return `本窗口发言 ${winTotal(win)} 条，净情绪 ${fmt(winSentiment(win))}（${winScored(win)} 条）。`;
  }

  function renderPeriod(panel, period, activeWindow) {
    const result = period.finding;
    if (period.start && period.end) {
      add(panel, 'small', `${period.start} 至 ${period.end} · ${period.valid}/${period.count} 个交易日已总结`, 'sub');
    }
    if (result) {
      add(panel, 'h3', result.headline);
      if (result.plain) {
        const box = add(panel, 'div', '', 'question brief');
        add(box, 'b', '先看结论');
        add(box, 'span', result.plain);
      }
      const detail = add(panel, 'details', '', 'period-detail');
      detail.open = !result.plain;
      add(detail, 'summary', '查看走势分析、定价线索与反证');
      add(detail, 'p', result.assessment);
      add(detail, 'h4', '阶段性定价线索');
      add(detail, 'p', result.pricing);
      add(detail, 'h4', '反证与验证方法');
      add(detail, 'p', result.limitation, 'sub');
      const links = add(panel, 'div', '', 'flex period-dates');
      add(links, 'small', '核对日期');
      for (const date of result.dates) {
        const trigger = button(links, date.slice(5), () => openDailyJudgmentDrawer(date, trigger), 'link');
        trigger.setAttribute('aria-label', '核对 ' + date + ' 研判');
      }
    } else {
      add(panel, 'h3', '暂无全期判断');
      add(panel, 'p', DAILY_STAGE_LABELS[period.status] || '请检查日度结果与模型服务。');
    }
    if (activeWindow) {
      const day = activeWindow.trade_date;
      const brief = idx.dailyMap.get(day)?.brief;
      if (brief) {
        const box = add(panel, 'div', '', 'question brief');
        add(box, 'b', shortDay(day) + ' · 当天发生了什么');
        add(box, 'strong', brief.headline);
        add(box, 'p', brief.detail);
      }
      const pick = button(panel, '查看所选日期 ' + shortDay(day) + ' 详情　→', () => {
        if (idx.dailyMap.has(day)) openDailyJudgmentDrawer(day, pick);
        else openWindowDrawer(activeWindow.window_id, pick);
      }, 'primary');
    }
  }

  function renderFocusPanel(panel) {
    panel.replaceChildren();
    const browsable = idx.browsableEvents;
    const activeEvent = (state.eventId && idx.eventMap.get(state.eventId)) || null;
    const activeWindow = (state.windowId && idx.windowMap.get(state.windowId)) ||
      (activeEvent && (idx.windowMap.get(activeEvent.window_id) || activeEvent.window)) ||
      null;

    const head = add(panel, 'div', '', 'row');
    const h2 = add(head, 'h2', '');
    const icon = svgEl('svg', { width: '18', height: '18', viewBox: '0 0 20 20', fill: 'none', stroke: 'currentColor', 'stroke-width': '1.7', 'aria-hidden': 'true' });
    icon.append(svgEl('circle', { cx: '8', cy: '8', r: '6' }), svgEl('path', { d: 'M12 12l6 6M4 8h2l2-3 2 6 1-3h3' }));
    h2.append(icon, document.createTextNode('市场研究发现'));

    const period = current.study?.period;
    if (period) {
      panel.classList.add('period');
      renderPeriod(panel, period, activeWindow);
      return;
    }

    if (browsable.length > 1 && activeEvent && activeEvent.eligibility !== 'blocked') {
      const pos = browsable.findIndex(e => e.event_id === activeEvent.event_id);
      const navBox = add(head, 'div', '', 'flex');
      add(navBox, 'small', `${pos >= 0 ? pos + 1 : 1} / ${browsable.length}`);
      const prevBtn = button(navBox, '❮', () => {
        const nextIdx = (pos - 1 + browsable.length) % browsable.length;
        selectEvent(browsable[nextIdx].event_id);
      }, 'arrow');
      prevBtn.setAttribute('aria-label', '上一事件');
      const nextBtn = button(navBox, '❯', () => {
        const nextIdx = (pos + 1) % browsable.length;
        selectEvent(browsable[nextIdx].event_id);
      }, 'arrow');
      nextBtn.setAttribute('aria-label', '下一事件');
    } else if (activeEvent) {
      add(head, 'span', eligibilityLabel(activeEvent.eligibility),
        activeEvent.eligibility === 'blocked' ? 'badge blocked-badge' : 'badge tag');
    } else if (current.study?.manifest?.granularity?.short_sample) {
      add(head, 'span', '短样本', 'badge warn');
    }

    if (activeEvent) {
      add(panel, 'h3', ruleTitle(activeEvent));
      const subText = `${shortTime(activeWindow?.start)} – ${shortTime(activeWindow?.end)} · ${winTotal(activeWindow)} 条发言` +
        ((activeWindow?.reply_total || 0) > 0 ? `（主帖 ${activeWindow.total ?? 0} / 评论 ${activeWindow.reply_total}）` : '');
      add(panel, 'div', subText, 'sub');

      const summaryP = add(panel, 'p', '');
      previewText(summaryP, buildEventSummaryText(activeEvent, activeWindow), 3);

      const qBox = add(panel, 'div', '', 'question');
      add(qBox, 'b', '研究问题');
      add(qBox, 'span', activeEvent.question || '当前事实是否存在可检验的替代解释？');

      const statusBits = [];
      if (activeEvent.eligibility === 'blocked') statusBits.push('该事件未满足研究门槛，已阻断');
      const ag = activeEvent.agents?.researcher;
      if (!ag) {
        statusBits.push('未运行研究模型（' + (AGENT_STATUS_NAMES[current.study?.agent_status] || '仅确定性事实') + '）');
      } else if (ag.status !== 'complete') {
        statusBits.push('研究模型：' + (AGENT_STATUS_NAMES[ag.status] || ag.status));
      }
      if (statusBits.length) {
        add(panel, 'small', statusBits.join(' · '), 'sub');
      }

      const cta = button(panel, '查看事件详情　→', () => openEventDrawer(activeEvent.event_id, cta), 'primary');
    } else if (activeWindow) {
      add(panel, 'h3', '交易周期快照');
      add(panel, 'div', `${shortTime(activeWindow.start)} – ${shortTime(activeWindow.end)} · ${winTotal(activeWindow)} 条发言${(activeWindow.reply_total || 0) > 0 ? `（主帖 ${activeWindow.total ?? 0} / 评论 ${activeWindow.reply_total}）` : ''}`, 'sub');
      const priceText = activeWindow.close != null
        ? `收盘 ${fmtPrice(activeWindow.close)}（${fmtPct(activeWindow.pct_chg)}）`
        : '暂无可用日线价格';
      add(panel, 'p', `本周期净情绪 ${fmt(winSentiment(activeWindow))}（${winScored(activeWindow)} 条计分），${priceText}。`);
      const dj = activeWindow.trade_date ? idx.dailyMap.get(activeWindow.trade_date) : null;
      if (dj?.final) {
        const qBox = add(panel, 'div', '', 'question');
        add(qBox, 'b', `日度总结与错误定价识别 · ${dj.final.regime || '综合判断'}`);
        add(qBox, 'span', dj.final.summary || '');
        const djBtn = button(panel, '查看定价核查详情　→', () => openDailyJudgmentDrawer(dj.trade_date, djBtn), 'link');
        djBtn.style.marginBottom = '8px';
      } else {
        const qBox = add(panel, 'div', '', 'question');
        add(qBox, 'b', '核查提示');
        add(qBox, 'span', current.study?.empty_reason || '未触发研究事件，可查看分时段样本或原文明细。');
      }
      const cta = button(panel, '查看窗口详情　→', () => openWindowDrawer(activeWindow.window_id, cta), 'primary');
    } else {
      add(panel, 'h3', '暂无研究窗口');
      add(panel, 'p', current.study?.empty_reason || current.limits?.empty_post_reason || '当前输入缺少完整研究窗口。');
      const cta = button(panel, '查看研究口径　→', () => openMethodDrawer(cta), 'primary');
    }
    if (activeEvent) {
      const dj = activeEvent.trade_date ? idx.dailyMap.get(activeEvent.trade_date) : null;
      if (dj?.final) {
        const djBtn = button(panel, `查看 ${shortDay(dj.trade_date)} 多 Agent 研判（${dj.final.regime}） →`, () => openDailyJudgmentDrawer(dj.trade_date, djBtn), 'link');
        djBtn.style.marginTop = '8px';
      }
    }
  }

  function selectEvent(eventId) {
    const evt = idx.eventMap.get(eventId);
    if (!evt) return;
    state.eventId = evt.event_id;
    state.windowId = evt.window_id;
    renderOverview();
  }

  function renderChartPanelSkeleton(panel) {
    panel.replaceChildren();
    const top = add(panel, 'div', '', 'row');
    add(top, 'h2', '行情与情绪走势');
    const ctrl = add(top, 'div', '', 'flex');

    const grainSel = add(ctrl, 'select', '');
    grainSel.id = 'studyGrain';
    grainSel.setAttribute('aria-label', '研究时序粒度');
    const recKind = current.study?.manifest?.granularity?.kind;
    const recTag = k => (k === recKind ? '（建议）' : '');
    const grainOpts = [];
    const hasSessionBreaks = idx.windows.some(
      w => ['pre', 'half', 'lunch'].includes(w.kind) && ((w.total || 0) > 0 || w.is_complete !== false)
    );
    if (hasSessionBreaks) grainOpts.push(['sessions', '开盘与休市时段']);
    if (idx.cycles.length) grainOpts.push(['cycle', '交易周期' + recTag('cycle')]);
    if (idx.windows.some(w => w.kind === 'half' && w.is_complete !== false)) grainOpts.push(['half', '半日' + recTag('half')]);
    if (idx.windows.some(w => w.kind === 'hour' && w.is_complete !== false)) grainOpts.push(['hour', '小时' + recTag('hour')]);
    if (idx.windows.some(w => w.kind === 'multi' && w.is_complete !== false)) grainOpts.push(['multi', '连续多日' + recTag('multi')]);
    if (!grainOpts.length || !idx.completeCycles.length) grainOpts.push(['days', '自然日']);
    for (const [val, lbl] of grainOpts) grainSel.add(new Option(lbl, val));
    if (!grainOpts.some(([v]) => v === state.grain)) state.grain = grainOpts[0][0];
    grainSel.value = state.grain;
    grainSel.onchange = () => {
      state.grain = grainSel.value;
      state.segmentId = null;
      renderOverview();
    };

    const seg = add(ctrl, 'div', '', 'seg');
    seg.id = 'seg';
    if (!METRIC_META[state.metric]) state.metric = 'S';
    const metricButtons = [['S', 'S 情绪'], ['E', 'E 预期'], ['B', 'B 交易']];
    for (const [k, label] of metricButtons) {
      button(seg, label, () => {
        state.metric = k;
        renderOverview();
      }, state.metric === k ? 'on' : '');
    }

    const legend = add(panel, 'div', '', 'legend');
    legend.id = 'legend';
    const mMeta = METRIC_META[state.metric] || METRIC_META.S;
    const daySeries = (current.days?.length ? current.days : current.post_days) || [];
    const hasPrice = ((state.grain === 'cycle' || state.grain === 'sessions') && idx.cycles.some(w => w.close != null)) ||
      (state.grain === 'days' && daySeries.some(d => d.close != null));
    if (hasPrice) {
      const unit = current.study?.manifest?.is_proxy ? '点' : '元';
      const s1 = add(legend, 'span', '');
      const lineI = add(s1, 'i', '');
      lineI.style.height = '3px';
      lineI.style.width = '17px';
      lineI.style.background = '#345fe3';
      s1.append(document.createTextNode(`收盘价（${unit}）`));
    }
    const sPos = add(legend, 'span', '');
    add(sPos, 'i', '').style.background = '#ef796e';
    sPos.append(document.createTextNode('正向' + mMeta.short));
    const sNeg = add(legend, 'span', '');
    add(sNeg, 'i', '').style.background = '#29ae99';
    sNeg.append(document.createTextNode('负向' + mMeta.short));
    if (state.grain === 'sessions') {
      const sCycle = add(legend, 'span', '');
      const cycI = add(sCycle, 'i', '');
      cycI.style.height = '0';
      cycI.style.width = '16px';
      cycI.style.borderTop = '2px dashed #5b46c9';
      sCycle.append(document.createTextNode('整日周期基准'));
      const sBrk = add(legend, 'span', '');
      const brkI = add(sBrk, 'i', '');
      brkI.style.background = '#eef2fa';
      brkI.style.border = '1px solid #d4dceb';
      sBrk.append(document.createTextNode('非开盘休市（盘前/午休）'));
    } else if (idx.allEvents.length) {
      add(legend, 'span', '◆ 研究事件');
    }

    const chartBox = add(panel, 'div', '');
    chartBox.id = 'chart';
    const hint = add(panel, 'div', '', 'hint');
    hint.id = 'hint';

    const updateHint = (segItem = null) => {
      if (state.grain === 'sessions') {
        const lastPriced = [...idx.cycles].reverse().find(c => c.close != null);
        const unit = current.study?.manifest?.is_proxy ? '点' : '元';
        let txt = lastPriced
          ? `休市→上午→午休→下午连续切分，虚线为当日整周期 ${mMeta.short}，蓝线为每日收盘；最近日线 ${shortDay(lastPriced.trade_date)} 收盘 ${fmtPrice(lastPriced.close)} ${unit}（${fmtPct(lastPriced.pct_chg)}）。`
          : '按开盘与休市连续分段（盘前休市、上午开盘、午休、下午开盘交替）。';
        if (segItem) {
          txt = `已选 ${shortTime(segItem.start)}–${String(segItem.end || '').slice(11, 16)}：发言 ${winTotal(segItem)} 条，${mMeta.label} ${fmt(metricVal(segItem, mMeta.key))}（${metricCount(segItem, mMeta.key)} 条）。` + txt;
        }
        hint.textContent = txt;
      } else if (!idx.completeCycles.length && state.grain === 'days') {
        hint.textContent = `当前无完整交易周期（${REASON_NAMES[current.study?.manifest?.granularity?.reason] || '仅展示自然日讨论'}），浅色柱表示样本少。`;
      } else {
        hint.textContent = '前一交易日 15:00 至当日 15:00 · 点击图中日期切换窗口 · 浅色柱表示样本少，— 表示无计分';
      }
    };

    if (typeof window.SentiChartRender === 'function') {
      window.SentiChartRender(chartBox, current, idx, state, {
        onSelectWindow: wid => {
          state.windowId = wid;
          state.segmentId = null;
          const evts = idx.eventsByWindow.get(wid) || [];
          const pick = evts.find(e => e.eligibility !== 'blocked') || evts[0] || null;
          state.eventId = pick ? pick.event_id : null;
          renderOverview();
        },
        onSelectSegment: (segItem, parentCycle) => {
          if (parentCycle?.window_id) {
            state.windowId = parentCycle.window_id;
            const evts = idx.eventsByWindow.get(parentCycle.window_id) || [];
            const pick = evts.find(e => e.eligibility !== 'blocked') || evts[0] || null;
            state.eventId = pick ? pick.event_id : null;
            const focusEl = get('focus');
            if (focusEl) renderFocusPanel(focusEl);
          }
          updateHint(segItem);
        },
        onOpenWindow: wid => openWindowDrawer(wid),
      });
    } else {
      const msg = idx.cycles.length
        ? `当前共有 ${idx.cycles.length} 个研究周期（${idx.completeCycles.length} 个完整且有行情）。`
        : '暂无研究周期图表数据，请查看下方窗口或自然日明细。';
      add(chartBox, 'div', msg, 'chart-empty');
    }
    updateHint();
  }

  function renderEventsTable(panel) {
    panel.replaceChildren();
    const head = add(panel, 'div', '', 'row');
    const titleWrap = add(head, 'div', '', 'flex');
    add(titleWrap, 'h2', '研究事件');
    const totalN = idx.allEvents.length;
    const revN = idx.browsableEvents.length;
    const blkN = idx.blockedEvents.length;
    add(titleWrap, 'span', `全部 ${totalN} · 可复核 ${revN} · 受限 ${blkN}`, 'tag');
    button(head, '全部窗口 →', () => {
      state.tab = 'windows';
      state.detailMode = 'cycle';
      state.scrollToCurrentRow = true;
      renderNav();
      renderView();
    }, 'plain');

    if (!totalN) {
      add(panel, 'p', current.study?.empty_reason || '该窗口未发现满足条件的事件。', 'sub');
      return;
    }

    const wrap = add(panel, 'div', '', 'table');
    const tbl = add(wrap, 'table', '');
    const thead = add(tbl, 'thead', '');
    const hrow = add(thead, 'tr', '');
    for (const h of ['交易日', '事件', '发言', '净情绪 S', '净预期 E', '净交易 B', '涨跌幅', '状态', '操作']) {
      add(hrow, 'th', h);
    }
    const tbody = add(tbl, 'tbody', '');
    const th = idx.thresholds;
    for (const evt of idx.allEvents) {
      const win = idx.windowMap.get(evt.window_id) || evt.window || {};
      const isSelected = state.eventId === evt.event_id;
      const tr = add(tbody, 'tr', '', isSelected ? 'current' : '');
      tr.dataset.i = evt.event_id;
      tr.tabIndex = 0;
      tr.onclick = () => selectEvent(evt.event_id);
      tr.onkeydown = e => {
        if (e.key === 'Enter') selectEvent(evt.event_id);
      };

      add(tr, 'td', shortDay(evt.trade_date));
      add(add(tr, 'td', ''), 'b', ruleTitle(evt));
      add(tr, 'td', win ? String(winTotal(win)) : '—');

      for (const mk of ['S', 'E', 'B']) {
        const td = add(tr, 'td', '');
        const val = metricVal(win, mk);
        add(td, 'span', fmt(val), tone(val));
        const cnt = metricCount(win, mk);
        add(td, 'small', `(${cnt})` + (isLowSample(win, mk, th) ? ' 样本少' : ''));
      }

      const pctTd = add(tr, 'td', '');
      add(pctTd, 'b', fmtPct(win.pct_chg), tone(win.pct_chg));

      const stTd = add(tr, 'td', '');
      add(stTd, 'span', eligibilityLabel(evt.eligibility),
        evt.eligibility === 'blocked' ? 'badge blocked-badge' : 'badge tag');

      const actTd = add(tr, 'td', '');
      const detBtn = button(actTd, '详情 ›', e => {
        e.stopPropagation();
        openEventDrawer(evt.event_id, detBtn);
      }, 'link');
    }
  }

  const DAILY_STAGE_LABELS = {
    weak: '弱', moderate: '中', strong: '强',
    no_discussion: '没有发言', no_valid_summaries: '无可用日度判断', no_complete_days: '无完整周期',
    complete: '完成', cached: '复用缓存', flagged: '待深查', researched: '已核查',
    missing_price: '缺少当日行情', summary_only: '无需深查', incomplete: '证据链不完整',
    no_matches: '窗口内未检索到相关新闻', unavailable: '新闻服务不可用',
    no_point_in_time_archive: '缺少当时可见的新闻存档',
    possible_underpricing: '可能低估', possible_overpricing: '可能高估',
    explained: '存在合理解释', insufficient: '证据不足',
    disabled: '已关闭', not_needed: '无需佐证', no_evidence: '无可检索发言',
    supports: '新闻支持本地假设', explains: '新闻可解释走势', conflicts: '新闻与假设冲突', matched: '已检索',

    arbitrated: '三阶段裁决',
    review_confirmed: '盲审确认',
    confirmed_single: '单Agent通过',
    draft_only_review_pending: '待复审(保留初稿)',
    draft_only_arbiter_pending: '待终审(保留初稿)',
    offline_cache_miss: '离线未命中',
    request_budget_exhausted: '预算已用完',
    credential_unavailable: '缺少模型凭据',
    model_error: '模型不可用',
    validation_failed: '校验未通过',
  };

  const TRIGGER_LABELS = {
    independent_mode: '独立复核模式',
    rule_event_triggered: '触发规则事件',
    price_sentiment_divergence: '价情背离',
    reply_divergence: '评论区反水',
    intraday_reversal: '上下半日情绪反转',
    concentration_or_author_flip: '热帖/大号集中度风险',
    low_confidence_or_quality_gap: '低置信度或样本缺口',
  };

  function renderDailyJudgmentsTable(panel) {
    panel.replaceChildren();
    const head = add(panel, 'div', '', 'row');
    const titleWrap = add(head, 'div', '', 'flex');
    add(titleWrap, 'h2', '日度总结与错误定价识别');
    add(titleWrap, 'span', `${idx.dailyJudgments.length} 个交易日`, 'tag');
    const hasResearch = idx.dailyJudgments.some(d => d.research);
    if (hasResearch) {
      const leads = idx.dailyJudgments.filter(d =>
        ['possible_overpricing', 'possible_underpricing'].includes(d.research?.direction));
      const jump = add(panel, 'div', '', 'lead-list');
      add(jump, 'b', `方向线索 · ${leads.length} 天`);
      for (const d of leads) {
        const {direction, strength, source} = d.research;
        const tag = source === 'local_only' ? ' · 本地' : ' · 新闻佐证';
        const btn = button(jump, `${d.trade_date.slice(5)} ${DAILY_STAGE_LABELS[direction]} · ${DAILY_STAGE_LABELS[strength]}${tag}`,
          () => openDailyJudgmentDrawer(d.trade_date, btn), 'link');
      }
      add(panel, 'small', '方向是待验证的研究假设。强度指证据支持程度，不能解读为偏差幅度。本地复核可独立完成，新闻只作佐证。');
    }

    const wrap = add(panel, 'div', '', 'table');
    const tbl = add(wrap, 'table', '');
    const hrow = add(add(tbl, 'thead', ''), 'tr', '');
    for (const h of ['交易日', '收盘 / 涨跌', '成交量 / 量比', '净情绪 S', '日度摘要', ...(hasResearch ? ['研究方向', '证据强度', '引用 / 检索'] : ['定价核查']), '操作']) {
      add(hrow, 'th', h);
    }
    const tbody = add(tbl, 'tbody', '');
    const cycleByDate = new Map(idx.cycles.map(c => [c.trade_date, c]));
    for (const dj of idx.dailyJudgments) {
      const cyc = cycleByDate.get(dj.trade_date) || {};
      const isSelected = state.windowId && cyc.window_id === state.windowId;
      const tr = add(tbody, 'tr', '', isSelected ? 'current' : '');
      tr.dataset.i = dj.trade_date;
      tr.tabIndex = 0;
      const focusDay = () => {
        if (cyc.window_id) {
          state.windowId = cyc.window_id;
          state.segmentId = null;
          const evts = idx.eventsByWindow.get(cyc.window_id) || [];
          const pick = evts.find(e => e.eligibility !== 'blocked') || evts[0] || null;
          state.eventId = pick ? pick.event_id : null;
          renderOverview();
        }
      };
      tr.onclick = focusDay;
      tr.onkeydown = e => { if (e.key === 'Enter') focusDay(); };

      add(tr, 'td', shortDay(dj.trade_date));
      const pTd = add(tr, 'td', '');
      add(pTd, 'span', cyc.close != null ? fmtPrice(cyc.close) + ' ' : '— ');
      add(pTd, 'b', fmtPct(cyc.pct_chg), tone(cyc.pct_chg));
      const vTd = add(tr, 'td', '');
      add(vTd, 'span', fmtVol(cyc.vol));
      if (cyc.volume_ratio != null) add(vTd, 'small', `(${Number(cyc.volume_ratio).toFixed(2)}x)`);
      const sVal = winSentiment(cyc);
      add(add(tr, 'td', ''), 'span', fmt(sVal), tone(sVal));
      const summaryCell = add(tr, 'td', '', 'day-brief');
      add(summaryCell, 'b', dj.brief?.headline || dj.final?.regime || '—');
      const result = dj.research?.direction || dj.pricing?.judgment || dj.status;
      const verdict = add(tr, 'td', '');
      if (dj.research) {
        const source = dj.research.source === 'corroborated' ? '本地 + 新闻佐证' : '本地复核';
        add(verdict, 'small', source, 'local-view');
      }
      add(verdict, 'span', DAILY_STAGE_LABELS[result] || result || '—',
        dj.status === 'arbitrated' ? 'badge tag' : 'badge');
      if (hasResearch) {
        add(tr, 'td', DAILY_STAGE_LABELS[dj.research?.strength] || '—');
        add(tr, 'td', dj.tool_trace?.length ?
          `${dj.local_analysis?.evidence_ids?.length || 0} / ${dj.evidence?.length || 0}` : '—');
      }
      const actTd = add(tr, 'td', '');
      const detBtn = button(actTd, '研判详情 ›', e => {
        e.stopPropagation();
        openDailyJudgmentDrawer(dj.trade_date, detBtn);
      }, 'link');
    }
  }

  function renderCoverage(panel, period) {
    const posts = current.post_summary || current.overall;
    if (!posts?.total) return;
    const block = add(panel, 'section', '', 'coverage');
    const header = add(block, 'div', '', 'row');
    add(header, 'b', '全期主帖 · 情绪计分');
    add(header, 'strong', `${posts.scored} / ${posts.total} 条 · ${(100 * posts.scored / posts.total).toFixed(1)}%`);
    const bar = add(block, 'div', '', 'coverage-bar');
    bar.setAttribute('aria-hidden', 'true');
    const filters = add(block, 'div', '', 'coverage-links');
    for (const [label, key, color] of [
      ['积极', 'positive', '#d55149'], ['消极', 'negative', '#008875'], ['中性', 'neutral', '#5476de'],
      ['混合', 'mixed', '#9370d7'], ['无法判断', 'unknown', '#93a2ba'],
      ['无关', 'unrelated', '#c1cad9'], ['待处理', 'pending', '#da932e']
    ]) {
      const n = posts[key] || 0;
      if (!n) continue;
      const part = add(bar, 'i');
      part.style.flex = String(n);
      part.style.background = color;
      const link = button(filters, label + ' ' + n, () =>
        openMessagesDrawer({scope: 'post', sent: label}, link), 'link');
      link.style.setProperty('--dot', color);
    }
    add(block, 'small', '积极、消极和中性计入 S。点击分类查原文，预期和交易行为单独统计。');
    const c = period.counts;
    if (c) {
      add(block, 'small', `完整交易日 · S 与涨跌同号 ${c.same_sign} 天，异号 ${c.opposite_sign} 天，零值或缺失 ${c.zero_or_missing} 天。计分少于 10 条的有 ${c.thin_days} 天。`);
    }
  }

  function renderOverview() {
    const view = get('view');
    view.replaceChildren();
    const grid = add(view, 'div', '', 'grid');
    const chartPanel = add(grid, 'div', '', 'panel');
    chartPanel.id = 'chartPanel';
    const focusPanel = add(grid, 'div', '', 'panel focus');
    focusPanel.id = 'focus';
    if (idx.dailyJudgments.length) {
      const dailyPanel = add(view, 'div', '', 'panel section');
      dailyPanel.id = 'dailyList';
      renderDailyJudgmentsTable(dailyPanel);
    }
    const listPanel = add(view, 'div', '', 'panel section');
    listPanel.id = 'list';

    renderChartPanelSkeleton(chartPanel);
    if (current.study?.period) renderCoverage(chartPanel, current.study.period);
    renderFocusPanel(focusPanel);
    if (current.study?.manifest?.research_path === 'pricing') listPanel.remove();
    else renderEventsTable(listPanel);
  }

  function segmentLabel(w) {
    if (!w) return '—';
    if (w.kind === 'pre') return `盘前 ${shortTime(w.start)}–${String(w.end || '').slice(11, 16)}`;
    if (w.kind === 'session') return `盘中 ${String(w.start || '').slice(11, 16)}–${String(w.end || '').slice(11, 16)}`;
    if (w.kind === 'lunch') return `午休 ${String(w.start || '').slice(11, 16)}–${String(w.end || '').slice(11, 16)}`;
    if (w.kind === 'half') return `半日 ${String(w.start || '').slice(11, 16)}–${String(w.end || '').slice(11, 16)}`;
    if (w.kind === 'hour') return `小时 ${String(w.start || '').slice(11, 16)}–${String(w.end || '').slice(11, 16)}`;
    if (w.kind === 'multi') return `${w.start_trade_date || w.trade_date} 至 ${w.end_trade_date || w.trade_date}（${w.span || w.cycle_count || '?'} 周期）`;
    return w.trade_date || w.day || '—';
  }

  function renderWindowsTab() {
    const view = get('view');
    view.replaceChildren();
    const panel = add(view, 'div', '', 'panel');
    const head = add(panel, 'div', '', 'row');
    add(head, 'h2', '窗口明细');
    const seg = add(head, 'div', '', 'seg');
    for (const [m, lbl] of [['cycle', '交易周期'], ['day', '自然日'], ['segment', '分时段']]) {
      button(seg, lbl, () => {
        state.detailMode = m;
        renderWindowsTab();
      }, state.detailMode === m ? 'on' : '');
    }

    const modeCopy = {
      cycle: '前一交易日 15:00 至当日 15:00（北京时间），含周末。点击任一行可查看窗口复核、子窗口和发言明细。',
      day: '按北京时间零点分日统计全部发言（主帖与评论），首尾可能不完整；非交易日或无日线日期收盘留空。',
      segment: '盘前、盘中小时与午休、半日及连续多日窗口；子窗与日线不重复加总，分段禁止填日线价格。',
    };
    add(panel, 'p', modeCopy[state.detailMode] || '', 'copy');

    let rows = [];
    if (state.detailMode === 'day') {
      const daySource = (current.days?.length ? current.days : current.post_days) || [];
      rows = daySource.slice().reverse();
    } else if (state.detailMode === 'segment') {
      const segCtrl = add(panel, 'div', '', 'controls-bar');
      const subTypeSel = add(segCtrl, 'select', '');
      subTypeSel.setAttribute('aria-label', '选择分段类型');
      for (const [k, l] of [['intra', '盘前 / 小时 / 午休'], ['half', '半日'], ['multi', '连续多日'], ['all', '全部子窗']]) {
        subTypeSel.add(new Option(l, k));
      }
      state.segSubMode = state.segSubMode || 'intra';
      subTypeSel.value = state.segSubMode;
      subTypeSel.onchange = () => {
        state.segSubMode = subTypeSel.value;
        renderWindowsTab();
      };

      const segDates = [...new Set(
        idx.windows
          .filter(w => ['pre', 'session', 'hour', 'lunch', 'half'].includes(w.kind))
          .map(w => w.trade_date)
          .filter(Boolean)
      )].sort().reverse();

      if (state.segSubMode !== 'multi' && segDates.length) {
        const curWin = state.windowId ? idx.windowMap.get(state.windowId) : null;
        if (!state.segTradeDate || !segDates.includes(state.segTradeDate)) {
          state.segTradeDate = (curWin && segDates.includes(curWin.trade_date)) ? curWin.trade_date : segDates[0];
        }
        const dateSel = add(segCtrl, 'select', '');
        dateSel.setAttribute('aria-label', '选择交易日');
        for (const d of segDates) dateSel.add(new Option(d, d));
        dateSel.value = state.segTradeDate;
        dateSel.onchange = () => {
          state.segTradeDate = dateSel.value;
          renderWindowsTab();
        };
      }

      if (state.segSubMode === 'multi') {
        rows = idx.windows
          .filter(w => w.kind === 'multi')
          .sort((a, b) => (b.end_trade_date || b.trade_date || '').localeCompare(a.end_trade_date || a.trade_date || '') ||
                          Number(a.span || 0) - Number(b.span || 0));
      } else {
        const allowedKinds = state.segSubMode === 'half'
          ? ['half']
          : state.segSubMode === 'all'
            ? ['pre', 'session', 'hour', 'lunch', 'half']
            : ['pre', 'hour', 'lunch'];
        rows = idx.windows
          .filter(w => allowedKinds.includes(w.kind) && (!state.segTradeDate || w.trade_date === state.segTradeDate))
          .sort((a, b) => (a.start || '').localeCompare(b.start || '') || (b.end || '').localeCompare(a.end || ''));
      }
    } else {
      rows = idx.cycles.slice().reverse();
    }

    if (!rows.length) {
      add(panel, 'p', '当前口径下没有可展示的窗口明细。', 'sub');
      return;
    }

    const wrap = add(panel, 'div', '', 'table');
    const tbl = add(wrap, 'table', '');
    const hrow = add(add(tbl, 'thead', ''), 'tr', '');
    for (const h of ['时间', '发言', '净情绪 S', '净预期 E', '净交易 B', '收盘', '涨跌幅', '成交量 / 量比', '覆盖状态']) {
      add(hrow, 'th', h);
    }
    const tbody = add(tbl, 'tbody', '');
    const th = idx.thresholds;
    let activeTr = null;
    for (const r of rows) {
      const isSelected = state.windowId && r.window_id === state.windowId;
      const tr = add(tbody, 'tr', '', isSelected ? 'current' : '');
      if (isSelected) activeTr = tr;
      if (r.window_id) {
        tr.dataset.i = r.window_id;
        tr.tabIndex = 0;
        tr.onclick = () => openWindowDrawer(r.window_id, tr);
        tr.onkeydown = e => {
          if (e.key === 'Enter') openWindowDrawer(r.window_id, tr);
        };
      } else if (r.day) {
        tr.dataset.i = r.day;
        tr.tabIndex = 0;
        tr.onclick = () => openMessagesDrawer({ day: r.day, scope: 'all' }, tr);
        tr.onkeydown = e => {
          if (e.key === 'Enter') openMessagesDrawer({ day: r.day, scope: 'all' }, tr);
        };
      }
      const timeLbl = r.day || (r.kind === 'cycle' ? r.trade_date : segmentLabel(r));
      add(tr, 'td', timeLbl);
      add(tr, 'td', String(winTotal(r)));
      for (const mk of ['S', 'E', 'B']) {
        const td = add(tr, 'td', '');
        const val = metricVal(r, mk);
        add(td, 'span', fmt(val), tone(val));
        add(td, 'small', `(${metricCount(r, mk)})` + (isLowSample(r, mk, th) ? ' 样本少' : ''));
      }
      const isPriceWin = r.kind === 'cycle' || Boolean(r.day);
      add(tr, 'td', isPriceWin ? fmtPrice(r.close) : '—');
      add(add(tr, 'td', ''), 'b', isPriceWin ? fmtPct(r.pct_chg) : '—', isPriceWin ? tone(r.pct_chg) : '');
      const volTd = add(tr, 'td', '');
      if (isPriceWin && r.vol != null) {
        add(volTd, 'span', fmtVol(r.vol));
        if (r.volume_ratio != null) add(volTd, 'small', `(${Number(r.volume_ratio).toFixed(2)}x)`);
      } else {
        add(volTd, 'span', '—');
      }
      const statusText = r.day
        ? (r.close != null ? '有日线' : '无日线')
        : (r.coverage_status === 'partial' || r.is_complete === false ? '覆盖不完整' : '完整');
      add(tr, 'td', statusText);
    }
    if (activeTr && state.scrollToCurrentRow) {
      state.scrollToCurrentRow = false;
      activeTr.scrollIntoView({ block: 'nearest' });
    }
  }

  function renderAuthorsTab() {
    const view = get('view');
    view.replaceChildren();
    const rows = current.author_comparisons || [];
    const total = rows[0];
    const hasMeta = Boolean(total && (total.keyed || total.verified_scored || total.fans_scored));
    const pair = add(view, 'div', '', 'pair');
    const left = add(pair, 'div', '', 'panel');

    let titleText = '作者资料不足，无法比较降权影响';
    if (hasMeta && total.S != null && total.S_combined != null) {
      const sRaw = Number(total.S);
      const sComb = Number(total.S_combined);
      if (Math.abs(sRaw) < 0.01 && Math.abs(sComb) < 0.01) {
        titleText = '原始与综合净情绪均在零附近';
      } else if ((sRaw > 0 && sComb < 0) || (sRaw < 0 && sComb > 0)) {
        titleText = '作者降权与剔除官方后，净情绪方向翻转';
      } else {
        titleText = '作者降权前后，净情绪方向一致';
      }
    }
    add(left, 'h2', titleText);

    if (!hasMeta) {
      add(left, 'p', '当前样本缺少作者键、认证状态或粉丝数资料，无法比较作者降权与官方剔除效果。', 'copy');
    } else {
      const keyPct = total.scored ? ((100 * total.keyed) / total.scored).toFixed(1) + '%' : '—';
      const profPct = total.scored ? ((100 * total.profile_scored) / total.scored).toFixed(1) + '%' : '—';
      add(left, 'p', `列表主帖计分 ${total.scored} 条 · 独立作者 ${total.authors ?? '—'} 位 · 作者键覆盖 ${keyPct} · 完整资料覆盖 ${profPct}`, 'copy');

      const items = [
        ['原始 S', total.S, true],
        ['同日重复发言降权（1/√n）', total.keyed ? total.S_sqrt : null, false],
        ['每人每天一票（1/n）', total.keyed ? total.S_equal_day : null, false],
        ['排除明确官方账号', total.verified_scored ? total.S_no_official : null, false],
        ['排官方并降频', (total.keyed || total.verified_scored) ? total.S_no_official_sqrt : null, false],
        ['再折减高粉长文（综合）', (total.keyed || total.verified_scored || total.fans_scored) ? total.S_combined : null, true],
      ];
      const maxAbs = Math.max(0.25, ...items.map(x => (x[1] == null ? 0 : Math.abs(Number(x[1])))));
      for (const [label, val, primary] of items) {
        const row = add(left, 'div', '', 'row');
        add(row, 'span', label);
        add(row, 'b', fmt(val, 4), tone(val));
        const track = add(left, 'div', '', 'swatch-zero');
        if (val != null && Number.isFinite(Number(val))) {
          const n = Number(val);
          const pct = Math.min(50, (Math.abs(n) / maxAbs) * 50);
          const bar = add(track, 'i', '', n >= 0 ? 'pos-bar' : 'neg-bar');
          bar.style.width = Math.max(1, pct).toFixed(2) + '%';
          bar.style.left = (n >= 0 ? 50 : 50 - pct).toFixed(2) + '%';
          if (!primary) bar.style.opacity = '0.72';
        }
      }
    }

    const right = add(pair, 'div', '', 'panel');
    add(right, 'h2', '如何理解差异');
    const rules = current.limits?.author_rules || { long_chars: 1000, min_fans: 10000, long_weight: 0.8, official_markers: ['官方账号', '官方帐号', '官方发布'] };
    if (hasMeta) {
      add(right, 'p', `比较第 1 行原始 S（${fmt(total.S, 4)}）与第 6 行综合净情绪（${fmt(total.S_combined, 4)}）。只凭单一口径无法证明哪种更接近市场真实共识，但方向翻转或大幅变化说明少数高频或大号影响显著。`, 'copy');
      const gaps = [];
      if (!total.keyed) gaps.push('缺少作者键，未执行同日重复发言降权');
      if (!total.verified_scored) gaps.push('缺少认证资料，未剔除官方账号');
      if (!total.fans_scored) gaps.push('缺少粉丝数资料，未折减高粉长文');
      if (gaps.length) add(right, 'p', '当前资料缺口：' + gaps.join('；') + '。', 'study-status-banner');
    } else {
      add(right, 'p', '未获取到作者键与主页认证资料时，作者对照保留缺口提示，不进行推测。', 'copy');
    }
    const qBox = add(right, 'div', '', 'question');
    add(qBox, 'b', '权重与识别规则（与后端常量一致）');
    add(qBox, 'span', `重复发言按北京时间自然日降权（1/√n 或 1/n）；官方账号须经认证且标识属于 ${rules.official_markers.join(' / ')}；高粉长文为排除官方后粉丝 ≥ ${rules.min_fans} 且去转述正文 ≥ ${rules.long_chars} 字的发言，权重乘 ${rules.long_weight}。`);

    if (rows.length) {
      const tablePanel = add(view, 'div', '', 'panel section');
      add(tablePanel, 'h2', '全期与逐日作者对照明细');
      add(tablePanel, 'p', '点击任意自然日行可进入该日原文核查。', 'sub');
      const wrap = add(tablePanel, 'div', '', 'table');
      const tbl = add(wrap, 'table', '');
      const hr = add(add(tbl, 'thead', ''), 'tr', '');
      for (const h of ['日期', '计分', '有作者', '资料齐全', '官方', '高粉长文', '原始 S', '仅降频', '每人一票', '仅排官方', '排官方并降频', '综合']) {
        add(hr, 'th', h);
      }
      const tb = add(tbl, 'tbody', '');
      for (const r of rows) {
        const isDay = r.day && r.day !== '全期';
        const tr = add(tb, 'tr', '', r.day === '全期' ? 'current' : '');
        if (isDay) {
          tr.dataset.i = r.day;
          tr.tabIndex = 0;
          tr.onclick = () => openMessagesDrawer({ day: r.day, scope: 'post' }, tr);
          tr.onkeydown = e => { if (e.key === 'Enter') openMessagesDrawer({ day: r.day, scope: 'post' }, tr); };
        }
        const vals = [
          r.day,
          r.scored,
          r.keyed,
          r.profile_scored,
          r.verified_scored ? r.official_scored : '—',
          r.fans_scored ? r.long_scored : '—',
          fmt(r.S, 4),
          fmt(r.keyed ? r.S_sqrt : null, 4),
          fmt(r.keyed ? r.S_equal_day : null, 4),
          fmt(r.verified_scored ? r.S_no_official : null, 4),
          fmt((r.keyed || r.verified_scored) ? r.S_no_official_sqrt : null, 4),
          fmt((r.keyed || r.verified_scored || r.fans_scored) ? r.S_combined : null, 4),
        ];
        for (const v of vals) add(tr, 'td', v == null ? '—' : String(v));
      }
    }
  }

  const MISSING_NAMES = {
    market: '市场基准', industry: '行业基准', history: '历史样本',
    fundamentals: '基本面资料', timing: '时间顺序', authors: '作者覆盖',
    volume: '成交量', sample: '样本量', intraday: '盘中数据',
  };

  const AXES = {
    sent: ['投资情绪', '积极', '消极'],
    price: ['价格预期', '看涨', '看跌'],
    trade: ['当前交易', '买入或加仓', '卖出或减仓'],
  };
  const PAIR_DEFS = [['sent', 'price'], ['sent', 'trade'], ['price', 'trade']];
  const RELATION_CHECKS = new Map();
  const RELATION_LABELS = [];
  const paired = (r, a, b) => !!(r.signs?.[a] && r.signs?.[b]);
  for (const [a, b] of PAIR_DEFS) {
    const key = a + '_' + b;
    const label = AXES[a][0] + ' × ' + AXES[b][0];
    RELATION_CHECKS.set(key, r => paired(r, a, b));
    RELATION_LABELS.push([key, label]);
    RELATION_CHECKS.set(key + '_diff', r => paired(r, a, b) && r.signs[a] !== r.signs[b]);
    RELATION_LABELS.push([key + '_diff', label + ' · 反向']);
    for (const x of [1, -1]) {
      for (const y of [1, -1]) {
        const subId = key + x + ',' + y;
        RELATION_CHECKS.set(subId, r => r.signs?.[a] === x && r.signs?.[b] === y);
        RELATION_LABELS.push([subId, AXES[a][x > 0 ? 1 : 2] + ' × ' + AXES[b][y > 0 ? 1 : 2]]);
      }
    }
  }
  RELATION_CHECKS.set('triple', r => Object.keys(r.signs || {}).length === 3);
  RELATION_LABELS.push(['triple', '三项都有方向']);
  RELATION_CHECKS.set('triple_diff', r => RELATION_CHECKS.get('triple')(r) && new Set(Object.values(r.signs || {})).size > 1);
  RELATION_LABELS.push(['triple_diff', '三项未完全同向']);

  const isTradeMsg = r => r.action_time === '当前' && ['买入', '加仓', '卖出', '减仓'].includes(r.action);
  const hasActionMsg = r => r.action && r.action !== '无';
  function matchAction(r, val) {
    if (val === 'yes') return hasActionMsg(r);
    if (val === 'trade') return isTradeMsg(r);
    return !val || r.action === val;
  }
  function matchScope(r, scope) {
    if (scope === 'post') return r.message_type === 'post';
    if (scope === 'reply') return r.message_type !== 'post';
    return true;
  }

  function computeStatsFromMessages(list) {
    let pos = 0, neg = 0, neu = 0, mix = 0;
    let pup = 0, pdown = 0, pflat = 0;
    let buy = 0, addC = 0, sell = 0, reduce = 0, hold = 0, wait = 0, expressed = 0;
    const pairCounts = { sent_price_n: 0, sent_price_diff: 0, sent_trade_n: 0, sent_trade_diff: 0, price_trade_n: 0, price_trade_diff: 0, triple_n: 0, triple_same: 0, triple_diff: 0 };
    for (const r of list) {
      if (r.sentiment === '待处理') continue;
      if (r.sentiment === '积极') pos++;
      else if (r.sentiment === '消极') neg++;
      else if (r.sentiment === '中性') neu++;
      else if (r.sentiment === '混合') mix++;
      if (r.price === '涨') pup++;
      else if (r.price === '跌') pdown++;
      else if (r.price === '平') pflat++;
      if (hasActionMsg(r)) expressed++;
      if (r.action_time === '当前') {
        if (r.action === '买入') buy++;
        else if (r.action === '加仓') addC++;
        else if (r.action === '卖出') sell++;
        else if (r.action === '减仓') reduce++;
        else if (r.action === '持有') hold++;
        else if (r.action === '观望') wait++;
      }
      for (const [a, b] of PAIR_DEFS) {
        if (paired(r, a, b)) {
          pairCounts[a + '_' + b + '_n']++;
          if (r.signs[a] !== r.signs[b]) pairCounts[a + '_' + b + '_diff']++;
        }
      }
      if (RELATION_CHECKS.get('triple')(r)) {
        pairCounts.triple_n++;
        if (RELATION_CHECKS.get('triple_diff')(r)) pairCounts.triple_diff++;
        else pairCounts.triple_same++;
      }
    }
    const scored = pos + neg + neu;
    const E_n = pup + pdown + pflat;
    const B_n = buy + addC + sell + reduce;
    return {
      total: list.length, positive: pos, negative: neg, neutral: neu, mixed: mix, scored,
      S: scored ? (pos - neg) / scored : null,
      price_up: pup, price_down: pdown, price_flat: pflat, E_n,
      E: E_n ? (pup - pdown) / E_n : null,
      buy, add: addC, sell, reduce, hold, wait, B_n,
      B: B_n ? (buy + addC - sell - reduce) / B_n : null,
      expressed,
      ...pairCounts,
    };
  }

  function renderEvidenceTab() {
    const view = get('view');
    view.replaceChildren();
    const ps = current.post_summary || current.overall || {};
    const cov = current.coverage || {};
    const msgs = current.messages || [];
    const truncatedCount = msgs.filter(m => m.is_truncated).length;
    const authorTotal = (current.author_comparisons || [])[0];

    const pair = add(view, 'div', '', 'pair');
    const left = add(pair, 'div', '', 'panel');
    add(left, 'h2', '全期计分依据');
    add(left, 'p', '同一条主帖可同时表达情绪、价格预期和自述交易，三组条数不可直接相加。', 'copy');
    for (const [title, text] of [
      [`净情绪 · ${ps.scored ?? 0} 条`, `积极 ${ps.positive ?? 0}　消极 ${ps.negative ?? 0}　中性 ${ps.neutral ?? 0}（混合 ${ps.mixed ?? 0} 不计分）`],
      [`净预期 · ${ps.E_n ?? 0} 条`, `涨 ${ps.price_up ?? 0}　跌 ${ps.price_down ?? 0}　平 ${ps.price_flat ?? 0}`],
      [`净交易倾向 · ${ps.B_n ?? 0} 条`, `买入 ${ps.buy ?? 0}　加仓 ${ps.add ?? 0}　卖出 ${ps.sell ?? 0}　减仓 ${ps.reduce ?? 0}`],
    ]) {
      const q = add(left, 'div', '', 'question');
      add(q, 'b', title);
      add(q, 'span', text);
    }
    add(left, 'small', `持有 ${ps.hold ?? 0} 条、观望 ${ps.wait ?? 0} 条均不计入净交易倾向 B。`);

    const right = add(pair, 'div', '', 'panel');
    add(right, 'h2', '原文与资料覆盖');
    const availText = msgs.length
      ? `已内嵌 ${msgs.length} 条原文（列表主帖 ${current.posts ?? 0} 条，楼内回复 ${current.replies ?? 0} 条）。`
      : '当前报告未包含原始发言正文（脱敏样例或空样本）。';
    add(right, 'p', availText, 'copy');
    const covBox = add(right, 'div', '', 'question');
    add(covBox, 'b', '数据核查摘要');
    const authCov = authorTotal
      ? `作者键 ${authorTotal.keyed}/${authorTotal.scored} · 完整资料 ${authorTotal.profile_scored}/${authorTotal.scored}`
      : '无作者资料';
    const rangeStr = (cov.posts_range || []).length === 2
      ? `${cov.posts_range[0].slice(0, 16).replace('T', ' ')} 至 ${cov.posts_range[1].slice(0, 16).replace('T', ' ')}`
      : '—';
    add(covBox, 'span', `待处理 ${ps.pending ?? 0} 条 · 来源截断 ${truncatedCount} 条 · ${authCov} · 主帖时间 ${rangeStr}`);
    const openBtn = button(right, '打开原文检索抽屉 →', () => openMessagesDrawer({ scope: state.filters.scope }, openBtn), 'primary');
    openBtn.disabled = !msgs.length;

    // Migrated interactive relation matrix & action inspection
    const relPanel = add(view, 'div', '', 'panel section');
    relPanel.id = 'relationsPanel';
    const rHead = add(relPanel, 'div', '', 'row');
    add(rHead, 'h2', '情绪、价格预期与交易');
    const rCtrl = add(rHead, 'div', '', 'flex');

    const scopeSel = add(rCtrl, 'select', '');
    scopeSel.id = 'evidenceScope';
    scopeSel.setAttribute('aria-label', '核查发言范围');
    scopeSel.add(new Option('全部发言', 'all'));
    scopeSel.add(new Option('列表主帖', 'post'));
    if (current.replies > 0) scopeSel.add(new Option('楼内回复', 'reply'));
    scopeSel.value = state.filters.scope || 'all';

    const periodSel = add(rCtrl, 'select', '');
    periodSel.id = 'evidencePeriod';
    periodSel.setAttribute('aria-label', '核查日期');
    periodSel.add(new Option('全期汇总', ''));
    for (const d of ((current.days?.length ? current.days : current.post_days) || [])) {
      periodSel.add(new Option(d.day, d.day));
    }
    periodSel.value = state.evidenceDay || '';

    const signalsBox = add(relPanel, 'div', '', 'signals-grid');
    const pairsBox = add(relPanel, 'div', '', 'pairs-tabs');
    const jointBox = add(relPanel, 'div', '', 'joint-grid');
    const matrixBox = add(jointBox, 'div', '', 'matrix-grid');
    const readingBox = add(jointBox, 'div', '');
    const actionBar = add(relPanel, 'div', '', 'controls-bar');

    state.activePairIdx = state.activePairIdx ?? 0;

    const drawMatrix = () => {
      for (const box of [signalsBox, pairsBox, matrixBox, readingBox, actionBar]) box.replaceChildren();
      const scope = scopeSel.value;
      const day = periodSel.value;
      state.filters.scope = scope;
      state.evidenceDay = day;

      const scopedMsgs = msgs.filter(r => matchScope(r, scope) && (!day || r.published_at.slice(0, 10) === day));
      const d = computeStatsFromMessages(scopedMsgs);

      const sigDetails = [
        `积极 ${d.positive} · 消极 ${d.negative} · 中性 ${d.neutral}`,
        `涨 ${d.price_up} · 跌 ${d.price_down} · 平 ${d.price_flat}`,
        `买入及加仓 ${d.buy + d.add} · 卖出及减仓 ${d.sell + d.reduce}`,
      ];
      [['S', '净情绪', d.S], ['E', '净预期', d.E], ['B', '净交易倾向', d.B]].forEach(([k, lbl, val], i) => {
        const cell = add(signalsBox, 'div', '');
        add(cell, 'span', `${lbl} ${k}`);
        add(cell, 'strong', fmt(val), tone(val));
        add(cell, 'span', sigDetails[i], 'sub');
      });

      PAIR_DEFS.forEach(([a, b], i) => {
        const tab = button(pairsBox, `${AXES[a][0]} × ${AXES[b][0]}  ${d[a + '_' + b + '_n']}`, () => {
          state.activePairIdx = i;
          drawMatrix();
        });
        tab.setAttribute('aria-pressed', String(i === state.activePairIdx));
      });

      const [a, b] = PAIR_DEFS[state.activePairIdx];
      const key = a + '_' + b;
      const pairedRows = scopedMsgs.filter(RELATION_CHECKS.get(key));
      add(matrixBox, 'span', '单位 · 条', 'sub');
      for (const lbl of AXES[b].slice(1)) add(matrixBox, 'span', lbl);
      for (const x of [1, -1]) {
        const leftLbl = AXES[a][x > 0 ? 1 : 2];
        add(matrixBox, 'span', leftLbl);
        for (const y of [1, -1]) {
          const id = key + x + ',' + y;
          const cnt = pairedRows.filter(RELATION_CHECKS.get(id)).length;
          const cellBtn = button(matrixBox, String(cnt), () => openMessagesDrawer({ day, relation: id, scope }, cellBtn), x === y ? 'aligned' : 'opposed');
          cellBtn.disabled = !cnt;
          cellBtn.setAttribute('aria-label', `${leftLbl} × ${AXES[b][y > 0 ? 1 : 2]} ${cnt} 条`);
          cellBtn.style.setProperty('--shade', String(cnt && pairedRows.length ? 0.09 + (0.42 * cnt) / pairedRows.length : 0.04));
        }
      }

      const n = d[key + '_n'];
      const diff = d[key + '_diff'];
      add(readingBox, 'strong', n ? `同向 ${n - diff} 条 · 反向 ${diff} 条` : '暂无可配对发言');
      add(readingBox, 'div', `当前范围共 ${d.total} 条发言，${n} 条同时表达这两个方向。`, 'sub');
      if (n) {
        const b1 = button(readingBox, '查看配对原文', () => openMessagesDrawer({ day, relation: key, scope }, b1), 'link');
      }
      if (diff) {
        const b2 = button(readingBox, '查看反向原文', () => openMessagesDrawer({ day, relation: key + '_diff', scope }, b2), 'link');
      }
      const triple = add(readingBox, 'div', '', 'triple');
      add(triple, 'span', `三项都有方向 ${d.triple_n} 条，完全同向 ${d.triple_same} 条。`);
      if (d.triple_n) {
        const b3 = button(triple, '查看原文', () => openMessagesDrawer({ day, relation: 'triple', scope }, b3), 'link');
      }
      if (d.triple_diff) {
        const b4 = button(triple, `查看分歧 ${d.triple_diff} 条`, () => openMessagesDrawer({ day, relation: 'triple_diff', scope }, b4), 'link');
      }

      add(actionBar, 'span', `行为核查（共 ${d.expressed} 条行为候选）：`, 'sub');
      for (const [lbl, val] of [['有行为', 'yes'], ['当前买卖', 'trade'], ['持有', '持有'], ['观望', '观望']]) {
        const cnt = scopedMsgs.filter(r => matchAction(r, val)).length;
        if (cnt) {
          const ab = button(actionBar, `${lbl} ${cnt}`, () => openMessagesDrawer({ day, action: val, scope }, ab));
        }
      }
    };

    scopeSel.onchange = drawMatrix;
    periodSel.onchange = drawMatrix;
    drawMatrix();
  }

  function renderView() {
    if (state.tab === 'overview') renderOverview();
    else if (state.tab === 'windows') renderWindowsTab();
    else if (state.tab === 'authors') renderAuthorsTab();
    else renderEvidenceTab();
  }

  function openDrawerWith(title, buildFn, trigger = null) {
    const dialog = get('drawer');
    if (!dialog.open && trigger) lastTrigger = trigger;
    state.drawerStack.push({ title, buildFn });
    renderTopDrawer();
    if (!dialog.open) dialog.showModal();
  }

  function renderTopDrawer() {
    const top = state.drawerStack.at(-1);
    if (!top) {
      get('drawer').close();
      return;
    }
    get('drawerTitle').textContent = top.title;
    const body = get('drawerBody');
    body.replaceChildren();
    if (state.drawerStack.length > 1) {
      button(body, '← 返回上一层', () => {
        state.drawerStack.pop();
        renderTopDrawer();
      }, 'link');
    }
    top.buildFn(body);
    get('drawer').scrollTop = 0;
  }

  function appendSimpleTable(parent, headers, rowsData) {
    const wrap = add(parent, 'div', '', 'table');
    const tbl = add(wrap, 'table', '');
    const hr = add(add(tbl, 'thead', ''), 'tr', '');
    for (const h of headers) add(hr, 'th', h);
    const tb = add(tbl, 'tbody', '');
    for (const row of rowsData) {
      const tr = add(tb, 'tr', '');
      for (const cell of row) {
        if (cell && typeof cell === 'object' && 'text' in cell) {
          add(tr, 'td', cell.text, cell.cls || '');
        } else {
          add(tr, 'td', cell == null ? '—' : String(cell));
        }
      }
    }
    return wrap;
  }

  function appendWindowSections(body, win, opts = {}) {
    if (!win) return;
    const covTxt = (win.coverage_status === 'partial' || win.is_complete === false) ? '覆盖不完整' : '完整';
    add(body, 'small', `${shortTime(win.start)} – ${shortTime(win.end)}　北京时间 · ${covTxt}`);

    // 2. Counts breakdown
    const countsParts = [];
    if (win.positive != null) countsParts.push(`积极 ${win.positive} / 消极 ${win.negative ?? 0} / 中性 ${win.neutral ?? 0}`);
    if (win.price_up != null) countsParts.push(`看涨 ${win.price_up} / 看跌 ${win.price_down ?? 0} / 持平 ${win.price_flat ?? 0}`);
    if (win.buy != null) countsParts.push(`买入 ${win.buy} / 加仓 ${win.add ?? 0} / 卖出 ${win.sell ?? 0} / 减仓 ${win.reduce ?? 0}`);
    const scopeDetail = (win.reply_total || 0) > 0 ? `（主帖 ${win.total ?? 0} / 评论 ${win.reply_total}）` : '';
    add(body, 'p', `${winTotal(win)} 条发言${scopeDetail}${countsParts.length ? '：' + countsParts.join('；') : ''}。` +
      (win.B_n ? '' : '没有可计入 B 的自述买卖，零分母不能推断为观望。'));

    // 3. Three metrics table
    const th = idx.thresholds;
    const sTop = winSentiment(win);
    appendSimpleTable(body, ['净情绪 S', '净预期 E', '净交易 B'], [[
      { text: `${fmt(sTop)} (${winScored(win)})` + (isLowSample(win, 'S', th) ? ' 样本少' : ''), cls: tone(sTop) },
      { text: `${fmt(win.E)} (${win.E_n ?? 0})` + (isLowSample(win, 'E', th) ? ' 样本少' : ''), cls: tone(win.E) },
      { text: `${fmt(win.B)} (${win.B_n ?? 0})` + (isLowSample(win, 'B', th) ? ' 样本少' : ''), cls: tone(win.B) },
    ]]);

    // 4. Market & benchmark + trend context
    if (win.kind === 'cycle') {
      const mParts = [];
      if (win.close != null) mParts.push(`收盘 ${fmtPrice(win.close)}`);
      if (win.pct_chg != null) mParts.push(`日涨跌 ${fmtPct(win.pct_chg)}`);
      if (win.vol != null) mParts.push(`成交量 ${fmtVol(win.vol)}`);
      if (win.amount != null) mParts.push(`成交额 ${fmtVol(win.amount)}`);
      if (win.volume_ratio != null) mParts.push(`量比 ${Number(win.volume_ratio).toFixed(2)}x`);
      if (win.turnover_rate != null) mParts.push(`换手 ${Number(win.turnover_rate).toFixed(2)}%`);
      if (win.am_pct_chg != null) mParts.push(`上午 ${fmtPct(win.am_pct_chg)}`);
      if (win.pm_pct_chg != null) mParts.push(`下午 ${fmtPct(win.pm_pct_chg)}`);
      if (win.gap_pct != null) mParts.push(`开盘缺口 ${fmtPct(win.gap_pct)}`);
      if (win.intraday_pct != null) mParts.push(`日内 ${fmtPct(win.intraday_pct)}`);
      if (win.ret_5d_pct != null) mParts.push(`5日 ${fmtPct(win.ret_5d_pct)}`);
      if (win.ret_20d_pct != null) mParts.push(`20日 ${fmtPct(win.ret_20d_pct)}`);
      if (win.streak_days) mParts.push(`连${win.streak_days > 0 ? '涨' : '跌'} ${Math.abs(win.streak_days)} 天`);
      if (win.market_pct != null) mParts.push(`市场基准 ${fmtPct(win.market_pct)}`);
      if (win.excess_market_pp != null) mParts.push(`相对市场 ${fmt(win.excess_market_pp, 2)} pp`);
      if (win.industry_pct != null) mParts.push(`行业基准 ${fmtPct(win.industry_pct)}`);
      if (win.excess_industry_pp != null) mParts.push(`相对行业 ${fmt(win.excess_industry_pp, 2)} pp`);
      add(body, 'p', mParts.length ? mParts.join(' · ') + '。' : `当日行情状态：${MARKET_NAMES[win.market_event_status] || win.market_event_status || '暂无行情'}。`);
    }

    // 4b. Reply & propagation structure metrics
    if ((win.reply_total || 0) > 0 || win.S_all != null) {
      add(body, 'h4', '评论区传播结构');
      appendSimpleTable(
        body,
        ['主帖 S_post', '纯评论 S_reply', '主评反水', '楼中楼占比', '热帖 HHI', '老帖复活', '赞加权 S'],
        [[
          { text: `${fmt(win.S)} (${win.scored ?? 0})`, cls: tone(win.S) },
          { text: `${fmt(win.S_reply)} (${win.reply_scored ?? 0})`, cls: tone(win.S_reply) },
          { text: fmt(win.reply_divergence), cls: tone(win.reply_divergence) },
          win.nested_ratio == null ? '—' : `${(Number(win.nested_ratio) * 100).toFixed(0)}%`,
          win.thread_hhi == null ? '—' : Number(win.thread_hhi).toFixed(2),
          win.reactivated_threads == null ? '—' : String(win.reactivated_threads),
          { text: fmt(win.S_like_weighted), cls: tone(win.S_like_weighted) },
        ]]
      );
    }

    // 5. Sub-windows table
    const subWindows = idx.windows
      .filter(w => w.trade_date === win.trade_date && ['pre', 'half', 'lunch', 'session', 'hour'].includes(w.kind))
      .sort((a, b) => (a.start || '').localeCompare(b.start || '') || (b.end || '').localeCompare(a.end || ''));
    if (subWindows.length) {
      add(body, 'h4', '分时段核查');
      add(body, 'small', '盘中为小时段与午休之和，括号内为计分条数。');
      appendSimpleTable(
        body,
        ['时段', '发言', 'S', 'E', 'B'],
        subWindows.map(sw => {
          const swS = winSentiment(sw);
          return [
            segmentLabel(sw),
            winTotal(sw),
            { text: `${fmt(swS)} (${winScored(sw)})`, cls: tone(swS) },
            { text: `${fmt(sw.E)} (${sw.E_n ?? 0})`, cls: tone(sw.E) },
            { text: `${fmt(sw.B)} (${sw.B_n ?? 0})`, cls: tone(sw.B) },
          ];
        })
      );
    }

    // 6. Related events (when in window drawer)
    if (!opts.isEvent && win.window_id) {
      const evts = idx.eventsByWindow.get(win.window_id) || [];
      if (evts.length) {
        add(body, 'h4', '关联事件');
        for (const ev of evts) {
          const eb = button(body, `${ruleTitle(ev)}（${eligibilityLabel(ev.eligibility)}） →`, () => openEventDrawer(ev.event_id), 'link');
          eb.style.display = 'block';
        }
      }
    }

    // 7. View all posts in this window (strictly by target + post + time range, NOT Q uids)
    if (win.start && win.end) {
      const hasAnyPosts = (current.messages || []).some(m => m.message_type === 'post');
      const winPostsBtn = button(body, '查看本窗所有主帖 →', () => openMessagesDrawer({
        intent: 'window',
        start: win.start,
        end: win.end,
        scope: 'post',
      }), '');
      if (!hasAnyPosts) {
        winPostsBtn.disabled = true;
        winPostsBtn.title = '当前报告未包含原始主帖正文';
      }
    }
  }

  function openEventDrawer(eventId, trigger = null) {
    const evt = idx.eventMap.get(eventId);
    if (!evt) return;
    const win = idx.windowMap.get(evt.window_id) || evt.window || {};
    openDrawerWith('事件详情 · ' + shortDay(evt.trade_date), body => {
      const badgeCls = evt.eligibility === 'blocked' ? 'badge blocked-badge' : 'badge tag';
      add(body, 'span', `${eligibilityLabel(evt.eligibility)} · ${(evt.rules || []).join(', ')}`, badgeCls);
      add(body, 'h3', ruleTitle(evt));
      add(body, 'p', buildEventSummaryText(evt, win));
      if (evt.reason_codes?.length) {
        add(body, 'p', '状态说明：' + evt.reason_codes.map(c => REASON_NAMES[c] || c).join(' · '), 'sub');
      }

      if (evt.metric_ids?.length) {
        add(body, 'h4', '事实与分母');
        appendSimpleTable(
          body,
          ['指标', '分母/分子', '数值'],
          evt.metric_ids.map(id => {
            const f = evt.metric_facts?.[id] || {};
            const unit = f.unit === 'percent' ? '%' : f.unit === 'percentage_points' ? ' pp' : '';
            const valStr = f.value == null ? '—' : (f.unit === 'posts' ? String(f.value) : fmt(f.value, f.unit === 'percent' ? 2 : 3) + unit);
            return [
              `${id} · ${METRIC_NAMES[id] || id}`,
              f.denominator == null ? '—' : `${f.numerator ?? '—'} / ${f.denominator}`,
              valStr,
            ];
          })
        );
      }

      if (evt.question) {
        const q = add(body, 'div', '', 'question');
        add(q, 'b', '研究问题');
        add(q, 'span', evt.question);
      }

      appendWindowSections(body, win, { isEvent: true, event: evt });

      const ag = evt.agents || {};
      add(body, 'h4', '研究假设');
      if (ag.researcher?.finding) {
        const f = ag.researcher.finding;
        if (evt.rules?.includes('expectation_action_gap') && win.price_trade_n === 0 &&
            /同一人|同一批|知行/.test((f.hypothesis || '') + (f.alternative || ''))) {
          add(body, 'div', '数据限制：本窗同帖同时表达预期与交易数 price_trade_n = 0，以下模型假设仅供核查，不能作为同一批人冲突的事实依据。', 'study-status-banner');
        }
        add(body, 'small', `${ag.researcher.model || '研究模型'} · ${ag.researcher.tokens ?? 0} tokens`, 'sub');
        previewText(add(body, 'p', ''), f.hypothesis || '', 4);
        if (f.alternative) previewText(add(body, 'p', '另一种解释：'), f.alternative, 3);
        if (f.control) add(body, 'p', '对照设计：' + f.control);
        if (f.falsifier) add(body, 'p', '反证条件：' + f.falsifier);
        if (f.missing?.length) {
          add(body, 'p', '待补证据：' + f.missing.map(v => MISSING_NAMES[v] || v).join('、'));
        }
      } else {
        add(body, 'p', '未运行研究模型（' + (AGENT_STATUS_NAMES[ag.researcher?.status || current.study?.agent_status] || '仅确定性事实') + '）。', 'sub');
      }

      add(body, 'h4', '独立审查');
      if (ag.reviewer?.finding) {
        add(body, 'small', `${ag.reviewer.model || '审查模型'} · ${ag.reviewer.finding.concern || ''}`, 'sub');
        if (ag.reviewer.finding.counter) previewText(add(body, 'p', '反例与风险：'), ag.reviewer.finding.counter, 3);
        if (ag.reviewer.finding.check) add(body, 'p', '区分检验：' + ag.reviewer.finding.check);
      } else {
        const revStatus = ag.reviewer?.status === 'review_pending'
          ? '独立审查待完成'
          : ag.reviewer?.status === 'skipped'
            ? '研究结果未通过校验，未启动独立审查'
            : evt.review_required
              ? '需要独立审查 · ' + (ag.reviewer?.status || '未执行')
              : '未触发独立审查';
        add(body, 'p', revStatus, 'sub');
      }

      if (evt.evidence?.length) {
        add(body, 'h4', '脱敏证据引用');
        const qUids = evt.evidence.map(e => e.uid).filter(Boolean);
        if (qUids.length) {
          button(body, `查看本事件引用（${qUids.length} 条）`, () => openMessagesDrawer({
            intent: 'event_quotes',
            uids: qUids,
            scope: 'post',
          }), 'link');
        }
        for (const ev of evt.evidence) {
          const box = add(body, 'div', '', 'quote');
          if (ev.uid) {
            button(box, ev.evidence_id, () => openMessagesDrawer({
              intent: 'single_quote',
              uids: [ev.uid],
              scope: 'all',
            }));
          } else {
            const dis = button(box, ev.evidence_id + '（无原文）', () => {});
            dis.disabled = true;
          }
          add(box, 'span', ' ');
          previewText(box, ev.text, 2);
        }
      }

      const evtOutcomes = (current.study?.outcomes || []).filter(x => x.event_id === evt.event_id);
      if (evtOutcomes.length) {
        const det = add(body, 'details', '');
        add(det, 'summary', '事后观察收益 · 与初始研究依据分开');
        for (const o of evtOutcomes) {
          const pct = o.asset_return == null ? null : Number(o.asset_return) * 100;
          const mPct = o.market_return == null ? null : Number(o.market_return) * 100;
          const exPct = o.excess_return == null ? null : Number(o.excess_return) * 100;
          add(det, 'p', `${o.horizon ?? '—'} 个交易日（${o.status || '—'}）：标的 ${fmtPct(pct)} · 基准 ${fmtPct(mPct)} · 超额 ${exPct == null ? '—' : fmt(exPct, 2) + ' pp'}`);
          add(det, 'small', `入场 ${o.entry_at || '—'} (${o.entry_open ?? '—'}) → 退出 ${o.end_at || '—'} (${o.exit_close ?? '—'})`, 'sub');
        }
      }
    }, trigger);
  }

  function renderPricing(body, dj) {
    if (dj.research) {
      const r = dj.research;
      const at = {previous_close: '前收盘', open: '开盘', intraday: '盘中', close: '收盘'}[dj.pricing?.at];
      const source = (r.source === 'local_only' ? '本地复核' : '本地复核 · 新闻佐证') + (at ? ' · ' + at : '');
      add(body, 'h4', `${DAILY_STAGE_LABELS[r.direction]} · 证据${DAILY_STAGE_LABELS[r.strength]} · ${source}`);
    }
    const p = dj.prices;
    const pp = value => Number.isFinite(value) ? value.toFixed(2) + ' 个百分点' : '—';
    add(body, 'h4', '当日表现与基准比较');
    add(body, 'p', '标的 ' + fmtPct(p.pct_chg) + ' · 市场 ' + fmtPct(p.market_pct)
      + ' · 相对市场 ' + pp(p.excess_market_pp) + ' · 相对行业 ' + pp(p.excess_industry_pp));
    add(body, 'p', '超额涨跌幅用于描述相对表现，无法据此推算公允价值。', 'sub');
    if (dj.final) {
      const local = dj.final.needs_research ? '需查原文' : '未要求查原文';
      const news = dj.final.needs_news || dj.local_analysis?.needs_news ? '需查新闻' : '未要求查新闻';
      add(body, 'h4', local + ' · ' + news);
      add(body, 'p', dj.final.reason);
      const event = current.study.events?.find(e => e.trade_date === dj.trade_date && e.rules?.includes('pricing'));
      if (event) {
        for (const outcome of (current.study.outcomes || []).filter(o => o.event_id === event.event_id)) {
          add(body, 'p', outcome.horizon + ' 个交易日 · ' + (outcome.status || '待观察')
            + ' · 超额收益 ' + fmtPct(outcome.excess_return == null ? null : outcome.excess_return * 100));
        }
      }
    }
    for (const [title, row] of [['本地分析', dj.local_analysis], ['新闻核查', dj.news_analysis]]) {
      if (!row) continue;
      add(body, 'h4', title + ' · ' + (DAILY_STAGE_LABELS[row.judgment] || row.judgment));
      if (row.strength) add(body, 'small', '本地证据强度 · ' + DAILY_STAGE_LABELS[row.strength]);
      add(body, 'p', row.explanation);
      if (row.counterargument) add(body, 'p', '反证 · ' + row.counterargument);
      if (row.falsifier) add(body, 'p', '证伪条件 · ' + row.falsifier);
      if (row.follow_up) add(body, 'p', '后续验证 · ' + row.follow_up);
      const ids = [...(row.metric_ids || []), ...(row.evidence_ids || []), ...(row.news_ids || [])];
      if (ids.length) add(body, 'small', '引用 ' + ids.join(' / '));
    }
    if (dj.status === 'incomplete') add(body, 'p', '核查未完成，保留已有材料，暂不判断高估或低估。');
    const sources = dj.news_sources;
    if (!sources) return;
    add(body, 'h4', '新闻材料 · 北京时间');
    add(body, 'p', sources.start + ' 至 ' + sources.end + '（不含结束时刻）', 'sub');
    add(body, 'small', '检索仅覆盖可获取的来源，标题不能代替全文。');
    const names = {eastmoney: '东方财富', sina: '新浪财经', tushare: '财联社快讯'};
    const statuses = {recent_search: '近期检索', unavailable: '未获取', wire: '区间检索',
      limited: '条数受限', permission_denied: '缺少权限', rate_limited: '请求限流'};
    for (const [id, status] of Object.entries(sources.sources || {})) {
      add(body, 'small', (names[id] || id) + ' · ' + (statuses[status] || status));
    }
    for (const item of sources.items || []) {
      const box = add(body, 'div', '', 'quote');
      add(box, 'small', [item.news_id, item.published_at, item.source].join(' · '));
      const url = item.url || '';
      if (/^https:\/\/(?:finance\.eastmoney\.com|[a-z0-9.-]+\.sina(?:\.com)?\.cn)\//i.test(url)) {
        const link = add(box, 'a', item.title);
        link.href = url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
      } else add(box, 'p', item.title);
      if (item.excerpt) previewText(box, item.excerpt, 3);
    }
  }

  function openDailyJudgmentDrawer(tradeDate, trigger = null) {
    const dj = idx.dailyMap.get(tradeDate);
    if (!dj) return;
    const cyc = idx.cycles.find(c => c.trade_date === tradeDate) || null;
    openDrawerWith('日度总结与错误定价识别 · ' + shortDay(tradeDate), body => {
      add(body, 'span', DAILY_STAGE_LABELS[dj.status] || dj.status || '—',
        dj.status === 'arbitrated' ? 'badge tag' : 'badge');
      const stages = {summary: '日度总结', local: '本地分析', news: '新闻核查', draft: '初稿', gate: '复审判断', review: '独立复审', final: '裁决'};
      for (const [name, info] of Object.entries(dj.stages || {})) {
        const state = DAILY_STAGE_LABELS[info.status] || info.status;
        add(body, 'p', [stages[name] || name, state, info.reason].filter(Boolean).join(' · '), 'sub');
      }
      if (dj.brief) {
        const intro = add(body, 'div', '', 'question brief');
        add(intro, 'b', '当天怎么看');
        add(intro, 'strong', dj.brief.headline);
        add(intro, 'p', dj.brief.detail);
        add(intro, 'small', '按帖子计数，同一人可能多次发言。自述买卖未经成交记录核实。');
      }
      const f = dj.final || dj.draft;
      if (f) {
        add(body, 'h3', f.regime || '日度综合判断');
        add(body, 'p', f.summary || '');
        if (f.intraday_rhythm) add(body, 'p', '四段节奏演变：' + f.intraday_rhythm);
        if (f.propagation_insight) add(body, 'p', '评论区传播结构：' + f.propagation_insight);
        if (f.trend_context) add(body, 'p', '日线与趋势关联：' + f.trend_context);
        if (f.reconciliation_note) add(body, 'p', '终审合成说明：' + f.reconciliation_note, 'sub');
        if (f.caveats) add(body, 'p', '局限与注意：' + f.caveats, 'sub');
      } else {
        add(body, 'p', '当日研判未完成（' + (DAILY_STAGE_LABELS[dj.status] || dj.status) + '）。', 'sub');
      }

      if (dj.prices) renderPricing(body, dj);
      if (dj.gate) {
        add(body, 'p', `门控 Agent 判断（${dj.gate.needs_review ? '需复审' : '免复审'}）：${(dj.gate.reasons || []).map(r => TRIGGER_LABELS[r] || r).join('、') || '结构清晰'}`, 'sub');
        if (dj.gate.review_focus) add(body, 'p', '门控核查重点：' + dj.gate.review_focus, 'sub');
      } else if (dj.trigger_reasons?.length) {
        add(body, 'p', '触发独立复审依据：' + dj.trigger_reasons.map(r => TRIGGER_LABELS[r] || r).join('、'), 'sub');
      }

      if (dj.draft && dj.final && dj.draft.summary !== dj.final.summary) {
        const detDraft = add(body, 'details', '');
        add(detDraft, 'summary', 'Agent 1 · 研究员初稿（' + (dj.draft.regime || '') + '）');
        add(detDraft, 'p', dj.draft.summary || '');
        if (dj.draft.intraday_rhythm) add(detDraft, 'p', '四段节奏：' + dj.draft.intraday_rhythm);
        if (dj.draft.propagation_insight) add(detDraft, 'p', '传播结构：' + dj.draft.propagation_insight);
      }

      if (dj.review) {
        const detRev = add(body, 'details', '');
        add(detRev, 'summary', 'Agent 2 · 独立盲审反证（' + (dj.review.concern || '') + ' · 判定：' + (dj.review.blind_regime || '') + '）');
        add(detRev, 'p', dj.review.counter_thesis || '');
        if (dj.review.verification_note) add(detRev, 'p', '核验说明：' + dj.review.verification_note, 'sub');
      }

      if (dj.tool_trace?.length) {
        const detTool = add(body, 'details', '');
        add(detTool, 'summary', `按需查阅言论记录（${dj.tool_trace.length} 次工具调用）`);
        for (const t of dj.tool_trace) {
          add(detTool, 'p', `[${t.stage}] ${t.tool}(${JSON.stringify(t.args || {})}) → 命中 ${(t.returned_evidence_ids || []).join(', ') || '无'}`, 'sub');
        }
      }

      if (dj.evidence?.length) {
        const cited = new Set(dj.local_analysis?.evidence_ids || []);
        add(body, 'h4', `检索 ${dj.evidence.length} 条 · 本地研判引用 ${cited.size} 条`);
        for (const ev of dj.evidence) {
          const box = add(body, 'div', '', 'quote');
          if (ev.uid) {
            button(box, `${ev.evidence_id} · ${ev.segment || ''} · ${ev.message_type === 'post' ? '主帖' : '评论'}`, () => openMessagesDrawer({
              intent: 'single_quote',
              uids: [ev.uid],
              scope: 'all',
            }));
          } else {
            const dis = button(box, `${ev.evidence_id}（无原文）`, () => {});
            dis.disabled = true;
          }
          add(box, 'span', ` ${cited.has(ev.evidence_id) ? '已引用' : '仅检索'} · ${ev.sentiment || '—'} `);
          previewText(box, ev.text, 2);
        }
      }

      if (cyc) {
        const wBtn = button(body, '查看当日窗口与分时段数据 →', () => openWindowDrawer(cyc.window_id, wBtn), '');
        wBtn.style.marginTop = '12px';
      }
    }, trigger);
  }

  function openWindowDrawer(windowId, trigger = null) {
    const win = idx.windowMap.get(windowId);
    if (!win) return;
    openDrawerWith('窗口复核 · ' + shortDay(win.trade_date), body => {
      add(body, 'h3', win.kind === 'cycle' ? '交易周期快照' : segmentLabel(win));
      appendWindowSections(body, win, { isEvent: false });
    }, trigger);
  }

  function openMessagesDrawer(opts = {}, trigger = null) {
    openDrawerWith('原文与证据', body => {
      const allMsgs = current.messages || [];
      if (!allMsgs.length) {
        add(body, 'p', '当前报告不包含原始发言正文，无法定位原文。', 'sub');
        return;
      }

      const tpl = get('messagesFilterTpl');
      body.append(tpl.content.cloneNode(true));
      const panel = body.querySelector('.drawer-panel');
      const searchIn = body.querySelector('#search');
      searchIn.value = opts.keyword || '';

      const scopeSel = body.querySelector('#scopeFilter');
      for (const [v, l] of [['all', '全部发言'], ['post', '列表主帖'], ['reply', '楼内回复']]) {
        scopeSel.add(new Option(l, v));
      }
      scopeSel.value = opts.scope || 'all';

      const daySel = body.querySelector('#day');
      for (const d of (current.days || [])) daySel.add(new Option(d.day, d.day));
      daySel.value = opts.day || '';

      const sentSel = body.querySelector('#sent');
      for (const v of new Set(allMsgs.map(m => m.sentiment).filter(Boolean))) sentSel.add(new Option(v, v));
      sentSel.value = opts.sent || '';

      const priceSel = body.querySelector('#price');
      for (const v of new Set(allMsgs.map(m => m.price).filter(Boolean))) priceSel.add(new Option(v, v));
      priceSel.value = opts.price || '';

      const relSel = body.querySelector('#relation');
      for (const [id, lbl] of RELATION_LABELS) relSel.add(new Option(lbl, id));
      relSel.value = opts.relation || '';

      const actSel = body.querySelector('#action');
      actSel.add(new Option('有行为', 'yes'));
      actSel.add(new Option('当前买卖', 'trade'));
      for (const v of new Set(allMsgs.map(m => m.action).filter(Boolean))) actSel.add(new Option(v, v));
      actSel.value = opts.action || '';

      const matchLbl = body.querySelector('#matches');
      const resetBtn = body.querySelector('#resetFilters');

      let activeWindowBounds = (opts.start && opts.end && opts.intent === 'window')
        ? { startMs: Date.parse(opts.start), endMs: Date.parse(opts.end) }
        : null;
      let activeUids = (opts.uids && opts.uids.length && opts.intent !== 'window')
        ? opts.uids
        : null;

      if (activeWindowBounds) {
        add(panel, 'small', `限定窗口：${shortTime(opts.start)} – ${shortTime(opts.end)}`, 'sub');
      } else if (activeUids) {
        add(panel, 'small', opts.intent === 'single_quote' ? '精确定位单条引用原文' : `限定事件引用 ${activeUids.length} 条`, 'sub');
      }

      resetBtn.onclick = () => {
        searchIn.value = '';
        daySel.value = '';
        sentSel.value = '';
        priceSel.value = '';
        relSel.value = '';
        actSel.value = '';
        scopeSel.value = 'all';
        activeWindowBounds = null;
        activeUids = null;
        limit = 20;
        drawList();
      };

      const results = body.querySelector('#results');
      const moreBtn = body.querySelector('#more');
      moreBtn.onclick = () => {
        limit += 20;
        drawList();
      };
      let limit = 20;

      const drawList = () => {
        results.replaceChildren();
        const term = searchIn.value.trim().toLowerCase();
        const relFn = relSel.value ? RELATION_CHECKS.get(relSel.value) : null;
        const selected = allMsgs.filter(r => {
          if (activeUids && !activeUids.includes(r.uid)) return false;
          if (activeWindowBounds) {
            const ms = Date.parse(r.published_at);
            if (!(ms >= activeWindowBounds.startMs && ms < activeWindowBounds.endMs)) return false;
          }
          if (!matchScope(r, scopeSel.value)) return false;
          if (daySel.value && r.published_at.slice(0, 10) !== daySel.value) return false;
          if (sentSel.value && r.sentiment !== sentSel.value) return false;
          if (priceSel.value && r.price !== priceSel.value) return false;
          if (relFn && !relFn(r)) return false;
          if (!matchAction(r, actSel.value)) return false;
          if (term && !(String(r.message_id || '') + ' ' + String(r.text || '') + ' ' + String(r.evidence || '')).toLowerCase().includes(term)) return false;
          return true;
        });

        matchLbl.textContent = `匹配 ${selected.length} 条`;
        if (!selected.length) {
          add(results, 'p', '没有符合当前筛选条件的原文。', 'sub');
        }
        for (const r of selected.slice(0, limit)) {
          const art = add(results, 'article', '', 'msg-article');
          const meta = add(art, 'div', `${r.published_at.slice(0, 16).replace('T', ' ')} · ${r.message_type === 'post' ? '主帖' : '回复'} · ${r.message_id}`, 'sub');
          add(art, 'strong', r.sentiment + (hasActionMsg(r) ? ` · ${r.action}（${r.action_time}）` : ''));
          if (r.evidence) previewText(add(art, 'p', ''), r.evidence, 3);
          if (r.price && r.price !== '无') previewText(add(art, 'p', `预期 ${r.price}　`), r.price_quote || '', 3);
          if (r.action_quote) previewText(add(art, 'p', '行为证据　'), r.action_quote, 3);
          if (r.action_flag || r.reason) previewText(add(art, 'p', '', 'sub'), r.action_flag || r.reason, 2);

          const det = add(art, 'details', '');
          add(det, 'summary', r.is_truncated ? '查看原文 · 来源已截断' : '查看原文');
          add(det, 'div', r.text, 'original-text');
          copyTextButton(det, r.text);
          if (/^https:\/\/xueqiu\.com\/\d+\/\d+$/.test(r.url || '')) {
            const link = add(art, 'a', '雪球原帖', 'link');
            Object.assign(link, { href: r.url, target: '_blank', rel: 'noreferrer' });
          }
        }
        moreBtn.hidden = limit >= selected.length;
      };

      for (const ctrl of [searchIn, scopeSel, daySel, sentSel, priceSel, relSel, actSel]) {
        ctrl.oninput = () => {
          limit = 20;
          drawList();
        };
      }
      drawList();
    }, trigger);
  }

  function openMethodDrawer(trigger = null) {
    openDrawerWith('研究口径', body => {
      const study = current.study || {};
      const man = study.manifest || {};
      const cov = current.coverage || {};
      const rules = current.limits?.author_rules || { long_chars: 1000, min_fans: 10000, long_weight: 0.8, official_markers: ['官方账号', '官方帐号', '官方发布'] };

      add(body, 'h3', '数据源与范围');
      add(body, 'p', `标的：${current.name || current.code}（${current.code}） · 行情映射：${current.market || '—'} ${current.ts || ''}${man.is_proxy ? '（指数代理）' : ''}`);
      add(body, 'p', `主帖采集范围：${(cov.posts_range || []).join(' 至 ') || '—'}（列表 ${current.posts ?? 0} 条，楼内回复 ${current.replies ?? 0} 条）。`);
      add(body, 'p', `行情截止交易日：${cov.market_last_date || '—'} · 研究模式：${man.mode || cov.mode || '—'}${cov.decision_at ? ' · 决策截止：' + cov.decision_at : ''}`);
      if (current.model?.length) add(body, 'p', `标注模型：${current.model.join('、')}`);

      add(body, 'h3', '缺口与运行状态');
      const issues = [];
      if (man.market_status && man.market_status !== 'ok') issues.push(MARKET_NAMES[man.market_status] || man.market_status);
      if (study.pricing_note) issues.push(study.pricing_note);
      if (study.market_warning) issues.push(study.market_warning);
      if (study.error) issues.push(study.error);
      if (study.agent_error) issues.push(study.agent_error);
      add(body, 'p', issues.length ? issues.join('；') : '当前窗口数据与行情状态无异常提示。');

      add(body, 'h3', '指标公式与样本提示');
      add(body, 'p', `净情绪 S = (积极 − 消极) ÷ (积极 + 消极 + 中性)，门槛 ${idx.thresholds.s_min} 条。`);
      add(body, 'p', `净预期 E = (涨 − 跌) ÷ (涨 + 跌 + 平)，门槛 ${idx.thresholds.e_min} 条。`);
      add(body, 'p', `净交易倾向 B = (买入 + 加仓 − 卖出 − 减仓) ÷ 当前四类操作总数，门槛 ${idx.thresholds.b_min} 条。`);
      const cfg = man.config || {};
      if (man.research_path === 'pricing') {
        add(body, 'p', '样本门槛仅作提示。日报分别决定是否查原文、是否查新闻。查原文后也可补查新闻。仅收盘时仍有方向的线索进入后续收益跟踪。缺少有效行情时暂停定价研究。');
      } else add(body, 'p', `触发参数：sentiment_cut ≥ ${cfg.sentiment_cut ?? 0.3}，move_pct ≥ ${cfg.move_pct ?? 1.0}%，最低独立作者 ${cfg.authors_min ?? 5} 位，作者键覆盖率 ≥ ${cfg.author_coverage_min ?? 0.8}。`);

      if (idx.dailyJudgments.some(d => d.research)) {
        add(body, 'h3', '方向与证据');
        add(body, 'p', 'S 包括对标的的即时感受，E 要求明确预期，B 只计当前自述买卖。单纯涨跌事实不代表作者态度。');
        add(body, 'p', '本地研判先查本交易周期的脱敏原文片段，每条至多 140 字。检索与实际引用分别计数，点击证据编号可回看原文。');
        add(body, 'p', '程序保留本地方向，只有明确支持且引用正文摘录的新闻可将证据提升一级，最高为强。缺失、仅标题或相反信息均不加分，反例单列。');
      }
      add(body, 'h3', '作者处理与版本');
      add(body, 'p', `高粉长文门槛：粉丝 ≥ ${rules.min_fans}，正文 ≥ ${rules.long_chars} 字，权重乘 ${rules.long_weight}；官方标识：${rules.official_markers.join(' / ')}。`);
      add(body, 'p', `模板版本：${current.template_version || '—'} · Schema：${current.report_schema || '—'} · 快照：${man.snapshot_id || '—'}`, 'sub');
    }, trigger);
  }

  function csvEscape(v) {
    if (v == null) return '""';
    let s = String(v);
    if (/^[=+@\t\r]/.test(s) || (/^-/.test(s) && !/^-\d+(\.\d+)?$/.test(s))) {
      s = "'" + s;
    }
    return '"' + s.replace(/"/g, '""') + '"';
  }

  function downloadRowsCsv(filename, cols, rows) {
    if (!rows.length) return;
    const header = cols.join(',');
    const lines = rows.map(r => cols.map(k => csvEscape(r[k])).join(','));
    const csv = [header, ...lines].join('\r\n');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' }));
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  function buildExportSpecs() {
    const segRows = idx.windows.filter(w => ['pre', 'session', 'hour', 'lunch', 'half', 'multi'].includes(w.kind));
    const dayRows = current.post_days || current.days || [];
    const authorRows = current.author_comparisons || [];
    const msgs = current.messages || [];
    const cycleCols = ['trade_date', 'start', 'end', 'total', 'scored', 'S', 'E_n', 'E', 'B_n', 'B', 'close', 'pct_chg', 'coverage_status'];
    const dayCols = ['day', 'total', 'scored', 'S', 'E_n', 'E', 'B_n', 'B', 'close', 'pct_chg'];
    const segCols = ['kind', 'trade_date', 'start', 'end', 'total', 'scored', 'S', 'E_n', 'E', 'B_n', 'B', 'coverage_status'];
    const authCols = ['day', 'scored', 'keyed', 'profile_scored', 'official_scored', 'long_scored', 'S', 'S_sqrt', 'S_equal_day', 'S_no_official', 'S_no_official_sqrt', 'S_combined'];
    const summaryMsgCols = ['uid', 'message_id', 'message_type', 'published_at', 'sentiment', 'price', 'action', 'action_time', 'is_truncated'];
    const fullMsgCols = [...summaryMsgCols, 'evidence', 'action_quote', 'price_quote', 'text', 'url'];
    return [
      { id: 'cycle', label: '交易周期指标', cols: cycleCols, rows: idx.cycles, filename: `${current.code}-cycles.csv` },
      { id: 'day', label: '自然日指标', cols: dayCols, rows: dayRows, filename: `${current.code}-days.csv` },
      { id: 'segment', label: '分时段指标', cols: segCols, rows: segRows, filename: `${current.code}-segments.csv` },
      { id: 'authors', label: '作者敏感性对照', cols: authCols, rows: authorRows, filename: `${current.code}-authors.csv` },
      { id: 'messages_summary', label: '逐条核查摘要（不含原文）', cols: summaryMsgCols, rows: msgs, filename: `${current.code}-audit-summary.csv` },
      { id: 'messages_full', label: '导出全文与原帖（含原文与链接 · 单独导出）', cols: fullMsgCols, rows: msgs, filename: `${current.code}-messages-full.csv`, separate: true },
    ];
  }

  function openExportDrawer(trigger = null) {
    openDrawerWith('导出数据', body => {
      const specs = buildExportSpecs();
      const activeId = state.tab === 'authors' ? 'authors'
        : state.tab === 'evidence' ? 'messages_summary'
          : (state.tab === 'windows' && state.detailMode === 'day') || state.grain === 'days' ? 'day'
            : (state.tab === 'windows' && state.detailMode === 'segment') || state.grain === 'sessions' ? 'segment'
              : 'cycle';
      const activeSpec = specs.find(s => s.id === activeId && s.rows.length) || specs.find(s => s.rows.length) || specs[0];

      add(body, 'h3', '当前视图快捷导出');
      const primaryBtn = button(body, `导出当前视图 · ${activeSpec.label}（${activeSpec.rows.length} 行）`, () => {
        downloadRowsCsv(activeSpec.filename, activeSpec.cols, activeSpec.rows);
      }, 'primary');
      primaryBtn.disabled = !activeSpec.rows.length;

      add(body, 'h4', '全部内嵌数据视图');
      add(body, 'p', '使用 UTF-8 BOM 与 CRLF，保留负数值符号，对潜在表格公式前缀转义。默认摘要导出不包含完整原文与外部链接。', 'sub');
      for (const spec of specs.filter(s => !s.separate)) {
        const row = add(body, 'div', '', 'row');
        row.style.padding = '8px 0';
        row.style.borderTop = '1px solid var(--line)';
        add(row, 'span', `${spec.label}（${spec.rows.length} 行）`);
        const btn = button(row, `导出 ${spec.label}`, () => downloadRowsCsv(spec.filename, spec.cols, spec.rows));
        btn.disabled = !spec.rows.length;
      }

      const fullSpec = specs.find(s => s.separate);
      if (fullSpec) {
        add(body, 'h4', '独立全文导出');
        add(body, 'p', '单独导出包含完整发帖正文及原帖链接，请注意分享范围。', 'sub');
        const fullBtn = button(body, `${fullSpec.label}（${fullSpec.rows.length} 行）`, () => {
          downloadRowsCsv(fullSpec.filename, fullSpec.cols, fullSpec.rows);
        });
        fullBtn.disabled = !fullSpec.rows.length;
      }
    }, trigger);
  }

  function renderFooter() {
    const footer = get('footer');
    footer.replaceChildren();
    add(footer, 'span', `来源：雪球可见主帖 · 本地日线快照　｜　北京时间 UTC+8　｜　模板 v${current.template_version || '—'}`);
    const links = add(footer, 'div', '', 'footer-links');
    if (current.has_csv_files !== false && targets.length === 1) {
      for (const [href, label] of [
        ['daily_signals.csv', '逐日指标'],
        ['joint.csv', '联合分布'],
        ['summary.csv', '情绪汇总'],
        ['actions.csv', '行为分布'],
        ['audit.csv', '逐条审计'],
      ]) {
        const a = add(links, 'a', label);
        a.href = href;
      }
    } else {
      const expBtn = button(links, '内嵌数据导出', () => openExportDrawer(expBtn), 'link');
    }
  }

  function renderAll() {
    document.title = `${current.name || current.code} · 行情与情绪联合研究 | SentiScope`;
    renderIntro();
    renderStats();
    renderNav();
    renderView();
    renderFooter();
  }

  const drawer = get('drawer');
  get('close').onclick = () => {
    state.drawerStack = [];
    drawer.close();
  };
  drawer.addEventListener('cancel', e => {
    if (state.drawerStack.length > 1) {
      e.preventDefault();
      state.drawerStack.pop();
      renderTopDrawer();
    } else {
      state.drawerStack = [];
    }
  });
  drawer.addEventListener('close', () => {
    state.drawerStack = [];
    if (lastTrigger && typeof lastTrigger.focus === 'function') {
      lastTrigger.focus();
      lastTrigger = null;
    }
  });
  drawer.onclick = e => {
    if (e.target === drawer && e.clientX < drawer.getBoundingClientRect().left) {
      state.drawerStack = [];
      drawer.close();
    }
  };

  get('btnMethod').onclick = () => openMethodDrawer(get('btnMethod'));
  get('btnExport').onclick = () => openExportDrawer(get('btnExport'));

  selectTarget(targets[0].code);
  const dayLink = /^#day=(\d{4}-\d{2}-\d{2})$/.exec(location.hash);
  if (dayLink && idx.dailyMap.has(dayLink[1])) openDailyJudgmentDrawer(dayLink[1]);
})();
