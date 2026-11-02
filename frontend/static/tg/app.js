const TOKEN_KEY = "wt_tg_token";
const KIND_LABEL = {
  request: "Заявка",
  pr: "PR",
  ncr: "NCR",
  mr: "ПЗ",
  rw: "Rework",
  dr: "DR",
  dwg: "Чертёж",
  devcon: "DEV-CON",
  ecp: "ECP",
  ack: "Ознакомление",
  redline: "Redline",
  wh: "Склад",
  meeting: "Собрание",
};
const HASH = {
  request: "request",
  pr: "pr",
  ncr: "ncr",
  mr: "mr",
  rw: "rw",
  dr: "dr",
  dwg: "dwg",
  devcon: "devcon",
  ecp: "ecp",
  ack: "ack",
  redline: "redline",
  wh: "wh",
  meeting: "meeting",
};

const state = {
  token: sessionStorage.getItem(TOKEN_KEY) || "",
  user: null,
  items: [],
  filter: "mine",
  error: "",
  busy: false,
};

const tg = window.Telegram && window.Telegram.WebApp;
if (tg) {
  tg.ready();
  tg.expand();
}

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function telegramLine() {
  const user = tg && tg.initDataUnsafe && tg.initDataUnsafe.user;
  if (!user) return "";
  const name = [user.first_name, user.last_name].filter(Boolean).join(" ");
  return `${name || "Telegram"} · id ${user.id}`;
}

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (opts.body && !(opts.body instanceof FormData)) headers["Content-Type"] = "application/json";
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const res = await fetch(path, { ...opts, headers });
  let data = null;
  const text = await res.text();
  if (text) {
    try { data = JSON.parse(text); } catch { data = { detail: text }; }
  }
  if (res.status === 401) {
    state.token = "";
    sessionStorage.removeItem(TOKEN_KEY);
    state.user = null;
  }
  if (!res.ok) {
    const detail = data && data.detail;
    const message = typeof detail === "string" ? detail : "Не удалось выполнить запрос";
    throw new Error(message);
  }
  return data;
}

function itemTitle(item) {
  return item.number || item.display_number || item.title || item.subject || item.topic || "Без номера";
}

function itemSubtitle(item) {
  return item.title || item.subject || item.product || item.project_name || item.summary || "";
}

function fullUrl(item) {
  const hash = HASH[item.kind];
  if (!hash || !item.id) return `${location.origin}/`;
  return `${location.origin}/#${hash}/${item.id}`;
}

function openFull(item) {
  const url = fullUrl(item);
  if (tg && typeof tg.openLink === "function") tg.openLink(url);
  else window.open(url, "_blank", "noopener");
}

function visibleItems() {
  const kind = state.filter;
  return state.items.filter((item) => {
    if (kind === "mine") return Boolean(item.my_pending);
    if (kind === "all") return true;
    return item.kind === kind;
  });
}

function render() {
  const root = document.getElementById("app");
  if (!state.user) {
    const tgName = telegramLine();
    root.innerHTML = `
      <div class="screen">
        <h1>WireFlow</h1>
        <p class="muted">Вход тем же логином, что и в системе. Привязка к конкретным Telegram ID будет отдельно.</p>
        ${tgName ? `<p class="muted">${esc(tgName)}</p>` : ""}
        <form id="login" class="card">
          <label for="login-name">Логин</label>
          <input id="login-name" name="login" autocomplete="username" required />
          <label for="login-pass">Пароль</label>
          <input id="login-pass" name="password" type="password" autocomplete="current-password" required />
          <div class="err">${esc(state.error)}</div>
          <button class="btn" type="submit" ${state.busy ? "disabled" : ""}>Войти</button>
        </form>
      </div>`;
    root.querySelector("#login").addEventListener("submit", onLogin);
    return;
  }
  const items = visibleItems();
  const mineCount = state.items.filter((item) => item.my_pending).length;
  const kinds = [...new Set(state.items.map((item) => item.kind).filter(Boolean))];
  const chips = [
    ["mine", `Ждёт вас (${mineCount})`],
    ["all", "Все"],
    ...kinds.map((kind) => [kind, KIND_LABEL[kind] || kind]),
  ];
  root.innerHTML = `
    <div class="screen">
      <div class="top">
        <div>
          <h1>WireFlow</h1>
          <div class="muted">${esc(state.user.display_name || state.user.login)}</div>
          ${telegramLine() ? `<div class="muted">${esc(telegramLine())}</div>` : ""}
        </div>
        <button class="btn ghost" id="logout" type="button">Выйти</button>
      </div>
      <div class="filters">
        ${chips.map(([id, label]) => `<button class="chip ${state.filter === id ? "on" : ""}" data-filter="${esc(id)}" type="button">${esc(label)}</button>`).join("")}
      </div>
      <div class="err">${esc(state.error)}</div>
      ${items.length ? items.map(cardHtml).join("") : `<p class="muted">Здесь пока пусто.</p>`}
    </div>`;
  root.querySelector("#logout").addEventListener("click", onLogout);
  root.querySelectorAll("[data-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.filter = btn.dataset.filter;
      render();
    });
  });
  root.querySelectorAll("[data-open]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = state.items.find((row) => `${row.kind}:${row.id}` === btn.dataset.open);
      if (item) openFull(item);
    });
  });
}

function cardHtml(item) {
  const key = `${item.kind}:${item.id}`;
  const status = item.status_label || item.status || "";
  const subtitle = itemSubtitle(item);
  return `
    <button class="card item" type="button" data-open="${esc(key)}">
      <div class="muted">${esc(KIND_LABEL[item.kind] || item.kind || "")}</div>
      <div class="num">${esc(itemTitle(item))}</div>
      ${subtitle && subtitle !== itemTitle(item) ? `<div>${esc(subtitle)}</div>` : ""}
      ${status ? `<div style="margin-top:8px"><span class="pill">${esc(status)}</span></div>` : ""}
    </button>`;
}

async function onLogin(event) {
  event.preventDefault();
  const form = event.currentTarget;
  state.busy = true;
  state.error = "";
  render();
  try {
    const data = await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({
        login: form.login.value.trim(),
        password: form.password.value,
      }),
    });
    state.token = data.token || "";
    sessionStorage.setItem(TOKEN_KEY, state.token);
    state.user = data.user;
    await loadInbox();
  } catch (err) {
    state.error = err.message || "Неверный логин или пароль";
  } finally {
    state.busy = false;
    render();
  }
}

async function onLogout() {
  try { await api("/api/auth/logout", { method: "POST" }); } catch { /* сессия уже закрыта */ }
  state.token = "";
  state.user = null;
  state.items = [];
  sessionStorage.removeItem(TOKEN_KEY);
  render();
}

async function loadInbox() {
  const data = await api("/api/inbox/all");
  state.items = Array.isArray(data) ? data : (data.items || data.requests || []);
}

async function boot() {
  render();
  if (!state.token) return;
  try {
    state.user = await api("/api/auth/me");
    await loadInbox();
  } catch (err) {
    state.user = null;
    state.error = err.message || "";
  }
  render();
}

boot();
