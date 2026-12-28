"use strict";

const $ = id => document.getElementById(id);
const money = x => {
  const n = Number(x || 0);
  const abs = Math.abs(n);
  return (n < 0 ? "-$" : "$") + abs.toFixed(abs && abs < 0.01 ? 4 : 2);
};
const count = x => Number(x || 0).toLocaleString("en-US", { notation: "compact", maximumFractionDigits: 1 });
const ratio = (cached, input) => input ? Math.round(100 * cached / input) + "%" : "—";
const pad = x => String(x).padStart(2, "0");
const time = t => new Date(t * 1000).toTimeString().slice(0, 8);
const svgNS = "http://www.w3.org/2000/svg";

const node = (tag, cls, value) => {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (value != null) el.textContent = value;
  return el;
};

function icon(id) {
  const el = document.createElementNS(svgNS, "svg");
  const use = document.createElementNS(svgNS, "use");
  el.setAttribute("class", "icon");
  el.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#" + id);
  el.append(use);
  return el;
}

function meter(label, percent, color) {
  const el = document.createElementNS(svgNS, "svg");
  const rect = document.createElementNS(svgNS, "rect");
  const value = Math.min(100, Math.max(0, Number.isFinite(percent) ? percent : 0));
  el.setAttribute("class", "meter " + color);
  el.setAttribute("role", "meter");
  el.setAttribute("aria-valuenow", String(+value.toFixed(1)));
  el.setAttribute("aria-label", label);
  rect.setAttribute("width", value + "%");
  rect.setAttribute("height", "100%");
  el.append(rect);
  return el;
}

function hashId(text) {
  return [...String(text)].reduce((v, c) => (v * 31 + c.codePointAt(0)) | 0, 17);
}

let state, selected, hover, issuesOnly = false;
let seen = new Set(), pending = [], busy = false;
let dialogSession = null;
let connState = "connecting";
let actionNotice = "";
let pollController = null;
let pollTimer = null;

const modal = $("alert");
const watch = () => state?.mode === "watch";
const mixed = () => state?.mode === "proxy" && state.watching;
const isReadOnly = s => watch() || Boolean(s?.read_only);
const set = (id, value) => { $(id).textContent = value; };

let langExplicit = false;
let themeExplicit = false;
let zh = typeof navigator !== "undefined" && String(navigator.language || "").toLowerCase().startsWith("zh");
const darkQuery = typeof window !== "undefined" && window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
let dark = Boolean(darkQuery && darkQuery.matches);
let period, metric = "tokens";

try {
  const savedLang = localStorage.getItem("agentop-lang");
  if (savedLang === "zh" || savedLang === "en") {
    zh = savedLang === "zh";
    langExplicit = true;
  }
  const savedTheme = localStorage.getItem("agentop-theme");
  if (savedTheme === "dark" || savedTheme === "light") {
    dark = savedTheme === "dark";
    themeExplicit = true;
  }
} catch {}

if (darkQuery) {
  const onThemeChange = e => {
    if (!themeExplicit) {
      dark = e.matches;
      preferences();
    }
  };
  if (darkQuery.addEventListener) darkQuery.addEventListener("change", onThemeChange);
  else if (darkQuery.addListener) darkQuery.addListener(onThemeChange);
}

const tr = (cn, en) => (zh ? cn : en);
const reason = s => (zh && s.reason_zh ? s.reason_zh : s.reason);

const human = (seconds, precise = false) => {
  if (!Number.isFinite(seconds)) return tr("重置时间未提供", "Reset unknown");
  const clamped = Math.max(0, seconds);
  const m = Math.floor(clamped / 60);
  const days = Math.floor(m / 1440), hours = Math.floor(m / 60) % 24;
  if (precise) return (days ? days + tr(" 天 ", "d ") : "") + pad(hours) + ":" + pad(m % 60) + ":" + pad(Math.floor(clamped) % 60);
  if (days) return days + tr(" 天 ", "d ") + hours + tr(" 小时", "h");
  if (hours) return hours + tr(" 小时 ", "h ") + (m % 60) + tr(" 分", "m");
  return m + tr(" 分钟", "m");
};

const dateTime = seconds => {
  if (!Number.isFinite(seconds)) return "";
  const d = new Date(seconds * 1000);
  return (zh ? (d.getMonth() + 1) + "月" + d.getDate() + "日" : d.toLocaleDateString("en-US", { month: "short", day: "numeric" })) + " " + time(seconds).slice(0, 5);
};

const titleFor = (id, text) => {
  const el = $(id);
  el.title = text;
  el.setAttribute("aria-label", text);
};

const statusText = s => ({
  idle: tr("空闲", "Idle"),
  active: tr("活跃", "Active"),
  paused: tr("已暂停", "Paused"),
  tripped: isReadOnly(s) ? tr("告警", "Alert") : tr("已熔断", "Tripped"),
})[s.status] || s.status;

const labelFor = q => {
  if (!q) return tr("剩余额度", "Remaining");
  if (q.minutes === 10080 || ["Weekly", "Codex 7d"].includes(q.label)) return tr("周额度剩余", "Weekly left");
  if (q.minutes === 300 || ["5h", "Codex 5h"].includes(q.label)) return tr("5 小时额度剩余", "5h left");
  return q.label;
};

function trippedSessions() {
  return state ? state.sessions.filter(s => s.status === "tripped") : [];
}

function updateDocumentTitle(pageText) {
  const n = trippedSessions().length;
  document.title = (n > 0 ? "(! " + n + ") " : "") + "agentop · " + pageText;
}

function renderConnection() {
  const el = $("connection");
  el.classList.toggle("live", connState === "live");
  el.classList.toggle("offline", connState === "offline");
  set("connection", connState === "live" ? tr("本地已连接", "Local") : connState === "offline" ? tr("连接中断", "Offline") : tr("连接中", "Connecting"));
}

function currentPageText(view) {
  return {
    home: document.body.classList.contains("compact") ? tr("订阅额度", "Quotas") : tr("用量总览", "Usage overview"),
    sessions: tr("会话管理", "Sessions"),
    events: tr("活动记录", "Activity log"),
  }[view];
}

