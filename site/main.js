(() => {
  const $ = (s) => document.querySelector(s);
  const fields = [...document.querySelectorAll('[data-zh]')];
  for (const el of fields) el.dataset.en = el.textContent;
  const docs = 'https://github.com/fishknowit/agentop';
  const page = new URL(location.href);
  let pref = page.searchParams.get('lang');
  if (!['zh', 'en'].includes(pref)) {
    try { pref = localStorage.getItem('agentop-lang'); } catch {}
  }
  let zh = pref ? pref === 'zh' : navigator.language.startsWith('zh');
  let mode = 'local';
  const hints = {
    local: ['--open', 'Discover local clients and open the web dashboard.', '自动发现本机客户端，在浏览器打开监控面板。'],
    widget: ['--tray', 'Pin a small quota monitor to your desktop. Requires Tk.', '打开置顶额度悬浮窗，需要 Tk 支持。'],
    demo: ['--showcase --open --port 0', 'Explore three simulated accounts offline. No sign-in needed.', '离线体验三个模拟账号，无需登录。']
  };
  function renderCommand() {
    const [arg, en, cn] = hints[mode];
    $('#cmd').textContent = 'python agentop.pyz ' + arg + (zh ? ' --lang zh' : ' --lang en');
    $('#hint').textContent = zh ? cn : en;
    for (const el of document.querySelectorAll('[data-mode]')) el.setAttribute('aria-pressed',el.dataset.mode === mode);
    $('#copy').classList.remove('done');
    $('#copied').textContent = '';
  }
  function language() {
    document.documentElement.lang = zh ? 'zh-CN' : 'en';
    document.title = zh ? 'agentop — AI 编程智能体监控台' : 'agentop — Mission control for coding agents';
    for (const el of fields) el.textContent = el.dataset[zh ? 'zh' : 'en'];
    for (const el of document.querySelectorAll('[data-docs]')) el.href = docs + (zh ? '/blob/main/README.zh-CN.md' : '#readme');
    $('#lang').setAttribute('aria-label', zh ? 'Switch to English' : '切换到中文');
    $('#demo').setAttribute('aria-label', zh ? '在线演示' : 'Interactive demo');
    $('#copy').setAttribute('aria-label', zh ? '复制命令' : 'Copy command');
    $('#menu').setAttribute('aria-label', zh ? '菜单' : 'Menu');
    renderCommand();
    window.dispatchEvent(new Event('agentop:language'));
  }
  language();
  $('#lang').onclick = () => {
    zh = !zh;
    language();
    const url = new URL(location.href);
    url.searchParams.set('lang',zh?'zh':'en');
    history.replaceState(null,'',url);
    try { localStorage.setItem('agentop-lang', zh?'zh':'en'); } catch {}
  };
  function menu(open) {
    $('#links').classList.toggle('open',open);
    $('#menu').setAttribute('aria-expanded', open);
  }
  $('#menu').onclick = () => menu(!$('#links').classList.contains('open'));
  document.addEventListener('click', e => { if (!e.target.closest('#menu')) menu(false); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') menu(false); });
  for (const el of document.querySelectorAll('[data-mode]')) el.onclick = () => {
    mode = el.dataset.mode;
    renderCommand();
  };
  let timer;
  $('#copy').onclick = async () => {
    clearTimeout(timer);
    try {
      await navigator.clipboard.writeText($('#cmd').textContent);
      $('#copy').classList.add('done');
      $('#copied').textContent = zh ? '已复制' : 'Copied';
    } catch {
      const selection = window.getSelection();
      selection.selectAllChildren($('#cmd'));
      $('#copied').textContent = zh ? '请手动复制' : 'Copy manually';
    }
    timer = setTimeout(() => { $('#copied').textContent = ''; $('#copy').classList.remove('done'); }, 2200);
  };
})();
