/* WireTech CRM */
function readCookie(name) {
  const prefix = `${encodeURIComponent(name)}=`;
  const item = document.cookie.split("; ").find((part) => part.startsWith(prefix));
  return item ? decodeURIComponent(item.slice(prefix.length)) : "";
}

// Kept only long enough to migrate sessions created by older frontend builds.
let authToken = localStorage.getItem("wiretech_crm_token") || "";
let csrfToken = readCookie("wiretech_csrf");
let currentUser = null;
let state = { departments: [], requestTypes: [], users: [], notifications: [] };
let chatSocket = null;
let activeRequests = 0;
const pendingMutations = new Set();
let notificationTimer = null;
let notificationBackoff = 15000;
let notificationAlertsPrimed = false;
const seenNotificationIds = new Set();
let notificationAudioCtx = null;
let chatReconnectTimer = null;
let chatReconnectAttempt = 0;
const secureObjectUrls = new Set();

const STATUS_LABELS = {
  draft: "Черновик", submitted: "Отправлено", accepted: "Принято", assigned: "Назначено",
  in_progress: "В работе", review: "На проверке", revision: "Доработка", completed: "Выполнено",
  closed: "Закрыто", rejected: "Отклонено"
};
const PRIORITY_LABELS = { low: "Низкий", normal: "Обычный", high: "Высокий", urgent: "Срочный", critical: "Критический" };
const PROJECT_STATUS_LABELS = {
  draft: "Черновик", planning: "Планирование", active: "Активен", on_hold: "Пауза",
  completed: "Завершён", cancelled: "Отменён", archived: "Архив",
};
const PROJECT_TYPE_LABELS = {
  department: "Внутриотдельный", cross_department: "Межотдельный", company: "Компанийный", product: "Изделие",
};
const PROJECT_TASK_STATUS_LABELS = {
  backlog: "Бэклог", todo: "К выполнению", in_progress: "В работе", review: "Проверка", done: "Готово", cancelled: "Отменено",
};
const PROJECT_PHASE_STATUS_LABELS = {
  planned: "Запланирован", active: "В работе", done: "Завершён", blocked: "Заблокирован",
};
const PROJECT_VIEWS = { all: "Все", my: "Мои", department: "Отдела", active: "Активные", overdue: "Просрочка", archived: "Архив" };
const ROLE_LABELS = { admin: "Администратор", management: "Руководство", head: "Руководитель отдела", employee: "Сотрудник" };

function authHeaders(extra = {}) {
  const h = { ...extra };
  if (authToken) h["Authorization"] = `Bearer ${authToken}`;
  if (csrfToken) h["X-CSRF-Token"] = csrfToken;
  return h;
}

async function api(path, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const mutationKey = opts.dedupeKey || (method !== "GET" ? `${method}:${path}` : "");
  if (mutationKey && pendingMutations.has(mutationKey)) throw new Error("Операция уже выполняется");
  if (mutationKey) pendingMutations.add(mutationKey);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), opts.timeout || 20000);
  setGlobalLoading(true);
  let res;
  try {
    res = await fetch(path, {
      ...opts,
      credentials: "same-origin",
      signal: opts.signal || controller.signal,
      headers: authHeaders(opts.body instanceof FormData ? (opts.headers || {}) : { "Content-Type": "application/json", ...(opts.headers || {}) }),
    });
  } catch (err) {
    if (err.name === "AbortError") throw new Error("Сервер не ответил вовремя");
    if (!navigator.onLine) throw new Error("Нет подключения к сети");
    throw new Error("Сервер недоступен");
  } finally {
    clearTimeout(timeout);
    if (mutationKey) pendingMutations.delete(mutationKey);
    setGlobalLoading(false);
  }
  if (res.status === 401) {
    authToken = "";
    localStorage.removeItem("wiretech_crm_token");
    showLogin();
    throw new Error("Unauthorized");
  }
  if (res.status === 403) {
    toast("У вас нет прав для этой операции", "error");
  }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) throw new Error((data && data.detail) || text || res.statusText);
  return data;
}

function setGlobalLoading(on) {
  activeRequests = Math.max(0, activeRequests + (on ? 1 : -1));
  document.getElementById("globalLoading")?.classList.toggle("hidden", activeRequests === 0);
}

function toast(message, type = "info", timeout = 4200) {
  const region = document.getElementById("toastRegion");
  if (!region) return;
  const el = document.createElement("div");
  el.className = `toast toast-${type}`;
  el.textContent = message;
  region.appendChild(el);
  setTimeout(() => el.remove(), timeout);
}

function confirmModal(message, title = "Подтверждение", danger = false) {
  return new Promise(resolve => {
    openModal(title, `<p>${esc(message)}</p>`,
      `<button type="button" class="btn btn-secondary" id="confirmNo">Отмена</button>
       <button type="button" class="btn ${danger ? "btn-danger" : "btn-primary"}" id="confirmYes">Продолжить</button>`);
    document.getElementById("confirmNo").onclick = () => { closeModal(); resolve(false); };
    document.getElementById("confirmYes").onclick = () => { closeModal(); resolve(true); };
  });
}

async function downloadBlob(path, filename) {
  const res = await fetch(path, { credentials: "same-origin", headers: authHeaders() });
  if (!res.ok) {
    let detail = "";
    try { detail = (await res.json())?.detail || ""; } catch {}
    if (Array.isArray(detail)) detail = detail.map(x => x.msg || x).join("; ");
    throw new Error(detail || (res.status === 403 ? "Нет прав на скачивание" : "Не удалось скачать файл"));
  }
  const url = URL.createObjectURL(await res.blob());
  secureObjectUrls.add(url);
  const link = document.createElement("a");
  link.href = url; link.download = filename || "download"; document.body.appendChild(link); link.click(); link.remove();
  setTimeout(() => { URL.revokeObjectURL(url); secureObjectUrls.delete(url); }, 30000);
}
function uploadWithProgress(path, formData, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", path);
    xhr.withCredentials = true;
    for (const [key, value] of Object.entries(authHeaders())) xhr.setRequestHeader(key, value);
    xhr.timeout = 30000;
    xhr.upload.onprogress = e => { if (e.lengthComputable) onProgress?.(Math.round(e.loaded * 100 / e.total)); };
    xhr.onload = () => {
      let data = null; try { data = xhr.responseText ? JSON.parse(xhr.responseText) : null; } catch { data = xhr.responseText; }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new Error(data?.detail || xhr.statusText || "Не удалось загрузить файл"));
    };
    xhr.onerror = () => reject(new Error(navigator.onLine ? "Сервер недоступен" : "Нет подключения к сети"));
    xhr.ontimeout = () => reject(new Error("Сервер не ответил вовремя"));
    xhr.send(formData);
  });
}

function showLogin() {
  document.getElementById("loginOverlay").classList.remove("hidden");
  document.getElementById("appShell").classList.add("hidden");
}
function hideLogin() {
  document.getElementById("loginOverlay").classList.add("hidden");
  document.getElementById("appShell").classList.remove("hidden");
}

function navigate(hash) { location.hash = hash; renderRoute(); }
function esc(s) { const d = document.createElement("div"); d.textContent = s || ""; return d.innerHTML; }

function userAvatarHtml(user, size = "md", clickable = false, userId = null) {
  const id = userId || user?.id || user?.author_id;
  const name = user?.display_name || user?.author_name || "?";
  const url = user?.avatar_url || user?.author_avatar_url;
  const cls = `user-avatar user-avatar-${size}${clickable ? " user-avatar-click" : ""}`;
  const click = clickable && id ? ` onclick="event.stopPropagation();showUserProfile('${id}', event)"` : "";
  if (url) {
    return `<div class="${cls}"${click}><img data-secure-src="${esc(url)}" alt="${esc(name)}" /></div>`;
  }
  return `<div class="${cls}"${click}><span>${esc(String(name).charAt(0).toUpperCase())}</span></div>`;
}

function profileCardHtml(p) {
  const roleLine = p.job_title || ROLE_LABELS[p.role] || p.role;
  return `<div class="profile-card profile-card-compact">
    <div class="profile-card-head">
      ${userAvatarHtml(p, "lg")}
      <div>
        <div class="profile-card-name">${esc(p.display_name)}</div>
        <div class="profile-card-title">${esc(roleLine)}</div>
        ${p.department_name ? `<div class="profile-card-dept">${esc(p.department_name)}</div>` : ""}
      </div>
    </div>
    ${p.bio ? `<div class="profile-card-bio">${esc(p.bio)}</div>` : ""}
    ${p.id === currentUser?.id ? `<button type="button" class="btn btn-secondary btn-sm profile-card-edit" onclick="hideUserProfile();navigate('#profile')">Редактировать профиль</button>` : ""}
  </div>`;
}

async function showUserProfile(userId, event) {
  const pop = document.getElementById("profilePopover");
  const body = document.getElementById("profilePopoverBody");
  if (!pop || !body) return;
  pop.classList.remove("hidden");
  body.innerHTML = `<p class="muted profile-popover-loading">Загрузка…</p>`;
  if (event?.currentTarget) {
    const rect = event.currentTarget.getBoundingClientRect();
    const left = Math.min(Math.max(12, rect.left), window.innerWidth - 300);
    const top = Math.min(rect.bottom + 8, window.innerHeight - 280);
    pop.style.top = `${top}px`;
    pop.style.left = `${left}px`;
    pop.style.transform = "";
  } else {
    pop.style.top = "50%";
    pop.style.left = "50%";
    pop.style.transform = "translate(-50%, -50%)";
  }
  try {
    const p = await api(`/api/profile/users/${userId}`);
    body.innerHTML = profileCardHtml(p);
  } catch (err) {
    body.innerHTML = `<p class="muted profile-popover-loading">${esc(err.message)}</p>`;
  }
  setTimeout(() => document.addEventListener("click", profilePopoverOutsideClick, { once: true }), 0);
}

function profilePopoverOutsideClick(e) {
  const pop = document.getElementById("profilePopover");
  if (!pop || pop.classList.contains("hidden")) return;
  if (!pop.contains(e.target) && !e.target.closest(".user-avatar-click") && !e.target.closest(".chat-msg-author")) {
    hideUserProfile();
  }
}

function hideUserProfile() {
  const pop = document.getElementById("profilePopover");
  if (pop) {
    pop.classList.add("hidden");
    pop.style.transform = "";
  }
}

function renderSidebarUser() {
  const el = document.getElementById("userLabel");
  if (!el || !currentUser) return;
  const subtitle = currentUser.job_title || ROLE_LABELS[currentUser.role] || currentUser.role;
  el.innerHTML = `
    <button type="button" class="sidebar-user-btn" onclick="navigate('#profile')" title="Мой профиль">
      ${userAvatarHtml(currentUser, "sm")}
      <span class="sidebar-user-text">
        <span class="sidebar-user-name">${esc(currentUser.display_name)}</span>
        <span class="sidebar-user-role">${esc(subtitle)}</span>
      </span>
    </button>`;
}

function chatMessageHtml(m) {
  const time = new Date(m.created_at).toLocaleTimeString("ru", { hour: "2-digit", minute: "2-digit" });
  const subtitle = m.author_job_title || m.author_department || "";
  return `<div class="chat-msg">
    ${userAvatarHtml(m, "sm", true, m.author_id)}
    <div class="chat-msg-content">
      <div class="chat-msg-head">
        <button type="button" class="chat-msg-author" onclick="event.stopPropagation();showUserProfile('${m.author_id}', event)">${esc(m.author_name || "?")}</button>
        ${subtitle ? `<span class="chat-msg-subtitle">${esc(subtitle)}</span>` : ""}
        <time class="chat-msg-time">${time}</time>
      </div>
      <div class="chat-msg-body">${esc(m.body)}</div>
    </div>
  </div>`;
}

function appendChatMessage(m) {
  const box = document.getElementById("chatMessages");
  if (!box) return;
  box.insertAdjacentHTML("beforeend", chatMessageHtml(m));
  box.scrollTop = box.scrollHeight;
}

const MONTHS_RU = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];

function formatDueDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  const day = d.getDate();
  const month = MONTHS_RU[d.getMonth()];
  const year = d.getFullYear();
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return `до ${day} ${month} ${year} г. ${hh}:${mm}`;
}

function formatDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleDateString("ru", { day: "numeric", month: "short", year: "numeric" });
}

function toDateTimeLocal(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}

function fromDateTimeLocal(value) {
  if (!value) return null;
  return new Date(value).toISOString();
}

function defaultDueLocal(daysAhead = 1) {
  const d = new Date();
  d.setDate(d.getDate() + daysAhead);
  d.setHours(18, 0, 0, 0);
  return toDateTimeLocal(d.toISOString());
}

function dueClass(iso, overdue) {
  if (overdue) return "overdue";
  if (!iso) return "";
  const diff = new Date(iso) - Date.now();
  if (diff > 0 && diff < 24 * 3600 * 1000) return "soon";
  return "";
}

function dueLine(iso, overdue) {
  if (!iso) return "";
  const cls = dueClass(iso, overdue);
  return `<div class="due-line ${cls}">${formatDueDate(iso)}</div>`;
}

function dueBanner(iso, overdue) {
  if (!iso) return "";
  const cls = dueClass(iso, overdue);
  return `<div class="due-banner ${cls}"><span>Срок исполнения:</span><strong>${formatDueDate(iso)}</strong></div>`;
}

function openModal(title, bodyHtml, footHtml) {
  document.getElementById("modalTitle").textContent = title;
  document.getElementById("modalBody").innerHTML = bodyHtml;
  document.getElementById("modalFoot").innerHTML = footHtml || "";
  document.getElementById("modalOverlay").classList.remove("hidden");
}
function closeModal() {
  document.getElementById("modalOverlay").classList.add("hidden");
}

function navItems() {
  const role = currentUser?.role;
  const main = [
    { hash: "#inbox", label: "Входящие" },
    { hash: "#new-request", label: "Новая заявка" },
    { hash: "#kanban", label: "Kanban", roles: ["head", "management", "admin"] },
    { hash: "#calendar", label: "Календарь", roles: ["head", "management", "admin", "employee"] },
    { hash: "#dashboard", label: "Дашборд", roles: ["management", "admin"] },
    { hash: "#archive", label: "Архив", roles: ["management", "admin"] },
    { hash: "#kpi", label: "KPI", roles: ["management", "admin"] },
    { hash: "#reports", label: "Отчёты", roles: ["management", "admin"] },
    { hash: "#chat", label: "Сообщения" },
    { hash: "#notifications", label: "Уведомления" },
    { hash: "#planner", label: "Мои задачи" },
    { hash: "#projects", label: "Проекты" },
    { hash: "#profile", label: "Мой профиль" },
  ];
  const admin = role === "admin" ? [
    { hash: "#admin-users", label: "Пользователи", section: "Администрирование" },
    { hash: "#admin-departments", label: "Отделы" },
    { hash: "#admin-types", label: "Типы заявок" },
    { hash: "#admin-audit", label: "Журнал аудита" },
    { hash: "#admin-sla", label: "SLA" },
  ] : [];
  return {
    main: main.filter(i => !i.roles || i.roles.includes(role)),
    admin,
  };
}

function renderNav() {
  const nav = document.getElementById("mainNav");
  const { main, admin } = navItems();
  const cur = location.hash.split("/")[0] || "#inbox";
  let html = main.map(i => {
    const notifDot = i.hash === "#notifications" ? `<span class="nav-notif-count hidden"></span>` : "";
    return `<a href="${i.hash}" class="nav-link${cur === i.hash ? " active" : ""}">${i.label}${notifDot}</a>`;
  }).join("");
  if (admin.length) {
    html += `<div class="nav-section">${admin[0].section || "Админ"}</div>`;
    html += admin.map(i =>
      `<a href="${i.hash}" class="nav-link${cur === i.hash ? " active" : ""}">${i.label}</a>`
    ).join("");
  }
  nav.innerHTML = html;
}

function badge(status) {
  return `<span class="badge badge-${status}">${STATUS_LABELS[status] || status}</span>`;
}

function assignmentLabel(r) {
  if (r.assignment_scope === "person" && r.assignee_name) {
    return `Исполнитель: ${esc(r.assignee_name)}`;
  }
  if (r.target_department_name) {
    return `Отдел: ${esc(r.target_department_name)}`;
  }
  return r.assignee_name ? `→ ${esc(r.assignee_name)}` : "—";
}

function requestCard(r) {
  const flags = [
    r.overdue ? '<span class="flag-overdue">Просрочено</span>' : "",
    r.escalated ? '<span class="flag-escalated">Эскалация</span>' : "",
  ].filter(Boolean).join("");
  return `<article class="req-card" onclick="navigate('#request/${r.number}')">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      ${badge(r.status)}
    </div>
    <div class="req-title">${esc(r.title)}</div>
    <div class="req-meta">${esc(r.type_name || "")} · ${esc(r.initiator_name || "")} · ${assignmentLabel(r)}</div>
    ${r.due_at ? dueLine(r.due_at, r.overdue) : ""}
    ${flags ? `<div class="req-flags">${flags}</div>` : ""}
  </article>`;
}