function navigate() {
  const view = !state?.subscriptions && ["sessions", "events"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "home";
  document.body.dataset.view = view;
  document.querySelectorAll("nav a").forEach(a => a.setAttribute("aria-current", a.hash === "#" + view ? "page" : "false"));
  const text = currentPageText(view);
  set("pageTitle", text);
  updateDocumentTitle(text);
  if (state) plot();
}

function preferences(skipUpdate = false) {
  document.documentElement.lang = tr("zh-CN", "en");
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  for (const el of document.querySelectorAll("[data-en]")) {
    el.dataset.zh ??= el.textContent;
    el.textContent = tr(el.dataset.zh, el.dataset.en);
  }
  $("language").lastElementChild.textContent = tr("EN", "中文");
  $("theme").replaceChildren(icon(dark ? "sun" : "moon"));
  titleFor("theme", dark ? tr("切换浅色模式", "Light theme") : tr("切换深色模式", "Dark theme"));
  titleFor("language", tr("English", "简体中文"));
  titleFor("dismiss", tr("关闭", "Close"));
  titleFor("sort", tr("会话排序", "Sort sessions"));
  titleFor("query", tr("搜索会话或模型", "Search sessions or models"));
  $("query").placeholder = tr("搜索会话或模型", "Search session or model");
  titleFor("setup", tr("添加服务", "Add service"));
  titleFor("mini", tr("置顶浮窗", "Floating window"));
  titleFor("closeMini", tr("关闭", "Close"));
  titleFor("closeSetup", tr("关闭", "Close"));
  titleFor("syncQuota", tr("刷新官方额度", "Refresh quotas"));
  titleFor("tokenTab", tr("查看 Token 曲线", "Show token trend"));
  titleFor("costTab", tr("查看费用曲线", "Show spend trend"));
  titleFor("dailyBars", tr("过去七天的账号用量", "Account usage over the last seven dates"));
  titleFor("groupPicker", tr("模型组", "Model group"));
  renderConnection();
  navigate();
  if (state && !skipUpdate) update();
}

$("language").onclick = () => {
  langExplicit = true;
  zh = !zh;
  try { localStorage.setItem("agentop-lang", tr("zh", "en")); } catch {}
  preferences();
};

$("theme").onclick = () => {
  themeExplicit = true;
  dark = !dark;
  try { localStorage.setItem("agentop-theme", dark ? "dark" : "light"); } catch {}
  preferences();
};

window.addEventListener("hashchange", () => { navigate(); window.scrollTo(0, 0); });

// Contours frame the dial. They carry no measurements.
$("terrain").innerHTML = Array.from({ length: 42 }, (_, i) =>
  '<path d="M-70 ' + (18 + 6 * i) + " C70 " + (28 + 7 * i) + " 107 " + (247 + i) + " 282 " + (198 + 4 * i) +
  " S 560 " + (80 + 5.9 * i) + " 697 " + (155 + 3.3 * i) + " S 840 " + (270 - 6 * i) + " 980 " + (38 - 2.7 * i) + '"/>'
).join("");

const marks = Array.from({ length: 100 }, (_, i) => {
  const mark = document.createElementNS(svgNS, "line");
  mark.setAttribute("x1", 100);
  mark.setAttribute("x2", 100);
  mark.setAttribute("y1", 15);
  mark.setAttribute("y2", i % 10 === 0 ? 28 : 25);
  mark.setAttribute("transform", "rotate(" + i * 3.6 + " 100 100)");
  $("marks").append(mark);
  return mark;
});

// Services are selected on the server. An Antigravity pool is never a native Claude subscription.
const names = { claude: "Claude Code", antigravity: "Antigravity", codex: "Codex" };
const shortPct = q => {
  if (!q || !Number.isFinite(q.remaining)) return "—";
  if (q.remaining > 0 && q.remaining < 0.1) return "<0.1";
  if (q.remaining < 100 && q.remaining > 99.9) return ">99.9";
  return String(+q.remaining.toFixed(1));
};
const groups = () => state?.antigravity?.groups || [];
const active = key => Boolean(state?.enabled?.includes(key));
const detected = key => Boolean(state?.detected?.includes(key));
let preview = false, activeView = 0, miniWindow = null, compactData = [];

function brand(key) {
  const img = node("img", "mark");
  img.alt = "";
  img.src = "/brands/" + key + ".png";
  return img;
}

function setupError(message = "") {
  $("sourceError").hidden = !message;
  set("sourceError", message);
}

function temporaryHintText() {
  return tr(
    "当前为临时会话模式：服务变更仅对本次运行生效，不会保存到本机配置文件。",
    "Temporary session: service changes apply to this run only and are not saved to disk."
  );
}

function options() {
  $("configure").hidden = true;
  $("options").hidden = false;
  set("setupTitle", tr("添加服务", "Add service"));
  setupError();
  const el = $("options");
  el.replaceChildren(node("p", null, state.discovery_enabled
    ? tr("启动时会自动添加已安装的命令行客户端，无需在后台运行。移除后可在这里重新添加。",
         "Installed CLIs are added at startup, even when closed. You can add removed services again here.")
    : tr("本次启动未自动添加客户端。点击「重新检测」查看本机可用的服务，再选择需要的服务。",
         "Automatic setup is off for this run. Use Scan again to find installed CLIs, then choose a service.")));
  for (const [key, name] of Object.entries(names)) {
    const row = node("button", "serviceOption"), info = node("span");
    const isActive = active(key);
    const status = isActive ? tr("已添加", "Added") : detected(key) ? tr("已检测到", "Detected") : tr("手动设置", "Manual setup");
    const description = {
      claude: tr("通过状态栏更新", "Status line"),
      antigravity: tr("通过 agy 读取模型组", "Model groups via agy"),
      codex: tr("使用 ChatGPT 登录", "ChatGPT sign-in"),
    };
    info.append(node("b", null, name), node("small", null, description[key]));
    row.append(brand(key), info, node("span", "sourceStatus" + (isActive || detected(key) ? " found" : ""), status), icon("next"));
    row.dataset.provider = key;
    row.onclick = () => configureSource(key);
    el.append(row);
  }
  const scan = node("button", "scan");
  scan.append(icon("refresh"), node("span", null, tr("重新检测", "Scan again")));
  scan.onclick = async () => {
    scan.disabled = true;
    try {
      const data = await request("/api/sources/scan", {});
      state.detected = data.detected;
      options();
      const n = data.detected.filter(k => !active(k)).length;
      if (!n) {
        $("options").append(node("small", "scanResult", tr(
          "未找到新客户端。仅安装编辑器扩展可能没有命令行工具。请检查 PATH，Windows 需原生 .exe。选择上方服务可查看自定义路径设置。",
          "No new clients found. An editor extension may lack the CLI. Check PATH and use a native .exe on Windows. Select a service for custom path instructions."
        )));
        return;
      }
      $("options").append(node("small", "scanResult", tr(
        "发现 " + n + " 个可添加的客户端，选择上方服务即可添加。",
        "Found " + n + " available. Select a service to add it."
      )));
    } catch {
      scan.disabled = false;
      setupError(tr("检测失败，请重试。", "Could not scan. Try again."));
    }
  };
  el.append(scan);
  if (state?.temporary) {
    el.append(node("small", "tempHint", temporaryHintText()));
  }
}

const launchCommand = () => state?.portable ? "python agentop.pyz" : state?.console_entry ? "agentop" : "python -m agentop";
const panelPort = () => state.panel_port || Number(location.port) || 80;
const historyHint = () => ({
  pending: tr("本地历史已开启，正在等待周额度读数。", "Local history is enabled. Waiting for a weekly reading."),
  saved: tr("本次样本已保存到本机，重启后可继续预测。", "This sample is saved locally and can be used after restart."),
  memory: tr("无法保存历史，本次预测仅使用内存中的样本。", "History could not be saved. This forecast uses in-memory samples only."),
})[state.quota_sync?.history];

function configureSource(key) {
  setupError();
  const exists = active(key);
  const claudePort = panelPort();
  const portHint = $("setupPort");
  portHint.hidden = key !== "claude" || (!state.ephemeral_port && claudePort === 8787);
  portHint.textContent = state.ephemeral_port
    ? tr("当前端口由系统临时分配。状态栏会记住此端口，以后请用 --port " + claudePort + " 启动面板。",
         "This port was assigned automatically. The status line will remember it. Start the dashboard with --port " + claudePort + " on future runs.")
    : tr("下次启动请继续使用 --port " + claudePort + "。", "Keep using --port " + claudePort + " on future runs.");
  const tempNote = state?.temporary ? "\n" + temporaryHintText() : "";

  $("options").hidden = true;
  $("configure").hidden = false;
  set("setupTitle", exists ? tr("管理服务", "Manage service") : tr("添加服务", "Add service"));
  $("sourceTag").replaceChildren(brand(key), node("b", null, names[key]));
  const steps = {
    claude: [
      (state.portable
        ? tr("在 agentop.pyz 所在目录运行下方命令。若文件已改名，请替换命令中的文件名。", "Run this command in the folder containing agentop.pyz. Adjust the filename if you renamed it. ")
        : tr("在安装 agentop 的终端运行下方命令。", "Run this command from your agentop installation. ")) +
        tr("再打开 Claude Code，首次收到带额度的响应后状态栏会自动上报。", "Start Claude Code. The first eligible response sends its quota windows."),
      launchCommand() + " --install-claude-status --port " + claudePort,
      tr("保留现有自定义状态栏。移除服务会停止接收数据，撤销配置请运行 " + launchCommand() + " --remove-claude-status。", "Existing custom status lines are preserved. Removing stops reports. Undo setup with " + launchCommand() + " --remove-claude-status.") + tempNote,
    ],
    antigravity: [
      tr("用已登录的 Antigravity CLI 读取模型组的剩余额度。可用以下命令检查。", "Read quotas for model groups with your signed-in Antigravity CLI. Verify with this command."),
      "agy usage --json",
      tr("登录可运行 agy login。组内额度共享，每 5 分钟更新一次。", "Use agy login to sign in. Limits are shared within each group. Refreshes every five minutes.") + tempNote,
    ],
    codex: [
      tr("使用 ChatGPT 登录 Codex 后，自动读取官方上报的额度和重置时间。", "Sign in to Codex with ChatGPT to read reported limits and reset times."),
      "codex login status",
      tr("若未登录，请在终端运行 codex login。每 5 分钟同步，未上报的窗口会留空。", "Use codex login to sign in. Refreshes every five minutes. Unreported windows stay empty.") + tempNote,
    ],
  }[key];
  set("instructions", steps[0]);
  set("setupText", steps[1]);
  const variable = { claude: "AGENTOP_CLAUDE_BIN", antigravity: "AGENTOP_AGY_BIN", codex: "AGENTOP_CODEX_BIN" }[key];
  const customPath = detected(key) ? "" : "\n" + tr(
    "检测不到客户端？将 " + variable + " 设为可信命令行程序的绝对路径（Windows 使用 .exe），再重启面板。",
    "CLI missing? Set " + variable + " to the absolute path of a trusted executable (.exe on Windows), then restart the dashboard."
  );
  const historyNote = key === "codex" && historyHint() ? "\n" + historyHint() : "";
  set("configHint", steps[2] + customPath + historyNote);
  set("copySetup", tr("复制命令", "Copy command"));
  set("cancelSetup", tr("返回", "Back"));
  $("cancelSetup").onclick = options;
  const btn = $("commit");
  btn.className = exists ? "remove" : "primary";
  btn.textContent = exists ? tr("移除服务", "Remove service") : tr("添加", "Add");
  btn.disabled = false;
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      await request("/api/sources", { provider: key, enabled: !exists });
      $("setupDialog").close();
      await refresh(true);
    } catch {
      btn.disabled = false;
      setupError(tr("无法保存，请检查本机配置目录权限。", "Could not save. Check the configuration directory."));
    }
  };
}

