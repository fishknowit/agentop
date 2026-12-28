// Offline preview. Deliberately separate from the local monitor and its APIs.
(() => {
  const root = document.getElementById('demo');
  if (!root) return;
  const t = (en, zh) => document.documentElement.lang.startsWith('zh') ? zh : en;
  const $ = selector => root.querySelector(selector);
  const icons = {
    overview: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    forecast: '<path d="M3 17 10 10l4 4 7-8m-7 0h7v7"/>',
    widget: '<rect x="3" y="4" width="18" height="16" rx="2"/><rect x="11" y="11" width="7" height="6" rx="1"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>',
    moon: '<path d="M21 13A9 9 0 0 1 11 3a8 8 0 0 0 10 10Z"/>',
    zap: '<path d="M14 2 4 14h7l-1 8 10-12h-7z"/>',
    reset: '<path d="M3 4v6h6M3 10a9 9 0 1 1 1 7"/>',
    pulse: '<path d="M2 12h5l3-9 4 18 3-9h5"/>',
    shield: '<path d="M12 2 3 6v6q0 6 9 10 9-4 9-10V6zM12 8v5m0 3v.2"/>',
  };
  const icon = key => `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[key]}</svg>`;
  // Snapshots from the CLI showcase. Reset clocks refer to the simulated instant.
  const providers = [
    { key: 'claude', name: 'Claude Code', left: [64,82], reset: ['2h 42m','5d 09h'] },
    { key: 'codex', name: 'Codex', left: [91,68], reset: ['3h 18m','4d 17h'] },
    { key: 'antigravity', name: 'Antigravity', left: [78,46], reset: ['4h 08m','2d 09h'] }
  ];
  const sessions = [
    ['api-build', 'gpt-6.3-astra', 40],
    ['web-ui', 'claude-opus-5-6', 78],
    ['db-review', 'claude-sonnet-5-6', 34],
    ['docs', 'gemini-4-neon', 12]
  ];
  const series = [
    21,25,19,28,38,34,48,68,51,46,49,37,26,31,24,29,42,59,52,65,
    83,91,74,78,57,48,54,38,27,24,34,29,46,58,50,57,79,106,92,81,
    88,63,54,62,44,35,40,31,45,59,53,65,72,94,86,73,56,61,69,76,82
  ];
  const state = { view:'overview', week:0, light:false, pace:18, compact:false, tick:0 };
  let timer;
  const stopped = () => state.tick === 17;
  const dollars = cents => '$' + (cents / 100).toFixed(2);
  const spend = i => sessions[i][2] + (i ? Math.floor(state.tick / (i + 2)) : Math.min(state.tick, 16) * 10);
  const bar = value => `<div class="d-track"><i style="width:${value}%"></i></div>`;
  const duration = value => t(value, value.replace("d"," 天").replace("h"," 小时").replace("m"," 分钟"));
  const brand = p => `<img alt="" width="31" height="31" src="assets/${p.key}.png">`;
  const button = (key, label, active) => `<button type="button" data-do="${key}"${active === undefined ? '' : ' aria-pressed="' + active + '"'}>${label}</button>`;

  function toolbar() {
    const theme = state.light ? t('Dark panel','面板深色模式') : t('Light panel','面板浅色模式');
    const tabs = { overview:t('Overview','概览'), forecast:t('Forecast','额度预测'), widget:t('Widget','悬浮窗') };
    return `<div class="d-header">
      <div class="d-label"><span class="d-dots" aria-hidden="true"></span><span class="d-badge">${t('Simulated','模拟数据')}</span></div>
      <div class="d-tabs">${Object.entries(tabs).map(([key,title]) => button(key,icon(key)+title,state.view===key)).join('')}</div>
      <div class="d-controls">
        <button type="button" data-do="theme" title="${theme}" aria-label="${theme}">${icon(state.light?'moon':'sun')}</button>
        ${state.tick ? button('reset',icon('reset')+t('Reset','重置')) : button('run',icon('zap')+t('Simulate loop','模拟死循环'))}
      </div>
    </div>`;
  }
  function windows() {
    return `<div class="d-switch">${button('short',t('5h','5 小时'),!state.week)}${button('week',t('Weekly','7 天'),!!state.week)}</div>`;
  }
  function quotas() {
    return `<div class="d-quotas"><div class="d-heading"><strong>${t('Quota remaining','剩余额度')}</strong>${windows()}</div>
      ${providers.map(p => {
        const left = p.left[state.week];
        return `<div class="d-provider d-${p.key}">${brand(p)}
          <div class="d-meter"><div class="d-key"><strong>${p.name}</strong>
          <span>${t('Resets in ','距重置 ')}${duration(p.reset[state.week])}</span></div>${bar(left)}</div>
          <b>${left}%</b></div>`;
      }).join('')}</div>`;
  }
  function traffic() {
    const points = series.map((n,i) => [i * 10,120 - n]);
    const line = points.map(([x,y],i) => i ? `C${x-6} ${points[i-1][1]},${x-4} ${y},${x} ${y}` : `M0 ${y}`).join(' ');
    return `<div class="d-traffic">
      <div class="d-heading"><strong>${t('Token usage','Token 消耗')}</strong><span>${t('Last 60 min','近 60 分钟')}</span></div>
      <div class="d-rate">${icon('pulse')} <b>82,000</b> ${t('tokens/min','Token / 分钟')}</div>
      <div class="d-graph" role="img" aria-label="${t('60 minutes of simulated activity, peaking at 106,000 tokens per minute.','60 分钟模拟流量，每分钟峰值 106,000 Token。')}">
        <svg preserveAspectRatio="none" viewBox="0 0 600 120" aria-hidden="true">
          <defs><linearGradient id="demo-fill" x1="0" x2="0" y1="0" y2="1">
            <stop stop-color="currentColor" stop-opacity=".34"/><stop offset="1" stop-color="currentColor" stop-opacity=".015"/>
          </linearGradient></defs>
          <path class="d-gridlines" d="M0 0H600 M0 40H600 M0 80H600 M0 120H600 M0 0V120 M150 0V120 M300 0V120 M450 0V120 M600 0V120"/>
          <path d="${line}V120H0Z" fill="url(#demo-fill)"/>
          <path d="${line}" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke" fill="none"/>
        </svg>
        <i></i><div class="d-y"><span>120k</span><span>80k</span><span>40k</span><span>0</span></div>
        <div class="d-x"><span>−60m</span><span>−45m</span><span>−30m</span><span>−15m</span><span>${t('Now','现在')}</span></div>
        <div class="d-tooltip" hidden></div>
      </div>
    </div>`;
  }
  function sessionList() {
    return `<div class="d-sessions">
      <div class="d-heading"><strong>${t('API sessions','API 会话')} <small>4</small></strong><span>${t('Estimated cost per session','单次会话估算费用')}</span></div>
      <div class="d-cards">${sessions.map(([project,model],i) =>
        `<div class="d-session"><div><i></i>${project}<b>${dollars(spend(i))}</b></div>
        <div class="d-model">${model}</div></div>`).join('')}</div></div>`;
  }
  function forecast() {
    return `<div class="d-forecast">
      <div class="d-heading">${brand(providers[1])}<strong>${t('Codex weekly forecast','Codex 周额度预测')}</strong></div>
      <div class="d-forecast-grid"><div>
        <div class="d-key"><strong>${t('68% remaining','剩余 68%')}</strong><span>${t('Resets in 4d 17h','4 天 17 小时后重置')}</span></div>
        ${bar(68)}
        <label class="d-key" for="demo-pace">${t('Simulated daily use','模拟每日用量')}<b id="demo-pace-label"></b></label>
        <input id="demo-pace" type="range" min="5" max="30" step="1" value="${state.pace}">
        <div class="d-key"><span>5%</span><span>30%</span></div>
      </div><div>
        <div class="d-key">${t('Daily budget until reset','每天可用')}<b>14.4%</b></div>
        <div class="d-key">${t('Estimated time left','预计可用时间')}<b id="demo-eta"></b></div>
        <div class="d-outlook" role="status"></div>
      </div></div>
      <div class="d-note">${t('Move the slider to change the pace. The app estimates it from up to 24 hours of local quota history. Percentages refer to the full weekly allowance.','拖动滑块改变消耗速度。实际使用中，应用会根据最近最多 24 小时的本地额度记录估算速度。百分比均以周总额度为基准。')}</div>
    </div>`;
  }
  function updatePace() {
    const hours = 68 / state.pace * 24;
    const remaining = 68 - state.pace * 113 / 24;
    $('#demo-pace-label').textContent = state.pace + '%';
    $('#demo-pace').setAttribute('aria-valuetext',state.pace+'%');
    $('#demo-eta').textContent = remaining < 0
      ? duration(`${Math.floor(hours/24)}d ${Math.floor(hours%24)}h`) : t('Until reset','可用到重置');
    $('.d-outlook').textContent = remaining < 0
      ? t(`Quota runs out ${Math.round(113-hours)}h before reset.`,`预计提前 ${Math.round(113-hours)} 小时用完。`)
      : t(`${remaining.toFixed(1)}% left at reset.`,`重置时预计还剩 ${remaining.toFixed(1)}%。`);
    $('.d-outlook').classList.toggle('d-early',remaining < 0);
  }
  function widget() {
    return `<div class="d-preview">
      <div class="d-example"><strong>${t('Desktop widget','桌面悬浮窗')}</strong>
        <p>${t('Keep your quotas in sight while you code. Try switching quota windows or shrinking the preview.','边写代码边看剩余额度。切换额度周期，或试试紧凑视图。')}</p>
        <code>python agentop.pyz --tray</code></div>
      <div class="d-widget">
        <div class="d-heading"><strong>agentop</strong>${windows()}</div>
        ${providers.map(p => `<div class="d-key d-${p.key}">${brand(p)}${p.name}<b>${p.left[state.week]}%</b></div>
          ${!state.compact ? bar(p.left[state.week]) : ''}`).join('')}
        ${button('compact',state.compact?t('Expand','展开'):t('Compact','紧凑模式'),state.compact)}
      </div>
    </div>`;
  }
  function breaker() {
    return `<div class="d-breaker">
      ${icon('shield')}<div><strong role="status" id="demo-alert"></strong>
        <div class="d-reason"></div>
        ${bar(20)}
      </div><b id="demo-price"></b>${button('replay',icon('reset')+t('Replay','重播'))}
    </div>`;
  }
  function updateLoop() {
    const cost = spend(0);
    const tripped = cost >= 200;
    const errors = Math.min(4, Math.floor((state.tick + 2) / 4));
    const notice = tripped ? t('Circuit breaker triggered','已触发熔断') : t('Retry loop detected','检测到循环重试');
    root.classList.toggle('d-tripped',tripped);
    if ($('#demo-alert').textContent !== notice) $('#demo-alert').textContent = notice;
    $('.d-reason').textContent = stopped()
      ? t('api-build · 403 · Next retry blocked. 3 other sessions still running.','api-build · 403 · 已拦截下一次重试，其余 3 个会话继续运行。')
      : `api-build · tsc --noEmit · TS2322 × ${errors}`;
    $('.d-breaker i').style.width = cost/2+'%';
    $('#demo-price').textContent = dollars(cost)+' / $2.00';
    $('[data-do="replay"]').hidden = !stopped();
    root.querySelectorAll('.d-session b').forEach((el,i) => { el.textContent = dollars(spend(i)); });
  }
  function render(focusKey) {
    const content = state.view === 'overview' ? `<div class="d-grid">${quotas()}${traffic()}</div>${sessionList()}`
      : state.view === 'forecast' ? forecast() : widget();
    root.classList.toggle('d-light',state.light);
    root.classList.remove('d-tripped');
    root.innerHTML = `<div class="d-shell">${toolbar()}${state.tick ? breaker() : ''}${content}</div>`;
    if (state.tick) updateLoop();
    if (state.view === 'forecast') updatePace();
    if (focusKey) $(`[data-do="${focusKey}"]`)?.focus({preventScroll:true});
  }
  root.addEventListener('click', event => {
    const key = event.target.closest('button')?.dataset.do;
    if (!key) return;
    switch (key) {
      case 'theme': state.light = !state.light; break;
      case 'short': case 'week': state.week = Number(key === 'week'); break;
      case 'compact': state.compact = !state.compact; break;
      case 'overview': case 'widget': case 'forecast': state.view = key; break;
      case 'run': case 'replay':
        state.view = 'overview';
        state.tick = 2;
        clearInterval(timer);
        timer = setInterval(() => {
          state.tick++;
          updateLoop();
          if (stopped()) clearInterval(timer);
        },420);
        render('reset');
        const box = root.getBoundingClientRect();
        if (box.top < 0 || box.top + Math.min(box.height, 480) > window.innerHeight) {
          root.scrollIntoView({block:'start'});
        }
        return;
      case 'reset': clearInterval(timer); state.tick = 0; render('run'); return;
      default: return;
    }
    render(key);
  });
  root.addEventListener('input', event => {
    if (event.target.id === 'demo-pace') {
      state.pace = Number(event.target.value);
      updatePace();
    }
  });
  root.addEventListener('pointermove', event => {
    const graph = event.target.closest('.d-graph');
    const tip = $('.d-tooltip');
    if (!tip) return;
    tip.hidden = !graph;
    if (!graph) return;
    const rect = graph.getBoundingClientRect();
    const minute = Math.max(0,Math.min(60,Math.round((event.clientX - rect.left) / rect.width * 60)));
    tip.style.left = Math.max(16,Math.min(84,minute/60*100))+'%';
    tip.style.bottom = series[minute]/120*100+'%';
    tip.textContent = (minute === 60 ? t('Now','现在') : t(`${60-minute}m ago`,`${60-minute} 分钟前`))+' · '+series[minute]+'k';
  });
  root.addEventListener('pointerleave', () => { const tip = $('.d-tooltip'); if (tip) tip.hidden = true; });
  window.addEventListener('agentop:language', () => render());
  render();
})();