async function renderInbox() {
  document.getElementById("pageTitle").textContent = "Входящие";
  const tabs = [
    ["assigned", "Мне на исполнение"], ["department", "Для отдела"], ["to-accept", "На принятие"], ["to-review", "На проверке"],
    ["my-requests", "Мои заявки"], ["overdue", "Просроченные"], ["escalated", "Эскалированные"]
  ];
  const active = sessionStorage.getItem("inboxTab") || "assigned";
  if (!state.departments.length) state.departments = await api("/api/departments");
  const saved = loadInboxExportPrefs();
  const today = localDateValue(new Date());
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="exportInboxExcel()">Выгрузить в Excel</button>`;
  document.getElementById("pageContent").innerHTML = `
    <div class="inbox-page">
      <div class="inbox-export card">
        <div class="inbox-export-head">
          <strong>Выгрузка заявок в Excel</strong>
          <span class="muted">Полная таблица по выбранным фильтрам (доступные вам заявки)</span>
        </div>
        <div class="inbox-export-filters">
          <label class="field compact">
            <span>Категория</span>
            <select id="exportScope" class="select">
              <option value="${active}">Текущая вкладка</option>
              <option value="all">Все доступные</option>
              ${tabs.map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}
            </select>
          </label>
          <label class="field compact">
            <span>Поле даты</span>
            <select id="exportDateField" class="select">
              <option value="created_at">Дата создания</option>
              <option value="due_at">Срок исполнения</option>
              <option value="closed_at">Дата закрытия</option>
              <option value="updated_at">Дата обновления</option>
            </select>
          </label>
          <label class="field compact">
            <span>Период</span>
            <select id="exportDateMode" class="select" onchange="syncExportDateControls()">
              <option value="today">За сегодня</option>
              <option value="day">Конкретная дата</option>
              <option value="period">Период</option>
              <option value="all">Без ограничения по дате</option>
            </select>
          </label>
          <label class="field compact" id="exportDayWrap">
            <span>Дата</span>
            <input id="exportDay" type="date" class="input" value="${saved.day || today}" />
          </label>
          <label class="field compact" id="exportFromWrap">
            <span>С</span>
            <input id="exportFrom" type="date" class="input" value="${saved.from || today}" />
          </label>
          <label class="field compact" id="exportToWrap">
            <span>По</span>
            <input id="exportTo" type="date" class="input" value="${saved.to || today}" />
          </label>
          <label class="field compact">
            <span>Статус</span>
            <select id="exportStatus" class="select">
              <option value="">Все статусы</option>
              ${Object.entries(STATUS_LABELS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}
            </select>
          </label>
          <label class="field compact">
            <span>Отдел</span>
            <select id="exportDept" class="select">
              <option value="">Все отделы</option>
              ${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}
            </select>
          </label>
          <label class="field compact">
            <span>Приоритет</span>
            <select id="exportPriority" class="select">
              <option value="">Все</option>
              ${Object.entries(PRIORITY_LABELS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}
            </select>
          </label>
          <label class="checkbox-inline">
            <input id="exportOverdueOnly" type="checkbox" />
            <span>Только просроченные</span>
          </label>
        </div>
      </div>
      <div class="tabs">${tabs.map(([k, l]) =>
        `<button type="button" class="tab${active === k ? " active" : ""}" onclick="sessionStorage.setItem('inboxTab','${k}');renderRoute()">${l}</button>`
      ).join("")}</div>
      <div id="inboxList" class="grid-cards"><p class="muted">Загрузка…</p></div>
    </div>`;
  restoreInboxExportPrefs(saved, active);
  syncExportDateControls();
  const data = await api(`/api/inbox/${active}`);
  document.getElementById("inboxList").innerHTML = data.length
    ? data.map(requestCard).join("")
    : `<div class="empty-state"><p>Нет заявок в этой категории</p></div>`;
}

function localDateValue(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function loadInboxExportPrefs() {
  try { return JSON.parse(sessionStorage.getItem("inboxExportPrefs") || "{}"); }
  catch { return {}; }
}

function restoreInboxExportPrefs(saved, activeTab) {
  const set = (id, value) => { const el = document.getElementById(id); if (el && value != null && value !== "") el.value = value; };
  set("exportScope", saved.scope || activeTab);
  set("exportDateField", saved.dateField || "created_at");
  set("exportDateMode", saved.dateMode || "today");
  set("exportDay", saved.day);
  set("exportFrom", saved.from);
  set("exportTo", saved.to);
  set("exportStatus", saved.status || "");
  set("exportDept", saved.dept || "");
  set("exportPriority", saved.priority || "");
  const overdue = document.getElementById("exportOverdueOnly");
  if (overdue) overdue.checked = !!saved.overdueOnly;
}

function syncExportDateControls() {
  const mode = document.getElementById("exportDateMode")?.value || "today";
  const dayWrap = document.getElementById("exportDayWrap");
  const fromWrap = document.getElementById("exportFromWrap");
  const toWrap = document.getElementById("exportToWrap");
  if (dayWrap) dayWrap.style.display = mode === "day" ? "" : "none";
  if (fromWrap) fromWrap.style.display = mode === "period" ? "" : "none";
  if (toWrap) toWrap.style.display = mode === "period" ? "" : "none";
}

function buildRequestsExportParams(defaults = {}) {
  const mode = document.getElementById("exportDateMode")?.value || defaults.dateMode || "today";
  const params = new URLSearchParams();
  params.set("scope", document.getElementById("exportScope")?.value || defaults.scope || "all");
  params.set("date_mode", mode);
  params.set("date_field", document.getElementById("exportDateField")?.value || "created_at");
  if (mode === "day") {
    const day = document.getElementById("exportDay")?.value;
    if (!day) throw new Error("Укажите дату");
    params.set("day", day);
  }
  if (mode === "period") {
    const from = document.getElementById("exportFrom")?.value;
    const to = document.getElementById("exportTo")?.value;
    if (!from || !to) throw new Error("Укажите начало и конец периода");
    params.set("from_date", from);
    params.set("to_date", to);
  }
  const status = document.getElementById("exportStatus")?.value;
  const dept = document.getElementById("exportDept")?.value;
  const priority = document.getElementById("exportPriority")?.value;
  if (status) params.set("status", status);
  if (dept) params.set("department_id", dept);
  if (priority) params.set("priority", priority);
  if (document.getElementById("exportOverdueOnly")?.checked) params.set("overdue_only", "true");
  sessionStorage.setItem("inboxExportPrefs", JSON.stringify({
    scope: params.get("scope"),
    dateMode: mode,
    dateField: params.get("date_field"),
    day: document.getElementById("exportDay")?.value || "",
    from: document.getElementById("exportFrom")?.value || "",
    to: document.getElementById("exportTo")?.value || "",
    status: status || "",
    dept: dept || "",
    priority: priority || "",
    overdueOnly: !!document.getElementById("exportOverdueOnly")?.checked,
  }));
  return params;
}

async function exportInboxExcel() {
  try {
    const params = buildRequestsExportParams();
    const stamp = localDateValue(new Date());
    await downloadBlob(`/api/requests/export.xlsx?${params}`, `wiretech-zayavki-${stamp}.xlsx`);
    toast("Excel-файл сформирован", "success");
  } catch (err) {
    toast(err.message || "Не удалось выгрузить Excel", "error");
  }
}

async function renderNewRequest() {
  document.getElementById("pageTitle").textContent = "Новая заявка";
  if (!state.requestTypes.length) state.requestTypes = await api("/api/request-types");
  if (!state.departments.length) state.departments = await api("/api/departments");
  document.getElementById("pageContent").innerHTML = `
    <div class="card max-w-form">
      <form id="newRequestForm" class="form-stack">
        <label class="field">
          <span>Тип заявки</span>
          <select id="nrType" class="select" required>
            ${state.requestTypes.map(t => `<option value="${t.id}" data-dept="${t.target_department_id || ""}">${esc(t.name)}</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>Целевой отдел</span>
          <select id="nrDept" class="select" required>
            ${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}
          </select>
        </label>
        <fieldset class="field">
          <span>Кому назначить</span>
          <div class="radio-row">
            <label class="radio-label"><input type="radio" name="nrScope" value="department" checked /> Весь отдел</label>
            <label class="radio-label"><input type="radio" name="nrScope" value="person" /> Конкретный сотрудник</label>
          </div>
        </fieldset>
        <label class="field" id="nrAssigneeWrap" style="display:none">
          <span>Исполнитель</span>
          <select id="nrAssignee" class="select">
            <option value="">Выберите сотрудника</option>
          </select>
        </label>
        <label class="field">
          <span>Заголовок</span>
          <input id="nrTitle" class="input" required />
        </label>
        <label class="field">
          <span>Описание</span>
          <textarea id="nrDesc" class="textarea" rows="4"></textarea>
        </label>
        <label class="field">
          <span>Приоритет</span>
          <select id="nrPriority" class="select">
            ${Object.entries(PRIORITY_LABELS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>Срок исполнения</span>
          <input id="nrDue" type="datetime-local" class="input" />
        </label>
        <p class="field-hint">Например: 15 июля 2026 г. 14:00. Если не указать — рассчитается по SLA типа заявки.</p>
        <div id="nrDynamicFields" class="dynamic-fields"></div>
        <div>
          <div class="section-head"><strong>Чек-лист</strong><button type="button" class="btn btn-secondary btn-sm" onclick="addNewChecklistRow()">+ Пункт</button></div>
          <div id="nrChecklist"></div>
        </div>
        <div class="flex-gap">
          <button type="button" class="btn btn-secondary" onclick="saveRequest(false)">Сохранить черновик</button>
          <button type="button" class="btn btn-primary" onclick="saveRequest(true)">Отправить заявку</button>
        </div>
      </form>
    </div>`;
  document.getElementById("nrType").addEventListener("change", e => {
    const dept = e.target.selectedOptions[0].dataset.dept;
    if (dept) document.getElementById("nrDept").value = dept;
    loadNewRequestAssignees();
    renderNewDynamicFields();
  });
  document.getElementById("nrDept").addEventListener("change", loadNewRequestAssignees);
  document.querySelectorAll('input[name="nrScope"]').forEach(el => {
    el.addEventListener("change", toggleNewRequestAssignee);
  });
  toggleNewRequestAssignee();
  document.getElementById("nrDue").value = defaultDueLocal(1);
  renderNewDynamicFields();
}

function toggleNewRequestAssignee() {
  const scope = document.querySelector('input[name="nrScope"]:checked')?.value || "department";
  const wrap = document.getElementById("nrAssigneeWrap");
  const select = document.getElementById("nrAssignee");
  if (!wrap || !select) return;
  const show = scope === "person";
  wrap.style.display = show ? "" : "none";
  select.required = show;
  if (show) loadNewRequestAssignees();
}

async function loadNewRequestAssignees() {
  const wrap = document.getElementById("nrAssigneeWrap");
  const select = document.getElementById("nrAssignee");
  const deptEl = document.getElementById("nrDept");
  if (!wrap || !select || !deptEl) return;
  const scope = document.querySelector('input[name="nrScope"]:checked')?.value || "department";
  if (scope !== "person") return;
  const deptId = deptEl.value;
  if (!deptId) return;
  select.innerHTML = '<option value="">Загрузка…</option>';
  try {
    const users = await api(`/api/users/department/${deptId}`);
    select.innerHTML = users.length
      ? `<option value="">Выберите сотрудника</option>${users.map(u => `<option value="${u.id}">${esc(u.display_name)} (${esc(u.login)})</option>`).join("")}`
      : '<option value="">Нет сотрудников в отделе</option>';
  } catch {
    select.innerHTML = '<option value="">Не удалось загрузить список</option>';
  }
}

async function saveRequest(submit) {
  const dueRaw = document.getElementById("nrDue").value;
  const scope = document.querySelector('input[name="nrScope"]:checked')?.value || "department";
  const assigneeId = document.getElementById("nrAssignee")?.value || null;
  if (submit && scope === "person" && !assigneeId) {
    return toast("Выберите исполнителя", "error");
  }
  const body = {
    type_id: document.getElementById("nrType").value,
    target_department_id: document.getElementById("nrDept").value,
    title: document.getElementById("nrTitle").value,
    description: document.getElementById("nrDesc").value,
    priority: document.getElementById("nrPriority").value,
    assignment_scope: scope,
    assignee_id: scope === "person" ? assigneeId : null,
    form_data_json: collectDynamicForm("nrDynamicFields"),
    checklist: [...document.querySelectorAll("#nrChecklist input")].map(input => ({ title: input.value.trim() })).filter(x => x.title),
    submit,
  };
  if (dueRaw) body.due_at = fromDateTimeLocal(dueRaw);
  const r = await api("/api/requests", { method: "POST", body: JSON.stringify(body) });
  navigate(`#request/${r.number}`);
}

async function renderRequest(number) {
  document.getElementById("pageTitle").textContent = number;
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка заявки…</p></div>`;
  try {
    const r = await api(`/api/requests/${number}`);
    const [comments, history, stages, attachments, watchers, checklist] = await Promise.all([
      api(`/api/requests/${number}/comments`),
      api(`/api/requests/${number}/history`),
      api(`/api/requests/${number}/stages`).catch(() => []),
      api(`/api/requests/${number}/attachments`).catch(() => []),
      api(`/api/requests/${number}/watchers`).catch(() => []),
      api(`/api/requests/${number}/checklist`).catch(() => []),
    ]);
    const editable = !["closed", "rejected"].includes(r.status);
    window._currentRequest = r;
    window._requestStages = stages;
    const selectedStageId = getSelectedStageId(number, stages);
    window._selectedStageId = selectedStageId;
    const selectedStage = stages.find(s => s.id === selectedStageId) || null;

  document.getElementById("pageContent").innerHTML = `
    <div class="request-page">
      ${r.parent_request ? `
      <div class="parent-request-banner card">
        <div class="parent-request-icon">↗</div>
        <div class="parent-request-body">
          <span class="parent-request-label">Делегированная задача · часть заявки</span>
          <button type="button" class="parent-request-link" onclick="navigate('#request/${r.parent_request.number}')">
            ${esc(r.parent_request.number)} · ${esc(r.parent_request.title)}
          </button>
          ${r.parent_request.stage_title ? `<span class="parent-request-stage">Этап: «${esc(r.parent_request.stage_title)}»</span>` : ""}
        </div>
      </div>` : ""}
      <div class="card request-hero-card">
        <div class="request-hero-top">
          <div class="request-hero-main">
            <div class="flex-gap" style="margin-bottom:10px">${badge(r.status)}${r.overdue ? '<span class="flag-overdue">Просрочено</span>' : ""}</div>
            <h2 class="request-hero-title">${esc(r.title)}</h2>
            <p class="request-hero-desc">${esc(r.description) || "—"}</p>
          </div>
          <div class="request-hero-aside">
            ${r.due_at ? `<div class="request-hero-due ${dueClass(r.due_at, r.overdue)}">${formatDueDate(r.due_at)}</div>` : ""}
            <dl class="meta-grid meta-grid-compact">
              <dt>Исполнитель</dt><dd>${esc(r.assignee_name || "—")}</dd>
              <dt>Отдел</dt><dd>${esc(r.target_department_name || "—")}</dd>
              <dt>Инициатор</dt><dd>${esc(r.initiator_name)}</dd>
            </dl>
          </div>
        </div>

        <div class="stages-section">
          <div class="stages-section-head">
            <span class="stages-section-label">Этапы выполнения</span>
            ${editable ? `<button type="button" class="btn btn-secondary btn-sm" onclick="toggleStageAddForm()">+ Этап</button>` : ""}
          </div>
          ${editable ? `
          <form id="stageAddForm" class="stage-add-form hidden" onsubmit="addRequestStage('${r.number}', event)">
            <input id="stageTitleInput" class="input" placeholder="Например: Выехал, Доехал, Закупил…" required />
            <button type="submit" class="btn btn-primary btn-sm">Добавить</button>
            <button type="button" class="btn btn-secondary btn-sm" onclick="toggleStageAddForm(true)">Отмена</button>
          </form>` : ""}
          ${stages.length ? `
          <div class="stages-strip-wrap">
            <div class="stages-strip" id="stagesStrip" role="tablist">
              ${stagesStripHtml(r.number, stages, selectedStageId)}
            </div>
          </div>
          <div id="stageDetailPanel" class="stage-detail-panel">
            ${selectedStage ? stageDetailHtml(r.number, selectedStage, editable) : ""}
          </div>` : `
          <div class="stages-empty">
            <p>${editable ? "Добавьте этапы — шаги выполнения задачи будут в полоске сверху" : "Этапы не добавлены"}</p>
          </div>`}
        </div>
      </div>

    <div class="detail-grid">
      <div>
        <div class="card">
          <h3 class="card-title">Подробности</h3>
          <dl class="meta-grid">
            <dt>Назначение</dt><dd>${r.assignment_scope === "person" ? `Конкретный сотрудник: ${esc(r.assignee_name || "—")}` : "Весь отдел"}</dd>
            <dt>Начальник</dt><dd>${esc(r.head_name || "—")}</dd>
            <dt>Приоритет</dt><dd>${PRIORITY_LABELS[r.priority] || r.priority}</dd>
            <dt>Тип</dt><dd>${esc(r.type_name)}</dd>
          </dl>
          ${r.linked_doc_title ? `<p class="link" style="margin-top:14px">Документ: ${esc(r.linked_doc_title)}</p>` : ""}
          ${dynamicValuesHtml(r.form_schema_snapshot_json, r.form_data_json)}
          ${r.status === "draft" && r.initiator_id === currentUser?.id ? `<button class="btn btn-secondary btn-sm" onclick="openDynamicEdit('${r.number}')" style="margin-top:10px">Изменить дополнительные поля</button>` : ""}
        </div>
        <div class="card">
          <div class="section-head"><h3 class="card-title">Чек-лист</h3><button type="button" class="btn btn-secondary btn-sm" onclick="addChecklistItem('${r.number}')">+ Пункт</button></div>
          <div id="requestChecklist">${checklistHtml(r.number, checklist)}</div>
        </div>
        <div class="card">
          <div class="section-head"><h3 class="card-title">Наблюдатели</h3><button type="button" class="btn btn-secondary btn-sm" onclick="openWatcherModal('${r.number}')">Добавить</button></div>
          <div>${watchersHtml(r.number, watchers)}</div>
        </div>
        ${canEditDue(r) ? `
        <div class="card">
          <h3 class="card-title">Изменить срок</h3>
          <div class="flex-gap">
            <input id="dueEditInput" type="datetime-local" class="input" value="${toDateTimeLocal(r.due_at)}" style="flex:1" />
            <button type="button" class="btn btn-secondary btn-sm" onclick="saveDueDate('${r.number}')">Сохранить</button>
          </div>
        </div>` : ""}
        <div class="card">
          <h3 class="card-title">Действия</h3>
          <div class="actions-row">${requestActions(r)}</div>
        </div>
        <div class="card">
          <h3 class="card-title">Комментарии к заявке</h3>
          <div>${comments.map(c => `
            <div class="comment${c.is_system ? " comment-system" : ""}">
              <div class="comment-meta">${esc(c.author_name || "Система")} · ${new Date(c.created_at).toLocaleString("ru")}</div>
              ${esc(c.body)}
            </div>`).join("") || '<p class="muted">Комментариев пока нет</p>'}
          <div class="comment-input-row">
            <input id="commentInput" class="input" placeholder="Написать комментарий…" />
            <button class="btn btn-primary btn-sm" onclick="postComment('${r.number}')">Отправить</button>
          </div>
        </div>
        <div class="card">
          <h3 class="card-title">Спросить AI</h3>
          <div class="comment-input-row">
            <input id="aiQuestion" class="input" placeholder="Вопрос по заявке или регламенту…" />
            <button class="btn btn-secondary btn-sm" onclick="askAi('${r.number}')">Запросить</button>
          </div>
          <div id="aiAnswer" class="ai-answer" style="display:none"></div>
        </div>
      </div>
      <div>
        <div class="card">
          <h3 class="card-title">История статусов</h3>
          ${history.map(h => `
            <div class="list-row">
              <span>${esc(STATUS_LABELS[h.from_status] || h.from_status || "—")} → <strong>${esc(STATUS_LABELS[h.to_status] || h.to_status)}</strong></span>
              <span class="list-muted">${new Date(h.created_at).toLocaleDateString("ru")}</span>
            </div>`).join("") || '<p class="muted">Нет записей</p>'}
        </div>
        <div class="card">
          <h3 class="card-title">Вложения заявки</h3>
          <div id="requestAttachments" class="attachment-grid">${requestAttachmentsHtml(r.number, attachments, editable)}</div>
          <label class="btn btn-secondary btn-sm" style="margin-top:12px">Добавить файл
            <input class="hidden" type="file" id="attachFile" onchange="uploadAttachment('${r.number}')" />
          </label>
          <progress id="attachProgress" class="hidden" value="0" max="100" style="width:100%;margin-top:8px"></progress>
        </div>
      </div>
    </div>
    </div>`;

  if (selectedStage) loadStageAttachmentPreviews(number, [selectedStage]);
  loadRequestAttachmentPreviews(number, attachments);
  } catch (err) {
    document.getElementById("pageContent").innerHTML = `
      <div class="card">
        <h3 class="card-title">Не удалось открыть заявку</h3>
        <p class="muted">${esc(err.message || "Ошибка загрузки")}</p>
        <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">К входящим</button>
      </div>`;
  }
}

const STAGE_STATUS_LABELS = { pending: "Ожидает", active: "В процессе", waiting: "Делегировано", done: "Готово" };

function getSelectedStageId(number, stages) {
  const saved = sessionStorage.getItem(`requestStage:${number}`);
  if (saved && stages.some(s => s.id === saved)) return saved;
  const active = stages.find(s => s.status === "active");
  if (active) return active.id;
  const waiting = stages.find(s => s.status === "waiting");
  if (waiting) return waiting.id;
  const pending = stages.find(s => s.status === "pending");
  if (pending) return pending.id;
  return stages[0]?.id || null;
}

function stagesStripHtml(number, stages, selectedId) {
  return stages.map((s, i) => {
    const selected = s.id === selectedId;
    const count = (s.comments?.length || 0) + (s.attachments?.length || 0);
    const dot = s.status === "done" ? "✓" : s.status === "waiting" ? "↗" : String(i + 1);
    const delegBadge = s.delegation?.is_active ? `<span class="stage-step-deleg" title="Делегировано">↗</span>` : "";
    return `<button type="button" class="stage-step stage-step-${s.status}${selected ? " is-selected" : ""}"
      role="tab" aria-selected="${selected}" data-stage-id="${s.id}" onclick="selectRequestStage('${number}','${s.id}')">
      <span class="stage-step-inner">
        <span class="stage-step-dot">${dot}</span>
        <span class="stage-step-label">${esc(s.title)}</span>
        ${delegBadge}
        ${count ? `<span class="stage-step-badge">${count}</span>` : ""}
      </span>
    </button>`;
  }).join("");
}

function stageDelegationHtml(s) {
  if (!s.delegation) return "";
  const d = s.delegation;
  return `<div class="stage-delegation">
    <div class="stage-delegation-head">
      <span class="stage-delegation-label">Делегированная задача</span>
      ${d.is_active ? '<span class="stage-delegation-pill">Ожидание ответа</span>' : ""}
    </div>
    <button type="button" class="stage-delegation-card" onclick="navigate('#request/${d.number}')">
      <div class="stage-delegation-top">
        <span class="stage-delegation-number">${esc(d.number)}</span>
        ${badge(d.status)}
      </div>
      <div class="stage-delegation-title">${esc(d.title)}</div>
      <div class="stage-delegation-meta">${esc(d.department_name || "—")}${d.assignee_name ? ` · ${esc(d.assignee_name)}` : ""}</div>
    </button>
  </div>`;
}

function stageDetailHtml(number, s, editable) {
  const attachmentsHtml = (s.attachments || []).map(a => `
    <div class="stage-file" data-att-id="${a.id}" data-stage-id="${s.id}">
      ${a.is_image
        ? `<div class="stage-file-preview" id="stageImg-${s.id}-${a.id}"><span class="muted">Загрузка…</span></div>`
        : `<a href="#" class="stage-file-link" data-filename="${esc(a.filename)}" onclick="downloadStageFile('${number}','${s.id}','${a.id}', this.dataset.filename);return false">${esc(a.filename)}</a>`}
      <div class="stage-file-meta">${esc(a.uploaded_by_name || "")} · ${formatFileSize(a.size)}</div>
      ${editable ? `<button type="button" class="stage-file-delete" onclick="deleteStageAttachment('${number}','${s.id}','${a.id}')">×</button>` : ""}
    </div>`).join("");

  return `
    <div class="stage-detail-head">
      <div>
        <h4 class="stage-detail-title">${esc(s.title)}</h4>
        <p class="stage-detail-meta">${esc(s.created_by_name || "")} · ${new Date(s.created_at).toLocaleString("ru")}</p>
      </div>
      <div class="stage-detail-actions">
        <span class="stage-status-badge stage-badge-${s.status}">${STAGE_STATUS_LABELS[s.status] || s.status}</span>
        ${editable ? `
        <div class="stage-status-actions">
          ${s.can_delegate ? `<button type="button" class="btn btn-sm btn-delegate" onclick="openStageDelegateModal('${number}','${s.id}')">Делегировать</button>` : ""}
          ${s.status !== "active" && s.status !== "waiting" ? `<button type="button" class="btn btn-sm btn-secondary" onclick="setStageStatus('${number}','${s.id}','active')">В процессе</button>` : ""}
          ${s.status !== "done" && !s.delegation?.is_active ? `<button type="button" class="btn btn-sm btn-success" onclick="setStageStatus('${number}','${s.id}','done')">Готово</button>` : ""}
          <button type="button" class="btn btn-sm btn-danger" onclick="deleteRequestStage('${number}','${s.id}')">Удалить</button>
        </div>` : ""}
      </div>
    </div>
    ${stageDelegationHtml(s)}
    ${s.description ? `<p class="stage-detail-desc">${esc(s.description)}</p>` : ""}
    ${(s.comments || []).length ? `
    <div class="stage-comments">
      ${(s.comments || []).map(c => `
        <div class="stage-comment">
          <div class="comment-meta">${esc(c.author_name || "")} · ${new Date(c.created_at).toLocaleString("ru")}</div>
          <div>${esc(c.body)}</div>
        </div>`).join("")}
    </div>` : ""}
    ${(s.attachments || []).length ? `<div class="stage-files">${attachmentsHtml}</div>` : ""}
    ${editable ? `
    <div class="stage-bottom">
      <div class="comment-input-row">
        <input id="stageComment-${s.id}" class="input" placeholder="Комментарий к этому этапу…" />
        <button type="button" class="btn btn-primary btn-sm" onclick="postStageComment('${number}','${s.id}')">Отправить</button>
      </div>
      <label class="stage-upload-label">
        <input type="file" class="hidden" accept="image/*,.pdf,.doc,.docx,.xls,.xlsx,.zip" onchange="uploadStageFile('${number}','${s.id}', this)" />
        <span class="btn btn-secondary btn-sm">Фото или файл</span>
      </label>
    </div>` : ""}`;
}

function selectRequestStage(number, stageId) {
  sessionStorage.setItem(`requestStage:${number}`, stageId);
  window._selectedStageId = stageId;
  const stages = window._requestStages || [];
  const editable = window._currentRequest && !["closed", "rejected"].includes(window._currentRequest.status);
  const stage = stages.find(s => s.id === stageId);
  if (!stage) return;

  document.querySelectorAll(".stage-step").forEach(el => {
    const on = el.dataset.stageId === stageId;
    el.classList.toggle("is-selected", on);
    el.setAttribute("aria-selected", on ? "true" : "false");
  });

  const panel = document.getElementById("stageDetailPanel");
  if (panel) {
    panel.innerHTML = stageDetailHtml(number, stage, editable);
    loadStageAttachmentPreviews(number, [stage]);
  }
}

function toggleStageAddForm(hide) {
  const form = document.getElementById("stageAddForm");
  if (!form) return;
  if (hide) {
    form.classList.add("hidden");
    const input = document.getElementById("stageTitleInput");
    if (input) input.value = "";
  } else {
    form.classList.toggle("hidden");
    if (!form.classList.contains("hidden")) {
      setTimeout(() => document.getElementById("stageTitleInput")?.focus(), 50);
    }
  }
}

function formatFileSize(bytes) {
  if (!bytes) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

async function authBlobUrl(path) {
  const res = await fetch(path, { credentials: "same-origin", headers: authHeaders() });
  if (!res.ok) throw new Error("Не удалось загрузить файл");
  return URL.createObjectURL(await res.blob());
}

async function loadStageAttachmentPreviews(number, stages) {
  for (const s of stages || []) {
    for (const a of s.attachments || []) {
      if (!a.is_image) continue;
      const el = document.getElementById(`stageImg-${s.id}-${a.id}`);
      if (!el) continue;
      try {
        const url = await authBlobUrl(`/api/requests/${number}/stages/${s.id}/attachments/${a.id}/file`);
        el.innerHTML = `<img src="${url}" alt="${esc(a.filename)}" class="stage-image" onclick="openStageImage('${url}')" />`;
      } catch {
        el.innerHTML = `<span class="muted">Не удалось загрузить</span>`;
      }
    }
  }
}

function openStageImage(url) {
  openModal("Фото", `<img src="${url}" style="max-width:100%;border-radius:8px" alt="Фото" />`, `<button type="button" class="btn btn-secondary" onclick="closeModal()">Закрыть</button>`);
}

async function downloadStageFile(number, stageId, attId, filename) {
  try {
    const url = await authBlobUrl(`/api/requests/${number}/stages/${stageId}/attachments/${attId}/file`);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
  } catch {
    toast("Не удалось скачать файл", "error");
  }
}

async function addRequestStage(number, e) {
  e.preventDefault();
  const title = document.getElementById("stageTitleInput").value.trim();
  if (!title) return;
  const created = await api(`/api/requests/${number}/stages`, { method: "POST", body: JSON.stringify({ title }) });
  sessionStorage.setItem(`requestStage:${number}`, created.id);
  renderRoute();
}

async function setStageStatus(number, stageId, status) {
  await api(`/api/requests/${number}/stages/${stageId}`, { method: "PATCH", body: JSON.stringify({ status }) });
  renderRoute();
}

async function deleteRequestStage(number, stageId) {
  const stage = (window._requestStages || []).find(s => s.id === stageId);
  let msg = "Удалить этап со всеми комментариями и файлами?";
  if (stage?.delegation?.is_active) {
    msg = `У этапа есть активная делегированная заявка ${stage.delegation.number}. Она будет отменена. Удалить этап?`;
  }
  if (!await confirmModal(msg, "Удаление этапа", true)) return;
  try {
    await api(`/api/requests/${number}/stages/${stageId}`, { method: "DELETE" });
    sessionStorage.removeItem(`requestStage:${number}`);
    renderRoute();
  } catch (err) {
    toast(err.message || "Не удалось удалить этап", "error");
  }
}

async function postStageComment(number, stageId) {
  const input = document.getElementById(`stageComment-${stageId}`);
  const body = input?.value.trim();
  if (!body) return;
  await api(`/api/requests/${number}/stages/${stageId}/comments`, { method: "POST", body: JSON.stringify({ body }) });
  renderRoute();
}

async function uploadStageFile(number, stageId, input) {
  const file = input.files?.[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  await api(`/api/requests/${number}/stages/${stageId}/attachments`, { method: "POST", body: fd });
  input.value = "";
  renderRoute();
}

async function deleteStageAttachment(number, stageId, attId) {
  if (!await confirmModal("Удалить вложение?", "Удаление", true)) return;
  await api(`/api/requests/${number}/stages/${stageId}/attachments/${attId}`, { method: "DELETE" });
  renderRoute();
}

function toggleDelegateAssignee() {
  const scope = document.querySelector('input[name="dlgScope"]:checked')?.value;
  const wrap = document.getElementById("dlgAssigneeWrap");
  if (wrap) wrap.style.display = scope === "person" ? "" : "none";
  if (scope === "person") loadDelegateDeptUsers();
}

async function loadDelegateDeptUsers() {
  const deptId = document.getElementById("dlgDept")?.value;
  const select = document.getElementById("dlgAssignee");
  if (!deptId || !select) return;
  select.innerHTML = '<option value="">Загрузка…</option>';
  try {
    const users = await api(`/api/users/department/${deptId}`);
    select.innerHTML = users.length
      ? `<option value="">Выберите сотрудника</option>${users.map(u => `<option value="${u.id}">${esc(u.display_name)}</option>`).join("")}`
      : '<option value="">Нет сотрудников</option>';
  } catch {
    select.innerHTML = '<option value="">Ошибка загрузки</option>';
  }
}

async function openStageDelegateModal(number, stageId) {
  const stage = (window._requestStages || []).find(s => s.id === stageId);
  if (!state.departments.length) state.departments = await api("/api/departments");
  const defaultTitle = stage?.title || "";
  openModal(
    "Делегировать этап",
    `<form id="delegateForm" class="form-stack" onsubmit="submitStageDelegate('${number}','${stageId}', event)">
      <p class="muted delegate-modal-hint">Будет создана отдельная заявка для другого отдела. После её выполнения этап закроется автоматически.</p>
      <label class="field">
        <span>Название задачи</span>
        <input id="dlgTitle" class="input" value="${esc(defaultTitle)}" required maxlength="512" />
      </label>
      <label class="field">
        <span>Что нужно сделать</span>
        <textarea id="dlgDesc" class="textarea" rows="3" placeholder="Подробности для исполнителя…">${esc(stage?.description || "")}</textarea>
      </label>
      <label class="field">
        <span>Отдел</span>
        <select id="dlgDept" class="select" required onchange="loadDelegateDeptUsers()">
          ${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}
        </select>
      </label>
      <fieldset class="field">
        <span>Кому назначить</span>
        <div class="radio-row">
          <label class="radio-label"><input type="radio" name="dlgScope" value="department" checked onchange="toggleDelegateAssignee()" /> Весь отдел</label>
          <label class="radio-label"><input type="radio" name="dlgScope" value="person" onchange="toggleDelegateAssignee()" /> Конкретный сотрудник</label>
        </div>
      </fieldset>
      <label class="field" id="dlgAssigneeWrap" style="display:none">
        <span>Исполнитель</span>
        <select id="dlgAssignee" class="select"><option value="">Выберите сотрудника</option></select>
      </label>
      <label class="field">
        <span>Срок (необязательно)</span>
        <input id="dlgDue" type="datetime-local" class="input" />
      </label>
    </form>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="document.getElementById('delegateForm').requestSubmit()">Создать задачу</button>`
  );
}

async function submitStageDelegate(number, stageId, e) {
  e.preventDefault();
  const scope = document.querySelector('input[name="dlgScope"]:checked')?.value || "department";
  const assigneeId = document.getElementById("dlgAssignee")?.value || null;
  if (scope === "person" && !assigneeId) return toast("Выберите исполнителя", "error");
  const dueRaw = document.getElementById("dlgDue")?.value;
  const body = {
    title: document.getElementById("dlgTitle").value.trim(),
    description: document.getElementById("dlgDesc").value.trim(),
    target_department_id: document.getElementById("dlgDept").value,
    assignment_scope: scope,
    assignee_id: scope === "person" ? assigneeId : null,
    type_id: window._currentRequest?.type_id || null,
  };
  if (dueRaw) body.due_at = fromDateTimeLocal(dueRaw);
  try {
    await api(`/api/requests/${number}/stages/${stageId}/delegate`, { method: "POST", body: JSON.stringify(body) });
    closeModal();
    sessionStorage.setItem(`requestStage:${number}`, stageId);
    renderRoute();
  } catch (err) {
    toast(err.message || "Не удалось создать делегирование", "error");
  }
}

function canEditDue(r) {
  if (["closed", "rejected"].includes(r.status)) return false;
  const role = currentUser?.role;
  if (role === "admin" || role === "management" || role === "head") return true;
  return r.status === "draft" && r.initiator_id === currentUser?.id;
}

async function saveDueDate(number) {
  const value = document.getElementById("dueEditInput").value;
  if (!value) return toast("Укажите дату и время", "error");
  const due_at = fromDateTimeLocal(value);
  const r = window._currentRequest;
  if (r && r.status === "draft") {
    await api(`/api/requests/${number}`, { method: "PATCH", body: JSON.stringify({ due_at }) });
  } else {
    await api(`/api/requests/${number}/due-at`, { method: "PATCH", body: JSON.stringify({ due_at }) });
  }
  renderRoute();
}

function requestActions(r) {
  const n = r.number;
  const btns = [];
  const add = (label, onclick, cls = "btn-primary") =>
    btns.push(`<button type="button" class="btn btn-sm ${cls}" onclick="${onclick}">${label}</button>`);

  const labels = {
    submit: ["Отправить", "btn-primary"],
    accept: ["Принять", "btn-primary"],
    take: ["Взять в работу", "btn-primary"],
    reject: ["Отклонить", "btn-danger"],
    assign: ["Назначить исполнителя", "btn-primary"],
    start: ["Начать работу", "btn-primary"],
    "submit-review": ["На проверку", "btn-primary"],
    approve: ["Утвердить", "btn-success"],
    revision: ["На доработку", "btn-warning"],
    close: ["Закрыть заявку", "btn-success"],
  };

  const actions = r.allowed_actions || [];
  for (const action of actions) {
    if (action === "assign") {
      add(labels.assign[0], `openAssignModal('${n}')`, labels.assign[1]);
    } else {
      const [label, cls] = labels[action] || [action, "btn-primary"];
      add(label, `doAction('${n}','${action}')`, cls);
    }
  }
  return btns.join("") || '<span class="muted">Нет доступных действий</span>';
}

async function doAction(number, action) {
  try {
    if (action === "reject" || action === "revision") {
      openActionCommentModal(number, action);
      return;
    } else if (action === "assign") {
      openAssignModal(number);
    } else {
      await api(`/api/requests/${number}/${action}`, { method: "POST" });
    }
    renderRoute();
  } catch (err) {
    toast(err.message || "Не удалось выполнить действие", "error");
  }
}

async function openAssignModal(number) {
  const r = window._currentRequest || await api(`/api/requests/${number}`);
  const deptId = r.target_department_id;
  let users = [];
  try {
    users = await api(`/api/users/department/${deptId}`);
  } catch {
    users = [];
  }
  if (!users.length) {
    toast("В отделе нет доступных исполнителей", "error");
    return;
  }
  openModal(
    "Назначить исполнителя",
    `<div class="form-stack">
      <label class="field"><span>Исполнитель</span>
        <select id="assignUser" class="select">
          ${users.map(u => `<option value="${u.id}">${esc(u.display_name)} (${esc(u.login)})</option>`).join("")}
        </select>
      </label>
      <label class="field"><span>Срок исполнения</span>
        <input id="assignDue" type="datetime-local" class="input" value="${toDateTimeLocal(r.due_at) || defaultDueLocal(1)}" />
      </label>
      <p class="field-hint">${formatDueDate(fromDateTimeLocal(toDateTimeLocal(r.due_at) || defaultDueLocal(1)))}</p>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="submitAssign('${number}')">Назначить</button>`
  );
}

async function submitAssign(number) {
  const assignee_id = document.getElementById("assignUser").value;
  const dueRaw = document.getElementById("assignDue").value;
  if (!assignee_id || !dueRaw) return toast("Заполните исполнителя и срок", "error");
  await api(`/api/requests/${number}/assign`, {
    method: "POST",
    body: JSON.stringify({ assignee_id, due_at: fromDateTimeLocal(dueRaw) }),
  });
  closeModal();
  renderRoute();
}

async function postComment(number) {
  const body = document.getElementById("commentInput").value.trim();
  if (!body) return;
  await api(`/api/requests/${number}/comments`, { method: "POST", body: JSON.stringify({ body }) });
  renderRoute();
}

async function askAi(number) {
  const question = document.getElementById("aiQuestion").value.trim();
  if (!question) return;
  const el = document.getElementById("aiAnswer");
  el.style.display = "block";
  el.textContent = "Обрабатываю запрос…";
  const res = await api("/api/integration/ai/ask", { method: "POST", body: JSON.stringify({ question, request_id: number }) });
  el.textContent = res.answer || JSON.stringify(res);
}

async function uploadAttachment(number) {
  const file = document.getElementById("attachFile").files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  const progress=document.getElementById("attachProgress");
  try { await uploadWithProgress(`/api/requests/${number}/attachments`,fd,p=>{if(progress){progress.classList.remove("hidden");progress.value=p;}}); toast("Файл загружен", "success"); renderRoute(); }
  catch(e){toast(e.message,"error");if(progress)progress.classList.add("hidden");}
}

async function renderKanban() {
  document.getElementById("pageTitle").textContent = "Kanban";
  if (!state.departments.length) state.departments = await api("/api/departments");
  const data = await api("/api/requests");
  window._kanbanRequests = data;
  const cols = ["submitted", "accepted", "assigned", "in_progress", "review", "completed"];
  const query = sessionStorage.getItem("kanbanQuery") || "";
  const dept = sessionStorage.getItem("kanbanDept") || "";
  document.getElementById("pageContent").innerHTML = `
    <div class="toolbar kanban-toolbar">
      <input id="kanbanSearch" class="input" type="search" value="${esc(query)}" placeholder="Поиск по номеру, теме…" oninput="filterKanban()" />
      <select id="kanbanDept" class="select" onchange="filterKanban()"><option value="">Все отделы</option>${state.departments.map(d => `<option value="${d.id}"${d.id === dept ? " selected" : ""}>${esc(d.name)}</option>`).join("")}</select>
    </div>
    <div class="grid-kanban">${cols.map(st => `
    <div class="kanban-col" data-status="${st}" ondragover="kanbanDragOver(event)" ondragleave="this.classList.remove('drag-over')" ondrop="kanbanDrop(event,'${st}')">
      <div class="kanban-col-title">${STATUS_LABELS[st]} · ${data.filter(r => r.status === st).length}</div>
      <div class="kanban-items">${data.filter(r => r.status === st).map(r => requestCard(r).replace("<article ", `<article draggable="true" data-request="${r.number}" data-search="${esc(`${r.number} ${r.title} ${r.type_name || ""}`.toLowerCase())}" data-dept="${r.target_department_id}" ondragstart="event.dataTransfer.setData('text/plain','${r.number}')" `)).join("") || '<p class="muted" style="font-size:12px">—</p>'}</div>
    </div>`).join("")}</div>`;
  filterKanban();
}

const WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const MONTHS_NOM_RU = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"];

const calendarState = { year: null, month: null, selected: null, items: [] };

function dayKey(dateLike) {
  const d = new Date(dateLike);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

async function renderCalendar() {
  document.getElementById("pageTitle").textContent = "Календарь сроков";
  const { year, month } = calendarState.year === null
    ? (() => { const now = new Date(); return { year: now.getFullYear(), month: now.getMonth() }; })()
    : calendarState;
  const from = new Date(year, month, 1);
  const to = new Date(year, month + 1, 1);
  const params = new URLSearchParams({
    due_from: from.toISOString(),
    due_to: to.toISOString(),
    view: "all",
  });
  const [requests, plannerTasks] = await Promise.all([
    api("/api/requests"),
    api(`/api/planner?${params}`).catch(() => []),
  ]);
  calendarState.items = [
    ...requests.filter(r => r.due_at && !["closed", "rejected"].includes(r.status)).map(r => ({ ...r, _calendarType: "request" })),
    ...plannerTasks.filter(t => t.kind === "task" && t.due_at && !t.is_done).map(t => ({
      id: t.id,
      number: "Личная",
      title: t.title,
      due_at: t.due_at,
      overdue: new Date(t.due_at) < new Date(),
      priority: t.priority,
      _calendarType: "planner",
    })),
  ];
  if (calendarState.year === null) {
    const now = new Date();
    calendarState.year = now.getFullYear();
    calendarState.month = now.getMonth();
    calendarState.selected = dayKey(now);
  }
  drawCalendar();
}

function calendarShift(delta) {
  let m = calendarState.month + delta;
  let y = calendarState.year;
  if (m < 0) { m = 11; y -= 1; }
  if (m > 11) { m = 0; y += 1; }
  calendarState.month = m;
  calendarState.year = y;
  drawCalendar();
}

function calendarToday() {
  const now = new Date();
  calendarState.year = now.getFullYear();
  calendarState.month = now.getMonth();
  calendarState.selected = dayKey(now);
  drawCalendar();
}

function selectCalendarDay(key) {
  calendarState.selected = key;
  drawCalendar();
}

function drawCalendar() {
  const { year, month } = calendarState;
  const buckets = {};
  for (const r of calendarState.items) {
    (buckets[dayKey(r.due_at)] ||= []).push(r);
  }
  for (const key of Object.keys(buckets)) {
    buckets[key].sort((a, b) => new Date(a.due_at) - new Date(b.due_at));
  }

  const first = new Date(year, month, 1);
  const startOffset = (first.getDay() + 6) % 7; // Monday-first
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const todayKey = dayKey(new Date());

  const cells = [];
  for (let i = 0; i < startOffset; i++) cells.push(null);
  for (let day = 1; day <= daysInMonth; day++) cells.push(day);
  while (cells.length % 7 !== 0) cells.push(null);

  const cellHtml = cells.map(day => {
    if (day === null) return `<div class="cal-cell cal-cell-empty"></div>`;
    const key = `${year}-${String(month + 1).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
    const items = buckets[key] || [];
    const isToday = key === todayKey;
    const isSelected = key === calendarState.selected;
    const hasOverdue = items.some(r => r.overdue);
    const chips = items.slice(0, 3).map(r => {
      const isPlanner = r._calendarType === "planner";
      const cls = isPlanner
        ? "cal-chip-planner"
        : r.overdue ? "cal-chip-overdue" : dueClass(r.due_at, r.overdue) === "soon" ? "cal-chip-soon" : "cal-chip-normal";
      const label = isPlanner ? `📝 ${esc(r.title)}` : `${esc(r.number)} · ${esc(r.title)}`;
      return `<span class="cal-chip ${cls}" title="${esc(r.title)}">${label}</span>`;
    }).join("");
    const more = items.length > 3 ? `<span class="cal-more">+${items.length - 3} ещё</span>` : "";
    const cellCls = [
      "cal-cell",
      isToday ? "cal-cell-today" : "",
      isSelected ? "cal-cell-selected" : "",
      items.length ? "cal-cell-has" : "",
    ].filter(Boolean).join(" ");
    const count = items.length ? `<span class="cal-count ${hasOverdue ? "cal-count-overdue" : ""}">${items.length}</span>` : "";
    return `<div class="${cellCls}" onclick="selectCalendarDay('${key}')">
      <div class="cal-cell-head"><span class="cal-daynum">${day}</span>${count}</div>
      <div class="cal-chips">${chips}${more}</div>
    </div>`;
  }).join("");

  const selectedItems = (buckets[calendarState.selected] || []);
  const selDate = calendarState.selected ? new Date(calendarState.selected + "T00:00:00") : null;
  const selLabel = selDate ? `${selDate.getDate()} ${MONTHS_RU[selDate.getMonth()]} ${selDate.getFullYear()} г.` : "";
  const panel = !calendarState.selected
    ? `<div class="empty-state"><p>Выберите день в календаре</p></div>`
    : selectedItems.length
      ? `<div class="cal-day-cards">${selectedItems.map(item => item._calendarType === "planner"
        ? `<article class="req-card planner-cal-card" onclick="sessionStorage.setItem('plannerOpenTask','${item.id}');navigate('#planner')">
            <div class="req-card-top"><span class="badge">Личная задача</span></div>
            <h3 class="req-card-title">${esc(item.title)}</h3>
            <p class="list-muted">${plannerDueLabel(item.due_at)}</p>
          </article>`
        : requestCard(item)).join("")}</div>`
      : `<div class="empty-state"><p>На ${selLabel} задач со сроком нет</p></div>`;

  document.getElementById("pageContent").innerHTML = `
    <div class="calendar-layout">
      <div class="card calendar-card">
        <div class="cal-toolbar">
          <div class="cal-nav">
            <button type="button" class="btn btn-secondary btn-sm" onclick="calendarShift(-1)" aria-label="Предыдущий месяц">‹</button>
            <button type="button" class="btn btn-secondary btn-sm" onclick="calendarToday()">Сегодня</button>
            <button type="button" class="btn btn-secondary btn-sm" onclick="calendarShift(1)" aria-label="Следующий месяц">›</button>
          </div>
          <h3 class="cal-title">${MONTHS_NOM_RU[month]} ${year}</h3>
        </div>
        <div class="cal-weekdays">${WEEKDAYS_RU.map(d => `<div class="cal-weekday">${d}</div>`).join("")}</div>
        <div class="cal-grid">${cellHtml}</div>
      </div>
      <div class="card calendar-day-panel">
        <h3 class="card-title">${selLabel ? `Задачи: ${selLabel}` : "Задачи дня"}</h3>
        ${panel}
      </div>
    </div>`;
}

async function renderDashboard() {
  document.getElementById("pageTitle").textContent = "Дашборд";
  const [summary, byDept, bottlenecks, load] = await Promise.all([
    api("/api/dashboard/summary?period=30d"),
    api("/api/dashboard/by-department"),
    api("/api/dashboard/bottlenecks"),
    api("/api/dashboard/assignee-load"),
  ]);
  document.getElementById("pageContent").innerHTML = `
    <div class="stats-row">
      ${[["Открытые", summary.open], ["Закрытые", summary.closed], ["Просрочки", summary.overdue], ["Эскалации", summary.escalated]].map(([l, v]) => `
        <div class="stat-card"><div class="stat-label">${l}</div><div class="stat-value">${v}</div></div>`).join("")}
    </div>
    <div class="card-grid card-grid-2">
      <div class="card">
        <h3 class="card-title">По отделам</h3>
        ${byDept.map(d => `<div class="list-row"><span>${esc(d.department)}</span><span class="list-muted">${d.open} откр. · ${d.overdue_pct}% проср.</span></div>`).join("")}
      </div>
      <div class="card">
        <h3 class="card-title">Узкие места</h3>
        ${bottlenecks.map(b => `<div class="list-row"><span>${STATUS_LABELS[b.status] || b.status}</span><span class="list-muted">${b.count}</span></div>`).join("")}
      </div>
      <div class="card" style="grid-column:1/-1">
        <h3 class="card-title">Нагрузка исполнителей</h3>
        ${load.length ? load.map(l => `<div class="list-row"><span>${esc(l.name)}</span><span class="list-muted">${l.count} активных</span></div>`).join("") : '<p class="muted">Нет данных</p>'}
      </div>
    </div>`;
}

const ARCHIVE_KIND_LABELS = {
  created: "Создание",
  status: "Статус",
  comment: "Комментарий",
  comment_system: "Система",
  attachment: "Файл",
  stage: "Этап",
  stage_done: "Этап завершён",
  stage_delegation: "Делегирование",
  stage_comment: "Комментарий к этапу",
  stage_attachment: "Файл этапа",
  closed: "Закрытие",
};

function archiveKindIcon(kind) {
  const icons = {
    created: "+", status: "↔", comment: "C", comment_system: "S",
    attachment: "F", stage: "E", stage_done: "✓", stage_delegation: "↗", stage_comment: "C",
    stage_attachment: "F", closed: "×",
  };
  return icons[kind] || "·";
}

function formatArchiveDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString("ru", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

function archiveListItemHtml(item, selected) {
  return `<button type="button" class="archive-list-item${selected ? " is-selected" : ""}" data-number="${esc(item.number)}" onclick="selectArchiveRequest('${item.number}')">
    <div class="archive-list-top">
      <span class="archive-list-number">${esc(item.number)}</span>
      ${badge(item.status)}
    </div>
    <div class="archive-list-title">${esc(item.title)}</div>
    <div class="archive-list-meta">
      ${esc(item.department_name || "—")} · ${esc(item.initiator_name || "—")}
      ${item.assignee_name ? ` → ${esc(item.assignee_name)}` : ""}
    </div>
    <div class="archive-list-stats">
      <span>${item.stages_count} этапов</span>
      <span>${item.comments_count} комм.</span>
      <span>${item.attachments_count} файлов</span>
    </div>
    <div class="archive-list-date">${formatArchiveDate(item.updated_at)}</div>
  </button>`;
}

function archiveTimelineItemHtml(ev, requestNumber) {
  const isFile = ev.kind === "attachment" || ev.kind === "stage_attachment";
  const stageId = ev.meta?.stage_id;
  const attId = ev.meta?.attachment_id;
  let fileLink = "";
  if (isFile && stageId && attId) {
    fileLink = `<button type="button" class="link archive-file-link" onclick="event.stopPropagation();downloadStageFile('${requestNumber}','${stageId}','${attId}','${esc(ev.body)}')">${esc(ev.body)}</button>`;
  } else if (isFile) {
    fileLink = `<span class="archive-file-name">${esc(ev.body)}</span>`;
  }
  return `<article class="archive-timeline-item archive-kind-${ev.kind}">
    <div class="archive-timeline-marker">${archiveKindIcon(ev.kind)}</div>
    <div class="archive-timeline-body">
      <div class="archive-timeline-head">
        <span class="archive-timeline-kind">${ARCHIVE_KIND_LABELS[ev.kind] || ev.kind}</span>
        <time class="archive-timeline-time">${formatArchiveDate(ev.at)}</time>
      </div>
      <div class="archive-timeline-title">${esc(ev.title)}</div>
      ${ev.body && !isFile ? `<div class="archive-timeline-text">${esc(ev.body)}</div>` : ""}
      ${fileLink}
      ${ev.actor_name ? `<div class="archive-timeline-actor">${esc(ev.actor_name)}</div>` : ""}
    </div>
  </article>`;
}

function archiveFeedItemHtml(item) {
  return `<button type="button" class="archive-feed-item" onclick="selectArchiveRequest('${item.request_number}')">
    <div class="archive-feed-head">
      <span class="archive-feed-kind">${ARCHIVE_KIND_LABELS[item.kind] || item.kind}</span>
      <time>${formatArchiveDate(item.at)}</time>
    </div>
    <div class="archive-feed-request">${esc(item.request_number)} · ${esc(item.request_title)}</div>
    <div class="archive-feed-body">${esc(item.body || item.title)}</div>
    ${item.actor_name ? `<div class="archive-feed-actor">${esc(item.actor_name)}</div>` : ""}
  </button>`;
}

async function selectArchiveRequest(number) {
  return loadRequestTimeline(number, {
    panelId: "archiveDetail",
    storageKey: "archiveSelected",
    listSelector: ".archive-list-item",
  });
}

async function selectKpiRequest(number) {
  return loadRequestTimeline(number, {
    panelId: "kpiDetail",
    storageKey: "kpiSelected",
    listSelector: ".archive-list-item",
  });
}

async function loadRequestTimeline(number, options = {}) {
  const panelId = options.panelId || "archiveDetail";
  const storageKey = options.storageKey || "archiveSelected";
  const listSelector = options.listSelector || ".archive-list-item";
  sessionStorage.setItem(storageKey, number);
  const panel = document.getElementById(panelId);
  if (!panel) return renderRoute();
  panel.innerHTML = `<p class="muted" style="padding:24px">Загрузка хронологии…</p>`;
  document.querySelectorAll(listSelector).forEach(el => {
    el.classList.toggle("is-selected", el.dataset.number === number);
  });
  try {
    const data = await api(`/api/archive/requests/${number}/timeline`);
    window._archiveCurrent = data;
    const r = data.request;
    panel.innerHTML = `
      <div class="archive-detail-head">
        <div>
          <div class="flex-gap" style="margin-bottom:8px">${badge(r.status)}${r.overdue ? '<span class="flag-overdue">Просрочено</span>' : ""}</div>
          <h2 class="archive-detail-title">${esc(r.title)}</h2>
          <p class="archive-detail-sub">${esc(r.number)} · ${esc(r.type_name || "")} · ${esc(r.target_department_name || "")}</p>
        </div>
        <button type="button" class="btn btn-primary btn-sm" onclick="navigate('#request/${r.number}')">Открыть карточку</button>
      </div>
      <dl class="meta-grid meta-grid-compact archive-detail-meta">
        <dt>Инициатор</dt><dd>${esc(r.initiator_name)}</dd>
        <dt>Исполнитель</dt><dd>${esc(r.assignee_name || "—")}</dd>
        <dt>Срок</dt><dd>${r.due_at ? formatDueDate(r.due_at) : "—"}</dd>
        <dt>Обновлено</dt><dd>${formatArchiveDate(r.updated_at)}</dd>
      </dl>
      <h3 class="archive-timeline-heading">Хронология</h3>
      <div class="archive-timeline">
        ${data.timeline.length ? data.timeline.map(ev => archiveTimelineItemHtml(ev, r.number)).join("") : '<p class="muted">Событий пока нет</p>'}
      </div>`;
  } catch (err) {
    panel.innerHTML = `<p class="muted" style="padding:24px">${esc(err.message)}</p>`;
  }
}

async function loadArchiveList() {
  const q = document.getElementById("archiveSearch")?.value.trim() || "";
  const status = document.getElementById("archiveStatus")?.value || "";
  const dept = document.getElementById("archiveDept")?.value || "";
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (status) params.set("status", status);
  if (dept) params.set("department_id", dept);
  const data = await api(`/api/archive/requests?${params}`);
  window._archiveItems = data.items;
  const selected = sessionStorage.getItem("archiveSelected");
  const list = document.getElementById("archiveList");
  if (!list) return;
  list.innerHTML = data.items.length
    ? data.items.map(item => archiveListItemHtml(item, item.number === selected)).join("")
    : `<p class="muted" style="padding:16px">Ничего не найдено</p>`;
  document.getElementById("archiveCount").textContent = `${data.total} заявок`;
  if (selected && data.items.some(i => i.number === selected)) {
    selectArchiveRequest(selected);
  } else if (data.items.length && !document.getElementById("archiveDetail")?.querySelector(".archive-detail-title")) {
    selectArchiveRequest(data.items[0].number);
  }
}

async function exportArchiveExcel() {
  try {
    const params = new URLSearchParams();
    params.set("scope", "all");
    params.set("date_mode", "all");
    params.set("date_field", "created_at");
    const status = document.getElementById("archiveStatus")?.value;
    const dept = document.getElementById("archiveDept")?.value;
    if (status) params.set("status", status);
    if (dept) params.set("department_id", dept);
    await downloadBlob(`/api/requests/export.xlsx?${params}`, `wiretech-archive-${localDateValue(new Date())}.xlsx`);
    toast("Excel-файл сформирован", "success");
  } catch (err) {
    toast(err.message || "Не удалось выгрузить Excel", "error");
  }
}

async function renderArchive() {
  document.getElementById("pageTitle").textContent = "Архив заявок";
  const tab = sessionStorage.getItem("archiveTab") || "browse";
  if (!state.departments.length) state.departments = await api("/api/departments");

  document.getElementById("pageContent").innerHTML = `
    <div class="archive-page">
      <div class="archive-tabs tabs">
        <button type="button" class="tab${tab === "browse" ? " active" : ""}" onclick="sessionStorage.setItem('archiveTab','browse');renderRoute()">Все заявки</button>
        <button type="button" class="tab${tab === "feed" ? " active" : ""}" onclick="sessionStorage.setItem('archiveTab','feed');renderRoute()">Лента активности</button>
      </div>
      ${tab === "feed" ? `<div id="archiveFeedWrap" class="archive-feed-wrap"><p class="muted">Загрузка…</p></div>` : `
      <div class="archive-layout">
        <aside class="archive-sidebar card">
          <div class="archive-filters">
            <input id="archiveSearch" class="input" placeholder="Поиск по номеру или названию…" onkeydown="if(event.key==='Enter')loadArchiveList()" />
            <select id="archiveStatus" class="select" onchange="loadArchiveList()">
              <option value="">Все статусы</option>
              ${Object.entries(STATUS_LABELS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}
            </select>
            <select id="archiveDept" class="select" onchange="loadArchiveList()">
              <option value="">Все отделы</option>
              ${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}
            </select>
            <button type="button" class="btn btn-secondary btn-sm" onclick="loadArchiveList()">Найти</button>
            <button type="button" class="btn btn-primary btn-sm" onclick="exportArchiveExcel()">Excel</button>
          </div>
          <div class="archive-list-head"><span id="archiveCount">…</span></div>
          <div id="archiveList" class="archive-list"><p class="muted">Загрузка…</p></div>
        </aside>
        <main id="archiveDetail" class="archive-detail card">
          <p class="muted" style="padding:24px">Выберите заявку слева</p>
        </main>
      </div>`}
    </div>`;

  if (tab === "feed") {
    const feed = await api("/api/archive/feed");
    document.getElementById("archiveFeedWrap").innerHTML = feed.length
      ? `<div class="archive-feed-list">${feed.map(archiveFeedItemHtml).join("")}</div>`
      : `<div class="empty-state"><p>Активности пока нет</p></div>`;
  } else {
    await loadArchiveList();
  }
}

function kpiStatCell(label, value, tone) {
  return `<div class="kpi-stat${tone ? ` kpi-stat-${tone}` : ""}"><span class="kpi-stat-value">${value}</span><span class="kpi-stat-label">${label}</span></div>`;
}

function kpiEmployeeCard(emp) {
  const s = emp.stats;
  return `<article class="kpi-employee-card card" onclick="navigate('#kpi/${emp.id}')">
    <div class="kpi-employee-head">
      ${userAvatarHtml(emp, "md")}
      <div>
        <h3 class="kpi-employee-name">${esc(emp.display_name)}</h3>
        <p class="kpi-employee-meta">${esc(emp.department_name || "Без отдела")} · ${ROLE_LABELS[emp.role] || emp.role}</p>
      </div>
    </div>
    <div class="kpi-employee-stats">
      ${kpiStatCell("Активных", s.active, s.active ? "accent" : "")}
      ${kpiStatCell("Выполнено", s.completed, "success")}
      ${kpiStatCell("Просрочено", s.overdue_active, s.overdue_active ? "danger" : "")}
      ${kpiStatCell("Отклонено", s.rejected, s.rejected ? "warning" : "")}
    </div>
    <div class="kpi-employee-foot">
      <span>За период: ${s.completed_period} закрыто</span>
      ${s.on_time_pct != null ? `<span>В срок: ${s.on_time_pct}%</span>` : ""}
    </div>
  </article>`;
}

function kpiListItemHtml(item, selected) {
  return `<button type="button" class="archive-list-item${selected ? " is-selected" : ""}" data-number="${esc(item.number)}" onclick="selectKpiRequest('${item.number}')">
    <div class="archive-list-top">
      <span class="archive-list-number">${esc(item.number)}</span>
      ${badge(item.status)}
      ${item.overdue ? '<span class="flag-overdue">Просрочено</span>' : ""}
    </div>
    <div class="archive-list-title">${esc(item.title)}</div>
    <div class="archive-list-meta">
      ${esc(item.department_name || "—")} · ${esc(item.initiator_name || "—")}
      ${item.assignee_name ? ` → ${esc(item.assignee_name)}` : ""}
    </div>
    <div class="archive-list-stats">
      <span>${item.stages_count} этапов</span>
      <span>${item.comments_count} комм.</span>
      <span>${item.attachments_count} файлов</span>
    </div>
    <div class="archive-list-date">${formatArchiveDate(item.closed_at || item.updated_at)}</div>
  </button>`;
}

async function loadKpiList() {
  const dept = document.getElementById("kpiDeptFilter")?.value || "";
  const period = document.getElementById("kpiPeriod")?.value || "30";
  const params = new URLSearchParams({ period_days: period });
  if (dept) params.set("department_id", dept);
  const [summary, data] = await Promise.all([
    api(`/api/kpi/summary?period_days=${period}`),
    api(`/api/kpi/employees?${params}`),
  ]);
  window._kpiItems = data.items;
  const summaryEl = document.getElementById("kpiSummary");
  if (summaryEl) {
    summaryEl.innerHTML = `
      ${kpiStatCell("Сотрудников", summary.employees_count)}
      ${kpiStatCell("Активных задач", summary.total_active, "accent")}
      ${kpiStatCell("Выполнено всего", summary.total_completed, "success")}
      ${kpiStatCell("Просрочено сейчас", summary.total_overdue, summary.total_overdue ? "danger" : "")}
      ${kpiStatCell(`Закрыто за ${summary.period_days} дн.`, summary.completed_period)}`;
  }
  const grid = document.getElementById("kpiGrid");
  if (grid) {
    grid.innerHTML = data.items.length
      ? data.items.map(kpiEmployeeCard).join("")
      : `<div class="empty-state"><p>Нет сотрудников для отображения</p></div>`;
  }
}

async function renderKpi() {
  document.getElementById("pageTitle").textContent = "KPI сотрудников";
  if (!state.departments.length) state.departments = await api("/api/departments");
  document.getElementById("pageContent").innerHTML = `
    <div class="kpi-page">
      <div class="kpi-toolbar card">
        <div id="kpiSummary" class="kpi-summary-row">Загрузка…</div>
        <div class="kpi-filters">
          <select id="kpiPeriod" class="select" onchange="loadKpiList()">
            <option value="7">7 дней</option>
            <option value="30" selected>30 дней</option>
            <option value="90">90 дней</option>
            <option value="365">Год</option>
          </select>
          <select id="kpiDeptFilter" class="select" onchange="loadKpiList()">
            <option value="">Все отделы</option>
            ${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}
          </select>
        </div>
      </div>
      <div id="kpiGrid" class="kpi-grid"><p class="muted">Загрузка…</p></div>
    </div>`;
  await loadKpiList();
}

async function loadKpiEmployeeRequests(userId) {
  const filter = sessionStorage.getItem("kpiFilter") || "completed";
  const q = document.getElementById("kpiSearch")?.value.trim() || "";
  const params = new URLSearchParams({ filter });
  if (q) params.set("q", q);
  const data = await api(`/api/kpi/employees/${userId}/requests?${params}`);
  window._kpiRequestItems = data.items;
  const selected = sessionStorage.getItem("kpiSelected");
  const list = document.getElementById("kpiList");
  if (!list) return;
  list.innerHTML = data.items.length
    ? data.items.map(item => kpiListItemHtml(item, item.number === selected)).join("")
    : `<p class="muted" style="padding:16px">Задач не найдено</p>`;
  document.getElementById("kpiCount").textContent = `${data.total} заявок`;
  if (selected && data.items.some(i => i.number === selected)) {
    selectKpiRequest(selected);
  } else if (data.items.length && !document.getElementById("kpiDetail")?.querySelector(".archive-detail-title")) {
    selectKpiRequest(data.items[0].number);
  }
}

async function renderKpiEmployee(userId) {
  const period = sessionStorage.getItem("kpiEmployeePeriod") || "30";
  const filter = sessionStorage.getItem("kpiFilter") || "completed";
  const data = await api(`/api/kpi/employees/${userId}?period_days=${period}`);
  const e = data.employee;
  const s = data.stats;
  document.getElementById("pageTitle").textContent = `KPI · ${e.display_name}`;

  const filters = [
    ["completed", "Выполненные"],
    ["active", "Активные"],
    ["overdue", "Просроченные"],
    ["rejected", "Отклонённые"],
    ["initiated", "Инициированные"],
    ["all", "Все"],
  ];

  document.getElementById("pageContent").innerHTML = `
    <div class="kpi-detail-page">
      <button type="button" class="btn btn-secondary btn-sm kpi-back" onclick="navigate('#kpi')">← Все сотрудники</button>
      <div class="kpi-detail-head card">
        <div class="kpi-employee-head">
          ${userAvatarHtml(e, "lg")}
          <div>
            <h2 class="kpi-detail-name">${esc(e.display_name)}</h2>
            <p class="kpi-employee-meta">${esc(e.department_name || "Без отдела")} · ${ROLE_LABELS[e.role] || e.role} · ${esc(e.login)}</p>
          </div>
        </div>
        <div class="kpi-detail-stats">
          ${kpiStatCell("Активных", s.active, s.active ? "accent" : "")}
          ${kpiStatCell("Выполнено", s.completed, "success")}
          ${kpiStatCell("Просрочено", s.overdue_active, s.overdue_active ? "danger" : "")}
          ${kpiStatCell("Всего назначено", s.total_assigned)}
          ${kpiStatCell("Инициировал", s.initiated)}
          ${kpiStatCell("Отклонено", s.rejected, s.rejected ? "warning" : "")}
          ${s.avg_close_hours != null ? kpiStatCell("Ср. время, ч", s.avg_close_hours) : ""}
          ${s.on_time_pct != null ? kpiStatCell("В срок", `${s.on_time_pct}%`, "success") : ""}
          ${kpiStatCell(`За ${data.period_days} дн.`, s.completed_period)}
        </div>
        ${Object.keys(data.status_breakdown).length ? `
        <div class="kpi-breakdown">
          <span class="kpi-breakdown-label">По статусам:</span>
          ${Object.entries(data.status_breakdown).map(([st, n]) =>
            `<span class="kpi-breakdown-chip">${STATUS_LABELS[st] || st}: ${n}</span>`
          ).join("")}
        </div>` : ""}
      </div>
      <div class="archive-layout kpi-requests-layout">
        <aside class="archive-sidebar card">
          <div class="kpi-request-tabs tabs">
            ${filters.map(([k, l]) =>
              `<button type="button" class="tab${filter === k ? " active" : ""}" onclick="sessionStorage.setItem('kpiFilter','${k}');sessionStorage.removeItem('kpiSelected');renderRoute()">${l}</button>`
            ).join("")}
          </div>
          <div class="archive-filters">
            <input id="kpiSearch" class="input" placeholder="Поиск…" onkeydown="if(event.key==='Enter')loadKpiEmployeeRequests('${userId}')" />
            <button type="button" class="btn btn-secondary btn-sm" onclick="loadKpiEmployeeRequests('${userId}')">Найти</button>
          </div>
          <div class="archive-list-head"><span id="kpiCount">…</span></div>
          <div id="kpiList" class="archive-list"><p class="muted">Загрузка…</p></div>
        </aside>
        <main id="kpiDetail" class="archive-detail card">
          <p class="muted" style="padding:24px">Выберите заявку слева</p>
        </main>
      </div>
    </div>`;
  await loadKpiEmployeeRequests(userId);
}

async function renderChat() {
  document.getElementById("pageTitle").textContent = "Сообщения";
  const channels = await api("/api/chats/channels");
  window._chatChannels = channels;
  document.getElementById("pageContent").innerHTML = `
    <div class="chat-layout">
      <div class="card chat-channels">
        <h3 class="card-title">Каналы</h3>
        <button type="button" class="btn btn-secondary btn-sm btn-block" onclick="openDmModal()">+ Личное сообщение</button>
        <div style="margin-top:10px">${channels.map(c => `<button type="button" class="channel-btn" data-channel="${c.id}" onclick="openChat('${c.id}',this.dataset.name)" data-name="${esc(c.name)}">${esc(c.name)}<span class="channel-unread hidden" data-unread="${c.id}"></span></button>`).join("") || '<p class="muted">Нет каналов</p>'}</div>
      </div>
      <div class="chat-panel">
        <div id="chatTitle" class="chat-head">Выберите канал <span id="chatStatus" class="chat-status offline">не подключено</span></div>
        <div id="chatMessages" class="chat-messages"></div>
        <div class="chat-compose">
          <textarea id="chatInput" class="input" rows="1" placeholder="Сообщение… (Enter — отправить, Shift+Enter — новая строка)" disabled></textarea>
          <button id="chatSend" type="button" class="btn btn-primary btn-sm" onclick="sendChat()" disabled>Отправить</button>
        </div>
      </div>
    </div>`;
  document.getElementById("chatInput").addEventListener("keydown", e => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendChat(); }
  });
}

async function openChat(channelId, name) {
  document.getElementById("chatTitle").textContent = name;
  document.getElementById("chatInput").disabled = false;
  document.getElementById("chatSend").disabled = false;
  window._activeChat = channelId;
  const msgs = await api(`/api/chats/channels/${channelId}/messages?limit=50`);
  const box = document.getElementById("chatMessages");
  window._chatOffset = msgs.length;
  box.innerHTML = `${msgs.map(chatMessageHtml).join("")}${msgs.length === 50 ? '<button class="btn btn-secondary btn-sm load-older" onclick="loadOlderChat()">Загрузить ещё</button>' : ""}`;
  box.scrollTop = box.scrollHeight;
  if (chatSocket) { chatSocket.onclose = null; chatSocket.close(); }
  connectChatSocket(channelId);
  document.querySelectorAll(".channel-btn").forEach(x => x.classList.toggle("active", x.dataset.channel === channelId));
  sessionStorage.setItem("lastChatChannel", channelId);
}

function connectChatSocket(channelId) {
  clearTimeout(chatReconnectTimer);
  const proto = location.protocol === "https:" ? "wss" : "ws";
  chatSocket = new WebSocket(`${proto}://${location.host}/ws/chat/${channelId}`);
  setChatStatus("Подключение…", false);
  chatSocket.onopen = () => { chatReconnectAttempt = 0; setChatStatus("онлайн", true); };
  chatSocket.onmessage = (ev) => {
    const payload = JSON.parse(ev.data);
    if (payload.type === "message") appendChatMessage(payload.data);
  };
  chatSocket.onerror = () => setChatStatus("ошибка соединения", false);
  chatSocket.onclose = () => {
    if (window._activeChat !== channelId || !document.getElementById("chatMessages")) return;
    setChatStatus("переподключение…", false);
    const delay = Math.min(30000, 1000 * (2 ** chatReconnectAttempt++));
    chatReconnectTimer = setTimeout(() => connectChatSocket(channelId), delay);
  };
}

async function sendChat() {
  const body = document.getElementById("chatInput").value.trim();
  if (!body || !window._activeChat) return;
  if (chatSocket && chatSocket.readyState === WebSocket.OPEN) {
    chatSocket.send(JSON.stringify({ body }));
  } else {
    await api(`/api/chats/channels/${window._activeChat}/messages`, { method: "POST", body: JSON.stringify({ body }) });
    openChat(window._activeChat, document.getElementById("chatTitle").textContent);
  }
  document.getElementById("chatInput").value = "";
}

async function renderProfile() {
  document.getElementById("pageTitle").textContent = "Мой профиль";
  const p = await api("/api/profile/me");
  currentUser = p;
  renderSidebarUser();
  document.getElementById("pageContent").innerHTML = `
    <div class="profile-page card max-w-form">
      <div class="profile-edit-head">
        <div class="profile-avatar-upload">
          ${userAvatarHtml(p, "xl")}
          <label class="btn btn-secondary btn-sm profile-avatar-btn">
            Загрузить фото
            <input type="file" accept="image/jpeg,image/png,image/webp,image/gif" hidden onchange="uploadAvatar(this)" />
          </label>
        </div>
        <p class="muted profile-avatar-hint">JPEG, PNG, WebP или GIF, до 5 МБ</p>
      </div>
      <form id="profileForm" class="form-stack" onsubmit="saveProfile(event)">
        <label class="field">
          <span>ФИО</span>
          <input id="profileName" class="input" value="${esc(p.display_name)}" required maxlength="128" />
        </label>
        <label class="field">
          <span>Должность</span>
          <input id="profileTitle" class="input" value="${esc(p.job_title || "")}" maxlength="128" placeholder="Например: Инженер ОТК" />
        </label>
        <label class="field">
          <span>О себе</span>
          <textarea id="profileBio" class="textarea" rows="4" maxlength="2000" placeholder="Кратко о себе и зоне ответственности">${esc(p.bio || "")}</textarea>
        </label>
        <button type="submit" class="btn btn-primary">Сохранить</button>
      </form>
      <div class="profile-password-section">
        <h3 class="card-title">Смена пароля</h3>
        <form id="profilePasswordForm" class="form-stack" onsubmit="saveProfilePassword(event)">
          <label class="field">
            <span>Текущий пароль</span>
            <input id="profileCurrentPassword" type="password" class="input" autocomplete="current-password" required />
          </label>
          <label class="field">
            <span>Новый пароль</span>
            <input id="profileNewPassword" type="password" class="input" autocomplete="new-password" minlength="8" required />
            <span class="field-hint">Минимум 8 символов, буквы и цифры</span>
          </label>
          <label class="field">
            <span>Повторите новый пароль</span>
            <input id="profileConfirmPassword" type="password" class="input" autocomplete="new-password" minlength="8" required />
          </label>
          <button type="submit" class="btn btn-secondary">Сменить пароль</button>
        </form>
      </div>
    </div>`;
}

async function uploadAvatar(input) {
  const file = input.files?.[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await fetch("/api/profile/avatar", {
      method: "POST",
      credentials: "same-origin",
      headers: authHeaders(),
      body: fd,
    });
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = null; }
    if (!res.ok) throw new Error((data && data.detail) || text || res.statusText);
    currentUser = data;
    renderSidebarUser();
    renderRoute();
  } catch (err) {
    toast(err.message || "Не удалось загрузить аватар", "error");
  }
  input.value = "";
}

async function saveProfile(e) {
  e.preventDefault();
  const body = {
    display_name: document.getElementById("profileName").value.trim(),
    job_title: document.getElementById("profileTitle").value.trim(),
    bio: document.getElementById("profileBio").value.trim(),
  };
  try {
    currentUser = await api("/api/profile/me", { method: "PATCH", body: JSON.stringify(body) });
    renderSidebarUser();
    toast("Профиль сохранён", "success");
    renderRoute();
  } catch (err) {
    toast(err.message || "Не удалось сохранить профиль", "error");
  }
}

async function saveProfilePassword(e) {
  e.preventDefault();
  const currentPassword = document.getElementById("profileCurrentPassword").value;
  const newPassword = document.getElementById("profileNewPassword").value;
  const confirmPassword = document.getElementById("profileConfirmPassword").value;
  if (newPassword !== confirmPassword) {
    toast("Новый пароль и подтверждение не совпадают", "error");
    return;
  }
  try {
    await api("/api/profile/change-password", {
      method: "POST",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    document.getElementById("profilePasswordForm").reset();
    toast("Пароль успешно изменён", "success");
  } catch (err) {
    toast(err.message || "Не удалось сменить пароль", "error");
  }
}

async function renderAdminUsers() {
  if (!requireAdminClient()) return;
  document.getElementById("pageTitle").textContent = "Пользователи";
  const users = await api("/api/users");
  state.users = users;
  if (!state.departments.length) state.departments = await api("/api/departments");
  document.getElementById("pageContent").innerHTML = `
    <div class="card-grid card-grid-2">
      <div class="card">
        <h3 class="card-title">Сотрудники (${users.length})</h3>
        ${users.map(u => `<div class="list-row"><span><strong>${esc(u.display_name)}</strong><br><span class="list-muted">${esc(u.login)} · ${esc(ROLE_LABELS[u.role] || u.role)} · ${esc(u.department?.name || state.departments.find(d => d.id === u.department_id)?.name || "без отдела")}${u.is_active ? "" : " · отключён"}</span></span><span class="admin-actions"><button class="btn btn-secondary btn-sm" onclick="openEditUser('${u.id}')">Изменить</button>${u.is_active ? `<button class="btn btn-danger btn-sm" onclick="deactivateUser('${u.id}')">Отключить</button>` : `<button class="btn btn-success btn-sm" onclick="reactivateUser('${u.id}')">Включить</button>`}</span></div>`).join("")}
      </div>
      <div class="card">
        <h3 class="card-title">Добавить пользователя</h3>
        <form id="createUserForm" class="form-stack">
          <label class="field"><span>Логин</span><input id="cuLogin" class="input" required /></label>
          <label class="field"><span>Пароль</span><input id="cuPass" type="password" class="input" required /></label>
          <label class="field"><span>Имя</span><input id="cuName" class="input" /></label>
          <label class="field"><span>Роль</span>
            <select id="cuRole" class="select">
              <option value="employee">Сотрудник</option>
              <option value="head">Начальник отдела</option>
              <option value="management">Руководство</option>
              <option value="admin">Администратор</option>
            </select>
          </label>
          <label class="field"><span>Отдел</span>
            <select id="cuDept" class="select">
              <option value="">— не указан —</option>
              ${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}
            </select>
          </label>
          <button type="submit" class="btn btn-primary">Создать</button>
        </form>
      </div>
    </div>`;
  document.getElementById("createUserForm").onsubmit = async (e) => {
    e.preventDefault();
    try { await api("/api/users", { method: "POST", body: JSON.stringify({
      login: document.getElementById("cuLogin").value,
      password: document.getElementById("cuPass").value,
      display_name: document.getElementById("cuName").value,
      role: document.getElementById("cuRole").value,
      department_id: document.getElementById("cuDept").value || null,
    })}); toast("Пользователь создан", "success"); renderRoute(); }
    catch (err) { toast(err.message, "error"); }
  };
}

async function renderAdminTypes() {
  document.getElementById("pageTitle").textContent = "Типы заявок";
  if (!state.departments.length) state.departments = await api("/api/departments");
  const types = await api("/api/request-types/all");
  window._adminRequestTypes = types;
  const active = types.filter(t => t.is_active);
  const inactive = types.filter(t => !t.is_active);
  document.getElementById("pageContent").innerHTML = `
    <div class="card-grid card-grid-2 admin-types-grid">
      <div class="card">
        <div class="admin-types-head">
          <h3 class="card-title">Типы заявок (${types.length})</h3>
          <span class="list-muted">${active.length} активных</span>
        </div>
        <div class="admin-type-list">
          ${types.length ? types.map(adminTypeRowHtml).join("") : '<p class="muted">Типов пока нет</p>'}
        </div>
        ${inactive.length ? `<p class="admin-types-hint muted">Отключённые типы не показываются при создании новой заявки, но остаются в старых заявках.</p>` : ""}
      </div>
      <div class="card">
        <h3 class="card-title">Добавить тип</h3>
        <form id="createTypeForm" class="form-stack">
          <label class="field">
            <span>Код</span>
            <input id="rtCode" class="input" placeholder="purchase" required pattern="[a-zA-Z0-9_\\-]+" title="Латиница, цифры, _" />
            <span class="field-hint">Латиница, без пробелов. Например: purchase, payment</span>
          </label>
          <label class="field">
            <span>Название</span>
            <input id="rtName" class="input" placeholder="Закуп оборудования" required />
          </label>
          <label class="field">
            <span>Отдел по умолчанию</span>
            <select id="rtDept" class="select">
              <option value="">— не указан —</option>
              ${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}
            </select>
          </label>
          <label class="field">
            <span>SLA по умолчанию (часов)</span>
            <input id="rtSla" type="number" class="input" value="8" min="1" max="720" required />
          </label>
          <div><div class="section-head"><strong>Дополнительные поля</strong><button type="button" class="btn btn-secondary btn-sm" onclick="addSchemaField('createSchemaBuilder')">+ Поле</button></div><div id="createSchemaBuilder" class="schema-builder"></div></div>
          <button type="submit" class="btn btn-primary">Создать тип</button>
        </form>
      </div>
    </div>`;
  document.getElementById("createTypeForm").onsubmit = createRequestType;
}

function adminTypeRowHtml(t) {
  return `<div class="admin-type-row${t.is_active ? "" : " admin-type-inactive"}">
    <div class="admin-type-main">
      <div class="admin-type-top">
        <strong class="admin-type-name">${esc(t.name)}</strong>
        ${t.is_active ? '<span class="badge badge-completed">Активен</span>' : '<span class="badge badge-rejected">Отключён</span>'}
      </div>
      <div class="admin-type-meta">
        <code>${esc(t.code)}</code>
        · SLA ${t.default_sla_hours} ч
        ${t.target_department_name ? ` · ${esc(t.target_department_name)}` : ""}
      </div>
    </div>
    <div class="admin-type-actions">
      <button type="button" class="btn btn-secondary btn-sm" onclick="openEditRequestType('${t.id}')">Изменить</button>
      ${t.is_active
        ? `<button type="button" class="btn btn-danger btn-sm" onclick="deactivateRequestType('${t.id}')">Отключить</button>`
        : `<button type="button" class="btn btn-success btn-sm" onclick="activateRequestType('${t.id}')">Включить</button>`}
    </div>
  </div>`;
}

async function createRequestType(e) {
  e.preventDefault();
  const dept = document.getElementById("rtDept").value;
  const body = {
    code: document.getElementById("rtCode").value.trim(),
    name: document.getElementById("rtName").value.trim(),
    default_sla_hours: Number(document.getElementById("rtSla").value) || 8,
    target_department_id: dept || null,
    form_schema_json: collectSchemaBuilder("createSchemaBuilder"),
  };
  try {
    await api("/api/request-types", { method: "POST", body: JSON.stringify(body) });
    state.requestTypes = [];
    renderRoute();
  } catch (err) {
    toast(err.message || "Не удалось создать тип", "error");
  }
}

function openEditRequestType(id) {
  const t = (window._adminRequestTypes || []).find(x => x.id === id);
  if (!t) return;
  openModal(
    "Редактировать тип заявки",
    `<form id="editTypeForm" class="form-stack">
      <label class="field">
        <span>Код</span>
        <input class="input" value="${esc(t.code)}" disabled />
        <span class="field-hint">Код нельзя изменить</span>
      </label>
      <label class="field">
        <span>Название</span>
        <input id="editRtName" class="input" value="${esc(t.name)}" required />
      </label>
      <label class="field">
        <span>Отдел по умолчанию</span>
        <select id="editRtDept" class="select">
          <option value="">— не указан —</option>
          ${state.departments.map(d => `<option value="${d.id}"${d.id === t.target_department_id ? " selected" : ""}>${esc(d.name)}</option>`).join("")}
        </select>
      </label>
      <label class="field">
        <span>SLA по умолчанию (часов)</span>
        <input id="editRtSla" type="number" class="input" value="${t.default_sla_hours}" min="1" max="720" required />
      </label>
      <label class="checkbox-label">
        <input type="checkbox" id="editRtActive" ${t.is_active ? "checked" : ""} /> Активен (доступен при создании заявки)
      </label>
      <div><div class="section-head"><strong>Дополнительные поля</strong><button type="button" class="btn btn-secondary btn-sm" onclick="addSchemaField('editSchemaBuilder')">+ Поле</button></div><div id="editSchemaBuilder" class="schema-builder">${schemaBuilderHtml(t.form_schema_json?.fields || [])}</div></div>
    </form>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveRequestTypeEdit('${t.id}')">Сохранить</button>`
  );
}

async function saveRequestTypeEdit(id) {
  const dept = document.getElementById("editRtDept").value;
  const body = {
    name: document.getElementById("editRtName").value.trim(),
    default_sla_hours: Number(document.getElementById("editRtSla").value) || 8,
    target_department_id: dept || null,
    is_active: document.getElementById("editRtActive").checked,
    form_schema_json: collectSchemaBuilder("editSchemaBuilder"),
  };
  try {
    await api(`/api/request-types/${id}`, { method: "PATCH", body: JSON.stringify(body) });
    state.requestTypes = [];
    closeModal();
    renderRoute();
  } catch (err) {
    toast(err.message || "Не удалось сохранить", "error");
  }
}

async function deactivateRequestType(id) {
  const t = (window._adminRequestTypes || []).find(x => x.id === id);
  if (!await confirmModal(`Отключить тип «${t?.name || ""}»? Он исчезнет из списка при создании новых заявок.`, "Отключение типа", true)) return;
  try {
    await api(`/api/request-types/${id}`, { method: "DELETE" });
    state.requestTypes = [];
    renderRoute();
  } catch (err) {
    toast(err.message || "Не удалось отключить", "error");
  }
}

async function activateRequestType(id) {
  try {
    await api(`/api/request-types/${id}`, { method: "PATCH", body: JSON.stringify({ is_active: true }) });
    state.requestTypes = [];
    renderRoute();
  } catch (err) {
    toast(err.message || "Не удалось включить", "error");
  }
}

async function renderAdminAudit() {
  document.getElementById("pageTitle").textContent = "Журнал аудита";
  document.getElementById("pageContent").innerHTML = `
    <form id="auditFilters" class="toolbar" onsubmit="loadAuditRows(event)">
      <input id="auditFrom" class="input" type="datetime-local" aria-label="С даты" />
      <input id="auditTo" class="input" type="datetime-local" aria-label="По дату" />
      <input id="auditActor" class="input" placeholder="Логин" />
      <input id="auditAction" class="input" placeholder="Действие" />
      <input id="auditEntity" class="input" placeholder="ID объекта" />
      <button class="btn btn-primary" type="submit">Применить</button>
      <button class="btn btn-secondary" type="button" onclick="exportAuditCsv()">CSV</button>
    </form>
    <div class="table-wrap">
      <table class="data-table">
        <thead><tr><th>Время</th><th>Пользователь</th><th>Действие</th><th>Объект</th></tr></thead>
        <tbody id="auditRows"><tr><td colspan="4">Загрузка…</td></tr></tbody>
      </table>
    </div>`;
  await loadAuditRows();
}

const PLANNER_COLORS = {
  blue: "Синий",
  green: "Зелёный",
  amber: "Янтарный",
  rose: "Розовый",
  slate: "Серый",
};
const PLANNER_PRIORITIES = {
  low: "Низкий",
  normal: "Обычный",
  high: "Высокий",
  urgent: "Срочный",
};
const PLANNER_RECURRENCES = {
  none: "Без повтора",
  daily: "Ежедневно",
  weekdays: "По будням",
  weekly: "Еженедельно",
  monthly: "Ежемесячно",
};
const PLANNER_VIEWS = {
  inbox: "Входящие",
  today: "Сегодня",
  upcoming: "Предстоящие",
  nodate: "Без срока",
  notes: "Заметки",
  done: "Выполненные",
  all: "Все",
};

function plannerDueLabel(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const day = new Date(d);
  day.setHours(0, 0, 0, 0);
  const diff = Math.round((day - today) / 86400000);
  const time = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  if (diff === 0) return `Сегодня · ${time}`;
  if (diff === 1) return `Завтра · ${time}`;
  if (diff === -1) return `Вчера · ${time}`;
  if (diff < 0) return `Просрочено · ${formatDueDate(iso).replace("до ", "")}`;
  return formatDueDate(iso).replace("до ", "");
}

function plannerGroupKey(item) {
  if (item.is_pinned) return "pinned";
  if (item.kind === "note" && !item.due_at) return "notes";
  if (item.is_done) return "done";
  if (!item.due_at) return "nodate";
  const d = new Date(item.due_at);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const day = new Date(d);
  day.setHours(0, 0, 0, 0);
  const diff = Math.round((day - today) / 86400000);
  if (diff < 0) return "overdue";
  if (diff === 0) return "today";
  if (diff === 1) return "tomorrow";
  return "later";
}

const PLANNER_GROUPS = {
  pinned: "Закреплённые",
  overdue: "Просрочено",
  today: "Сегодня",
  tomorrow: "Завтра",
  later: "Позже",
  nodate: "Без срока",
  notes: "Заметки",
  done: "Выполнено",
};

function plannerViewKey() {
  return sessionStorage.getItem("plannerView") || "inbox";
}

function plannerQueryParams() {
  const params = new URLSearchParams();
  const view = plannerViewKey();
  params.set("view", view === "category" ? "category" : view);
  if (view === "category") {
    const categoryId = sessionStorage.getItem("plannerCategoryId");
    if (categoryId) params.set("category_id", categoryId);
  }
  const q = sessionStorage.getItem("plannerSearch") || "";
  const priority = sessionStorage.getItem("plannerPriority") || "";
  if (q) params.set("q", q);
  if (priority) params.set("priority", priority);
  return params;
}

function plannerPriorityBadge(priority) {
  if (!priority || priority === "normal") return "";
  return `<span class="planner-priority planner-priority-${priority}">${PLANNER_PRIORITIES[priority] || priority}</span>`;
}

function plannerItemHtml(item) {
  const isNote = item.kind === "note";
  const dueCls = item.due_at && !item.is_done ? dueClass(item.due_at, plannerGroupKey(item) === "overdue") : "";
  const subtasks = item.subtasks_total
    ? `<span class="planner-tag">Подзадачи ${item.subtasks_done}/${item.subtasks_total}</span>`
    : "";
  return `<article class="planner-item planner-color-${item.color}${item.is_done ? " is-done" : ""}${item.is_pinned ? " is-pinned" : ""}" data-id="${item.id}">
    <div class="planner-item-main">
      ${isNote
        ? `<span class="planner-note-icon" title="Заметка">N</span>`
        : `<button type="button" class="planner-check${item.is_done ? " checked" : ""}" onclick="event.stopPropagation();togglePlannerItem('${item.id}')" aria-label="Выполнено"></button>`}
      <div class="planner-item-body" onclick="openPlannerEdit('${item.id}')">
        <div class="planner-item-title-row">
          <div class="planner-item-title">${esc(item.title)}</div>
          ${plannerPriorityBadge(item.priority)}
        </div>
        ${item.content ? `<div class="planner-item-preview">${esc(item.content.slice(0, 140))}${item.content.length > 140 ? "…" : ""}</div>` : ""}
        <div class="planner-item-meta">
          ${item.due_at ? `<span class="planner-due ${dueCls}">${plannerDueLabel(item.due_at)}</span>` : ""}
          ${item.category_name ? `<span class="planner-tag planner-category-tag">${esc(item.category_name)}</span>` : ""}
          ${item.recurrence && item.recurrence !== "none" ? `<span class="planner-tag">↻ ${PLANNER_RECURRENCES[item.recurrence] || item.recurrence}</span>` : ""}
          ${item.reminder_at ? `<span class="planner-tag">🔔 ${plannerDueLabel(item.reminder_at)}</span>` : ""}
          ${subtasks}
          ${isNote ? '<span class="planner-tag">Заметка</span>' : '<span class="planner-tag">Задача</span>'}
        </div>
      </div>
      <div class="planner-item-actions">
        <button type="button" class="planner-icon-btn" title="Сегодня" onclick="event.stopPropagation();quickPlannerDue('${item.id}','today')">Сег</button>
        <button type="button" class="planner-icon-btn" title="Завтра" onclick="event.stopPropagation();quickPlannerDue('${item.id}','tomorrow')">Зав</button>
        <button type="button" class="planner-icon-btn${item.is_pinned ? " active" : ""}" title="${item.is_pinned ? "Открепить" : "Закрепить"}" onclick="event.stopPropagation();pinPlannerItem('${item.id}', ${!item.is_pinned})">Pin</button>
        <button type="button" class="planner-icon-btn planner-delete" title="Удалить" onclick="event.stopPropagation();deletePlannerItem('${item.id}')">×</button>
      </div>
    </div>
  </article>`;
}

function plannerNavItem(view, label, count) {
  const active = plannerViewKey() === view ? " active" : "";
  return `<button type="button" class="planner-nav-item${active}" onclick="setPlannerView('${view}')">${esc(label)}${count != null ? ` <span class="planner-nav-count">${count}</span>` : ""}</button>`;
}

function setPlannerView(view, categoryId = "") {
  sessionStorage.setItem("plannerView", view);
  if (categoryId) sessionStorage.setItem("plannerCategoryId", categoryId);
  renderRoute();
}

async function renderPlanner() {
  document.getElementById("pageTitle").textContent = "Мои задачи";
  const view = plannerViewKey();
  document.getElementById("pageContent").innerHTML = `
    <div class="planner-page planner-page-v2">
      <div class="planner-hero card">
        <div class="planner-hero-text">
          <h2 class="planner-hero-title">Личный планировщик</h2>
          <p class="planner-hero-sub">Приватные задачи, заметки, напоминания и повторы</p>
        </div>
        <form id="plannerQuickForm" class="planner-quick-form" onsubmit="submitPlannerQuick(event)">
          <div class="planner-quick-row">
            <input id="plannerQuickTitle" class="input planner-quick-input" placeholder="Быстро добавить задачу…" required />
            <select id="plannerQuickPriority" class="select planner-quick-priority">
              ${Object.entries(PLANNER_PRIORITIES).map(([k, v]) => `<option value="${k}"${k === "normal" ? " selected" : ""}>${v}</option>`).join("")}
            </select>
            <input id="plannerQuickDue" type="datetime-local" class="input planner-quick-date" title="Срок" />
            <select id="plannerQuickKind" class="select planner-quick-kind">
              <option value="task">Задача</option>
              <option value="note">Заметка</option>
            </select>
            <button type="submit" class="btn btn-primary">Добавить</button>
          </div>
        </form>
      </div>
      <div class="planner-layout">
        <aside id="plannerSidebar" class="planner-sidebar card">
          <div class="planner-sidebar-head">
            <strong>Представления</strong>
            <button type="button" class="btn btn-secondary btn-sm" onclick="openPlannerCategoryModal()">+ Категория</button>
          </div>
          <div id="plannerNav" class="planner-nav"><p class="muted">Загрузка…</p></div>
        </aside>
        <section class="planner-main">
          <div class="planner-toolbar card">
            <div class="planner-filters">
              <input id="plannerSearch" class="input" placeholder="Поиск…" value="${esc(sessionStorage.getItem("plannerSearch") || "")}" onkeydown="if(event.key==='Enter')applyPlannerFilters()" />
              <select id="plannerPriorityFilter" class="select">
                <option value="">Все приоритеты</option>
                ${Object.entries(PLANNER_PRIORITIES).map(([k, v]) => `<option value="${k}"${sessionStorage.getItem("plannerPriority") === k ? " selected" : ""}>${v}</option>`).join("")}
              </select>
              <button type="button" class="btn btn-secondary btn-sm" onclick="applyPlannerFilters()">Применить</button>
            </div>
            <div id="plannerStats" class="planner-stats muted">Загрузка…</div>
          </div>
          <div id="plannerList" class="planner-list card"><p class="muted" style="padding:20px">Загрузка…</p></div>
        </section>
      </div>
    </div>`;

  const [items, summary, categories] = await Promise.all([
    api(`/api/planner?${plannerQueryParams()}`),
    api("/api/planner/summary"),
    api("/api/planner/categories"),
  ]);
  window._plannerItems = items;
  window._plannerCategories = categories;

  document.getElementById("plannerNav").innerHTML = `
    ${plannerNavItem("inbox", "Входящие", summary.inbox)}
    ${plannerNavItem("today", "Сегодня", summary.today)}
    ${plannerNavItem("upcoming", "Предстоящие")}
    ${plannerNavItem("nodate", "Без срока")}
    ${plannerNavItem("notes", "Заметки", summary.notes)}
    ${plannerNavItem("done", "Выполненные", summary.done)}
    ${plannerNavItem("all", "Все")}
    ${categories.length ? `<div class="planner-nav-section">Категории</div>${categories.map(c => `<button type="button" class="planner-nav-item${view === "category" && sessionStorage.getItem("plannerCategoryId") === c.id ? " active" : ""}" onclick="setPlannerView('category','${c.id}')"><span class="planner-category-dot planner-color-${c.color}"></span>${esc(c.name)}</button>`).join("")}` : ""}`;

  const viewLabel = view === "category"
    ? categories.find(c => c.id === sessionStorage.getItem("plannerCategoryId"))?.name || "Категория"
    : PLANNER_VIEWS[view] || "Задачи";
  document.getElementById("plannerStats").textContent =
    `${viewLabel} · ${items.length} записей · ${summary.inbox} активных · ${summary.overdue} просрочено`;

  if (!items.length) {
    document.getElementById("plannerList").innerHTML =
      `<div class="empty-state planner-empty"><p>${view === "done" ? "Пока нет выполненных задач" : "Пока пусто — добавьте первую запись выше"}</p></div>`;
  } else {
    const groups = {};
    items.forEach(item => {
      const key = view === "done" ? "done" : plannerGroupKey(item);
      (groups[key] ||= []).push(item);
    });
    const order = ["pinned", "overdue", "today", "tomorrow", "later", "nodate", "notes", "done"];
    document.getElementById("plannerList").innerHTML = order
      .filter(k => groups[k]?.length)
      .map(k => `
        <section class="planner-section">
          <h3 class="planner-section-title">${PLANNER_GROUPS[k]}</h3>
          <div class="planner-section-items">${groups[k].map(plannerItemHtml).join("")}</div>
        </section>`)
      .join("");
  }

  const openId = sessionStorage.getItem("plannerOpenTask");
  if (openId) {
    sessionStorage.removeItem("plannerOpenTask");
    openPlannerEdit(openId);
  }
}

function applyPlannerFilters() {
  sessionStorage.setItem("plannerSearch", document.getElementById("plannerSearch")?.value.trim() || "");
  sessionStorage.setItem("plannerPriority", document.getElementById("plannerPriorityFilter")?.value || "");
  renderRoute();
}

async function submitPlannerQuick(e) {
  e.preventDefault();
  const title = document.getElementById("plannerQuickTitle").value.trim();
  if (!title) return;
  const kind = document.getElementById("plannerQuickKind").value;
  const dueRaw = document.getElementById("plannerQuickDue").value;
  const body = {
    title,
    kind,
    priority: document.getElementById("plannerQuickPriority").value,
  };
  if (dueRaw && kind === "task") body.due_at = fromDateTimeLocal(dueRaw);
  await api("/api/planner", { method: "POST", body: JSON.stringify(body) });
  renderRoute();
}

async function togglePlannerItem(id) {
  const result = await api(`/api/planner/${id}/toggle`, { method: "POST" });
  if (result.recurrence && result.recurrence !== "none" && !result.is_done) {
    toast("Повторяющаяся задача перенесена на следующий срок", "success");
  }
  renderRoute();
}

async function pinPlannerItem(id, pinned) {
  await api(`/api/planner/${id}`, { method: "PATCH", body: JSON.stringify({ is_pinned: pinned }) });
  renderRoute();
}

async function quickPlannerDue(id, preset) {
  const now = new Date();
  let due = new Date(now);
  if (preset === "today") due.setHours(18, 0, 0, 0);
  if (preset === "tomorrow") { due.setDate(due.getDate() + 1); due.setHours(18, 0, 0, 0); }
  if (preset === "nextweek") { due.setDate(due.getDate() + 7); due.setHours(18, 0, 0, 0); }
  if (preset === "none") {
    await api(`/api/planner/${id}`, { method: "PATCH", body: JSON.stringify({ due_at: null }) });
    return renderRoute();
  }
  await api(`/api/planner/${id}`, { method: "PATCH", body: JSON.stringify({ due_at: due.toISOString() }) });
  renderRoute();
}

async function deletePlannerItem(id) {
  if (!await confirmModal("Удалить запись?", "Удаление", true)) return;
  await api(`/api/planner/${id}`, { method: "DELETE" });
  renderRoute();
}

function openPlannerCategoryModal() {
  openModal(
    "Новая категория",
    `<div class="form-stack">
      <label class="field"><span>Название</span><input id="plannerCategoryName" class="input" maxlength="64" required /></label>
      <label class="field"><span>Цвет</span>
        <select id="plannerCategoryColor" class="select">${Object.entries(PLANNER_COLORS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
      </label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="savePlannerCategory()">Создать</button>`
  );
}

async function savePlannerCategory() {
  const name = document.getElementById("plannerCategoryName").value.trim();
  if (!name) return toast("Укажите название", "error");
  await api("/api/planner/categories", {
    method: "POST",
    body: JSON.stringify({
      name,
      color: document.getElementById("plannerCategoryColor").value,
    }),
  });
  closeModal();
  renderRoute();
}

async function openPlannerEdit(id) {
  let item = (window._plannerItems || []).find(i => i.id === id);
  if (!item) {
    try { item = await api(`/api/planner/${id}`); } catch { return toast("Запись не найдена", "error"); }
  }
  const categories = window._plannerCategories || await api("/api/planner/categories");
  const subtasks = item.subtasks || (item.kind === "task" && !item.parent_id ? await api(`/api/planner/${id}/subtasks`).catch(() => []) : []);
  openModal(
    item.kind === "note" ? "Редактировать заметку" : "Редактировать задачу",
    `<div class="form-stack planner-edit-form">
      <label class="field"><span>Заголовок</span><input id="plannerEditTitle" class="input" value="${esc(item.title)}" required /></label>
      <label class="field"><span>Текст</span><textarea id="plannerEditContent" class="textarea" rows="5">${esc(item.content || "")}</textarea></label>
      ${item.kind === "task" ? `
      <div class="planner-edit-grid">
        <label class="field"><span>Приоритет</span>
          <select id="plannerEditPriority" class="select">${Object.entries(PLANNER_PRIORITIES).map(([k, v]) => `<option value="${k}"${item.priority === k ? " selected" : ""}>${v}</option>`).join("")}</select>
        </label>
        <label class="field"><span>Категория</span>
          <select id="plannerEditCategory" class="select">
            <option value="">Без категории</option>
            ${categories.map(c => `<option value="${c.id}"${item.category_id === c.id ? " selected" : ""}>${esc(c.name)}</option>`).join("")}
          </select>
        </label>
        <label class="field"><span>Повтор</span>
          <select id="plannerEditRecurrence" class="select">${Object.entries(PLANNER_RECURRENCES).map(([k, v]) => `<option value="${k}"${item.recurrence === k ? " selected" : ""}>${v}</option>`).join("")}</select>
        </label>
        <label class="field"><span>Цвет</span>
          <select id="plannerEditColor" class="select">${Object.entries(PLANNER_COLORS).map(([k, v]) => `<option value="${k}"${item.color === k ? " selected" : ""}>${v}</option>`).join("")}</select>
        </label>
      </div>
      <label class="field"><span>Срок</span><input id="plannerEditDue" type="datetime-local" class="input" value="${toDateTimeLocal(item.due_at)}" /></label>
      <label class="field"><span>Напоминание</span><input id="plannerEditReminder" type="datetime-local" class="input" value="${toDateTimeLocal(item.reminder_at)}" /></label>
      <div class="planner-quick-due-row">
        <button type="button" class="btn btn-secondary btn-sm" onclick="document.getElementById('plannerEditDue').value='${toDateTimeLocal(new Date(new Date().setHours(18,0,0,0)).toISOString())}'">Сегодня</button>
        <button type="button" class="btn btn-secondary btn-sm" onclick="document.getElementById('plannerEditDue').value='${toDateTimeLocal(new Date(Date.now()+86400000).toISOString())}'">Завтра</button>
        <button type="button" class="btn btn-secondary btn-sm" onclick="document.getElementById('plannerEditDue').value=''">Без срока</button>
      </div>
      <div class="planner-subtasks">
        <div class="section-head"><strong>Подзадачи</strong><button type="button" class="btn btn-secondary btn-sm" onclick="addPlannerSubtask('${id}')">+ Подзадача</button></div>
        <div id="plannerSubtasksList">${subtasks.length ? subtasks.map(st => `
          <div class="planner-subtask-row">
            <button type="button" class="planner-check${st.is_done ? " checked" : ""}" onclick="togglePlannerItem('${st.id}')"></button>
            <span class="${st.is_done ? "is-done" : ""}">${esc(st.title)}</span>
            <button type="button" class="planner-icon-btn planner-delete" onclick="deletePlannerItem('${st.id}')">×</button>
          </div>`).join("") : '<p class="muted">Подзадач пока нет</p>'}
        </div>
      </div>` : `
      <label class="field"><span>Тип</span>
        <select id="plannerEditKind" class="select">
          <option value="task"${item.kind === "task" ? " selected" : ""}>Задача</option>
          <option value="note"${item.kind === "note" ? " selected" : ""}>Заметка</option>
        </select>
      </label>
      <label class="field"><span>Цвет</span>
        <select id="plannerEditColor" class="select">${Object.entries(PLANNER_COLORS).map(([k, v]) => `<option value="${k}"${item.color === k ? " selected" : ""}>${v}</option>`).join("")}</select>
      </label>`}
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="savePlannerEdit('${id}')">Сохранить</button>`
  );
}

async function addPlannerSubtask(parentId) {
  openModal(
    "Новая подзадача",
    `<label class="field"><span>Название</span><input id="plannerSubtaskTitle" class="input" maxlength="512" required /></label>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal();openPlannerEdit('${parentId}')">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="savePlannerSubtask('${parentId}')">Добавить</button>`
  );
}

async function savePlannerSubtask(parentId) {
  const title = document.getElementById("plannerSubtaskTitle")?.value.trim();
  if (!title) return toast("Укажите название", "error");
  await api(`/api/planner/${parentId}/subtasks`, { method: "POST", body: JSON.stringify({ title, kind: "task" }) });
  closeModal();
  openPlannerEdit(parentId);
}

async function savePlannerEdit(id) {
  const title = document.getElementById("plannerEditTitle").value.trim();
  if (!title) return toast("Укажите заголовок", "error");
  const body = {
    title,
    content: document.getElementById("plannerEditContent").value,
  };
  const priorityEl = document.getElementById("plannerEditPriority");
  if (priorityEl) {
    body.priority = priorityEl.value;
    body.category_id = document.getElementById("plannerEditCategory").value || null;
    body.recurrence = document.getElementById("plannerEditRecurrence").value;
    body.color = document.getElementById("plannerEditColor").value;
    const dueRaw = document.getElementById("plannerEditDue").value;
    const reminderRaw = document.getElementById("plannerEditReminder").value;
    body.due_at = dueRaw ? fromDateTimeLocal(dueRaw) : null;
    body.reminder_at = reminderRaw ? fromDateTimeLocal(reminderRaw) : null;
  } else {
    body.kind = document.getElementById("plannerEditKind").value;
    body.color = document.getElementById("plannerEditColor").value;
  }
  await api(`/api/planner/${id}`, { method: "PATCH", body: JSON.stringify(body) });
  closeModal();
  renderRoute();
}

async function renderAdminSla() {
  document.getElementById("pageTitle").textContent = "SLA";
  const [rules, types] = await Promise.all([api("/api/admin/sla"), api("/api/request-types/all")]);
  window._slaRules = rules; window._slaTypes = types;
  document.getElementById("pageContent").innerHTML = `
    <div class="card-grid card-grid-2"><div class="card"><h3 class="card-title">Правила</h3>
      ${rules.map(r => `<div class="list-row"><span><strong>${r.limit_hours} ч</strong><br><span class="list-muted">${esc(types.find(t=>t.id===r.request_type_id)?.name || "Глобальное")} · ${esc(STATUS_LABELS[r.status] || r.status || "все статусы")} · ${r.warning_pct}% / ${r.escalation_pct}% → ${esc(ROLE_LABELS[r.escalate_to_role] || r.escalate_to_role)}</span></span><span class="admin-actions"><button class="btn btn-secondary btn-sm" onclick="openSlaModal('${r.id}')">Изменить</button><button class="btn btn-danger btn-sm" onclick="deleteSla('${r.id}')">Удалить</button></span></div>`).join("") || '<p class="muted">Правила не настроены</p>'}
    </div><div class="card"><h3 class="card-title">Новое правило</h3>${slaFormHtml(null)}<button class="btn btn-primary" onclick="saveSla()">Создать</button></div></div>`;
}

async function loadNotifications() {
  try {
    const summary = await api("/api/notifications/summary");
    notificationBackoff = 15000;
    state.notifications = summary;
    const badge = document.getElementById("notifBadge");
    if (!badge) return;
    if (summary.unread > 0) {
      badge.textContent = `${summary.unread} непрочитанных`;
      badge.classList.remove("hidden");
    } else {
      badge.textContent = "";
      badge.classList.add("hidden");
    }
    document.querySelectorAll(".nav-notif-count").forEach(el => {
      if (summary.unread > 0) {
        el.textContent = String(summary.unread);
        el.classList.remove("hidden");
      } else {
        el.classList.add("hidden");
      }
    });
    await checkForNewNotificationAlerts();
  } catch {
    notificationBackoff = Math.min(120000, notificationBackoff * 2);
    const badge = document.getElementById("notifBadge");
    if (badge) badge.title = "Не удалось обновить уведомления";
  }
}

const NOTIF_ALERT_PREFS_KEY = "wiretech_notif_alerts";

function getNotifAlertPrefs() {
  try {
    const saved = JSON.parse(localStorage.getItem(NOTIF_ALERT_PREFS_KEY) || "{}");
    return { sound: saved.sound !== false, desktop: saved.desktop !== false };
  } catch {
    return { sound: true, desktop: true };
  }
}

function saveNotifAlertPrefs(prefs) {
  localStorage.setItem(NOTIF_ALERT_PREFS_KEY, JSON.stringify(prefs));
}

function resetNotificationAlerts() {
  notificationAlertsPrimed = false;
  seenNotificationIds.clear();
}

function ensureNotificationAudio() {
  if (!notificationAudioCtx) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    notificationAudioCtx = new Ctx();
  }
  if (notificationAudioCtx.state === "suspended") notificationAudioCtx.resume();
  return notificationAudioCtx;
}

function playNotificationSound() {
  if (!getNotifAlertPrefs().sound) return;
  const ctx = ensureNotificationAudio();
  if (!ctx) return;
  try {
    const now = ctx.currentTime;
    [[880, 0], [1174.66, 0.12]].forEach(([freq, delay]) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.0001, now + delay);
      gain.gain.exponentialRampToValueAtTime(0.16, now + delay + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + delay + 0.28);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + delay);
      osc.stop(now + delay + 0.3);
    });
  } catch {}
}