function openSetup(key) {
  if (!state?.configurable) return;
  if (key) configureSource(key);
  else options();
  if (!$("setupDialog").open) $("setupDialog").showModal();
}

$("setup").onclick = $("begin").onclick = () => openSetup();
$("closeSetup").onclick = () => $("setupDialog").close();

function switchPreview(on) {
  activeView++;
  preview = on;
  metric = "tokens";
  period = undefined;
  selected = null;
  previousDay = undefined;
  location.hash = "home";
  refresh(true);
}

$("preview").onclick = () => switchPreview(true);
$("backHome").onclick = () => switchPreview(false);

$("copySetup").onclick = async () => {
  try {
    await navigator.clipboard.writeText($("setupText").textContent);
    set("copySetup", tr("已复制", "Copied"));
  } catch {
    window.getSelection().selectAllChildren($("setupText"));
    set("copySetup", tr("请手动复制", "Copy selection"));
  }
};

function provider(id, title, source, weekly, five, synced, pendingMsg) {
  const card = $(id);
  const put = (cls, text) => { card.querySelector("." + cls).textContent = text; };
  put("name", title);
  put("origin", source);
  card.querySelector(".origin").title = synced ? tr("上次同步 ", "Last sync ") + dateTime(synced) : source;
  put("big", shortPct(weekly));
  put("unit", weekly ? "%" : "");
  const ring = card.querySelector(".ring");
  const weeklyPct = weekly && Number.isFinite(weekly.remaining) ? Math.min(100, Math.max(0, weekly.remaining)) : 0;
  ring.setAttribute("stroke-dasharray", weeklyPct + " 100");
  card.classList.toggle("absent", !weekly);
  const reset = q => (q && q.reset_at != null ? human(q.reset_at - state.now, true) : tr("重置时间未提供", "Reset unknown"));
  put("reset", weekly ? (weekly.reset_at != null ? tr("距重置 ", "Resets in ") + reset(weekly) : reset(weekly)) : tr("未上报周额度", "Weekly quota unavailable"));
  card.querySelector(".reset").title = weekly?.reset_at != null ? dateTime(weekly.reset_at) : "";
  put("fiveValue", five ? shortPct(five) + "%" : tr("未提供", "Unavailable"));
  put("fiveReset", five ? reset(five) : "");
  card.querySelector(".fiveReset").title = five?.reset_at != null ? dateTime(five.reset_at) : "";

  const fill = card.querySelector(".fiveFill");
  if (fill) {
    const fivePct = five && Number.isFinite(five.remaining) ? Math.min(100, Math.max(0, five.remaining)) : 0;
    fill.setAttribute("width", String(fivePct));
    fill.classList.toggle("absent", !five);
    fill.classList.toggle("critical", Boolean(five && five.remaining <= 5));
    fill.classList.toggle("low", Boolean(five && five.remaining > 5 && five.remaining <= 20));
  }

  const config = card.querySelector(".more"), help = card.querySelector(".pending");
  config.hidden = !state.configurable;
  config.title = tr("管理 ", "Manage ") + title;
  config.setAttribute("aria-label", config.title);
  config.onclick = help.onclick = () => openSetup(id);
  help.hidden = !pendingMsg;
  help.textContent = pendingMsg || "";
  const hide = Boolean(pendingMsg && !weekly && !five);
  card.querySelector(".pBody").hidden = card.querySelector(".five").hidden = hide;
  if (!card.hidden) compactData.push({ id, title, source, weekly, five, pending: pendingMsg });
}

function providers() {
  const ag = state.antigravity, sync = state.quota_sync, cl = state.claude;
  const logSources = Array.isArray(state.log_sources) ? state.log_sources : null;
  const hasCodexLogs = logSources ? logSources.includes("codex") : Boolean(state.local_logs);
  const enabled = Object.keys(names).filter(k =>
    active(k)
    || (k === "codex" && (hasCodexLogs || Boolean(sync)))
    || (k === "antigravity" && Boolean(ag))
    || (k === "claude" && Boolean(cl))
  );

  const welcome = watch() && !enabled.length && (Boolean(state.subscriptions) || (Boolean(state.configurable) && !state.local_logs));
  const showAccounts = !welcome && enabled.length > 0 && Boolean(ag || sync || cl || state.subscriptions || state.configurable);
  const compact = watch() && (welcome || showAccounts || Boolean(state.subscriptions));

  if (compact !== document.body.classList.contains("compact")) {
    document.body.classList.toggle("compact", compact);
    const history = document.querySelector(".daily-usage");
    if (compact) document.querySelector(".events").before(history);
    else $("projection").after(history);
  }

  document.body.classList.remove("boot");
  document.body.classList.toggle("firstVisit", welcome);
  $("welcome").hidden = !welcome;
  if (welcome) set("welcomeHint", state.discovery_enabled
    ? tr("安装 Claude Code、agy 或 Codex 命令行工具后，重启即可自动添加。已移除的服务可手动加回。",
         "Install the Claude Code, agy or Codex CLI and restart to add it automatically. You can add removed services manually.")
    : tr("自动添加已关闭。选择「添加服务」后可以检测本机客户端或手动设置。",
         "Automatic setup is off. Choose Add service to scan for local clients or set one up manually."));
  $("accounts").hidden = !showAccounts;
  $("accounts").dataset.count = String(enabled.length);
  $("setup").hidden = !state.configurable || welcome;
  $("backHome").hidden = !preview;
  $("projection").hidden = compact && !state.forecast;

  const codexSoleSource = logSources
    ? (logSources.length === 1 && logSources[0] === "codex" && !ag && !cl && enabled.every(k => k === "codex"))
    : (compact && !ag && !cl && enabled.length === 1 && enabled[0] === "codex");
  $("localTitle").textContent = (codexSoleSource ? "Codex · " : "") + tr("本机用量", "Local usage");
  $("overview").hidden = Boolean(state.subscriptions);
  $("mixedHint").hidden = !mixed();
  document.body.classList.toggle("onlyQuota", Boolean(state.subscriptions));
  if (state.subscriptions && document.body.dataset.view !== "home") navigate();
  $("mini").hidden = !(compact || showAccounts) || welcome;

  if (state.showcase) $("syncQuota").hidden = true;
  $("policy").hidden = Boolean(state.subscriptions);
  if (document.body.dataset.view === "home") {
    const pageText = currentPageText("home");
    set("pageTitle", pageText);
    updateDocumentTitle(pageText);
  }
  if (location.hash === "#add" && state.configurable) {
    history.replaceState(null, "", location.pathname + "#home");
    openSetup();
  }

  if (!showAccounts) {
    compactData = [];
    drawMini();
    return;
  }

  compactData = [];
  for (const key of Object.keys(names)) $(key).hidden = !enabled.includes(key);
  const since = ts => (ts ? tr("更新于 ", "Updated ") + time(ts) : "");
  provider(
    "claude",
    "Claude Code",
    cl ? since(cl.checked) : detected("claude") ? tr("已检测到客户端", "Client detected") : tr("状态栏", "Status line"),
    cl?.windows?.seven_day,
    cl?.windows?.five_hour,
    cl?.checked,
    !cl
      ? tr("连接状态栏，接收额度 →", "Connect status line →")
      : !Object.keys(cl.windows || {}).length
        ? tr("等待状态栏更新", "Waiting for a new report")
        : null
  );

  const picker = $("groupPicker"), list = groups();
  const sig = JSON.stringify([zh, list.map(g => g.name)]);
  const groupName = g => (g.name === "Gemini Models" ? "Gemini" : g.name === "Claude and GPT models" ? tr("Claude 与 GPT", "Claude & GPT") : g.name);
  if (picker.dataset.signature !== sig) {
    const value = picker.value;
    picker.replaceChildren(...list.map(g => new Option(groupName(g), g.name)));
    if (list.some(g => g.name === value)) picker.value = value;
    picker.dataset.signature = sig;
  }
  picker.hidden = list.length < 2;
  const group = list.find(g => g.name === picker.value) || list[0];
  const waiting = ag?.busy || !ag?.checked;
  const agLabel = waiting ? tr("同步中…", "Syncing…") : ag?.failed ? tr("同步失败", "Sync failed") : group ? groupName(group) : "agy";
  provider(
    "antigravity",
    "Antigravity",
    agLabel,
    group?.windows?.weekly,
    group?.windows?.["5h"],
    ag?.checked,
    !list.length ? (waiting ? tr("正在读取额度…", "Reading quotas…") : tr("检查 agy 登录状态 →", "Check agy sign-in →")) : null
  );
  $("antigravity").querySelector(".origin").hidden = !picker.hidden;

  const findWindow = (minutes, labels) => state.quotas.find(q => q.minutes === minutes || labels.includes(q.label));
  const codexName = sync?.busy
    ? tr("同步中…", "Syncing…")
    : sync?.source === "codex"
      ? since(sync.checked)
      : sync
        ? (state.quotas.length ? tr("同步失败 · 日志", "Sync failed · Logs") : tr("同步失败", "Sync failed"))
        : tr("本机日志", "Local logs");
  provider(
    "codex",
    "Codex",
    codexName,
    findWindow(10080, ["Weekly", "Codex 7d"]),
    findWindow(300, ["5h", "Codex 5h"]),
    sync?.checked,
    !state.quotas.length ? (sync?.busy ? tr("正在读取额度…", "Reading quotas…") : tr("检查 Codex 登录状态 →", "Check Codex sign-in →")) : null
  );

  if (compact) {
    $("clockText").hidden = $("quotaSource").hidden = true;
  } else {
    $("quotaSource").hidden = true;
  }
  if (state.forecast) {
    set("quotaTitle", tr("Codex 周额度预计可用", "Codex weekly runway"));
    set("primaryLabel", tr("预计可用", "Runway"));
    set("paceLabel", tr("日均消耗", "Daily pace"));
  }
  drawMini();
}

