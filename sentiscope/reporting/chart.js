(() => {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  let activeObserver = null;
  let observedContainer = null;

  function el(tag, attrs = {}, text = '') {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== undefined && v !== null) node.setAttribute(k, String(v));
    }
    if (text !== '') node.textContent = String(text);
    return node;
  }

  function htmlEl(tag, text = '', cls = '') {
    const node = document.createElement(tag);
    if (text !== '') node.textContent = String(text);
    if (cls) node.className = cls;
    return node;
  }

  function fmtNum(x, digits = 3) {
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

  function shortDay(s) {
    return s ? String(s).slice(5, 10).replace('-', '/') : '—';
  }

  function itemLabel(item, grain) {
    if (!item) return '—';
    if (grain === 'sessions') {
      if (item.kind === 'pre') return '休市';
      if (item.kind === 'lunch') return '午休';
      if (item.kind === 'half') return String(item.start || '').slice(11, 16) < '12:00' ? '上午' : '下午';
      if (item.kind === 'session') return '盘中';
      return String(item.start || '').slice(11, 16) || '—';
    }
    if (grain === 'half' || grain === 'hour') {
      return shortDay(item.trade_date) + ' ' + String(item.start || '').slice(11, 16);
    }
    if (grain === 'multi') {
      return shortDay(item.start_trade_date || item.trade_date) + '–' + shortDay(item.end_trade_date || item.trade_date);
    }
    return shortDay(item.day || item.trade_date);
  }

  function itemAriaLabel(item, grain) {
    if (grain !== 'sessions') return itemLabel(item, grain);
    const d = shortDay(item.trade_date);
    if (item.kind === 'pre') return `${d} 盘前休市`;
    if (item.kind === 'lunch') return `${d} 午间休息`;
    if (item.kind === 'half') return `${d} ${String(item.start || '').slice(11, 16) < '12:00' ? '上午开盘' : '下午开盘'}`;
    return `${d} ${itemLabel(item, grain)}`;
  }

  function itemRangeText(item, grain) {
    if (item.start && item.end) {
      return `${shortDay(item.start)} ${String(item.start).slice(11, 16)} – ${shortDay(item.end)} ${String(item.end).slice(11, 16)}`;
    }
    if (item.day) return `${item.day}（自然日）`;
    return item.trade_date || itemLabel(item, grain);
  }

  function niceTicks(minVal, maxVal, count = 4) {
    if (!Number.isFinite(minVal) || !Number.isFinite(maxVal)) return [0];
    let lo = minVal;
    let hi = maxVal;
    if (lo === hi) {
      const pad = Math.max(0.5, Math.abs(lo) * 0.02);
      lo -= pad;
      hi += pad;
    } else {
      const pad = (hi - lo) * 0.12;
      lo -= pad;
      hi += pad;
    }
    const rawStep = (hi - lo) / Math.max(1, count - 1);
    const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
    const norm = rawStep / mag;
    const step = (norm <= 1.2 ? 1 : norm <= 2.5 ? 2 : norm <= 5 ? 5 : 10) * mag;
    const start = Math.floor(lo / step) * step;
    const ticks = [];
    for (let v = start; v <= hi + step * 0.5 && ticks.length < 7; v += step) {
      ticks.push(Number(v.toFixed(6)));
    }
    return ticks;
  }

  function buildSeries(data, idx, state) {
    const grain = state.grain || 'cycle';
    if (grain === 'sessions') {
      const hasHalfByDate = new Set(
        idx.windows.filter(w => w.kind === 'half' && ((w.total || 0) > 0 || w.is_complete !== false)).map(w => w.trade_date)
      );
      const list = idx.windows
        .filter(w => {
          if (!((w.total || 0) > 0 || w.is_complete !== false)) return false;
          if (w.kind === 'pre' || w.kind === 'lunch' || w.kind === 'half') return true;
          return w.kind === 'hour' && !hasHalfByDate.has(w.trade_date);
        })
        .sort((a, b) => (a.start || '').localeCompare(b.start || '') || (a.end || '').localeCompare(b.end || ''));
      return { items: list, showPrice: false, isSessions: true };
    }
    if (grain === 'days') {
      const daysList = (data.post_days || data.days || []).slice().sort((a, b) => (a.day || '').localeCompare(b.day || ''));
      return { items: daysList, showPrice: daysList.some(d => d.close != null), isSessions: false };
    }
    const list = idx.windows
      .filter(w => w.kind === grain && (grain === 'cycle' || w.is_complete !== false))
      .sort((a, b) => (a.trade_date || '').localeCompare(b.trade_date || '') || (a.start || '').localeCompare(b.start || ''));
    return {
      items: list,
      showPrice: grain === 'cycle' && list.some(w => w.close != null && Number.isFinite(Number(w.close))),
      isSessions: false,
    };
  }

  function renderChart(container, data, idx, state, handlers) {
    if (!container) return;
    if (observedContainer !== container) {
      if (activeObserver) activeObserver.disconnect();
      if (typeof ResizeObserver === 'function') {
        activeObserver = new ResizeObserver(() => {
          if (state.tab === 'overview' && container.isConnected) {
            drawChart(container, data, idx, state, handlers);
          }
        });
        activeObserver.observe(container);
      }
      observedContainer = container;
    }
    drawChart(container, data, idx, state, handlers);
  }

  function drawChart(container, data, idx, state, handlers) {
    container.replaceChildren();
    const { items: allItems, showPrice, isSessions } = buildSeries(data, idx, state);

    if (!allItems.length) {
      container.append(htmlEl('div', '暂无可绘制的窗口或自然日数据。', 'chart-empty'));
      return;
    }

    // Window > 30 handling: show recent 30 unless expanded or selected item is earlier
    let items = allItems;
    const limit = 30;
    let clipped = false;
    if (allItems.length > limit && !state.showAllWindows) {
      const activeId = isSessions ? state.segmentId : state.windowId;
      const selIndex = allItems.findIndex(x => (x.window_id && x.window_id === activeId) || (x.day && x.day === activeId));
      if (selIndex >= 0 && selIndex < allItems.length - limit) {
        items = allItems.slice(Math.max(0, selIndex - 2), Math.min(allItems.length, selIndex + limit - 2));
      } else {
        items = allItems.slice(-limit);
      }
      clipped = true;
    }

    if (allItems.length > limit) {
      const bar = htmlEl('div', '', 'row');
      bar.style.marginBottom = '6px';
      bar.append(htmlEl('small', clipped ? `当前显示 ${items.length} / ${allItems.length} 个时段` : `显示全部 ${allItems.length} 个时段`));
      const tog = htmlEl('button', state.showAllWindows ? '仅看最近 30 个' : `查看全部 ${allItems.length} 个`, 'link');
      tog.type = 'button';
      tog.onclick = () => {
        state.showAllWindows = !state.showAllWindows;
        drawChart(container, data, idx, state, handlers);
      };
      bar.append(tog);
      container.append(bar);
    }

    const W = Math.max(320, container.clientWidth || 780);
    const H = isSessions ? 290 : 282;
    const L = W < 440 ? 36 : 48;
    const R = W - 8;
    const step = (R - L) / items.length;
    const X = i => L + step * (i + 0.5);

    const metricKey = state.metric || 'S';
    const nKey = metricKey === 'S' ? 'scored' : metricKey === 'E' ? 'E_n' : 'B_n';
    const minReq = metricKey === 'S' ? idx.thresholds.s_min : metricKey === 'E' ? idx.thresholds.e_min : idx.thresholds.b_min;
    const metricLabel = metricKey === 'S' ? '净情绪 S' : metricKey === 'E' ? '净预期 E' : '净交易倾向 B';

    const svg = el('svg', {
      viewBox: `0 0 ${W} ${H}`,
      role: 'img',
      'aria-label': `行情与${metricLabel}走势图`,
    });

    const tip = htmlEl('div', '', 'tip');
    tip.hidden = true;

    const showTip = (item, cx) => {
      tip.replaceChildren();
      const range = itemRangeText(item, isSessions ? 'sessions' : state.grain);
      const titleLbl = isSessions ? itemAriaLabel(item, 'sessions') : itemLabel(item, state.grain);
      const line1 = htmlEl('div', `${titleLbl} · ${item.total ?? 0} 条主帖`);
      const lineRange = htmlEl('div', range);
      tip.append(line1, lineRange);
      if (item.close != null) {
        tip.append(htmlEl('div', `收盘 ${fmtPrice(item.close)} · ${fmtPct(item.pct_chg)}`));
      }
      const val = item[metricKey];
      const cnt = item[nKey] ?? 0;
      const lowNote = cnt > 0 && cnt < minReq ? '（样本少）' : '';
      tip.append(htmlEl('div', `${metricLabel} ${fmtNum(val)}（${cnt} 条）${lowNote}`));
      if (item.is_complete === false || item.coverage_status === 'partial') {
        tip.append(htmlEl('div', '状态：覆盖不完整'));
      }
      const evts = item.window_id ? (idx.eventsByWindow.get(item.window_id) || []) : [];
      if (evts.length) {
        tip.append(htmlEl('div', `研究事件：${evts.length} 个`));
      }
      tip.hidden = false;
      const maxLeft = Math.max(0, (container.clientWidth || W) - tip.offsetWidth - 4);
      tip.style.left = Math.max(0, Math.min(cx + 10, maxLeft)) + 'px';
    };

    const hideTip = () => {
      tip.hidden = true;
    };

    // Price panel (top half when showPrice is true)
    let base = 136;
    let scale = 100;
    let YPrice = null;

    if (showPrice) {
      base = 204;
      scale = 44;
      const validCloses = items.map(x => (x.close != null && Number.isFinite(Number(x.close)) ? Number(x.close) : null));
      const nums = validCloses.filter(v => v !== null);
      const ticks = niceTicks(Math.min(...nums), Math.max(...nums), 4);
      const pMin = ticks[0];
      const pMax = ticks[ticks.length - 1];
      const pSpan = pMax - pMin || 1;
      const topY = 20;
      const botY = 138;
      YPrice = p => topY + ((pMax - p) / pSpan) * (botY - topY);

      for (const tv of ticks) {
        const y = YPrice(tv);
        svg.append(el('text', { x: L - 8, y: y + 4, fill: '#718097', 'text-anchor': 'end', 'font-size': '11' }, tv >= 1000 ? tv.toFixed(0) : tv.toFixed(2)));
        svg.append(el('path', { d: `M${L} ${y.toFixed(1)}H${R}`, stroke: '#e5eaf2', 'stroke-dasharray': '4 4' }));
      }

      // Highlight selected window band
      const selIdx = items.findIndex(x => (x.window_id && x.window_id === state.windowId) || (x.day && x.day === state.windowId));
      if (selIdx >= 0) {
        svg.append(el('rect', {
          x: (X(selIdx) - step * 0.45).toFixed(1),
          width: (step * 0.9).toFixed(1),
          y: '8',
          height: '246',
          fill: '#eef3ff',
          rx: '5',
        }));
      }

      // Split into contiguous runs across missing closes
      const runs = [];
      let curRun = [];
      for (let i = 0; i < items.length; i++) {
        if (validCloses[i] !== null) {
          curRun.push({ i, cx: X(i), cy: YPrice(validCloses[i]) });
        } else if (curRun.length) {
          runs.push(curRun);
          curRun = [];
        }
      }
      if (curRun.length) runs.push(curRun);

      const fadeId = 'chartFade_' + (data.code || 't');
      const defs = el('defs');
      const grad = el('linearGradient', { id: fadeId, x1: '0', y1: '0', x2: '0', y2: '1' });
      grad.append(
        el('stop', { offset: '0%', 'stop-color': '#4379ff', 'stop-opacity': '0.22' }),
        el('stop', { offset: '100%', 'stop-color': '#4379ff', 'stop-opacity': '0' })
      );
      defs.append(grad);
      svg.append(defs);

      for (const run of runs) {
        if (run.length >= 2) {
          const ptsStr = run.map(p => `${p.cx.toFixed(1)},${p.cy.toFixed(1)}`).join(' ');
          svg.append(el('polygon', {
            fill: `url(#${fadeId})`,
            points: `${run[0].cx.toFixed(1)},${botY} ${ptsStr} ${run[run.length - 1].cx.toFixed(1)},${botY}`,
          }));
          svg.append(el('polyline', {
            points: ptsStr,
            fill: 'none',
            stroke: '#345fe3',
            'stroke-width': '2.6',
            'stroke-linejoin': 'round',
            'stroke-linecap': 'round',
          }));
        }
      }
    } else {
      if (isSessions) {
        items.forEach((item, i) => {
          const isBreak = item.kind === 'pre' || item.kind === 'lunch';
          if (isBreak) {
            svg.append(el('rect', {
              x: (X(i) - step * 0.48).toFixed(1),
              width: (step * 0.96).toFixed(1),
              y: '14',
              height: '240',
              fill: '#f3f6fc',
              rx: '4',
            }));
          }
          if (i > 0 && item.trade_date !== items[i - 1].trade_date) {
            const dx = (X(i) - step * 0.5).toFixed(1);
            svg.append(el('path', { d: `M${dx} 14V254`, stroke: '#d6dfee', 'stroke-dasharray': '3 3' }));
          }
        });
      }
      const selIdx = items.findIndex(x => (x.window_id && x.window_id === state.windowId) || (x.window_id && x.window_id === state.segmentId));
      if (selIdx >= 0) {
        svg.append(el('rect', {
          x: (X(selIdx) - step * 0.45).toFixed(1),
          width: (step * 0.9).toFixed(1),
          y: '12',
          height: '240',
          fill: '#e6eeff',
          rx: '5',
        }));
      }
    }

    // Diverging metric gridlines [-1, +1]
    const metricTicks = showPrice ? [1, 0, -1] : [1, 0.5, 0, -0.5, -1];
    for (const mv of metricTicks) {
      const y = base - mv * scale;
      svg.append(el('text', { x: L - 8, y: y + 4, fill: '#718097', 'text-anchor': 'end', 'font-size': '11' }, fmtNum(mv, 1)));
      svg.append(el('path', {
        d: `M${L} ${y.toFixed(1)}H${R}`,
        stroke: mv === 0 ? '#bdc8d8' : '#e5eaf2',
        'stroke-dasharray': mv === 0 ? '0' : '4 4',
      }));
    }

    // Bars, points, event diamonds, x-labels, and hit areas
    const hitNodes = [];
    items.forEach((item, i) => {
      const cx = X(i);
      const rawVal = item[metricKey];
      const v = rawVal != null && Number.isFinite(Number(rawVal)) ? Number(rawVal) : null;
      const cnt = Number(item[nKey] ?? 0);
      const low = cnt > 0 && cnt < minReq;
      const bw = Math.min(step * 0.54, 38);
      const evts = item.window_id ? (idx.eventsByWindow.get(item.window_id) || []) : [];
      const active = isSessions
        ? state.segmentId === item.window_id
        : ((item.window_id && state.windowId === item.window_id) || (item.day && state.windowId === item.day));

      if (active) {
        svg.append(el('path', { d: `M${cx.toFixed(1)} 10V254`, stroke: '#829fe8', 'stroke-dasharray': '3 4' }));
      }
      if (showPrice && item.close != null && Number.isFinite(Number(item.close))) {
        svg.append(el('circle', {
          cx: cx.toFixed(1),
          cy: YPrice(Number(item.close)).toFixed(1),
          r: active ? '5' : '3',
          stroke: '#345fe3',
          'stroke-width': '2',
          fill: 'white',
        }));
      }
      if (evts.length && !isSessions) {
        svg.append(el('rect', {
          x: (cx - 4).toFixed(1),
          y: '5',
          width: '8',
          height: '8',
          transform: `rotate(45 ${cx.toFixed(1)} 9)`,
          fill: evts.some(e => e.eligibility !== 'blocked') ? '#345fe3' : '#8896ab',
        }));
        if (evts.length > 1) {
          svg.append(el('text', {
            x: (cx + 8).toFixed(1),
            y: '13',
            fill: '#345fe3',
            'font-size': '10',
            'font-weight': '600',
          }, String(evts.length)));
        }
      }

      if (v === null || cnt === 0) {
        svg.append(el('text', {
          x: cx.toFixed(1),
          y: (base + 14).toFixed(1),
          fill: '#8490a1',
          'text-anchor': 'middle',
          'font-size': '11',
        }, '—'));
      } else {
        const barH = Math.max(2, Math.abs(v) * scale);
        const barY = v >= 0 ? base - barH : base;
        svg.append(el('rect', {
          rx: '2',
          x: (cx - bw / 2).toFixed(1),
          width: bw.toFixed(1),
          y: barY.toFixed(1),
          height: barH.toFixed(1),
          fill: v > 0 ? '#ef796e' : v < 0 ? '#29ae99' : '#8896ab',
          opacity: low ? '0.42' : '1',
        }));
        if (isSessions && step >= 28) {
          svg.append(el('text', {
            x: cx.toFixed(1),
            y: (v >= 0 ? barY - 6 : base + barH + 13).toFixed(1),
            fill: '#445570',
            'text-anchor': 'middle',
            'font-size': '10.5',
          }, fmtNum(v, 2)));
        }
      }

      if (isSessions) {
        if (step >= 26 || i % 2 === 0 || active) {
          svg.append(el('text', {
            x: cx.toFixed(1),
            y: '269',
            fill: active ? '#335de5' : (item.kind === 'pre' || item.kind === 'lunch' ? '#7a879d' : '#33415c'),
            'text-anchor': 'middle',
            'font-size': '11',
            'font-weight': active ? '600' : '400',
          }, itemLabel(item, 'sessions')));
        }
        if (i === 0 || item.trade_date !== items[i - 1].trade_date) {
          svg.append(el('text', {
            x: cx.toFixed(1),
            y: '284',
            fill: '#335de5',
            'text-anchor': 'middle',
            'font-size': '10.5',
            'font-weight': '600',
          }, shortDay(item.trade_date)));
        }
      } else if (step > 40 || i % (step > 23 ? 2 : 4) === 0 || active) {
        svg.append(el('text', {
          x: cx.toFixed(1),
          y: '273',
          fill: active ? '#335de5' : '#687891',
          'text-anchor': 'middle',
          'font-size': '11',
          'font-weight': active ? '600' : '400',
        }, itemLabel(item, state.grain)));
      }

      const hit = el('rect', {
        x: (cx - step / 2).toFixed(1),
        width: Math.max(8, step).toFixed(1),
        y: '0',
        height: String(H - 6),
        fill: 'transparent',
        tabindex: '0',
        role: 'button',
        'aria-label': `${itemAriaLabel(item, isSessions ? 'sessions' : state.grain)} ${metricLabel} ${fmtNum(v)} (${cnt} 条)`,
      });
      hit.style.cursor = 'pointer';
      if (item.window_id) hit.dataset.windowId = item.window_id;
      else if (item.day) hit.dataset.day = item.day;

      const selectThis = () => {
        if (isSessions) {
          state.segmentId = item.window_id;
          showTip(item, cx);
          if (handlers.onSelectSegment) handlers.onSelectSegment(item);
        } else if (handlers.onSelectWindow) {
          handlers.onSelectWindow(item.window_id || item.day);
        }
      };

      hit.addEventListener('mouseenter', () => showTip(item, cx));
      hit.addEventListener('mouseleave', hideTip);
      hit.addEventListener('focus', () => showTip(item, cx));
      hit.addEventListener('blur', hideTip);
      hit.addEventListener('click', selectThis);
      hit.addEventListener('keydown', e => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          selectThis();
        } else if (e.key === 'ArrowLeft' && i > 0) {
          e.preventDefault();
          hitNodes[i - 1].focus();
          const prev = items[i - 1];
          if (!isSessions && handlers.onSelectWindow) handlers.onSelectWindow(prev.window_id || prev.day);
        } else if (e.key === 'ArrowRight' && i < items.length - 1) {
          e.preventDefault();
          hitNodes[i + 1].focus();
          const next = items[i + 1];
          if (!isSessions && handlers.onSelectWindow) handlers.onSelectWindow(next.window_id || next.day);
        } else if (e.key === 'Escape') {
          hideTip();
        }
      });

      hitNodes.push(hit);
      svg.append(hit);
    });

    container.append(svg, tip);

    // Accessible equivalent data table (screen-reader accessible)
    const a11yTable = htmlEl('table', '', 'sr-only');
    const a11yHead = htmlEl('thead');
    const a11yHRow = htmlEl('tr');
    for (const col of ['时间', '主帖', metricLabel, '计分条数', '收盘价', '涨跌幅']) {
      a11yHRow.append(htmlEl('th', col));
    }
    a11yHead.append(a11yHRow);
    const a11yBody = htmlEl('tbody');
    for (const item of items) {
      const tr = htmlEl('tr');
      for (const cellText of [
        itemAriaLabel(item, isSessions ? 'sessions' : state.grain),
        String(item.total ?? 0),
        fmtNum(item[metricKey]),
        String(item[nKey] ?? 0),
        fmtPrice(item.close),
        fmtPct(item.pct_chg),
      ]) {
        tr.append(htmlEl('td', cellText));
      }
      a11yBody.append(tr);
    }
    a11yTable.append(a11yHead, a11yBody);
    container.append(a11yTable);
  }

  window.SentiChartRender = renderChart;
})();