function desktopNotificationSupported() {
  return "Notification" in window;
}

async function requestDesktopNotificationPermission() {
  if (!desktopNotificationSupported()) {
    toast("Браузер не поддерживает уведомления на рабочем столе", "error");
    return false;
  }
  const perm = await Notification.requestPermission();
  updateDesktopNotifStatus();
  if (perm === "granted") toast("Уведомления на рабочем столе разрешены", "success");
  else if (perm === "denied") toast("Браузер заблокировал уведомления. Разрешите их в настройках сайта", "error");
  else toast("Разрешение на уведомления не получено", "error");
  return perm === "granted";
}

function showDesktopNotification(n) {
  if (!getNotifAlertPrefs().desktop || !desktopNotificationSupported()) return;
  if (Notification.permission !== "granted") return;
  const meta = notifTypeMeta(n.type);
  try {
    const popup = new Notification(n.title || meta.label, {
      body: n.body || meta.label,
      icon: "/static/images/favicon.png",
      tag: `wiretech-${n.id}`,
      requireInteraction: String(n.type || "").startsWith("sla."),
    });
    popup.onclick = () => {
      window.focus();
      const hash = notifTargetHash(n);
      if (n.entity_type === "planner_task" && n.entity_id) sessionStorage.setItem("plannerOpenTask", n.entity_id);
      if (hash) navigate(hash);
      else location.hash = "#notifications";
      popup.close();
    };
  } catch {}
}