$("groupPicker").onchange = providers;

function drawMini() {
  if (!miniWindow || miniWindow.closed) return;
  const doc = miniWindow.document;
  doc.documentElement.dataset.theme = dark ? "dark" : "light";
  const head = node("div", "widgetHead");
  head.append(
    node("strong", null, "agentop"),
    node("small", null, state?.showcase ? tr("离线演示", "Sample") : tr("剩余额度", "Remaining")),
    node("span", null, tr("5 小时", "5h")),
    node("span", null, tr("周", "7d"))
  );
  doc.body.replaceChildren(head);
  for (const entry of compactData) {
    const row = node("div", "widgetRow");
    const titleEl = node("b", null, entry.title);
    titleEl.title = entry.title;
    row.append(brand(entry.id), titleEl);
    for (const q of [entry.five, entry.weekly]) {
      const cls = !q ? "na" : q.remaining <= 5 ? "critical" : q.remaining <= 20 ? "low" : "";
      const cell = node("span", cls, q ? shortPct(q) + "%" : "—");
      if (q?.reset_at != null) cell.title = dateTime(q.reset_at);
      row.append(cell);
    }
    const subText = entry.pending || (
      (entry.id === "antigravity" ? entry.source + " · " : "") +
      (entry.weekly?.reset_at != null ? tr("距重置 ", "Reset in ") + human(entry.weekly.reset_at - state.now, true) : tr("重置时间未提供", "Reset unknown"))
    );
    const sub = node("small", null, subText);
    sub.title = subText;
    row.append(sub);
    doc.body.append(row);
  }
  if (!compactData.length) doc.body.append(node("p", null, tr("请在面板添加服务", "Add a service in the dashboard")));
}

$("mini").onclick = async () => {
  if (miniWindow && !miniWindow.closed) {
    miniWindow.close();
    return;
  }
  if (window.documentPictureInPicture) {
    try {
      const pip = await window.documentPictureInPicture.requestWindow({ width: 328, height: 60 + Math.max(1, compactData.length) * 68 });
      miniWindow = pip;
      const link = pip.document.createElement("link");
      link.rel = "stylesheet";
      link.href = new URL("/app.css", location.origin).href;
      pip.document.head.append(link);
      pip.document.body.className = "widget";
      pip.addEventListener("pagehide", () => { if (miniWindow === pip) miniWindow = null; }, { once: true });
      drawMini();
      return;
    } catch {}
  }
  const reusePort = active("claude") && !state.showcase;
  set("miniCommand", launchCommand() + " --tray " + (state.showcase ? "--showcase " : "") + "--port " + (reusePort ? panelPort() : 0));
  set("miniInstructions", reusePort
    ? tr("先关闭当前面板，再用相同端口启动桌面浮窗，以便继续接收 Claude Code 状态栏数据。", "Stop this dashboard first, then start the widget on the same port to keep receiving Claude Code reports.")
    : tr("用下方命令启动置顶浮窗，Windows 用户也可以双击 agentop-tray.cmd。", "Start a floating monitor with the command below. On Windows you can also run agentop-tray.cmd."));
  $("miniHelp").showModal();
};
$("closeMini").onclick = () => $("miniHelp").close();

function quotas() {
  const sync = state.quota_sync, f = state.forecast;
  const ag = state.antigravity;
  $("syncQuota").hidden = !sync && !ag;
  $("quotaSource").hidden = !sync;
  $("syncQuota").disabled = ![sync, ag].some(reader => reader && !reader.busy && reader.ready);
  $("clockText").hidden = Boolean(sync);
  if (sync) {
    set(
      "quotaSource",
      (ag ? "Codex · " : "") + (
        sync.busy || !sync.checked
          ? tr("同步中…", "Syncing…")
          : (sync.source === "codex" ? tr("账号同步于 ", "Account sync ") : tr("同步失败 · 使用本地日志 ", "Sync failed · Logs ")) + time(sync.checked)
      )
    );
  }
  const main = state.quotas.find(q => q.minutes === 10080 || ["Weekly", "Codex 7d"].includes(q.label)) || state.quotas[0];
  set("quotaTitle", ag ? tr("Codex 额度", "Codex quota") : state.demo ? tr("模拟额度", "Demo quota") : main ? tr("订阅额度", "Subscription") : tr("会话监控", "Session monitor"));
  set("ringLabel", main ? labelFor(main) : tr("活跃会话", "Active"));
  const n = state.sessions.filter(s => s.status === "active").length;
  const pct = main ? main.remaining : n * 100 / Math.max(1, state.sessions.length);
  $("percent").replaceChildren(String(main ? shortPct(main) : n), node("small", null, main ? "%" : ""));
  $("gauge").classList.toggle("low", Boolean(main && pct <= 15));

  const inactiveTick = dark ? "rgba(255,255,255,0.16)" : "rgba(11,44,39,0.12)";
  const lowTick = dark ? "#fbbf24" : "#d97706";
  marks.forEach((m, i) => {
    const lit = i < Math.round(pct);
    const activeTick = dark
      ? "hsl(" + (173 - 28 * i / 100) + " 80% " + (56 + 20 * i / 100) + "%)"
      : "hsl(" + (171 - 24 * i / 100) + " 74% " + (34 + 10 * i / 100) + "%)";
    m.setAttribute("stroke", lit ? (pct <= 15 && main ? lowTick : activeTick) : inactiveTick);
  });

  const others = state.quotas.filter(q => q !== main);
  $("quotas").replaceChildren(...others.map(q => {
    const row = node("div", "quota");
    const resetLabel = q.reset_at != null ? human(q.reset_at - state.now, true) : tr("重置时间未提供", "Reset unknown");
    row.append(node("span", null, labelFor(q)), meter(labelFor(q), q.remaining, "mint"), node("b", null, shortPct(q) + "%"), node("span", null, resetLabel));
    return row;
  }));

  set(
    "countdown",
    main
      ? (main.reset_at != null ? tr("距重置 ", "Reset in ") + human(main.reset_at - state.now, true) : tr("重置时间未提供", "Reset unknown"))
      : tr("等待上游报告额度", "Waiting for quota details")
  );
  $("countdown").title = main?.reset_at != null ? dateTime(main.reset_at) : "";
  $("forecastStatus").hidden = !f;
  $("explain").hidden = !("forecast" in state);

  if (!f) {
    set("primaryLabel", main?.reset_at != null ? tr("下次重置", "Next reset") : tr("本机累计用量", "Local token total"));
    set("runway", main?.reset_at != null ? dateTime(main.reset_at) : count(state.sessions.reduce((v, s) => v + s.input + s.output, 0)));
    set(
      "until",
      state.demo
        ? tr("离线演示，不调用真实 API", "Offline demo · No API calls")
        : watch()
          ? tr("只读监听 · 不拦截请求", "Read-only · No interception")
          : tr("本地代理 · 按会话拦截", "Local proxy · Session gating")
    );
    set("paceLabel", tr("活跃会话", "Active"));
    set("pace", String(n));
    set("targetLabel", tr("会话预算", "Budget"));
    set("daily", money(state.budget));
    set("todayLabel", tr("重复错误阈值", "Error limit"));
    set("todayBudget", state.error_limit + tr(" 次", ""));
    set("advice", tr("最近 ", "Last ") + state.window + tr(" 秒内的同类错误", "s · matching errors"));
    return;
  }

  $("forecastStatus").className = f.status;
  set("forecastStatus", ({
    short: tr("消耗偏快", "Above budget"),
    ok: tr("按计划使用", "On track"),
    empty: tr("额度耗尽", "Depleted"),
    learning: tr("采样中", "Sampling"),
  })[f.status] || f.status);
  set("primaryLabel", tr("按当前速度预计可用", "Estimated time left"));
  const remaining = f.eta - state.now;
  const display = f.early ? human(remaining) : f.status === "ok" ? tr("可用至重置", "Through reset") : f.status === "empty" ? tr("已用完", "Depleted") : tr("等待样本", "Gathering data");
  $("runway").replaceChildren(...display.split(/(\d+)/).filter(Boolean).map(s => node(/^\d+$/.test(s) ? "b" : "span", null, s)));
  set("until", f.early ? tr("预计 ", "Est. ") + dateTime(f.eta) + tr(" 用尽", " depletion") : tr("重置时间 ", "Reset ") + dateTime(f.reset_at));
  set("paceLabel", tr("折算日均消耗", "Pace / day"));
  set("pace", f.pace == null ? "—" : f.pace.toFixed(2) + "%");
  set("targetLabel", f.reset_at - state.now >= 86400 ? tr("每日预算", "Daily budget") : tr("本轮可用", "Until reset"));
  set("daily", f.daily_cap.toFixed(2) + "%");
  set("todayLabel", tr("今日剩余预算", "Today’s budget"));
  set("todayBudget", f.today_cap.toFixed(2) + "%");
  set(
    "advice",
    f.early
      ? tr("降速约 ", "Slow down ~") + Math.ceil(f.cut) + tr("% 可撑到重置", "% to reach reset")
      : f.status === "ok"
        ? tr("重置时预计剩余 ", "Est. at reset ") + f.at_reset.toFixed(1) + "%"
        : tr("重置于 ", "Reset ") + dateTime(f.reset_at)
  );
}