function pulseNotificationBadge() {
  document.getElementById("notifBadge")?.classList.add("notif-badge-pulse");
  document.querySelectorAll(".nav-notif-count").forEach(el => el.classList.add("notif-badge-pulse"));
  setTimeout(() => {
    document.getElementById("notifBadge")?.classList.remove("notif-badge-pulse");
    document.querySelectorAll(".nav-notif-count").forEach(el => el.classList.remove("notif-badge-pulse"));
  }, 2400);
}

async function primeNotificationAlerts() {
  try {
    const items = await api("/api/notifications?unread_only=true&limit=50");
    items.forEach(n => seenNotificationIds.add(n.id));
    notificationAlertsPrimed = true;
  } catch {}
}

async function checkForNewNotificationAlerts() {
  if (!currentUser || document.visibilityState !== "visible") return;
  if (!notificationAlertsPrimed) {
    await primeNotificationAlerts();
    return;
  }
  try {
    const items = await api("/api/notifications?unread_only=true&limit=20");
    const fresh = items.filter(n => !seenNotificationIds.has(n.id));
    items.forEach(n => seenNotificationIds.add(n.id));
    if (!fresh.length) return;

    playNotificationSound();
    pulseNotificationBadge();
    [...fresh].reverse().forEach(showDesktopNotification);

    const latest = fresh[0];
    if (location.hash !== "#notifications" && latest) {
      toast(`Новое уведомление: ${latest.title}`, "info");
    }
    if (location.hash === "#notifications" && document.getElementById("notifList")) {
      loadNotificationsList();
    }
  } catch {}
}