function explain() {
  const f = state.forecast;
  const texts = [tr("周额度按账号统计。预测依据是额度百分比的变化，费用按模型单价估算。", "Weekly limits are account-wide. The forecast tracks percentage points consumed. Costs are estimates.")];
  const storage = historyHint();
  if (storage) texts.push(storage);
  else if (state.quota_sync && !state.showcase) texts.push(tr(
    "默认仅在内存中采样。启动时加上 --forecast-history work 可在本机保留历史。不同账号请使用不同名称。",
    "Samples stay in memory by default. Launch with --forecast-history work to save them locally. Choose a separate name for each account."
  ));
  if (f) {
    if (f.early) texts.push($("until").textContent + tr("。重置时间为 ", ". Reset at ") + dateTime(f.reset_at));
    texts.push(tr("本轮从 ", "Measured from ") + dateTime(f.start) + tr(" 到 ", " to ") + dateTime(f.checked) + tr("，消耗 ", " · ") + f.change.toFixed(1) + tr(" 个百分点。按此时段的平均速度推算，包含空闲时间。", " percentage points used. The projection includes idle time."));
    texts.push(tr("每日预算按剩余周额度和距重置的时长均摊。今日剩余预算只覆盖现在到本地午夜或重置的时间，取较早者。两项均为建议值，单位为周额度的百分比。", "Daily budget spreads the remaining quota until reset. Today's share covers the time until midnight or reset, whichever comes first."));
    if (f.remaining > 10 && f.reset_at - state.now >= 86400) {
      texts.push(tr(
        "如希望重置时还剩 10%，每天建议使用周额度的 " + f.daily_buffered.toFixed(2) + "%。",
        "For a 10% reserve, limit daily usage to " + f.daily_buffered.toFixed(2) + "%."
      ));
    }
    if (f.sensitivity) texts.push(tr("样本较少。读数相差 1 个百分点就可能改变是否够用的判断。", "A one-point change can reverse this projection."));
    if (f.status === "learning") texts.push(tr("累计观测满 1 小时且净消耗达到 1 个百分点后显示预测。", "Runway needs an hour of history and one point of net usage."));
    if (state.quota_sync?.weekly_only) texts.push(tr("官方账号仅返回了周额度，未单独提供 5 小时额度。", "The account reported a weekly limit only, without a separate 5h window."));
  } else {
    texts.push(tr("暂无有效的账号周额度读数。", "No current account reading available."));
  }
  if (state.antigravity) texts.push(tr("以上预测只适用于 Codex。Antigravity 直接显示 agy usage 返回的组内共享额度，未提供的重置时间留空。", "The forecast applies only to Codex. Antigravity uses the shared limits reported by agy usage."));
  $("methodBody").replaceChildren(...texts.map(t => node("p", null, t)));
  $("method").showModal();
}

$("explain").onclick = explain;
$("dismiss").onclick = () => $("method").close();

let previousDay;
function dailyUsage() {
  const h = state.account_usage;
  document.querySelector(".daily-usage").hidden = Boolean(state.subscriptions && !h);
  const fallback = !h;
  const rows = h
    ? h.days
    : state.sessions.slice().sort((a, b) => (b.input + b.output) - (a.input + a.output)).slice(0, 7).map(s => ({ date: s.id, tokens: s.input + s.output }));
  const signature = JSON.stringify([h, rows, zh]);
  if (signature === previousDay) return;
  previousDay = signature;
  set("historyTitle", h ? (state.configurable || state.antigravity ? tr("Codex 账号用量", "Codex tokens") : tr("账号 Token 用量", "Account tokens")) : tr("会话用量排名", "Top sessions"));
  set("daysLabel", h ? tr("近 7 天", "Last 7 days") : tr("累计 Token", "Tokens"));
  const peak = Math.max(1, ...rows.map(r => r.tokens || 0));
  const sum = rows.reduce((v, r) => v + (r.tokens || 0), 0);
  const avgVal = h && h.mean != null ? h.mean : (rows.length > 1 ? sum / rows.length : null);
  const avgY = avgVal != null && avgVal > 0 && peak > 0 ? Math.max(4, Math.min(96, 100 - 100 * avgVal / peak)) : null;

  $("dailySummary").replaceChildren(
    node("strong", null, !rows.length || (h && h.mean == null) ? "—" : count(h ? h.mean : sum)),
    node("span", null, h ? tr("日均 Token", "Tokens / day") : tr("前 " + rows.length + " 个会话合计", rows.length === 1 ? "Top session" : "Top " + rows.length + " combined"))
  );

  const reportedText = h
    ? (h.reported === 7
      ? tr("近 7 天共 " + count(sum) + " Token", "7-day total " + count(sum) + " tokens")
      : h.reported === 0
        ? tr("暂无账号历史记录，虚线表示未上报", "No days reported yet · Dashed bars are missing")
        : tr("共 " + h.reported + " 天有记录，虚线表示未上报", (h.reported === 1 ? "1 day" : h.reported + " days") + " reported · Dashed bars are missing"))
    : ("account_usage" in state
      ? tr("账号历史暂不可用，显示本地会话", "Account history unavailable · Local sessions")
      : tr("按输入和输出 Token 总量排序", "Ranked by total input and output tokens"));
  set("dailyFoot", reportedText);

  const el = $("dailyBars");
  el.replaceChildren();
  titleFor("dailyBars", $("historyTitle").textContent);
  if (!rows.length) {
    el.append(node("span", "empty", tr("等待会话用量", "Waiting for activity")));
    return;
  }

  rows.forEach(({ date, tokens }, i) => {
    const isPeak = tokens != null && tokens > 0 && tokens === peak;
    const col = node("div", "daily-col" + (tokens == null ? " absent" : "") + (isPeak ? " peak" : ""));
    col.tabIndex = 0;
    col.title = date + " · " + (tokens == null ? tr("未上报", "Not reported") : tokens.toLocaleString("en-US") + tr(" Token", " tokens"));
    col.setAttribute("aria-label", col.title);
    col.onmouseenter = col.onfocus = () => set("dailyFoot", col.title);
    col.onmouseleave = col.onblur = () => set("dailyFoot", reportedText);

    const svg = document.createElementNS(svgNS, "svg");
    const amount = tokens ? Math.max(3, 100 * tokens / peak) : 0;
    const x1 = i === 0 ? "0%" : "-16%";
    const x2 = i === rows.length - 1 ? "100%" : "116%";
    const guide = avgY != null ? '<line class="avgGuide" x1="' + x1 + '" x2="' + x2 + '" y1="' + avgY.toFixed(1) + '%" y2="' + avgY.toFixed(1) + '%"/>' : "";
    svg.innerHTML = '<rect class="track" x="0" y="0" width="100%" height="100%" rx="5"/>' +
      '<rect class="barRect" width="100%" rx="5" height="' + amount + '%" y="' + (100 - amount) + '%"/>' + guide;
    const label = tokens == null ? "—" : tokens.toLocaleString("en-US", { notation: "compact", maximumFractionDigits: 0 });
    const axisLabel = fallback ? (/^(?:log|claude)-/.test(date) ? date.slice(-4) : date) : date.slice(5).replace("-", "/");
    col.append(node("small", null, label), svg, node("small", null, axisLabel));
    el.append(col);
  });
}

function rolling5(series) {
  if (!series || series.length < 5) return series || [];
  return series.slice(4).map((_, i) => series.slice(i, i + 5).reduce((a, b) => a + b, 0));
}

function monotonePath(pts, yMin, yMax) {
  const n = pts.length;
  if (!n) return "";
  if (n === 1) return "M" + pts[0][0].toFixed(1) + "," + pts[0][1].toFixed(1);
  const dx = [], dy = [], m = new Array(n).fill(0);
  for (let i = 0; i < n - 1; i++) {
    dx.push(pts[i + 1][0] - pts[i][0] || 1);
    dy.push((pts[i + 1][1] - pts[i][1]) / dx[i]);
  }
  m[0] = dy[0];
  m[n - 1] = dy[n - 2];
  for (let i = 1; i < n - 1; i++) {
    if (dy[i - 1] * dy[i] <= 0) m[i] = 0;
    else m[i] = (dy[i - 1] + dy[i]) / 2;
  }
  for (let i = 0; i < n - 1; i++) {
    if (dy[i] === 0) {
      m[i] = 0;
      m[i + 1] = 0;
    } else {
      const a = m[i] / dy[i], b = m[i + 1] / dy[i];
      const mag = Math.hypot(a, b);
      if (mag > 3) {
        const s = 3 / mag;
        m[i] = s * a * dy[i];
        m[i + 1] = s * b * dy[i];
      }
    }
  }
  const clampY = v => Math.max(yMin, Math.min(yMax, v));
  let d = "M" + pts[0][0].toFixed(1) + "," + pts[0][1].toFixed(1);
  for (let i = 0; i < n - 1; i++) {
    const step = dx[i] / 3;
    const cx1 = pts[i][0] + step;
    const cy1 = clampY(pts[i][1] + m[i] * step);
    const cx2 = pts[i + 1][0] - step;
    const cy2 = clampY(pts[i + 1][1] - m[i + 1] * step);
    d += " C" + cx1.toFixed(1) + "," + cy1.toFixed(1) + " " + cx2.toFixed(1) + "," + cy2.toFixed(1) + " " + pts[i + 1][0].toFixed(1) + "," + pts[i + 1][1].toFixed(1);
  }
  return d;
}

function plot() {
  const chart = $("chart"), w = chart.clientWidth, h = chart.clientHeight;
  if (!state || !w || !h) return;
  const hour = period === "hour", cost = metric === "cost";
  const rawTokens = hour ? state.minute_tokens : state.second_tokens;
  const rawCost = hour ? state.minute_cost : state.history;
  const tokSrc = hour ? rawTokens : rolling5(rawTokens);
  const costSrc = hour ? rawCost : rolling5(rawCost);
  const src = cost ? costSrc : tokSrc;
  if (!src || !src.length) return;

  const n = Math.max(1, src.length - 1);
  const top = Math.max(cost ? 0.01 : 4, ...src);
  const step = Math.pow(10, Math.floor(Math.log10(top)) - 1);
  const ceil = Math.ceil(top / (4 * step)) * 4 * step;
  const left = cost ? 60 : 44;
  const rightPad = 18;
  const yTop = 12, yZero = h - 24;
  const x = i => left + (w - left - rightPad) * i / n;
  const y = v => yZero - (yZero - yTop) * v / ceil;

  const tickCount = w > 540 ? 6 : 2;
  const indices = Array.from({ length: tickCount + 1 }, (_, k) => Math.round(k * n / tickCount));
  const stamp = i => (hour ? time((Math.floor(state.now / 60) + i - n) * 60).slice(0, 5) : i === n ? tr("现在", "Now") : (i - n) + "s");
  const stepX = Math.max(1e-6, (w - left - rightPad) / n);
  const point = hover == null ? n : Math.min(n, Math.max(0, Math.round((hover - left) / stepX)));

  const pts = src.map((v, i) => [x(i), y(v)]);
  const curve = monotonePath(pts, yTop, yZero);
  const fmt = v => (cost ? "$" + v.toFixed(ceil < 0.1 ? 4 : 2) : count(v));

  let html = '<defs><linearGradient id="tint" x1="0" y1="0" x2="0" y2="1">' +
    '<stop stop-color="currentColor" stop-opacity=".22"/>' +
    '<stop offset="1" stop-color="currentColor" stop-opacity=".01"/>' +
    "</linearGradient></defs>";
  for (let i = 0; i < 5; i++) {
    const v = i * ceil / 4;
    const py = y(v).toFixed(1);
    const cls = i === 0 ? "baseLine" : "gridLine";
    html += '<path class="' + cls + '" d="M' + left + " " + py + " H" + x(n).toFixed(1) + '"/>' +
      '<text x="' + (left - 7) + '" y="' + (y(v) + 3.5).toFixed(1) + '" text-anchor="end">' + fmt(v) + "</text>";
  }
  for (const i of indices) {
    html += '<text x="' + x(i).toFixed(1) + '" y="' + (h - 4) + '" text-anchor="middle">' + stamp(i) + "</text>";
  }
  html += '<path d="' + curve + " L" + x(n).toFixed(1) + "," + yZero.toFixed(1) + " H" + left + 'Z" fill="url(#tint)"/>';
  html += '<path d="' + curve + '" stroke="currentColor" stroke-width="2.1" fill="none" stroke-linecap="round"/>';

  const px = x(point), py = y(src[point]);
  if (hover != null) {
    const tokVal = tokSrc?.[point] ?? 0;
    const costVal = costSrc?.[point] ?? 0;
    const tokStr = w > 420 ? tokVal.toLocaleString("en-US") : count(tokVal);
    const tipText = stamp(point) + " · " + tokStr + tr(" tok · ", " tok · ") + money(costVal);
    const maxTipW = Math.max(120, w - left - 10);
    const tipW = Math.min(maxTipW, Math.max(136, Math.ceil(tipText.length * 6.9 + 24)));
    const tipX = Math.max(left + 4, Math.min(w - tipW - 4, px - tipW / 2));
    html += '<path stroke="var(--muted)" stroke-dasharray="3 3" opacity=".7" d="M' + px.toFixed(1) + " " + yTop + " V" + yZero + '"/>';
    html += '<rect class="tipBox" x="' + tipX.toFixed(1) + '" y="2" width="' + tipW + '" height="25" rx="7"/>';
    html += '<text class="tipText" y="18.5" x="' + (tipX + tipW / 2).toFixed(1) + '" text-anchor="middle">' + tipText + "</text>";
    html += '<circle cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) + '" fill="currentColor" opacity=".18" r="8"/>';
    html += '<circle class="beaconDot" cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) + '" fill="currentColor" r="4"/>';
  } else {
    html += '<circle class="beaconRing" cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) + '" fill="currentColor" r="7.5"/>';
    html += '<circle class="beaconDot" cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) + '" fill="currentColor" r="3.8"/>';
  }

  chart.innerHTML = html;
  chart.classList.toggle("cost", cost);
  const caption = (cost ? tr("预估费用", "Est. spend") : "Token") + (hour ? tr(" · 按分钟统计", " · Per minute") : tr(" · 滚动 5 秒", " · Rolling 5s"));
  set("chartLabel", caption);
  chart.setAttribute("aria-label", caption);
}

$("chart").onpointermove = e => {
  hover = e.clientX - $("chart").getBoundingClientRect().left;
  plot();
};
$("chart").onpointerleave = () => { hover = null; plot(); };
new ResizeObserver(plot).observe($("chart"));

for (const id of ["hour", "minute", "tokenTab", "costTab"]) {
  $(id).onclick = () => {
    if (id.endsWith("Tab")) metric = id === "tokenTab" ? "tokens" : "cost";
    else period = id;
    update();
  };
}

function renderBannerAndBadges() {
  const tripped = trippedSessions();
  const n = tripped.length;
  const badge = $("sessionsBadge");
  badge.hidden = n === 0;
  badge.textContent = n > 99 ? "99+" : String(n);
  updateDocumentTitle(currentPageText(document.body.dataset.view || "home"));

  const notice = $("notice");
  if (actionNotice) {
    notice.replaceChildren(icon("warn"), node("span", "noticeText", actionNotice));
    notice.hidden = false;
    return;
  }
  if (n > 0) {
    const observed = tripped.filter(isReadOnly);
    const gated = tripped.filter(s => !isReadOnly(s));
    const names = items => items.slice(0, 2).map(s => s.id).join(", ") + (items.length > 2 ? " +" + (items.length - 2) : "");
    const summary = [];
    if (observed.length) summary.push(tr("只读告警，未拦截", "Read-only alert, no blocking") + " · " + names(observed));
    if (gated.length) summary.push(tr("已熔断", "Circuit tripped") + " · " + names(gated));
    const review = node("button", "noticeAction", tr("查看并处理", "Review"));
    review.onclick = () => {
      const target = observed[0] || gated[0];
      if (!target) return;
      if (document.body.classList.contains("compact") && document.body.dataset.view === "home") {
        location.hash = "sessions";
      }
      select(target.id);
      ask(target.id, true);
    };
    notice.replaceChildren(icon("warn"), node("span", "noticeText", summary.join("\n")), review);
    notice.hidden = false;
    return;
  }
  notice.hidden = true;
}