function updateDesktopNotifStatus() {
  const el = document.getElementById("notifDesktopStatus");
  if (!el) return;
  if (!desktopNotificationSupported()) {
    el.textContent = "Браузер не поддерживает уведомления на рабочем столе";
    return;
  }
  const labels = {
    granted: "Разрешены в браузере",
    denied: "Заблокированы в браузере",
    default: "Нужно разрешение браузера",
  };
  el.textContent = labels[Notification.permission] || Notification.permission;
}

function bindNotifAlertSettings() {
  const prefs = getNotifAlertPrefs();
  const sound = document.getElementById("notifSoundEnabled");
  const desktop = document.getElementById("notifDesktopEnabled");
  if (sound) sound.checked = prefs.sound;
  if (desktop) desktop.checked = prefs.desktop;
  sound?.addEventListener("change", () => {
    saveNotifAlertPrefs({ ...getNotifAlertPrefs(), sound: sound.checked });
    if (sound.checked) ensureNotificationAudio();
  });
  desktop?.addEventListener("change", () => {
    saveNotifAlertPrefs({ ...getNotifAlertPrefs(), desktop: desktop.checked });
    if (desktop.checked && Notification.permission === "default") requestDesktopNotificationPermission();
  });
  updateDesktopNotifStatus();
}

const NOTIF_TYPE_META = {
  "request.assigned": { label: "Назначение", icon: "👤", tone: "accent" },
  "request.submitted_to_dept": { label: "Новая заявка", icon: "📥", tone: "accent" },
  "request.review_needed": { label: "На проверке", icon: "👁", tone: "warning" },
  "request.completed": { label: "Выполнено", icon: "✓", tone: "success" },
  "request.delegation_created": { label: "Делегирование", icon: "↗", tone: "purple" },
  "request.delegation_done": { label: "Делегирование готово", icon: "✓", tone: "success" },
  "request.delegation_rejected": { label: "Делегирование отклонено", icon: "×", tone: "danger" },
  "sla.warning": { label: "SLA", icon: "⏱", tone: "warning" },
  "sla.overdue": { label: "Просрочка", icon: "!", tone: "danger" },
  "sla.escalated": { label: "Эскалация", icon: "⚡", tone: "danger" },
  "planner.reminder": { label: "Личная задача", icon: "📝", tone: "accent" },
};

function notifTypeMeta(type) {
  return NOTIF_TYPE_META[type] || { label: "Уведомление", icon: "•", tone: "muted" };
}

function formatNotifDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  const now = new Date();
  const diffMin = Math.floor((now - d) / 60000);
  if (diffMin < 1) return "только что";
  if (diffMin < 60) return `${diffMin} мин назад`;
  const diffH = Math.floor(diffMin / 60);
  if (diffH < 24 && d.getDate() === now.getDate()) return `${diffH} ч назад`;
  return d.toLocaleString("ru", {
    day: "numeric", month: "short",
    year: d.getFullYear() !== now.getFullYear() ? "numeric" : undefined,
    hour: "2-digit", minute: "2-digit",
  });
}

function projectViewKey() {
  return sessionStorage.getItem("projectView") || "all";
}

function projectTabKey() {
  return sessionStorage.getItem("projectTab") || "overview";
}

function canCreateProjects() {
  return ["head", "management", "admin"].includes(currentUser?.role);
}

function projectProgressBar(percent, color = "blue") {
  const p = Math.max(0, Math.min(100, Number(percent) || 0));
  return `<div class="project-progress"><div class="project-progress-fill project-color-${color}" style="width:${p}%"></div></div><span class="project-progress-label">${p}%</span>`;
}

function projectCardHtml(p) {
  const deptNames = (p.departments || []).map(d => d.department?.name || "").filter(Boolean).join(", ");
  return `<article class="project-card card" onclick="navigate('#project/${p.id}')">
    <div class="project-card-top">
      <span class="project-code">${esc(p.code)}</span>
      ${p.overdue ? `<span class="badge badge-danger">Просрочен</span>` : ""}
      ${p.type === "cross_department" ? `<span class="badge badge-info">Межотдельный</span>` : ""}
      ${p.priority === "critical" || p.priority === "high" ? `<span class="badge badge-warning">${PRIORITY_LABELS[p.priority] || p.priority}</span>` : ""}
    </div>
    <h3 class="project-card-title">${esc(p.name)}</h3>
    <div class="project-card-meta muted">
      ${esc(PROJECT_STATUS_LABELS[p.status] || p.status)} · ${esc(p.owner_department?.name || "")}
      ${deptNames ? ` · ${esc(deptNames)}` : ""}
    </div>
    <div class="project-card-progress">${projectProgressBar(p.progress_percent, p.color)}</div>
    <div class="project-card-footer muted">
      ${p.due_at ? `До ${formatDate(p.due_at)}` : "Без срока"} · ${p.task_count || 0} задач · ${p.member_count || 0} участников
    </div>
  </article>`;
}

function projectNavItem(view, label, count) {
  const active = projectViewKey() === view ? " active" : "";
  const badge = count != null ? ` <span class="planner-nav-count">${count}</span>` : "";
  return `<button type="button" class="planner-nav-item${active}" onclick="setProjectView('${view}')">${esc(label)}${badge}</button>`;
}

function setProjectView(view) {
  sessionStorage.setItem("projectView", view);
  renderRoute();
}

async function renderProjects() {
  document.getElementById("pageTitle").textContent = "Проекты";
  const view = projectViewKey();
  document.getElementById("headerActions").innerHTML = canCreateProjects()
    ? `<button type="button" class="btn btn-primary btn-sm" onclick="openProjectCreateModal()">+ Новый проект</button>`
    : "";
  document.getElementById("pageContent").innerHTML = `
    <div class="projects-page">
      <div class="planner-layout">
        <aside class="planner-sidebar card">
          <div class="planner-sidebar-head"><strong>Представления</strong></div>
          <div id="projectNav" class="planner-nav"><p class="muted">Загрузка…</p></div>
        </aside>
        <section class="planner-main">
          <div class="planner-toolbar card">
            <div class="planner-filters">
              <input id="projectSearch" class="input" placeholder="Поиск по названию или коду…" value="${esc(sessionStorage.getItem("projectSearch") || "")}" onkeydown="if(event.key==='Enter')applyProjectFilters()" />
              <select id="projectTypeFilter" class="select">
                <option value="">Все типы</option>
                ${Object.entries(PROJECT_TYPE_LABELS).map(([k, v]) => `<option value="${k}"${sessionStorage.getItem("projectType") === k ? " selected" : ""}>${v}</option>`).join("")}
              </select>
              <button type="button" class="btn btn-secondary btn-sm" onclick="applyProjectFilters()">Применить</button>
            </div>
            <div id="projectStats" class="planner-stats muted">Загрузка…</div>
          </div>
          <div id="projectGrid" class="project-grid"><p class="muted" style="padding:20px">Загрузка…</p></div>
        </section>
      </div>
    </div>`;

  const params = new URLSearchParams({ view });
  const q = sessionStorage.getItem("projectSearch");
  const type = sessionStorage.getItem("projectType");
  if (q) params.set("q", q);
  if (type) params.set("type", type);
  const [items, summary] = await Promise.all([
    api(`/api/projects?${params}`),
    api("/api/projects/summary"),
  ]);
  window._projectItems = items;
  document.getElementById("projectNav").innerHTML = `
    ${projectNavItem("all", "Все", summary.all)}
    ${projectNavItem("my", "Мои", summary.my)}
    ${projectNavItem("department", "Отдела", summary.department)}
    ${projectNavItem("active", "Активные", summary.active)}
    ${projectNavItem("overdue", "Просрочка", summary.overdue)}
    ${projectNavItem("archived", "Архив", summary.archived)}`;
  document.getElementById("projectStats").textContent =
    `${PROJECT_VIEWS[view] || "Проекты"} · ${items.length} проектов`;
  document.getElementById("projectGrid").innerHTML = items.length
    ? items.map(projectCardHtml).join("")
    : `<div class="empty-state"><p>${canCreateProjects() ? "Проектов пока нет — создайте первый" : "Проектов пока нет"}</p></div>`;
}

function applyProjectFilters() {
  sessionStorage.setItem("projectSearch", document.getElementById("projectSearch")?.value.trim() || "");
  sessionStorage.setItem("projectType", document.getElementById("projectTypeFilter")?.value || "");
  renderRoute();
}

async function openProjectCreateModal() {
  if (!state.departments.length) state.departments = await api("/api/departments");
  const templates = await api("/api/projects/templates");
  const deptOptions = state.departments.map(d =>
    `<option value="${d.id}"${currentUser?.department_id === d.id ? " selected" : ""}>${esc(d.name)}</option>`
  ).join("");
  openModal(
    "Новый проект",
    `<div class="form-stack">
      <label class="field"><span>Название</span><input id="projectCreateName" class="input" required /></label>
      <label class="field"><span>Описание</span><textarea id="projectCreateDesc" class="textarea" rows="4"></textarea></label>
      <label class="field"><span>Тип</span>
        <select id="projectCreateType" class="select">${Object.entries(PROJECT_TYPE_LABELS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
      </label>
      <label class="field"><span>Отдел-владелец</span><select id="projectCreateDept" class="select">${deptOptions}</select></label>
      <label class="field"><span>Приоритет</span>
        <select id="projectCreatePriority" class="select">${Object.entries(PRIORITY_LABELS).filter(([k]) => k !== "urgent").map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
      </label>
      <label class="field"><span>Срок</span><input id="projectCreateDue" type="date" class="input" /></label>
      <label class="field"><span>Изделие</span><input id="projectCreateProduct" class="input" placeholder="SOVA, CTIS…" /></label>
      <label class="field"><span>Шаблон</span>
        <select id="projectCreateTemplate" class="select"><option value="">Без шаблона</option>${templates.map(t => `<option value="${t.code}">${esc(t.name)}</option>`).join("")}</select>
      </label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectCreate()">Создать</button>`
  );
}

async function saveProjectCreate() {
  const name = document.getElementById("projectCreateName").value.trim();
  if (!name) return toast("Укажите название", "error");
  const dueRaw = document.getElementById("projectCreateDue").value;
  const body = {
    name,
    description: document.getElementById("projectCreateDesc").value.trim(),
    type: document.getElementById("projectCreateType").value,
    owner_department_id: document.getElementById("projectCreateDept").value,
    priority: document.getElementById("projectCreatePriority").value,
    product_code: document.getElementById("projectCreateProduct").value.trim() || null,
    template_code: document.getElementById("projectCreateTemplate").value || null,
  };
  if (dueRaw) body.due_at = new Date(`${dueRaw}T18:00:00`).toISOString();
  const project = await api("/api/projects", { method: "POST", body: JSON.stringify(body) });
  closeModal();
  navigate(`#project/${project.id}`);
}

async function renderProject(projectId) {
  const tab = projectTabKey();
  const project = await api(`/api/projects/${projectId}`);
  window._currentProject = project;
  document.getElementById("pageTitle").textContent = project.name;
  document.getElementById("headerActions").innerHTML = project.can_manage
    ? `<button type="button" class="btn btn-secondary btn-sm" onclick="openProjectStatusModal('${project.id}')">Статус</button>`
    : "";
  const tabs = [
    ["overview", "Обзор"], ["tasks", "Задачи"], ["phases", "Этапы"],
    ["requests", "Заявки"], ["team", "Команда"], ["activity", "Лента"],
  ];
  document.getElementById("pageContent").innerHTML = `
    <div class="project-detail-page">
      <div class="project-detail-hero card">
        <button type="button" class="btn btn-link project-back" onclick="navigate('#projects')">← Проекты</button>
        <div class="project-detail-head">
          <div>
            <div class="project-detail-code">${esc(project.code)}</div>
            <h2>${esc(project.name)}</h2>
            <div class="project-detail-meta">
              <span class="badge">${esc(PROJECT_STATUS_LABELS[project.status] || project.status)}</span>
              <span class="badge">${esc(PROJECT_TYPE_LABELS[project.type] || project.type)}</span>
              <span class="badge">${esc(PRIORITY_LABELS[project.priority] || project.priority)}</span>
              ${project.overdue ? `<span class="badge badge-danger">Просрочен</span>` : ""}
            </div>
          </div>
          <div class="project-detail-progress-wrap">${projectProgressBar(project.progress_percent, project.color)}</div>
        </div>
      </div>
      <div class="tabs project-tabs">${tabs.map(([k, l]) =>
        `<button type="button" class="tab${tab === k ? " active" : ""}" onclick="sessionStorage.setItem('projectTab','${k}');renderRoute()">${l}</button>`
      ).join("")}</div>
      <div id="projectTabBody" class="card project-tab-body"><p class="muted" style="padding:20px">Загрузка…</p></div>
    </div>`;
  await loadProjectTab(projectId, tab);
}

async function loadProjectTab(projectId, tab) {
  const project = window._currentProject;
  const el = document.getElementById("projectTabBody");
  if (!el || !project) return;
  if (tab === "overview") {
    const [phases, tasks, activity] = await Promise.all([
      api(`/api/projects/${projectId}/phases`),
      api(`/api/projects/${projectId}/tasks`),
      api(`/api/projects/${projectId}/activity?limit=8`),
    ]);
    const blockers = tasks.filter(t => t.blocked_reason || (!t.assignee_id && t.status !== "done"));
    const deadlines = [...phases.filter(p => p.due_at), ...tasks.filter(t => t.due_at && t.status !== "done")]
      .sort((a, b) => new Date(a.due_at) - new Date(b.due_at)).slice(0, 5);
    el.innerHTML = `
      <div class="project-overview-grid">
        <section>
          <h3>Описание</h3>
          <p>${esc(project.description || "—")}</p>
          <h3>Отделы</h3>
          <ul class="project-dept-list">${(project.departments || []).map(d =>
            `<li><strong>${esc(d.department?.name || "")}</strong> · ${esc(d.role)}${d.coordinator ? ` · ${esc(d.coordinator.display_name)}` : ""}</li>`
          ).join("") || "<li class='muted'>—</li>"}</ul>
        </section>
        <section>
          <h3>Ближайшие сроки</h3>
          <ul>${deadlines.map(item => `<li>${esc(item.name || item.title)} — ${formatDate(item.due_at)}</li>`).join("") || "<li class='muted'>Нет сроков</li>"}</ul>
          <h3>Блокеры</h3>
          <ul>${blockers.map(t => `<li>⚠ ${esc(t.title)}${t.blocked_reason ? `: ${esc(t.blocked_reason)}` : " — нет исполнителя"}</li>`).join("") || "<li class='muted'>Нет блокеров</li>"}</ul>
        </section>
      </div>
      <h3>Последние события</h3>
      <div class="project-activity-list">${activity.map(a =>
        `<div class="project-activity-item"><span class="muted">${formatNotifDate(a.created_at)}</span> · ${esc(a.message)}</div>`
      ).join("") || "<p class='muted'>Пока пусто</p>"}</div>`;
    return;
  }
  if (tab === "tasks") return renderProjectTasks(projectId, el);
  if (tab === "phases") return renderProjectPhases(projectId, el);
  if (tab === "requests") {
    const rows = await api(`/api/projects/${projectId}/requests`);
    el.innerHTML = `
      <div class="toolbar" style="margin-bottom:12px">
        <button type="button" class="btn btn-primary btn-sm" onclick="openProjectRequestModal('${projectId}')">+ Создать заявку</button>
      </div>
      ${rows.length
        ? `<div class="table-wrap"><table class="table"><thead><tr><th>Номер</th><th>Тема</th><th>Статус</th><th>Срок</th></tr></thead>
          <tbody>${rows.map(r => `<tr onclick="navigate('#request/${r.number}')" style="cursor:pointer"><td>${esc(r.number)}</td><td>${esc(r.title)}</td><td>${badge(r.status)}</td><td>${r.due_at ? formatDate(r.due_at) : "—"}</td></tr>`).join("")}</tbody></table></div>`
        : `<div class="empty-state"><p>Связанных заявок пока нет. Создайте заявку — она автоматически привяжется к проекту.</p></div>`}`;
    return;
  }
  if (tab === "team") return renderProjectTeam(projectId, el);
  if (tab === "activity") return renderProjectFeed(projectId, el);
}

function projectFeedPostHtml(projectId, post) {
  const replies = post.replies || [];
  return `<article class="project-feed-post card">
    <div class="project-feed-post-head">
      ${userAvatarHtml(post.author, "md", true, post.author?.id)}
      <div class="project-feed-post-meta">
        <strong>${esc(post.author?.display_name || "—")}</strong>
        <span class="muted">${formatNotifDate(post.created_at)}</span>
      </div>
    </div>
    <div class="project-feed-post-body">${esc(post.body)}</div>
    <div class="project-feed-replies" id="feedReplies-${post.id}">
      ${replies.length ? replies.map(r => `
        <div class="project-feed-reply">
          <div class="project-feed-reply-head">
            ${userAvatarHtml(r.author, "sm", true, r.author?.id)}
            <strong>${esc(r.author?.display_name || "—")}</strong>
            <span class="muted">${formatNotifDate(r.created_at)}</span>
          </div>
          <div class="project-feed-reply-body">${esc(r.body)}</div>
        </div>`).join("") : ""}
    </div>
    <form class="project-feed-reply-form" onsubmit="submitProjectFeedReply(event,'${projectId}','${post.id}')">
      <input id="feedReply-${post.id}" class="input" placeholder="Написать ответ…" required />
      <button type="submit" class="btn btn-secondary btn-sm">Ответить</button>
    </form>
  </article>`;
}

async function renderProjectFeed(projectId, el) {
  const feed = await api(`/api/projects/${projectId}/feed?limit=50`);
  const user = state.user || {};
  el.innerHTML = `
    <div class="project-feed">
      <div class="project-feed-composer card">
        <div class="project-feed-composer-head">
          ${userAvatarHtml(user, "md")}
          <div>
            <div class="project-feed-composer-title">Доска проекта</div>
            <div class="muted">Поделитесь новостью, вопросом или идеей — увидят все участники</div>
          </div>
        </div>
        <textarea id="projectFeedInput" class="textarea" rows="3" placeholder="Что нового по проекту?"></textarea>
        <div class="project-feed-composer-actions">
          <button type="button" class="btn btn-primary btn-sm" onclick="submitProjectFeedPost('${projectId}')">Опубликовать</button>
        </div>
      </div>
      <div class="project-feed-posts">
        ${feed.posts?.length
          ? feed.posts.map(p => projectFeedPostHtml(projectId, p)).join("")
          : `<div class="empty-state"><p>Пока нет записей. Напишите первое сообщение для команды.</p></div>`}
      </div>
      ${feed.activity?.length ? `
        <details class="project-feed-events card">
          <summary>События проекта <span class="muted">(${feed.activity.length})</span></summary>
          <div class="project-activity-list">
            ${feed.activity.map(a => `
              <div class="project-activity-item project-feed-event">
                <span class="muted">${formatNotifDate(a.created_at)}</span>
                <strong>${esc(a.actor?.display_name || "Система")}</strong>
                <span>${esc(a.message)}</span>
              </div>`).join("")}
          </div>
        </details>` : ""}
    </div>`;
}

async function submitProjectFeedPost(projectId) {
  const body = document.getElementById("projectFeedInput")?.value.trim();
  if (!body) return toast("Напишите сообщение", "error");
  await api(`/api/projects/${projectId}/comments`, { method: "POST", body: JSON.stringify({ body }) });
  toast("Запись опубликована", "success");
  sessionStorage.setItem("projectTab", "activity");
  renderRoute();
}

async function submitProjectFeedReply(e, projectId, postId) {
  e.preventDefault();
  const input = document.getElementById(`feedReply-${postId}`);
  const body = input?.value.trim();
  if (!body) return;
  await api(`/api/projects/${projectId}/comments/${postId}/replies`, { method: "POST", body: JSON.stringify({ body }) });
  input.value = "";
  sessionStorage.setItem("projectTab", "activity");
  renderRoute();
}

async function renderProjectTasks(projectId, el) {
  const project = window._currentProject;
  const [tasks, phases] = await Promise.all([
    api(`/api/projects/${projectId}/tasks`),
    api(`/api/projects/${projectId}/phases`),
  ]);
  window._projectTasks = tasks;
  window._projectPhases = phases;
  const phaseFilter = sessionStorage.getItem("projectTaskPhaseFilter") || "";
  const filtered = phaseFilter ? tasks.filter(t => t.phase_id === phaseFilter) : tasks;
  const cols = ["backlog", "todo", "in_progress", "review", "done"];
  el.innerHTML = `
    <div class="toolbar project-task-toolbar">
      ${project.can_manage || project.my_role ? `<button type="button" class="btn btn-primary btn-sm" onclick="openProjectTaskModal('${projectId}')">+ Задача</button>` : ""}
      <select id="projectTaskPhaseFilter" class="select" onchange="sessionStorage.setItem('projectTaskPhaseFilter',this.value);renderRoute()">
        <option value="">Все этапы</option>
        ${phases.map(p => `<option value="${p.id}"${phaseFilter === p.id ? " selected" : ""}>${esc(p.name)}</option>`).join("")}
      </select>
    </div>
    <div class="grid-kanban project-kanban">${cols.map(st => `
      <div class="kanban-col" data-status="${st}" ondragover="projectKanbanDragOver(event)" ondragleave="this.classList.remove('drag-over')" ondrop="projectKanbanDrop(event,'${projectId}','${st}')">
        <div class="kanban-col-title">${PROJECT_TASK_STATUS_LABELS[st]} · ${filtered.filter(t => t.status === st).length}</div>
        <div class="kanban-items">${filtered.filter(t => t.status === st).map(t => `
          <article class="request-card project-task-card" draggable="true" ondragstart="window._projectTaskDragging=true;event.dataTransfer.setData('text/plain','${t.id}')" ondragend="setTimeout(()=>{window._projectTaskDragging=false},0)" onclick="if(window._projectTaskDragging)return;openProjectTaskPanel('${projectId}','${t.id}')">
            <div class="project-task-title">${esc(t.title)}</div>
            <div class="muted" style="font-size:12px">${esc(t.assignee?.display_name || "Без исполнителя")}${t.due_at ? ` · ${formatDate(t.due_at)}` : ""}</div>
            ${phases.find(p => p.id === t.phase_id) ? `<span class="badge badge-info">${esc(phases.find(p => p.id === t.phase_id).name)}</span>` : ""}
            ${t.blocked_reason ? `<div class="badge badge-danger">Блокер</div>` : ""}
          </article>`).join("") || '<p class="muted" style="font-size:12px">—</p>'}
        </div>
      </div>`).join("")}</div>`;
}

function projectKanbanDragOver(e) { e.preventDefault(); e.currentTarget.classList.add("drag-over"); }

async function projectKanbanDrop(e, projectId, status) {
  e.preventDefault();
  e.currentTarget.classList.remove("drag-over");
  const taskId = e.dataTransfer.getData("text/plain");
  if (!taskId) return;
  await api(`/api/projects/${projectId}/tasks/${taskId}/move`, {
    method: "POST",
    body: JSON.stringify({ status }),
  });
  renderRoute();
}

async function openProjectTaskModal(projectId, presetPhaseId) {
  if (!state.users.length) state.users = await api("/api/users");
  const phases = await api(`/api/projects/${projectId}/phases`);
  openModal(
    "Новая задача",
    `<div class="form-stack">
      <label class="field"><span>Название</span><input id="projectTaskTitle" class="input" required /></label>
      <label class="field"><span>Описание</span><textarea id="projectTaskDesc" class="textarea" rows="3"></textarea></label>
      <label class="field"><span>Этап</span><select id="projectTaskPhase" class="select"><option value="">Без этапа</option>${phases.map(p => `<option value="${p.id}"${presetPhaseId === p.id ? " selected" : ""}>${esc(p.name)}</option>`).join("")}</select></label>
      <label class="field"><span>Исполнитель</span><select id="projectTaskAssignee" class="select"><option value="">Не назначен</option>${state.users.map(u => `<option value="${u.id}">${esc(u.display_name)}</option>`).join("")}</select></label>
      <label class="field"><span>Срок</span><input id="projectTaskDue" type="date" class="input" /></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectTask('${projectId}')">Создать</button>`
  );
}

async function saveProjectTask(projectId) {
  const title = document.getElementById("projectTaskTitle").value.trim();
  if (!title) return toast("Укажите название", "error");
  const dueRaw = document.getElementById("projectTaskDue").value;
  const body = {
    title,
    description: document.getElementById("projectTaskDesc").value.trim(),
    phase_id: document.getElementById("projectTaskPhase").value || null,
    assignee_id: document.getElementById("projectTaskAssignee").value || null,
  };
  if (dueRaw) body.due_at = new Date(`${dueRaw}T18:00:00`).toISOString();
  await api(`/api/projects/${projectId}/tasks`, { method: "POST", body: JSON.stringify(body) });
  closeModal();
  sessionStorage.setItem("projectTab", "tasks");
  renderRoute();
}

async function renderProjectPhases(projectId, el) {
  const project = window._currentProject;
  const phases = await api(`/api/projects/${projectId}/phases`);
  window._projectPhases = phases;
  el.innerHTML = `
    <div class="toolbar" style="margin-bottom:12px">
      ${project.can_manage ? `<button type="button" class="btn btn-primary btn-sm" onclick="openProjectPhaseModal('${projectId}')">+ Этап</button>` : ""}
    </div>
    <div class="project-timeline">${phases.length ? phases.map(p => `
      <div class="project-phase-chip project-phase-${p.status} project-phase-clickable" onclick="openProjectPhasePanel('${projectId}','${p.id}')">
        <div class="project-phase-name">${esc(p.name)}</div>
        <div class="project-phase-meta">${esc(PROJECT_PHASE_STATUS_LABELS[p.status] || p.status)}${p.due_at ? ` · до ${formatDate(p.due_at)}` : ""}</div>
        <div class="project-phase-stats muted">${p.task_count || 0} задач · ${p.comment_count || 0} коммент.</div>
        ${project.can_manage ? `<div class="project-phase-actions" onclick="event.stopPropagation()">
          <button type="button" class="btn btn-secondary btn-sm" onclick="openProjectPhaseEditModal('${projectId}','${p.id}')">Изменить</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="toggleProjectPhaseDone('${projectId}','${p.id}','${p.status}')">${p.status === "done" ? "Вернуть" : "Завершить"}</button>
          <button type="button" class="btn btn-danger btn-sm" onclick="deleteProjectPhase('${projectId}','${p.id}')">Удалить</button>
        </div>` : ""}
      </div>`).join('<div class="project-timeline-arrow">→</div>') : `<div class="empty-state"><p>Добавьте первый этап проекта</p></div>`}
    </div>`;
}

async function openProjectPhaseModal(projectId) {
  openModal(
    "Новый этап",
    `<div class="form-stack">
      <label class="field"><span>Название</span><input id="projectPhaseName" class="input" required /></label>
      <label class="field"><span>Описание</span><textarea id="projectPhaseDesc" class="textarea" rows="3"></textarea></label>
      <label class="field"><span>Срок</span><input id="projectPhaseDue" type="date" class="input" /></label>
      <label class="field"><span>Вес</span><input id="projectPhaseWeight" type="number" min="1" max="100" class="input" value="1" /></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectPhase('${projectId}')">Создать</button>`
  );
}

async function saveProjectPhase(projectId) {
  const name = document.getElementById("projectPhaseName").value.trim();
  if (!name) return toast("Укажите название", "error");
  const dueRaw = document.getElementById("projectPhaseDue").value;
  const body = {
    name,
    description: document.getElementById("projectPhaseDesc").value.trim(),
    weight: Number(document.getElementById("projectPhaseWeight").value || 1),
  };
  if (dueRaw) body.due_at = new Date(`${dueRaw}T18:00:00`).toISOString();
  await api(`/api/projects/${projectId}/phases`, { method: "POST", body: JSON.stringify(body) });
  closeModal();
  sessionStorage.setItem("projectTab", "phases");
  renderRoute();
}

async function toggleProjectPhaseDone(projectId, phaseId, status) {
  await api(`/api/projects/${projectId}/phases/${phaseId}`, {
    method: "PATCH",
    body: JSON.stringify({ status: status === "done" ? "planned" : "done" }),
  });
  renderRoute();
}

function projectCommentsHtml(comments) {
  if (!comments?.length) return `<p class="muted">Комментариев пока нет</p>`;
  return `<div class="project-comments-thread">${comments.map(c => `
    <div class="project-comment">
      <div class="project-comment-head"><strong>${esc(c.author?.display_name || "—")}</strong> <span class="muted">${formatNotifDate(c.created_at)}</span></div>
      <div class="project-comment-body">${esc(c.body)}</div>
    </div>`).join("")}</div>`;
}

async function openProjectPhasePanel(projectId, phaseId) {
  const phase = await api(`/api/projects/${projectId}/phases/${phaseId}`);
  openModal(
    phase.name,
    `<div class="project-detail-panel">
      <div class="project-detail-meta-row">
        <span class="badge">${esc(PROJECT_PHASE_STATUS_LABELS[phase.status] || phase.status)}</span>
        ${phase.due_at ? `<span class="muted">Срок: ${formatDate(phase.due_at)}</span>` : ""}
        <span class="muted">Вес: ${phase.weight}</span>
      </div>
      <p>${esc(phase.description || "Без описания")}</p>
      ${phase.blocked_reason ? `<div class="badge badge-danger">Блокер: ${esc(phase.blocked_reason)}</div>` : ""}
      <h4>Задачи этапа (${phase.tasks?.length || 0})</h4>
      <div class="project-mini-list">${(phase.tasks || []).map(t => `
        <button type="button" class="project-mini-item" onclick="closeModal();openProjectTaskPanel('${projectId}','${t.id}')">
          <span>${esc(t.title)}</span>
          <span class="muted">${esc(PROJECT_TASK_STATUS_LABELS[t.status] || t.status)}</span>
        </button>`).join("") || "<p class='muted'>Задач нет</p>"}</div>
      ${phase.can_manage ? `<button type="button" class="btn btn-secondary btn-sm" onclick="closeModal();openProjectTaskModal('${projectId}','${phaseId}')">+ Задача в этап</button>` : ""}
      <h4>Комментарии</h4>
      <div id="phaseCommentsBody">${projectCommentsHtml(phase.comments)}</div>
      <form class="project-comment-form" onsubmit="submitPhaseComment(event,'${projectId}','${phaseId}')">
        <textarea id="phaseCommentInput" class="textarea" rows="3" placeholder="Написать комментарий…" required></textarea>
        <button type="submit" class="btn btn-primary btn-sm">Отправить</button>
      </form>
    </div>`,
    phase.can_manage
      ? `<button type="button" class="btn btn-secondary" onclick="closeModal();openProjectPhaseEditModal('${projectId}','${phaseId}')">Изменить</button>
         <button type="button" class="btn btn-danger" onclick="deleteProjectPhase('${projectId}','${phaseId}',true)">Удалить</button>
         <button type="button" class="btn btn-secondary" onclick="closeModal()">Закрыть</button>`
      : `<button type="button" class="btn btn-secondary" onclick="closeModal()">Закрыть</button>`
  );
}

async function submitPhaseComment(e, projectId, phaseId) {
  e.preventDefault();
  const body = document.getElementById("phaseCommentInput")?.value.trim();
  if (!body) return;
  await api(`/api/projects/${projectId}/phases/${phaseId}/comments`, {
    method: "POST",
    body: JSON.stringify({ body }),
  });
  openProjectPhasePanel(projectId, phaseId);
}