function update() {
  const sum = k => state.sessions.reduce((v, s) => v + (s[k] || 0), 0);
  const sample = state.sessions.some(s => s.sample_rate);
  const total = sum("input") + sum("output");
  period ??= state.since ? "hour" : "minute";
  for (const id of ["hour", "minute", "tokenTab", "costTab"]) {
    $(id).setAttribute("aria-pressed", String(id === period || id === (metric === "tokens" ? "tokenTab" : "costTab")));
  }
  set("totalLabel", state.since && new Date(state.since * 1000).toDateString() === new Date(state.now * 1000).toDateString() ? tr("今日 Token", "Tokens today") : tr("累计 Token", "Total tokens"));
  set("total", count(total));
  $("total").title = total.toLocaleString("en-US");
  set("rate", money(sum("rpm")));
  set("cache", ratio(sum("cached"), sum("input")));
  const totalCacheSaved = typeof state.cache_saved === "number"
    ? state.cache_saved
    : state.sessions.reduce((v, s) => v + (s.cache_saved ?? s.cached_saved ?? s.cache_savings ?? 0), 0);
  $("cache").title = totalCacheSaved > 0 ? tr("缓存累计节省 ", "Cache saved ") + money(totalCacheSaved) : "";
  set("tokens", count(sum("tpm")));
  set("clockText", time(state.now));
  set(
    "mode",
    state.showcase
      ? tr("离线演示", "Offline demo")
      : state.subscriptions
        ? tr("仅额度", "Quotas only")
        : state.demo
          ? tr("模拟演示", "Demo")
          : watch()
            ? tr("只读监听", "Read only")
            : mixed() ? tr("日志 + 代理", "Logs + proxy") : tr("代理拦截", "Proxy")
  );
  $("mode").hidden = false;
  $("replay").hidden = !state.demo;
  const missing = sum("unmetered");
  set(
    "pricing",
    missing
      ? tr(missing + " 次请求缺少用量", missing === 1 ? "1 unmetered request" : missing + " unmetered requests")
      : sample
        ? tr("费用按示例费率估算", "Estimates use sample rates")
        : tr("费用单位为美元", "Costs in USD")
  );
  set(
    "source",
    state.subscriptions
      ? tr("仅订阅额度 · 未读取会话日志", "Quotas only · No session logs")
      : state.demo || state.showcase
        ? tr("离线演示，未调用 API", "Simulated activity · No API calls")
        : watch()
          ? tr("只读日志，无法拦截请求", "Read-only logs · Cannot block requests") + (state.since ? tr(" · 从 ", " · Since ") + dateTime(state.since) + tr(" 起统计", "") : "")
          : (mixed() ? tr("日志仅告警 · 代理可拦截 · ", "Logs only alert · Proxy blocks · ") : tr("本地代理 · ", "Local proxy · ")) + state.proxy_url
  );
  set(
    "policy",
    (watch() ? tr("告警阈值", "Alert policy") : mixed() ? tr("告警与熔断阈值", "Alert and breaker policy") : tr("熔断阈值", "Breaker")) +
      tr(" · 单会话 ", " · Session ") + money(state.budget) +
      tr(" 或 " + state.window + " 秒内同类错误 " + state.error_limit + " 次", " or " + state.error_limit + " matching errors in " + state.window + "s")
  );
  quotas();
  providers();
  dailyUsage();
  plot();
  table();
  feed();
  renderBannerAndBadges();
  alerts();
}

$("query").oninput = $("sort").onchange = () => { if (state) table(); };

function details() {
  const s = state.sessions.find(item => item.id === selected);
  $("details").hidden = !s;
  if (!s) return;
  set("sessionName", s.id);
  set("reason", reason(s) || s.model);
  const ro = isReadOnly(s);
  const stats = [
    [tr("输入", "Input"), s.input],
    [tr("输出", "Output"), s.output],
    [tr("缓存命中", "Cache hit"), ratio(s.cached, s.input)],
    [tr("预估总费用", "Total cost"), money(s.cost)],
    [tr("同类错误", "Same error"), s.errors + " / " + state.error_limit],
    [tr("已拦截", "Blocked"), ro ? "—" : s.blocked],
  ];

  const cacheSaved = s.cache_saved ?? s.cached_saved ?? s.cache_savings;
  if (typeof cacheSaved === "number" && Number.isFinite(cacheSaved)) {
    stats.push([tr("缓存节省", "Cache saved"), money(cacheSaved)]);
  }
  const estSaved = s.blocked_saved ?? s.est_saved ?? s.saved_cost ?? s.estimated_saved;
  if (typeof estSaved === "number" && Number.isFinite(estSaved) && (!ro || estSaved > 0)) {
    stats.push([tr("拦截节省", "Est. saved"), money(estSaved)]);
  }
  const ctxPct = s.ctx_pct ?? s.context_pct ?? s.context_percent ??
    (s.context_window > 0 && typeof s.context_tokens === "number" ? 100 * s.context_tokens / s.context_window : null);
  if (typeof ctxPct === "number" && Number.isFinite(ctxPct)) {
    const clampedCtx = Math.max(0, Math.min(100, ctxPct));
    const ctxText = (clampedCtx > 0 && clampedCtx < 0.1 ? "<0.1" : String(+clampedCtx.toFixed(1))) + "%";
    stats.push([tr("上下文占比", "Ctx%"), ctxText]);
  }

  $("stats").replaceChildren(...stats.map(([label, value]) => {
    const el = node("div");
    el.append(node("dt", null, label), node("dd", null, typeof value === "number" ? value.toLocaleString("en-US") : String(value)));
    return el;
  }));
}

function select(sid) {
  selected = sid;
  for (const row of $("rows").rows) {
    const isSelected = row.dataset.sid === sid;
    row.classList.toggle("selected", isSelected);
    row.querySelector(".id").setAttribute("aria-pressed", String(isSelected));
  }
  details();
}

function createRow(s) {
  const row = document.createElement("tr");
  row.dataset.sid = s.id;
  const [name, status, tpm, rpm, budget, action] = Array.from({ length: 6 }, () => row.insertCell());
  const button = node("button", "id");
  const glyph = document.createElementNS(svgNS, "svg");
  const hash = hashId(s.id);
  const colorIndex = ((hash % 4) + 4) % 4;
  glyph.setAttribute("viewBox", "0 0 15 15");
  glyph.setAttribute("class", "ident c" + colorIndex);
  glyph.setAttribute("aria-hidden", "true");
  // Compact mirrored pixel avatars derived deterministically from the session ID.
  for (let k = 0; k < 25; k++) {
    const col = k % 5;
    if (hash & (1 << (Math.floor(k / 5) * 3 + Math.min(col, 4 - col)))) {
      const square = document.createElementNS(svgNS, "rect");
      for (const [key, v] of Object.entries({ x: col * 3, y: Math.floor(k / 5) * 3, width: 2.6, height: 2.6 })) {
        square.setAttribute(key, v);
      }
      glyph.append(square);
    }
  }
  const label = node("span", null, s.id);
  label.append(node("small"));
  button.append(glyph, label);
  name.append(button);
  status.append(node("span"));
  budget.append(node("div", "used"));
  action.append(node("button", "action"), node("time"));
  row.onclick = e => {
    select(s.id);
    if (!e.target.closest(".action")) return;
    if (action.firstChild.classList.contains("resume")) ask(s.id);
    else send("/api/action", { sid: s.id, action: "pause" });
  };
  return row;
}

function table() {
  const search = $("query").value.toLowerCase().trim();
  const sessions = state.sessions.filter(s => (s.id + " " + s.model).toLowerCase().includes(search));
  const order = $("sort").value;
  const by = s => (order === "recent" ? s.last : order === "cost" ? s.cost : s.input + s.output);
  sessions.sort((a, b) => by(b) - by(a));

  const showShare = watch() && Boolean(state.since);
  set("actionTitle", watch() ? tr("最近活动", "Last active") : tr("操作", "Actions"));
  const volume = state.sessions.reduce((v, s) => v + s.input + s.output, 0);
  set("budgetLabel", showShare ? tr("Token 及占比", "Tokens / share") : tr("预算使用", "Budget used"));
  set("count", String(sessions.length));

  const activeCount = sessions.filter(s => s.status === "active").length;
  const trips = sessions.filter(s => s.status === "tripped").length;
  set("running", activeCount + tr(" 个活跃", " active") + (trips ? " · " + tr(trips + " 个异常", trips === 1 ? "1 issue" : trips + " issues") : ""));

  $("empty").hidden = sessions.length > 0;
  if (!sessions.length) {
    set(
      "empty",
      search
        ? tr("没有匹配的会话", "No matching sessions")
        : watch()
          ? tr("正在等待本地日志更新", "Listening for local logs")
          : tr("请通过代理发送请求以开始监控", "Send a request through the proxy to begin")
    );
    if (!search && state.proxy_url) $("empty").append(node("code", null, state.proxy_url));
  }

  // Diff rows by Map(sid -> tr) so keyboard focus and scroll position survive live reorders.
  const body = $("rows");
  const existing = new Map();
  for (const trEl of body.rows) existing.set(trEl.dataset.sid, trEl);
  const wanted = new Set(sessions.map(s => s.id));
  for (const [sid, trEl] of existing) {
    if (!wanted.has(sid)) {
      trEl.remove();
      existing.delete(sid);
    }
  }

  sessions.forEach((s, i) => {
    let row = existing.get(s.id);
    if (!row) {
      row = createRow(s);
      existing.set(s.id, row);
    }
    if (body.rows[i] !== row) {
      const activeEl = document.activeElement;
      const keepFocus = activeEl && row.contains(activeEl);
      body.insertBefore(row, body.rows[i] || null);
      if (keepFocus) activeEl.focus({ preventScroll: true });
    }

    const [name, status, tpm, rpm, budget, action] = row.cells;
    name.querySelector("small").textContent = s.model;
    name.title = s.id + " · " + s.model;
    status.firstChild.className = "status " + s.status;
    status.firstChild.textContent = statusText(s);
    tpm.textContent = count(s.tpm);
    tpm.title = s.tpm.toLocaleString("en-US");
    rpm.textContent = money(s.rpm);

    if (showShare) {
      const actual = s.input + s.output;
      const share = actual * 100 / Math.max(1, volume);
      budget.firstChild.className = "used mint";
      budget.firstChild.replaceChildren(
        actual.toLocaleString("en-US"),
        node("small", null, " · " + share.toFixed(1) + "%"),
        meter(tr("用量占比", "Token share"), share, "mint")
      );
    } else {
      const percent = 100 * s.spent / Math.max(1e-9, state.budget);
      const color = percent >= 100 ? "red" : percent >= 75 ? "amber" : "mint";
      budget.firstChild.className = "used " + color;
      budget.firstChild.replaceChildren(
        money(s.spent),
        node("small", null, " / " + money(state.budget)),
        meter(tr("预算使用", "Budget used"), percent, color)
      );
    }

    const ro = isReadOnly(s);
    const resume = ["paused", "tripped"].includes(s.status);
    const verb = resume ? (ro ? tr("确认告警", "Acknowledge") : tr("恢复", "Resume")) : tr("暂停", "Pause");
    const btn = action.firstChild;
    btn.className = "action " + (resume ? "resume" : "pause");
    btn.hidden = ro && !resume;
    if (!action.lastElementChild.matches("time")) action.append(node("time"));
    action.lastElementChild.textContent = btn.hidden ? time(s.last) : "";
    btn.title = verb + " " + s.id;
    btn.setAttribute("aria-label", btn.title);
    btn.replaceChildren(icon(ro ? "shield" : resume ? "resume" : "pause"));
  });

  select(sessions.some(s => s.id === selected) ? selected : sessions[0]?.id);
}