async function openProjectTaskPanel(projectId, taskId) {
  const task = await api(`/api/projects/${projectId}/tasks/${taskId}`);
  const phases = window._projectPhases || await api(`/api/projects/${projectId}/phases`);
  openModal(
    task.title,
    `<div class="project-detail-panel">
      <div class="project-detail-meta-row">
        <span class="badge">${esc(PROJECT_TASK_STATUS_LABELS[task.status] || task.status)}</span>
        <span class="badge">${esc(PRIORITY_LABELS[task.priority] || task.priority)}</span>
        ${task.phase_name ? `<span class="badge badge-info">${esc(task.phase_name)}</span>` : ""}
      </div>
      <p>${esc(task.description || "Без описания")}</p>
      <div class="muted">Исполнитель: ${esc(task.assignee?.display_name || "не назначен")}${task.due_at ? ` · Срок: ${formatDate(task.due_at)}` : ""}</div>
      ${task.blocked_reason ? `<div class="badge badge-danger">Блокер: ${esc(task.blocked_reason)}</div>` : ""}
      ${task.can_edit ? `
        <div class="form-stack" style="margin-top:12px">
          <label class="field"><span>Этап</span>
            <select id="taskPanelPhase" class="select">
              <option value="">Без этапа</option>
              ${phases.map(p => `<option value="${p.id}"${task.phase_id === p.id ? " selected" : ""}>${esc(p.name)}</option>`).join("")}
            </select>
          </label>
          <label class="field"><span>Статус</span>
            <select id="taskPanelStatus" class="select">
              ${Object.entries(PROJECT_TASK_STATUS_LABELS).map(([k, v]) => `<option value="${k}"${task.status === k ? " selected" : ""}>${v}</option>`).join("")}
            </select>
          </label>
        </div>` : ""}
      <h4>Комментарии</h4>
      <div id="taskCommentsBody">${projectCommentsHtml(task.comments)}</div>
      <form class="project-comment-form" onsubmit="submitTaskComment(event,'${projectId}','${taskId}')">
        <textarea id="taskCommentInput" class="textarea" rows="3" placeholder="Написать комментарий…" required></textarea>
        <button type="submit" class="btn btn-primary btn-sm">Отправить</button>
      </form>
    </div>`,
    task.can_edit
      ? `<button type="button" class="btn btn-primary" onclick="saveProjectTaskPanel('${projectId}','${taskId}')">Сохранить</button>
         ${task.can_manage ? `<button type="button" class="btn btn-danger" onclick="deleteProjectTask('${projectId}','${taskId}',true)">Удалить</button>` : ""}
         <button type="button" class="btn btn-secondary" onclick="closeModal()">Закрыть</button>`
      : `<button type="button" class="btn btn-secondary" onclick="closeModal()">Закрыть</button>`
  );
}

async function submitTaskComment(e, projectId, taskId) {
  e.preventDefault();
  const body = document.getElementById("taskCommentInput")?.value.trim();
  if (!body) return;
  await api(`/api/projects/${projectId}/tasks/${taskId}/comments`, {
    method: "POST",
    body: JSON.stringify({ body }),
  });
  openProjectTaskPanel(projectId, taskId);
}

async function saveProjectTaskPanel(projectId, taskId) {
  const body = {
    phase_id: document.getElementById("taskPanelPhase")?.value || null,
    status: document.getElementById("taskPanelStatus")?.value,
  };
  await api(`/api/projects/${projectId}/tasks/${taskId}`, { method: "PATCH", body: JSON.stringify(body) });
  closeModal();
  sessionStorage.setItem("projectTab", "tasks");
  renderRoute();
}

async function deleteProjectTask(projectId, taskId, fromModal) {
  if (!await confirmModal("Удалить задачу?", "Удаление", true)) return;
  await api(`/api/projects/${projectId}/tasks/${taskId}`, { method: "DELETE" });
  if (fromModal) closeModal();
  sessionStorage.setItem("projectTab", "tasks");
  renderRoute();
}

async function openProjectPhaseEditModal(projectId, phaseId) {
  const phase = await api(`/api/projects/${projectId}/phases/${phaseId}`);
  const dueVal = phase.due_at ? phase.due_at.slice(0, 10) : "";
  openModal(
    "Редактировать этап",
    `<div class="form-stack">
      <label class="field"><span>Название</span><input id="projectPhaseEditName" class="input" value="${esc(phase.name)}" required /></label>
      <label class="field"><span>Описание</span><textarea id="projectPhaseEditDesc" class="textarea" rows="3">${esc(phase.description || "")}</textarea></label>
      <label class="field"><span>Статус</span>
        <select id="projectPhaseEditStatus" class="select">${Object.entries(PROJECT_PHASE_STATUS_LABELS).map(([k, v]) => `<option value="${k}"${phase.status === k ? " selected" : ""}>${v}</option>`).join("")}</select>
      </label>
      <label class="field"><span>Срок</span><input id="projectPhaseEditDue" type="date" class="input" value="${dueVal}" /></label>
      <label class="field"><span>Вес</span><input id="projectPhaseEditWeight" type="number" min="1" max="100" class="input" value="${phase.weight || 1}" /></label>
      <label class="field"><span>Причина блокировки</span><input id="projectPhaseEditBlocker" class="input" value="${esc(phase.blocked_reason || "")}" placeholder="Если этап заблокирован" /></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectPhaseEdit('${projectId}','${phaseId}')">Сохранить</button>`
  );
}

async function saveProjectPhaseEdit(projectId, phaseId) {
  const dueRaw = document.getElementById("projectPhaseEditDue").value;
  const body = {
    name: document.getElementById("projectPhaseEditName").value.trim(),
    description: document.getElementById("projectPhaseEditDesc").value.trim(),
    status: document.getElementById("projectPhaseEditStatus").value,
    weight: Number(document.getElementById("projectPhaseEditWeight").value || 1),
    blocked_reason: document.getElementById("projectPhaseEditBlocker").value.trim() || null,
    due_at: dueRaw ? new Date(`${dueRaw}T18:00:00`).toISOString() : null,
  };
  await api(`/api/projects/${projectId}/phases/${phaseId}`, { method: "PATCH", body: JSON.stringify(body) });
  closeModal();
  sessionStorage.setItem("projectTab", "phases");
  renderRoute();
}

async function deleteProjectPhase(projectId, phaseId, fromModal) {
  if (!await confirmModal("Удалить этап? Задачи останутся в проекте без этапа.", "Удаление", true)) return;
  await api(`/api/projects/${projectId}/phases/${phaseId}`, { method: "DELETE" });
  if (fromModal) closeModal();
  sessionStorage.setItem("projectTab", "phases");
  renderRoute();
}

async function openProjectRequestModal(projectId) {
  if (!state.requestTypes.length) state.requestTypes = await api("/api/request-types");
  if (!state.departments.length) state.departments = await api("/api/departments");
  const project = window._currentProject;
  openModal(
    "Новая заявка из проекта",
    `<div class="form-stack">
      <p class="field-hint">Заявка будет автоматически привязана к проекту <strong>${esc(project?.name || "")}</strong>.</p>
      <label class="field"><span>Тип заявки</span>
        <select id="prType" class="select" onchange="projectRequestTypeChanged()">${state.requestTypes.map(t => `<option value="${t.id}" data-dept="${t.target_department_id || ""}">${esc(t.name)}</option>`).join("")}</select>
      </label>
      <label class="field"><span>Целевой отдел</span>
        <select id="prDept" class="select" onchange="loadProjectRequestAssignees()">${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}</select>
      </label>
      <fieldset class="field"><span>Кому назначить</span>
        <div class="radio-row">
          <label class="radio-label"><input type="radio" name="prScope" value="department" checked onchange="toggleProjectRequestAssignee()" /> Весь отдел</label>
          <label class="radio-label"><input type="radio" name="prScope" value="person" onchange="toggleProjectRequestAssignee()" /> Конкретный сотрудник</label>
        </div>
      </fieldset>
      <label class="field" id="prAssigneeWrap" style="display:none"><span>Исполнитель</span><select id="prAssignee" class="select"></select></label>
      <label class="field"><span>Заголовок</span><input id="prTitle" class="input" required placeholder="Кратко опишите поручение" /></label>
      <label class="field"><span>Описание</span><textarea id="prDesc" class="textarea" rows="3"></textarea></label>
      <label class="field"><span>Приоритет</span>
        <select id="prPriority" class="select">${Object.entries(PRIORITY_LABELS).filter(([k]) => k !== "critical").map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
      </label>
      <label class="field"><span>Срок</span><input id="prDue" type="datetime-local" class="input" /></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-secondary" onclick="saveProjectRequest('${projectId}',false)">Черновик</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectRequest('${projectId}',true)">Отправить</button>`
  );
  document.getElementById("prDue").value = defaultDueLocal(1);
  projectRequestTypeChanged();
}

function projectRequestTypeChanged() {
  const dept = document.getElementById("prType")?.selectedOptions[0]?.dataset.dept;
  if (dept) document.getElementById("prDept").value = dept;
  loadProjectRequestAssignees();
}

function toggleProjectRequestAssignee() {
  const scope = document.querySelector('input[name="prScope"]:checked')?.value || "department";
  const wrap = document.getElementById("prAssigneeWrap");
  if (!wrap) return;
  wrap.style.display = scope === "person" ? "" : "none";
  if (scope === "person") loadProjectRequestAssignees();
}

async function loadProjectRequestAssignees() {
  const select = document.getElementById("prAssignee");
  const deptEl = document.getElementById("prDept");
  if (!select || !deptEl) return;
  if (document.querySelector('input[name="prScope"]:checked')?.value !== "person") return;
  const users = await api(`/api/users/department/${deptEl.value}`);
  select.innerHTML = users.length
    ? `<option value="">Выберите сотрудника</option>${users.map(u => `<option value="${u.id}">${esc(u.display_name)}</option>`).join("")}`
    : `<option value="">Нет сотрудников</option>`;
}

async function saveProjectRequest(projectId, submit) {
  const scope = document.querySelector('input[name="prScope"]:checked')?.value || "department";
  const assigneeId = document.getElementById("prAssignee")?.value || null;
  if (submit && scope === "person" && !assigneeId) return toast("Выберите исполнителя", "error");
  const dueRaw = document.getElementById("prDue").value;
  const body = {
    type_id: document.getElementById("prType").value,
    target_department_id: document.getElementById("prDept").value,
    title: document.getElementById("prTitle").value.trim(),
    description: document.getElementById("prDesc").value.trim(),
    priority: document.getElementById("prPriority").value,
    assignment_scope: scope,
    assignee_id: scope === "person" ? assigneeId : null,
    submit,
  };
  if (!body.title) return toast("Укажите заголовок", "error");
  if (dueRaw) body.due_at = fromDateTimeLocal(dueRaw);
  const r = await api(`/api/projects/${projectId}/requests`, { method: "POST", body: JSON.stringify(body) });
  closeModal();
  toast(submit ? "Заявка отправлена" : "Черновик сохранён", "success");
  sessionStorage.setItem("projectTab", "requests");
  if (submit && r.number) navigate(`#request/${r.number}`);
  else renderRoute();
}

async function renderProjectTeam(projectId, el) {
  const project = window._currentProject;
  const [members, departments] = await Promise.all([
    api(`/api/projects/${projectId}/members`),
    api(`/api/projects/${projectId}/departments`),
  ]);
  if (!state.users.length) state.users = await api("/api/users");
  if (!state.departments.length) state.departments = await api("/api/departments");
  el.innerHTML = `
    <div class="project-team-grid">
      <section>
        <div class="toolbar"><h3>Участники</h3>${project.can_manage_members ? `<button type="button" class="btn btn-primary btn-sm" onclick="openProjectMemberModal('${projectId}')">+ Участник</button>` : ""}</div>
        <div class="table-wrap"><table class="table"><thead><tr><th>Сотрудник</th><th>Роль</th><th>Загрузка</th><th></th></tr></thead>
          <tbody>${members.map(m => `<tr><td>${esc(m.user?.display_name || "")}</td><td>${esc(m.role)}</td><td>${m.workload_percent != null ? `${m.workload_percent}%` : "—"}</td>
            <td>${project.can_manage_members && m.role !== "owner" ? `<button type="button" class="btn btn-secondary btn-sm" onclick="removeProjectMember('${projectId}','${m.id}')">Удалить</button>` : ""}</td></tr>`).join("")}</tbody>
        </table></div>
      </section>
      <section>
        <div class="toolbar"><h3>Подключённые отделы</h3>${project.can_manage && project.type !== "department" ? `<button type="button" class="btn btn-primary btn-sm" onclick="openProjectDeptModal('${projectId}')">+ Отдел</button>` : ""}</div>
        <div class="table-wrap"><table class="table"><thead><tr><th>Отдел</th><th>Роль</th><th>Координатор</th><th></th></tr></thead>
          <tbody>${departments.map(d => `<tr><td>${esc(d.department?.name || "")}</td><td>${esc(d.role)}</td><td>${esc(d.coordinator?.display_name || "—")}</td>
            <td>${project.can_manage && d.role !== "owner" ? `<button type="button" class="btn btn-secondary btn-sm" onclick="removeProjectDept('${projectId}','${d.id}')">Удалить</button>` : ""}</td></tr>`).join("")}</tbody>
        </table></div>
      </section>
    </div>`;
}

async function openProjectMemberModal(projectId) {
  if (!state.users.length) state.users = await api("/api/users");
  openModal(
    "Добавить участника",
    `<div class="form-stack">
      <label class="field"><span>Сотрудник</span><select id="projectMemberUser" class="select">${state.users.map(u => `<option value="${u.id}">${esc(u.display_name)} (${esc(u.login)})</option>`).join("")}</select></label>
      <label class="field"><span>Роль</span><select id="projectMemberRole" class="select"><option value="member">Участник</option><option value="manager">Менеджер</option><option value="viewer">Наблюдатель</option></select></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectMember('${projectId}')">Добавить</button>`
  );
}

async function saveProjectMember(projectId) {
  await api(`/api/projects/${projectId}/members`, {
    method: "POST",
    body: JSON.stringify({
      user_id: document.getElementById("projectMemberUser").value,
      role: document.getElementById("projectMemberRole").value,
    }),
  });
  closeModal();
  sessionStorage.setItem("projectTab", "team");
  renderRoute();
}

async function removeProjectMember(projectId, memberId) {
  if (!await confirmModal("Удалить участника из проекта?", "Удаление", true)) return;
  await api(`/api/projects/${projectId}/members/${memberId}`, { method: "DELETE" });
  renderRoute();
}

async function openProjectDeptModal(projectId) {
  if (!state.departments.length) state.departments = await api("/api/departments");
  if (!state.users.length) state.users = await api("/api/users");
  openModal(
    "Подключить отдел",
    `<div class="form-stack">
      <label class="field"><span>Отдел</span><select id="projectDeptId" class="select">${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}</select></label>
      <label class="field"><span>Координатор</span><select id="projectDeptCoord" class="select"><option value="">Не назначен</option>${state.users.map(u => `<option value="${u.id}">${esc(u.display_name)}</option>`).join("")}</select></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectDept('${projectId}')">Подключить</button>`
  );
}

async function saveProjectDept(projectId) {
  await api(`/api/projects/${projectId}/departments`, {
    method: "POST",
    body: JSON.stringify({
      department_id: document.getElementById("projectDeptId").value,
      coordinator_user_id: document.getElementById("projectDeptCoord").value || null,
    }),
  });
  closeModal();
  sessionStorage.setItem("projectTab", "team");
  renderRoute();
}

async function removeProjectDept(projectId, linkId) {
  if (!await confirmModal("Отключить отдел от проекта?", "Удаление", true)) return;
  await api(`/api/projects/${projectId}/departments/${linkId}`, { method: "DELETE" });
  renderRoute();
}

function openProjectStatusModal(projectId) {
  const project = window._currentProject;
  openModal(
    "Сменить статус",
    `<div class="form-stack">
      <label class="field"><span>Статус</span>
        <select id="projectStatusValue" class="select">${Object.entries(PROJECT_STATUS_LABELS).map(([k, v]) => `<option value="${k}"${project.status === k ? " selected" : ""}>${v}</option>`).join("")}</select>
      </label>
      <label class="field"><span>Комментарий</span><textarea id="projectStatusComment" class="textarea" rows="3"></textarea></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectStatus('${projectId}')">Сохранить</button>`
  );
}

async function saveProjectStatus(projectId) {
  await api(`/api/projects/${projectId}`, {
    method: "PATCH",
    body: JSON.stringify({
      status: document.getElementById("projectStatusValue").value,
      status_comment: document.getElementById("projectStatusComment").value.trim() || null,
    }),
  });
  closeModal();
  renderRoute();
}

function notifTargetHash(n) {
  if (n.entity_type === "request" && n.entity_id) return `#request/${n.entity_id}`;
  if (n.entity_type === "planner_task" && n.entity_id) return `#planner`;
  if (n.entity_type === "project" && n.entity_id) return `#project/${n.entity_id}`;
  return null;
}

function notificationItemHtml(n) {
  const meta = notifTypeMeta(n.type);
  const target = notifTargetHash(n);
  const unread = !n.is_read;
  return `<article class="notif-item${unread ? " notif-unread" : ""}" data-id="${n.id}">
    <div class="notif-icon notif-tone-${meta.tone}">${meta.icon}</div>
    <button type="button" class="notif-body" onclick="openNotification('${n.id}')">
      <div class="notif-top">
        <span class="notif-kind">${esc(meta.label)}</span>
        <time class="notif-time">${formatNotifDate(n.created_at)}</time>
      </div>
      <div class="notif-title">${esc(n.title)}</div>
      ${n.body ? `<div class="notif-text">${esc(n.body)}</div>` : ""}
      ${target ? `<div class="notif-link-hint">Открыть заявку ${esc(n.entity_id)} →</div>` : ""}
    </button>
    ${unread ? `<button type="button" class="notif-read-btn" title="Отметить прочитанным" onclick="event.stopPropagation();markNotificationRead('${n.id}')">✓</button>` : ""}
  </article>`;
}

async function openNotification(id) {
  const item = document.querySelector(`.notif-item[data-id="${id}"]`);
  const wasUnread = item?.classList.contains("notif-unread");
  if (wasUnread) {
    try { await api(`/api/notifications/${id}/read`, { method: "POST" }); } catch {}
  }
  const n = (window._notifItems || []).find(x => x.id === id);
  const hash = n ? notifTargetHash(n) : null;
  if (hash) {
    if (n?.entity_type === "planner_task" && n.entity_id) sessionStorage.setItem("plannerOpenTask", n.entity_id);
    if (n?.entity_type === "project" && n.entity_id) sessionStorage.setItem("projectTab", "overview");
    navigate(hash);
  }
  else { await loadNotifications(); loadNotificationsList(); }
}

async function markNotificationRead(id) {
  await api(`/api/notifications/${id}/read`, { method: "POST" });
  await loadNotifications();
  loadNotificationsList();
}

async function markAllNotificationsRead() {
  await api("/api/notifications/read-all", { method: "POST" });
  await loadNotifications();
  loadNotificationsList();
}

async function loadNotificationsList() {
  const filter = sessionStorage.getItem("notifFilter") || "all";
  const list = document.getElementById("notifList");
  const countEl = document.getElementById("notifListCount");
  if (!list) return;
  list.innerHTML = `<p class="muted" style="padding:20px">Загрузка…</p>`;
  let items = await api("/api/notifications?limit=150");
  if (filter === "unread") items = items.filter(n => !n.is_read);
  if (filter === "read") items = items.filter(n => n.is_read);
  window._notifItems = items;
  if (countEl) {
    const labels = { all: "Всего", unread: "Непрочитанных", read: "Прочитанных" };
    countEl.textContent = `${labels[filter] || ""}: ${items.length}`;
  }
  list.innerHTML = items.length
    ? items.map(notificationItemHtml).join("")
    : `<div class="empty-state notif-empty"><p>${filter === "unread" ? "Нет непрочитанных уведомлений" : filter === "read" ? "Нет прочитанных" : "Уведомлений пока нет"}</p></div>`;
}

async function renderNotifications() {
  document.getElementById("pageTitle").textContent = "Уведомления";
  const filter = sessionStorage.getItem("notifFilter") || "all";
  const summary = state.notifications?.unread != null ? state.notifications : await api("/api/notifications/summary");
  document.getElementById("headerActions").innerHTML = summary.unread > 0
    ? `<button type="button" class="btn btn-secondary btn-sm" onclick="markAllNotificationsRead()">Прочитать все (${summary.unread})</button>`
    : "";
  document.getElementById("pageContent").innerHTML = `
    <div class="notif-page">
      <div class="notif-toolbar card">
        <div class="tabs notif-tabs">
          ${[["all", "Все"], ["unread", "Непрочитанные"], ["read", "Прочитанные"]].map(([k, l]) =>
            `<button type="button" class="tab${filter === k ? " active" : ""}" onclick="sessionStorage.setItem('notifFilter','${k}');renderRoute()">${l}${k === "unread" && summary.unread ? ` <span class="notif-tab-count">${summary.unread}</span>` : ""}</button>`
          ).join("")}
        </div>
        <span id="notifListCount" class="notif-list-count">…</span>
      </div>
      <div class="notif-alert-settings card">
        <div class="notif-alert-settings-head">
          <strong>Оповещения при открытой вкладке</strong>
          <span class="muted">Звук и уведомления на рабочий стол при новых событиях</span>
        </div>
        <div class="notif-alert-settings-row">
          <label class="checkbox-inline"><input id="notifSoundEnabled" type="checkbox" /> Звуковой сигнал</label>
          <label class="checkbox-inline"><input id="notifDesktopEnabled" type="checkbox" /> Уведомления на рабочий стол</label>
          <button type="button" class="btn btn-secondary btn-sm" onclick="requestDesktopNotificationPermission()">Разрешить в браузере</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="playNotificationSound(); toast('Тестовый сигнал', 'info')">Проверить звук</button>
        </div>
        <p id="notifDesktopStatus" class="notif-desktop-status muted"></p>
      </div>
      <div id="notifList" class="notif-list card"><p class="muted" style="padding:20px">Загрузка…</p></div>
    </div>`;
  bindNotifAlertSettings();
  await loadNotificationsList();
}

function reportQuery() {
  const params = new URLSearchParams();
  const from = document.getElementById("reportFrom")?.value;
  const to = document.getElementById("reportTo")?.value;
  const department = document.getElementById("reportDepartment")?.value;
  const type = document.getElementById("reportType")?.value;
  if (from) params.set("from_date", `${from}T00:00:00Z`);
  if (to) {
    const exclusive = new Date(`${to}T00:00:00Z`);
    exclusive.setUTCDate(exclusive.getUTCDate() + 1);
    params.set("to_date", exclusive.toISOString());
  }
  if (department) params.set("department_id", department);
  if (type) params.set("request_type_id", type);
  return params;
}

function reportTable(rows, section) {
  if (!rows.length) return `<div class="empty-state"><p>За выбранный период данных нет</p></div>`;
  const columns = section === "workload"
    ? [["name", "Исполнитель"], ["department", "Отдел"], ["total", "Всего"], ["active", "Активно"], ["closed", "Закрыто"], ["overdue", "Просрочено"], ["escalated", "Эскалации"], ["sla_met_pct", "SLA, %"], ["avg_resolution_hours", "Среднее время, ч"]]
    : [["name", section === "types" ? "Тип заявки" : "Отдел"], ["total", "Всего"], ["closed", "Закрыто"], ["overdue", "Просрочено"], ["escalated", "Эскалации"], ["sla_met_pct", "SLA, %"], ["avg_resolution_hours", "Среднее время, ч"]];
  return `<div class="table-wrap"><table class="table"><thead><tr>${columns.map(([, label]) => `<th>${label}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(row => `<tr>${columns.map(([key]) => `<td>${row[key] == null ? "—" : esc(String(row[key]))}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

async function loadReports() {
  const section = sessionStorage.getItem("reportSection") || "departments";
  const data = await api(`/api/reports/summary?${reportQuery()}`);
  const summary = document.getElementById("reportSummary");
  if (summary) summary.innerHTML = `
    ${kpiStatCell("Создано", data.summary.created)}
    ${kpiStatCell("Закрыто", data.summary.closed, "success")}
    ${kpiStatCell("Просрочено", data.summary.overdue, data.summary.overdue ? "danger" : "")}
    ${kpiStatCell("Эскалации", data.summary.escalated, data.summary.escalated ? "warning" : "")}
    ${kpiStatCell("SLA соблюдён", data.summary.sla_met_pct == null ? "—" : `${data.summary.sla_met_pct}%`)}`;
  let html;
  if (section === "comparison") {
    const labels = { created: "Создано", closed: "Закрыто", overdue: "Просрочено", escalated: "Эскалации" };
    html = `<div class="table-wrap"><table class="table"><thead><tr><th>Показатель</th><th>Текущий период</th><th>Предыдущий</th><th>Изменение</th></tr></thead><tbody>
      ${Object.entries(data.comparison).map(([key, row]) => `<tr><td>${labels[key]}</td><td>${row.current}</td><td>${row.previous}</td><td>${row.change > 0 ? "+" : ""}${row.change}${row.change_pct == null ? "" : ` (${row.change_pct}%)`}</td></tr>`).join("")}
    </tbody></table></div>`;
  } else {
    const rows = section === "types" ? data.sla_by_type : section === "workload" ? data.workload : data.sla_by_department;
    html = reportTable(rows, section);
  }
  document.getElementById("reportBody").innerHTML = html;
}

async function exportReportCsv() {
  const section = sessionStorage.getItem("reportSection") || "departments";
  const params = reportQuery();
  params.set("section", section);
  try {
    await downloadBlob(`/api/reports/export.csv?${params}`, `wiretech-${section}.csv`);
  } catch (err) {
    toast(err.message, "error");
  }
}

async function renderReports() {
  document.getElementById("pageTitle").textContent = "Внутренние отчёты";
  if (!state.departments.length) state.departments = await api("/api/departments");
  if (!state.requestTypes.length) state.requestTypes = await api("/api/request-types");
  const section = sessionStorage.getItem("reportSection") || "departments";
  const today = new Date();
  const monthAgo = new Date(today);
  monthAgo.setDate(monthAgo.getDate() - 30);
  const dateValue = d => d.toISOString().slice(0, 10);
  const tabs = [["departments", "SLA по отделам"], ["types", "SLA по типам"], ["workload", "Нагрузка и KPI"], ["comparison", "Сравнение периодов"]];
  document.getElementById("headerActions").innerHTML = `<button type="button" class="btn btn-secondary btn-sm" onclick="exportReportCsv()">Экспорт CSV</button>`;
  document.getElementById("pageContent").innerHTML = `
    <div class="kpi-page">
      <div class="kpi-toolbar card">
        <div id="reportSummary" class="kpi-summary-row">Загрузка…</div>
        <div class="kpi-filters">
          <label>С <input id="reportFrom" class="input" type="date" value="${dateValue(monthAgo)}" /></label>
          <label>По <input id="reportTo" class="input" type="date" value="${dateValue(today)}" /></label>
          <select id="reportDepartment" class="select"><option value="">Все отделы</option>${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}</select>
          <select id="reportType" class="select"><option value="">Все типы</option>${state.requestTypes.map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join("")}</select>
          <button type="button" class="btn btn-primary btn-sm" onclick="loadReports()">Применить</button>
        </div>
      </div>
      <div class="tabs">${tabs.map(([key, label]) => `<button type="button" class="tab${section === key ? " active" : ""}" onclick="sessionStorage.setItem('reportSection','${key}');renderRoute()">${label}</button>`).join("")}</div>
      <div id="reportBody" class="card"><p class="muted" style="padding:20px">Загрузка…</p></div>
    </div>`;
  await loadReports();
}

async function renderRoute() {
  renderNav();
  document.getElementById("headerActions").innerHTML = "";
  await loadNotifications();
  const hash = location.hash || "#inbox";
  if (hash.startsWith("#admin-") && currentUser?.role !== "admin") {
    toast("Раздел доступен только администратору", "error");
    if (location.hash !== "#inbox") location.hash = "#inbox";
    return renderInbox();
  }
  if (hash.startsWith("#request/")) return renderRequest(hash.slice(9));
  if (hash.startsWith("#project/")) return renderProject(hash.slice(9));
  if (hash.startsWith("#kpi/")) return renderKpiEmployee(hash.slice(5));
  switch (hash) {
    case "#inbox": return renderInbox();
    case "#new-request": return renderNewRequest();
    case "#kanban": return renderKanban();
    case "#calendar": return renderCalendar();
    case "#dashboard": return renderDashboard();
    case "#archive": return renderArchive();
    case "#kpi": return renderKpi();
    case "#reports": return renderReports();
    case "#chat": return renderChat();
    case "#notifications": return renderNotifications();
    case "#planner": return renderPlanner();
    case "#projects": return renderProjects();
    case "#profile": return renderProfile();
    case "#admin-users": return renderAdminUsers();
    case "#admin-departments": return renderAdminDepartments();
    case "#admin-types": return renderAdminTypes();
    case "#admin-audit": return renderAdminAudit();
    case "#admin-sla": return renderAdminSla();
    default: return renderInbox();
  }
}

async function ensureSession() {
  try {
    currentUser = await api("/api/auth/me");
    csrfToken = readCookie("wiretech_csrf");
    if (authToken) {
      authToken = "";
      localStorage.removeItem("wiretech_crm_token");
    }
    renderSidebarUser();
    hideLogin();
    return true;
  } catch { showLogin(); return false; }
}

document.getElementById("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const err = document.getElementById("loginError");
  err.classList.add("hidden");
  try {
    const data = await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({
        login: document.getElementById("loginInput").value,
        password: document.getElementById("passwordInput").value,
      }),
    });
    authToken = "";
    localStorage.removeItem("wiretech_crm_token");
    csrfToken = data.csrf_token || readCookie("wiretech_csrf");
    currentUser = data.user;
    await bootstrapApp();
  } catch (ex) {
    err.textContent = ex.message || "Ошибка входа";
    err.classList.remove("hidden");
  }
});