function feed() {
  if (!state) return;
  const icons = { usage: "pulse", info: "info", error: "warn", trip: "warn", block: "block" };
  const items = state.events.filter(e => !issuesOnly || ["error", "trip", "block"].includes(e.kind));
  $("feed").replaceChildren(...items.map(e => {
    const li = node("li", e.kind);
    const prefix = e.kind === "trip"
      ? (isReadOnly(e) ? tr("只读告警，未拦截", "Read-only alert, no blocking") : tr("已熔断", "Circuit tripped")) + " · "
      : "";
    li.append(icon(icons[e.kind] || "info"), node("span", null, e.sid), node("time", null, time(e.time)), node("p", null, prefix + (zh && e.zh ? e.zh : e.message)));
    return li;
  }));
  if (!items.length) {
    $("feed").append(node("li", "empty", issuesOnly ? tr("最近没有发现异常", "No recent issues") : tr("等待新活动", "Waiting for activity")));
  }
}

function ask(sid, trip = false) {
  const s = state.sessions.find(item => item.id === sid);
  if (!s) return;
  const ro = isReadOnly(s);
  if ($("method").open) $("method").close();
  if ($("setupDialog").open) $("setupDialog").close();
  dialogSession = sid;
  $("symbol").classList.toggle("danger", trip);
  $("symbol").replaceChildren(icon(trip ? "warn" : "resume"));
  if (zh) {
    set("dialogTitle", trip ? (ro ? "达到告警阈值" : "已触发熔断") : (ro ? "确认告警？" : "恢复会话？"));
    const verb = ro ? "确认" : "恢复";
    const bodyNote = ro ? "只读监听无法拦截请求。" : trip ? "已阻止这个会话继续发送请求。" : "";
    set("description", sid + " · " + reason(s) + "\n\n" + bodyNote + verb + "后将重置错误计数，并重新分配 " + money(state.budget) + " 的预算。");
    set("cancel", trip ? (ro ? "关闭" : "保持拦截") : "取消");
    set("confirm", verb);
  } else {
    set("dialogTitle", trip ? (ro ? "Threshold reached" : "Circuit Breaker Triggered") : (ro ? "Acknowledge alert?" : "Resume session?"));
    const text = [sid + " · " + reason(s)];
    if (ro) text.push("Observe only. Log monitoring cannot block requests.");
    else if (trip) text.push("New requests for this session are blocked.");
    text.push((ro ? "Acknowledging" : "Resuming") + " starts a fresh " + money(state.budget) + " budget and clears the error window.");
    set("description", text.join("\n\n"));
    set("cancel", trip ? (ro ? "Dismiss" : "Keep blocked") : "Cancel");
    set("confirm", ro ? "Acknowledge" : "Resume");
  }
  modal.showModal();
}

function alerts() {
  const tripped = new Set(trippedSessions().map(s => s.id));
  for (const id of tripped) if (!seen.has(id)) pending.push(id);
  seen = tripped;
  if (modal.open && !state.sessions.some(s => s.id === dialogSession && ["paused", "tripped"].includes(s.status))) {
    modal.close();
  }
  while (!modal.open && pending.length) {
    const sid = pending.shift();
    if (tripped.has(sid)) {
      select(sid);
      ask(sid, true);
    }
  }
}

async function request(path, data, signal) {
  const ac = new AbortController();
  const timeoutId = setTimeout(() => ac.abort(new DOMException("Timeout", "TimeoutError")), 5000);
  const onExternalAbort = () => ac.abort(signal.reason);
  if (signal) {
    if (signal.aborted) {
      clearTimeout(timeoutId);
      throw new DOMException("Aborted", "AbortError");
    }
    signal.addEventListener("abort", onExternalAbort, { once: true });
  }
  try {
    const response = await fetch(path, {
      method: data ? "POST" : "GET",
      headers: data ? { "X-Agentop": "1", "Content-Type": "application/json" } : {},
      body: data ? JSON.stringify(data) : null,
      cache: "no-store",
      signal: ac.signal,
    });
    if (!response.ok) throw new Error("Request failed");
    return await response.json();
  } finally {
    clearTimeout(timeoutId);
    if (signal) signal.removeEventListener("abort", onExternalAbort);
  }
}

function schedulePoll() {
  clearTimeout(pollTimer);
  const interval = document.hidden ? 5000 : 1000;
  pollTimer = setTimeout(() => refresh(false), interval);
}

async function refresh(force = false) {
  if (busy && !force) {
    schedulePoll();
    return;
  }
  if (pollController) {
    if (!force) return;
    pollController.abort();
    pollController = null;
  }
  const controller = new AbortController();
  pollController = controller;
  const version = activeView;
  try {
    const result = await request(preview ? "/api/preview" : "/api/state", null, controller.signal);
    if (version !== activeView || controller.signal.aborted) return;
    if (busy) return;
    state = result;
    if (!langExplicit && (result.lang === "zh" || result.lang === "en") && (result.lang === "zh") !== zh) {
      zh = result.lang === "zh";
      preferences(true);
    }
    connState = "live";
    renderConnection();
    update();
  } catch (e) {
    if (controller.signal.aborted && pollController !== controller) return;
    document.body.classList.remove("boot");
    console.error(e);
    connState = "offline";
    renderConnection();
    if (miniWindow && !miniWindow.closed) {
      miniWindow.document.body.replaceChildren(node("p", null, tr("服务已断开", "Disconnected")));
    }
  } finally {
    if (pollController === controller) {
      pollController = null;
      schedulePoll();
    }
  }
}

async function send(path, data) {
  if (busy) return;
  busy = true;
  if (pollController) {
    pollController.abort();
    pollController = null;
  }
  clearTimeout(pollTimer);
  actionNotice = "";
  renderBannerAndBadges();
  try {
    const result = await request(path, data);
    if (!result.ok) throw new Error("Action rejected");
    if (path === "/api/replay") {
      seen.clear();
      pending = [];
      selected = null;
    }
  } catch {
    actionNotice = tr("操作未确认，请核对会话状态后再试。", "Could not confirm the action. Check status and retry.");
    renderBannerAndBadges();
  } finally {
    busy = false;
    await refresh(true);
  }
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh(true);
  else schedulePoll();
});

$("cancel").onclick = () => modal.close();
$("confirm").onclick = () => {
  modal.close();
  send("/api/action", { sid: dialogSession, action: "resume" });
};
modal.onclose = () => { if (!busy) alerts(); };
$("replay").onclick = () => send("/api/replay", {});
$("syncQuota").onclick = () => send("/api/quota/refresh", {});

for (const id of ["all", "issues"]) {
  $(id).onclick = () => {
    issuesOnly = id === "issues";
    $("all").setAttribute("aria-pressed", String(!issuesOnly));
    $("issues").setAttribute("aria-pressed", String(issuesOnly));
    $("feed").scrollTop = 0;
    feed();
  };
}

preferences();
refresh(true);