document.getElementById("logoutBtn").addEventListener("click", async () => {
  try { await api("/api/auth/logout", { method: "POST" }); } catch {}
  authToken = "";
  csrfToken = "";
  localStorage.removeItem("wiretech_crm_token");
  resetNotificationAlerts();
  showLogin();
});

window.addEventListener("hashchange", renderRoute);

async function bootstrapApp() {
  if (!(await ensureSession())) return;
  if (!location.hash) location.hash = "#inbox";
  await renderRoute();
  document.addEventListener("click", ensureNotificationAudio, { once: true });
  startNotificationPolling();
}

bootstrapApp();

/* Completion helpers */
function requireAdminClient() {
  if (currentUser?.role === "admin") return true;
  toast("Раздел доступен только администратору", "error");
  navigate("#inbox");
  return false;
}

function fieldInputHtml(field, value = "") {
  const id = `dyn-${field.name}`;
  const common = `id="${id}" data-dynamic-name="${field.name}" data-dynamic-type="${field.type}"${field.required ? " required" : ""}`;
  if (field.type === "textarea") return `<textarea class="textarea" ${common} minlength="${field.min_length ?? ""}" maxlength="${field.max_length ?? ""}">${esc(value)}</textarea>`;
  if (field.type === "select") return `<select class="select" ${common}><option value="">— выберите —</option>${(field.options || []).map(o => `<option value="${esc(o.value)}"${value === o.value ? " selected" : ""}>${esc(o.label)}</option>`).join("")}</select>`;
  if (field.type === "checkbox") return `<input type="checkbox" ${common}${value ? " checked" : ""} />`;
  if (field.type === "file") return `<input class="input" type="text" ${common} value="${esc(value)}" placeholder="ID или название вложения" /><span class="field-hint">Загрузите файл во вложения заявки после сохранения и укажите здесь безопасную ссылку/название. Содержимое файла в JSON не сохраняется.</span>`;
  const type = field.type === "number" ? "number" : field.type === "date" ? "date" : "text";
  return `<input class="input" type="${type}" ${common} value="${esc(value)}"${field.min != null ? ` min="${field.min}"` : ""}${field.max != null ? ` max="${field.max}"` : ""}${field.min_length != null ? ` minlength="${field.min_length}"` : ""}${field.max_length != null ? ` maxlength="${field.max_length}"` : ""} />`;
}

function dynamicFieldsHtml(schema, values = {}) {
  const fields = schema?.fields || [];
  return fields.length ? fields.map(f => `<label class="field"><span>${esc(f.label)}${f.required ? " *" : ""}</span>${fieldInputHtml(f, values[f.name])}</label>`).join("") : '<p class="muted">У этого типа нет дополнительных полей</p>';
}
function renderNewDynamicFields() {
  const type = state.requestTypes.find(t => t.id === document.getElementById("nrType")?.value);
  const el = document.getElementById("nrDynamicFields");
  if (el) el.innerHTML = dynamicFieldsHtml(type?.form_schema_json);
}
function collectDynamicForm(containerId) {
  const result = {};
  document.querySelectorAll(`#${containerId} [data-dynamic-name]`).forEach(el => {
    const type = el.dataset.dynamicType;
    result[el.dataset.dynamicName] = type === "checkbox" ? el.checked : type === "number" && el.value !== "" ? Number(el.value) : el.value;
  });
  return result;
}
function dynamicValuesHtml(schema, values) {
  const fields = schema?.fields || [];
  if (!fields.length) return "";
  return `<div style="margin-top:16px"><h4>Дополнительные данные</h4><dl>${fields.map(f => {
    let value = values?.[f.name];
    if (f.type === "checkbox") value = value ? "Да" : "Нет";
    if (f.type === "select") value = f.options?.find(o => o.value === value)?.label || value;
    return `<div class="dynamic-value"><dt>${esc(f.label)}</dt><dd>${esc(value == null || value === "" ? "—" : String(value))}</dd></div>`;
  }).join("")}</dl></div>`;
}
function openDynamicEdit(number){const r=window._currentRequest;if(!r)return;openModal("Дополнительные поля",`<div id="editDynamicFields" class="dynamic-fields">${dynamicFieldsHtml(r.form_schema_snapshot_json,r.form_data_json)}</div>`,`<button class="btn btn-secondary" onclick="closeModal()">Отмена</button><button class="btn btn-primary" onclick="saveDynamicEdit('${number}')">Сохранить</button>`);}
async function saveDynamicEdit(number){try{await api(`/api/requests/${number}`,{method:"PATCH",body:JSON.stringify({form_data_json:collectDynamicForm("editDynamicFields")})});closeModal();renderRoute();}catch(e){toast(e.message,"error");}}
function addNewChecklistRow() {
  document.getElementById("nrChecklist")?.insertAdjacentHTML("beforeend", `<div class="check-row"><input class="input" maxlength="512" placeholder="Пункт чек-листа" /><button type="button" class="btn btn-danger btn-sm" onclick="this.parentElement.remove()">×</button></div>`);
}

function checklistHtml(number, items) {
  return items.length ? items.map(i => `<div class="check-row"><input type="checkbox" ${i.is_done ? "checked" : ""} onchange="toggleChecklist('${number}','${i.id}',this.checked)" /><span>${esc(i.title)}</span><button class="btn btn-danger btn-sm" onclick="deleteChecklist('${number}','${i.id}')">×</button></div>`).join("") : '<p class="muted">Нет пунктов</p>';
}
async function addChecklistItem(number) {
  openModal("Новый пункт", '<label class="field"><span>Текст</span><input id="checkTitle" class="input" maxlength="512" /></label>', '<button class="btn btn-secondary" onclick="closeModal()">Отмена</button><button class="btn btn-primary" onclick="saveChecklistItem(\''+number+'\')">Добавить</button>');
}
async function saveChecklistItem(number) {
  const title = document.getElementById("checkTitle").value.trim(); if (!title) return toast("Введите текст пункта", "error");
  await api(`/api/requests/${number}/checklist`, { method:"POST", body:JSON.stringify({title}) }); closeModal(); renderRoute();
}
async function toggleChecklist(number,id,is_done) { try { await api(`/api/requests/${number}/checklist/${id}`, {method:"PATCH",body:JSON.stringify({is_done})}); } catch(e){ toast(e.message,"error"); renderRoute(); } }
async function deleteChecklist(number,id) { if (!await confirmModal("Удалить пункт чек-листа?","Удаление",true)) return; await api(`/api/requests/${number}/checklist/${id}`,{method:"DELETE"}); renderRoute(); }
function watchersHtml(number, watchers) { return watchers.length ? watchers.map(w => `<span class="watcher-chip">${esc(w.display_name || "Пользователь")}<button class="modal-close" aria-label="Удалить" onclick="removeWatcher('${number}','${w.user_id}')">×</button></span>`).join("") : '<span class="muted">Нет наблюдателей</span>'; }
async function openWatcherModal(number) {
  const users = await loadDmCandidates();
  openModal("Добавить наблюдателя", `<select id="watcherUser" class="select">${users.map(u=>`<option value="${u.id}">${esc(u.display_name)}</option>`).join("")}</select>`, `<button class="btn btn-secondary" onclick="closeModal()">Отмена</button><button class="btn btn-primary" onclick="addWatcher('${number}')">Добавить</button>`);
}
async function addWatcher(number){ const user_id=document.getElementById("watcherUser")?.value;if(!user_id)return toast("Нет доступных пользователей","error");await api(`/api/requests/${number}/watchers`,{method:"POST",body:JSON.stringify({user_id})});closeModal();renderRoute();}
async function removeWatcher(number,id){if(!await confirmModal("Удалить наблюдателя?"))return;await api(`/api/requests/${number}/watchers/${id}`,{method:"DELETE"});renderRoute();}

function canDeleteAttachment(a) { return currentUser?.role === "admin" || currentUser?.role === "management" || a.uploaded_by === currentUser?.id || window._currentRequest?.assignee_id === currentUser?.id || window._currentRequest?.head_id === currentUser?.id; }
function requestAttachmentsHtml(number, items, editable) {
  return items.length ? items.map(a => `<div class="attachment-card" data-request-att="${a.id}"><div id="requestImg-${a.id}"></div><button class="attachment-name" data-name="${esc(a.filename)}" onclick="downloadRequestFile('${number}','${a.id}',this.dataset.name)">${esc(a.filename)}</button><small class="muted">${formatFileSize(a.size)}</small>${editable && canDeleteAttachment(a) ? `<button class="btn btn-danger btn-sm attachment-delete" onclick="deleteRequestAttachment('${number}','${a.id}')">×</button>`:""}</div>`).join("") : '<p class="muted">Файлов нет</p>';
}
async function loadRequestAttachmentPreviews(number, items) {
  for (const a of items) {
    if (!String(a.mime||"").startsWith("image/")) continue;
    try { const url=await authBlobUrl(`/api/requests/${number}/attachments/${a.id}/file`); secureObjectUrls.add(url); const el=document.getElementById(`requestImg-${a.id}`); if(el)el.innerHTML=`<img src="${url}" class="attachment-preview" alt="${esc(a.filename)}" onclick="openStageImage('${url}')" />`; } catch {}
  }
}
async function downloadRequestFile(n,id,name){try{await downloadBlob(`/api/requests/${n}/attachments/${id}/file`,name);}catch(e){toast(e.message,"error");}}
async function deleteRequestAttachment(n,id){if(!await confirmModal("Удалить вложение?","Удаление",true))return;try{await api(`/api/requests/${n}/attachments/${id}`,{method:"DELETE"});toast("Вложение удалено","success");renderRoute();}catch(e){toast(e.message,"error");}}

function openActionCommentModal(number, action) {
  const label=action==="reject"?"Причина отклонения":"Комментарий для доработки";
  openModal(label,`<textarea id="actionComment" class="textarea" rows="4" maxlength="5000" required></textarea>`,`<button class="btn btn-secondary" onclick="closeModal()">Отмена</button><button class="btn ${action==="reject"?"btn-danger":"btn-warning"}" onclick="submitActionComment('${number}','${action}')">Продолжить</button>`);
}
async function submitActionComment(number,action){const comment=document.getElementById("actionComment").value.trim();if(!comment)return toast("Комментарий обязателен","error");try{await api(`/api/requests/${number}/${action}`,{method:"POST",body:JSON.stringify({comment})});closeModal();renderRoute();}catch(e){toast(e.message,"error");}}

function filterKanban(){const q=(document.getElementById("kanbanSearch")?.value||"").toLowerCase();const dept=document.getElementById("kanbanDept")?.value||"";sessionStorage.setItem("kanbanQuery",q);sessionStorage.setItem("kanbanDept",dept);document.querySelectorAll(".kanban-col").forEach(col=>{let count=0;col.querySelectorAll(".req-card").forEach(card=>{const show=(!q||card.dataset.search.includes(q))&&(!dept||card.dataset.dept===dept);card.classList.toggle("hidden",!show);if(show)count++;});const title=col.querySelector(".kanban-col-title");if(title)title.textContent=`${STATUS_LABELS[col.dataset.status]} · ${count}`;});}
function kanbanDragOver(e){e.preventDefault();e.currentTarget.classList.add("drag-over");}
async function kanbanDrop(e,status){e.preventDefault();e.currentTarget.classList.remove("drag-over");const number=e.dataTransfer.getData("text/plain");const r=(window._kanbanRequests||[]).find(x=>x.number===number);if(!r||r.status===status)return;const map={accepted:"accept",assigned:r.allowed_actions?.includes("take")?"take":"assign",in_progress:"start",review:"submit-review",completed:"approve",closed:"close",rejected:"reject",revision:"revision"};const action=map[status];if(!action||!r.allowed_actions?.includes(action)){toast("Этот переход недоступен. Откройте заявку для выбора действия.","error");return;}if(["assign","reject","revision"].includes(action)){navigate(`#request/${number}`);setTimeout(()=>action==="assign"?openAssignModal(number):openActionCommentModal(number,action),200);return;}await doAction(number,action);}

function schemaBuilderHtml(fields){return fields.map(f=>schemaRowHtml(f)).join("");}
function schemaRowHtml(f={}){const types={text:"Текст",textarea:"Многострочный",number:"Число",select:"Список",checkbox:"Флажок",date:"Дата",file:"Файл"};return `<div class="schema-row"><input class="input schema-name" value="${esc(f.name||"")}" placeholder="field_name" pattern="[A-Za-z][A-Za-z0-9_]*" required><input class="input schema-label" value="${esc(f.label||"")}" placeholder="Название поля" required><select class="select schema-type" onchange="this.closest('.schema-row').querySelector('.schema-options').classList.toggle('hidden',this.value!=='select')">${Object.entries(types).map(([k,v])=>`<option value="${k}"${f.type===k?" selected":""}>${v}</option>`).join("")}</select><label><input class="schema-required" type="checkbox"${f.required?" checked":""}> обязательное</label><button type="button" class="btn btn-danger btn-sm" onclick="this.closest('.schema-row').remove()">×</button><input class="input schema-options${f.type==="select"?"":" hidden"}" value="${esc((f.options||[]).map(o=>`${o.value}:${o.label}`).join(", "))}" placeholder="вариант:Название, другой:Другой"></div>`;}
function addSchemaField(id){document.getElementById(id)?.insertAdjacentHTML("beforeend",schemaRowHtml({type:"text"}));}
function collectSchemaBuilder(id){return {fields:[...document.querySelectorAll(`#${id} .schema-row`)].map(row=>{const type=row.querySelector(".schema-type").value;const f={name:row.querySelector(".schema-name").value.trim(),label:row.querySelector(".schema-label").value.trim(),type,required:row.querySelector(".schema-required").checked};if(type==="select")f.options=row.querySelector(".schema-options").value.split(",").map(x=>x.trim()).filter(Boolean).map(x=>{const [value,...label]=x.split(":");return {value:value.trim(),label:(label.join(":")||value).trim()};});return f;})};}

function deptOptions(selected){return `<option value="">— без отдела —</option>${state.departments.map(d=>`<option value="${d.id}"${d.id===selected?" selected":""}>${esc(d.name)}</option>`).join("")}`;}
function roleOptions(selected){return Object.entries(ROLE_LABELS).map(([k,v])=>`<option value="${k}"${k===selected?" selected":""}>${v}</option>`).join("");}
function openEditUser(id){const u=state.users.find(x=>x.id===id);if(!u)return;openModal("Изменить пользователя",`<div class="form-stack"><label class="field"><span>Имя</span><input id="euName" class="input" value="${esc(u.display_name)}"></label><label class="field"><span>Роль</span><select id="euRole" class="select">${roleOptions(u.role)}</select></label><label class="field"><span>Отдел</span><select id="euDept" class="select">${deptOptions(u.department_id)}</select></label><label class="field"><span>Новый пароль (необязательно)</span><input id="euPass" type="password" class="input" minlength="8" autocomplete="new-password"></label><label class="checkbox-label"><input id="euActive" type="checkbox"${u.is_active?" checked":""}> Активен</label></div>`,`<button class="btn btn-secondary" onclick="closeModal()">Отмена</button><button class="btn btn-primary" onclick="saveEditUser('${id}')">Сохранить</button>`);}
async function saveEditUser(id){const body={display_name:document.getElementById("euName").value.trim(),role:document.getElementById("euRole").value,department_id:document.getElementById("euDept").value||null,is_active:document.getElementById("euActive").checked};const pass=document.getElementById("euPass").value;if(pass)body.password=pass;try{await api(`/api/users/${id}`,{method:"PATCH",body:JSON.stringify(body)});closeModal();toast("Пользователь обновлён","success");renderRoute();}catch(e){toast(e.message,"error");}}
async function deactivateUser(id){if(!await confirmModal("Деактивировать пользователя и завершить его сессии?","Деактивация",true))return;try{await api(`/api/users/${id}`,{method:"DELETE"});renderRoute();}catch(e){toast(e.message,"error");}}
async function reactivateUser(id){await api(`/api/users/${id}`,{method:"PATCH",body:JSON.stringify({is_active:true})});renderRoute();}

async function renderAdminDepartments(){if(!requireAdminClient())return;document.getElementById("pageTitle").textContent="Отделы";const [depts,users]=await Promise.all([api("/api/departments"),api("/api/users")]);state.departments=depts;state.users=users;document.getElementById("pageContent").innerHTML=`<div class="card-grid card-grid-2"><div class="card"><h3 class="card-title">Отделы</h3>${depts.map(d=>`<div class="list-row"><span><strong>${esc(d.name)}</strong><br><span class="list-muted">${esc(d.code)} · ${esc(d.head_name||"руководитель не назначен")}</span></span><span class="admin-actions"><button class="btn btn-secondary btn-sm" onclick="openDepartmentModal('${d.id}')">Изменить</button><button class="btn btn-danger btn-sm" onclick="deleteDepartment('${d.id}')">Удалить</button></span></div>`).join("")}</div><div class="card"><h3 class="card-title">Новый отдел</h3>${departmentFormHtml()}<button class="btn btn-primary" onclick="saveDepartment()">Создать</button></div></div>`;}
function departmentFormHtml(d={}){const users=state.users.filter(u=>u.is_active&&(!d.id||u.department_id===d.id));return `<div class="form-stack"><label class="field"><span>Код</span><input id="deptCode" class="input" value="${esc(d.code||"")}" pattern="[A-Za-z0-9_-]+" required></label><label class="field"><span>Название</span><input id="deptName" class="input" value="${esc(d.name||"")}" required></label><label class="field"><span>Руководитель (из сотрудников отдела)</span><select id="deptHead" class="select"><option value="">— не назначен —</option>${users.map(u=>`<option value="${u.id}"${u.id===d.head_id?" selected":""}>${esc(u.display_name)}</option>`).join("")}</select></label></div>`;}
function openDepartmentModal(id){const d=state.departments.find(x=>x.id===id);openModal("Изменить отдел",departmentFormHtml(d),`<button class="btn btn-secondary" onclick="closeModal()">Отмена</button><button class="btn btn-primary" onclick="saveDepartment('${id}')">Сохранить</button>`);}
async function saveDepartment(id=null){const body={code:document.getElementById("deptCode").value.trim(),name:document.getElementById("deptName").value.trim(),head_id:document.getElementById("deptHead").value||null};try{await api(id?`/api/departments/${id}`:"/api/departments",{method:id?"PUT":"POST",body:JSON.stringify(body)});state.departments=[];closeModal();renderRoute();}catch(e){toast(e.message,"error");}}
async function deleteDepartment(id){if(!await confirmModal("Удалить отдел? Используемые отделы удалить нельзя.","Удаление",true))return;try{await api(`/api/departments/${id}`,{method:"DELETE"});state.departments=[];renderRoute();}catch(e){toast(e.message,"error");}}

function slaFormHtml(r){const types=window._slaTypes||[];const statuses=["submitted","accepted","assigned","in_progress","review","revision","completed"];return `<div class="form-stack"><label class="field"><span>Тип заявки</span><select id="slaType" class="select"><option value="">Глобальное правило</option>${types.map(t=>`<option value="${t.id}"${r?.request_type_id===t.id?" selected":""}>${esc(t.name)}</option>`).join("")}</select></label><label class="field"><span>Статус</span><select id="slaStatus" class="select"><option value="">Все статусы</option>${statuses.map(s=>`<option value="${s}"${r?.status===s?" selected":""}>${STATUS_LABELS[s]}</option>`).join("")}</select></label><label class="field"><span>Лимит, часов</span><input id="slaLimit" type="number" class="input" min="1" max="8760" value="${r?.limit_hours||8}"></label><label class="field"><span>Предупреждение, %</span><input id="slaWarn" type="number" class="input" min="1" max="99" value="${r?.warning_pct||75}"></label><label class="field"><span>Эскалация, %</span><input id="slaEsc" type="number" class="input" min="100" max="1000" value="${r?.escalation_pct||150}"></label><label class="field"><span>Кому эскалировать</span><select id="slaRole" class="select">${roleOptions(r?.escalate_to_role||"management")}</select></label></div>`;}
function openSlaModal(id){const r=(window._slaRules||[]).find(x=>x.id===id);openModal("Изменить SLA",slaFormHtml(r),`<button class="btn btn-secondary" onclick="closeModal()">Отмена</button><button class="btn btn-primary" onclick="saveSla('${id}')">Сохранить</button>`);}
async function saveSla(id=null){const type=document.getElementById("slaType").value;const body={request_type_id:type||null,status:type?(document.getElementById("slaStatus").value||null):null,limit_hours:Number(document.getElementById("slaLimit").value),warning_pct:Number(document.getElementById("slaWarn").value),escalation_pct:Number(document.getElementById("slaEsc").value),escalate_to_role:document.getElementById("slaRole").value};try{await api(id?`/api/admin/sla/${id}`:"/api/admin/sla",{method:id?"PATCH":"POST",body:JSON.stringify(body)});closeModal();renderRoute();}catch(e){toast(e.message,"error");}}
async function deleteSla(id){if(!await confirmModal("Удалить правило SLA?","Удаление",true))return;await api(`/api/admin/sla/${id}`,{method:"DELETE"});renderRoute();}

function auditQuery(){const p=new URLSearchParams();const map={auditFrom:"from_date",auditTo:"to_date",auditActor:"actor",auditAction:"action",auditEntity:"entity_id"};for(const[id,key]of Object.entries(map)){const v=document.getElementById(id)?.value;if(v)p.set(key,id==="auditFrom"||id==="auditTo"?new Date(v).toISOString():v);}return p.toString();}
async function loadAuditRows(e){e?.preventDefault();try{const rows=await api(`/api/audit?${auditQuery()}`);const el=document.getElementById("auditRows");if(el)el.innerHTML=rows.length?rows.map(r=>`<tr><td>${new Date(r.at).toLocaleString("ru")}</td><td>${esc(r.actor_login||"—")}</td><td><code>${esc(r.action)}</code></td><td>${esc(r.entity_id||"—")}</td></tr>`).join(""):'<tr><td colspan="4">Нет событий</td></tr>';}catch(err){toast(err.message,"error");}}
async function exportAuditCsv(){try{await downloadBlob(`/api/audit/export.csv?${auditQuery()}`,"audit.csv");}catch(e){toast(e.message,"error");}}

async function loadDmCandidates(){if(state.users.length)return state.users.filter(u=>u.is_active&&u.id!==currentUser?.id);try{if(currentUser?.role==="admin")state.users=await api("/api/users");else if(currentUser?.department_id)state.users=await api(`/api/users/department/${currentUser.department_id}`);else state.users=[];}catch{state.users=[];}return state.users.filter(u=>u.is_active!==false&&u.id!==currentUser?.id);}
async function openDmModal(){const users=await loadDmCandidates();openModal("Личное сообщение",users.length?`<select id="dmUser" class="select">${users.map(u=>`<option value="${u.id}">${esc(u.display_name)}</option>`).join("")}</select>`:'<p class="muted">Список сотрудников недоступен для вашей роли/отдела.</p>',users.length?'<button class="btn btn-secondary" onclick="closeModal()">Отмена</button><button class="btn btn-primary" onclick="createDm()">Открыть чат</button>':'<button class="btn btn-secondary" onclick="closeModal()">Закрыть</button>');}
async function createDm(){const user_id=document.getElementById("dmUser").value;const ch=await api("/api/chats/channels/dm",{method:"POST",body:JSON.stringify({user_id})});closeModal();await renderChat();openChat(ch.id,ch.name);}
function setChatStatus(text,online){const el=document.getElementById("chatStatus");if(el){el.textContent=text;el.classList.toggle("online",online);el.classList.toggle("offline",!online);}}
async function loadOlderChat(){const id=window._activeChat;if(!id)return;const msgs=await api(`/api/chats/channels/${id}/messages?limit=50&offset=${window._chatOffset||0}`);window._chatOffset=(window._chatOffset||0)+msgs.length;const box=document.getElementById("chatMessages");const btn=box?.querySelector(".load-older");if(btn){btn.insertAdjacentHTML("beforebegin",msgs.map(chatMessageHtml).join(""));if(msgs.length<50)btn.remove();}}

function startNotificationPolling(){clearTimeout(notificationTimer);const tick=async()=>{if(document.visibilityState==="hidden"){notificationTimer=setTimeout(tick,60000);return;}await loadNotifications();notificationTimer=setTimeout(tick,notificationBackoff);};notificationTimer=setTimeout(tick,3000);}
document.addEventListener("visibilitychange",()=>{if(document.visibilityState==="visible"){ensureNotificationAudio();loadNotifications();startNotificationPolling();}});

function setSidebarOpen(open){document.getElementById("sidebar")?.classList.toggle("is-open",open);document.getElementById("sidebarBackdrop")?.classList.toggle("hidden",!open);document.getElementById("menuBtn")?.setAttribute("aria-expanded",String(open));}
document.getElementById("menuBtn")?.addEventListener("click",()=>setSidebarOpen(!document.getElementById("sidebar")?.classList.contains("is-open")));
document.getElementById("sidebarBackdrop")?.addEventListener("click",()=>setSidebarOpen(false));
document.getElementById("mainNav")?.addEventListener("click",e=>{if(e.target.closest("a"))setSidebarOpen(false);});
document.getElementById("modalOverlay")?.addEventListener("click",e=>{if(e.target.id==="modalOverlay")closeModal();});
document.addEventListener("keydown",e=>{if(e.key==="Escape"){closeModal();setSidebarOpen(false);hideUserProfile();}});
window.addEventListener("beforeunload",()=>{secureObjectUrls.forEach(URL.revokeObjectURL);if(chatSocket)chatSocket.close();});
async function hydrateSecureImages(root=document){const images=[...(root.matches?.("img[data-secure-src]:not([data-secure-loaded])")?[root]:[]),...root.querySelectorAll("img[data-secure-src]:not([data-secure-loaded])")];for(const img of images){img.dataset.secureLoaded="1";try{const url=await authBlobUrl(img.dataset.secureSrc);secureObjectUrls.add(url);img.src=url;}catch{img.remove();}}}
new MutationObserver(records=>records.forEach(r=>r.addedNodes.forEach(n=>{if(n.nodeType===1)hydrateSecureImages(n);}))).observe(document.body,{childList:true,subtree:true});
hydrateSecureImages();
