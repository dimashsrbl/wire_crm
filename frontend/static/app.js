/* WireFlow */
function readCookie(name) {
  const prefix = `${encodeURIComponent(name)}=`;
  const item = document.cookie.split("; ").find((part) => part.startsWith(prefix));
  return item ? decodeURIComponent(item.slice(prefix.length)) : "";
}

// Kept only long enough to migrate sessions created by older frontend builds.
let authToken = localStorage.getItem("wiretech_crm_token") || "";
let csrfToken = readCookie("wiretech_csrf");
let currentUser = null;
let state = { departments: [], requestTypes: [], users: [], staffPositions: [], notifications: [], projectCapabilities: null };
let chatSocket = null;
let chatUnreadPollTimer = null;
let activeRequests = 0;
let loadingShowTimer = null;
const LOADING_SHOW_DELAY_MS = 450;
const pendingMutations = new Set();
let notificationTimer = null;
let notificationBackoff = 15000;
let notificationAlertsPrimed = false;
const seenNotificationIds = new Set();
let notificationAudioCtx = null;
let chatReconnectTimer = null;
let chatReconnectAttempt = 0;
const secureObjectUrls = new Set();

const THEME_KEY = "wiretech-theme";

function getStoredTheme() {
  const v = localStorage.getItem(THEME_KEY);
  return v === "light" || v === "dark" || v === "system" ? v : "system";
}

function resolveColorScheme(theme) {
  if (theme === "dark") return "dark";
  if (theme === "light") return "light";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function applyAppTheme(theme) {
  const mode = theme === "light" || theme === "dark" || theme === "system" ? theme : "system";
  const scheme = resolveColorScheme(mode);
  document.documentElement.setAttribute("data-theme", mode);
  document.documentElement.setAttribute("data-color-scheme", scheme);
  document.documentElement.style.colorScheme = scheme;
  document.querySelectorAll("[data-theme-set]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.getAttribute("data-theme-set") === mode);
  });
}

function setAppTheme(theme) {
  const mode = theme === "light" || theme === "dark" ? theme : "system";
  localStorage.setItem(THEME_KEY, mode);
  applyAppTheme(mode);
}

function initAppTheme() {
  applyAppTheme(getStoredTheme());
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  const onChange = () => {
    if (getStoredTheme() === "system") applyAppTheme("system");
  };
  if (mq.addEventListener) mq.addEventListener("change", onChange);
  else if (mq.addListener) mq.addListener(onChange);
}

const STATUS_LABELS = {
  draft: "Черновик", submitted: "Отправлено", accepted: "Принято", assigned: "Назначено",
  in_progress: "В работе", review: "На проверке", revision: "Доработка", completed: "Выполнено",
  closed: "Закрыто", rejected: "Отклонено"
};
const PRIORITY_LABELS = { low: "Низкий", normal: "Обычный", high: "Высокий", urgent: "Срочный", critical: "Критический" };

/** Верхнеуровневые типы создания заявки. Новые типы — сюда (+ route/handler). */
const DOCUMENT_CREATE_KINDS = [
  {
    code: "pr",
    label: "PR",
    description: "Заявка на закупку (Purchase Requisition) с согласованием и бланком Word",
    route: "#pr/new",
  },
  {
    code: "ncr",
    label: "NCR",
    description: "Протокол о несоответствии (ПНС): ОТК → технологи → закрытие",
    route: "#ncr/new",
    otkOnly: true,
  },
  {
    code: "mr",
    label: "ПЗ",
    description: "Производственное задание (MR): любой сотрудник может создать → согласование → печать",
    route: "#mr/new",
  },
  {
    code: "dr",
    label: "ЗР КТД",
    description: "Запрос на разработку КТД (DR): технолог / ОТК → PM → техдир → конструкторы",
    route: "#dr/new",
    techOnly: true,
  },
  {
    code: "dwg",
    label: "Чертёж",
    description: "Согласование чертежа: конструктор → ведущий → технолог → конфигуратор (ведущий/нач. отдела — сразу к технологу)",
    route: "#dwg/new",
    designOnly: true,
  },
  {
    code: "redline",
    label: "Red Line",
    description: "Red Line: технолог → ведущий конструктор → конфигуратор",
    route: "#redline/new",
    techOnly: true,
  },
  {
    code: "rw",
    label: "Rework",
    description: "Переделка (RW): технолог → ОТК → PM → техдир → цех → мастер → ОТК",
    route: "#rw/new",
    techOnly: true,
  },
  {
    code: "other",
    label: "Другое",
    description: "Обычная заявка в отдел: склад, производство, ОТК и др.",
    route: "#new-request/other",
  },
];

/** Доски/модули документов — вход через #forms (канбан/список выбранного типа). */
const FORM_BOARD_KINDS = [
  {
    code: "ncr",
    label: "NCR",
    description: "Протоколы о несоответствии: канбан по этапам",
    route: "#ncr",
    flag: "ncr",
  },
  {
    code: "mr",
    label: "ПЗ",
    description: "Производственные задания: согласование и скан техдира",
    route: "#mr",
    flag: "mr",
  },
  {
    code: "dr",
    label: "ЗР КТД",
    description: "Запросы на разработку КТД",
    route: "#dr",
    flag: "dr",
  },
  {
    code: "dwg",
    label: "Чертежи",
    description: "Согласование чертежей",
    route: "#dwg",
    flag: "dwg",
  },
  {
    code: "redline",
    label: "Red Line",
    description: "Red Line: технолог → ведущий → конфигуратор",
    route: "#redline",
    flag: "redline",
  },
  {
    code: "rw",
    label: "Rework",
    description: "Переделки: ОТК → цех → ОТК",
    route: "#rw",
    flag: "rw",
  },
  {
    code: "wh",
    label: "Склад",
    description: "Запросы на склад",
    route: "#wh",
    flag: "wh",
  },
  {
    code: "ack",
    label: "Лист ознакомления",
    description: "Приказ + подписи сотрудников",
    route: "#ack",
    flag: "ack",
  },
];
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
const PROJECT_MEMBER_ROLE_LABELS = { owner: "Владелец", manager: "Менеджер", member: "Участник", viewer: "Наблюдатель" };
const PROJECT_DEPT_ROLE_LABELS = { owner: "Владелец", contributor: "Участвует", observer: "Наблюдает" };
const ROLE_LABELS = { admin: "Администратор", management: "Руководство", head: "Руководитель отдела", employee: "Сотрудник" };

function authHeaders(extra = {}) {
  const h = { ...extra };
  if (authToken) h["Authorization"] = `Bearer ${authToken}`;
  if (csrfToken) h["X-CSRF-Token"] = csrfToken;
  return h;
}

function formatApiErrorDetail(detail) {
  if (!detail) return "";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((item) => {
      if (typeof item === "string") return item;
      if (item && typeof item === "object") {
        const loc = Array.isArray(item.loc) ? item.loc.filter((part) => part !== "body").join(".") : "";
        const msg = item.msg || item.message || "";
        return loc ? `${loc}: ${msg}` : msg;
      }
      return String(item);
    }).filter(Boolean).join("; ");
  }
  if (typeof detail === "object") {
    if (typeof detail.message === "string") return detail.message;
    if (typeof detail.msg === "string") return detail.msg;
    try { return JSON.stringify(detail); } catch { return String(detail); }
  }
  return String(detail);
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
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const detailMsg = formatApiErrorDetail(data?.detail) || text || res.statusText;
    // Не подменяем осмысленный 403 общим «нет прав» (FaceID, статусы и т.п.)
    if (res.status === 403 && !detailMsg) {
      toast("У вас нет прав для этой операции", "error");
    }
    throw new Error(detailMsg || "Ошибка запроса");
  }
  return data;
}

function setGlobalLoading(on) {
  activeRequests = Math.max(0, activeRequests + (on ? 1 : -1));
  const el = document.getElementById("globalLoading");
  if (!el) return;
  // Не мигать на быстрых запросах — показывать только если ответ > ~450 мс
  if (activeRequests === 0) {
    if (loadingShowTimer) {
      clearTimeout(loadingShowTimer);
      loadingShowTimer = null;
    }
    el.classList.add("hidden");
    return;
  }
  if (!loadingShowTimer && el.classList.contains("hidden")) {
    loadingShowTimer = setTimeout(() => {
      loadingShowTimer = null;
      if (activeRequests > 0) el.classList.remove("hidden");
    }, LOADING_SHOW_DELAY_MS);
  }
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
const PREVIEW_MIME_BY_EXT = {
  pdf: "application/pdf",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  gif: "image/gif",
  webp: "image/webp",
  bmp: "image/bmp",
  svg: "image/svg+xml",
  txt: "text/plain; charset=utf-8",
  csv: "text/csv; charset=utf-8",
  json: "application/json",
  mp4: "video/mp4",
};

function previewMimeFor(filename) {
  const ext = String(filename || "").split(".").pop().toLowerCase();
  return PREVIEW_MIME_BY_EXT[ext] || "";
}

/** Показ файла: картинка — в модалке, остальное — в новой вкладке. */
async function showBlobPreview(blob, filename) {
  let data = blob;
  // Многие эндпоинты отдают octet-stream — иначе браузер скачает файл вместо просмотра.
  const wanted = previewMimeFor(filename);
  if (wanted && (!data.type || data.type === "application/octet-stream")) {
    data = new Blob([await data.arrayBuffer()], { type: wanted });
  }
  const objUrl = URL.createObjectURL(data);
  secureObjectUrls.add(objUrl);
  const forget = (ms) => setTimeout(() => { URL.revokeObjectURL(objUrl); secureObjectUrls.delete(objUrl); }, ms);
  if (data.type.startsWith("image/")) {
    openModal(
      filename || "Файл",
      `<img src="${objUrl}" class="file-preview-image" alt="${esc(filename || "Файл")}" />`,
      `<button type="button" class="btn btn-secondary" onclick="closeModal()">Закрыть</button>`
    );
    document.querySelector(".modal")?.classList.add("modal-wide");
    forget(300000);
    return;
  }
  if (!window.open(objUrl, "_blank", "noopener")) {
    toast("Браузер заблокировал окно — разрешите всплывающие окна для просмотра файлов", "error");
  }
  forget(60000);
}

/** Клик по имени загруженного файла. */
async function openFilePreview(url, filename) {
  try {
    const res = await fetch(url, { credentials: "same-origin", headers: authHeaders() });
    if (!res.ok) {
      let detail = "";
      try { detail = (await res.json())?.detail || ""; } catch {}
      if (Array.isArray(detail)) detail = detail.map(x => x.msg || x).join("; ");
      throw new Error(detail || (res.status === 403 ? "Нет прав на открытие" : "Не удалось открыть файл"));
    }
    await showBlobPreview(await res.blob(), filename);
  } catch (e) {
    toast(e.message || "Не удалось открыть файл", "error");
  }
}

/** Просмотр выбранного, но ещё не загруженного файла — проверить, что выбран тот самый. */
async function openLocalFilePreview(file) {
  if (!file) return toast("Файл не выбран", "error");
  try {
    await showBlobPreview(file, file.name);
  } catch (e) {
    toast(e.message || "Не удалось открыть файл", "error");
  }
}

/** Ссылка «открыть файл» с готовой разметкой внутри (когда подпись уже подсвечена/размечена). */
function fileOpenLinkHtml(url, filename, innerHtml) {
  const safeUrl = JSON.stringify(url);
  const safeName = JSON.stringify(filename || "download");
  return `<a href="#" class="file-open-link" title="Открыть файл" onclick='event.preventDefault();event.stopPropagation();openFilePreview(${safeUrl}, ${safeName})'>${innerHtml}</a>`;
}

/** Имя файла как ссылка: клик открывает файл, чтобы сразу видеть, что загрузили. */
function fileOpenLink(url, filename, label) {
  return fileOpenLinkHtml(url, filename, esc(label || filename || "файл"));
}

/** Миниатюра вложения: клик по картинке открывает её в полном размере. */
function attachmentThumbLink(url, filename, maxHeight = 120) {
  const safeUrl = JSON.stringify(url);
  const safeName = JSON.stringify(filename || "файл");
  return `<a href="#" class="att-thumb" title="Открыть файл" onclick='event.preventDefault();openFilePreview(${safeUrl}, ${safeName})'><img src="${esc(url)}" alt="${esc(filename || "")}" style="max-width:200px;max-height:${maxHeight}px;display:block;border-radius:4px;object-fit:contain" /></a>`;
}

/** Имя файла (клик — открыть) плюс отдельная ссылка на скачивание.
 *  Пустая подпись означает, что имя файла выведено рядом — тогда остаются только действия. */
function fileActionLinks(url, filename, label) {
  const safeName = JSON.stringify(filename || "download");
  const safeUrl = JSON.stringify(url);
  const dl = `<a href="#" onclick='event.preventDefault();event.stopPropagation();downloadBlob(${safeUrl}, ${safeName}).catch(e=>toast(e.message,\"error\"))'>скачать</a>`;
  if (label === "") {
    const open = `<a href="#" onclick='event.preventDefault();event.stopPropagation();openFilePreview(${safeUrl}, ${safeName})'>открыть</a>`;
    return `<span class="muted">[${open} | ${dl}]</span>`;
  }
  return `${fileOpenLink(url, filename, label)} <span class="muted">[${dl}]</span>`;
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
  closePageAiPanel(true);
  document.getElementById("pageAiFab")?.classList.add("hidden");
}
function hideLogin() {
  document.getElementById("loginOverlay").classList.add("hidden");
  document.getElementById("appShell").classList.remove("hidden");
  refreshPageAiChrome();
}

function navigate(hash) {
  const next = hash.startsWith("#") ? hash : `#${hash}`;
  if (location.hash === next) {
    renderRoute();
    return;
  }
  location.hash = next;
}

function openHashInNewWindow(hash) {
  const next = hash.startsWith("#") ? hash : `#${hash}`;
  const url = `${location.origin}${location.pathname}${location.search}${next}`;
  window.open(url, "_blank", "noopener");
}

/** Нижние вкладки телефона: только подсветка active; роутинг тот же navigate/#hash. */
function syncMobileTabBar() {
  const bar = document.getElementById("mobileTabBar");
  if (!bar) return;
  // На десктопе атрибут hidden оставляем — CSS @media сам показывает бар <768px.
  const hash = (location.hash || "#inbox").split("?")[0];
  let key = "";
  if (hash === "#inbox" || hash === "#approvals" || hash === "#pr" || hash.startsWith("#request/") || hash.startsWith("#pr/")) {
    key = "inbox";
  } else if (hash === "#planner" || hash.startsWith("#planner/")) {
    key = "planner";
  } else if (hash === "#notifications" || hash.startsWith("#notifications/")) {
    key = "notifications";
  } else if (hash === "#chat" || hash.startsWith("#chat/")) {
    key = "chat";
  }
  bar.querySelectorAll(".mobile-tab").forEach((btn) => {
    btn.classList.toggle("is-active", btn.getAttribute("data-mobile-tab") === key);
  });
}

/** Куда ведёт «Назад» с текущей страницы. null = кнопка скрыта (дашборд). */
function pageBackTarget(hash) {
  const h = hash || location.hash || "#inbox";
  if (!h || h === "#" || h === "#inbox") return null;
  if (h === "#pr/new" || h === "#ncr/new" || h === "#mr/new" || h === "#dr/new" || h === "#dwg/new" || h === "#redline/new" || h === "#rw/new") return { hash: "#new-request", label: "← Выбор типа" };
  if (h.startsWith("#new-request/")) return { hash: "#new-request", label: "← Выбор типа" };
  if (h === "#new-request") return { hash: "#inbox", label: "← На дашборд" };
  if (h.startsWith("#request/")) return { hash: "#inbox", label: "← На дашборд" };
  if (h.startsWith("#pr/")) return { hash: "#inbox", label: "← На дашборд" };
  if (h === "#ncr" || h === "#mr" || h === "#dr" || h === "#dwg" || h === "#redline" || h === "#rw" || h === "#wh" || h === "#ack") {
    return { hash: "#forms", label: "← Формы" };
  }
  if (h.startsWith("#ncr/") && h !== "#ncr") return { hash: "#ncr", label: "← NCR" };
  if (h.startsWith("#mr/") && h !== "#mr") return { hash: "#mr", label: "← ПЗ" };
  if (h.startsWith("#dr/") && h !== "#dr") return { hash: "#dr", label: "← ЗР КТД" };
  if (h.startsWith("#dwg/") && h !== "#dwg") return { hash: "#dwg", label: "← Чертежи" };
  if (h.startsWith("#redline/") && h !== "#redline") return { hash: "#redline", label: "← Red Line" };
  if (h.startsWith("#rw/") && h !== "#rw") return { hash: "#rw", label: "← Rework" };
  if (h.startsWith("#wh/") && h !== "#wh") return { hash: "#wh", label: "← Склад" };
  if (h === "#ts/new") return { hash: "#ts", label: "← Тех поддержка" };
  if (h.startsWith("#ts/") && h !== "#ts") return { hash: "#ts", label: "← Тех поддержка" };
  if (h === "#ack/new") return { hash: "#ack", label: "← Ознакомление" };
  if (h.startsWith("#ack/") && h !== "#ack") return { hash: "#ack", label: "← Ознакомление" };
  if (h.startsWith("#project/")) return { hash: "#projects", label: "← Проекты" };
  if (h.startsWith("#partner/")) return { hash: "#partners", label: "← Партнеры" };
  if (h.startsWith("#bom/")) return { hash: "#bom", label: "← Комплектация" };
  if (h.startsWith("#kpi/")) return { hash: "#kpi", label: "← KPI" };
  if (h === "#pr-register" || h === "#registers/pr" || h === "#registers/rw") return { hash: "#registers", label: "← Регистры" };
  if (h.startsWith("#registers/")) return { hash: "#registers", label: "← Регистры" };
  return { hash: "#inbox", label: "← На дашборд" };
}

function syncPageBackButton() {
  const btn = document.getElementById("pageBackBtn");
  if (!btn) return;
  const target = pageBackTarget(location.hash || "#inbox");
  if (!target) {
    btn.classList.add("hidden");
    btn.onclick = null;
    return;
  }
  btn.textContent = target.label || "← Назад";
  btn.classList.remove("hidden");
  btn.onclick = () => navigate(target.hash);
}

function goPageBack() {
  const target = pageBackTarget(location.hash || "#inbox");
  navigate(target?.hash || "#inbox");
}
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

function chatAttachmentUrl(channelId, messageId, attachmentId) {
  return `/api/chats/channels/${channelId}/messages/${messageId}/attachments/${attachmentId}`;
}

function isChatImageName(name) {
  return /\.(png|jpe?g|gif|webp)$/i.test(String(name || ""));
}

function chatAttachmentsHtml(m) {
  const atts = m.attachments || [];
  if (!atts.length) return "";
  const channelId = m.channel_id || window._activeChat;
  return `<div class="chat-msg-files">${atts.map((a) => {
    const url = chatAttachmentUrl(channelId, m.id, a.id);
    const img = isChatImageName(a.name)
      ? `<img class="chat-msg-image" data-secure-src="${esc(url)}" alt="${esc(a.name)}" title="${esc(a.name)}" onclick="if(this.src)openStageImage(this.src)" />`
      : "";
    return `<div class="chat-msg-file">
      ${img}
      <div class="chat-msg-file-meta">
        <span class="chat-msg-file-name">📎 ${fileOpenLink(url, a.name)}</span>
        ${a.size ? `<span class="muted">${formatFileSize(a.size)}</span>` : ""}
        <span>${fileActionLinks(url, a.name, "")}</span>
      </div>
    </div>`;
  }).join("")}</div>`;
}

function chatMessageHtml(m) {
  const time = new Date(m.created_at).toLocaleTimeString("ru", tzDateOpts({ hour: "2-digit", minute: "2-digit" }));
  const subtitle = m.author_job_title || m.author_department || "";
  const body = String(m.body || "").trim();
  return `<div class="chat-msg" data-msg-id="${esc(m.id)}">
    ${userAvatarHtml(m, "sm", true, m.author_id)}
    <div class="chat-msg-content">
      <div class="chat-msg-head">
        <button type="button" class="chat-msg-author" onclick="event.stopPropagation();showUserProfile('${m.author_id}', event)">${esc(m.author_name || "?")}</button>
        ${subtitle ? `<span class="chat-msg-subtitle">${esc(subtitle)}</span>` : ""}
        <time class="chat-msg-time">${time}</time>
      </div>
      ${body ? `<div class="chat-msg-body">${esc(body)}</div>` : ""}
      ${chatAttachmentsHtml(m)}
    </div>
  </div>`;
}

function upsertChatMessage(m) {
  if (m?.channel_id && window._activeChat && m.channel_id !== window._activeChat) return;
  const box = document.getElementById("chatMessages");
  if (!box || !m?.id) return;
  const existing = box.querySelector(`.chat-msg[data-msg-id="${CSS.escape(m.id)}"]`);
  const html = chatMessageHtml(m);
  if (existing) {
    existing.outerHTML = html;
  } else {
    box.insertAdjacentHTML("beforeend", html);
    box.scrollTop = box.scrollHeight;
  }
  const node = box.querySelector(`.chat-msg[data-msg-id="${CSS.escape(m.id)}"]`);
  if (node) hydrateSecureImages(node);
}

function appendChatMessage(m) {
  upsertChatMessage(m);
}

const MONTHS_RU = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];

/** Рабочий пояс WireFlow: UTC+5. На сервере 16:00 → у нас 18:00. */
const COMPANY_TZ = "Asia/Almaty";

function tzDateOpts(extra) {
  return { timeZone: COMPANY_TZ, ...extra };
}

function companyDateParts(date) {
  const d = date instanceof Date ? date : new Date(date);
  const parts = {};
  for (const p of new Intl.DateTimeFormat("en-GB", tzDateOpts({
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  })).formatToParts(d)) {
    if (p.type !== "literal") parts[p.type] = p.value;
  }
  return parts;
}

function formatDueDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const p = companyDateParts(d);
  const month = MONTHS_RU[Number(p.month) - 1] || p.month;
  return `до ${Number(p.day)} ${month} ${p.year} г. ${p.hour}:${p.minute}`;
}

function formatDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleDateString("ru", tzDateOpts({ day: "numeric", month: "short", year: "numeric" }));
}

/** Шаг минут для сроков/напоминаний: только :00 :15 :30 :45 */
const TIME_MINUTE_STEP = 15;

function snapDateToQuarterHour(date) {
  const d = new Date(date.getTime());
  d.setSeconds(0, 0);
  const mins = d.getMinutes();
  let snapped = Math.round(mins / TIME_MINUTE_STEP) * TIME_MINUTE_STEP;
  if (snapped === 60) {
    d.setHours(d.getHours() + 1);
    d.setMinutes(0);
  } else {
    d.setMinutes(snapped);
  }
  return d;
}

function snapDateTimeLocalValue(value) {
  if (!value) return "";
  const m = String(value).match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
  if (!m) return value;
  let hour = Number(m[4]);
  let mins = Number(m[5]);
  let snapped = Math.round(mins / TIME_MINUTE_STEP) * TIME_MINUTE_STEP;
  if (snapped === 60) {
    hour += 1;
    mins = 0;
  } else {
    mins = snapped;
  }
  const p = (n) => String(n).padStart(2, "0");
  return `${m[1]}-${m[2]}-${m[3]}T${p(hour)}:${p(mins)}`;
}

function toDateTimeLocal(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const parts = companyDateParts(d);
  const snapped = snapDateTimeLocalValue(`${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`);
  return snapped;
}

function fromDateTimeLocal(value) {
  if (!value) return null;
  const snapped = snapDateTimeLocalValue(value);
  const d = new Date(`${snapped}:00+05:00`);
  if (Number.isNaN(d.getTime())) return null;
  return d.toISOString();
}

// В полях со step=900 минуты только :00/:15/:30/:45 (если браузер дал :02 — округляем).
document.addEventListener("change", (e) => {
  const el = e.target;
  if (!(el instanceof HTMLInputElement)) return;
  if (el.type !== "datetime-local" || el.step !== "900") return;
  if (!el.value) return;
  const snapped = snapDateTimeLocalValue(el.value);
  if (snapped && snapped !== el.value) el.value = snapped;
});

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
  document.querySelector(".modal")?.classList.remove("modal-wide");
}

function isWorkshopHeadClient(user) {
  return !!user?.is_workshop_head;
}

function canAccessNcrNav() {
  if (currentUser?.can_ncr != null) return !!currentUser.can_ncr;
  return !!currentUser?.id;
}

function canCreateNcrClient() {
  if (currentUser?.can_create_ncr != null) return !!currentUser.can_create_ncr;
  return !!currentUser?.is_otk || ["admin", "management"].includes(currentUser?.role);
}

function navItems() {
  const role = currentUser?.role;
  const canNcr = canAccessNcrNav();
  const canMr = canAccessMrNav();
  const canDr = canAccessDrNav();
  const canDwg = canAccessDwgNav();
  const canRw = canAccessRwNav();
  const canWh = canAccessWhNav();
  const canAck = canAccessAckNav();
  const canForms = canNcr || canMr || canDr || canDwg || canRw || canWh || canAck;
  const main = [
    { hash: "#inbox", label: "Дашборд" },
    { hash: "#new-request", label: "Новая заявка" },
    { hash: "#forms", label: "Формы", forms: true },
    { hash: "#kanban", label: "Kanban", roles: ["head", "management", "admin"] },
    { hash: "#dept-workload", label: "Нагрузка отдела", deptWorkload: true },
    { hash: "#calendar", label: "Календарь", roles: ["head", "management", "admin", "employee"] },
    { hash: "#conference", label: "Конференц-зал" },
    { hash: "#dashboard", label: "Статистика", roles: ["management", "admin"] },
    { hash: "#archive", label: "Архив", roles: ["management", "admin"] },
    { hash: "#kpi", label: "KPI", roles: ["management", "admin"] },
    { hash: "#reports", label: "Отчёты", roles: ["management", "admin"] },
    { hash: "#chat", label: "Сообщения" },
    { hash: "#people", label: "Все пользователи" },
    { hash: "#ts", label: "Тех поддержка" },
    { hash: "#ack", label: "Ознакомление" },
    { hash: "#dimash", label: "Виртуальный Димаш" },
    { hash: "#notifications", label: "Уведомления" },
    { hash: "#planner", label: "Мои задачи" },
    { hash: "#projects", label: "Проекты" },
    { hash: "#bom", label: "Комплектация", bom: true },
    { hash: "#partners", label: "Партнеры" },
    { hash: "#registers", label: "Регистры" },
    { hash: "#payments", label: "Платежи", payments: true },
    { hash: "#profile", label: "Мой профиль" },
  ];
  const admin = role === "admin" ? [
    { hash: "#admin-users", label: "Пользователи", section: "Администрирование" },
    { hash: "#admin-departments", label: "Отделы" },
    { hash: "#admin-positions", label: "Должности" },
    { hash: "#admin-types", label: "Типы заявок" },
    { hash: "#admin-audit", label: "Журнал аудита" },
    { hash: "#admin-sla", label: "SLA" },
    { hash: "#admin-approvals", label: "Согласования" },
    { hash: "#admin-pr-changes", label: "Правки PR" },
    { hash: "#admin-deletions", label: "Удаления" },
    { hash: "#admin-edits", label: "Редактирование" },
  ] : [];
  const canPayments = !!currentUser?.is_office_manager
    || ["management", "admin"].includes(role);
  const canBom = !!currentUser?.can_bom || ["admin", "management"].includes(role)
    || !!currentUser?.is_project_manager
    || isBomProjectManagerClient(currentUser);
  return {
    main: main.filter(i =>
      (!i.roles || i.roles.includes(role))
      && (!i.accountant || canPayments)
      && (!i.payments || canPayments)
      && (!i.forms || canForms)
      && (!i.bom || canBom)
      && (!i.deptWorkload || currentUser?.can_department_workload)
    ),
    admin,
  };
}

function isTechUserClient(user) {
  const role = user?.role;
  if (["admin", "management"].includes(role)) return true;
  if (user?.can_create_mr || user?.can_mr || user?.can_create_dr || user?.can_dr
    || user?.can_create_rw || user?.can_rw) return true;
  const blob = [
    user?.job_title || "",
    user?.position?.title || "",
    user?.position_title || "",
    user?.department?.name || "",
    user?.department?.code || "",
  ].join(" ").toLowerCase();
  return blob.includes("технолог") || /\btech\b/.test(blob) || blob.includes("технологи");
}

function canAccessRwNav() {
  const role = currentUser?.role;
  return !!currentUser?.can_rw
    || !!currentUser?.can_create_rw
    || isWorkshopHeadClient(currentUser)
    || ["admin", "management"].includes(role)
    || isTechUserClient(currentUser);
}

function canAccessAckNav() {
  return !!currentUser?.id;
}

function canAccessWhNav() {
  const role = currentUser?.role;
  if (!!currentUser?.can_wh || isWorkshopHeadClient(currentUser) || ["admin", "management"].includes(role)) return true;
  const blob = [
    currentUser?.job_title || "",
    currentUser?.department?.name || "",
    currentUser?.department?.code || "",
  ].join(" ").toLowerCase();
  return blob.includes("склад") || blob.includes("warehouse");
}

function canCreateRwClient() {
  if (currentUser?.can_create_rw != null) return !!currentUser.can_create_rw;
  return ["admin", "management"].includes(currentUser?.role) || isTechUserClient(currentUser);
}

function canCreateMrClient() {
  if (currentUser?.can_create_mr != null) return !!currentUser.can_create_mr;
  return !!currentUser?.id;
}

function canAccessMrNav() {
  const role = currentUser?.role;
  return !!currentUser?.can_mr
    || !!currentUser?.can_create_mr
    || canCreateMrClient()
    || isWorkshopHeadClient(currentUser)
    || !!currentUser?.is_office_manager
    || ["admin", "management"].includes(role)
    || isTechUserClient(currentUser);
}

function canAccessDrNav() {
  const role = currentUser?.role;
  return !!currentUser?.can_dr
    || !!currentUser?.can_create_dr
    || !!currentUser?.is_otk
    || isWorkshopHeadClient(currentUser)
    || ["admin", "management"].includes(role)
    || isTechUserClient(currentUser);
}

function canCreateDrClient() {
  return !!currentUser?.can_create_dr
    || !!currentUser?.is_otk
    || ["admin", "management"].includes(currentUser?.role)
    || isTechUserClient(currentUser);
}

function isDesignUserClient(user) {
  const role = user?.role;
  if (["admin", "management"].includes(role)) return true;
  if (user?.can_create_dwg || user?.can_dwg) return true;
  const blob = [
    user?.job_title || "",
    user?.position?.title || "",
    user?.position_title || "",
    user?.department?.name || "",
    user?.department?.code || "",
  ].join(" ").toLowerCase();
  return blob.includes("конструктор") || blob.includes("configurator") || blob.includes("конфигуратор")
    || blob.includes("design") || blob.includes("технолог") || blob.includes("tech");
}

function canAccessDwgNav() {
  const role = currentUser?.role;
  return !!currentUser?.can_dwg
    || !!currentUser?.can_create_dwg
    || ["admin", "management"].includes(role)
    || isDesignUserClient(currentUser);
}

function canCreateDwgClient() {
  if (currentUser?.can_create_dwg != null) return !!currentUser.can_create_dwg;
  if (["admin", "management"].includes(currentUser?.role)) return true;
  const blob = [
    currentUser?.job_title || "",
    currentUser?.position?.title || "",
    currentUser?.position_title || "",
    currentUser?.department?.name || "",
    currentUser?.department?.code || "",
  ].join(" ").toLowerCase();
  return blob.includes("конструктор") || (blob.includes("design") && !blob.includes("configurator") && !blob.includes("конфигуратор"));
}

function canAccessRedlineNav() {
  return !!currentUser?.id || !!currentUser?.can_redline;
}

function canCreateRedlineClient() {
  if (currentUser?.can_create_redline != null) return !!currentUser.can_create_redline;
  if (["admin", "management"].includes(currentUser?.role)) return true;
  const blob = [
    currentUser?.job_title || "",
    currentUser?.position?.title || "",
    currentUser?.position_title || "",
    currentUser?.department?.name || "",
    currentUser?.department?.code || "",
  ].join(" ").toLowerCase();
  return blob.includes("технолог") || blob.includes("process engineer") || blob.includes("tech");
}

function isBomProjectManagerClient(user) {
  const jt = String(user?.job_title || "").toLowerCase();
  return ["проектн", "project manager", "проджект", "projectmanager", "менеджер проект"]
    .some((h) => jt.includes(h));
}

function canAccessBom() {
  const role = currentUser?.role;
  return !!currentUser?.can_bom
    || ["admin", "management"].includes(role)
    || !!currentUser?.is_project_manager
    || isBomProjectManagerClient(currentUser);
}

function renderNav() {
  const nav = document.getElementById("mainNav");
  const { main, admin } = navItems();
  const cur = location.hash.split("/")[0] || "#inbox";
  const formBoards = new Set(["#ncr", "#mr", "#dr", "#dwg", "#redline", "#rw", "#wh", "#ack"]);
  const activeFor = (hash) => {
    if (hash === "#forms") return cur === "#forms" || formBoards.has(cur);
    return cur === hash;
  };
  let html = main.map(i => {
    const notifDot = i.hash === "#notifications" ? `<span class="nav-notif-count hidden"></span>` : "";
    return `<a href="${i.hash}" class="nav-link${activeFor(i.hash) ? " active" : ""}" data-nav-hash="${i.hash}">${i.label}${notifDot}</a>`;
  }).join("");
  if (admin.length) {
    html += `<div class="nav-section">${admin[0].section || "Админ"}</div>`;
    html += admin.map(i =>
      `<a href="${i.hash}" class="nav-link${cur === i.hash ? " active" : ""}" data-nav-hash="${i.hash}">${i.label}</a>`
    ).join("");
  }
  nav.innerHTML = html;
  nav.querySelectorAll("a[data-nav-hash]").forEach((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      navigate(link.getAttribute("data-nav-hash") || "#inbox");
      document.getElementById("sidebar")?.classList.remove("open");
      document.getElementById("sidebarBackdrop")?.classList.add("hidden");
      document.getElementById("menuBtn")?.setAttribute("aria-expanded", "false");
    });
  });
}

function prPhaseLabel(phase) {
  return ({
    approval: "Согласование",
    payment: "Оплата / договор",
    logistics: "Логистика",
    closed: "Закрыт",
    rejected: "Отклонён",
  })[phase] || phase || "";
}

function inboxItemForAi(x) {
  const kind = x.kind || "request";
  const stageKey = itemStageGroup(x);
  const statusLabel = STATUS_LABELS[x.status] || x.status_label || x.status || "";
  const row = {
    kind,
    id: x.id,
    number: x.number || x.display_number,
    title: x.title,
    status: x.status,
    status_label: statusLabel,
    kanban_column: stageKey,
    kanban_label: kind === "pr"
      ? prPhaseLabel(stageKey)
      : (kind === "ncr" ? (NCR_KANBAN_COLS.find(c => c[0] === stageKey)?.[1] || stageKey)
        : (kind === "mr" ? (MR_KANBAN_COLS.find(c => c[0] === stageKey)?.[1] || stageKey)
          : (kind === "dr" ? (DR_KANBAN_COLS.find(c => c[0] === stageKey)?.[1] || stageKey)
            : (kind === "dwg" ? (DWG_KANBAN_COLS.find(c => c[0] === stageKey)?.[1] || stageKey)
              : (kind === "rw" ? (RW_KANBAN_COLS.find(c => c[0] === stageKey)?.[1] || stageKey)
                : requestStageLabel(x)))))),
    overdue: !!(x.is_overdue || x.overdue),
    department: x.department_name,
    assignee: x.assignee_name,
    initiator: x.initiator_name,
  };
  if (kind === "pr") {
    row.phase = x.phase || stageKey;
    row.phase_label = x.phase_label || prPhaseLabel(row.phase);
    // «Завершено» у шага согласования ≠ закрытый PR. Не путать с колонкой канбана.
    row.approval_step_note = x.my_pending_step || x.current_stage || null;
    row.is_on_payment = row.phase === "payment" || stageKey === "payment";
    row.is_closed = row.phase === "closed" || x.status === "closed";
    row.lines_count = x.lines_count;
  }
  return row;
}

function inboxBoardCountsForAi(items) {
  const pr = { approval: 0, payment: 0, logistics: 0, closed: 0, rejected: 0 };
  const ncr = { ncr_assign: 0, ncr_tech: 0, ncr_close: 0, ncr_closed: 0 };
  const mr = { mr_draft: 0, mr_approval: 0, mr_om_print: 0, mr_closed: 0 };
  const dr = { dr_approval: 0, dr_work: 0, dr_closed: 0 };
  const dwg = { dwg_draft: 0, dwg_lead: 0, dwg_tech: 0, dwg_config: 0, dwg_closed: 0 };
  const rw = { rw_approval: 0, rw_work: 0, rw_closed: 0 };
  const requests = { draft: 0, incoming: 0, assign: 0, active: 0, review: 0, revision: 0, done: 0, rejected: 0 };
  for (const x of items || []) {
    const g = itemStageGroup(x);
    if (x.kind === "pr" && pr[g] != null) pr[g] += 1;
    else if (x.kind === "ncr" && ncr[g] != null) ncr[g] += 1;
    else if (x.kind === "mr" && mr[g] != null) mr[g] += 1;
    else if (x.kind === "dr" && dr[g] != null) dr[g] += 1;
    else if (x.kind === "dwg" && dwg[g] != null) dwg[g] += 1;
    else if (x.kind === "rw" && rw[g] != null) rw[g] += 1;
    else if (requests[g] != null) requests[g] += 1;
  }
  return {
    pr,
    pr_labels: {
      approval: "Согласование",
      payment: "Оплата / договор",
      logistics: "Логистика",
      closed: "Закрыты",
      rejected: "Отклонённые",
    },
    ncr,
    mr,
    dr,
    dwg,
    rw,
    requests,
    hint: "Для PR смотри phase/kanban_column: status=approved значит согласование пройдено и документ на оплате/договоре, а не закрыт. Поле approval_step_note может быть «Завершено» — это про шаг согласующего, не про весь PR.",
  };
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

// Этап заявки «Другое» по реальному процессу:
// черновик → на принятии (начальнику) → назначить → в работе → проверка → доработка → закрытые / отклонено
function itemStageGroup(item) {
  const s = item.status;
  if (item.kind === "ncr") {
    if (s === "tech_assign") return "ncr_assign";
    if (s === "tech_work") return "ncr_tech";
    if (s === "otk_close") return "ncr_close";
    if (s === "closed") return "ncr_closed";
    return "ncr_assign";
  }
  if (item.kind === "mr") {
    if (s === "draft") return "mr_draft";
    if (s === "approval") return "mr_approval";
    if (s === "om_print") return "mr_om_print";
    if (s === "closed") return "mr_closed";
    return "mr_draft";
  }
  if (item.kind === "dr") {
    // До подписи техдира — согласование; после — в работе; closed — закрытые.
    if (s === "closed") return "dr_closed";
    if (s === "await_lead_designer" || s === "await_responsible" || s === "await_initiator") return "dr_work";
    return "dr_approval"; // draft | await_pm | await_tech_dir
  }
  if (item.kind === "dwg") {
    if (s === "draft") return "dwg_draft";
    if (s === "await_lead") return "dwg_lead";
    if (s === "await_tech") return "dwg_tech";
    if (s === "await_configurator") return "dwg_config";
    if (s === "closed") return "dwg_closed";
    return "dwg_draft";
  }
  if (item.kind === "redline") {
    if (s === "draft") return "rl_draft";
    if (s === "await_lead") return "rl_lead";
    if (s === "await_configurator") return "rl_config";
    if (s === "closed") return "rl_closed";
    return "rl_draft";
  }
  if (item.kind === "rw") {
    // До подписи техдира — согласование; после — в работе; closed — закрытые.
    if (s === "closed") return "rw_closed";
    if (s === "await_workshop" || s === "await_master" || s === "await_qc") return "rw_work";
    return "rw_approval"; // draft | await_otk_head | await_pm | await_tech_dir
  }
  if (item.kind === "wh") {
    if (s === "issued") return "wh_issued";
    return "wh_await";
  }
  if (item.kind === "ts") {
    if (s === "accepted") return "ts_accepted";
    if (s === "in_progress") return "ts_work";
    if (s === "closed") return "ts_closed";
    return "ts_open";
  }
  if (item.kind === "ack") {
    if (s === "closed") return "ack_closed";
    if (s === "circulating") return "ack_circulating";
    return "ack_draft";
  }
  if (item.kind === "pr") {
    if (s === "rejected" || item.phase === "rejected") return "rejected";
    if (["approval", "payment", "logistics", "closed"].includes(item.phase)) {
      return item.phase;
    }
    if (s === "closed") return "closed";
    if (s === "draft" || s === "in_approval" || s === "revision") return "approval";
    if (s === "approved") return "payment";
    return "approval";
  }
  if (s === "draft") return "draft";
  if (s === "submitted") return "incoming";
  if (s === "accepted") return "assign"; // принято отделом, исполнитель ещё не взят
  if (s === "assigned" || s === "in_progress") return "active";
  if (s === "review") return "review";
  if (s === "revision") return "revision";
  if (s === "completed" || s === "closed") return "done";
  if (s === "rejected") return "rejected";
  return "active";
}

function itemMatchesStage(item, stageKey) {
  if (!stageKey || stageKey === "all") return true;
  if (stageKey === "overdue") return !!item.overdue;
  if (stageKey === "escalated") return !!item.escalated;
  if (["approval", "payment", "logistics", "closed", "rejected"].includes(stageKey)) {
    return item.kind === "pr" && itemStageGroup(item) === stageKey;
  }
  if (item.kind === "pr") {
    // Смешанный тип «Все»: грубый маппинг PR на этапы заявок
    if (stageKey === "draft") return item.status === "draft";
    if (stageKey === "incoming" || stageKey === "assign" || stageKey === "active") {
      return item.status === "in_approval";
    }
    if (stageKey === "revision") return item.status === "revision";
    if (stageKey === "rejected") return item.status === "rejected";
    if (stageKey === "done") return item.status === "approved" || item.status === "closed";
    return false;
  }
  return itemStageGroup(item) === stageKey;
}

function itemMatchesType(item, typeKey) {
  if (!typeKey || typeKey === "all") return true;
  if (typeKey === "pr") return item.kind === "pr";
  if (typeKey === "ncr") return item.kind === "ncr";
  if (typeKey === "mr") return item.kind === "mr";
  if (typeKey === "dr") return item.kind === "dr";
  if (typeKey === "dwg") return item.kind === "dwg";
  if (typeKey === "redline") return item.kind === "redline";
  if (typeKey === "rw") return item.kind === "rw";
  if (typeKey === "wh") return item.kind === "wh";
  if (typeKey === "ack") return item.kind === "ack";
  if (typeKey.startsWith("type:")) return item.kind === "request" && item.type_code === typeKey.slice(5);
  // «Другое» как группа обычных заявок (не PR)
  if (typeKey === "other") return item.kind === "request";
  return true;
}

function isMyInitiatedPr(item) {
  if (!item || item.kind !== "pr") return false;
  if (item.is_initiator) return true;
  const uid = currentUser?.id;
  return !!(uid && item.creator_id && String(item.creator_id) === String(uid));
}

function inboxMinePrOn() {
  return sessionStorage.getItem("inboxMinePr") === "1";
}

function toggleInboxMinePr() {
  sessionStorage.setItem("inboxMinePr", inboxMinePrOn() ? "0" : "1");
  renderInbox();
}

function requestStageLabel(item) {
  const g = itemStageGroup(item);
  return ({
    draft: "Черновик",
    incoming: "На принятии у начальника",
    assign: "Нужно назначить / взять",
    active: "В работе у исполнителя",
    review: "На проверке",
    revision: "На доработке",
    done: "Закрыта",
    rejected: "Отклонена",
  })[g] || (STATUS_LABELS[item.status] || item.status);
}

function inboxCardSearchBlob(r) {
  return [
    r.number, r.display_number, r.title, r.product_name, r.product_number,
    r.initiator_name, r.assignee_name, r.type_name,
    r.my_pending_step, r.current_stage, r.phase_label, r.status_label,
    r.holder_label, r.current_holder?.label, r.current_holder?.name, r.current_holder?.role,
    r.active_holders_label, ...(Array.isArray(r.active_holders) ? r.active_holders : []),
    r.risk?.label, r.risk?.reason,
  ].filter(Boolean).join(" ").toLowerCase();
}

function sortInboxColItems(items) {
  const riskRank = { critical: 0, high: 1, warn: 2 };
  return [...(items || [])].sort((a, b) => {
    const ap = a.my_pending ? 0 : 1;
    const bp = b.my_pending ? 0 : 1;
    if (ap !== bp) return ap - bp;
    const ar = riskRank[a.risk?.level] ?? 9;
    const br = riskRank[b.risk?.level] ?? 9;
    if (ar !== br) return ar - br;
    const ao = (a.overdue || a.is_overdue) ? 0 : 1;
    const bo = (b.overdue || b.is_overdue) ? 0 : 1;
    if (ao !== bo) return ao - bo;
    return String(a.number || a.title || "").localeCompare(String(b.number || b.title || ""), "ru");
  });
}

/** Карточка документа на дашборде (все kind) — для мобильного списка. */
function inboxAnyCard(r) {
  if (!r) return "";
  if (r.kind === "pr") return prInboxCard(r);
  if (r.kind === "ncr") return ncrInboxCard(r);
  if (r.kind === "mr") return mrInboxCard(r);
  if (r.kind === "dr") return drInboxCard(r);
  if (r.kind === "dwg") return dwgInboxCard(r);
  if (r.kind === "redline") return redlineInboxCard(r);
  if (r.kind === "rw") return rwInboxCard(r);
  if (r.kind === "wh") return whInboxCard(r);
  if (r.kind === "ack") return ackInboxCard(r);
  return requestCard(r);
}

/** Мобильный дашборд: сверху «мне согласовать», без горизонтального канбана. На ≥768px скрыт CSS. */
function inboxMobileBoardHtml(items) {
  const all = sortInboxColItems(items || []);
  const pending = all.filter((x) => x.my_pending);
  const rest = all.filter((x) => !x.my_pending);
  const restCap = 80;
  const restShown = rest.slice(0, restCap);
  return `<div class="inbox-mobile-board" aria-label="Мобильный дашборд">
    <section class="inbox-mobile-section inbox-mobile-section--pending">
      <h3 class="inbox-mobile-heading">Мне согласовать · ${pending.length}</h3>
      <div class="inbox-mobile-list" data-mobile-list="pending">
        ${pending.length
          ? pending.map(inboxAnyCard).join("")
          : `<p class="muted inbox-mobile-empty">Сейчас ничего не ждёт вашего решения</p>`}
      </div>
    </section>
    <section class="inbox-mobile-section inbox-mobile-section--rest">
      <h3 class="inbox-mobile-heading">Остальные · ${rest.length}</h3>
      <div class="inbox-mobile-list" data-mobile-list="rest">
        ${restShown.length
          ? restShown.map(inboxAnyCard).join("")
          : `<p class="muted inbox-mobile-empty">Нет других документов по фильтру</p>`}
      </div>
      ${rest.length > restCap
        ? `<p class="muted inbox-mobile-more">Показаны первые ${restCap}. Уточните тип или поиск.</p>`
        : ""}
    </section>
  </div>`;
}

function requestCard(r) {
  if (r.kind === "pr") return prInboxCard(r);
  if (r.kind === "ncr") return ncrInboxCard(r);
  const flags = [
    r.overdue ? '<span class="flag-overdue">Просрочено</span>' : "",
    r.escalated ? '<span class="flag-escalated">Эскалация</span>' : "",
  ].filter(Boolean).join("");
  const search = esc(inboxCardSearchBlob(r));
  const stage = itemStageGroup(r);
  return `<article class="req-card req-card-compact req-card--${esc(stage)}" role="link" tabindex="0" data-search="${search}" data-pending="${r.my_pending ? "1" : "0"}" data-stage="${esc(stage)}" onclick="navigate('#request/${r.number}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#request/${r.number}')}">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      <div class="req-card-badges">
        ${r.overdue ? `<span class="pill pill-danger">просрочено</span>` : ""}
        ${badge(r.status)}
      </div>
    </div>
    <div class="req-title">${esc(r.title || "Без темы")}</div>
    <div class="req-meta">${esc(r.type_name || "Заявка")} · ${esc(r.initiator_name || "—")}</div>
    ${flags ? `<div class="req-flags">${flags}</div>` : ""}
  </article>`;
}

function prPhasePill(phase) {
  if (phase === "approval") return `<span class="pill pill-warn">Согласование</span>`;
  if (phase === "payment") return `<span class="pill pill-accent">Оплата / договор</span>`;
  if (phase === "logistics") return `<span class="pill pill-ok">Логистика</span>`;
  if (phase === "closed") return `<span class="pill pill-muted">Закрыт</span>`;
  if (phase === "rejected") return `<span class="pill pill-danger">Отклонён</span>`;
  return "";
}

/** Заголовок без дубля номера вида «PR P-00017». */
function prCardSubtitle(r) {
  const num = String(r.number || r.display_number || "").trim();
  const title = String(r.title || "").trim();
  if (!title) return "";
  const bare = title.replace(/^PR\s+/i, "").trim();
  if (!num || title === num || bare === num) return "";
  return title;
}

/** Бейдж статуса только если он не повторяет колонку этапа. */
function prCardStatusExtra(r) {
  const phase = r.phase || itemStageGroup(r);
  const s = r.status;
  if (phase === "rejected" && s === "rejected") return "";
  if (s === "revision" || s === "draft") return prStatusBadge(s);
  if (s === "rejected") return prStatusBadge(s);
  if (phase === "approval" && (s === "in_approval" || !s)) return "";
  if ((phase === "payment" || phase === "logistics") && s === "approved") return "";
  if (phase === "closed" && s === "closed") return "";
  if (s === "in_approval" || s === "approved" || s === "closed") return "";
  return s ? prStatusBadge(s) : "";
}

const PR_KANBAN_COLS = [
  ["approval", "Согласование"],
  ["payment", "Оплата / договор"],
  ["logistics", "Логистика"],
  ["closed", "Закрыты"],
  ["rejected", "Отклонённые"],
];
const NCR_KANBAN_COLS = [
  ["ncr_assign", "Открытие / назначение"],
  ["ncr_tech", "У технологов"],
  ["ncr_close", "Согласование / закрытие"],
  ["ncr_closed", "Закрытые"],
];
const MR_KANBAN_COLS = [
  ["mr_draft", "Черновик"],
  ["mr_approval", "Согласование"],
  ["mr_om_print", "Печать / техдир"],
  ["mr_closed", "Закрытые"],
];
const DR_KANBAN_COLS = [
  ["dr_approval", "Согласование"],
  ["dr_work", "В работе"],
  ["dr_closed", "Закрытые"],
];
const DWG_KANBAN_COLS = [
  ["dwg_draft", "Черновик"],
  ["dwg_lead", "У ведущего"],
  ["dwg_tech", "У технолога"],
  ["dwg_config", "У конфигуратора"],
  ["dwg_closed", "Принятые"],
];
const RL_KANBAN_COLS = [
  ["rl_draft", "Черновик"],
  ["rl_lead", "У ведущего"],
  ["rl_config", "У конфигуратора"],
  ["rl_closed", "Принятые"],
];
const RW_KANBAN_COLS = [
  ["rw_approval", "Согласование"],
  ["rw_work", "В работе"],
  ["rw_closed", "Закрытые"],
];
const WH_KANBAN_COLS = [
  ["wh_await", "Ожидает склад"],
  ["wh_issued", "Выдано"],
];
const TS_KANBAN_COLS = [
  ["ts_open", "Новые"],
  ["ts_accepted", "Принятые"],
  ["ts_work", "В работе"],
  ["ts_closed", "Завершённые"],
];
const ACK_KANBAN_COLS = [
  ["ack_draft", "Черновики"],
  ["ack_circulating", "На ознакомлении"],
  ["ack_closed", "Закрытые"],
];
const REQUEST_KANBAN_COLS = [
  ["draft", "Черновики"],
  ["incoming", "На принятии"],
  ["assign", "Назначить"],
  ["active", "В работе"],
  ["review", "На проверке"],
  ["revision", "Доработка"],
  ["done", "Закрытые"],
  ["rejected", "Отклонённые"],
];

/** Колонки, которые по умолчанию свёрнуты (остальные открыты; все можно свернуть кликом). */
const INBOX_COLLAPSE_COLS = new Set(["closed", "ncr_closed", "mr_closed", "dr_closed", "dwg_closed", "rl_closed", "rw_closed", "wh_issued", "done", "rejected", "ack_closed"]);

const INBOX_SECTION_LABELS = { pr: "PR", ncr: "NCR", mr: "ПЗ", dr: "ЗР КТД", dwg: "Чертежи", redline: "Red Line", rw: "Rework", wh: "Склад", ack: "Ознакомление", req: "Заявки" };
const INBOX_BOARD_DEFAULTS = {
  textScale: "md",
  cardSize: "md",
  colWidth: "md",
  prCols: PR_KANBAN_COLS.map(([k]) => k),
  ncrCols: NCR_KANBAN_COLS.map(([k]) => k),
  mrCols: MR_KANBAN_COLS.map(([k]) => k),
  drCols: DR_KANBAN_COLS.map(([k]) => k),
  dwgCols: DWG_KANBAN_COLS.map(([k]) => k),
  redlineCols: RL_KANBAN_COLS.map(([k]) => k),
  rwCols: RW_KANBAN_COLS.map(([k]) => k),
  whCols: WH_KANBAN_COLS.map(([k]) => k),
  ackCols: ACK_KANBAN_COLS.map(([k]) => k),
  reqCols: REQUEST_KANBAN_COLS.map(([k]) => k),
  sectionOrder: ["pr", "ncr", "mr", "dr", "dwg", "redline", "rw", "wh", "ack", "req"],
};

function inboxBoardPrefsKey() {
  return `inboxBoardPrefs:${currentUser?.id || "anon"}`;
}

function normalizeInboxBoardPrefs(raw) {
  const src = raw && typeof raw === "object" ? raw : {};
  const mergeOrder = (defCols, saved) => {
    const allowed = defCols.map(([k]) => k);
    const set = new Set(allowed);
    const out = [];
    for (const k of Array.isArray(saved) ? saved : []) {
      if (set.has(k) && !out.includes(k)) out.push(k);
    }
    for (const k of allowed) {
      if (!out.includes(k)) out.push(k);
    }
    return out;
  };
  const textScale = ["sm", "md", "lg", "xl"].includes(src.textScale) ? src.textScale : "md";
  const cardSize = ["sm", "md", "lg"].includes(src.cardSize) ? src.cardSize : "md";
  const colWidth = ["sm", "md", "lg"].includes(src.colWidth) ? src.colWidth : "md";
  const sectionOrder = mergeOrder(
    [["pr"], ["ncr"], ["mr"], ["dr"], ["dwg"], ["redline"], ["rw"], ["wh"], ["ack"], ["req"]],
    src.sectionOrder
  );
  return {
    textScale,
    cardSize,
    colWidth,
    prCols: mergeOrder(PR_KANBAN_COLS, src.prCols),
    ncrCols: mergeOrder(NCR_KANBAN_COLS, src.ncrCols),
    mrCols: mergeOrder(MR_KANBAN_COLS, src.mrCols),
    drCols: mergeOrder(DR_KANBAN_COLS, src.drCols),
    dwgCols: mergeOrder(DWG_KANBAN_COLS, src.dwgCols),
    redlineCols: mergeOrder(RL_KANBAN_COLS, src.redlineCols),
    rwCols: mergeOrder(RW_KANBAN_COLS, src.rwCols),
    whCols: mergeOrder(WH_KANBAN_COLS, src.whCols),
    ackCols: mergeOrder(ACK_KANBAN_COLS, src.ackCols),
    reqCols: mergeOrder(REQUEST_KANBAN_COLS, src.reqCols),
    sectionOrder,
  };
}

function loadInboxBoardPrefs() {
  try {
    return normalizeInboxBoardPrefs(JSON.parse(localStorage.getItem(inboxBoardPrefsKey()) || "{}"));
  } catch {
    return normalizeInboxBoardPrefs({});
  }
}

function saveInboxBoardPrefs(prefs) {
  const next = normalizeInboxBoardPrefs(prefs);
  localStorage.setItem(inboxBoardPrefsKey(), JSON.stringify(next));
  return next;
}

function orderedKanbanCols(defaultCols, orderKeys) {
  const map = new Map(defaultCols);
  const keys = [];
  for (const k of orderKeys || []) {
    if (map.has(k) && !keys.includes(k)) keys.push(k);
  }
  for (const [k] of defaultCols) {
    if (!keys.includes(k)) keys.push(k);
  }
  return keys.map((k) => [k, map.get(k)]);
}

function applyInboxBoardPrefs(prefs) {
  const page = document.querySelector(".inbox-page");
  if (!page) return;
  const text = { sm: "0.9", md: "1", lg: "1.15", xl: "1.3" }[prefs.textScale] || "1";
  const col = { sm: "220px", md: "260px", lg: "320px" }[prefs.colWidth] || "260px";
  const pad = { sm: "6px 8px", md: "10px 12px", lg: "14px 16px" }[prefs.cardSize] || "10px 12px";
  page.style.setProperty("--inbox-text-scale", text);
  page.style.setProperty("--inbox-col-width", col);
  page.style.setProperty("--inbox-card-pad", pad);
  page.dataset.textScale = prefs.textScale;
  page.dataset.cardSize = prefs.cardSize;
  page.dataset.colWidth = prefs.colWidth;
}

function inboxOrderListHtml(listId, items) {
  return `<ul class="inbox-order-list" id="${esc(listId)}" data-order="${esc(items.map(([k]) => k).join(","))}">
    ${items.map(([k, label], i) => `
      <li class="inbox-order-item" data-key="${esc(k)}">
        <span class="inbox-order-label">${esc(label)}</span>
        <span class="inbox-order-actions">
          <button type="button" class="btn btn-secondary btn-sm" ${i === 0 ? "disabled" : ""} onclick="moveInboxOrderItem('${esc(listId)}',${i},-1)">↑</button>
          <button type="button" class="btn btn-secondary btn-sm" ${i === items.length - 1 ? "disabled" : ""} onclick="moveInboxOrderItem('${esc(listId)}',${i},1)">↓</button>
        </span>
      </li>`).join("")}
  </ul>`;
}

function moveInboxOrderItem(listId, index, delta) {
  const list = document.getElementById(listId);
  if (!list) return;
  const keys = String(list.dataset.order || "").split(",").filter(Boolean);
  const j = index + delta;
  if (j < 0 || j >= keys.length) return;
  const tmp = keys[index];
  keys[index] = keys[j];
  keys[j] = tmp;
  list.dataset.order = keys.join(",");
  const labelMap = {
    "inboxOrderPr": Object.fromEntries(PR_KANBAN_COLS),
    "inboxOrderNcr": Object.fromEntries(NCR_KANBAN_COLS),
    "inboxOrderMr": Object.fromEntries(MR_KANBAN_COLS),
    "inboxOrderDr": Object.fromEntries(DR_KANBAN_COLS),
    "inboxOrderDwg": Object.fromEntries(DWG_KANBAN_COLS),
    "inboxOrderRw": Object.fromEntries(RW_KANBAN_COLS),
    "inboxOrderReq": Object.fromEntries(REQUEST_KANBAN_COLS),
    "inboxOrderSections": INBOX_SECTION_LABELS,
  };
  const labels = labelMap[listId] || {};
  list.outerHTML = inboxOrderListHtml(listId, keys.map((k) => [k, labels[k] || k]));
}

function openInboxBoardSettings() {
  const prefs = loadInboxBoardPrefs();
  const opt = (name, value, label, cur) =>
    `<label class="inbox-pref-chip"><input type="radio" name="${name}" value="${value}"${cur === value ? " checked" : ""} /> ${label}</label>`;
  document.querySelector(".modal")?.classList.add("modal-wide");
  openModal(
    "Настройки дашборда",
    `<div class="inbox-prefs">
      <p class="muted" style="margin:0 0 12px">Сохраняется только у вас в браузере.</p>
      <div class="inbox-prefs-block">
        <strong>Размер текста</strong>
        <div class="inbox-pref-chips">
          ${opt("inboxTextScale", "sm", "Мельче", prefs.textScale)}
          ${opt("inboxTextScale", "md", "Обычный", prefs.textScale)}
          ${opt("inboxTextScale", "lg", "Крупнее", prefs.textScale)}
          ${opt("inboxTextScale", "xl", "Крупный", prefs.textScale)}
        </div>
      </div>
      <div class="inbox-prefs-block">
        <strong>Карточки</strong>
        <div class="inbox-pref-chips">
          ${opt("inboxCardSize", "sm", "Компактные", prefs.cardSize)}
          ${opt("inboxCardSize", "md", "Обычные", prefs.cardSize)}
          ${opt("inboxCardSize", "lg", "Крупные", prefs.cardSize)}
        </div>
      </div>
      <div class="inbox-prefs-block">
        <strong>Ширина колонок</strong>
        <div class="inbox-pref-chips">
          ${opt("inboxColWidth", "sm", "Уже", prefs.colWidth)}
          ${opt("inboxColWidth", "md", "Обычные", prefs.colWidth)}
          ${opt("inboxColWidth", "lg", "Шире", prefs.colWidth)}
        </div>
      </div>
      <div class="inbox-prefs-grid">
        <div class="inbox-prefs-block">
          <strong>Порядок колонок PR</strong>
          ${inboxOrderListHtml("inboxOrderPr", orderedKanbanCols(PR_KANBAN_COLS, prefs.prCols))}
        </div>
        <div class="inbox-prefs-block">
          <strong>Порядок колонок NCR</strong>
          ${inboxOrderListHtml("inboxOrderNcr", orderedKanbanCols(NCR_KANBAN_COLS, prefs.ncrCols))}
        </div>
        <div class="inbox-prefs-block">
          <strong>Порядок колонок ПЗ</strong>
          ${inboxOrderListHtml("inboxOrderMr", orderedKanbanCols(MR_KANBAN_COLS, prefs.mrCols))}
        </div>
        <div class="inbox-prefs-block">
          <strong>Порядок колонок ЗР КТД</strong>
          ${inboxOrderListHtml("inboxOrderDr", orderedKanbanCols(DR_KANBAN_COLS, prefs.drCols))}
        </div>
        <div class="inbox-prefs-block">
          <strong>Порядок колонок чертежей</strong>
          ${inboxOrderListHtml("inboxOrderDwg", orderedKanbanCols(DWG_KANBAN_COLS, prefs.dwgCols))}
        </div>
        <div class="inbox-prefs-block">
          <strong>Порядок колонок Red Line</strong>
          ${inboxOrderListHtml("inboxOrderRedline", orderedKanbanCols(RL_KANBAN_COLS, prefs.redlineCols))}
        </div>
        <div class="inbox-prefs-block">
          <strong>Порядок колонок Rework</strong>
          ${inboxOrderListHtml("inboxOrderRw", orderedKanbanCols(RW_KANBAN_COLS, prefs.rwCols))}
        </div>
        <div class="inbox-prefs-block">
          <strong>Порядок колонок заявок</strong>
          ${inboxOrderListHtml("inboxOrderReq", orderedKanbanCols(REQUEST_KANBAN_COLS, prefs.reqCols))}
        </div>
        <div class="inbox-prefs-block">
          <strong>Порядок секций (вкладка «Все»)</strong>
          ${inboxOrderListHtml("inboxOrderSections", prefs.sectionOrder.map((k) => [k, INBOX_SECTION_LABELS[k] || k]))}
        </div>
      </div>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="resetInboxBoardSettings()">Сбросить</button>
     <button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveInboxBoardSettings()">Сохранить</button>`
  );
}

function readInboxOrderKeys(listId) {
  const list = document.getElementById(listId);
  if (!list) return [];
  return String(list.dataset.order || "").split(",").filter(Boolean);
}

function saveInboxBoardSettings() {
  const radio = (name) => document.querySelector(`input[name="${name}"]:checked`)?.value;
  const prefs = saveInboxBoardPrefs({
    textScale: radio("inboxTextScale") || "md",
    cardSize: radio("inboxCardSize") || "md",
    colWidth: radio("inboxColWidth") || "md",
    prCols: readInboxOrderKeys("inboxOrderPr"),
    ncrCols: readInboxOrderKeys("inboxOrderNcr"),
    mrCols: readInboxOrderKeys("inboxOrderMr"),
    drCols: readInboxOrderKeys("inboxOrderDr"),
    dwgCols: readInboxOrderKeys("inboxOrderDwg"),
    redlineCols: readInboxOrderKeys("inboxOrderRedline"),
    rwCols: readInboxOrderKeys("inboxOrderRw"),
    reqCols: readInboxOrderKeys("inboxOrderReq"),
    sectionOrder: readInboxOrderKeys("inboxOrderSections"),
  });
  closeModal();
  applyInboxBoardPrefs(prefs);
  toast("Настройки дашборда сохранены", "success");
  renderInbox();
}

function resetInboxBoardSettings() {
  localStorage.removeItem(inboxBoardPrefsKey());
  closeModal();
  toast("Настройки сброшены", "success");
  renderInbox();
}

function ncrStatusBadge(status) {
  const map = {
    tech_assign: "pill-warn",
    tech_work: "pill-accent",
    otk_close: "pill-warn",
    closed: "pill-ok",
  };
  const labels = {
    tech_assign: "Назначение",
    tech_work: "Технологи",
    otk_close: "Закрытие ОТК",
    closed: "Закрыт",
  };
  return `<span class="pill ${map[status] || "pill-muted"}">${esc(labels[status] || status)}</span>`;
}

function ncrInboxCard(r) {
  const stage = itemStageGroup(r);
  const detail = inboxUsefulDetail(r.my_pending_step || r.current_stage || "", stage);
  const search = esc(inboxCardSearchBlob(r));
  return `<article class="req-card req-card-ncr req-card-compact req-card--${esc(stage)}${riskCardClass(r)}" role="link" tabindex="0" data-search="${search}" data-pending="${r.my_pending ? "1" : "0"}" data-stage="${esc(stage)}" onclick="navigate('#ncr/${r.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#ncr/${r.id}')}">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      <div class="req-card-badges">
        ${r.my_pending ? `<span class="pill pill-warn">ждёт вас</span>` : ""}
      </div>
    </div>
    <div class="req-title">${esc(r.product_name || r.title || "NCR")}</div>
    <div class="req-meta">${esc([r.initiator_name || "—", detail].filter(Boolean).join(" · "))}</div>
    ${riskHintHtml(r)}
  </article>`;
}

function mrInboxCard(r) {
  const stage = itemStageGroup(r);
  const detail = inboxUsefulDetail(r.my_pending_step || r.current_stage || r.status_label || "", stage);
  const search = esc(inboxCardSearchBlob(r));
  return `<article class="req-card req-card-mr req-card-compact req-card--${esc(stage)}" role="link" tabindex="0" data-search="${search}" data-pending="${r.my_pending ? "1" : "0"}" data-stage="${esc(stage)}" onclick="navigate('#mr/${r.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#mr/${r.id}')}">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      <div class="req-card-badges">
        ${r.my_pending ? `<span class="pill pill-warn">ждёт вас</span>` : ""}
      </div>
    </div>
    <div class="req-title">${esc(r.project_name || r.title || "ПЗ")}</div>
    <div class="req-meta">${esc([r.initiator_name || "—", detail].filter(Boolean).join(" · "))}</div>
  </article>`;
}

function drInboxCard(r) {
  const stage = itemStageGroup(r);
  const detail = inboxUsefulDetail(r.my_pending_step || r.current_stage || r.status_label || "", stage);
  const search = esc(inboxCardSearchBlob(r));
  return `<article class="req-card req-card-dr req-card-compact req-card--${esc(stage)}" role="link" tabindex="0" data-search="${search}" data-pending="${r.my_pending ? "1" : "0"}" data-stage="${esc(stage)}" onclick="navigate('#dr/${r.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#dr/${r.id}')}">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      <div class="req-card-badges">
        ${r.my_pending ? `<span class="pill pill-warn">ждёт вас</span>` : ""}
      </div>
    </div>
    <div class="req-title">${esc(r.project_name || r.title || "ЗР КТД")}</div>
    <div class="req-meta">${esc([r.initiator_name || "—", detail].filter(Boolean).join(" · "))}</div>
  </article>`;
}

function dwgInboxCard(r) {
  const stage = itemStageGroup(r);
  const detail = inboxUsefulDetail(r.my_pending_step || r.current_stage || r.status_label || "", stage);
  const search = esc(inboxCardSearchBlob(r));
  const sub = [r.part_number, r.drawing_type].filter(Boolean).join(" · ");
  return `<article class="req-card req-card-dwg req-card-compact req-card--${esc(stage)}" role="link" tabindex="0" data-search="${search}" data-pending="${r.my_pending ? "1" : "0"}" data-stage="${esc(stage)}" onclick="navigate('#dwg/${r.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#dwg/${r.id}')}">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      <div class="req-card-badges">
        ${r.my_pending ? `<span class="pill pill-warn">ждёт вас</span>` : ""}
      </div>
    </div>
    <div class="req-title">${esc(r.title || "Чертёж")}</div>
    <div class="req-meta">${esc([r.initiator_name || "—", sub, detail].filter(Boolean).join(" · "))}</div>
  </article>`;
}

function redlineInboxCard(r) {
  const stage = itemStageGroup(r);
  const detail = inboxUsefulDetail(r.my_pending_step || r.current_stage || r.status_label || "", stage);
  const search = esc(inboxCardSearchBlob(r));
  const sub = [r.part_number, r.drawing_type].filter(Boolean).join(" · ");
  return `<article class="req-card req-card-redline req-card-compact req-card--${esc(stage)}" role="link" tabindex="0" data-search="${search}" data-pending="${r.my_pending ? "1" : "0"}" data-stage="${esc(stage)}" onclick="navigate('#redline/${r.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#redline/${r.id}')}">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      <div class="req-card-badges">
        ${r.my_pending ? `<span class="pill pill-warn">ждёт вас</span>` : ""}
      </div>
    </div>
    <div class="req-title">${esc(r.title || "Red Line")}</div>
    <div class="req-meta">${esc([r.initiator_name || "—", sub, detail].filter(Boolean).join(" · "))}</div>
  </article>`;
}

function rwHolderLabel(r) {
  if (r.holder_label) return String(r.holder_label);
  if (r.current_holder?.label) return String(r.current_holder.label);
  const role = r.current_holder?.role || "";
  const name = r.current_holder?.name || "";
  if (role && name) return `${role} / ${name}`;
  return role || name || "";
}

function rwInboxCard(r) {
  const stage = itemStageGroup(r);
  const holder = rwHolderLabel(r);
  const detail = holder || inboxUsefulDetail(r.my_pending_step || r.current_stage || r.status_label || "", stage);
  const search = esc(inboxCardSearchBlob(r));
  return `<article class="req-card req-card-rw req-card-compact req-card--${esc(stage)}" role="link" tabindex="0" data-search="${search}" data-pending="${r.my_pending ? "1" : "0"}" data-stage="${esc(stage)}" onclick="navigate('#rw/${r.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#rw/${r.id}')}">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      <div class="req-card-badges">
        ${r.my_pending ? `<span class="pill pill-warn">ждёт вас</span>` : ""}
      </div>
    </div>
    <div class="req-title">${esc(r.product_number || r.title || "Переделка")}</div>
    <div class="req-meta">${esc([r.initiator_name || "—", detail].filter(Boolean).join(" · "))}</div>
  </article>`;
}

function whInboxCard(r) {
  const stage = itemStageGroup(r);
  const detail = inboxUsefulDetail(r.current_stage || r.status_label || "", stage);
  const search = esc(inboxCardSearchBlob(r));
  return `<article class="req-card req-card-wh req-card-compact req-card--${esc(stage)}" role="link" tabindex="0" data-search="${search}" data-pending="${r.my_pending ? "1" : "0"}" data-stage="${esc(stage)}" onclick="navigate('#wh/${r.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#wh/${r.id}')}">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      <div class="req-card-badges">
        ${r.my_pending ? `<span class="pill pill-warn">ждёт вас</span>` : ""}
      </div>
    </div>
    <div class="req-title">${esc(r.title || "Запрос на склад")}</div>
    <div class="req-meta">${esc([r.initiator_name || "—", detail].filter(Boolean).join(" · "))}</div>
  </article>`;
}

function ackInboxCard(r) {
  const stage = itemStageGroup(r);
  const detail = inboxUsefulDetail(r.my_pending_step || r.current_stage || r.status_label || "", stage);
  const search = esc(inboxCardSearchBlob(r));
  return `<article class="req-card req-card-ack req-card-compact req-card--${esc(stage)}" role="link" tabindex="0" data-search="${search}" data-pending="${r.my_pending ? "1" : "0"}" data-stage="${esc(stage)}" onclick="navigate('#ack/${r.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#ack/${r.id}')}">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      <div class="req-card-badges">
        ${r.my_pending ? `<span class="pill pill-warn">ждёт вас</span>` : ""}
      </div>
    </div>
    <div class="req-title">${esc(r.title || "Лист ознакомления")}</div>
    <div class="req-meta">${esc([r.initiator_name || "—", detail].filter(Boolean).join(" · "))}</div>
  </article>`;
}

function inboxColIsOpen(stageKey) {
  const saved = sessionStorage.getItem(`inboxColOpen:${stageKey}`);
  if (saved === "1") return true;
  if (saved === "0") return false;
  // По умолчанию «закрытые» свёрнуты, остальные открыты.
  return !INBOX_COLLAPSE_COLS.has(stageKey);
}

function toggleInboxCol(stageKey) {
  const open = !inboxColIsOpen(stageKey);
  sessionStorage.setItem(`inboxColOpen:${stageKey}`, open ? "1" : "0");
  const col = document.querySelector(`.kanban-col[data-stage="${stageKey}"]`);
  if (!col) return;
  col.classList.toggle("is-collapsed", !open);
  const btn = col.querySelector(".kanban-col-toggle");
  if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
  const chev = col.querySelector(".kanban-col-chevron");
  if (chev) chev.textContent = open ? "▾" : "▸";
}

function stageKanbanHtml(items, columns, cardFn) {
  return `<div class="grid-kanban stage-kanban">${columns.map(([key, label]) => {
    const colItems = sortInboxColItems(items.filter((x) => itemStageGroup(x) === key));
    const pending = colItems.filter((x) => x.my_pending).length;
    const open = inboxColIsOpen(key);
    const pendingHint = pending
      ? ` <span class="kanban-pending-count" title="Ждут вашего действия">· ${pending} вам</span>`
      : "";
    const titleInner = `<button type="button" class="kanban-col-toggle" aria-expanded="${open ? "true" : "false"}" title="${open ? "Свернуть колонку" : "Развернуть колонку"}" onclick="toggleInboxCol('${key}')">
          <span class="kanban-col-chevron">${open ? "▾" : "▸"}</span>
          ${esc(label)} · <span class="kanban-col-count">${colItems.length}</span>${pendingHint}
        </button>`;
    return `<div class="kanban-col kanban-col--${esc(key)}${open ? "" : " is-collapsed"}" data-stage="${esc(key)}">
      <div class="kanban-col-title">${titleInner}</div>
      <div class="kanban-items">${colItems.map(cardFn).join("") || `<p class="muted kanban-empty">Пусто</p>`}</div>
    </div>`;
  }).join("")}</div>`;
}

/** Убрать из мета текст, который просто повторяет название колонки. */
function inboxUsefulDetail(detail, stageKey) {
  const d = String(detail || "").trim();
  if (!d) return "";
  const dl = d.toLowerCase();
  // Метка маршрута согласования — не статус PR на оплате/логистике.
  if (["payment", "logistics", "closed"].includes(stageKey) && (dl === "завершено" || dl === "отклонено")) {
    return "";
  }
  const labels = {
    approval: ["согласование", "на согласовании"],
    payment: ["оплата", "оплата / договор", "договор"],
    logistics: ["логистика"],
    closed: ["закрыт", "закрыты", "закрыто"],
    ncr_assign: ["открытие", "назначение", "открытие / назначение"],
    ncr_tech: ["у технологов", "технологи"],
    ncr_close: ["согласование / закрытие", "закрытие отк"],
    ncr_closed: ["закрытые", "закрыт"],
    dr_approval: ["согласование", "на согласовании"],
    dr_work: ["в работе"],
    dr_closed: ["закрытые", "закрыт", "закрыто"],
    rw_approval: ["согласование", "на согласовании"],
    rw_work: ["в работе"],
    rw_closed: ["закрытые", "закрыт", "закрыто"],
    draft: ["черновик", "черновики"],
    incoming: ["на принятии"],
    assign: ["назначить"],
    active: ["в работе"],
    review: ["на проверке"],
    revision: ["доработка"],
    done: ["закрытые", "закрыт"],
    rejected: ["отклонённые", "отклонён"],
  };
  const hit = (labels[stageKey] || []).some((x) => dl === x || dl.startsWith(x + " "));
  return hit ? "" : d;
}

/** Бейдж риска Димаша на карточке канбана. */
function riskHintHtml(r) {
  const risk = r?.risk;
  if (!risk || !risk.level || !risk.label) return "";
  return `<div class="risk-hint risk-hint--${esc(risk.level)}" title="${esc(risk.reason || risk.label)}">
    <span class="risk-hint-pulse" aria-hidden="true"></span>
    <span class="risk-hint-label">${esc(risk.label)}</span>
    ${risk.reason ? `<span class="risk-hint-reason">${esc(risk.reason)}</span>` : ""}
  </div>`;
}

function riskCardClass(r) {
  const level = r?.risk?.level;
  if (!level) return "";
  return ` has-risk has-risk-${esc(level)}`;
}

function prInboxCard(r) {
  const stage = r.phase || itemStageGroup(r);
  const detail = inboxUsefulDetail(r.my_pending_step || r.current_stage || "", stage);
  const subtitle = prCardSubtitle(r);
  const initiator = r.initiator_name || r.creator?.short_name || r.creator?.display_name || "—";
  let holdersArr = Array.isArray(r.active_holders) && r.active_holders.length
    ? r.active_holders.filter(Boolean).map(String)
    : String(r.active_holders_label || "").split("/").map((s) => s.trim()).filter(Boolean);
  if (initiator && initiator !== "—") {
    holdersArr = holdersArr.filter((n) => n !== initiator);
  }
  const holders = holdersArr.join(" / ");
  // Оплата/логистика: сначала инициатор, затем текущие ответственные по стадиям.
  const who = (stage === "payment" || stage === "logistics")
    ? [initiator !== "—" ? initiator : "", holders].filter(Boolean).join(" · ") || initiator
    : initiator;
  const statusExtra = prCardStatusExtra(r);
  const search = esc(inboxCardSearchBlob(r));
  const metaParts = (stage === "payment" || stage === "logistics")
    ? [who].filter(Boolean)
    : [who, detail].filter(Boolean);
  return `<article class="req-card req-card-pr req-card-compact req-card--${esc(stage)}${isMyInitiatedPr(r) ? " is-mine-pr" : ""}${riskCardClass(r)}" role="link" tabindex="0" data-search="${search}" data-pending="${r.my_pending ? "1" : "0"}" data-stage="${esc(stage)}" data-mine="${isMyInitiatedPr(r) ? "1" : "0"}" onclick="navigate('#pr/${r.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#pr/${r.id}')}">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      <div class="req-card-badges">
        ${isMyInitiatedPr(r) ? `<span class="pill pill-accent" title="Вы инициатор этого PR">мой</span>` : ""}
        ${r.my_pending ? `<span class="pill pill-warn">ждёт вас</span>` : ""}
        ${statusExtra}
      </div>
    </div>
    ${subtitle ? `<div class="req-title">${esc(subtitle)}</div>` : ""}
    <div class="req-meta">${esc(metaParts.join(" · ") || "—")}</div>
    ${riskHintHtml(r)}
    ${r.lines_count != null ? `<div class="req-card-foot muted">${r.lines_count} поз.</div>` : ""}
  </article>`;
}

async function renderInbox() {
  document.getElementById("pageTitle").textContent = "Дашборд";
  if (!state.departments.length) state.departments = await api("/api/departments");
  if (!state.requestTypes || !state.requestTypes.length) {
    try { state.requestTypes = await api("/api/request-types"); } catch { state.requestTypes = []; }
  }
  // Фильтр по типу: Все / PR / Другое. Этапы — канбан, не вкладки.
  const otherTypeTabs = (state.requestTypes || [])
    .filter(t => t.code && t.code !== "pr")
    .map(t => [`type:${t.code}`, t.name]);
  const typeTabs = [["all", "Все"], ["pr", "PR"], ["ncr", "NCR"], ["mr", "ПЗ"], ["dr", "ЗР КТД"], ["dwg", "Чертежи"], ["redline", "Red Line"], ["rw", "Rework"], ["wh", "Склад"], ["ack", "Ознакомление"], ...otherTypeTabs];
  let typeFilter = sessionStorage.getItem("inboxType") || "all";
  if (!typeTabs.some(([k]) => k === typeFilter)) typeFilter = "all";
  const minePr = inboxMinePrOn();
  const exportScopes = [["all", "Все доступные"], ["pr", "PR"]];
  const exportActiveScope = typeFilter === "pr" ? "pr" : "all";
  const saved = loadInboxExportPrefs();
  const today = localDateValue(new Date());
  const exportOpen = sessionStorage.getItem("inboxExportOpen") === "1";
  const searchQ = sessionStorage.getItem("inboxSearch") || "";
  const boardPrefs = loadInboxBoardPrefs();
  const prCols = orderedKanbanCols(PR_KANBAN_COLS, boardPrefs.prCols);
  const ncrCols = orderedKanbanCols(NCR_KANBAN_COLS, boardPrefs.ncrCols);
  const mrCols = orderedKanbanCols(MR_KANBAN_COLS, boardPrefs.mrCols);
  const drCols = orderedKanbanCols(DR_KANBAN_COLS, boardPrefs.drCols);
  const dwgCols = orderedKanbanCols(DWG_KANBAN_COLS, boardPrefs.dwgCols);
  const redlineCols = orderedKanbanCols(RL_KANBAN_COLS, boardPrefs.redlineCols);
  const rwCols = orderedKanbanCols(RW_KANBAN_COLS, boardPrefs.rwCols);
  const whCols = orderedKanbanCols(WH_KANBAN_COLS, boardPrefs.whCols);
  const ackCols = orderedKanbanCols(ACK_KANBAN_COLS, boardPrefs.ackCols);
  const reqCols = orderedKanbanCols(REQUEST_KANBAN_COLS, boardPrefs.reqCols);
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-primary btn-sm" onclick="navigate('#new-request')">+ Новая</button>
     <button type="button" class="btn btn-secondary btn-sm inbox-header-export" onclick="toggleInboxExportPanel()">Выгрузка Excel</button>`;
  document.getElementById("pageContent").innerHTML = `
    <div class="inbox-page">
      <div class="inbox-toolbar">
        <div class="inbox-tab-group">
          <span class="inbox-tab-label muted">Тип</span>
          <div class="tabs">${typeTabs.map(([k, l]) =>
            `<button type="button" class="tab${typeFilter === k ? " active" : ""}" onclick="setInboxFilter('inboxType','${k}')">${l}</button>`
          ).join("")}</div>
        </div>
        <div class="inbox-tab-group">
          <span class="inbox-tab-label muted">PR</span>
          <div class="tabs">
            <button type="button" class="tab${minePr ? " active" : ""}" title="Только PR, где вы инициатор" onclick="toggleInboxMinePr()">Мои PR</button>
          </div>
        </div>
        <div class="inbox-toolbar-right">
          <label class="inbox-search-wrap">
            <input id="inboxSearch" class="input" type="search" value="${esc(searchQ)}"
              placeholder="Поиск по номеру, теме, автору…"
              oninput="filterInboxBoard()" />
          </label>
          <button type="button" class="btn btn-secondary btn-sm inbox-settings-btn" title="Настройки дашборда" aria-label="Настройки дашборда" onclick="openInboxBoardSettings()">⚙ Настройки</button>
        </div>
      </div>
      <div class="inbox-export card${exportOpen ? " is-open" : ""}" id="inboxExportPanel" ${exportOpen ? "" : "hidden"}>
        <div class="inbox-export-head">
          <strong>Параметры выгрузки</strong>
          <span class="muted" style="font-size:12px">Не фильтруют доску — только Excel.</span>
        </div>
        <div class="inbox-export-filters">
          <label class="field compact">
            <span>Тип документа</span>
            <select id="exportDoc" class="select" onchange="syncExportDocControls()">
              <option value="requests"${typeFilter === "pr" ? "" : " selected"}>Заявки</option>
              <option value="pr"${typeFilter === "pr" ? " selected" : ""}>PR (закуп)</option>
            </select>
          </label>
          <label class="field compact" id="exportScopeWrap">
            <span>Категория</span>
            <select id="exportScope" class="select">
              <option value="${exportActiveScope}">Текущая вкладка</option>
              ${exportScopes.map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}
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
          <label class="field compact" id="exportDeptWrap">
            <span>Отдел</span>
            <select id="exportDept" class="select">
              <option value="">Все отделы</option>
              ${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}
            </select>
          </label>
          <label class="field compact" id="exportPriorityWrap">
            <span>Приоритет</span>
            <select id="exportPriority" class="select">
              <option value="">Все</option>
              ${Object.entries(PRIORITY_LABELS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}
            </select>
          </label>
          <label class="checkbox-inline" id="exportOverdueWrap">
            <input id="exportOverdueOnly" type="checkbox" />
            <span>Только просроченные</span>
          </label>
          <button type="button" class="btn btn-primary" onclick="exportInboxExcel()">Скачать Excel</button>
        </div>
      </div>
      <div id="inboxList"><p class="muted">Загрузка…</p></div>
    </div>`;
  applyInboxBoardPrefs(boardPrefs);
  restoreInboxExportPrefs(saved, exportActiveScope);
  syncExportDateControls();
  syncExportDocControls();
  try {
    const all = await api("/api/inbox/all");
    window._pageAiData = {
      kind: "inbox",
      type_filter: typeFilter,
      board_counts: inboxBoardCountsForAi(all),
      items: (all || []).slice(0, 200).map(inboxItemForAi),
      total: (all || []).length,
    };
    let typed = all.filter((x) => itemMatchesType(x, typeFilter));
    if (minePr) {
      // Только PR, где текущий пользователь — инициатор.
      typed = typed.filter((x) => isMyInitiatedPr(x));
    }
    let boardHtml = "";
    if (minePr) {
      boardHtml = `
        <div class="stage-kanban-section stage-kanban-section--pr">
          <h3 class="stage-kanban-heading"><span class="stage-kind-dot"></span>Мои PR (инициатор) · ${typed.length}</h3>
          <p class="muted" style="margin:0 0 10px;font-size:13px">Показаны только заявки на закуп, которые создали вы.</p>
          ${typed.length ? stageKanbanHtml(typed, prCols, prInboxCard) : `<div class="empty-state"><p>У вас пока нет своих PR</p></div>`}
        </div>`;
    } else if (typeFilter === "all") {
      const prs = typed.filter((x) => x.kind === "pr");
      const ncrs = typed.filter((x) => x.kind === "ncr");
      const mrs = typed.filter((x) => x.kind === "mr");
      const drs = typed.filter((x) => x.kind === "dr");
      const dwgs = typed.filter((x) => x.kind === "dwg");
      const redlines = typed.filter((x) => x.kind === "redline");
      const rws = typed.filter((x) => x.kind === "rw");
      const whs = typed.filter((x) => x.kind === "wh");
      const acks = typed.filter((x) => x.kind === "ack");
      const reqs = typed.filter((x) => x.kind === "request" || !x.kind);
      const sections = {
        pr: `<div class="stage-kanban-section stage-kanban-section--pr">
          <h3 class="stage-kanban-heading"><span class="stage-kind-dot"></span>PR · ${prs.length}</h3>
          ${stageKanbanHtml(prs, prCols, prInboxCard)}
        </div>`,
        ncr: `<div class="stage-kanban-section stage-kanban-section--ncr">
          <h3 class="stage-kanban-heading"><span class="stage-kind-dot"></span>NCR · ${ncrs.length}</h3>
          ${stageKanbanHtml(ncrs, ncrCols, ncrInboxCard)}
        </div>`,
        mr: `<div class="stage-kanban-section stage-kanban-section--mr">
          <h3 class="stage-kanban-heading"><span class="stage-kind-dot"></span>ПЗ · ${mrs.length}</h3>
          ${stageKanbanHtml(mrs, mrCols, mrInboxCard)}
        </div>`,
        dr: `<div class="stage-kanban-section stage-kanban-section--dr">
          <h3 class="stage-kanban-heading"><span class="stage-kind-dot"></span>ЗР КТД · ${drs.length}</h3>
          ${stageKanbanHtml(drs, drCols, drInboxCard)}
        </div>`,
        dwg: `<div class="stage-kanban-section stage-kanban-section--dwg">
          <h3 class="stage-kanban-heading"><span class="stage-kind-dot"></span>Чертежи · ${dwgs.length}</h3>
          ${stageKanbanHtml(dwgs, dwgCols, dwgInboxCard)}
        </div>`,
        redline: `<div class="stage-kanban-section stage-kanban-section--redline">
          <h3 class="stage-kanban-heading"><span class="stage-kind-dot"></span>Red Line · ${redlines.length}</h3>
          ${stageKanbanHtml(redlines, redlineCols, redlineInboxCard)}
        </div>`,
        rw: `<div class="stage-kanban-section stage-kanban-section--rw">
          <h3 class="stage-kanban-heading"><span class="stage-kind-dot"></span>Rework · ${rws.length}</h3>
          ${stageKanbanHtml(rws, rwCols, rwInboxCard)}
        </div>`,
        wh: `<div class="stage-kanban-section stage-kanban-section--wh">
          <h3 class="stage-kanban-heading"><span class="stage-kind-dot"></span>Склад · ${whs.length}</h3>
          ${stageKanbanHtml(whs, whCols, whInboxCard)}
        </div>`,
        ack: `<div class="stage-kanban-section stage-kanban-section--ack">
          <h3 class="stage-kanban-heading"><span class="stage-kind-dot"></span>Ознакомление · ${acks.length}</h3>
          ${stageKanbanHtml(acks, ackCols, ackInboxCard)}
        </div>`,
        req: `<div class="stage-kanban-section stage-kanban-section--req">
          <h3 class="stage-kanban-heading"><span class="stage-kind-dot"></span>Заявки · ${reqs.length}</h3>
          ${stageKanbanHtml(reqs, reqCols, requestCard)}
        </div>`,
      };
      boardHtml = boardPrefs.sectionOrder.map((k) => sections[k] || "").join("");
    } else if (typeFilter === "pr") {
      boardHtml = stageKanbanHtml(typed, prCols, prInboxCard);
    } else if (typeFilter === "ncr") {
      boardHtml = stageKanbanHtml(typed, ncrCols, ncrInboxCard);
    } else if (typeFilter === "mr") {
      boardHtml = stageKanbanHtml(typed, mrCols, mrInboxCard);
    } else if (typeFilter === "dr") {
      boardHtml = stageKanbanHtml(typed, drCols, drInboxCard);
    } else if (typeFilter === "dwg") {
      boardHtml = stageKanbanHtml(typed, dwgCols, dwgInboxCard);
    } else if (typeFilter === "redline") {
      boardHtml = stageKanbanHtml(typed, redlineCols, redlineInboxCard);
    } else if (typeFilter === "rw") {
      boardHtml = stageKanbanHtml(typed, rwCols, rwInboxCard);
    } else if (typeFilter === "wh") {
      boardHtml = stageKanbanHtml(typed, whCols, whInboxCard);
    } else if (typeFilter === "ack") {
      boardHtml = stageKanbanHtml(typed, ackCols, ackInboxCard);
    } else {
      boardHtml = stageKanbanHtml(typed, reqCols, requestCard);
    }
    document.getElementById("inboxList").innerHTML = (minePr || typed.length)
      ? `${inboxMobileBoardHtml(typed)}<div class="inbox-desktop-board">${boardHtml}</div>`
      : `<div class="empty-state"><p>Нет документов по выбранному типу</p></div>`;
    if (searchQ) filterInboxBoard();
  } catch (e) {
    document.getElementById("inboxList").innerHTML =
      `<div class="empty-state"><p class="muted">${esc(e.message || "Ошибка загрузки")}</p></div>`;
    toast(e.message || "Ошибка загрузки дашборда", "error");
  }
}

function toggleInboxExportPanel() {
  const panel = document.getElementById("inboxExportPanel");
  if (!panel) return;
  const open = panel.hidden;
  panel.hidden = !open;
  panel.classList.toggle("is-open", open);
  sessionStorage.setItem("inboxExportOpen", open ? "1" : "0");
  if (open) panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function filterInboxBoard() {
  const q = (document.getElementById("inboxSearch")?.value || "").toLowerCase().trim();
  sessionStorage.setItem("inboxSearch", q);
  document.querySelectorAll(".stage-kanban .kanban-col").forEach((col) => {
    let visible = 0;
    let pending = 0;
    col.querySelectorAll(".req-card").forEach((card) => {
      const show = !q || (card.dataset.search || "").includes(q);
      card.classList.toggle("hidden", !show);
      if (show) {
        visible += 1;
        if (card.dataset.pending === "1") pending += 1;
      }
    });
    const countEl = col.querySelector(".kanban-col-count");
    if (countEl) countEl.textContent = String(visible);
    let pendingEl = col.querySelector(".kanban-pending-count");
    if (pending > 0) {
      if (!pendingEl) {
        const title = col.querySelector(".kanban-col-title");
        const host = title?.querySelector(".kanban-col-toggle") || title;
        if (host) {
          pendingEl = document.createElement("span");
          pendingEl.className = "kanban-pending-count";
          pendingEl.title = "Ждут вашего действия";
          host.appendChild(pendingEl);
        }
      }
      if (pendingEl) pendingEl.textContent = ` · ${pending} вам`;
    } else if (pendingEl) {
      pendingEl.remove();
    }
  });
  // Мобильные вертикальные списки
  document.querySelectorAll(".inbox-mobile-list").forEach((list) => {
    let visible = 0;
    list.querySelectorAll(".req-card").forEach((card) => {
      const show = !q || (card.dataset.search || "").includes(q);
      card.classList.toggle("hidden", !show);
      if (show) visible += 1;
    });
    const section = list.closest(".inbox-mobile-section");
    const heading = section?.querySelector(".inbox-mobile-heading");
    if (!heading) return;
    const base = list.getAttribute("data-mobile-list") === "pending" ? "Мне согласовать" : "Остальные";
    heading.textContent = `${base} · ${visible}`;
  });
}

function setInboxFilter(key, value) {
  sessionStorage.setItem(key, value);
  if (key === "inboxType") {
    sessionStorage.removeItem("inboxStage");
  }
  renderRoute();
}

function localDateValue(d) {
  const p = companyDateParts(d instanceof Date ? d : new Date(d));
  return `${p.year}-${p.month}-${p.day}`;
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

const PR_STATUS_EXPORT_LABELS = {
  draft: "Черновик",
  in_approval: "На согласовании",
  approved: "Утверждён",
  rejected: "Отклонён",
  revision: "Доработка",
  closed: "Закрыт",
};

function syncExportDocControls() {
  const doc = document.getElementById("exportDoc")?.value || "requests";
  const isPr = doc === "pr";
  const toggle = (id, show) => { const el = document.getElementById(id); if (el) el.style.display = show ? "" : "none"; };
  // Для PR неприменимы: категория заявок, отдел, приоритет, «только просроченные».
  toggle("exportScopeWrap", !isPr);
  toggle("exportDeptWrap", !isPr);
  toggle("exportPriorityWrap", !isPr);
  toggle("exportOverdueWrap", !isPr);
  // Поле даты: у PR только «создан/обновлён».
  const dateField = document.getElementById("exportDateField");
  if (dateField) {
    [...dateField.options].forEach(o => {
      const prOnly = o.value === "created_at" || o.value === "updated_at";
      o.hidden = isPr && !prOnly;
    });
    if (isPr && (dateField.value === "due_at" || dateField.value === "closed_at")) dateField.value = "created_at";
  }
  // Список статусов зависит от типа документа.
  const statusSel = document.getElementById("exportStatus");
  if (statusSel) {
    const prev = statusSel.value;
    const labels = isPr ? PR_STATUS_EXPORT_LABELS : STATUS_LABELS;
    statusSel.innerHTML = `<option value="">Все статусы</option>` +
      Object.entries(labels).map(([k, v]) => `<option value="${k}">${v}</option>`).join("");
    if ([...statusSel.options].some(o => o.value === prev)) statusSel.value = prev; else statusSel.value = "";
  }
}

function buildPrExportParams() {
  const mode = document.getElementById("exportDateMode")?.value || "all";
  const params = new URLSearchParams();
  params.set("date_mode", mode);
  const df = document.getElementById("exportDateField")?.value || "created_at";
  params.set("date_field", df === "updated_at" ? "updated_at" : "created_at");
  if (mode === "day") {
    const d = document.getElementById("exportDay")?.value;
    if (!d) throw new Error("Укажите дату");
    params.set("day", d);
  }
  if (mode === "period") {
    const f = document.getElementById("exportFrom")?.value;
    const t = document.getElementById("exportTo")?.value;
    if (!f || !t) throw new Error("Укажите начало и конец периода");
    params.set("from_date", f);
    params.set("to_date", t);
  }
  const status = document.getElementById("exportStatus")?.value;
  if (status && PR_STATUS_EXPORT_LABELS[status]) params.set("status", status);
  return params;
}

async function exportInboxExcel() {
  const doc = document.getElementById("exportDoc")?.value || "requests";
  try {
    const stamp = localDateValue(new Date());
    if (doc === "pr") {
      const params = buildPrExportParams();
      await downloadBlob(`/api/pr/export.xlsx?${params}`, `wireflow-pr-${stamp}.xlsx`);
    } else {
      const params = buildRequestsExportParams();
      await downloadBlob(`/api/requests/export.xlsx?${params}`, `wireflow-zayavki-${stamp}.xlsx`);
    }
    toast("Excel-файл сформирован", "success");
  } catch (err) {
    toast(err.message || "Не удалось выгрузить Excel", "error");
  }
}

async function renderCreateRequestPicker() {
  document.getElementById("pageTitle").textContent = "Новая заявка";
  document.getElementById("headerActions").innerHTML = "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  let canNcr = false;
  let canMr = false;
  let canDr = false;
  let canDwg = false;
  let canRedline = false;
  let canRw = false;
  try {
    const meta = await api("/api/ncr/meta");
    canNcr = !!meta.can_create;
  } catch { /* ignore */ }
  try {
    const mrMeta = await api("/api/mr/meta");
    canMr = !!mrMeta.can_create;
  } catch {
    canMr = canAccessMrNav();
  }
  try {
    const drMeta = await api("/api/dr/meta");
    canDr = !!drMeta.can_create;
  } catch {
    canDr = canCreateDrClient();
  }
  try {
    const dwgMeta = await api("/api/dwg/meta");
    canDwg = !!dwgMeta.can_create;
  } catch {
    canDwg = canCreateDwgClient();
  }
  try {
    const rlMeta = await api("/api/redline/meta");
    canRedline = !!rlMeta.can_create;
  } catch {
    canRedline = canCreateRedlineClient();
  }
  try {
    const rwMeta = await api("/api/rw/meta");
    canRw = !!rwMeta.can_create;
  } catch {
    canRw = canCreateRwClient();
  }
  const kinds = DOCUMENT_CREATE_KINDS.filter((k) => {
    if (k.otkOnly && !canNcr) return false;
    if (k.techOnly && k.code === "mr" && !canMr) return false;
    if (k.techOnly && k.code === "dr" && !canDr) return false;
    if (k.techOnly && k.code === "rw" && !canRw) return false;
    if (k.techOnly && k.code === "redline" && !canRedline) return false;
    if (k.techOnly && !["mr", "dr", "rw", "redline"].includes(k.code) && !canMr && !canDr && !canRw && !canRedline) return false;
    if (k.designOnly && !canDwg) return false;
    return true;
  });
  document.getElementById("pageContent").innerHTML = `
    <div class="create-kind-page">
      <p class="page-subtitle muted">Выберите тип заявки — у каждого своя логика и форма.</p>
      <div class="create-kind-grid" role="list">
        ${kinds.map((k) => `
          <button type="button" class="create-kind-card" role="listitem" onclick="navigate('${k.route}')">
            <strong class="create-kind-title">${esc(k.label)}</strong>
            <span class="create-kind-desc muted">${esc(k.description)}</span>
          </button>`).join("")}
      </div>
    </div>`;
}

async function renderFormsHub() {
  document.getElementById("pageTitle").textContent = "Формы";
  document.getElementById("headerActions").innerHTML = "";
  const role = currentUser?.role;
  const access = {
    ncr: canAccessNcrNav(),
    mr: canAccessMrNav(),
    dr: canAccessDrNav(),
    dwg: canAccessDwgNav(),
    redline: canAccessRedlineNav(),
    rw: canAccessRwNav(),
    wh: canAccessWhNav(),
    ack: canAccessAckNav(),
  };
  const kinds = FORM_BOARD_KINDS.filter((k) => access[k.flag]);
  if (!kinds.length) {
    document.getElementById("pageContent").innerHTML =
      `<div class="empty-state"><p class="muted">Нет доступных форм для вашей роли.</p></div>`;
    return;
  }
  document.getElementById("pageContent").innerHTML = `
    <div class="create-kind-page">
      <p class="page-subtitle muted">Выберите форму — откроется канбан / список этого типа.</p>
      <div class="create-kind-grid" role="list">
        ${kinds.map((k) => `
          <button type="button" class="create-kind-card" role="listitem" onclick="navigate('${k.route}')">
            <strong class="create-kind-title">${esc(k.label)}</strong>
            <span class="create-kind-desc muted">${esc(k.description)}</span>
          </button>`).join("")}
      </div>
    </div>`;
}

async function renderOtherRequest() {
  document.getElementById("pageTitle").textContent = "Новая заявка · Другое";
  document.getElementById("headerActions").innerHTML = "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка формы…</p></div>`;
  try {
    if (!state.departments.length) state.departments = await api("/api/departments");
    if (!state.requestTypes.length) state.requestTypes = await api("/api/request-types");
    const otherType = state.requestTypes.find((t) => t.code === "other")
      || state.requestTypes.find((t) => (t.name || "").toLowerCase().includes("другое"));
    if (!otherType) {
      throw new Error("Тип «Другое» не найден. Обратитесь к администратору — нужна миграция other.");
    }
    document.getElementById("pageContent").innerHTML = `
    <div class="page-head">
      <button type="button" class="btn btn-link" onclick="navigate('#new-request')">← Выбор типа заявки</button>
    </div>
    <div class="card max-w-form">
      <form id="newRequestForm" class="form-stack" onsubmit="event.preventDefault();saveRequest(true)">
        <input id="nrType" type="hidden" value="${otherType.id}" />
        <label class="field">
          <span>Целевой отдел</span>
          <select id="nrDept" class="select" required>
            ${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}
          </select>
        </label>
        <fieldset class="field">
          <span>Кому назначить</span>
          <div class="radio-row">
            <label class="radio-label"><input type="radio" name="nrScope" value="department" /> Весь отдел</label>
            <label class="radio-label"><input type="radio" name="nrScope" value="person" checked /> Конкретный сотрудник</label>
          </div>
          <p class="field-hint">«Конкретный сотрудник» — задача сразу уходит выбранному человеку (можно из любого отдела). «Весь отдел» — начальник отдела сам назначит исполнителя.</p>
        </fieldset>
        <label class="field" id="nrAssigneeWrap">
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
          <input id="nrDue" type="datetime-local" class="input" step="900" />
        </label>
        <p class="field-hint">Например: 15 июля 2026 г. 14:00. Если не указать — рассчитается по SLA.</p>
        <div id="nrDynamicFields" class="dynamic-fields"></div>
        <div>
          <div class="section-head"><strong>Чек-лист</strong><button type="button" class="btn btn-secondary btn-sm" onclick="addNewChecklistRow()">+ Пункт</button></div>
          <div id="nrChecklist"></div>
        </div>
        <div class="flex-gap">
          <button type="button" class="btn btn-secondary" id="nrSaveDraftBtn">Сохранить черновик</button>
          <button type="submit" class="btn btn-primary" id="nrSubmitBtn">Отправить заявку</button>
        </div>
      </form>
    </div>`;
    document.getElementById("nrSaveDraftBtn").addEventListener("click", () => saveRequest(false));
    document.querySelectorAll('input[name="nrScope"]').forEach(el => {
      el.addEventListener("change", toggleNewRequestAssignee);
    });
    toggleNewRequestAssignee();
    loadNewRequestAssignees();
    document.getElementById("nrDue").value = defaultDueLocal(1);
    renderNewDynamicFields();
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Не удалось открыть форму заявки")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#new-request/other')">Повторить</button>
      <button type="button" class="btn btn-link btn-sm" onclick="navigate('#new-request')">← Выбор типа заявки</button></div>`;
    toast(e.message || "Не удалось открыть форму заявки", "error");
  }
}

async function renderNewRequest() {
  return renderOtherRequest();
}

function assigneeOptionLabel(u) {
  const dept = u.department_name ? ` · ${u.department_name}` : "";
  return `${u.display_name}${dept} (${u.login})`;
}

function isOtherRequestTypeId(typeId) {
  const t = (state.requestTypes || []).find((x) => x.id === typeId);
  return t?.code === "other" || /другое/i.test(t?.name || "");
}

function toggleNewRequestAssignee() {
  const scope = document.querySelector('input[name="nrScope"]:checked')?.value || "person";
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
  if (!wrap || !select) return;
  const scope = document.querySelector('input[name="nrScope"]:checked')?.value || "person";
  if (scope !== "person") return;
  select.innerHTML = '<option value="">Загрузка…</option>';
  try {
    const users = await api("/api/users/directory");
    select.innerHTML = users.length
      ? `<option value="">Выберите сотрудника</option>${users.map(u => `<option value="${u.id}">${esc(assigneeOptionLabel(u))}</option>`).join("")}`
      : '<option value="">Нет активных сотрудников</option>';
  } catch {
    select.innerHTML = '<option value="">Не удалось загрузить список</option>';
  }
}

async function saveRequest(submit) {
  try {
    const title = document.getElementById("nrTitle")?.value?.trim();
    if (!title) return toast("Укажите заголовок заявки", "error");
    const dueRaw = document.getElementById("nrDue").value;
    const scope = document.querySelector('input[name="nrScope"]:checked')?.value || "department";
    const assigneeId = document.getElementById("nrAssignee")?.value || null;
    if (submit && scope === "person" && !assigneeId) {
      return toast("Выберите исполнителя", "error");
    }
    const body = {
      type_id: document.getElementById("nrType").value,
      target_department_id: document.getElementById("nrDept").value,
      title,
      description: document.getElementById("nrDesc").value,
      priority: document.getElementById("nrPriority").value,
      assignment_scope: scope,
      assignee_id: scope === "person" ? assigneeId : null,
      form_data_json: collectDynamicForm("nrDynamicFields"),
      checklist: [...document.querySelectorAll("#nrChecklist input")].map(input => ({ title: input.value.trim() })).filter(x => x.title),
      submit,
    };
    if (dueRaw) body.due_at = fromDateTimeLocal(dueRaw);
    const r = await api("/api/requests", { method: "POST", body: JSON.stringify(body), dedupeKey: "create-request" });
    toast(submit ? "Заявка отправлена" : "Черновик сохранён", "success");
    navigate(`#request/${r.number}`);
  } catch (e) {
    toast(e.message || "Не удалось сохранить заявку", "error");
  }
}

async function renderRequest(number) {
  document.getElementById("pageTitle").textContent = number;
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка заявки…</p></div>`;
  try {
    const r = await api(`/api/requests/${number}`);
    const isOther = (r.type_code || "").toLowerCase() === "other" || /другое/i.test(r.type_name || "");
    const [comments, history, stages, attachments, watchers, checklist, treeChecklist] = await Promise.all([
      api(`/api/requests/${number}/comments`),
      api(`/api/requests/${number}/history`),
      api(`/api/requests/${number}/stages`).catch(() => []),
      api(`/api/requests/${number}/attachments`).catch(() => []),
      api(`/api/requests/${number}/watchers`).catch(() => []),
      api(`/api/requests/${number}/checklist`).catch(() => []),
      isOther ? api(`/api/requests/${number}/tree-checklist`).catch(() => ({ items: [], can_edit_structure: false })) : Promise.resolve(null),
    ]);
    const editable = !["closed", "rejected"].includes(r.status);
    window._currentRequest = r;
    window._requestStages = stages;
    window._requestTreeChecklist = treeChecklist;
    window._pageAiData = {
      kind: "request",
      request: r,
      stages: stages,
    };
    const selectedStageId = getSelectedStageId(number, stages);
    window._selectedStageId = selectedStageId;
    const selectedStage = stages.find(s => s.id === selectedStageId) || null;
    const checklistCard = isOther
      ? `<div class="card" id="requestTreeChecklistCard">${requestTreeChecklistHtml(number, treeChecklist, r)}</div>`
      : `<div class="card">
          <div class="section-head"><h3 class="card-title">Чек-лист</h3><button type="button" class="btn btn-secondary btn-sm" onclick="addChecklistItem('${r.number}')">+ Пункт</button></div>
          <div id="requestChecklist">${checklistHtml(r.number, checklist)}</div>
        </div>`;

  document.getElementById("pageContent").innerHTML = `
    <div class="pr-with-chat request-with-chat">
    <div class="pr-with-chat-main request-page">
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

        ${isOther ? "" : `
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
        </div>`}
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
        ${checklistCard}
        <div class="card">
          <div class="section-head"><h3 class="card-title">Наблюдатели</h3><button type="button" class="btn btn-secondary btn-sm" onclick="openWatcherModal('${r.number}')">Добавить</button></div>
          <div>${watchersHtml(r.number, watchers)}</div>
        </div>
        ${canEditDue(r) ? `
        <div class="card">
          <h3 class="card-title">Изменить срок</h3>
          <div class="flex-gap">
            <input id="dueEditInput" type="datetime-local" class="input" step="900" value="${toDateTimeLocal(r.due_at)}" style="flex:1" />
            <button type="button" class="btn btn-secondary btn-sm" onclick="saveDueDate('${r.number}')">Сохранить</button>
          </div>
        </div>` : ""}
        <div class="card">
          <h3 class="card-title">Комментарии к заявке</h3>
          <div>${comments.map(c => `
            <div class="comment${c.is_system ? " comment-system" : ""}">
              <div class="comment-meta">${esc(c.author_name || "Система")} · ${formatDocDate(c.created_at)}</div>
              ${esc(c.body)}
            </div>`).join("") || '<p class="muted">Комментариев пока нет</p>'}</div>
          <div class="comment-input-row">
            <input id="commentInput" class="input" placeholder="Написать комментарий…" />
            <button class="btn btn-primary btn-sm" onclick="postComment('${r.number}')">Отправить</button>
          </div>
        </div>
        <div class="card">
          <h3 class="card-title">Димаш AI</h3>
          <div class="comment-input-row">
            <input id="aiQuestion" class="input" placeholder="Вопрос по заявке или регламенту…" />
            <button class="btn btn-secondary btn-sm" onclick="askAi('${r.number}')">Спросить у Димаша</button>
          </div>
          <div id="aiAnswer" class="ai-answer" style="display:none"></div>
        </div>
        ${r.can_delete ? `<div class="card">
          <button type="button" class="btn btn-danger btn-sm" onclick="deleteRequest('${r.number}')">Удалить заявку навсегда</button>
        </div>` : `<div class="card" id="deletionReqBox-request-${r.number}"></div>`}
      </div>
      <div>
        <div class="card">
          <h3 class="card-title">История статусов</h3>
          ${history.map(h => `
            <div class="list-row">
              <span>${esc(STATUS_LABELS[h.from_status] || h.from_status || "—")} → <strong>${esc(STATUS_LABELS[h.to_status] || h.to_status)}</strong></span>
              <span class="list-muted">${formatDate(h.created_at)}</span>
            </div>`).join("") || '<p class="muted">Нет записей</p>'}
        </div>
        <div class="card">
          <h3 class="card-title">Вложения заявки</h3>
          <div id="requestAttachments" class="attachment-grid">${requestAttachmentsHtml(r.number, attachments, editable)}</div>
          <label class="btn btn-secondary btn-sm" style="margin-top:12px">Добавить файлы
            <input class="hidden" type="file" id="attachFile" multiple onchange="uploadAttachment('${r.number}')" />
          </label>
          <progress id="attachProgress" class="hidden" value="0" max="100" style="width:100%;margin-top:8px"></progress>
        </div>
      </div>
    </div>
    </div>
    ${entityHistoryBlockHtml("request", r.number)}
    ${entitySideChatHtml("request", r.id, r.number, "Сообщение по заявке… Enter — отправить")}
    </div>`;

  if (selectedStage) loadStageAttachmentPreviews(number, [selectedStage]);
  loadRequestAttachmentPreviews(number, attachments);
  mountEntitySideChat("request", r.id, r.number);
  mountEntityHistory("request", r.number);
  mountDeletionRequestControls("request", r.number, r.number, `deletionReqBox-request-${r.number}`);
  } catch (err) {
    document.getElementById("pageContent").innerHTML = `
      <div class="card">
        <h3 class="card-title">Не удалось открыть заявку</h3>
        <p class="muted">${esc(err.message || "Ошибка загрузки")}</p>
        <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">К дашборду</button>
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
        : `<div class="stage-file-link">${fileActionLinks(`/api/requests/${number}/stages/${s.id}/attachments/${a.id}/file`, a.filename, a.filename)}</div>`}
      <div class="stage-file-meta">${esc(a.uploaded_by_name || "")} · ${formatFileSize(a.size)}</div>
      ${editable ? `<button type="button" class="stage-file-delete" onclick="deleteStageAttachment('${number}','${s.id}','${a.id}')">×</button>` : ""}
    </div>`).join("");

  return `
    <div class="stage-detail-head">
      <div>
        <h4 class="stage-detail-title">${esc(s.title)}</h4>
        <p class="stage-detail-meta">${esc(s.created_by_name || "")} · ${formatDocDate(s.created_at)}</p>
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
          <div class="comment-meta">${esc(c.author_name || "")} · ${formatDocDate(c.created_at)}</div>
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
        <input type="file" class="hidden" multiple accept="image/*,.pdf,.doc,.docx,.xls,.xlsx,.zip" onchange="uploadStageFile('${number}','${s.id}', this)" />
        <span class="btn btn-secondary btn-sm">Фото или файлы</span>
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
  const files = [...(input.files || [])];
  if (!files.length) return;
  const fd = new FormData();
  files.forEach(file => fd.append("files", file));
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
        <input id="dlgDue" type="datetime-local" class="input" step="900" />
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

async function deleteRequest(number) {
  const ok = await confirmModal(
    `Заявка ${number} будет удалена безвозвратно вместе с комментариями, вложениями, этапами и чатом. Продолжить?`,
    "Удалить заявку",
    true
  );
  if (!ok) return;
  try {
    await api(`/api/requests/${number}`, { method: "DELETE", dedupeKey: `delete-request:${number}` });
    toast("Заявка удалена", "success");
    navigate("#inbox");
  } catch (err) {
    toast(err.message || "Не удалось удалить заявку", "error");
  }
}

async function openAssignModal(number) {
  const r = window._currentRequest || await api(`/api/requests/${number}`);
  const isOther = (r.type_code || "").toLowerCase() === "other" || /другое/i.test(r.type_name || "");
  let users = [];
  try {
    users = isOther
      ? await api("/api/users/directory")
      : await api(`/api/users/department/${r.target_department_id}`);
  } catch {
    users = [];
  }
  if (!users.length) {
    toast(isOther ? "Нет доступных исполнителей" : "В отделе нет доступных исполнителей", "error");
    return;
  }
  openModal(
    "Назначить исполнителя",
    `<div class="form-stack">
      <label class="field"><span>Исполнитель</span>
        <select id="assignUser" class="select">
          ${users.map(u => `<option value="${u.id}">${esc(isOther ? assigneeOptionLabel(u) : `${u.display_name} (${u.login})`)}</option>`).join("")}
        </select>
      </label>
      <label class="field"><span>Срок исполнения</span>
        <input id="assignDue" type="datetime-local" class="input" step="900" value="${toDateTimeLocal(r.due_at) || defaultDueLocal(1)}" />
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
  try {
    // Только контекст заявки — без BOM/RAG платформы
    if (!window._pageAiData || window._pageAiData.kind !== "request") {
      window._pageAiData = {
        kind: "request",
        request: window._currentRequest || { number },
        stages: window._requestStages || [],
      };
    }
    const result = await api("/api/dimash/ask-page", {
      method: "POST",
      body: JSON.stringify({
        question,
        page: location.hash || `#request/${number}`,
        page_title: document.getElementById("pageTitle")?.textContent || number,
        context: collectPageAiContext(),
      }),
      timeout: 120000,
    });
    el.textContent = result.answer || "Пустой ответ";
  } catch (e) {
    el.textContent = e.message || "Димаш не ответил";
  }
}

async function uploadAttachment(number) {
  const files = [...(document.getElementById("attachFile").files || [])];
  if (!files.length) return;
  const fd = new FormData();
  files.forEach(file => fd.append("files", file));
  const progress=document.getElementById("attachProgress");
  try { await uploadWithProgress(`/api/requests/${number}/attachments`,fd,p=>{if(progress){progress.classList.remove("hidden");progress.value=p;}}); toast(files.length > 1 ? "Файлы загружены" : "Файл загружен", "success"); renderRoute(); }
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

async function renderDeptWorkload() {
  if (!currentUser?.can_department_workload) {
    document.getElementById("pageTitle").textContent = "Доступ ограничен";
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Раздел доступен руководителям отделов.</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">← На дашборд</button></div>`;
    return;
  }
  document.getElementById("pageTitle").textContent = "Нагрузка отдела";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const meta = await api("/api/department-workload/meta");
    const deptId = window._deptWorkloadDeptId || meta.departments?.[0]?.id || "";
    const data = deptId ? await api(`/api/department-workload?department_id=${encodeURIComponent(deptId)}`) : { employees: [], department: null, total_items: 0 };
    const deptOpts = (meta.departments || []).map((d) =>
      `<option value="${d.id}"${d.id === deptId ? " selected" : ""}>${esc(d.name)}</option>`
    ).join("");
    const kindTone = { ncr: "accent", mr: "warn", dr: "muted", dwg: "accent", rw: "warn", wh: "muted", pr: "accent", request: "muted" };
    const rows = (data.employees || []).map((emp) => {
      const items = emp.items || [];
      if (!items.length) {
        return `<div class="card" style="padding:12px;margin-bottom:10px">
          <div><strong>${esc(emp.user?.short_name || emp.user?.display_name)}</strong>
            <span class="muted">${emp.user?.job_title ? ` · ${esc(emp.user.job_title)}` : ""}</span></div>
          <p class="muted" style="margin:8px 0 0">Нет активных задач</p>
        </div>`;
      }
      const list = items.map((it) => `
        <div class="list-row" style="align-items:flex-start;gap:8px;padding:8px 0;border-bottom:1px solid var(--border,#eee)">
          <div style="flex:1">
            <div>
              <span class="pill pill-${kindTone[it.kind] || "muted"}" style="font-size:11px">${esc(it.kind_label)}</span>
              <button type="button" class="btn btn-link btn-sm" onclick="navigate('${esc(it.link)}')">${esc(it.number)}</button>
              <span class="muted">· ${esc(it.role)}</span>
            </div>
            <div style="margin-top:2px">${esc(it.title || "")}</div>
            <div class="muted" style="font-size:12px;margin-top:2px">${esc(it.status_label || it.status || "")}</div>
          </div>
          ${(it.can_reassign || (data.can_reassign && it.reassign_role)) ? `<button type="button" class="btn btn-secondary btn-sm" style="flex-shrink:0" onclick="openDeptReassign('${esc(deptId)}','${esc(it.kind)}','${esc(it.id)}','${esc(it.reassign_role)}','${esc(it.user_id)}','${esc(it.number)}')">Переназначить</button>` : ""}
        </div>`).join("");
      return `<div class="card" style="padding:12px;margin-bottom:10px">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
          <div><strong>${esc(emp.user?.short_name || emp.user?.display_name)}</strong>
            <span class="muted">${emp.user?.job_title ? ` · ${esc(emp.user.job_title)}` : ""}</span></div>
          <span class="badge badge-warning">${items.length} активн.</span>
        </div>
        <div style="margin-top:8px">${list}</div>
      </div>`;
    }).join("") || `<p class="muted">В отделе нет активных сотрудников или задач.</p>`;

    document.getElementById("pageContent").innerHTML = `
      <div class="page-head" style="margin-bottom:12px">
        <div>
          <h1 class="page-title">Нагрузка отдела</h1>
          <p class="page-subtitle muted">Кто из сотрудников на каких NCR, ПЗ, чертежах, Rework и других формах. Руководитель может переназначить задачу другому сотруднику отдела.</p>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">← На дашборд</button>
      </div>
      ${meta.can_view_all ? `<div class="toolbar" style="margin-bottom:12px">
        <select id="deptWorkloadSelect" class="select" onchange="window._deptWorkloadDeptId=this.value;renderDeptWorkload()">
          ${deptOpts || "<option>—</option>"}
        </select>
      </div>` : ""}
      <div class="muted" style="margin-bottom:12px">
        ${data.department ? `<strong>${esc(data.department.name)}</strong> · всего активных назначений: <strong>${data.total_items || 0}</strong>` : ""}
      </div>
      ${rows}`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message)}</p></div>`;
    toast(e.message, "error");
  }
}

async function openDeptReassign(deptId, kind, entityId, roleKey, currentUserId, docNumber) {
  if (!deptId || !kind || !entityId || !roleKey) return;
  try {
    const params = new URLSearchParams({ department_id: deptId });
    if (currentUserId) params.set("exclude_user_id", currentUserId);
    const { candidates } = await api(`/api/department-workload/candidates?${params}`);
    if (!candidates?.length) {
      toast("Нет других сотрудников в отделе для переназначения", "error");
      return;
    }
    const opts = candidates.map((c) =>
      `<option value="${c.id}">${esc(c.short_name || c.display_name)}${c.job_title ? ` · ${esc(c.job_title)}` : ""}</option>`
    ).join("");
    const html = `
      <div class="modal-overlay" id="deptReassignModal" onclick="if(event.target===this)closeDeptReassignModal()">
        <div class="modal card" style="max-width:420px" onclick="event.stopPropagation()">
          <h3 style="margin:0 0 8px">Переназначить задачу</h3>
          <p class="muted" style="margin:0 0 12px">${esc(docNumber)}</p>
          <label class="label">Новый исполнитель</label>
          <select id="deptReassignSelect" class="select" style="width:100%;margin-bottom:12px">${opts}</select>
          <div style="display:flex;gap:8px;justify-content:flex-end">
            <button type="button" class="btn btn-secondary btn-sm" onclick="closeDeptReassignModal()">Отмена</button>
            <button type="button" class="btn btn-primary btn-sm" id="deptReassignSubmit">Переназначить</button>
          </div>
        </div>
      </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
    document.getElementById("deptReassignSubmit").onclick = async () => {
      const newUserId = document.getElementById("deptReassignSelect")?.value;
      if (!newUserId) return;
      try {
        await api("/api/department-workload/reassign", {
          method: "POST",
          body: JSON.stringify({
            department_id: deptId,
            kind,
            entity_id: entityId,
            role_key: roleKey,
            new_user_id: newUserId,
          }),
        });
        closeDeptReassignModal();
        toast("Задача переназначена", "success");
        renderDeptWorkload();
      } catch (err) {
        toast(err.message || "Ошибка переназначения", "error");
      }
    };
  } catch (e) {
    toast(e.message || "Не удалось загрузить список сотрудников", "error");
  }
}

function closeDeptReassignModal() {
  document.getElementById("deptReassignModal")?.remove();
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
    return `<div class="${cellCls}" role="button" tabindex="0" onclick="selectCalendarDay('${key}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();selectCalendarDay('${key}')}">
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
        ? `<article class="req-card planner-cal-card" role="link" tabindex="0" onclick="sessionStorage.setItem('plannerOpenTask','${item.id}');navigate('#planner')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();sessionStorage.setItem('plannerOpenTask','${item.id}');navigate('#planner')}">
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

/* ===== Конференц-зал: календарь занятости и бронирование ===== */

const conferenceState = { year: null, month: null, selected: null, items: [], today: "", loaded: false };

function confTimeToMin(value) {
  const m = String(value || "").match(/^(\d{1,2}):(\d{2})$/);
  return m ? Number(m[1]) * 60 + Number(m[2]) : 0;
}

function confMinToTime(min) {
  const clamped = Math.max(0, Math.min(23 * 60 + 55, Math.round(min)));
  return `${String(Math.floor(clamped / 60)).padStart(2, "0")}:${String(clamped % 60).padStart(2, "0")}`;
}

function confDayKey(year, month, day) {
  return `${year}-${String(month + 1).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

function confDayLabel(key) {
  if (!key) return "";
  const d = new Date(`${key}T00:00:00`);
  if (Number.isNaN(d.getTime())) return key;
  return `${d.getDate()} ${MONTHS_RU[d.getMonth()]} ${d.getFullYear()} г.`;
}

function confNowMinutes() {
  const p = companyDateParts(new Date());
  return Number(p.hour) * 60 + Number(p.minute);
}

/** Подсказка полей: после последней брони дня, но не раньше «сейчас». */
function confDefaultTimes(dayKey, dayItems) {
  let startMin = 9 * 60;
  for (const item of dayItems) startMin = Math.max(startMin, confTimeToMin(item.end_time));
  if (dayKey === conferenceState.today) {
    const now = Math.ceil((confNowMinutes() + 5) / 15) * 15;
    startMin = Math.max(startMin, now);
  }
  startMin = Math.min(startMin, 22 * 60);
  return { start: confMinToTime(startMin), end: confMinToTime(Math.min(startMin + 60, 23 * 60 + 55)) };
}

async function loadConferenceMonth() {
  const data = await api(`/api/conference/bookings?year=${conferenceState.year}&month=${conferenceState.month + 1}`);
  conferenceState.items = data.items || [];
  conferenceState.today = data.today || "";
  conferenceState.loaded = true;
  return data;
}

async function renderConference() {
  document.getElementById("pageTitle").textContent = "Конференц-зал";
  if (conferenceState.year === null) {
    const now = new Date();
    const p = companyDateParts(now);
    conferenceState.year = Number(p.year);
    conferenceState.month = Number(p.month) - 1;
    conferenceState.selected = `${p.year}-${p.month}-${p.day}`;
  }
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="list-muted">Загрузка…</p></div>`;
  try {
    await loadConferenceMonth();
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="form-error">${esc(e.message)}</p></div>`;
    return;
  }
  drawConference();
}

async function conferenceShift(delta) {
  let m = conferenceState.month + delta;
  let y = conferenceState.year;
  if (m < 0) { m = 11; y -= 1; }
  if (m > 11) { m = 0; y += 1; }
  conferenceState.month = m;
  conferenceState.year = y;
  try {
    await loadConferenceMonth();
  } catch (e) {
    toast(e.message, "error");
    return;
  }
  drawConference();
}

async function conferenceToday() {
  const p = companyDateParts(new Date());
  conferenceState.year = Number(p.year);
  conferenceState.month = Number(p.month) - 1;
  conferenceState.selected = `${p.year}-${p.month}-${p.day}`;
  try {
    await loadConferenceMonth();
  } catch (e) {
    toast(e.message, "error");
    return;
  }
  drawConference();
}

function selectConferenceDay(key) {
  conferenceState.selected = key;
  drawConference();
}

function drawConference() {
  const { year, month, selected, today } = conferenceState;
  const buckets = {};
  for (const b of conferenceState.items) (buckets[b.day] ||= []).push(b);
  for (const key of Object.keys(buckets)) {
    buckets[key].sort((a, b) => confTimeToMin(a.start_time) - confTimeToMin(b.start_time));
  }

  const first = new Date(year, month, 1);
  const startOffset = (first.getDay() + 6) % 7; // неделя с понедельника
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const cells = [];
  for (let i = 0; i < startOffset; i++) cells.push(null);
  for (let day = 1; day <= daysInMonth; day++) cells.push(day);
  while (cells.length % 7 !== 0) cells.push(null);

  const cellHtml = cells.map(day => {
    if (day === null) return `<div class="cal-cell cal-cell-empty"></div>`;
    const key = confDayKey(year, month, day);
    const items = buckets[key] || [];
    const cellCls = [
      "cal-cell",
      key === today ? "cal-cell-today" : "",
      key === selected ? "cal-cell-selected" : "",
      items.length ? "cal-cell-has" : "",
      key < today ? "cal-cell-past" : "",
    ].filter(Boolean).join(" ");
    const chips = items.slice(0, 3).map(b => {
      const label = `${b.start_time}–${b.end_time}${b.user ? ` · ${esc(b.user)}` : ""}`;
      const title = [b.title, b.user].filter(Boolean).join(" · ");
      return `<span class="cal-chip ${b.is_mine ? "cal-chip-mine" : "cal-chip-busy"}" title="${esc(title)}">${label}</span>`;
    }).join("");
    const more = items.length > 3 ? `<span class="cal-more">+${items.length - 3} ещё</span>` : "";
    const count = items.length ? `<span class="cal-count">${items.length}</span>` : "";
    return `<div class="${cellCls}" role="button" tabindex="0" onclick="selectConferenceDay('${key}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();selectConferenceDay('${key}')}">
      <div class="cal-cell-head"><span class="cal-daynum">${day}</span>${count}</div>
      <div class="cal-chips">${chips}${more}</div>
    </div>`;
  }).join("");

  document.getElementById("pageContent").innerHTML = `
    <div class="calendar-layout conf-calendar">
      <div class="card calendar-card">
        <div class="cal-toolbar">
          <div class="cal-nav">
            <button type="button" class="btn btn-secondary btn-sm" onclick="conferenceShift(-1)" aria-label="Предыдущий месяц">‹</button>
            <button type="button" class="btn btn-secondary btn-sm" onclick="conferenceToday()">Сегодня</button>
            <button type="button" class="btn btn-secondary btn-sm" onclick="conferenceShift(1)" aria-label="Следующий месяц">›</button>
          </div>
          <h3 class="cal-title">${MONTHS_NOM_RU[month]} ${year}</h3>
        </div>
        <p class="list-muted" style="margin:0 0 10px">В каждом дне видно, в какое время зал занят. Нажмите день, чтобы забронировать. Броней в месяце: ${conferenceState.items.length}.</p>
        <div class="cal-weekdays">${WEEKDAYS_RU.map(d => `<div class="cal-weekday">${d}</div>`).join("")}</div>
        <div class="cal-grid">${cellHtml}</div>
      </div>
      <div class="card calendar-day-panel">
        ${conferenceDayPanel(buckets[selected] || [])}
      </div>
    </div>`;
}

function conferenceDayPanel(dayItems) {
  const key = conferenceState.selected;
  if (!key) return `<h3 class="card-title">Бронь</h3><div class="empty-state"><p>Выберите день в календаре</p></div>`;
  const isPast = key < conferenceState.today;
  const busy = dayItems.length
    ? `<div class="conf-slots">${dayItems.map(b => `
        <div class="conf-slot${b.is_mine ? " conf-slot-mine" : ""}${b.is_past ? " conf-slot-past" : ""}">
          <div class="conf-slot-time">${b.start_time}–${b.end_time}</div>
          <div class="conf-slot-body">
            <div class="conf-slot-title">${esc(b.title || "Без темы")}</div>
            <div class="list-muted">${esc(b.user || "—")}${b.is_mine ? " · моя бронь" : ""}</div>
          </div>
          ${b.can_cancel ? `<button type="button" class="btn btn-secondary btn-sm" onclick="cancelConferenceBooking('${b.id}')">Снять</button>` : ""}
        </div>`).join("")}</div>`
    : `<p class="list-muted">Зал свободен весь день.</p>`;

  const def = confDefaultTimes(key, dayItems);
  const form = isPast
    ? `<p class="list-muted">День уже прошёл — бронировать нельзя.</p>`
    : `<div class="conf-form">
        <div class="form-group">
          <label class="form-label" for="confTitle">Тема встречи</label>
          <input type="text" id="confTitle" class="form-input" maxlength="256" placeholder="Например: планёрка по проекту">
        </div>
        <div class="conf-form-times">
          <div class="form-group">
            <label class="form-label" for="confStart">Начало</label>
            <input type="time" id="confStart" class="form-input" step="300" value="${def.start}">
          </div>
          <div class="form-group">
            <label class="form-label" for="confEnd">Конец</label>
            <input type="time" id="confEnd" class="form-input" step="300" value="${def.end}">
          </div>
        </div>
        <button type="button" class="btn btn-primary" onclick="bookConference('${key}')">Забронировать</button>
      </div>`;

  return `
    <h3 class="card-title">${confDayLabel(key)}</h3>
    ${busy}
    <hr class="conf-divider">
    ${form}`;
}

async function bookConference(day) {
  const start = document.getElementById("confStart")?.value || "";
  const end = document.getElementById("confEnd")?.value || "";
  const title = document.getElementById("confTitle")?.value || "";
  if (!start || !end) return toast("Укажите начало и конец брони", "error");
  if (confTimeToMin(end) <= confTimeToMin(start)) return toast("Конец должен быть позже начала", "error");
  try {
    await api("/api/conference/bookings", {
      method: "POST",
      body: JSON.stringify({ day, start_time: start.slice(0, 5), end_time: end.slice(0, 5), title: title.trim() }),
    });
    toast("Зал забронирован", "success");
    await loadConferenceMonth();
    drawConference();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function cancelConferenceBooking(bookingId) {
  if (!await confirmModal("Снять эту бронь конференц-зала?", "Снятие брони", true)) return;
  try {
    await api(`/api/conference/bookings/${bookingId}`, { method: "DELETE" });
    toast("Бронь снята", "success");
    await loadConferenceMonth();
    drawConference();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function renderDashboard() {
  document.getElementById("pageTitle").textContent = "Статистика";
  try {
    const [summary, byDept, bottlenecks, load] = await Promise.all([
      api("/api/dashboard/summary?period=30d"),
      api("/api/dashboard/by-department"),
      api("/api/dashboard/bottlenecks"),
      api("/api/dashboard/assignee-load"),
    ]);
    window._pageAiData = {
      kind: "dashboard",
      period: "30d",
      summary,
      by_department: byDept,
      bottlenecks,
      assignee_load: load,
    };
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
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Нет доступа к статистике")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">← На дашборд</button></div>`;
  }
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
  return d.toLocaleString("ru", tzDateOpts({ day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }));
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
    fileLink = `<span class="archive-file-link">${fileActionLinks(`/api/requests/${requestNumber}/stages/${stageId}/attachments/${attId}/file`, ev.body, ev.body)}</span>`;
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
    if (window._pageAiData?.kind === "archive") {
      window._pageAiData.current = data;
    }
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
  window._pageAiData = {
    kind: "archive",
    total: data.total ?? (data.items || []).length,
    items: (data.items || []).slice(0, 100).map(i => ({
      number: i.number,
      title: i.title,
      status: i.status,
      overdue: !!i.overdue,
      department_name: i.department_name || i.target_department_name,
      initiator_name: i.initiator_name,
      assignee_name: i.assignee_name,
    })),
    current: window._archiveCurrent || null,
  };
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
    await downloadBlob(`/api/requests/export.xlsx?${params}`, `wireflow-archive-${localDateValue(new Date())}.xlsx`);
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
  window._pageAiData = {
    kind: "kpi",
    period_days: Number(period),
    summary,
    employees: (data.items || []).slice(0, 100).map(e => ({
      id: e.id,
      display_name: e.display_name,
      department_name: e.department_name,
      role: e.role,
      stats: {
        active: e.stats?.active ?? 0,
        completed: e.stats?.completed ?? 0,
        overdue_active: e.stats?.overdue_active ?? 0,
        rejected: e.stats?.rejected ?? 0,
        completed_period: e.stats?.completed_period ?? 0,
      },
    })),
  };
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
  const prev = window._pageAiData && window._pageAiData.kind === "kpi_employee" ? window._pageAiData : {};
  window._pageAiData = {
    ...prev,
    kind: "kpi_employee",
    user_id: userId,
    filter,
    items: (data.items || []).slice(0, 100),
    total: data.total,
  };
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
  window._pageAiData = { kind: "kpi_employee", employee: e, stats: s, period_days: Number(period) };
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

/* ===== Все пользователи: список сотрудников с переходом в личный чат ===== */

async function renderPeople() {
  document.getElementById("pageTitle").textContent = "Все пользователи";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка сотрудников…</p></div>`;
  let users = [];
  try {
    users = await api("/api/users/directory");
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="form-error">${esc(e.message)}</p></div>`;
    return;
  }
  users = (Array.isArray(users) ? users : []).filter(u => u && u.id);
  window._peopleList = users;
  const depts = [...new Set(users.map(u => u.department_name).filter(Boolean))].sort((a, b) => a.localeCompare(b, "ru"));

  document.getElementById("pageContent").innerHTML = `
    <div class="people-page">
      <div class="card people-toolbar">
        <input id="peopleSearch" class="input" type="search" placeholder="ФИО, логин, отдел или должность…"
          autocomplete="off" spellcheck="false" oninput="filterPeople()" />
        <select id="peopleDept" class="select" onchange="filterPeople()">
          <option value="">Все отделы</option>
          ${depts.map(d => `<option value="${esc(d)}">${esc(d)}</option>`).join("")}
        </select>
        <span id="peopleCount" class="muted"></span>
      </div>
      <div id="peopleGrid" class="people-grid">${users.map(peopleCardHtml).join("")}</div>
      <div id="peopleEmpty" class="empty-state hidden"><p>Никого не нашли по этому запросу</p></div>
    </div>`;
  filterPeople();
}

function peopleCardHtml(u) {
  const name = u.display_name || u.login || "Пользователь";
  const title = u.job_title || ROLE_LABELS[u.role] || u.role || "";
  const search = esc(`${name} ${u.login || ""} ${u.department_name || ""} ${title}`.toLowerCase());
  const isMe = u.id === currentUser?.id;
  const action = isMe
    ? `<span class="badge">Это вы</span>`
    : `<button type="button" class="btn btn-secondary btn-sm" onclick="openDmChannel('${u.id}')">Написать</button>`;
  return `<article class="card people-card" data-search="${search}" data-dept="${esc(u.department_name || "")}">
    ${userAvatarHtml(u, "xl", true, u.id)}
    <div class="people-card-name">${esc(name)}</div>
    <div class="people-card-title">${esc(title || "—")}</div>
    <div class="people-card-dept">${esc(u.department_name || "Без отдела")}</div>
    <div class="people-card-actions">${action}</div>
  </article>`;
}

function filterPeople() {
  const q = (document.getElementById("peopleSearch")?.value || "").trim().toLowerCase();
  const dept = document.getElementById("peopleDept")?.value || "";
  let shown = 0;
  document.querySelectorAll("#peopleGrid .people-card").forEach(card => {
    const okQ = !q || (card.dataset.search || "").includes(q);
    const okDept = !dept || card.dataset.dept === dept;
    const visible = okQ && okDept;
    card.classList.toggle("hidden", !visible);
    if (visible) shown += 1;
  });
  const total = (window._peopleList || []).length;
  const count = document.getElementById("peopleCount");
  if (count) count.textContent = shown === total ? `Сотрудников: ${total}` : `Показано ${shown} из ${total}`;
  document.getElementById("peopleEmpty")?.classList.toggle("hidden", shown > 0);
}

async function renderChat() {
  document.getElementById("pageTitle").textContent = "Сообщения";
  const channels = await api("/api/chats/channels");
  window._chatChannels = channels;
  window._chatSearchQ = window._chatSearchQ || "";
  document.getElementById("pageContent").innerHTML = `
    <div class="chat-layout">
      <div class="card chat-channels">
        <h3 class="card-title">Каналы</h3>
        <button type="button" class="btn btn-secondary btn-sm btn-block" onclick="openDmModal()">+ Личное сообщение</button>
        <div class="chat-search-wrap">
          <input id="chatChannelSearch" class="input chat-search-input" type="search"
            placeholder="Поиск по названию или людям…"
            value="${esc(window._chatSearchQ || "")}"
            autocomplete="off" spellcheck="false"
            oninput="onChatChannelSearch(this.value)" />
        </div>
        <div id="chatChannelList" style="margin-top:8px"></div>
        <div id="chatPeopleResults" class="chat-people-results" hidden></div>
      </div>
      <div class="chat-panel">
        <div id="chatTitle" class="chat-head">Выберите канал <span id="chatStatus" class="chat-status offline">не подключено</span></div>
        <div id="chatMessages" class="chat-messages"></div>
        <div class="chat-compose">
          <div class="chat-compose-main">
            <div id="chatAttachPreview" class="chat-attach-preview hidden"></div>
            <textarea id="chatInput" class="input" rows="1" placeholder="Сообщение… (Enter — отправить, Shift+Enter — новая строка)" disabled></textarea>
          </div>
          <label class="btn btn-secondary btn-sm chat-attach-btn" title="Прикрепить файл (PNG, PDF и др.)">
            📎
            <input id="chatAttachInput" type="file" multiple accept=".png,.jpg,.jpeg,.webp,.gif,.pdf,.docx,.xlsx,.pptx,.txt,.csv,.zip,image/*" hidden disabled onchange="onChatFilesSelected(this)" />
          </label>
          <button id="chatSend" type="button" class="btn btn-primary btn-sm" onclick="sendChat()" disabled>Отправить</button>
        </div>
      </div>
    </div>`;
  renderChatChannelList();
  renderChatPeopleResults();
  loadDmCandidates().then((users) => {
    window._chatPeople = users;
    if ((window._chatSearchQ || "").trim()) renderChatPeopleResults();
  }).catch(() => {});
  document.getElementById("chatInput").addEventListener("keydown", e => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendChat(); }
  });
  startChatUnreadPoll();
  const pending = sessionStorage.getItem("pendingChatChannel");
  if (pending) {
    sessionStorage.removeItem("pendingChatChannel");
    const ch = channels.find(c => c.id === pending);
    openChat(pending, ch?.name || "");
    return;
  }
  const last = sessionStorage.getItem("lastChatChannel");
  if (last && channels.some(c => c.id === last)) {
    const ch = channels.find(c => c.id === last);
    openChat(last, ch?.name || "");
  }
}

function channelSearchHaystack(c) {
  const name = String(c.name || "");
  const members = Array.isArray(c.member_names) ? c.member_names.join(" ") : "";
  return `${name} ${name.replace(/^#/, "")} ${members} ${c.type || ""}`.toLowerCase();
}

function filteredChatChannels() {
  const q = (window._chatSearchQ || "").trim().toLowerCase();
  const channels = window._chatChannels || [];
  if (!q) return channels;
  return channels.filter((c) => channelSearchHaystack(c).includes(q));
}

function onChatChannelSearch(value) {
  window._chatSearchQ = value || "";
  renderChatChannelList();
  renderChatPeopleResults();
}

function renderChatChannelList() {
  const list = document.getElementById("chatChannelList");
  if (!list) return;
  const channels = filteredChatChannels();
  const q = (window._chatSearchQ || "").trim();
  if (!channels.length) {
    list.innerHTML = q
      ? '<p class="muted" style="padding:6px 4px">Чаты не найдены</p>'
      : '<p class="muted">Нет каналов</p>';
  } else {
    if (q) {
      list.innerHTML = `<div class="chat-search-section">Чаты</div>${channels.map(channelBtnHtml).join("")}`;
    } else {
      list.innerHTML = channels.map(channelBtnHtml).join("");
    }
  }
  const activeId = window._activeChat;
  if (activeId) {
    document.querySelectorAll("#chatChannelList .channel-btn").forEach((x) => {
      x.classList.toggle("active", x.dataset.channel === activeId);
    });
  }
}

async function renderChatPeopleResults() {
  const box = document.getElementById("chatPeopleResults");
  if (!box) return;
  const q = (window._chatSearchQ || "").trim().toLowerCase();
  if (q.length < 1) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  if (!window._chatPeople) {
    try {
      window._chatPeople = await loadDmCandidates();
    } catch {
      window._chatPeople = [];
    }
  }
  const people = (window._chatPeople || []).filter((u) => {
    const hay = `${u.display_name || ""} ${u.login || ""} ${u.department_name || ""} ${u.job_title || ""} ${u.short_name || ""}`.toLowerCase();
    return hay.includes(q);
  }).slice(0, 15);
  if (!people.length) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  box.hidden = false;
  box.innerHTML = `<div class="chat-search-section">Люди</div>${people.map((u) => {
    const meta = [u.job_title, u.department_name].filter(Boolean).join(" · ");
    return `<button type="button" class="channel-btn chat-people-btn" onclick="startDmWithUser('${u.id}')">
      <span class="channel-name">${esc(u.display_name || u.login || "Сотрудник")}</span>
      ${meta ? `<span class="chat-people-meta muted">${esc(meta)}</span>` : ""}
    </button>`;
  }).join("")}`;
}

async function startDmWithUser(userId) {
  if (!userId) return;
  try {
    const ch = await api("/api/chats/channels/dm", {
      method: "POST",
      body: JSON.stringify({ user_id: userId }),
      dedupeKey: "create-dm",
    });
    window._chatSearchQ = "";
    const search = document.getElementById("chatChannelSearch");
    if (search) search.value = "";
    if (!window._chatChannels) window._chatChannels = [];
    if (!window._chatChannels.some((c) => c.id === ch.id)) {
      window._chatChannels.unshift(ch);
    }
    renderChatChannelList();
    renderChatPeopleResults();
    openChat(ch.id, ch.name);
  } catch (e) {
    toast(e.message || "Не удалось открыть личный чат", "error");
  }
}

function channelBtnHtml(c) {
  const unread = Number(c.unread) || 0;
  const unreadCls = unread > 0 ? "has-unread" : "";
  const badge = unread > 0
    ? `<span class="channel-unread" data-unread="${c.id}">${unread > 99 ? "99+" : unread}</span>`
    : `<span class="channel-unread hidden" data-unread="${c.id}"></span>`;
  return `<button type="button" class="channel-btn ${unreadCls}" data-channel="${c.id}" onclick="openChat('${c.id}',this.dataset.name)" data-name="${esc(c.name)}"><span class="channel-name">${esc(c.name)}</span>${badge}</button>`;
}

function setChannelUnreadBadge(channelId, count) {
  const btn = document.querySelector(`.channel-btn[data-channel="${channelId}"]`);
  const badge = document.querySelector(`[data-unread="${channelId}"]`);
  if (!btn || !badge) return;
  const n = Number(count) || 0;
  if (n > 0) {
    badge.textContent = n > 99 ? "99+" : String(n);
    badge.classList.remove("hidden");
    btn.classList.add("has-unread");
  } else {
    badge.textContent = "";
    badge.classList.add("hidden");
    btn.classList.remove("has-unread");
  }
}

async function refreshChatUnreadBadges() {
  if (!document.getElementById("chatChannelList")) return;
  try {
    const channels = await api("/api/chats/channels");
    window._chatChannels = channels;
    renderChatChannelList();
    if (window._activeChat) setChannelUnreadBadge(window._activeChat, 0);
  } catch {}
}

function startChatUnreadPoll() {
  clearInterval(chatUnreadPollTimer);
  chatUnreadPollTimer = setInterval(() => {
    if (!document.getElementById("chatChannelList")) {
      clearInterval(chatUnreadPollTimer);
      chatUnreadPollTimer = null;
      return;
    }
    refreshChatUnreadBadges();
  }, 15000);
}

function entityDocHash(entityType, entityId) {
  if (!entityType || !entityId) return null;
  const map = {
    request: "request",
    pr: "pr",
    ncr: "ncr",
    mr: "mr",
    dr: "dr",
    dwg: "dwg",
    rw: "rw",
    wh: "wh",
    project: "project",
  };
  const kind = map[entityType];
  return kind ? `#${kind}/${entityId}` : null;
}

/** В разделе «Сообщения» номер формы в шапке — ссылка на карточку. */
function chatEntityTitleHtml(name, channel) {
  const titleText = esc(name || channel?.name || "Канал");
  const onMessages = (location.hash || "").split("?")[0] === "#chat";
  const hash = entityDocHash(channel?.entity_type, channel?.entity_id);
  if (!onMessages || !hash) return titleText;
  return `<button type="button" class="chat-entity-link" title="Открыть документ" onclick="navigate('${hash}')">${titleText}</button>`;
}

async function openChat(channelId, name) {
  if (!channelId) return;
  const seq = (window._chatOpenSeq = (window._chatOpenSeq || 0) + 1);
  clearTimeout(chatReconnectTimer);
  if (chatSocket) {
    chatSocket.onclose = null;
    chatSocket.onmessage = null;
    try { chatSocket.close(); } catch (_e) { /* ignore */ }
    chatSocket = null;
  }
  window._activeChatSocketId = null;

  const channel = (window._chatChannels || []).find(c => c.id === channelId);
  const archived = !!channel?.is_archived;
  const titleEl = document.getElementById("chatTitle");
  const inputEl = document.getElementById("chatInput");
  const sendEl = document.getElementById("chatSend");
  const attachInput = document.getElementById("chatAttachInput");
  const box = document.getElementById("chatMessages");
  if (!titleEl || !box) return;

  titleEl.innerHTML = `${chatEntityTitleHtml(name || channel?.name || "Канал", channel)}${archived ? ' <span class="pill pill-muted">архив</span>' : ""} <span id="chatStatus" class="chat-status offline">загрузка…</span>`;
  if (inputEl) inputEl.disabled = true;
  if (sendEl) sendEl.disabled = true;
  if (attachInput) attachInput.disabled = true;
  window._activeChat = channelId;
  window._chatPendingFiles = [];
  window._chatOldestAt = null;
  window._chatHasMore = false;
  renderChatAttachPreview();
  box.innerHTML = `<p class="muted" style="padding:8px">Загрузка сообщений…</p>`;
  document.querySelectorAll(".channel-btn").forEach(x => x.classList.toggle("active", x.dataset.channel === channelId));
  sessionStorage.setItem("lastChatChannel", channelId);

  let msgs = [];
  try {
    msgs = await api(`/api/chats/channels/${channelId}/messages?limit=50`);
  } catch (e) {
    if (seq !== window._chatOpenSeq || window._activeChat !== channelId) return;
    box.innerHTML = `<p class="muted" style="padding:8px">${esc(e.message || "Не удалось загрузить сообщения")}</p>`;
    setChatStatus("ошибка", false);
    return;
  }
  if (seq !== window._chatOpenSeq || window._activeChat !== channelId) return;

  window._chatOldestAt = msgs[0]?.created_at || null;
  window._chatHasMore = msgs.length >= 50;
  const olderBtn = window._chatHasMore
    ? '<button type="button" class="btn btn-secondary btn-sm load-older" onclick="loadOlderChat()">Загрузить более ранние</button>'
    : "";
  box.innerHTML = `${olderBtn}${msgs.map(chatMessageHtml).join("")}` || `<p class="muted" style="padding:8px">Пока нет сообщений</p>`;
  box.scrollTop = box.scrollHeight;
  hydrateSecureImages(box);

  if (!archived) {
    connectChatSocket(channelId, seq);
    if (inputEl) inputEl.disabled = false;
    if (sendEl) sendEl.disabled = false;
    if (attachInput) attachInput.disabled = false;
  } else {
    setChatStatus("архив", false);
  }

  try {
    await api(`/api/chats/channels/${channelId}/read`, { method: "POST", body: "{}" });
    if (seq === window._chatOpenSeq && window._activeChat === channelId) {
      setChannelUnreadBadge(channelId, 0);
    }
  } catch {}
}

async function openEntityChat(entityType, entityId) {
  try {
    const ch = await api(`/api/chats/entity/${entityType}/${entityId}`, { method: "POST", body: "{}" });
    sessionStorage.setItem("pendingChatChannel", ch.id);
    navigate("#chat");
  } catch (e) {
    toast(e.message || "Не удалось открыть чат", "error");
  }
}

function entitySideChatHtml(entityType, entityId, title, placeholder) {
  const ph = placeholder || "Сообщение… Enter — отправить";
  return `<aside class="entity-side-chat pr-side-chat" aria-label="Чат">
    <div class="chat-panel entity-side-chat-panel pr-side-chat-panel">
      <div class="entity-side-chat-toolbar pr-side-chat-toolbar">
        <div id="chatTitle" class="chat-head">Чат ${esc(title || "")}
          <span id="chatStatus" class="chat-status offline">загрузка…</span>
        </div>
        <button type="button" class="btn btn-link btn-sm entity-side-chat-expand pr-side-chat-expand" title="Открыть в разделе Сообщения" onclick="openEntityChat('${entityType}','${entityId}')">↗</button>
      </div>
      <div id="chatMessages" class="chat-messages"><p class="muted" style="padding:8px">Загрузка чата…</p></div>
      <div class="chat-compose">
        <div class="chat-compose-main">
          <div id="chatAttachPreview" class="chat-attach-preview hidden"></div>
          <textarea id="chatInput" class="input" rows="2" placeholder="${esc(ph)}" disabled></textarea>
        </div>
        <label class="btn btn-secondary btn-sm chat-attach-btn" title="Прикрепить файл">
          📎
          <input id="chatAttachInput" type="file" multiple accept=".png,.jpg,.jpeg,.webp,.gif,.pdf,.docx,.xlsx,.pptx,.txt,.csv,.zip,image/*" hidden disabled onchange="onChatFilesSelected(this)" />
        </label>
        <button id="chatSend" type="button" class="btn btn-primary btn-sm" onclick="sendChat()" disabled>Отправить</button>
      </div>
    </div>
  </aside>`;
}

function prSideChatHtml(prId, title) {
  return entitySideChatHtml("pr", prId, title || "PR", "Вопрос по PR… Enter — отправить");
}

function entityHistoryDomId(entityType, entityId) {
  return `entityHistory-${entityType}-${String(entityId).replace(/[^a-zA-Z0-9_-]/g, "_")}`;
}

function entityHistoryBlockHtml(entityType, entityId) {
  return `<div class="card entity-history-card" id="${entityHistoryDomId(entityType, entityId)}" style="margin-top:12px;padding:12px">
    <h3 class="card-title" style="margin-top:0">История изменений</h3>
    <div class="entity-history-list"><p class="muted" style="margin:0">Загрузка…</p></div>
  </div>`;
}

async function mountEntityHistory(entityType, entityId) {
  const root = document.getElementById(entityHistoryDomId(entityType, entityId));
  if (!root) return;
  const list = root.querySelector(".entity-history-list");
  if (!list) return;
  try {
    const items = await api(
      `/api/entities/${encodeURIComponent(entityType)}/${encodeURIComponent(entityId)}/history`
    );
    if (!items?.length) {
      list.innerHTML = '<p class="muted" style="margin:0">Пока нет записей</p>';
      return;
    }
    list.innerHTML = items.map((h) => `
      <div class="entity-history-row" style="padding:8px 0;border-bottom:1px solid var(--border,#2a2f3a)">
        <div>${esc(h.text || "—")}</div>
        <div class="muted" style="font-size:12px;margin-top:2px">${esc(h.actor_name || "—")} · ${formatDocDate(h.at)}</div>
      </div>`).join("");
  } catch (e) {
    list.innerHTML = `<p class="muted" style="margin:0">${esc(e.message || "Не удалось загрузить историю")}</p>`;
  }
}

async function mountEntitySideChat(entityType, entityId, title) {
  if (!entityId || !document.getElementById("chatMessages")) return;
  try {
    const ch = await api(`/api/chats/entity/${entityType}/${entityId}`, { method: "POST", body: "{}" });
    window._chatChannels = window._chatChannels || [];
    if (!window._chatChannels.some((c) => c.id === ch.id)) {
      window._chatChannels.unshift(ch);
    }
    const input = document.getElementById("chatInput");
    if (input && !input.dataset.entityChatBound) {
      input.dataset.entityChatBound = "1";
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          sendChat();
        }
      });
    }
    await openChat(ch.id, ch.name || title || "Чат");
    startChatUnreadPoll();
  } catch (e) {
    const box = document.getElementById("chatMessages");
    if (box) {
      box.innerHTML = `<p class="muted" style="padding:8px">${esc(e.message || "Чат недоступен")}</p>`;
    }
    setChatStatus("нет доступа", false);
  }
}

async function mountPrSideChat(prId) {
  return mountEntitySideChat("pr", prId, "Чат PR");
}

function dimashStoreKey() {
  return `dimashChats:${currentUser?.id || "anon"}`;
}

function loadDimashChatsLocal() {
  try {
    return JSON.parse(localStorage.getItem(dimashStoreKey()) || "[]");
  } catch {
    return [];
  }
}

function saveDimashChatsLocal(items) {
  localStorage.setItem(dimashStoreKey(), JSON.stringify((items || []).slice(0, 40)));
}

function rememberDimashChat(chat) {
  if (!chat?.id) return;
  const items = loadDimashChatsLocal().filter(c => c.id !== chat.id);
  items.unshift({
    id: chat.id,
    title: chat.title || "Виртуальный Димаш",
    created_at: chat.created_at || new Date().toISOString(),
  });
  saveDimashChatsLocal(items);
}

window._dimashPendingFiles = [];

function dimashExtractExports(text) {
  const raw = String(text || "");
  const re = /(?:\/api\/exports\/|\\api\\exports\\|exports[\\/])([A-Za-z0-9][A-Za-z0-9._\-]{0,200}\.(?:step|stp|stl|xlsx|py))/gi;
  const names = [];
  let m;
  while ((m = re.exec(raw))) {
    const name = m[1].split(/[/\\]/).pop();
    if (name && !names.includes(name)) names.push(name);
  }
  return names;
}

function dimashExportChips(names) {
  if (!names?.length) return "";
  return `<div class="dimash-msg-files">${names.map(f => {
    const safe = JSON.stringify(f);
    const path = JSON.stringify(`/api/dimash/exports/${encodeURIComponent(f)}`);
    return `<button type="button" class="dimash-file-chip dimash-dl" onclick='downloadBlob(${path}, ${safe}).catch(e=>toast(e.message,"error"))'>⬇ ${esc(f)}</button>`;
  }).join("")}</div>`;
}

function dimashArtifactsFromCad(result) {
  const names = [];
  const arts = result?.artifacts;
  if (arts && typeof arts === "object") {
    for (const v of Object.values(arts)) {
      if (typeof v !== "string") continue;
      const base = v.split(/[/\\]/).pop();
      if (/\.(step|stp|stl|xlsx|py)$/i.test(base) && !names.includes(base)) names.push(base);
    }
  }
  for (const n of dimashExtractExports(result?.result || result?.answer || "")) {
    if (!names.includes(n)) names.push(n);
  }
  return names;
}

function dimashMsgHtml(m) {
  const role = m.role === "assistant" ? "assistant" : "user";
  const who = role === "assistant" ? "Димаш" : "Вы";
  const body = esc(String(m.content || "")).replace(/\n/g, "<br>");
  const files = Array.isArray(m._files) && m._files.length
    ? `<div class="dimash-msg-files">${m._files.map(n => `<span class="dimash-file-chip">${esc(n)}</span>`).join("")}</div>`
    : "";
  const exports = dimashExportChips(m._exports || dimashExtractExports(m.content || ""));
  return `<div class="dimash-msg dimash-msg-${role}">
    <div class="dimash-msg-meta">${esc(who)}${m.created_at ? ` · ${formatNotifDate(m.created_at)}` : ""}</div>
    ${files}
    ${exports}
    <div class="dimash-msg-body">${body}</div>
  </div>`;
}

function dimashUploadName(u) {
  return u?.filename || u?.name || u?.original_name || u?.path || "файл";
}

function renderDimashUploads(uploads) {
  const el = document.getElementById("dimashUploads");
  if (!el) return;
  const items = Array.isArray(uploads) ? uploads : [];
  if (!items.length) {
    el.innerHTML = `<span class="muted">К чату пока нет файлов — кнопка «Файл»: PDF/даташит/Excel. После загрузки файлы остаются в этом чате.</span>`;
    return;
  }
  el.innerHTML = `<span class="muted">Файлы в памяти чата (повторно грузить не нужно):</span> ${items.map(u =>
    `<span class="dimash-file-chip" title="${esc(u.source === "crm" ? "сохранено в WireFlow" : "AI")}">${esc(dimashUploadName(u))}</span>`
  ).join("")}`;
}

function renderDimashPendingFiles() {
  const el = document.getElementById("dimashPendingFiles");
  if (!el) return;
  const files = window._dimashPendingFiles || [];
  if (!files.length) {
    el.innerHTML = "";
    el.hidden = true;
    return;
  }
  el.hidden = false;
  el.innerHTML = files.map((f, i) =>
    `<span class="dimash-file-chip">${esc(f.name)} <button type="button" class="dimash-file-x" onclick="dimashRemovePendingFile(${i})" title="Убрать">×</button></span>`
  ).join("");
}

function dimashOnFilesPicked(input) {
  const picked = [...(input?.files || [])];
  if (!picked.length) return;
  const cur = window._dimashPendingFiles || [];
  const room = Math.max(0, 10 - cur.length);
  const next = [...cur, ...picked.slice(0, room)];
  if (picked.length > room) toast("Не больше 10 файлов за раз", "error");
  window._dimashPendingFiles = next;
  renderDimashPendingFiles();
  if (input) input.value = "";
}

function dimashRemovePendingFile(idx) {
  window._dimashPendingFiles = (window._dimashPendingFiles || []).filter((_, i) => i !== idx);
  renderDimashPendingFiles();
}

function dimashGetMode() {
  return window._dimashMode || sessionStorage.getItem("dimashMode") || "auto";
}

function dimashSetMode(mode) {
  const allowed = new Set(["auto", "file", "bom", "crm"]);
  const next = allowed.has(mode) ? mode : "auto";
  window._dimashMode = next;
  sessionStorage.setItem("dimashMode", next);
  document.querySelectorAll(".dimash-mode").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-mode") === next);
  });
  const input = document.getElementById("dimashInput");
  if (!input) return;
  const hints = {
    auto: "Авто: сам выберет файл / BOM / WireFlow. Или напишите #файл / #bom / #crm",
    file: "Режим «По файлу»: ответ только по PDF/Excel/DOCX в памяти чата",
    bom: "Режим BOM: спецификации и разворот из базы AI",
    crm: "Режим WireFlow: живые заявки, PR, просрочки",
  };
  input.placeholder = hints[next] || hints.auto;
}

async function renderDimash() {
  document.getElementById("pageTitle").textContent = "Виртуальный Димаш";
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="dimashNewChat()">+ Новый чат</button>`;
  const health = await api("/api/dimash/health").catch(() => ({ ok: false }));
  const chats = loadDimashChatsLocal();
  const activeId = sessionStorage.getItem("dimashActiveChat") || chats[0]?.id || "";
  if (!Array.isArray(window._dimashPendingFiles)) window._dimashPendingFiles = [];
  document.getElementById("pageContent").innerHTML = `
    <div class="dimash-layout">
      <aside class="card dimash-sidebar">
        <h3 class="card-title">Чаты</h3>
        <p class="muted" style="font-size:12px;margin:0 0 10px">Режимы: Авто · По файлу · BOM · WireFlow. Загруженный PDF/Excel остаётся в памяти чата.</p>
        <button type="button" class="btn btn-primary btn-sm btn-block" onclick="dimashNewChat()">+ Новый чат</button>
        <div id="dimashChatList" style="margin-top:10px">
          ${chats.length
            ? chats.map(c => `<button type="button" class="channel-btn${c.id === activeId ? " active" : ""}" data-dimash-chat="${c.id}" onclick="dimashOpenChat('${c.id}')">
                <span class="channel-name">${esc(c.title || "Чат")}</span>
              </button>`).join("")
            : `<p class="muted">Пока нет чатов — начните новый.</p>`}
        </div>
      </aside>
      <section class="card dimash-panel">
        <div class="dimash-head">
          <strong>Виртуальный Димаш</strong>
          <span class="chat-status ${health?.ok ? "online" : "offline"}">${health?.ok ? "AI онлайн" : "AI недоступен"}</span>
        </div>
        <div id="dimashUploads" class="dimash-uploads"></div>
        <div id="dimashMessages" class="dimash-messages">
          <div class="dimash-empty muted">Спросите по документации, BOM, загрузите файл или нажмите «3D», чтобы сгенерировать модель.</div>
        </div>
        <div id="dimashPendingFiles" class="dimash-pending" hidden></div>
        <div class="dimash-modes" id="dimashModes" role="group" aria-label="Режим Димаша">
          <button type="button" class="dimash-mode active" data-mode="auto" onclick="dimashSetMode('auto')">Авто</button>
          <button type="button" class="dimash-mode" data-mode="file" onclick="dimashSetMode('file')">По файлу</button>
          <button type="button" class="dimash-mode" data-mode="bom" onclick="dimashSetMode('bom')">BOM</button>
          <button type="button" class="dimash-mode" data-mode="crm" onclick="dimashSetMode('crm')">WireFlow</button>
        </div>
        <div class="dimash-compose">
          <input type="file" id="dimashFileInput" multiple hidden
            accept=".pdf,.xlsx,.xls,.docx,.docm,.txt,.csv,.md,.png,.jpg,.jpeg,.gif,.webp,.pptx"
            onchange="dimashOnFilesPicked(this)">
          <button type="button" class="btn btn-secondary" id="dimashFileBtn" title="Прикрепить PDF, Excel, DOCX, TXT"
            onclick="document.getElementById('dimashFileInput').click()">Файл</button>
          <button type="button" class="btn btn-secondary" id="dimashCadBtn" title="Сгенерировать 3D по описанию и/или даташиту"
            onclick="dimashGenerateCad()" ${health?.ok ? "" : "disabled"}>3D</button>
          <textarea id="dimashInput" class="input" rows="2" placeholder="Вопрос… Можно #файл / #bom / #crm в начале. Файл грузится один раз — дальше в памяти чата."></textarea>
          <button type="button" id="dimashSend" class="btn btn-primary" onclick="dimashSend()">Отправить</button>
        </div>
      </section>
    </div>`;
  document.getElementById("dimashInput")?.addEventListener("keydown", e => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      dimashSend();
    }
  });
  renderDimashPendingFiles();
  dimashSetMode(dimashGetMode());
  if (activeId) await dimashOpenChat(activeId);
  else if (health?.ok) await dimashNewChat(false);
}

async function dimashNewChat(navigateOpen = true) {
  try {
    const name = currentUser?.short_name || currentUser?.display_name || "сотрудник";
    const chat = await api("/api/dimash/chats", {
      method: "POST",
      body: JSON.stringify({ title: `Димаш · ${name}` }),
    });
    rememberDimashChat(chat);
    sessionStorage.setItem("dimashActiveChat", chat.id);
    window._dimashPendingFiles = [];
    if (navigateOpen) await renderDimash();
    else await dimashOpenChat(chat.id);
  } catch (e) {
    toast(e.message || "Не удалось создать чат", "error");
  }
}

async function dimashOpenChat(chatId) {
  sessionStorage.setItem("dimashActiveChat", chatId);
  document.querySelectorAll("[data-dimash-chat]").forEach(btn => {
    btn.classList.toggle("active", btn.getAttribute("data-dimash-chat") === chatId);
  });
  const box = document.getElementById("dimashMessages");
  if (!box) return;
  box.innerHTML = `<p class="muted">Загрузка…</p>`;
  renderDimashUploads([]);
  try {
    const [msgs, uploads] = await Promise.all([
      api(`/api/dimash/chats/${chatId}/messages`),
      api(`/api/dimash/chats/${chatId}/uploads`).catch(() => []),
    ]);
    window._dimashChatId = chatId;
    renderDimashUploads(uploads);
    if (!msgs.length) {
      box.innerHTML = `<div class="dimash-empty muted">Вопрос, файл (BOM/PDF) или кнопка «3D» — Димаш ответит по базе знаний и сгенерирует STEP/STL.</div>`;
    } else {
      box.innerHTML = msgs.map(dimashMsgHtml).join("");
      box.scrollTop = box.scrollHeight;
    }
  } catch (e) {
    box.innerHTML = `<p class="muted">${esc(e.message || "Ошибка загрузки")}</p>`;
  }
}

async function dimashSend() {
  const input = document.getElementById("dimashInput");
  const text = input?.value.trim() || "";
  const pending = [...(window._dimashPendingFiles || [])];
  if (!text && !pending.length) return;
  let chatId = window._dimashChatId || sessionStorage.getItem("dimashActiveChat");
  if (!chatId) {
    await dimashNewChat(false);
    chatId = window._dimashChatId || sessionStorage.getItem("dimashActiveChat");
  }
  if (!chatId) return;
  const sendBtn = document.getElementById("dimashSend");
  const fileBtn = document.getElementById("dimashFileBtn");
  const cadBtn = document.getElementById("dimashCadBtn");
  if (sendBtn) sendBtn.disabled = true;
  if (fileBtn) fileBtn.disabled = true;
  if (cadBtn) cadBtn.disabled = true;
  if (input) input.disabled = true;
  const box = document.getElementById("dimashMessages");
  const previewText = text || "Разбери прикреплённые файлы и ответь по ним.";
  if (box) {
    if (box.querySelector(".dimash-empty")) box.innerHTML = "";
    box.insertAdjacentHTML("beforeend", dimashMsgHtml({
      role: "user",
      content: previewText,
      created_at: new Date().toISOString(),
      _files: pending.map(f => f.name),
    }));
    box.insertAdjacentHTML("beforeend", `<div class="dimash-msg dimash-msg-assistant" id="dimashTyping"><div class="dimash-msg-meta">Димаш</div><div class="dimash-msg-body muted">Думает…</div></div>`);
    box.scrollTop = box.scrollHeight;
  }
  if (input) input.value = "";
  window._dimashPendingFiles = [];
  renderDimashPendingFiles();
  const fd = new FormData();
  fd.append("content", text);
  fd.append("mode", dimashGetMode());
  pending.forEach(f => fd.append("files", f));
  try {
    const msgs = await api(`/api/dimash/chats/${chatId}/messages`, {
      method: "POST",
      body: fd,
      timeout: 180000,
    });
    if (box) {
      box.innerHTML = (msgs || []).map(dimashMsgHtml).join("");
      box.scrollTop = box.scrollHeight;
    }
    const uploads = await api(`/api/dimash/chats/${chatId}/uploads`).catch(() => []);
    renderDimashUploads(uploads);
  } catch (e) {
    document.getElementById("dimashTyping")?.remove();
    toast(e.message || "Димаш не ответил", "error");
  } finally {
    if (sendBtn) sendBtn.disabled = false;
    if (fileBtn) fileBtn.disabled = false;
    if (cadBtn) cadBtn.disabled = false;
    if (input) {
      input.disabled = false;
      input.focus();
    }
  }
}

async function dimashGenerateCad() {
  const input = document.getElementById("dimashInput");
  const query = input?.value.trim() || "";
  const pending = [...(window._dimashPendingFiles || [])];
  if (!query && !pending.length) {
    toast("Прикрепите даташит кнопкой «Файл» и/или опишите деталь в поле ввода", "error");
    document.getElementById("dimashFileInput")?.click();
    return;
  }
  let chatId = window._dimashChatId || sessionStorage.getItem("dimashActiveChat");
  if (!chatId) {
    await dimashNewChat(false);
    chatId = window._dimashChatId || sessionStorage.getItem("dimashActiveChat");
  }
  if (!chatId) return;

  const cadPrompt = pending.length
    ? (query
      ? `Создай 3D модель (STEP/STL) по прикреплённым даташитам и описанию: ${query}`
      : "Создай 3D модель (STEP/STL) по прикреплённым даташитам. Возьми размеры и геометрию из файлов.")
    : `Создай 3D модель (STEP/STL): ${query}`;

  const sendBtn = document.getElementById("dimashSend");
  const fileBtn = document.getElementById("dimashFileBtn");
  const cadBtn = document.getElementById("dimashCadBtn");
  if (sendBtn) sendBtn.disabled = true;
  if (fileBtn) fileBtn.disabled = true;
  if (cadBtn) cadBtn.disabled = true;
  if (input) input.disabled = true;
  const box = document.getElementById("dimashMessages");
  if (box) {
    if (box.querySelector(".dimash-empty")) box.innerHTML = "";
    box.insertAdjacentHTML("beforeend", dimashMsgHtml({
      role: "user",
      content: cadPrompt,
      created_at: new Date().toISOString(),
      _files: pending.map(f => f.name),
    }));
    box.insertAdjacentHTML("beforeend", `<div class="dimash-msg dimash-msg-assistant" id="dimashTyping"><div class="dimash-msg-meta">Димаш · CAD</div><div class="dimash-msg-body muted">Смотрю даташит и генерирую модель… это может занять пару минут</div></div>`);
    box.scrollTop = box.scrollHeight;
  }
  if (input) input.value = "";
  window._dimashPendingFiles = [];
  renderDimashPendingFiles();

  try {
    // Сначала сохранить даташит в память чата WireFlow, затем CAD (с подмешиванием текста файлов)
    if (pending.length) {
      const fd = new FormData();
      pending.forEach(f => fd.append("files", f));
      await api(`/api/dimash/chats/${chatId}/files`, {
        method: "POST",
        body: fd,
        timeout: 120000,
      });
      const uploads = await api(`/api/dimash/chats/${chatId}/uploads`).catch(() => []);
      renderDimashUploads(uploads);
    }

    const result = await api("/api/dimash/cad/generate", {
      method: "POST",
      body: JSON.stringify({ query: query || cadPrompt, chat_id: chatId }),
      timeout: 300000,
    });
    const answer = result?.result || result?.answer || (result?.ok === false ? "Не удалось сгенерировать модель" : "Готово.");
    const exports = dimashArtifactsFromCad(result);
    document.getElementById("dimashTyping")?.remove();
    try {
      const msgs = await api(`/api/dimash/chats/${chatId}/messages`);
      if (msgs?.length && box) {
        box.innerHTML = msgs.map(dimashMsgHtml).join("");
        const listed = dimashExtractExports(JSON.stringify(msgs));
        const missing = exports.filter(f => !listed.includes(f));
        if (missing.length || !msgs.some(m => String(m.content || "").includes(String(answer).slice(0, 40)))) {
          box.insertAdjacentHTML("beforeend", dimashMsgHtml({
            role: "assistant",
            content: typeof answer === "string" ? answer : JSON.stringify(answer),
            created_at: new Date().toISOString(),
            _exports: exports,
          }));
        }
        box.scrollTop = box.scrollHeight;
        if (exports.length) toast(`Модель готова: ${exports.join(", ")}`, "success");
        return;
      }
    } catch { /* local bubble */ }
    if (box) {
      box.insertAdjacentHTML("beforeend", dimashMsgHtml({
        role: "assistant",
        content: typeof answer === "string" ? answer : JSON.stringify(answer),
        created_at: new Date().toISOString(),
        _exports: exports,
      }));
      box.scrollTop = box.scrollHeight;
    }
    if (exports.length) toast(`Модель готова: ${exports.join(", ")}`, "success");
  } catch (e) {
    document.getElementById("dimashTyping")?.remove();
    toast(e.message || "CAD не ответил", "error");
  } finally {
    if (sendBtn) sendBtn.disabled = false;
    if (fileBtn) fileBtn.disabled = false;
    if (cadBtn) cadBtn.disabled = false;
    if (input) {
      input.disabled = false;
      input.focus();
    }
  }
}

function connectChatSocket(channelId, openSeq) {
  clearTimeout(chatReconnectTimer);
  if (openSeq != null && openSeq !== window._chatOpenSeq) return;
  if (window._activeChat !== channelId) return;

  // Не рвём статус: чат работает по HTTP, WS — только для live-пушей.
  if (chatSocket) {
    const prev = chatSocket;
    prev.onclose = null;
    prev.onerror = null;
    prev.onmessage = null;
    prev.onopen = null;
    try { prev.close(); } catch (_e) { /* ignore */ }
    chatSocket = null;
  }

  const proto = location.protocol === "https:" ? "wss" : "ws";
  const sock = new WebSocket(`${proto}://${location.host}/ws/chat/${channelId}`);
  chatSocket = sock;
  window._activeChatSocketId = channelId;
  setChatStatus("онлайн", true);
  sock.onopen = () => {
    if (chatSocket !== sock || window._activeChat !== channelId) return;
    chatReconnectAttempt = 0;
    setChatStatus("онлайн", true);
  };
  sock.onmessage = (ev) => {
    if (chatSocket !== sock || window._activeChat !== channelId) return;
    let payload;
    try { payload = JSON.parse(ev.data); } catch { return; }
    if (payload.type === "message") {
      const data = payload.data || {};
      if (data.channel_id && data.channel_id !== channelId) return;
      appendChatMessage(data);
      api(`/api/chats/channels/${channelId}/read`, { method: "POST", body: "{}" }).catch(() => {});
      setChannelUnreadBadge(channelId, 0);
    } else if (payload.type === "message_update") {
      const data = payload.data || {};
      if (data.channel_id && data.channel_id !== channelId) return;
      upsertChatMessage(data);
    }
  };
  sock.onerror = () => {
    // Тихо: отправка всё равно идёт через HTTP fallback.
  };
  sock.onclose = () => {
    if (chatSocket === sock) chatSocket = null;
    if (window._activeChatSocketId === channelId) window._activeChatSocketId = null;
    if (window._activeChat !== channelId || !document.getElementById("chatMessages")) return;
    if (openSeq != null && openSeq !== window._chatOpenSeq) return;
    setChatStatus("онлайн", true);
    const delay = Math.min(60000, 2000 * (2 ** Math.min(chatReconnectAttempt++, 4)));
    chatReconnectTimer = setTimeout(() => connectChatSocket(channelId, openSeq), delay);
  };
}

function onChatFilesSelected(input) {
  const picked = [...(input.files || [])];
  input.value = "";
  if (!picked.length) return;
  const cur = window._chatPendingFiles || [];
  const next = [...cur, ...picked].slice(0, 10);
  if (cur.length + picked.length > 10) toast("Не больше 10 файлов за раз", "error");
  window._chatPendingFiles = next;
  renderChatAttachPreview();
}

function removeChatPendingFile(idx) {
  const files = window._chatPendingFiles || [];
  files.splice(idx, 1);
  window._chatPendingFiles = files;
  renderChatAttachPreview();
}

function renderChatAttachPreview() {
  const el = document.getElementById("chatAttachPreview");
  if (!el) return;
  const files = window._chatPendingFiles || [];
  if (!files.length) {
    el.classList.add("hidden");
    el.innerHTML = "";
    return;
  }
  el.classList.remove("hidden");
  el.innerHTML = files.map((f, i) =>
    `<span class="chat-attach-chip">${esc(f.name)} <button type="button" class="chat-attach-remove" title="Убрать" onclick="removeChatPendingFile(${i})">×</button></span>`
  ).join("");
}

async function sendChat() {
  const input = document.getElementById("chatInput");
  const body = (input?.value || "").trim();
  const files = [...(window._chatPendingFiles || [])];
  const channelId = window._activeChat;
  if (!channelId || (!body && !files.length)) return;
  const sendBtn = document.getElementById("chatSend");
  if (sendBtn) sendBtn.disabled = true;
  try {
    if (files.length) {
      const msg = await api(
        `/api/chats/channels/${channelId}/messages?allow_empty=${body ? "0" : "1"}`,
        { method: "POST", body: JSON.stringify({ body }) }
      );
      if (window._activeChat === channelId) upsertChatMessage(msg);
      const fd = new FormData();
      files.forEach((f) => fd.append("files", f));
      const updated = await uploadWithProgress(
        `/api/chats/channels/${channelId}/messages/${msg.id}/attachments`,
        fd
      );
      if (window._activeChat === channelId) upsertChatMessage(updated);
      window._chatPendingFiles = [];
      renderChatAttachPreview();
      if (input) input.value = "";
      return;
    }
    if (
      chatSocket
      && chatSocket.readyState === WebSocket.OPEN
      && window._activeChatSocketId === channelId
    ) {
      chatSocket.send(JSON.stringify({ body }));
    } else {
      const msg = await api(`/api/chats/channels/${channelId}/messages`, {
        method: "POST",
        body: JSON.stringify({ body }),
      });
      if (window._activeChat === channelId) upsertChatMessage(msg);
    }
    if (input) input.value = "";
  } catch (e) {
    toast(e.message || "Не удалось отправить", "error");
  } finally {
    if (sendBtn) sendBtn.disabled = false;
  }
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
          <span>Фамилия</span>
          <input id="profileLastName" class="input" value="${esc(p.last_name || "")}" required maxlength="64" />
        </label>
        <label class="field">
          <span>Имя</span>
          <input id="profileFirstName" class="input" value="${esc(p.first_name || "")}" required maxlength="64" />
        </label>
        <label class="field">
          <span>Должность</span>
          <input id="profileTitle" class="input" value="${esc(p.job_title || "")}" maxlength="128" placeholder="Например: Инженер ОТК" />
        </label>
        <label class="field">
          <span>Email для уведомлений</span>
          <input id="profileEmail" class="input" type="email" value="${esc(p.email || "")}" maxlength="256" placeholder="name@company.kz" />
          <span class="field-hint">На этот адрес будут приходить копии уведомлений WireFlow</span>
        </label>
        <label class="checkbox-label">
          <input id="profileEmailNotif" type="checkbox"${p.email_notifications !== false ? " checked" : ""} />
          Дублировать уведомления на email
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
    last_name: document.getElementById("profileLastName").value.trim(),
    first_name: document.getElementById("profileFirstName").value.trim(),
    job_title: document.getElementById("profileTitle").value.trim(),
    bio: document.getElementById("profileBio").value.trim(),
    email: document.getElementById("profileEmail").value.trim(),
    email_notifications: document.getElementById("profileEmailNotif").checked,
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
  const [users, depts, positions, mail] = await Promise.all([
    api("/api/users"),
    api("/api/departments"),
    api("/api/staff-positions?active_only=true"),
    api("/api/users/mail/status").catch(() => ({ enabled: false })),
  ]);
  state.users = users;
  state.departments = depts;
  state.staffPositions = positions;
  const mailHint = mail?.enabled
    ? `Почта включена · From: ${esc(mail.from || "—")} · SMTP ${esc(mail.host || "")}:${mail.port || ""}`
    : "Почта выключена — настройте WIRETECH_MAIL_* в .env, затем перезапустите сервис";
  document.getElementById("pageContent").innerHTML = `
    <div class="card" style="margin-bottom:14px">
      <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between">
        <div>
          <h3 class="card-title" style="margin:0">Email-уведомления</h3>
          <p class="muted" style="margin:6px 0 0;font-size:13px">${mailHint}</p>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" onclick="sendMailTest()" ${mail?.enabled ? "" : "disabled"}>Тестовое письмо</button>
      </div>
    </div>
    <div class="card" style="margin-bottom:14px">
      <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between">
        <div>
          <h3 class="card-title" style="margin:0">Блокировки входа</h3>
          <p class="muted" style="margin:6px 0 0;font-size:13px">После нескольких неверных паролей вход временно блокируется (~15 мин). Можно снять вручную.</p>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:8px">
          <button type="button" class="btn btn-secondary btn-sm" onclick="clearLoginLockoutPrompt()">Снять по логину</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="clearLoginLockouts()">Снять все</button>
        </div>
      </div>
    </div>
    <div class="card-grid card-grid-2">
      <div class="card">
        <h3 class="card-title">Сотрудники (${users.length})</h3>
        ${users.map(u => `<div class="list-row"><span><strong>${esc(u.display_name)}</strong><br><span class="list-muted">${esc(u.login)}${u.email ? ` · ${esc(u.email)}` : " · без email"} · ${esc(u.job_title || "без должности")} · ${esc(ROLE_LABELS[u.role] || u.role)} · ${esc(u.department?.name || state.departments.find(d => d.id === u.department_id)?.name || "без отдела")}${u.is_active ? "" : " · отключён"}</span></span><span class="admin-actions"><button class="btn btn-secondary btn-sm" onclick="openEditUser('${u.id}')">Изменить</button>${u.is_active ? `<button class="btn btn-danger btn-sm" onclick="deactivateUser('${u.id}')">Отключить</button>` : `<button class="btn btn-success btn-sm" onclick="reactivateUser('${u.id}')">Включить</button>`}</span></div>`).join("")}
      </div>
      <div class="card">
        <h3 class="card-title">Добавить пользователя</h3>
        <form id="createUserForm" class="form-stack">
          <label class="field"><span>Логин</span><input id="cuLogin" class="input" required /></label>
          <label class="field"><span>Пароль</span><input id="cuPass" type="password" class="input" required /></label>
          <label class="field"><span>Фамилия</span><input id="cuLastName" class="input" required maxlength="64" /></label>
          <label class="field"><span>Имя</span><input id="cuFirstName" class="input" required maxlength="64" /></label>
          <label class="field"><span>Email</span><input id="cuEmail" class="input" type="email" maxlength="256" placeholder="name@company.kz" /></label>
          <label class="field"><span>Роль</span>
            <select id="cuRole" class="select">
              <option value="employee">Сотрудник</option>
              <option value="head">Начальник отдела</option>
              <option value="management">Руководство</option>
              <option value="admin">Администратор</option>
            </select>
          </label>
          <label class="field"><span>Отдел</span>
            <select id="cuDept" class="select" onchange="refreshUserPositionOptions('cu')">
              <option value="">— не указан —</option>
              ${state.departments.map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}
            </select>
          </label>
          <label class="field"><span>Должность</span>
            <select id="cuTitle" class="select">
              <option value="">— сначала выберите отдел —</option>
            </select>
          </label>
          <button type="submit" class="btn btn-primary">Создать</button>
        </form>
      </div>
    </div>`;
  refreshUserPositionOptions("cu");
  document.getElementById("createUserForm").onsubmit = async (e) => {
    e.preventDefault();
    const deptId = document.getElementById("cuDept").value || null;
    const positionId = document.getElementById("cuTitle").value || null;
    try { await api("/api/users", { method: "POST", body: JSON.stringify({
      login: document.getElementById("cuLogin").value,
      password: document.getElementById("cuPass").value,
      last_name: document.getElementById("cuLastName").value.trim(),
      first_name: document.getElementById("cuFirstName").value.trim(),
      email: document.getElementById("cuEmail").value.trim() || null,
      position_id: positionId,
      role: document.getElementById("cuRole").value,
      department_id: deptId,
    })}); toast("Пользователь создан", "success"); renderRoute(); }
    catch (err) { toast(err.message, "error"); }
  };
}

async function sendMailTest() {
  const to = window.prompt("Куда отправить тест? (пусто = ваш email из профиля)", currentUser?.email || "");
  if (to === null) return;
  try {
    const res = await api("/api/users/mail/test", { method: "POST", body: JSON.stringify({ to: to.trim() || null }) });
    toast(`Тест отправлен на ${res.to}`, "success");
  } catch (e) {
    toast(e.message || "Не удалось отправить", "error");
  }
}

async function clearLoginLockoutPrompt() {
  const login = window.prompt("Логин пользователя, у которого снять блокировку входа:", "");
  if (login === null) return;
  if (!login.trim()) return toast("Укажите логин", "error");
  await clearLoginLockouts(login.trim());
}

async function clearLoginLockouts(login) {
  const scope = login ? `логина ${login}` : "всех";
  if (!login && !window.confirm("Снять все блокировки входа?")) return;
  try {
    const res = await api("/api/auth/lockouts/clear", {
      method: "POST",
      body: JSON.stringify(login ? { login } : {}),
    });
    toast(`Снято: ${res.cleared ?? 0} (${scope})`, "success");
  } catch (e) {
    toast(e.message || "Не удалось снять блокировку", "error");
  }
}

function positionOptionsHtml(departmentId, selectedId = "") {
  const rows = (state.staffPositions || []).filter(p =>
    (!departmentId || p.department_id === departmentId) &&
    (p.is_active !== false || p.id === selectedId)
  ).sort((a, b) => a.title.localeCompare(b.title, "ru"));
  if (!departmentId) {
    return `<option value="">— сначала выберите отдел —</option>`;
  }
  if (!rows.length) {
    return `<option value="">— нет должностей в отделе —</option>`;
  }
  return `<option value="">— не указана —</option>` + rows.map(p =>
    `<option value="${p.id}"${p.id === selectedId ? " selected" : ""}>${esc(p.title)}</option>`
  ).join("");
}

function refreshUserPositionOptions(prefix, selectedId = "") {
  const deptEl = document.getElementById(`${prefix}Dept`);
  const titleEl = document.getElementById(`${prefix}Title`);
  if (!deptEl || !titleEl) return;
  titleEl.innerHTML = positionOptionsHtml(deptEl.value || "", selectedId);
}

async function ensureStaffPositionsLoaded(force = false) {
  if (!force && state.staffPositions.length) return state.staffPositions;
  state.staffPositions = await api("/api/staff-positions?active_only=false");
  return state.staffPositions;
}

async function renderAdminTypes() {
  document.getElementById("pageTitle").textContent = "Типы заявок";
  if (!state.departments.length) state.departments = await api("/api/departments");
  const types = await api("/api/request-types/all");
  window._adminRequestTypes = types;
  document.getElementById("pageContent").innerHTML = `
    <div class="card-grid card-grid-2 admin-types-grid">
      <div class="card">
        <div class="admin-types-head">
          <h3 class="card-title">Типы заявок (${types.length})</h3>
          <span class="list-muted">Активные · PR — отдельный модуль</span>
        </div>
        <div class="admin-type-list">
          ${types.length ? types.map(adminTypeRowHtml).join("") : '<p class="muted">Типов пока нет</p>'}
        </div>
        <p class="admin-types-hint muted">Сейчас для обычных заявок используется «Другое». PR создаётся отдельно. Новые типы можно добавить здесь или через код.</p>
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

function isPlannerSharedView() {
  return plannerViewKey().startsWith("shared:");
}

function plannerSharedOwnerId() {
  const view = plannerViewKey();
  if (!view.startsWith("shared:")) return "";
  return view.slice("shared:".length);
}

function plannerTabKey() {
  return sessionStorage.getItem("plannerTab") || "list";
}

function setPlannerTab(tab) {
  sessionStorage.setItem("plannerTab", tab);
  renderRoute();
}

function plannerQueryParams() {
  const params = new URLSearchParams();
  const view = plannerViewKey();
  if (isPlannerSharedView()) {
    params.set("scope", "shared");
    params.set("owner_id", plannerSharedOwnerId());
    params.set("view", "all");
  } else {
    params.set("scope", "mine");
    params.set("view", view === "category" ? "category" : view);
    if (view === "category") {
      const categoryId = sessionStorage.getItem("plannerCategoryId");
      if (categoryId) params.set("category_id", categoryId);
    }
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
  const readOnly = item.is_owner === false;
  const isNote = item.kind === "note";
  const dueCls = item.due_at && !item.is_done ? dueClass(item.due_at, plannerGroupKey(item) === "overdue") : "";
  const subtasks = item.subtasks_total
    ? `<span class="planner-tag">Подзадачи ${item.subtasks_done}/${item.subtasks_total}</span>`
    : "";
  return `<article class="planner-item planner-color-${item.color}${item.is_done ? " is-done" : ""}${item.is_pinned ? " is-pinned" : ""}${readOnly ? " is-readonly" : ""}" data-id="${item.id}">
    <div class="planner-item-main">
      ${isNote
        ? `<span class="planner-note-icon" title="Заметка">N</span>`
        : readOnly
          ? `<span class="planner-check${item.is_done ? " checked" : ""}" aria-hidden="true"></span>`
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
          ${readOnly && item.owner_name ? `<span class="planner-tag">От ${esc(item.owner_name)}</span>` : ""}
          ${!readOnly && item.visibility === "shared" ? `<span class="planner-tag">Видят коллеги</span>` : ""}
          ${subtasks}
          ${isNote ? '<span class="planner-tag">Заметка</span>' : '<span class="planner-tag">Задача</span>'}
        </div>
      </div>
      ${readOnly ? "" : `<div class="planner-item-actions">
        <button type="button" class="planner-icon-btn" title="Сегодня" onclick="event.stopPropagation();quickPlannerDue('${item.id}','today')">Сег</button>
        <button type="button" class="planner-icon-btn" title="Завтра" onclick="event.stopPropagation();quickPlannerDue('${item.id}','tomorrow')">Зав</button>
        <button type="button" class="planner-icon-btn${item.is_pinned ? " active" : ""}" title="${item.is_pinned ? "Открепить" : "Закрепить"}" onclick="event.stopPropagation();pinPlannerItem('${item.id}', ${!item.is_pinned})">Pin</button>
        <button type="button" class="planner-icon-btn planner-delete" title="Удалить" onclick="event.stopPropagation();deletePlannerItem('${item.id}')">×</button>
      </div>`}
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
  sessionStorage.setItem("plannerTab", "list");
  renderRoute();
}

function togglePlannerShareWrap() {
  const wrap = document.getElementById("plannerShareWrap");
  const vis = document.querySelector('input[name="plannerVisibility"]:checked')?.value || "private";
  if (wrap) wrap.style.display = vis === "shared" ? "" : "none";
}

async function renderPlanner() {
  document.getElementById("pageTitle").textContent = "Мои задачи";
  const tab = plannerTabKey();
  const wide = tab !== "list";
  const sharedView = isPlannerSharedView();
  document.getElementById("pageContent").innerHTML = `
    <div class="planner-page planner-page-v2${wide ? " planner-page-wide" : ""}">
      ${sharedView ? `<div class="planner-hero card"><div class="planner-hero-text"><h2 class="planner-hero-title">Задачи коллеги</h2><p class="planner-hero-sub">Задачи, которыми с вами поделились для контроля и прозрачности</p></div></div>` : `
      <div class="planner-hero card">
        <div class="planner-hero-text">
          <h2 class="planner-hero-title">Личный планировщик</h2>
          <p class="planner-hero-sub">Личные задачи и заметки. Отдельные задачи можно показать руководителю или коллегам.</p>
        </div>
        <form id="plannerQuickForm" class="planner-quick-form" onsubmit="submitPlannerQuick(event)">
          <div class="planner-quick-row">
            <input id="plannerQuickTitle" class="input planner-quick-input" placeholder="Быстро добавить задачу…" required />
            <select id="plannerQuickPriority" class="select planner-quick-priority">
              ${Object.entries(PLANNER_PRIORITIES).map(([k, v]) => `<option value="${k}"${k === "normal" ? " selected" : ""}>${v}</option>`).join("")}
            </select>
            <input id="plannerQuickDue" type="datetime-local" class="input planner-quick-date" step="900" title="Срок" />
            <select id="plannerQuickKind" class="select planner-quick-kind">
              <option value="task">Задача</option>
              <option value="note">Заметка</option>
            </select>
            <button type="submit" class="btn btn-primary">Добавить</button>
          </div>
        </form>
      </div>`}
      ${sharedView ? "" : `<div class="tabs planner-main-tabs">
        <button type="button" class="tab${tab === "list" ? " active" : ""}" onclick="setPlannerTab('list')">Список</button>
        <button type="button" class="tab${tab === "board" ? " active" : ""}" onclick="setPlannerTab('board')">Доска</button>
        <button type="button" class="tab${tab === "calendar" ? " active" : ""}" onclick="setPlannerTab('calendar')">Календарь</button>
        <button type="button" class="tab${tab === "stickies" ? " active" : ""}" onclick="setPlannerTab('stickies')">Стикеры</button>
      </div>`}
      <div id="plannerTabBody"><p class="muted">Загрузка…</p></div>
    </div>`;

  if (sharedView || tab === "list") return renderPlannerList();
  if (tab === "board") return renderPlannerBoard();
  if (tab === "calendar") return renderPlannerCalendar();
  if (tab === "stickies") return renderPlannerStickies();
  return renderPlannerList();
}

async function renderPlannerList() {
  const view = plannerViewKey();
  const body = document.getElementById("plannerTabBody");
  if (!body) return;
  body.innerHTML = `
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
    </div>`;

  const sharedView = isPlannerSharedView();
  const [items, summary, categories, sharedOwners] = await Promise.all([
    api(`/api/planner?${plannerQueryParams()}`),
    api("/api/planner/summary"),
    api("/api/planner/categories"),
    api("/api/planner/shared-owners").catch(() => []),
  ]);
  window._plannerItems = items;
  window._plannerCategories = categories;
  window._plannerSharedOwners = sharedOwners;
  window._pageAiData = { kind: "planner", view: plannerViewKey(), summary, items: (items || []).slice(0, 150) };

  const sharedNav = sharedOwners.length
    ? `<div class="planner-nav-section">Задачи коллег</div>${sharedOwners.map(o => {
        const key = `shared:${o.owner_id}`;
        return `<button type="button" class="planner-nav-item${view === key ? " active" : ""}" onclick="setPlannerView('${key}')">${esc(o.owner_name)} <span class="planner-nav-count">${o.count}</span></button>`;
      }).join("")}`
    : "";
  const myTasksNav = `
    ${plannerNavItem("inbox", "Входящие", summary.inbox)}
    ${plannerNavItem("today", "Сегодня", summary.today)}
    ${plannerNavItem("upcoming", "Предстоящие")}
    ${plannerNavItem("nodate", "Без срока")}
    ${plannerNavItem("notes", "Заметки", summary.notes)}
    ${plannerNavItem("done", "Выполненные", summary.done)}
    ${plannerNavItem("all", "Все")}
    ${categories.length ? `<div class="planner-nav-section">Категории</div>${categories.map(c => `<button type="button" class="planner-nav-item${view === "category" && sessionStorage.getItem("plannerCategoryId") === c.id ? " active" : ""}" onclick="setPlannerView('category','${c.id}')"><span class="planner-category-dot planner-color-${c.color}"></span>${esc(c.name)}</button>`).join("")}` : ""}`;

  document.getElementById("plannerNav").innerHTML = `${sharedNav}<div class="planner-nav-section">Мои задачи</div>${myTasksNav}`;

  let viewLabel = PLANNER_VIEWS[view] || "Задачи";
  if (view.startsWith("shared:")) {
    const owner = sharedOwners.find(o => o.owner_id === plannerSharedOwnerId());
    viewLabel = owner ? `Задачи: ${owner.owner_name}` : "Задачи коллеги";
  } else if (view === "category") {
    viewLabel = categories.find(c => c.id === sessionStorage.getItem("plannerCategoryId"))?.name || "Категория";
  }
  document.getElementById("plannerStats").textContent = sharedView
    ? `${viewLabel} · ${items.length} записей · только просмотр`
    : `${viewLabel} · ${items.length} записей · ${summary.inbox} активных · ${summary.overdue} просрочено`;

  if (!items.length) {
    const emptyMsg = sharedView
      ? "У этого сотрудника нет задач, доступных вам"
      : view === "done"
        ? "Пока нет выполненных задач"
        : "Пока пусто — добавьте первую запись выше";
    document.getElementById("plannerList").innerHTML =
      `<div class="empty-state planner-empty"><p>${emptyMsg}</p></div>`;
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

const PLANNER_BOARD_COLS = [
  { key: "overdue", label: "Просрочено" },
  { key: "today", label: "Сегодня" },
  { key: "tomorrow", label: "Завтра" },
  { key: "later", label: "Позже" },
  { key: "nodate", label: "Без срока" },
  { key: "done", label: "Выполнено" },
];

function plannerBoardColumnKey(item) {
  if (item.is_done) return "done";
  const key = plannerGroupKey({ ...item, is_pinned: false });
  if (key === "pinned" || key === "notes") return "nodate";
  return key;
}

function plannerBoardCardHtml(item) {
  const dueCls = item.due_at && !item.is_done ? dueClass(item.due_at, plannerBoardColumnKey(item) === "overdue") : "";
  return `<article class="planner-board-card planner-color-${item.color}${item.is_done ? " is-done" : ""}"
      draggable="true"
      data-planner-id="${item.id}"
      ondragstart="plannerBoardDragStart(event,'${item.id}')"
      onclick="openPlannerEdit('${item.id}')">
    <div class="planner-board-card-top">
      <button type="button" class="planner-check${item.is_done ? " checked" : ""}" onclick="event.stopPropagation();togglePlannerItem('${item.id}')" aria-label="Выполнено"></button>
      ${plannerPriorityBadge(item.priority)}
    </div>
    <div class="planner-board-card-title">${esc(item.title)}</div>
    <div class="planner-board-card-meta">
      ${item.due_at ? `<span class="planner-due ${dueCls}">${plannerDueLabel(item.due_at)}</span>` : `<span class="muted">Без срока</span>`}
      ${item.category_name ? `<span class="planner-tag">${esc(item.category_name)}</span>` : ""}
    </div>
  </article>`;
}

async function renderPlannerBoard() {
  const body = document.getElementById("plannerTabBody");
  if (!body) return;
  body.innerHTML = `<div class="planner-board-wrap"><p class="muted">Загрузка доски…</p></div>`;
  const params = new URLSearchParams({ view: "all", kind: "task" });
  const items = await api(`/api/planner?${params}`);
  window._plannerItems = items;
  window._pageAiData = { kind: "planner", view: "board", items: (items || []).slice(0, 150) };
  const buckets = Object.fromEntries(PLANNER_BOARD_COLS.map(c => [c.key, []]));
  items.forEach(item => {
    const key = plannerBoardColumnKey(item);
    (buckets[key] || buckets.nodate).push(item);
  });
  body.innerHTML = `
    <p class="muted planner-board-hint">Только ваши задачи. Перетащите карточку в другую колонку, чтобы сменить срок или отметить выполненной.</p>
    <div class="grid-kanban planner-board">
      ${PLANNER_BOARD_COLS.map(col => `
        <div class="kanban-col planner-board-col" data-board-col="${col.key}"
          ondragover="plannerBoardDragOver(event)"
          ondragleave="this.classList.remove('drag-over')"
          ondrop="plannerBoardDrop(event,'${col.key}')">
          <div class="kanban-col-title">${col.label} · ${buckets[col.key].length}</div>
          <div class="kanban-items">
            ${buckets[col.key].length
              ? buckets[col.key].map(plannerBoardCardHtml).join("")
              : '<p class="muted" style="font-size:12px;padding:8px 4px">—</p>'}
          </div>
        </div>`).join("")}
    </div>`;
  const openId = sessionStorage.getItem("plannerOpenTask");
  if (openId) {
    sessionStorage.removeItem("plannerOpenTask");
    openPlannerEdit(openId);
  }
}

function plannerBoardDragStart(e, id) {
  e.dataTransfer.setData("text/plain", id);
  e.dataTransfer.effectAllowed = "move";
}

function plannerBoardDragOver(e) {
  e.preventDefault();
  e.currentTarget.classList.add("drag-over");
}

async function plannerBoardDrop(e, col) {
  e.preventDefault();
  e.currentTarget.classList.remove("drag-over");
  const id = e.dataTransfer.getData("text/plain");
  if (!id) return;
  const item = (window._plannerItems || []).find(t => t.id === id);
  if (!item) return;
  try {
    if (col === "done") {
      if (!item.is_done) await api(`/api/planner/${id}/toggle`, { method: "POST", body: "{}" });
    } else {
      if (item.is_done) await api(`/api/planner/${id}/toggle`, { method: "POST", body: "{}" });
      if (col === "nodate") await quickPlannerDue(id, "none");
      else if (col === "today") await quickPlannerDue(id, "today");
      else if (col === "tomorrow") await quickPlannerDue(id, "tomorrow");
      else if (col === "later" || col === "overdue") await quickPlannerDue(id, "nextweek");
      else return renderRoute();
      return;
    }
    renderRoute();
  } catch (err) {
    toast(err.message || "Не удалось переместить", "error");
  }
}

const plannerCalState = { year: null, month: null, selected: null, items: [] };

async function renderPlannerCalendar() {
  const body = document.getElementById("plannerTabBody");
  if (!body) return;
  body.innerHTML = `<p class="muted">Загрузка календаря…</p>`;
  if (plannerCalState.year === null) {
    const now = new Date();
    plannerCalState.year = now.getFullYear();
    plannerCalState.month = now.getMonth();
    plannerCalState.selected = dayKey(now);
  }
  await loadPlannerCalendarMonth();
  drawPlannerCalendar();
  const openId = sessionStorage.getItem("plannerOpenTask");
  if (openId) {
    sessionStorage.removeItem("plannerOpenTask");
    openPlannerEdit(openId);
  }
}

async function loadPlannerCalendarMonth() {
  const { year, month } = plannerCalState;
  const from = new Date(year, month, 1);
  const to = new Date(year, month + 1, 1);
  const params = new URLSearchParams({
    due_from: from.toISOString(),
    due_to: to.toISOString(),
    view: "all",
    kind: "task",
  });
  const tasks = await api(`/api/planner?${params}`);
  plannerCalState.items = tasks.filter(t => t.due_at);
}

function plannerCalendarShift(delta) {
  let m = plannerCalState.month + delta;
  let y = plannerCalState.year;
  if (m < 0) { m = 11; y -= 1; }
  if (m > 11) { m = 0; y += 1; }
  plannerCalState.month = m;
  plannerCalState.year = y;
  loadPlannerCalendarMonth().then(drawPlannerCalendar).catch(e => toast(e.message, "error"));
}

function plannerCalendarToday() {
  const now = new Date();
  plannerCalState.year = now.getFullYear();
  plannerCalState.month = now.getMonth();
  plannerCalState.selected = dayKey(now);
  loadPlannerCalendarMonth().then(drawPlannerCalendar).catch(e => toast(e.message, "error"));
}

function selectPlannerCalendarDay(key) {
  plannerCalState.selected = key;
  drawPlannerCalendar();
}

function drawPlannerCalendar() {
  const body = document.getElementById("plannerTabBody");
  if (!body || plannerTabKey() !== "calendar") return;
  const { year, month } = plannerCalState;
  const buckets = {};
  for (const t of plannerCalState.items) {
    (buckets[dayKey(t.due_at)] ||= []).push(t);
  }
  for (const key of Object.keys(buckets)) {
    buckets[key].sort((a, b) => new Date(a.due_at) - new Date(b.due_at));
  }

  const first = new Date(year, month, 1);
  const startOffset = (first.getDay() + 6) % 7;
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
    const isSelected = key === plannerCalState.selected;
    const hasOverdue = items.some(t => !t.is_done && new Date(t.due_at) < new Date());
    const chips = items.slice(0, 3).map(t => {
      const cls = t.is_done
        ? "cal-chip-normal"
        : t.overdue || new Date(t.due_at) < new Date()
          ? "cal-chip-overdue"
          : "cal-chip-planner";
      return `<span class="cal-chip ${cls}" title="${esc(t.title)}">${esc(t.title)}</span>`;
    }).join("");
    const more = items.length > 3 ? `<span class="cal-more">+${items.length - 3} ещё</span>` : "";
    const cellCls = [
      "cal-cell",
      isToday ? "cal-cell-today" : "",
      isSelected ? "cal-cell-selected" : "",
      items.length ? "cal-cell-has" : "",
    ].filter(Boolean).join(" ");
    const count = items.length
      ? `<span class="cal-count ${hasOverdue ? "cal-count-overdue" : ""}">${items.length}</span>`
      : "";
    return `<div class="${cellCls}" role="button" tabindex="0" onclick="selectPlannerCalendarDay('${key}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();selectPlannerCalendarDay('${key}')}">
      <div class="cal-cell-head"><span class="cal-daynum">${day}</span>${count}</div>
      <div class="cal-chips">${chips}${more}</div>
    </div>`;
  }).join("");

  const selectedItems = buckets[plannerCalState.selected] || [];
  const selDate = plannerCalState.selected ? new Date(plannerCalState.selected + "T00:00:00") : null;
  const selLabel = selDate ? `${selDate.getDate()} ${MONTHS_RU[selDate.getMonth()]} ${selDate.getFullYear()} г.` : "";
  const panel = !plannerCalState.selected
    ? `<div class="empty-state"><p>Выберите день в календаре</p></div>`
    : selectedItems.length
      ? `<div class="cal-day-cards">${selectedItems.map(item => `
          <article class="req-card planner-cal-card" role="link" tabindex="0" onclick="openPlannerEdit('${item.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();openPlannerEdit('${item.id}')}">
            <div class="req-card-top">
              <span class="badge">${item.is_done ? "Выполнено" : "Личная задача"}</span>
              ${plannerPriorityBadge(item.priority)}
            </div>
            <h3 class="req-card-title">${esc(item.title)}</h3>
            <p class="list-muted">${plannerDueLabel(item.due_at)}</p>
          </article>`).join("")}</div>`
      : `<div class="empty-state"><p>На ${selLabel} личных задач со сроком нет</p></div>`;

  body.innerHTML = `
    <div class="calendar-layout planner-calendar">
      <div class="card calendar-card">
        <div class="cal-toolbar">
          <div class="cal-nav">
            <button type="button" class="btn btn-secondary btn-sm" onclick="plannerCalendarShift(-1)" aria-label="Предыдущий месяц">‹</button>
            <button type="button" class="btn btn-secondary btn-sm" onclick="plannerCalendarToday()">Сегодня</button>
            <button type="button" class="btn btn-secondary btn-sm" onclick="plannerCalendarShift(1)" aria-label="Следующий месяц">›</button>
          </div>
          <h3 class="cal-title">${MONTHS_NOM_RU[month]} ${year}</h3>
        </div>
        <div class="cal-weekdays">${WEEKDAYS_RU.map(d => `<div class="cal-weekday">${d}</div>`).join("")}</div>
        <div class="cal-grid">${cellHtml}</div>
      </div>
      <div class="card calendar-day-panel">
        <h3 class="card-title">${selLabel ? `Мои задачи: ${selLabel}` : "Задачи дня"}</h3>
        ${panel}
      </div>
    </div>`;
}

function applyPlannerFilters() {
  sessionStorage.setItem("plannerSearch", document.getElementById("plannerSearch")?.value.trim() || "");
  sessionStorage.setItem("plannerPriority", document.getElementById("plannerPriorityFilter")?.value || "");
  renderRoute();
}

const PLANNER_STICKY_POS_KEY = "plannerStickyPositions";

function loadStickyPositions() {
  try {
    return JSON.parse(localStorage.getItem(PLANNER_STICKY_POS_KEY) || "{}") || {};
  } catch {
    return {};
  }
}

function saveStickyPosition(id, x, y) {
  const map = loadStickyPositions();
  map[id] = { x: Math.max(0, Math.round(x)), y: Math.max(0, Math.round(y)) };
  localStorage.setItem(PLANNER_STICKY_POS_KEY, JSON.stringify(map));
}

function stickyDefaultPos(index) {
  const col = index % 4;
  const row = Math.floor(index / 4);
  return { x: 24 + col * 220, y: 24 + row * 200 };
}

function stickyNoteHtml(item, index) {
  const positions = loadStickyPositions();
  const pos = positions[item.id] || stickyDefaultPos(index);
  const color = PLANNER_COLORS[item.color] ? item.color : "amber";
  const preview = (item.content || "").trim();
  return `<article class="sticky-note sticky-note-${color}" data-sticky-id="${item.id}" style="left:${pos.x}px;top:${pos.y}px"
      onpointerdown="stickyNotePointerDown(event,'${item.id}')">
    <div class="sticky-note-toolbar">
      <div class="sticky-note-colors">
        ${Object.keys(PLANNER_COLORS).map(c => `
          <button type="button" class="sticky-color-dot sticky-color-dot-${c}${c === color ? " active" : ""}"
            title="${PLANNER_COLORS[c]}"
            onclick="event.stopPropagation();setStickyNoteColor('${item.id}','${c}')"></button>`).join("")}
      </div>
      <div class="sticky-note-actions">
        <button type="button" class="sticky-note-btn" title="Открыть" onclick="event.stopPropagation();openPlannerEdit('${item.id}')">✎</button>
        <button type="button" class="sticky-note-btn sticky-note-del" title="Удалить" onclick="event.stopPropagation();deletePlannerItem('${item.id}')">×</button>
      </div>
    </div>
    <input class="sticky-note-title" value="${esc(item.title || "")}" maxlength="120"
      onclick="event.stopPropagation()"
      onpointerdown="event.stopPropagation()"
      onchange="saveStickyNoteField('${item.id}','title',this.value)"
      onkeydown="if(event.key==='Enter'){event.preventDefault();this.blur()}" />
    <textarea class="sticky-note-body" rows="5" placeholder="Текст заметки…"
      onclick="event.stopPropagation()"
      onpointerdown="event.stopPropagation()"
      onchange="saveStickyNoteField('${item.id}','content',this.value)">${esc(preview)}</textarea>
  </article>`;
}

async function renderPlannerStickies() {
  const body = document.getElementById("plannerTabBody");
  if (!body) return;
  body.innerHTML = `<div class="sticky-board-wrap"><p class="muted">Загрузка стикеров…</p></div>`;
  const notes = await api("/api/planner?view=notes&kind=note");
  window._plannerItems = notes;
  body.innerHTML = `
    <div class="sticky-board-toolbar">
      <p class="muted">Свободные стикеры ваших заметок. Перетаскивайте по полю, меняйте цвет точками.</p>
      <button type="button" class="btn btn-primary btn-sm" onclick="createStickyNote()">+ Стикер</button>
    </div>
    <div id="stickyBoard" class="sticky-board">
      ${notes.length
        ? notes.map((n, i) => stickyNoteHtml(n, i)).join("")
        : `<div class="sticky-board-empty muted">Пока нет заметок — нажмите «+ Стикер»</div>`}
    </div>`;
  const openId = sessionStorage.getItem("plannerOpenTask");
  if (openId) {
    sessionStorage.removeItem("plannerOpenTask");
    openPlannerEdit(openId);
  }
}

async function createStickyNote() {
  try {
    const created = await api("/api/planner", {
      method: "POST",
      body: JSON.stringify({
        kind: "note",
        title: "Новая заметка",
        content: "",
        color: "amber",
      }),
    });
    const board = document.getElementById("stickyBoard");
    const count = board?.querySelectorAll(".sticky-note").length || 0;
    const pos = stickyDefaultPos(count);
    saveStickyPosition(created.id, pos.x + (count % 3) * 16, pos.y + (count % 3) * 16);
    if (plannerTabKey() === "stickies") renderPlannerStickies();
    else setPlannerTab("stickies");
  } catch (e) {
    toast(e.message || "Не удалось создать стикер", "error");
  }
}

async function setStickyNoteColor(id, color) {
  try {
    await api(`/api/planner/${id}`, { method: "PATCH", body: JSON.stringify({ color }) });
    const el = document.querySelector(`.sticky-note[data-sticky-id="${id}"]`);
    if (el) {
      el.className = `sticky-note sticky-note-${color}`;
      el.querySelectorAll(".sticky-color-dot").forEach(dot => {
        dot.classList.toggle("active", [...dot.classList].some(c => c === `sticky-color-dot-${color}`));
      });
    }
    const item = (window._plannerItems || []).find(n => n.id === id);
    if (item) item.color = color;
  } catch (e) {
    toast(e.message || "Не удалось сменить цвет", "error");
  }
}

async function saveStickyNoteField(id, field, value) {
  const payload = {};
  payload[field] = (value || "").trim();
  if (field === "title" && !payload.title) {
    payload.title = "Без названия";
    const input = document.querySelector(`.sticky-note[data-sticky-id="${id}"] .sticky-note-title`);
    if (input) input.value = payload.title;
  }
  try {
    await api(`/api/planner/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
    const item = (window._plannerItems || []).find(n => n.id === id);
    if (item) item[field] = payload[field];
  } catch (e) {
    toast(e.message || "Не удалось сохранить", "error");
  }
}

let _stickyDrag = null;

function stickyNotePointerDown(e, id) {
  if (e.button !== 0) return;
  if (e.target.closest("input, textarea, button, a")) return;
  const note = document.querySelector(`.sticky-note[data-sticky-id="${id}"]`);
  const board = document.getElementById("stickyBoard");
  if (!note || !board) return;
  e.preventDefault();
  note.setPointerCapture?.(e.pointerId);
  const rect = note.getBoundingClientRect();
  const boardRect = board.getBoundingClientRect();
  _stickyDrag = {
    id,
    note,
    board,
    offsetX: e.clientX - rect.left,
    offsetY: e.clientY - rect.top,
    boardLeft: boardRect.left,
    boardTop: boardRect.top + board.scrollTop,
    pointerId: e.pointerId,
  };
  note.classList.add("is-dragging");
  note.style.zIndex = String(Date.now() % 100000);
  window.addEventListener("pointermove", stickyNotePointerMove);
  window.addEventListener("pointerup", stickyNotePointerUp);
  window.addEventListener("pointercancel", stickyNotePointerUp);
}

function stickyNotePointerMove(e) {
  if (!_stickyDrag) return;
  const { note, board, offsetX, offsetY } = _stickyDrag;
  const boardRect = board.getBoundingClientRect();
  let x = e.clientX - boardRect.left - offsetX + board.scrollLeft;
  let y = e.clientY - boardRect.top - offsetY + board.scrollTop;
  const maxX = Math.max(0, board.scrollWidth - note.offsetWidth - 8);
  const maxY = Math.max(0, board.scrollHeight - note.offsetHeight - 8);
  x = Math.min(Math.max(0, x), maxX);
  y = Math.min(Math.max(0, y), maxY);
  note.style.left = `${x}px`;
  note.style.top = `${y}px`;
  _stickyDrag.x = x;
  _stickyDrag.y = y;
}

function stickyNotePointerUp() {
  if (!_stickyDrag) return;
  const { id, note, x, y } = _stickyDrag;
  note.classList.remove("is-dragging");
  if (typeof x === "number" && typeof y === "number") saveStickyPosition(id, x, y);
  _stickyDrag = null;
  window.removeEventListener("pointermove", stickyNotePointerMove);
  window.removeEventListener("pointerup", stickyNotePointerUp);
  window.removeEventListener("pointercancel", stickyNotePointerUp);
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
  const readOnly = item.is_owner === false;
  const categories = window._plannerCategories || await api("/api/planner/categories");
  const subtasks = item.subtasks || (item.kind === "task" && !item.parent_id ? await api(`/api/planner/${id}/subtasks`).catch(() => []) : []);
  let shareHtml = "";
  if (!readOnly && item.kind === "task" && !item.parent_id) {
    const selected = new Set((item.shared_with || []).map(s => s.user_id));
    const users = await api("/api/users/directory");
    const me = state.user?.id;
    shareHtml = `
      <fieldset class="field">
        <span>Видимость</span>
        <div class="radio-row">
          <label class="radio-label"><input type="radio" name="plannerVisibility" value="private" ${item.visibility !== "shared" ? "checked" : ""} onchange="togglePlannerShareWrap()" /> Только я</label>
          <label class="radio-label"><input type="radio" name="plannerVisibility" value="shared" ${item.visibility === "shared" ? "checked" : ""} onchange="togglePlannerShareWrap()" /> Видят коллеги</label>
        </div>
        <p class="field-hint">Выберите, кому показать эту задачу — у них появится блок «Задачи коллег» с вашими работами.</p>
      </fieldset>
      <div id="plannerShareWrap" class="planner-share-wrap" style="display:${item.visibility === "shared" ? "" : "none"}">
        <span class="field-label">Кто видит задачу</span>
        <div class="planner-share-list">
          ${users.filter(u => u.id !== me).map(u => `
            <label class="checkbox-label planner-share-user">
              <input type="checkbox" name="plannerShareUser" value="${u.id}" ${selected.has(u.id) ? "checked" : ""} />
              ${esc(assigneeOptionLabel(u))}
            </label>`).join("")}
        </div>
      </div>`;
  }
  const ro = readOnly ? " disabled" : "";
  const modalTitle = readOnly
    ? (item.kind === "note" ? "Заметка коллеги" : "Задача коллеги")
    : (item.kind === "note" ? "Редактировать заметку" : "Редактировать задачу");
  openModal(
    modalTitle,
    `<div class="form-stack planner-edit-form">
      ${readOnly && item.owner_name ? `<p class="field-hint">Задача сотрудника: <strong>${esc(item.owner_name)}</strong> · только просмотр</p>` : ""}
      <label class="field"><span>Заголовок</span><input id="plannerEditTitle" class="input" value="${esc(item.title)}" required${ro} /></label>
      <label class="field"><span>Текст</span><textarea id="plannerEditContent" class="textarea" rows="5"${ro}>${esc(item.content || "")}</textarea></label>
      ${item.kind === "task" ? `
      ${shareHtml}
      <div class="planner-edit-grid">
        <label class="field"><span>Приоритет</span>
          <select id="plannerEditPriority" class="select"${ro}>${Object.entries(PLANNER_PRIORITIES).map(([k, v]) => `<option value="${k}"${item.priority === k ? " selected" : ""}>${v}</option>`).join("")}</select>
        </label>
        <label class="field"><span>Категория</span>
          <select id="plannerEditCategory" class="select"${ro}>
            <option value="">Без категории</option>
            ${categories.map(c => `<option value="${c.id}"${item.category_id === c.id ? " selected" : ""}>${esc(c.name)}</option>`).join("")}
          </select>
        </label>
        <label class="field"><span>Повтор</span>
          <select id="plannerEditRecurrence" class="select"${ro}>${Object.entries(PLANNER_RECURRENCES).map(([k, v]) => `<option value="${k}"${item.recurrence === k ? " selected" : ""}>${v}</option>`).join("")}</select>
        </label>
        <label class="field"><span>Цвет</span>
          <select id="plannerEditColor" class="select"${ro}>${Object.entries(PLANNER_COLORS).map(([k, v]) => `<option value="${k}"${item.color === k ? " selected" : ""}>${v}</option>`).join("")}</select>
        </label>
      </div>
      <label class="field"><span>Срок</span><input id="plannerEditDue" type="datetime-local" class="input" step="900" value="${toDateTimeLocal(item.due_at)}"${ro} /></label>
      <label class="field"><span>Напоминание</span><input id="plannerEditReminder" type="datetime-local" class="input" step="900" value="${toDateTimeLocal(item.reminder_at)}"${ro} /></label>
      ${readOnly ? "" : `<div class="planner-quick-due-row">
        <button type="button" class="btn btn-secondary btn-sm" onclick="document.getElementById('plannerEditDue').value='${toDateTimeLocal(new Date(new Date().setHours(18,0,0,0)).toISOString())}'">Сегодня</button>
        <button type="button" class="btn btn-secondary btn-sm" onclick="document.getElementById('plannerEditDue').value='${toDateTimeLocal(new Date(Date.now()+86400000).toISOString())}'">Завтра</button>
        <button type="button" class="btn btn-secondary btn-sm" onclick="document.getElementById('plannerEditDue').value=''">Без срока</button>
      </div>`}
      <div class="planner-subtasks">
        <div class="section-head"><strong>Подзадачи</strong>${readOnly ? "" : `<button type="button" class="btn btn-secondary btn-sm" onclick="addPlannerSubtask('${id}')">+ Подзадача</button>`}</div>
        <div id="plannerSubtasksList">${subtasks.length ? subtasks.map(st => `
          <div class="planner-subtask-row">
            ${readOnly
              ? `<span class="planner-check${st.is_done ? " checked" : ""}" aria-hidden="true"></span>`
              : `<button type="button" class="planner-check${st.is_done ? " checked" : ""}" onclick="togglePlannerItem('${st.id}')"></button>`}
            <span class="${st.is_done ? "is-done" : ""}">${esc(st.title)}</span>
            ${readOnly ? "" : `<button type="button" class="planner-icon-btn planner-delete" onclick="deletePlannerItem('${st.id}')">×</button>`}
          </div>`).join("") : '<p class="muted">Подзадач пока нет</p>'}
        </div>
      </div>` : `
      <label class="field"><span>Тип</span>
        <select id="plannerEditKind" class="select"${ro}>
          <option value="task"${item.kind === "task" ? " selected" : ""}>Задача</option>
          <option value="note"${item.kind === "note" ? " selected" : ""}>Заметка</option>
        </select>
      </label>
      <label class="field"><span>Цвет</span>
        <select id="plannerEditColor" class="select"${ro}>${Object.entries(PLANNER_COLORS).map(([k, v]) => `<option value="${k}"${item.color === k ? " selected" : ""}>${v}</option>`).join("")}</select>
      </label>`}
    </div>`,
    readOnly
      ? `<button type="button" class="btn btn-secondary" onclick="closeModal()">Закрыть</button>`
      : `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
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
    const visEl = document.querySelector('input[name="plannerVisibility"]:checked');
    if (visEl) {
      body.visibility = visEl.value;
      body.shared_user_ids = visEl.value === "shared"
        ? [...document.querySelectorAll('input[name="plannerShareUser"]:checked')].map(el => el.value)
        : [];
      if (body.visibility === "shared" && !body.shared_user_ids.length) {
        return toast("Выберите хотя бы одного коллегу для общей задачи", "error");
      }
    }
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
  const [rules, types] = await Promise.all([api("/api/admin/sla"), api("/api/request-types")]);
  window._slaRules = rules; window._slaTypes = types;
  document.getElementById("pageContent").innerHTML = `
    <div class="card-grid card-grid-2"><div class="card"><h3 class="card-title">Правила</h3>
      ${rules.map(r => `<div class="list-row"><span><strong>${r.limit_hours} ч</strong><br><span class="list-muted">${esc(types.find(t=>t.id===r.request_type_id)?.name || (r.request_type_id ? "Архивный тип" : "Глобальное"))} · ${esc(STATUS_LABELS[r.status] || r.status || "все статусы")} · ${r.warning_pct}% / ${r.escalation_pct}% → ${esc(ROLE_LABELS[r.escalate_to_role] || r.escalate_to_role)}</span></span><span class="admin-actions"><button class="btn btn-secondary btn-sm" onclick="openSlaModal('${r.id}')">Изменить</button><button class="btn btn-danger btn-sm" onclick="deleteSla('${r.id}')">Удалить</button></span></div>`).join("") || '<p class="muted">Правила не настроены</p>'}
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
      if (n.entity_type === "chat" && n.entity_id) sessionStorage.setItem("pendingChatChannel", n.entity_id);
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
  "approval_pending": { label: "На согласование", icon: "✍", tone: "warning" },
  "approval_revision": { label: "Доработка PR", icon: "↩", tone: "warning" },
  "approval_rejected": { label: "PR отклонено", icon: "×", tone: "danger" },
  "approval_approved": { label: "PR согласовано", icon: "✓", tone: "success" },
  "approval_resubmitted": { label: "PR снова на согласовании", icon: "↻", tone: "accent" },
  "pr_payment": { label: "Оплата PR", icon: "💳", tone: "accent" },
  "pr.reminder": { label: "Напоминание PR", icon: "⏰", tone: "warning" },
  "pr_kp": { label: "ТС по PR", icon: "📄", tone: "accent" },
  "pr_change_request": { label: "Запрос правки PR", icon: "✎", tone: "warning" },
  "pr_change_approved": { label: "Правка PR одобрена", icon: "✓", tone: "success" },
  "pr_change_rejected": { label: "Правка PR отклонена", icon: "×", tone: "danger" },
  "deletion_request": { label: "Запрос на удаление", icon: "🗑", tone: "warning" },
  "deletion_approved": { label: "Удаление одобрено", icon: "✓", tone: "success" },
  "deletion_rejected": { label: "Удаление отклонено", icon: "×", tone: "danger" },
  "edit_request": { label: "Запрос на редактирование", icon: "✎", tone: "warning" },
  "edit_approved": { label: "Редактирование одобрено", icon: "✓", tone: "success" },
  "edit_rejected": { label: "Редактирование отклонено", icon: "×", tone: "danger" },
  "project.checklist_assigned": { label: "Чек-лист · назначение", icon: "☑", tone: "accent" },
  "project.checklist_comment": { label: "Чек-лист · комментарий", icon: "💬", tone: "accent" },
  "project.status_changed": { label: "Проект · статус", icon: "📁", tone: "warning" },
  "project.updated": { label: "Проект · обновление", icon: "📁", tone: "accent" },
  "project.assigned": { label: "Проект · вас добавили", icon: "👤", tone: "accent" },
  "project.member_added": { label: "Проект · участник", icon: "👤", tone: "accent" },
  "project.member_updated": { label: "Проект · участник", icon: "👤", tone: "muted" },
  "project.member_removed": { label: "Проект · участник", icon: "👤", tone: "danger" },
  "project.feed_post": { label: "Проект · лента", icon: "💬", tone: "accent" },
  "project.feed_reply": { label: "Проект · ответ", icon: "💬", tone: "accent" },
  "project.comment": { label: "Проект · комментарий", icon: "💬", tone: "accent" },
  "project.attachment": { label: "Проект · файл", icon: "📎", tone: "accent" },
  "project.phase_created": { label: "Проект · этап", icon: "📌", tone: "accent" },
  "project.phase_updated": { label: "Проект · этап", icon: "📌", tone: "muted" },
  "project.phase_deleted": { label: "Проект · этап", icon: "📌", tone: "danger" },
  "project.task_created": { label: "Проект · задача", icon: "✓", tone: "accent" },
  "project.task_updated": { label: "Проект · задача", icon: "✓", tone: "muted" },
  "project.task_deleted": { label: "Проект · задача", icon: "✓", tone: "danger" },
  "project.task_assigned": { label: "Проект · задача вам", icon: "✓", tone: "accent" },
  "mr": { label: "ПЗ", icon: "🏭", tone: "accent" },
  "dr": { label: "ЗР КТД", icon: "📐", tone: "accent" },
  "dwg": { label: "Чертёж", icon: "📄", tone: "accent" },
  "rw": { label: "Rework", icon: "🔧", tone: "accent" },
  "wh": { label: "Склад", icon: "📦", tone: "accent" },
  "ncr": { label: "NCR", icon: "📋", tone: "warning" },
  "ts": { label: "Техподдержка", icon: "🛠", tone: "accent" },
  "ack": { label: "Ознакомление", icon: "✍", tone: "warning" },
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
  return d.toLocaleString("ru", tzDateOpts({
    day: "numeric", month: "short",
    year: d.getFullYear() !== now.getFullYear() ? "numeric" : undefined,
    hour: "2-digit", minute: "2-digit",
  }));
}

/** Абсолютная дата+время для документов / согласований (всегда явное значение). */
function formatDocDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("ru", tzDateOpts({
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }));
}

/** Строка шапки: «Метка: Имя · 11.08.2026, 14:30» */
function docMetaPersonLine(label, name, iso) {
  return `${esc(label)}: ${esc(name || "—")} · ${formatDocDate(iso)}`;
}

function approvalStepDateHtml(t, decisionLabels) {
  const labels = decisionLabels || {
    approved: "согласовано",
    rejected: "отклонено",
    revision: "на доработку",
  };
  if (t.decided_at) {
    const decisionLabel = labels[t.decision || t.status] || "";
    const dur = t.duration_seconds != null ? ` · ${esc(formatDurationRu(t.duration_seconds))}` : "";
    return `<div class="muted">${formatDocDate(t.decided_at)}${decisionLabel ? ` · ${decisionLabel}` : ""}${dur}</div>`;
  }
  if (t.started_at) {
    return `<div class="muted">в работе с ${formatDocDate(t.started_at)}</div>`;
  }
  if (t.created_at) {
    return `<div class="muted">с ${formatDocDate(t.created_at)}</div>`;
  }
  return `<div class="muted">дата: —</div>`;
}

function formatDurationRu(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return "< 1 мин";
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 0) return m > 0 ? `${h} ч ${m} мин` : `${h} ч`;
  return `${m} мин`;
}

function prManagerOptionLabel(m) {
  const title = m.job_title ? ` · ${m.job_title}` : "";
  return `${m.display_name}${title}`;
}

function prStatusLabel(status) {
  return ({
    draft: "Черновик",
    in_approval: "На согласовании",
    approved: "Утверждён",
    rejected: "Отклонён",
    revision: "Доработка",
    closed: "Закрыт",
  })[status] || status || "—";
}

function prStatusBadge(status) {
  const tone = ({ draft: "muted", in_approval: "warn", approved: "ok", rejected: "danger", revision: "warn", closed: "ok" })[status] || "muted";
  return `<span class="pill pill-${tone}">${esc(prStatusLabel(status))}</span>`;
}


async function renderRegistersHub() {
  document.getElementById("pageTitle").textContent = "Регистры";
  document.getElementById("headerActions").innerHTML = "";
  // Обновить флаги (закуп / ОТК), если ещё нет.
  if (currentUser && (currentUser.can_pr_register == null || currentUser.can_ncr_register == null || currentUser.can_rw_register == null)) {
    try {
      const me = await api("/api/auth/me");
      Object.assign(currentUser, me);
      renderNav();
    } catch (_e) { /* ignore */ }
  }
  const isAdmin = ["admin", "management"].includes(currentUser?.role);
  const canPr = !!(currentUser?.can_pr_register || isAdmin);
  const canNcr = currentUser?.can_ncr_register !== false;
  const canRw = !!(currentUser?.can_rw_register || currentUser?.can_create_rw || currentUser?.is_otk || isAdmin);
  const items = [
    {
      code: "pr",
      title: "Регистр PR",
      desc: "Purchase Requisition: номера P-00043…, Cost Code, заявители. Скачать Excel.",
      route: "#registers/pr",
      ready: true,
      visible: canPr,
    },
    {
      code: "rw",
      title: "Регистр Rework",
      desc: "Журнал переделок для технологов: R-00035…, статус, причина. Скачать Excel.",
      route: "#registers/rw",
      ready: true,
      visible: canRw,
    },
    {
      code: "tech-projects",
      title: "Проекты",
      desc: "Список наименований проектов технологов и ОТК. Подставляется в Rework, ПЗ и DR.",
      route: "#registers/projects",
      ready: true,
      visible: canRw,
    },
    {
      code: "ncr",
      title: "Регистр NCR",
      desc: "Единый журнал несоответствий: старые NCR из журнала ОТК и новые из системы. Просмотр для всех, правки — ОТК.",
      route: "#registers/ncr",
      ready: true,
      visible: canNcr,
    },
    {
      code: "ecp",
      title: "Регистр ECP",
      desc: "Скоро: единый журнал ECP.",
      route: null,
      ready: false,
      visible: isAdmin, // пока только admin видит заглушку
    },
  ].filter((i) => i.visible);
  document.getElementById("pageContent").innerHTML = `
    <div class="page-head">
      <h1 class="page-title">Регистры</h1>
      <p class="muted">Журналы по вашему отделу. У закупа — PR, у технологов — Rework и Проекты, у ОТК — NCR.</p>
    </div>
    ${items.length ? `<div class="registers-grid">
      ${items.map(item => item.ready
        ? `<button type="button" class="create-kind-card registers-card" onclick="navigate('${item.route}')">
            <strong>${esc(item.title)}</strong>
            <span class="muted">${esc(item.desc)}</span>
          </button>`
        : `<div class="create-kind-card registers-card registers-card-soon" aria-disabled="true">
            <strong>${esc(item.title)}</strong>
            <span class="muted">${esc(item.desc)}</span>
            <span class="pill pill-muted" style="margin-top:8px;align-self:flex-start">Скоро</span>
          </div>`
      ).join("")}
    </div>` : `<div class="card"><p class="muted">Для вашей роли пока нет доступных регистров.</p></div>`}`;
}


async function renderPrRegister() {
  document.getElementById("pageTitle").textContent = "Регистр PR";
  if (currentUser && currentUser.can_pr_register == null) {
    try {
      const me = await api("/api/auth/me");
      Object.assign(currentUser, me);
    } catch (_e) { /* ignore */ }
  }
  const isAdmin = ["admin", "management"].includes(currentUser?.role);
  if (!(currentUser?.can_pr_register || isAdmin)) {
    document.getElementById("headerActions").innerHTML =
      `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Регистры</button>`;
    document.getElementById("pageContent").innerHTML = `<div class="card"><h3>Нет доступа</h3>
      <p class="muted">Регистр PR доступен только отделу закупа.</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Назад</button></div>`;
    return;
  }
  document.getElementById("headerActions").innerHTML = `
    <button type="button" class="btn btn-secondary btn-sm" onclick="downloadPrRegisterExcel()">Скачать Excel</button>
    <button type="button" class="btn btn-primary btn-sm" onclick="navigate('#pr/new')">+ Новый PR</button>`;
  const q = sessionStorage.getItem("prRegisterQ") || "";
  const cost = sessionStorage.getItem("prRegisterCost") || "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка регистра…</p></div>`;
  try {
    const [data, codes] = await Promise.all([
      api(`/api/pr/register?${new URLSearchParams({ ...(q ? { q } : {}), ...(cost ? { cost_code: cost } : {}) })}`),
      api("/api/pr/cost-codes?all=1").catch(() => api("/api/pr/cost-codes")),
    ]);
    window._prRegister = data;
    window._prCostCodes = codes;
    const items = data.items || [];
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head">
        <button type="button" class="btn btn-link" onclick="navigate('#registers')">← Регистры</button>
        <h1 class="page-title">Регистр PR</h1>
        <p class="muted">Журнал закупа. Новые PR попадают сюда автоматически. Можно создать PR кнопкой сверху или вручную поправить запись (номер, Cost Code, статус и т.д.).</p>
      </div>
      <div class="card" style="padding:16px;margin-bottom:12px">
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          <input id="prRegisterSearch" class="input" style="min-width:220px;flex:1" placeholder="Поиск по номеру, коду, заявителю…" value="${esc(q)}"
            onkeydown="if(event.key==='Enter'){sessionStorage.setItem('prRegisterQ',this.value.trim());renderRoute()}" />
          <select id="prRegisterCostFilter" class="select" onchange="sessionStorage.setItem('prRegisterCost',this.value);renderRoute()">
            <option value="">Все Cost Code</option>
            ${(codes || []).map(c => `<option value="${esc(c.code)}"${cost === c.code ? " selected" : ""}>${esc(c.label || c.code)}</option>`).join("")}
          </select>
          <button type="button" class="btn btn-secondary btn-sm" onclick="sessionStorage.setItem('prRegisterQ',document.getElementById('prRegisterSearch').value.trim());renderRoute()">Найти</button>
          ${data.can_manage_cost_codes ? `<button type="button" class="btn btn-secondary btn-sm" onclick="openPrCostCodeAdmin()">Cost Codes</button>` : ""}
        </div>
      </div>
      <div class="card table-wrap">
        <table class="table">
          <thead><tr>
            <th>№</th><th>Дата</th><th>PR №</th><th>Cost Code</th><th>Описание</th>
            <th>Заявитель</th><th>Исполнитель</th><th>Статус</th><th>Комментарий</th><th></th>
          </tr></thead>
          <tbody>
            ${items.length ? items.map(r => `
              <tr>
                <td>${r.row_no}</td>
                <td>${r.date ? formatDate(r.date) : "—"}</td>
                <td><a href="#pr/${r.id}" onclick="event.preventDefault();navigate('#pr/${r.id}')"><strong>${esc(r.display_number)}</strong></a></td>
                <td title="${esc(r.cost_code_description || "")}"><strong>${esc(r.cost_code || "—")}</strong>${r.cost_code_title ? `<div class="muted" style="font-size:11px">${esc(r.cost_code_title)}</div>` : ""}</td>
                <td>${esc(r.description || "—")}</td>
                <td>${esc(r.applicant || "—")}</td>
                <td>${esc(r.executor || "—")}</td>
                <td>${esc(r.status_label || r.status)}</td>
                <td>${esc(r.comment || "")}</td>
                <td>${r.can_edit ? `<button type="button" class="btn btn-secondary btn-sm" onclick="openPrRegisterEdit('${r.id}')">Изменить</button>` : ""}</td>
              </tr>`).join("") : `<tr><td colspan="10" class="muted">Записей нет</td></tr>`}
          </tbody>
        </table>
      </div>`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка загрузки регистра")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Назад</button></div>`;
    toast(e.message, "error");
  }
}

async function downloadPrRegisterExcel() {
  try {
    await downloadBlob("/api/pr/register.xlsx", "Register-PR.xlsx");
    toast("Excel регистра скачан", "success");
  } catch (e) {
    toast(e.message || "Не удалось скачать", "error");
  }
}

function openPrRegisterEdit(prId) {
  const row = (window._prRegister?.items || []).find(i => i.id === prId);
  if (!row) return;
  const codes = window._prCostCodes || [];
  const canEditNumber = ["admin", "management"].includes(currentUser?.role);
  openModal(
    `Регистр · ${row.display_number}`,
    `<div class="form-stack">
      <label class="field"><span>Номер PR</span>
        <input id="regEditNumber" class="input" value="${esc(row.display_number || row.number || "")}"
          ${canEditNumber ? "" : "disabled"}
          placeholder="P-00043" />
        ${canEditNumber ? `<span class="field-hint">Можно поправить вручную (P-00043 или 00043). Дубликаты не допускаются.</span>` : `<span class="field-hint">Номер меняет только руководство / admin.</span>`}
      </label>
      <label class="field"><span>Cost Code</span>
        <select id="regEditCost" class="select">${prCostCodeOptionsHtml(codes, row.cost_code || "")}</select>
      </label>
      <label class="field"><span>Описание</span><textarea id="regEditDesc" class="textarea" rows="2">${esc(row.description || "")}</textarea></label>
      <label class="field"><span>Заявитель</span><input id="regEditApplicant" class="input" value="${esc(row.applicant || "")}" /></label>
      <label class="field"><span>Исполнитель</span><input id="regEditExecutor" class="input" value="${esc(row.executor || "")}" /></label>
      <label class="field"><span>Статус</span>
        <select id="regEditStatus" class="select">
          ${[["draft","Черновик"],["in_approval","На согласовании"],["approved","Одобрено"],["revision","На доработке"],["rejected","Отклонено"],["closed","Выполнено"]]
            .map(([k,v]) => `<option value="${k}"${row.status === k ? " selected" : ""}>${v}</option>`).join("")}
        </select>
      </label>
      <label class="field"><span>Комментарий</span><textarea id="regEditComment" class="textarea" rows="2">${esc(row.comment || "")}</textarea></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     ${row.can_delete ? `<button type="button" class="btn btn-danger" onclick="deletePrDocument('${prId}','${esc(row.display_number || "")}')">Удалить PR</button>` : ""}
     <button type="button" class="btn btn-primary" onclick="savePrRegisterEdit('${prId}')">Сохранить</button>`
  );
}

async function savePrRegisterEdit(prId) {
  try {
    const body = {
      cost_code: document.getElementById("regEditCost")?.value || null,
      description: document.getElementById("regEditDesc")?.value.trim() || "",
      applicant: document.getElementById("regEditApplicant")?.value.trim() || "",
      executor: document.getElementById("regEditExecutor")?.value.trim() || "",
      status: document.getElementById("regEditStatus")?.value,
      comment: document.getElementById("regEditComment")?.value.trim() || "",
    };
    const numberInput = document.getElementById("regEditNumber");
    if (numberInput && !numberInput.disabled) {
      body.number = numberInput.value.trim();
    }
    await api(`/api/pr/register/${prId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    closeModal();
    toast("Запись регистра обновлена", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось сохранить", "error");
  }
}

async function renderRwRegister() {
  document.getElementById("pageTitle").textContent = "Регистр Rework";
  if (currentUser && currentUser.can_rw_register == null) {
    try {
      const me = await api("/api/auth/me");
      Object.assign(currentUser, me);
    } catch (_e) { /* ignore */ }
  }
  const isAdmin = ["admin", "management"].includes(currentUser?.role);
  if (!(currentUser?.can_rw_register || currentUser?.can_create_rw || currentUser?.is_otk || isAdmin)) {
    document.getElementById("headerActions").innerHTML =
      `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Регистры</button>`;
    document.getElementById("pageContent").innerHTML = `<div class="card"><h3>Нет доступа</h3>
      <p class="muted">Регистр Rework доступен технологам и сотрудникам ОТК.</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Назад</button></div>`;
    return;
  }
  document.getElementById("headerActions").innerHTML = `
    <button type="button" class="btn btn-secondary btn-sm" onclick="downloadRwRegisterExcel()">Скачать Excel</button>
    <button type="button" class="btn btn-primary btn-sm" onclick="navigate('#rw/new')">+ Новый Rework</button>`;
  const q = sessionStorage.getItem("rwRegisterQ") || "";
  const st = sessionStorage.getItem("rwRegisterStatus") || "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка регистра…</p></div>`;
  try {
    const data = await api(`/api/rw/register?${new URLSearchParams({ ...(q ? { q } : {}), ...(st ? { status: st } : {}) })}`);
    window._rwRegister = data;
    const items = data.items || [];
    const statuses = data.statuses || [];
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head">
        <button type="button" class="btn btn-link" onclick="navigate('#registers')">← Регистры</button>
        <h1 class="page-title">Регистр Rework</h1>
        <p class="muted">Журнал технологов. Старые записи — из Excel; новые Rework из WireFlow появляются автоматически (R-00036…). Статус и причину правит технолог.</p>
      </div>
      <div class="card" style="padding:16px;margin-bottom:12px">
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          <input id="rwRegisterQ" class="input" style="min-width:200px" placeholder="Поиск…" value="${esc(q)}"
            onkeydown="if(event.key==='Enter'){sessionStorage.setItem('rwRegisterQ',this.value);renderRwRegister()}" />
          <select id="rwRegisterStatus" class="select" onchange="sessionStorage.setItem('rwRegisterStatus',this.value);renderRwRegister()">
            <option value="">Все статусы</option>
            ${statuses.map((s) => `<option value="${esc(s)}"${st === s ? " selected" : ""}>${esc(s)}</option>`).join("")}
          </select>
          <button type="button" class="btn btn-secondary btn-sm" onclick="sessionStorage.setItem('rwRegisterQ',document.getElementById('rwRegisterQ').value);renderRwRegister()">Найти</button>
        </div>
      </div>
      <div class="card table-wrap">
        <table class="table">
          <thead><tr>
            <th>№</th><th>Дата</th><th>REWORK</th><th>Изделие</th><th>Чертёж</th><th>NCR</th>
            <th>Причина</th><th>Статус</th><th>Исполнитель</th><th></th>
          </tr></thead>
          <tbody>
            ${items.length ? items.map((r) => `
              <tr>
                <td>${r.row_no}</td>
                <td>${esc((r.entry_date || "").slice(0, 10))}</td>
                <td>${r.rework_id
                  ? `<a href="#rw/${r.rework_id}"><strong>${esc(r.display_number)}</strong></a>`
                  : `<strong>${esc(r.display_number)}</strong>`}</td>
                <td>${esc(r.product_name || "—")}</td>
                <td class="muted" style="font-size:12px;max-width:160px">${esc(r.drawing_no || "—")}</td>
                <td>${esc(r.ncr_no || "—")}</td>
                <td style="max-width:220px;font-size:12px">${esc((r.defect_reason || "").slice(0, 120))}${(r.defect_reason || "").length > 120 ? "…" : ""}</td>
                <td>${r.register_status ? `<span class="pill">${esc(r.register_status)}</span>` : `<span class="muted">—</span>`}</td>
                <td>${esc(r.executor_name || "—")}</td>
                <td>${r.can_edit ? `<button type="button" class="btn btn-secondary btn-sm" onclick="openRwRegisterEdit('${r.id}')">Изменить</button>` : ""}</td>
              </tr>`).join("") : `<tr><td colspan="10" class="muted">Записей нет</td></tr>`}
          </tbody>
        </table>
      </div>`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Назад</button></div>`;
  }
}

async function downloadRwRegisterExcel() {
  try {
    await downloadBlob("/api/rw/register.xlsx", "Register-Rework.xlsx");
    toast("Excel регистра скачан", "success");
  } catch (e) {
    toast(e.message || "Не удалось скачать", "error");
  }
}

async function renderNcrRegister() {
  document.getElementById("pageTitle").textContent = "Регистр NCR";
  if (currentUser && currentUser.can_ncr_register == null) {
    try {
      const me = await api("/api/auth/me");
      Object.assign(currentUser, me);
    } catch (_e) { /* ignore */ }
  }
  const isAdmin = ["admin", "management"].includes(currentUser?.role);
  if (currentUser?.can_ncr_register === false) {
    document.getElementById("headerActions").innerHTML =
      `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Регистры</button>`;
    document.getElementById("pageContent").innerHTML = `<div class="card"><h3>Нет доступа</h3>
      <p class="muted">Регистр NCR недоступен.</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Назад</button></div>`;
    return;
  }
  const canCreateNcr = !!(currentUser?.can_create_ncr || currentUser?.is_otk || isAdmin);
  document.getElementById("headerActions").innerHTML = `
    <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Регистры</button>
    <button type="button" class="btn btn-secondary btn-sm" onclick="downloadNcrRegisterExcel()">Скачать Excel</button>
    ${canCreateNcr ? `<button type="button" class="btn btn-primary btn-sm" onclick="navigate('#ncr/new')">+ Новый NCR</button>` : ""}`;
  const q = sessionStorage.getItem("ncrRegisterQ") || "";
  const st = sessionStorage.getItem("ncrRegisterStatus") || "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка регистра…</p></div>`;
  try {
    const data = await api(`/api/ncr/register?${new URLSearchParams({ ...(q ? { q } : {}), ...(st ? { status: st } : {}) })}`);
    window._ncrRegister = data;
    const items = data.items || [];
    const statuses = data.statuses || [];
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head">
        <button type="button" class="btn btn-link" onclick="navigate('#registers')">← Регистры</button>
        <h1 class="page-title">Регистр NCR</h1>
        <p class="muted">Единый журнал: ${data.total || 0} записей — ${data.in_system || 0} из системы (номер открывает карточку) и ${data.legacy || 0} старых из журнала ОТК.
          Следующий номер: <strong>${esc(data.next_display_number || "—")}</strong>${data.last_display_number ? ` · последний выданный: <strong>${esc(data.last_display_number)}</strong>` : ""}.
          ${data.can_edit_register ? "Строки правит ОТК; поля, которые ведёт карточка NCR, обновляются из неё автоматически." : "Редактирование регистра — у ОТК."}</p>
      </div>
      <div class="card" style="padding:16px;margin-bottom:12px">
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          <input id="ncrRegisterQ" class="input" style="min-width:220px;flex:1" placeholder="Поиск по номеру, продукту, детали, несоответствию…" value="${esc(q)}"
            onkeydown="if(event.key==='Enter'){sessionStorage.setItem('ncrRegisterQ',this.value.trim());renderRoute()}" />
          <select id="ncrRegisterStatus" class="select" onchange="sessionStorage.setItem('ncrRegisterStatus',this.value);renderRoute()">
            <option value="">Все статусы</option>
            ${statuses.map((s) => `<option value="${esc(s.name)}"${st === s.name ? " selected" : ""}>${esc(s.name)}</option>`).join("")}
          </select>
          <button type="button" class="btn btn-secondary btn-sm" onclick="sessionStorage.setItem('ncrRegisterQ',document.getElementById('ncrRegisterQ').value.trim());renderRoute()">Найти</button>
        </div>
      </div>
      <div class="card table-wrap ncr-register-wrap">
        <table class="table ncr-register">
          <thead><tr>
            <th style="width:44px">№</th>
            <th style="width:96px">Дата / Date</th>
            <th style="width:118px">NCR</th>
            <th style="width:150px">Продукт / Product</th>
            <th style="width:190px">Деталь / Part No</th>
            <th style="width:140px">Серийный номер</th>
            <th style="min-width:260px">Несоответствие</th>
            <th style="width:170px">Причина / Root Cause</th>
            <th style="width:150px">Поставщик / Supplier</th>
            <th style="width:110px">Решение</th>
            <th style="width:120px">№ документа</th>
            <th style="width:120px">Статус / Status</th>
            <th style="width:140px">Комментарий</th>
            ${data.can_edit_register ? `<th style="width:90px"></th>` : ""}
          </tr></thead>
          <tbody>
            ${items.length ? items.map((r) => `
              <tr>
                <td>${r.row_no}</td>
                <td style="white-space:nowrap">${r.date ? formatDate(r.date) : "—"}</td>
                <td>${r.ncr_id
                  ? `<a href="#ncr/${r.ncr_id}" onclick="event.preventDefault();navigate('#ncr/${r.ncr_id}')"><strong>${esc(r.display_number)}</strong></a>`
                  : `<strong>${esc(r.display_number)}</strong><div class="muted" style="font-size:11px">журнал ОТК</div>`}</td>
                <td>${esc(r.product_name || "—")}</td>
                <td>${esc(r.part_name || "—")}</td>
                <td>${esc(r.serial_number || "—")}</td>
                <td>${ncrRegisterLongCell(r.nonconformity, 220)}</td>
                <td>${ncrRegisterLongCell(r.root_cause, 120)}</td>
                <td>${esc(r.supplier_name || "—")}</td>
                <td>${r.disposition ? `<span class="pill">${esc(r.disposition)}</span>` : `<span class="muted">—</span>`}</td>
                <td>${esc(r.doc_number || "—")}</td>
                <td>${r.register_status ? `<span class="pill">${esc(r.register_status)}</span>` : `<span class="muted">—</span>`}</td>
                <td>${ncrRegisterLongCell(r.comment, 120)}</td>
                ${data.can_edit_register ? `<td><button type="button" class="btn btn-secondary btn-sm" onclick="openNcrRegisterEdit('${r.id}')">Изменить</button></td>` : ""}
              </tr>`).join("") : `<tr><td colspan="${data.can_edit_register ? 14 : 13}" class="muted">Записей нет</td></tr>`}
          </tbody>
        </table>
      </div>`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Назад</button></div>`;
    toast(e.message, "error");
  }
}

function ncrRegisterLongCell(text, limit) {
  const value = (text || "").trim();
  if (!value) return `<span class="muted">—</span>`;
  const short = value.length > limit ? `${value.slice(0, limit)}…` : value;
  return `<span style="font-size:12px" title="${esc(value)}">${esc(short)}</span>`;
}

function openNcrRegisterEdit(entryId) {
  const data = window._ncrRegister;
  const row = (data?.items || []).find((i) => i.id === entryId);
  if (!row) return;
  const statuses = data?.statuses || [];
  const dispositions = data?.dispositions || [];
  const linked = !!row.ncr_id;
  openModal(
    `Регистр NCR · ${row.display_number}`,
    `<div class="form-stack">
      ${linked ? `<p class="muted">Запись связана с карточкой <strong>${esc(row.display_number)}</strong>. Продукт, деталь, серийный номер, несоответствие, причину и решение ведёт карточка — они обновятся из неё автоматически.</p>` : ""}
      <label class="field"><span>Дата / Date</span>
        <input id="ncrRegDate" type="date" class="input" value="${esc((row.date || "").slice(0, 10))}" /></label>
      <label class="field"><span>Продукт / Product</span>
        <input id="ncrRegProduct" class="input" value="${esc(row.product_name || "")}" /></label>
      <label class="field"><span>Деталь / Part No</span>
        <input id="ncrRegPart" class="input" value="${esc(row.part_name || "")}" /></label>
      <label class="field"><span>Серийный номер</span>
        <input id="ncrRegSerial" class="input" value="${esc(row.serial_number || "")}" /></label>
      <label class="field"><span>Несоответствие</span>
        <textarea id="ncrRegNc" class="textarea" rows="3">${esc(row.nonconformity || "")}</textarea></label>
      <label class="field"><span>Причина / Root Cause</span>
        <textarea id="ncrRegCause" class="textarea" rows="2">${esc(row.root_cause || "")}</textarea></label>
      <label class="field"><span>Наименование поставщика / Supplier</span>
        <input id="ncrRegSupplier" class="input" value="${esc(row.supplier_name || "")}" /></label>
      <label class="field"><span>Решение / Disposition</span>
        <select id="ncrRegDisposition" class="select">
          <option value="">— не указано —</option>
          ${dispositions.map((d) => `<option value="${esc(d)}"${row.disposition === d ? " selected" : ""}>${esc(d)}</option>`).join("")}
          ${row.disposition && !dispositions.includes(row.disposition) ? `<option value="${esc(row.disposition)}" selected>${esc(row.disposition)}</option>` : ""}
        </select>
      </label>
      <label class="field"><span>№ документа по решению</span>
        <input id="ncrRegDoc" class="input" value="${esc(row.doc_number || "")}" placeholder="R-00002, MR-00001" /></label>
      <label class="field"><span>Статус / Status</span>
        <select id="ncrRegStatus" class="select">
          <option value="">— не указан —</option>
          ${statuses.map((s) => `<option value="${esc(s.name)}"${row.register_status === s.name ? " selected" : ""}>${esc(s.name)} — ${esc(s.description)}</option>`).join("")}
        </select>
      </label>
      <label class="field"><span>Комментарий</span>
        <textarea id="ncrRegComment" class="textarea" rows="2">${esc(row.comment || "")}</textarea></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveNcrRegisterEdit('${entryId}')">Сохранить</button>`
  );
}

async function saveNcrRegisterEdit(entryId) {
  try {
    await api(`/api/ncr/register/${entryId}`, {
      method: "PATCH",
      body: JSON.stringify({
        entry_date: document.getElementById("ncrRegDate")?.value || "",
        product_name: document.getElementById("ncrRegProduct")?.value.trim() || "",
        part_name: document.getElementById("ncrRegPart")?.value.trim() || "",
        serial_number: document.getElementById("ncrRegSerial")?.value.trim() || "",
        nonconformity: document.getElementById("ncrRegNc")?.value.trim() || "",
        root_cause: document.getElementById("ncrRegCause")?.value.trim() || "",
        supplier_name: document.getElementById("ncrRegSupplier")?.value.trim() || "",
        disposition: document.getElementById("ncrRegDisposition")?.value || "",
        doc_number: document.getElementById("ncrRegDoc")?.value.trim() || "",
        register_status: document.getElementById("ncrRegStatus")?.value || "",
        comment: document.getElementById("ncrRegComment")?.value.trim() || "",
      }),
    });
    closeModal();
    toast("Строка регистра обновлена", "success");
    renderNcrRegister();
  } catch (e) {
    toast(e.message || "Не удалось сохранить", "error");
  }
}

async function downloadNcrRegisterExcel() {
  try {
    await downloadBlob("/api/ncr/register.xlsx", "Register-NCR.xlsx");
    toast("Excel регистра скачан", "success");
  } catch (e) {
    toast(e.message || "Не удалось скачать", "error");
  }
}

async function renderTechProjectsRegister() {
  document.getElementById("pageTitle").textContent = "Проекты";
  const isAdmin = ["admin", "management"].includes(currentUser?.role);
  if (!(currentUser?.can_rw_register || currentUser?.can_create_rw || currentUser?.is_otk || isAdmin)) {
    document.getElementById("headerActions").innerHTML =
      `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Регистры</button>`;
    document.getElementById("pageContent").innerHTML = `<div class="card"><h3>Нет доступа</h3>
      <p class="muted">Список проектов доступен технологам и сотрудникам ОТК.</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Назад</button></div>`;
    return;
  }
  document.getElementById("headerActions").innerHTML = `
    <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Регистры</button>
    <button type="button" class="btn btn-primary btn-sm" onclick="openTechProjectCreate()">+ Проект</button>`;
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const items = await api("/api/tech-projects?all=1");
    window._techProjectsAll = items || [];
    window._techProjects = (items || []).filter((p) => p.is_active);
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head">
        <button type="button" class="btn btn-link" onclick="navigate('#registers')">← Регистры</button>
        <h1 class="page-title">Проекты технологов</h1>
        <p class="muted">Простые названия. Выбираются в Rework, ПЗ и DR вместо Cost Code из закупа.</p>
      </div>
      <div class="card table-wrap">
        <table class="table">
          <thead><tr><th>Название</th><th>Статус</th><th></th></tr></thead>
          <tbody>
            ${(items || []).length ? items.map((p) => `
              <tr>
                <td><strong>${esc(p.name)}</strong></td>
                <td>${p.is_active ? `<span class="pill">активен</span>` : `<span class="pill pill-muted">скрыт</span>`}</td>
                <td style="white-space:nowrap">
                  <button type="button" class="btn btn-secondary btn-sm" onclick="openTechProjectEdit('${p.id}')">Изменить</button>
                  ${p.is_active ? `<button type="button" class="btn btn-link btn-sm" onclick="deactivateTechProject('${p.id}')">Скрыть</button>` : ""}
                </td>
              </tr>`).join("") : `<tr><td colspan="3" class="muted">Пока пусто — добавьте первый проект</td></tr>`}
          </tbody>
        </table>
      </div>`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#registers')">← Назад</button></div>`;
  }
}

function openTechProjectCreate() {
  openModal(
    "Новый проект",
    `<div class="form-stack">
      <label class="field"><span>Название проекта *</span>
        <input id="techProjName" class="input" placeholder="Например: WT26 / Pelican / …" /></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveTechProjectCreate()">Сохранить</button>`
  );
  setTimeout(() => document.getElementById("techProjName")?.focus(), 50);
}

async function saveTechProjectCreate() {
  const name = document.getElementById("techProjName")?.value.trim() || "";
  if (!name) return toast("Укажите название", "error");
  try {
    await api("/api/tech-projects", { method: "POST", body: JSON.stringify({ name }) });
    closeModal();
    toast("Проект добавлен", "success");
    renderTechProjectsRegister();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function openTechProjectEdit(projectId) {
  const row = (window._techProjectsAll || []).find((p) => p.id === projectId);
  if (!row) return toast("Проект не найден", "error");
  openModal(
    "Изменить проект",
    `<div class="form-stack">
      <label class="field"><span>Название *</span>
        <input id="techProjName" class="input" value="${esc(row.name || "")}" /></label>
      <label class="bom-dept-check"><input type="checkbox" id="techProjActive" ${row.is_active ? "checked" : ""} /> Активен (показывать в списках)</label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveTechProjectEdit('${projectId}')">Сохранить</button>`
  );
}

async function saveTechProjectEdit(projectId) {
  const name = document.getElementById("techProjName")?.value.trim() || "";
  if (!name) return toast("Укажите название", "error");
  try {
    await api(`/api/tech-projects/${projectId}`, {
      method: "PATCH",
      body: JSON.stringify({
        name,
        is_active: !!document.getElementById("techProjActive")?.checked,
      }),
    });
    closeModal();
    toast("Сохранено", "success");
    renderTechProjectsRegister();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function deactivateTechProject(projectId) {
  try {
    await api(`/api/tech-projects/${projectId}`, { method: "DELETE" });
    toast("Проект скрыт", "info");
    renderTechProjectsRegister();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function openRwRegisterEdit(entryId) {
  const row = (window._rwRegister?.items || []).find((i) => i.id === entryId);
  if (!row) return;
  const statuses = window._rwRegister?.statuses || [];
  openModal(
    `Регистр · ${row.display_number}`,
    `<div class="form-stack">
      <label class="field"><span>Статус (технолог)</span>
        <select id="rwRegStatus" class="select">
          <option value="">— не указан —</option>
          ${statuses.map((s) => `<option value="${esc(s)}"${row.register_status === s ? " selected" : ""}>${esc(s)}</option>`).join("")}
        </select>
      </label>
      <label class="field"><span>Причина доработки (дефект)</span>
        <textarea id="rwRegReason" class="textarea" rows="3">${esc(row.defect_reason || "")}</textarea></label>
      <label class="field"><span>Выполненные работы</span>
        <textarea id="rwRegWorks" class="textarea" rows="3">${esc(row.works_done || "")}</textarea></label>
      <label class="field"><span>Исполнитель</span>
        <input id="rwRegExecutor" class="input" value="${esc(row.executor_name || "")}" /></label>
      <label class="field"><span>Контролер</span>
        <input id="rwRegController" class="input" value="${esc(row.controller_name || "")}" /></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveRwRegisterEdit('${entryId}')">Сохранить</button>`
  );
}

async function saveRwRegisterEdit(entryId) {
  try {
    await api(`/api/rw/register/${entryId}`, {
      method: "PATCH",
      body: JSON.stringify({
        register_status: document.getElementById("rwRegStatus")?.value || "",
        defect_reason: document.getElementById("rwRegReason")?.value.trim() || "",
        works_done: document.getElementById("rwRegWorks")?.value.trim() || "",
        executor_name: document.getElementById("rwRegExecutor")?.value.trim() || "",
        controller_name: document.getElementById("rwRegController")?.value.trim() || "",
      }),
    });
    closeModal();
    toast("Запись регистра обновлена", "success");
    renderRwRegister();
  } catch (e) {
    toast(e.message || "Не удалось сохранить", "error");
  }
}

function openPrCostCodeAdmin() {
  const codes = window._prCostCodes || [];
  openModal(
    "Справочник Cost Code",
    `<div class="form-stack">
      <div class="table-wrap"><table class="table"><thead><tr><th>Код</th><th>Название</th><th>Описание</th><th></th></tr></thead>
        <tbody>${codes.map(c => `<tr>
          <td><strong>${esc(c.code)}</strong>${c.is_active === false ? ' <span class="muted">(выкл)</span>' : ""}</td>
          <td>${esc(c.title || "")}</td>
          <td class="muted" style="font-size:12px">${esc(c.description || "")}</td>
          <td><button type="button" class="btn btn-secondary btn-sm" onclick="openPrCostCodeEdit('${esc(c.code)}')">Изменить</button></td>
        </tr>`).join("")}</tbody>
      </table></div>
      <h4>Добавить</h4>
      <label class="field"><span>Код</span><input id="ccNewCode" class="input" placeholder="PEL001" /></label>
      <label class="field"><span>Название</span><input id="ccNewTitle" class="input" /></label>
      <label class="field"><span>Описание</span><textarea id="ccNewDesc" class="textarea" rows="2"></textarea></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Закрыть</button>
     <button type="button" class="btn btn-primary" onclick="saveNewPrCostCode()">Добавить</button>`
  );
  document.querySelector(".modal")?.classList.add("modal-wide");
}

function openPrCostCodeEdit(code) {
  const c = (window._prCostCodes || []).find(x => x.code === code);
  if (!c) return;
  openModal(
    `Cost Code · ${code}`,
    `<div class="form-stack">
      <label class="field"><span>Название</span><input id="ccEditTitle" class="input" value="${esc(c.title || "")}" /></label>
      <label class="field"><span>Описание</span><textarea id="ccEditDesc" class="textarea" rows="3">${esc(c.description || "")}</textarea></label>
      <label class="field"><span>Активен</span>
        <select id="ccEditActive" class="select">
          <option value="1"${c.is_active !== false ? " selected" : ""}>Да</option>
          <option value="0"${c.is_active === false ? " selected" : ""}>Нет</option>
        </select>
      </label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal();openPrCostCodeAdmin()">Назад</button>
     <button type="button" class="btn btn-primary" onclick="savePrCostCodeEdit('${esc(code)}')">Сохранить</button>`
  );
}

async function saveNewPrCostCode() {
  const code = document.getElementById("ccNewCode")?.value.trim();
  if (!code) return toast("Укажите код", "error");
  try {
    await api("/api/pr/cost-codes", {
      method: "POST",
      body: JSON.stringify({
        code,
        title: document.getElementById("ccNewTitle")?.value.trim() || "",
        description: document.getElementById("ccNewDesc")?.value.trim() || "",
      }),
    });
    toast("Cost Code добавлен", "success");
    window._prCostCodes = await api("/api/pr/cost-codes?all=1");
    closeModal();
    openPrCostCodeAdmin();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function savePrCostCodeEdit(code) {
  try {
    await api(`/api/pr/cost-codes/${encodeURIComponent(code)}`, {
      method: "PATCH",
      body: JSON.stringify({
        title: document.getElementById("ccEditTitle")?.value.trim() || "",
        description: document.getElementById("ccEditDesc")?.value.trim() || "",
        is_active: document.getElementById("ccEditActive")?.value === "1",
      }),
    });
    toast("Сохранено", "success");
    window._prCostCodes = await api("/api/pr/cost-codes?all=1");
    closeModal();
    openPrCostCodeAdmin();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function renderPrList() {
  document.getElementById("pageTitle").textContent = "PR — заявки на закуп";
  try {
    const data = await api("/api/pr?filter=all");
    const rows = (data.items || data || []).map((r) => ({
      ...r,
      kind: "pr",
      number: r.display_number || r.number,
      title: `PR ${r.display_number || r.number}`,
      initiator_name: r.creator?.short_name || r.creator?.display_name || "",
      lines_count: r.lines_count,
    }));
    document.getElementById("pageContent").innerHTML = `
    <div class="page-head">
      <div>
        <h1 class="page-title">PR (Purchase Requisition)</h1>
        <p class="page-subtitle muted">Канбан по этапам: согласование → оплата/договор → логистика → закрыты / отклонённые</p>
      </div>
      <button type="button" class="btn btn-primary" onclick="navigate('#new-request')">+ Новый PR</button>
    </div>
    ${rows.length
      ? stageKanbanHtml(rows, PR_KANBAN_COLS, prInboxCard)
      : `<div class="empty-state card"><p>PR пока нет. Создайте первую заявку на закуп.</p></div>`}`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка загрузки PR")}</p></div>`;
    toast(e.message, "error");
  }
}

function autosizeField(el) {
  if (!el) return;
  if (el.tagName === "TEXTAREA") {
    el.style.height = "0px";
    el.style.height = `${Math.max(el.scrollHeight, 44)}px`;
    return;
  }
  if (el.tagName === "INPUT" && el.classList.contains("input-autosize-width")) {
    const len = Math.max(String(el.value || "").length, String(el.placeholder || "").length, 4);
    el.style.width = `${Math.min(Math.max(len + 2, 6), 48)}ch`;
  }
}

function bindAutosizeFields(root = document) {
  const scope = root && root.querySelectorAll ? root : document;
  scope.querySelectorAll("textarea.input-autosize, textarea.pr-line-grow, textarea.ncr-field, .field textarea.input").forEach((el) => {
    autosizeField(el);
    if (el.dataset.autosizeBound) return;
    el.dataset.autosizeBound = "1";
    el.addEventListener("input", () => autosizeField(el));
  });
}

function prParseMoney(raw) {
  const s = String(raw || "").replace(/\s/g, "").replace(",", ".");
  if (!s) return null;
  const v = Number(s);
  return Number.isFinite(v) ? v : null;
}

function prLineAmount(line) {
  const price = prParseMoney(line?.price_to);
  if (price == null) return null;
  const qty = prParseMoney(line?.quantity) ?? 1;
  return qty * price;
}

function prFmtMoney(n) {
  if (n == null || !Number.isFinite(n)) return "—";
  return n.toLocaleString("ru-RU", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
}

function prLinesTotalAmount(lines) {
  const amounts = (lines || []).map(prLineAmount).filter((v) => v != null);
  if (!amounts.length) return null;
  return amounts.reduce((sum, v) => sum + v, 0);
}

function prLinesTableFooterHtml(lines, editable) {
  const total = prLinesTotalAmount(lines);
  if (total == null) return "";
  const extra = editable ? `<td></td>` : "";
  return `<tfoot><tr class="pr-lines-total">
    <td colspan="6" style="text-align:right;font-weight:600">Итого, ₸</td>
    <td style="font-weight:600">${prFmtMoney(total)}</td>
    <td></td>${extra}
  </tr></tfoot>`;
}

function prLinesTableHtml(lines, editable, priceEditable = editable) {
  const rows = (lines && lines.length ? lines : [{ item_name: "", specification: "", unit: "", quantity: "", price_to: "", product_url: "" }]);
  return `<div class="table-wrap pr-lines-wrap">
    <table class="table pr-lines-table">
      <thead><tr>
        <th class="pr-col-num">№</th>
        <th class="pr-col-name">Наименование</th>
        <th class="pr-col-spec">Характеристика</th>
        <th class="pr-col-unit">Ед.</th>
        <th class="pr-col-qty">Кол-во</th>
        <th class="pr-col-price">Цена до, ₸</th>
        <th class="pr-col-sum">Сумма, ₸</th>
        <th class="pr-col-url">Ссылка на товар</th>
        ${editable ? `<th class="pr-col-actions"></th>` : ""}
      </tr></thead>
      <tbody id="prLinesBody" data-price-editable="${priceEditable ? "1" : "0"}">${rows.map((line, i) => prLineRowHtml(line, i, editable, priceEditable)).join("")}</tbody>
      ${prLinesTableFooterHtml(lines, editable)}
    </table>
    ${editable ? `<button type="button" class="btn btn-secondary btn-sm" style="margin-top:10px" onclick="addPrLineRow()">+ Строка</button>` : ""}
  </div>`;
}

const PR_UNIT_OPTIONS = ["шт.", "м.", "кг.", "упак."];

function prUnitSelectHtml(unit) {
  const raw = String(unit || "").trim();
  const aliases = { шт: "шт.", м: "м.", кг: "кг.", упак: "упак.", упаковка: "упак." };
  const normalized = aliases[raw.toLowerCase()] || raw;
  const current = normalized || "шт.";
  const known = PR_UNIT_OPTIONS.includes(current);
  const options = [
    ...PR_UNIT_OPTIONS.map((u) => `<option value="${esc(u)}"${current === u ? " selected" : ""}>${esc(u)}</option>`),
    (!known && current)
      ? `<option value="${esc(current)}" selected>${esc(current)}</option>`
      : "",
  ].join("");
  return `<select class="select pr-line-input pr-line-compact pr-unit-select" data-field="unit">${options}</select>`;
}

function prLineFeedbackHtml(line) {
  const dec = line.review_decision || "";
  const comment = line.review_comment || "";
  if (!dec && !comment) return "";
  const badge = dec === "reject"
    ? `<span class="pill pill-danger">✗ Проблема</span>`
    : dec === "ok"
      ? `<span class="pill pill-ok">✓ В наличии</span>`
      : "";
  return `<div class="pr-line-feedback" style="margin-top:6px;font-size:12px">${badge}${comment ? ` <span class="muted">Закупщик: ${esc(comment)}</span>` : ""}</div>`;
}

function prLineRowHtml(line, index, editable, priceEditable = editable) {
  if (!editable) {
    const url = line.product_url || "";
    const urlCell = url
      ? `<a class="pr-line-url" href="${esc(url)}" target="_blank" rel="noopener noreferrer" title="${esc(url)}">${esc(url)}</a>`
      : "—";
    return `<tr>
      <td>${index + 1}</td>
      <td class="pr-line-text">${esc(line.item_name)}${prLineFeedbackHtml(line)}</td>
      <td class="pr-line-text">${esc(line.specification)}</td>
      <td>${esc(line.unit)}</td>
      <td>${esc(line.quantity)}</td>
      <td>${esc(line.price_to || "—")}</td>
      <td>${esc(line.line_amount || prFmtMoney(prLineAmount(line)))}</td>
      <td class="pr-line-text">${urlCell}</td>
    </tr>`;
  }
  return `<tr data-pr-line="${index}">
    <td>${index + 1}</td>
    <td><textarea class="input pr-line-input pr-line-grow input-autosize" data-field="item_name" rows="1" placeholder="Наименование" required>${esc(line.item_name || "")}</textarea>${prLineFeedbackHtml(line)}</td>
    <td><textarea class="input pr-line-input pr-line-grow input-autosize" data-field="specification" rows="1" placeholder="Характеристика">${esc(line.specification || "")}</textarea></td>
    <td>${prUnitSelectHtml(line.unit)}</td>
    <td><input class="input pr-line-input pr-line-compact" data-field="quantity" value="${esc(line.quantity || "")}" placeholder="1" /></td>
    <td>${priceEditable
      ? `<input class="input pr-line-input pr-line-compact" data-field="price_to" value="${esc(line.price_to || "")}" placeholder="до, ₸" required />`
      : `<span class="muted">${esc(line.price_to || "Заполнит закупщик")}</span>`}</td>
    <td class="pr-line-sum muted">${prFmtMoney(prLineAmount(line))}</td>
    <td><textarea class="input pr-line-input pr-line-grow input-autosize" data-field="product_url" rows="1" placeholder="https://…">${esc(line.product_url || "")}</textarea></td>
    <td><button type="button" class="btn btn-link btn-sm" onclick="removePrLineRow(${index})" title="Удалить">×</button></td>
  </tr>`;
}

function collectPrLinesFromDom() {
  const body = document.getElementById("prLinesBody");
  if (!body) return [];
  return [...body.querySelectorAll("tr[data-pr-line]")].map((tr, i) => {
    const get = (field) => tr.querySelector(`[data-field="${field}"]`)?.value.trim() || "";
    return {
      item_name: get("item_name"),
      specification: get("specification"),
      unit: get("unit"),
      quantity: get("quantity"),
      price_to: get("price_to"),
      product_url: get("product_url"),
      sort_order: i,
    };
  }).filter(l => l.item_name || l.specification || l.unit || l.quantity || l.price_to || l.product_url);
}

function addPrLineRow() {
  const body = document.getElementById("prLinesBody");
  if (!body) return;
  const index = body.querySelectorAll("tr[data-pr-line]").length;
  body.insertAdjacentHTML("beforeend", prLineRowHtml({}, index, true, body.dataset.priceEditable === "1"));
  reindexPrLineRows();
  bindAutosizeFields(body);
}

function removePrLineRow(index) {
  const body = document.getElementById("prLinesBody");
  const row = body?.querySelector(`tr[data-pr-line="${index}"]`);
  if (!row || body.querySelectorAll("tr[data-pr-line]").length <= 1) return;
  row.remove();
  reindexPrLineRows();
}

function reindexPrLineRows() {
  const body = document.getElementById("prLinesBody");
  if (!body) return;
  [...body.querySelectorAll("tr[data-pr-line]")].forEach((tr, i) => {
    tr.dataset.prLine = String(i);
    tr.cells[0].textContent = String(i + 1);
    const btn = tr.querySelector("button[onclick^='removePrLineRow']");
    if (btn) btn.setAttribute("onclick", `removePrLineRow(${i})`);
  });
}

function approvalTaskStatusLabel(status) {
  return ({
    waiting: "Ожидает очереди",
    pending: "Ожидает решения",
    needs_assignee: "Нужен исполнитель",
    approved: "Согласовано",
    rejected: "Отклонено",
    revision: "На доработку",
    skipped: "Пропущено",
  })[status] || status;
}

/** Фамилия И. шрифтом WireTech Mark — только после согласования/подписи. */
function sigMarkHtml(name, signed) {
  const t = (name == null ? "" : String(name)).trim();
  if (!t || t === "—" || t === "не назначен") return esc(t || "—");
  if (!signed) return esc(t);
  return `<span class="wt-mark sig-mark">${esc(t)}</span>`;
}

function formRevisionsHtml(revisions) {
  if (!revisions || !revisions.length) return "";
  return `<div style="margin-top:10px"><strong>Возвраты на доработку</strong>
    <ul style="padding-left:18px;line-height:1.6;margin:6px 0 0">
      ${revisions.map((r) => `<li>
        <strong>${esc(r.role_label || "Согласующий")}</strong>${r.actor_name ? `: ${esc(r.actor_name)}` : ""}
        · ${formatDocDate(r.at)}
        ${r.comment ? `<div style="margin:2px 0 6px;color:var(--danger,#b00020)">${esc(r.comment)}</div>` : ""}
      </li>`).join("")}
    </ul>
  </div>`;
}

/** Шаги согласования в стиле PR (не лента событий). */
function docApprovalStepsHtml(steps, formType = "") {
  if (!steps || !steps.length) return `<p class="muted">Маршрут ещё не запущен.</p>`;
  return `<div class="approval-timeline">${steps.map((t) => {
    const st = t.status || "waiting";
    const person = t.person || "не назначен";
    const signed = st === "approved" || t.decision === "approved";
    const showComment = t.comment && (st === "rejected" || st === "revision" || t.decision === "rejected" || t.decision === "revision");
    const resetBtn = t.can_admin_reset && t.id && formType
      ? `<div style="margin-top:6px"><button type="button" class="btn btn-link btn-sm" onclick="adminResetSignature('${esc(formType)}','${esc(t.id)}','${esc(t.title)}')">Снять подпись</button></div>`
      : "";
    return `<div class="approval-step approval-step-${esc(st)}">
      <div class="approval-step-title">${esc(t.title)}</div>
      <div class="muted">${sigMarkHtml(person, signed)} · ${esc(approvalTaskStatusLabel(st))}</div>
      ${approvalStepDateHtml(t)}
      ${showComment ? `<div class="approval-step-comment" style="margin-top:4px;font-size:12px"><strong>${st === "rejected" || t.decision === "rejected" ? "Причина" : "Что доработать"}:</strong> ${esc(t.comment)}</div>` : ""}
      ${resetBtn}
    </div>`;
  }).join("")}</div>`;
}

function mrApprovalSteps(doc) {
  const approvals = doc.approvals || [];
  const steps = approvals.map((a) => ({
    id: a.id,
    can_admin_reset: a.can_admin_reset,
    title: a.role_label || a.role,
    person: a.user?.short_name || a.user?.display_name || "не назначен",
    status: a.status || "pending",
    decided_at: a.decided_at,
    comment: a.comment || "",
    decision: a.status,
  }));
  const allApproved = approvals.length > 0 && approvals.every((a) => a.status === "approved");
  if (doc.status === "om_print" || doc.status === "closed" || allApproved) {
    let omStatus = "waiting";
    if (doc.status === "om_print") omStatus = "pending";
    if (doc.status === "closed") omStatus = "approved";
    steps.push({
      title: "Печать / подпись техдира",
      person: doc.initiator_short_name || doc.creator?.short_name || "Инициатор",
      status: omStatus,
      decided_at: doc.status === "closed" ? (doc.closed_at || doc.om_print_at) : null,
      started_at: doc.om_print_at || null,
      comment: "",
    });
  }
  if (doc.status === "om_print" || doc.status === "closed") {
    steps.push({
      title: "Закрытие",
      person: "—",
      status: doc.status === "closed" ? "approved" : "waiting",
      decided_at: doc.closed_at || null,
      started_at: doc.om_print_at || null,
      comment: "",
    });
  }
  return steps;
}

function drApprovalSteps(doc) {
  const byRole = Object.fromEntries((doc.approvals || []).map((a) => [a.role, a]));
  const pipeline = [
    { role: "pm", title: "Проектный менеджер" },
    { role: "tech_dir", title: "Технический директор" },
    { role: "lead_assign", title: "Старший конструктор" },
    { role: "responsible", title: "Ответственный конструктор" },
    { role: "lead_review", title: "Ведущий конструктор" },
    { role: "initiator_confirm", title: "Технолог (инициатор)" },
    { role: "configurator", title: "Конфигуратор" },
  ];
  const statusIdx = {
    draft: -1,
    await_pm: 0,
    await_tech_dir: 1,
    await_lead_designer: 2,
    await_responsible: 3,
    await_lead_review: 4,
    await_initiator: 5,
    await_configurator: 6,
    closed: 7,
  }[doc.status] ?? -1;

  if (!(doc.approvals || []).length && doc.status === "draft") return [];

  return pipeline.map((p, idx) => {
    const a = byRole[p.role]
      || (p.role === "lead_assign" ? byRole.lead_designer : null)
      || (p.role === "initiator_confirm" ? byRole.initiator_close : null);
    if (a) {
      return {
        id: a.id,
        can_admin_reset: a.can_admin_reset,
        title: a.role_label || p.title,
        person: a.user?.short_name || a.user?.display_name
          || (p.role === "responsible" ? (doc.responsible_designer?.short_name || doc.responsible_designer?.display_name) : null)
          || (p.role === "initiator_confirm" ? (doc.initiator_short_name || doc.creator?.short_name) : null)
          || (p.role === "configurator" ? (doc.configurator?.short_name || doc.configurator?.display_name) : null)
          || "не назначен",
        status: a.status || "pending",
        decided_at: a.decided_at,
        comment: a.comment || "",
        decision: a.status,
      };
    }
    let status = "waiting";
    if (doc.status === "closed" || statusIdx > idx) status = "skipped";
    else if (statusIdx === idx) status = "pending";
    const person =
      (p.role === "responsible" && (doc.responsible_designer?.short_name || doc.responsible_designer?.display_name))
      || (p.role === "initiator_confirm" && (doc.initiator_short_name || doc.creator?.short_name || doc.creator?.display_name))
      || (p.role === "configurator" && (doc.configurator?.short_name || doc.configurator?.display_name))
      || "не назначен";
    return { title: p.title, person, status, decided_at: null, comment: "" };
  });
}

function approvalAttachmentsListHtml(task) {
  const atts = task.attachments || [];
  if (!atts.length) return `<div class="muted" style="margin-top:6px">Файлы ещё не прикреплены</div>`;
  return `<div class="approval-attach-list" style="margin-top:8px;display:flex;flex-direction:column;gap:6px">
    ${atts.map(a => `<div class="approval-attach-item" style="display:flex;align-items:center;gap:8px">
      <span class="pill pill-ok">${fileOpenLink(a.url || (a.id === "legacy" ? `/api/approvals/tasks/${task.id}/attachment` : `/api/approvals/tasks/${task.id}/attachments/${a.id}`), a.name)}</span>
      <span>${fileActionLinks(a.url || (a.id === "legacy" ? `/api/approvals/tasks/${task.id}/attachment` : `/api/approvals/tasks/${task.id}/attachments/${a.id}`), a.name, "")}</span>
      ${a.id !== "legacy" ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteApprovalAttachment('${task.id}','${a.id}')" title="Удалить">×</button>` : ""}
    </div>`).join("")}
  </div>`;
}

function prQuantityEditorHtml(doc, opts = {}) {
  const lines = doc.lines || [];
  if (!lines.length) return "";
  const allowRemove = !!opts.allowRemove;
  const rows = lines.map((l, i) => `<tr data-qty-line="${l.id}">
    ${allowRemove ? `<td><input type="checkbox" class="pr-remove-line" title="Исключить позицию из PR" /></td>` : ""}
    <td>${i + 1}</td>
    <td class="pr-line-text"><strong>${esc(l.item_name || "")}</strong>${l.specification ? `<div class="muted">${esc(l.specification)}</div>` : ""}</td>
    <td style="white-space:nowrap"><input class="input qty-input" value="${esc(l.quantity || "")}" style="width:80px" /> ${esc(l.unit || "")}</td>
  </tr>`).join("");
  return `<div class="pr-qty-editor" style="margin-top:10px;padding:12px;border:1px solid var(--border,#e2e8f0);border-radius:8px">
    <strong>Корректировка количества${allowRemove ? " / исключение позиций" : ""}</strong>
    <p class="muted" style="margin:4px 0 8px">${allowRemove
      ? "Можно изменить количество. Отметьте позиции, которые нужно <strong>убрать из PR</strong> при согласовании — они удалятся из документа."
      : "Можно изменить только количество по позициям. Наименования менять нельзя."}</p>
    <div class="table-wrap"><table class="table">
      <thead><tr>
        ${allowRemove ? `<th style="width:36px" title="Исключить">✗</th>` : ""}
        <th style="width:36px">№</th><th>Позиция</th><th style="width:150px">Кол-во</th>
      </tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
    <div class="toolbar" style="margin-top:8px">
      <button type="button" class="btn btn-secondary btn-sm" onclick="savePrQuantities('${doc.id}')">Сохранить количество</button>
    </div>
  </div>`;
}

async function savePrQuantities(prId) {
  const items = [...document.querySelectorAll("tr[data-qty-line]")].map(tr => ({
    line_id: tr.getAttribute("data-qty-line"),
    quantity: tr.querySelector(".qty-input")?.value.trim() || "",
  }));
  if (!items.length) return;
  try {
    await api(`/api/pr/${prId}/quantities`, {
      method: "PATCH",
      body: JSON.stringify({ items }),
    });
    toast("Количество обновлено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

function prPhaseState(doc, payData) {
  const lines = (payData && payData.lines) || doc.lines || [];
  const total = lines.length || 0;
  const appr = doc.approval;
  const tasks = appr?.tasks || [];
  const decidedTasks = tasks.filter(t =>
    ["approved", "rejected", "revision", "skipped"].includes(t.status)
    || ["approved", "rejected", "revision"].includes(t.decision)
  ).length;
  const approvalDone = doc.status === "closed" || doc.status === "approved" || appr?.status === "approved";
  const approvalRejected = doc.status === "rejected" || appr?.status === "rejected";
  const approvalFrac = approvalDone ? 1 : (tasks.length ? decidedTasks / tasks.length : (doc.status === "draft" ? 0 : 0.15));

  const paySummary = payData?.summary;
  const kpApproved = lines.filter(l => ["approved", "skipped"].includes(l.kp_status || "none")).length;
  const paidN = paySummary?.paid ?? lines.filter(l => l.payment_status === "paid" || l.logistics || l.logistics_status).length;
  const sentN = paySummary?.sent ?? lines.filter(l => l.payment_status === "sent").length;
  const openN = paySummary?.open ?? Math.max(0, total - paidN - sentN);
  const hasRequestNo = true; // номер регистра выдаётся при создании
  const allPaid = total > 0 && (
    paySummary
      ? (paySummary.paid === total && paySummary.open === 0 && paySummary.sent === 0 && (paySummary.partial || 0) === 0)
      : lines.every(l => l.payment_status === "paid")
  );
  const paymentDone = doc.status === "closed" || allPaid;
  // Вес этапа 2: КП 50% · оплата 50%
  let paymentFrac = 0;
  if (paymentDone) {
    paymentFrac = 1;
  } else if (total > 0) {
    paymentFrac = 0.5 * (kpApproved / total) + 0.5 * (paidN / total);
  }

  const logisticsRows = payData?.logistics_lines || lines.filter(l => l.logistics || l.logistics_status);
  const anyPaid = paidN > 0 || logisticsRows.length > 0;
  // Оплаченный объём едет целиком, поэтому этап считаем по статусу позиции, а не по количеству.
  const warehouseN = logisticsRows.filter(
    l => (l.logistics?.status || l.logistics_status) === "warehouse"
  ).length;
  const allWarehouse = logisticsRows.length > 0 && warehouseN === logisticsRows.length && allPaid;
  const logisticsDone = doc.status === "closed" || allWarehouse;
  const logisticsUnlocked = approvalDone && !approvalRejected && (doc.status === "closed" || anyPaid);
  const logisticsFrac = logisticsDone ? 1 : (logisticsRows.length ? warehouseN / logisticsRows.length : 0);

  const overallPct = Math.round(
    Math.min(100, Math.max(0,
      approvalFrac * 34
      + (approvalDone && !approvalRejected ? paymentFrac * 33 : 0)
      + (logisticsUnlocked ? logisticsFrac * 33 : 0)
    ))
  );

  // Подэтапы закупа — только КП и оплата (номер / Cost Code уже в шапке PR).
  const paySubsteps = [
    {
      key: "kp",
      title: "ТС",
      done: total > 0 && kpApproved === total,
      detail: total ? `${kpApproved} из ${total}` : "Нет позиций",
    },
    {
      key: "pay",
      title: "Оплата",
      done: paymentDone,
      detail: total
        ? `оплачено ${paidN}${sentN ? ` · ждут файл ${sentN}` : ""}`
        : "Нет позиций",
    },
  ];
  let nextAction = "";
  if (approvalRejected) nextAction = "Отклонено — смотрите согласование.";
  else if (!approvalDone) nextAction = "Идёт согласование.";
  else if (kpApproved < total) nextAction = "Нужна ТС (или «Без ТС») и согласование инициатором.";
  else if (!paymentDone) nextAction = "Закупщик загружает файл оплаты от бухгалтерии.";
  else if (!logisticsDone) nextAction = "Доставка на склад.";
  else nextAction = "Готово — всё на складе.";

  const lineItems = prLineWaitItems(doc, payData, {
    approvalDone: approvalDone && !approvalRejected,
    approvalRejected,
  });

  return {
    overallPct,
    nextAction,
    lineItems,
    approval: {
      key: "approval",
      title: "Согласование",
      subtitle: "Кто должен подписать",
      done: approvalDone && !approvalRejected,
      rejected: approvalRejected,
      unlocked: true,
      pct: Math.round(approvalFrac * 100),
      hint: approvalRejected
        ? "Отклонено"
        : approvalDone
          ? "100% · все подписи собраны"
          : `${Math.round(approvalFrac * 100)}% · ${decidedTasks}/${tasks.length || "—"} шагов`,
    },
    payment: {
      key: "payment",
      title: "Закуп и оплата",
      subtitle: "ТС → оплата",
      done: paymentDone,
      unlocked: approvalDone && !approvalRejected,
      pct: Math.round(paymentFrac * 100),
      substeps: paySubsteps,
      hint: !approvalDone
        ? "После согласования"
        : paymentDone
          ? "Все оплачено"
          : `ТС ${kpApproved}/${total || 0} · оплата ${paidN}/${total || 0}`,
    },
    logistics: {
      key: "logistics",
      title: "Доставка на склад",
      subtitle: "После чека по позиции",
      done: logisticsDone,
      unlocked: logisticsUnlocked,
      pct: Math.round(logisticsFrac * 100),
      hint: !logisticsUnlocked
        ? "Откроется после первого чека"
        : logisticsDone
          ? "100% · всё на складе · PR закрыта"
          : `${Math.round(logisticsFrac * 100)}% · на складе ${warehouseN} из ${logisticsRows.length || 0} оплаченных`,
    },
  };
}

/** По каждой позиции — короткая фраза «на каком сейчас этапе». */
function prLineWaitItems(doc, payData, opts = {}) {
  const payLines = (payData && payData.lines) || [];
  const byId = Object.fromEntries(payLines.map((l) => [l.id, l]));
  const base = (doc && doc.lines && doc.lines.length) ? doc.lines : payLines;
  const approvalDone = !!opts.approvalDone;
  const approvalRejected = !!opts.approvalRejected;
  const prClosed = doc?.status === "closed" || payData?.pr_status === "closed";

  return base.map((raw, i) => {
    const l = { ...(raw || {}), ...(byId[raw?.id] || {}) };
    const name = (l.item_name || "").trim() || `Товар ${i + 1}`;
    let label = "—";
    let tone = "muted";

    if (approvalRejected || doc?.status === "rejected") {
      label = "PR отклонена";
      tone = "danger";
    } else if (prClosed) {
      label = "На складе";
      tone = "ok";
    } else if (!approvalDone) {
      label = "Ждёт согласования PR";
      tone = "warn";
    } else {
      const kp = l.kp_status || "none";
      const pay = l.payment_status || "open";
      const logSt = l.logistics?.status || l.logistics_status || "";

      if (kp === "none") {
        label = "Ждёт ТС";
        tone = "warn";
      } else if (kp === "pending") {
        label = "ТС на согласовании";
        tone = "warn";
      } else if (kp === "rejected") {
        label = "ТС отклонена — нужна новая";
        tone = "danger";
      } else if (kp === "skipped" && pay === "open") {
        label = "Без ТС · ждёт платёжку";
        tone = "accent";
      } else if (pay === "open") {
        label = "Ждёт платёжку";
        tone = "warn";
      } else if (pay === "sent") {
        label = "Ждёт оплату (у ОМ)";
        tone = "warn";
      } else if (logSt === "warehouse") {
        label = "На складе";
        tone = "ok";
      } else if (logSt === "in_transit") {
        const left = l.logistics?.days_left;
        label = left == null
          ? "В пути"
          : left < 0
            ? `В пути · просрочка ${Math.abs(left)} дн.`
            : `В пути · осталось ${left} дн.`;
        tone = left != null && left < 0 ? "danger" : "accent";
      } else if (logSt === "paid" || pay === "paid") {
        label = l.logistics?.needs_assignee || (logSt === "paid" && !l.logistics?.assignee_id)
          ? "Оплачено — ждёт логиста"
          : "Оплачено — доставка";
        tone = "accent";
      } else if (pay === "paid") {
        label = "Оплачено";
        tone = "accent";
      } else {
        label = "В работе";
        tone = "muted";
      }
    }

    return {
      id: l.id || String(i),
      idx: i + 1,
      name,
      label,
      tone,
    };
  });
}

function prDefaultPhase(phases) {
  if (!phases.approval.done && !phases.approval.rejected) return "approval";
  if (phases.approval.rejected) return "approval";
  if (!phases.payment.done) return "payment";
  if (!phases.logistics.done) return "logistics";
  return "logistics";
}

function prPhasesStripHtml(phases, active) {
  const order = [phases.approval, phases.payment, phases.logistics];
  const pct = phases.overallPct ?? 0;
  const items = phases.lineItems || [];
  const tonePill = {
    ok: "pill pill-ok",
    warn: "pill pill-warn",
    danger: "pill pill-danger",
    accent: "pill pill-accent",
    muted: "pill pill-muted",
  };
  const itemsHtml = items.length
    ? `<div class="pr-items-track">
        <div class="pr-items-track-title">Товары · текущий этап</div>
        <ul class="pr-items-track-list">
          ${items.map((it) => `
            <li>
              <span class="pr-items-track-idx">${it.idx}.</span>
              <span class="pr-items-track-name" title="${esc(it.name)}">${esc(it.name)}</span>
              <span class="pr-items-track-dash">—</span>
              <span class="${tonePill[it.tone] || tonePill.muted}">${esc(it.label)}</span>
            </li>`).join("")}
        </ul>
      </div>`
    : "";
  return `<div class="pr-progress-wrap" id="prPhasesStrip">
    <div class="pr-progress-head">
      <div>
        <div class="pr-progress-label">Готовность PR</div>
        <div class="pr-progress-next muted">${esc(phases.nextAction || "")}</div>
      </div>
      <div class="pr-progress-pct" aria-label="Процент выполнения">${pct}%</div>
    </div>
    <div class="pr-progress-bar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100">
      <div class="pr-progress-fill" style="width:${pct}%"></div>
    </div>
    <div class="pr-phases">
      ${order.map((p, i) => {
        const cls = [
          "pr-phase-tab",
          active === p.key ? "is-active" : "",
          p.done ? "is-done" : "",
          !p.unlocked ? "is-locked" : "",
          p.rejected ? "is-rejected" : "",
        ].filter(Boolean).join(" ");
        const stateText = p.done ? "Готово" : p.rejected ? "Отклонено" : (p.unlocked ? "В работе" : "Закрыт");
        const stateCls = p.done ? "pill pill-ok" : p.rejected ? "pill pill-danger" : p.unlocked ? "pill pill-warn" : "pill pill-muted";
        return `<button type="button" class="${cls}" data-pr-phase="${p.key}" onclick="selectPrPhase('${p.key}')">
          <div class="pr-phase-num">Этап ${i + 1}</div>
          <div class="pr-phase-title">${esc(p.title)} · ${p.pct != null ? `${p.pct}%` : ""}</div>
          <div class="pr-phase-state"><span class="${stateCls}">${stateText}</span></div>
        </button>`;
      }).join("")}
    </div>
    ${itemsHtml}
  </div>`;
}

function prPaymentPipelineHtml(phases, reqNo, kp, pay) {
  // Блок «как это работает» с номером/Cost Code убран — дублировал шапку и путал.
  return "";
}

function prBuyerPriceEditorHtml(lines) {
  return `<div class="table-wrap" style="margin-top:10px">
    <table class="table">
      <thead><tr><th>№</th><th>Наименование</th><th>Кол-во</th><th>Цена до, ₸ *</th><th>Сумма, ₸</th></tr></thead>
      <tbody>${(lines || []).map((line, i) => `<tr data-price-line="${esc(line.id)}">
        <td>${i + 1}</td>
        <td><strong>${esc(line.item_name || "")}</strong>${line.specification ? `<div class="muted">${esc(line.specification)}</div>` : ""}</td>
        <td>${esc(line.quantity || "")} ${esc(line.unit || "")}</td>
        <td><input class="input pr-buyer-price" value="${esc(line.price_to || "")}" placeholder="Цена до, ₸" inputmode="decimal" /></td>
        <td class="muted">${esc(line.line_amount || "—")}</td>
      </tr>`).join("")}</tbody>
    </table>
  </div>`;
}

function selectPrPhase(phase) {
  const tab = document.querySelector(`.pr-phase-tab[data-pr-phase="${phase}"]`);
  if (tab?.classList.contains("is-locked")) return;
  window._prActivePhase = phase;
  document.querySelectorAll(".pr-phase-tab").forEach(el => {
    el.classList.toggle("is-active", el.getAttribute("data-pr-phase") === phase);
  });
  document.querySelectorAll(".pr-phase-panel").forEach(el => {
    el.hidden = el.getAttribute("data-pr-phase-panel") !== phase;
  });
}

function refreshPrPhasesStrip(doc, payData) {
  const strip = document.getElementById("prPhasesStrip");
  if (!strip || !doc) return;
  const phases = prPhaseState(doc, payData);
  const active = window._prActivePhase || prDefaultPhase(phases);
  window._prActivePhase = active;
  window._prPhases = phases;
  strip.outerHTML = prPhasesStripHtml(phases, active);
  selectPrPhase(active);
}

function prApprovalPanelHtml(doc, managers, buyers) {
  const appr = doc.approval;
  const tasks = appr?.tasks || [];
  const myTask = tasks.find(t => t.can_decide) || tasks.find(t => t.can_assign);
  const active = tasks.filter(t => t.status === "pending" || t.status === "needs_assignee");
  const activeGroup = active.length ? Math.min(...active.map(t => t.parallel_group)) : null;
  const currentSteps = activeGroup !== null ? active.filter(t => t.parallel_group === activeGroup) : [];
  const currentTitles = [...new Set(currentSteps.map(t => t.title))];
  const stageLabel = currentTitles.length
    ? `Текущий этап: ${currentTitles.join(" · ")}`
    : appr?.status === "approved"
      ? "Текущий этап: завершено"
      : appr?.status === "rejected"
        ? "Текущий этап: отклонено"
        : tasks.some((t) => t.status === "revision")
          ? "Текущий этап: на доработке у инициатора"
          : appr?.status === "revision"
            ? "Текущий этап: на доработке у инициатора"
            : "Текущий этап: —";
  const buyerOptsProc = (buyers || []).filter(m => m.is_procurement);
  const buyerOptsLogi = (buyers || []).filter(m => m.is_logistics && !m.is_procurement);
  const buyerOptions = [
    buyerOptsProc.length
        ? `<optgroup label="Закуп">${buyerOptsProc.map(m => `<option value="${m.id}">${esc(prManagerOptionLabel(m))}</option>`).join("")}</optgroup>`
      : "",
    buyerOptsLogi.length
      ? `<optgroup label="Логистика">${buyerOptsLogi.map(m => `<option value="${m.id}">${esc(prManagerOptionLabel(m))}</option>`).join("")}</optgroup>`
      : "",
    (!buyerOptsProc.length && !buyerOptsLogi.length)
      ? (buyers || []).map(m => `<option value="${m.id}">${esc(prManagerOptionLabel(m))}</option>`).join("")
      : "",
  ].join("");
  let actionHtml = "";
  if (myTask?.can_decide) {
    const isTechDir = myTask.step_key === "technical_director";
    const isOfficeMgr = myTask.step_key === "office_manager";
    const isProcurement = myTask.step_key === "procurement";
    const needsFile = !!myTask.requires_attachment;
    const fileHint = (isOfficeMgr || myTask.step_key === "initiator_ceo_scan")
      ? (doc.buyer_sets_prices
          ? "Распечатайте PR с ценами, получите подпись генерального директора и загрузите скан."
          : "Распечатайте PR, соберите подписи и загрузите скан.")
      : isProcurement
        ? "Отправьте ТС инициатору или отметьте позиции «Без ТС»."
        : "Прикрепите файл к шагу.";
    if (isProcurement && doc.buyer_sets_prices) {
      actionHtml = `<div class="card approval-action-card" style="margin-top:12px">
        <h3 class="card-title">Заполнение цен</h3>
        <p class="muted">Укажите цену до по каждой позиции. После передачи офис-менеджер распечатает PR с ценами и загрузит подписанный скан.</p>
        ${prBuyerPriceEditorHtml(doc.lines)}
        <div class="toolbar" style="margin-top:12px">
          <button type="button" class="btn btn-primary" onclick="decideApprovalTask('${myTask.id}', 'approved')">Передать офис-менеджеру</button>
        </div>
      </div>`;
    } else if (isProcurement) {
      actionHtml = `<div class="card approval-action-card" style="margin-top:12px">
        <h3 class="card-title">${esc(myTask.title)}</h3>
        <p class="muted">Ответственный уже назначен. ТС по позициям и оплата — на этапах ниже.</p>
      </div>`;
    } else {
      const canEditQty = myTask.step_key === "direct_manager" || myTask.step_key === "technical_director";
      if (canEditQty) {
        window._prQtyCtx = { taskId: myTask.id, prId: doc.id, lines: doc.lines || [] };
      }
      actionHtml = `<div class="card approval-action-card" style="margin-top:12px">
        <h3 class="card-title">${esc(myTask.title)}</h3>
        ${isOfficeMgr
          ? `<p class="muted">${doc.buyer_sets_prices
              ? "Цены заполнены закупщиком. Распечатайте PR, получите подпись генерального директора и загрузите скан. «Подтвердить скан» завершит согласование; «Не согласовано» отклонит PR."
              : "Распечатайте PR, соберите подписи и загрузите скан. Если кто-то отказался подписать — нажмите «Не согласовано»."}</p>`
          : isTechDir
            ? `<p class="muted">${doc.buyer_sets_prices
                ? "Одобрите PR назначением закупщика и укажите срочность либо отклоните заявку."
                : "Скан подписей уже загружен офис-менеджером. Назначьте ответственного закупщика/логиста и срочность."}</p>`
            : `<p class="muted">По кнопке «Согласовать» в Excel подставится ваша фамилия и инициалы.</p>`}
        ${canEditQty ? prQuantityEditorHtml(doc, { allowRemove: isTechDir }) : ""}
        ${needsFile ? `<label class="field"><span>${esc(fileHint)}</span>
          <input type="file" id="approvalAttachFile" multiple accept=".pdf,.png,.jpg,.jpeg,.webp,.gif,.docx,.xlsx,application/pdf,image/*" class="input" />
        </label>
        <div class="toolbar" style="margin-top:8px">
          <button type="button" class="btn btn-secondary btn-sm" onclick="uploadApprovalAttachment('${myTask.id}')">Загрузить файл</button>
          <span class="muted" style="font-size:12px">Можно сразу нажать «${isOfficeMgr ? "Подтвердить скан" : "Согласовать"}» — выбранный файл загрузится сам</span>
        </div>
        ${approvalAttachmentsListHtml(myTask)}` : ""}
        <label class="field" style="margin-top:10px"><span>Комментарий <span class="muted">(${isOfficeMgr ? "обязателен при «Не согласовано»" : "обязателен при отклонении и доработке"})</span></span>
          <input id="approvalComment" class="input" placeholder="${isOfficeMgr ? "Кто не согласовал и почему" : "Что исправить / причина отклонения"}" />
        </label>
        ${isTechDir ? `<label class="field" style="margin-top:10px"><span>${doc.buyer_sets_prices ? "Ответственный закупщик" : "Ответственный закупщик / логист"}</span>
          <select id="approvalNextAssignee" class="select" required>
            <option value="">${doc.buyer_sets_prices ? "Выберите из отдела Закуп" : "Выберите из Закупа или Логистики"}</option>
            ${(doc.buyer_sets_prices
              ? buyerOptsProc.map(m => `<option value="${m.id}">${esc(prManagerOptionLabel(m))}</option>`).join("")
              : buyerOptions) || `<option value="" disabled>Нет подходящих сотрудников</option>`}
          </select>
        </label>
        <label class="field" style="margin-top:10px"><span>Срочность PR</span>
          <select id="approvalUrgency" class="select" required>
            <option value="">Выберите срочность</option>
            <option value="3">Срочно · 3 дня</option>
            <option value="7">7 дней</option>
            <option value="14">14 дней</option>
            <option value="30">30 дней</option>
          </select>
        </label>` : ""}
        <div class="toolbar" style="margin-top:12px;gap:8px;flex-wrap:wrap">
          <button type="button" class="btn btn-primary" onclick="decideApprovalTask('${myTask.id}', 'approved')">${isOfficeMgr ? "Подтвердить скан" : isTechDir && doc.buyer_sets_prices ? "Назначить закупщика" : "Согласовать"}</button>
          ${isOfficeMgr
            ? `<button type="button" class="btn btn-danger" onclick="decideApprovalTask('${myTask.id}', 'rejected')">Не согласовано</button>`
            : `${isTechDir && doc.buyer_sets_prices ? "" : `<button type="button" class="btn btn-secondary" onclick="decideApprovalTask('${myTask.id}', 'revision')">Доработать</button>`}
          <button type="button" class="btn btn-danger" onclick="decideApprovalTask('${myTask.id}', 'rejected')">Отклонить</button>`}
        </div>
      </div>`;
    }
  } else if (myTask?.can_assign) {
    const assignPool = myTask.step_key === "procurement" ? (buyers || []) : (managers || []);
    actionHtml = `<div class="card approval-action-card" style="margin-top:12px">
      <h3 class="card-title">Назначить: ${esc(myTask.title)}</h3>
      <select id="approvalAssignUser" class="select">
        <option value="">Выберите сотрудника</option>
        ${assignPool.map(m => `<option value="${m.id}">${esc(prManagerOptionLabel(m))}</option>`).join("")}
      </select>
      <div class="toolbar" style="margin-top:12px">
        <button type="button" class="btn btn-primary" onclick="assignApprovalTask('${myTask.id}')">Назначить</button>
      </div>
    </div>`;
  }
  const timeline = tasks.length ? `<div class="approval-timeline">${tasks.map(t => {
    const person = t.assignee?.short_name || t.assignee?.display_name || "не назначен";
    const signed = t.status === "approved" || t.decision === "approved";
    const resetBtn = t.can_admin_reset && t.id
      ? `<div style="margin-top:6px"><button type="button" class="btn btn-link btn-sm" onclick="adminResetSignature('pr','${esc(t.id)}','${esc(t.title)}')">Снять подпись</button></div>`
      : "";
    return `
    <div class="approval-step approval-step-${esc(t.status)}">
      <div class="approval-step-title">${esc(t.title)}</div>
      <div class="muted">${sigMarkHtml(person, signed)} · ${esc(approvalTaskStatusLabel(t.status))}</div>
      ${approvalStepDateHtml(t)}
      ${t.comment && (t.decision === "rejected" || t.decision === "revision" || t.status === "revision" || (t.status === "pending" && t.comment))
        ? `<div class="approval-step-comment" style="margin-top:4px;font-size:12px"><strong>${t.decision === "rejected" ? "Причина отклонения" : "Что доработать"}:</strong> ${esc(t.comment)}</div>`
        : ""}
      ${(t.attachments && t.attachments.length) ? `<div class="muted">Файлы: ${t.attachments.map(a => fileActionLinks(a.url, a.name, a.name)).join(", ")}</div>` : ""}
      ${resetBtn}
    </div>`;
  }).join("")}</div>` : `<p class="muted">Маршрут ещё не запущен.</p>`;
  const urgencyLine = doc.urgency_label
    ? `<div class="muted" style="margin-top:4px">Срочность: <strong>${esc(doc.urgency_label)}</strong>${doc.due_date ? ` · срок: ${formatDocDate(doc.due_date)}` : ""}</div>`
    : "";
  return `<div class="card" style="padding:20px">
    <h3 class="card-title">Цепочка согласования ${appr ? `· ${esc(({ in_progress: "в процессе", approved: "завершено", rejected: "отклонено", revision: "на доработке" })[appr.status] || appr.status)}` : ""}</h3>
    <p class="muted" style="margin-top:4px">«Доработать» — инициатор правит документ; уже согласованные шаги не пересогласовывают. После правок снова решает тот, кто запросил доработку.</p>
    <div class="muted" style="margin-top:6px">${esc(stageLabel)}</div>
    ${urgencyLine}
    ${timeline}
    ${formRevisionsHtml(appr?.revisions)}
    ${actionHtml}
  </div>`;
}

function paymentStatusBadge(status) {
  return status === "paid"
    ? `<span class="pill pill-ok">Оплачено (скан прикреплён)</span>`
    : `<span class="pill pill-warn">Ждёт файл оплаты</span>`;
}

function paymentFileLink(file, label) {
  if (!file) return `<span class="muted">${esc(label)}: —</span>`;
  return `<span>${esc(label)}: ${fileActionLinks(file.url, file.name, file.name)}</span>`;
}
function paymentFileList(files, label) {
  if (!files || !files.length) return `<span class="muted">${esc(label)}: —</span>`;
  return `<span>${esc(label)}: ${files.map(f => fileActionLinks(f.url, f.name, f.name)).join(", ")}</span>`;
}

function prPaymentCardHtml(p, opts) {
  const showPr = opts && opts.showPr;
  const lines = (p.lines || []).map(l => `<li>${esc(l.item_name)} — ${esc(l.quantity || "")} ${esc(l.unit || "")}${l.procurement_comment ? ` <span class="muted">(${esc(l.procurement_comment)})</span>` : ""}</li>`).join("");
  const receiptAction = p.can_attach_receipt ? `
    <div class="toolbar" style="margin-top:8px;gap:8px;align-items:center;flex-wrap:wrap">
      <input type="file" id="receiptFile-${p.id}" multiple accept=".pdf,.png,.jpg,.jpeg,.webp,.gif,.docx,.xlsx,application/pdf,image/*" class="input" style="max-width:280px" />
      <button type="button" class="btn btn-primary btn-sm" onclick="attachPaymentReceipt('${p.id}')">Прикрепить скан оплаты</button>
      <span class="muted" style="font-size:12px">Можно несколько файлов</span>
    </div>` : "";
  return `<div class="card" style="padding:14px;margin-top:10px">
    <div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap">
      <div>${showPr && p.pr_number ? `<strong><a href="#" onclick="event.preventDefault();navigate('#pr/${p.requisition_id}')">${esc(p.pr_number)}</a></strong> · ` : ""}${paymentStatusBadge(p.status)}</div>
      <div class="muted">${p.created_by?.short_name ? esc(p.created_by.short_name) : ""}${p.created_at ? ` · ${formatNotifDate(p.created_at)}` : ""}</div>
    </div>
    ${p.partner_name ? `<div class="muted" style="margin-top:6px">Партнер: <strong>${esc(p.partner_name)}</strong></div>` : ""}
    ${lines ? `<ul style="margin:8px 0 0;padding-left:18px">${lines}</ul>` : ""}
    ${p.comment ? `<div class="muted" style="margin-top:6px">Комментарий: ${esc(p.comment)}</div>` : ""}
    <div style="margin-top:8px;display:flex;flex-direction:column;gap:4px;font-size:13px">
      ${paymentFileList(p.payment_files || (p.payment_file ? [p.payment_file] : []), "Платёжка")}
      ${paymentFileList(p.contract_files || (p.contract_file ? [p.contract_file] : []), "Договор")}
      ${paymentFileList(p.receipt_files || (p.receipt_file ? [p.receipt_file] : []), "Скан оплаты")}
    </div>
    ${receiptAction}
  </div>`;
}

async function loadPrPayments(prId) {
  const payEl = document.getElementById("prPhasePayment");
  const logEl = document.getElementById("prPhaseLogistics");
  const legacy = document.getElementById("prPaymentsBlock");
  try {
    await loadPartnerOptions();
    const [data, kp] = await Promise.all([
      api(`/api/pr/${prId}/payments`),
      api(`/api/pr/${prId}/kp-offers`).catch(() => null),
    ]);
    window._prPaymentsData = data;
    window._prKpData = kp;
    if (window._pageAiData?.kind === "pr") {
      window._pageAiData = {
        ...window._pageAiData,
        payments: data,
        kp_offers: kp,
        pr: window._prViewDoc || window._pageAiData.pr,
      };
    }
    const reqNo = {
      pr_id: data.pr_id,
      pr_number: data.pr_number || (window._prViewDoc && window._prViewDoc.display_number) || "",
      request_no: data.request_no || (kp && kp.request_no) || "",
      cost_code: data.cost_code || (window._prViewDoc && window._prViewDoc.cost_code) || "",
      cost_code_title: data.cost_code_title || (window._prViewDoc && window._prViewDoc.cost_code_title) || "",
      can_set_request_no: false,
    };
    if (payEl) {
      const phases = prPhaseState(window._prViewDoc || {
        status: data.pr_status,
        lines: data.lines,
        request_no: data.request_no,
        display_number: data.pr_number,
        cost_code: data.cost_code,
        cost_code_title: data.cost_code_title,
      }, data);
      window._prPhases = phases;
      payEl.innerHTML = prPaymentPipelineHtml(phases, reqNo, kp, data)
        + prRequestNoBlockHtml(reqNo)
        + (kp ? prKpPhaseHtml(kp) : "")
        + prPaymentPhaseHtml(data);
    }
    if (logEl) logEl.innerHTML = prLogisticsPhaseHtml(data);
    if (legacy && !payEl) {
      const phases = prPhaseState(window._prViewDoc || { status: data.pr_status, lines: data.lines }, data);
      legacy.innerHTML = prPaymentPipelineHtml(phases, reqNo, kp, data)
        + prRequestNoBlockHtml(reqNo)
        + (kp ? prKpPhaseHtml(kp) : "")
        + prPaymentsHtml(data);
    }
    if (window._prViewDoc) refreshPrPhasesStrip(window._prViewDoc, data);
  } catch (e) {
    if (payEl) payEl.innerHTML = `<div class="card" style="padding:16px"><p class="muted">${esc(e.message || "Не удалось загрузить оплату")}</p></div>`;
    if (logEl) logEl.innerHTML = "";
    if (legacy && !payEl) legacy.innerHTML = "";
  }
}

function kpStatusBadge(status) {
  if (status === "approved") return `<span class="pill pill-ok">ТС согласована</span>`;
  if (status === "pending") return `<span class="pill pill-warn">ТС на согласовании</span>`;
  if (status === "rejected") return `<span class="pill pill-danger">ТС отклонена</span>`;
  if (status === "skipped") return `<span class="pill pill-ok">Без ТС</span>`;
  return `<span class="pill pill-muted">ТС нет</span>`;
}

function prRequestNoBlockHtml(data) {
  // Номер PR и Cost Code на этапе оплаты не показываем — они уже в шапке страницы.
  return "";
}

async function savePrRequestNo(prId) {
  const raw = document.getElementById("prRequestNoInput")?.value.trim() || "";
  if (!raw) return toast("Укажите номер запроса", "error");
  try {
    await api(`/api/pr/${prId}/request-no`, {
      method: "PATCH",
      body: JSON.stringify({ request_no: raw }),
    });
    toast("Номер запроса сохранён", "ok");
    await loadPrPayments(prId);
    if (window._prViewDoc) {
      window._prViewDoc.request_no = raw;
      window._prViewDoc.can_set_request_no = true;
    }
  } catch (e) {
    toast(e.message || "Не удалось сохранить номер", "error");
  }
}

function prKpPhaseHtml(data) {
  if (!data) return "";
  if (data.pr_status !== "approved" && data.pr_status !== "closed" && data.pr_status !== "in_approval") {
    return "";
  }
  window._kpPendingFiles = [];
  const offers = data.offers || [];
  const lines = data.lines || [];
  const sendBlock = data.can_send ? `
    <div class="card" style="padding:16px;margin-bottom:12px">
      <h3 class="card-title">ТС</h3>
      <p class="muted" style="margin-bottom:10px">Техспецификация: выберите позиции, укажите срок (раб. дни) и приложите файл — либо отметьте «Без ТС», тогда позиция сразу пойдёт на оплату.</p>
      <div class="toolbar" style="margin-bottom:8px">
        <button type="button" class="btn btn-secondary btn-sm" onclick="setAllKpLineChecks(true)">Отметить все</button>
      </div>
      <div class="table-wrap"><table class="table">
        <thead><tr>
          <th style="width:36px"></th><th style="width:36px">№</th><th>Товар</th>
          <th style="width:88px" title="Без техспецификации">Без ТС</th>
          <th style="width:120px">Срок, дн.</th><th style="width:140px">Статус</th>
        </tr></thead>
        <tbody>${lines.map((l, i) => {
          const can = !!l.can_send_kp && (l.kp_status === "none" || l.kp_status === "rejected");
          const canSkip = !!l.can_skip_kp;
          const canUnskip = !!l.can_unskip_kp;
          const days = l.delivery_days_after_payment != null ? l.delivery_days_after_payment : "";
          const skipChecked = l.kp_status === "skipped";
          const skipDisabled = !(canSkip || canUnskip);
          return `<tr data-kp-line="${l.id}" class="${can ? "" : "row-muted"}">
            <td>${can ? `<input type="checkbox" class="kp-line-check" onchange="toggleKpDeliveryInput(this)" />` : ""}</td>
            <td>${i + 1}</td>
            <td><strong>${esc(l.item_name)}</strong>${l.specification ? `<div class="muted">${esc(l.specification)}</div>` : ""}</td>
            <td><label class="muted" style="display:flex;align-items:center;gap:6px;margin:0;white-space:nowrap">
              <input type="checkbox" ${skipChecked ? "checked" : ""} ${skipDisabled ? "disabled" : ""}
                onchange="togglePrKpSkip('${data.pr_id}','${l.id}', this.checked)" />
            </label></td>
            <td>${can
              ? `<input type="number" class="input kp-delivery-days" min="1" max="365" placeholder="дни"
                  value="${esc(String(days))}" disabled title="Срок после оплаты" style="width:90px" />`
              : (days !== "" ? `<span class="muted">${esc(String(days))}</span>` : "—")}</td>
            <td>${kpStatusBadge(l.kp_status || "none")}</td>
          </tr>`;
        }).join("")}</tbody>
      </table></div>
      <div class="pr-kp-form" style="margin-top:12px;display:grid;gap:8px">
        <select id="kpOfferPartner" class="select" aria-label="Партнер">${partnerSelectOptions("")}</select>
        <input id="kpOfferUrl" class="input" type="text" placeholder="Ссылка на ТС (необязательно)" />
        <div class="pr-pending-files">
          <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
            <label class="btn btn-secondary btn-sm" style="cursor:pointer;margin:0">
              Добавить файлы
              <input id="kpOfferFiles" type="file" multiple hidden
                accept=".pdf,.png,.jpg,.jpeg,.webp,.gif,.docx,.xlsx,application/pdf,image/*"
                onchange="onKpFilesSelected(this)" />
            </label>
            <button type="button" class="btn btn-link btn-sm" id="kpFilesClearBtn" hidden onclick="clearKpPendingFiles()">Очистить</button>
          </div>
          <div id="kpFilesPreview" class="chat-attach-preview" style="margin-top:8px"></div>
        </div>
        <textarea id="kpOfferComment" class="input" rows="2" placeholder="Комментарий инициатору (необязательно)" maxlength="2000"></textarea>
      </div>
      <div class="toolbar" style="margin-top:10px">
        <button type="button" class="btn btn-primary" onclick="submitPrKpOffer('${data.pr_id}')">Отправить ТС</button>
      </div>
    </div>` : `<div class="card" style="padding:16px;margin-bottom:12px"><h3 class="card-title">ТС</h3>
      <div class="table-wrap"><table class="table">
        <thead><tr><th style="width:36px">№</th><th>Товар</th><th style="width:100px">Срок</th><th style="width:140px">Статус</th></tr></thead>
        <tbody>${lines.map((l, i) => `<tr>
          <td>${i + 1}</td>
          <td><strong>${esc(l.item_name)}</strong></td>
          <td>${l.delivery_days_after_payment != null ? `${esc(String(l.delivery_days_after_payment))} дн.` : "—"}</td>
          <td>${kpStatusBadge(l.kp_status || "none")}</td>
        </tr>`).join("")}</tbody>
      </table></div></div>`;

  const pendingOffers = offers.filter((o) => o.status === "sent" || o.status === "pending" || o.can_decide);
  const pastOffers = offers.filter((o) => !pendingOffers.includes(o) && o.status !== "cancelled");
  const offerCards = offers.length ? `
    <div class="card" style="padding:16px;margin-bottom:12px">
      ${pendingOffers.length ? `<h3 class="card-title">Ждёт решения</h3>` : ""}
      ${pendingOffers.map(o => {
        const files = (o.attachments || []).map(a => fileActionLinks(a.url, a.name, a.name)).join(", ");
        const decide = o.can_decide ? `
          <div class="toolbar" style="margin-top:8px;gap:8px;flex-wrap:wrap">
            <input id="kpDecideComment-${o.id}" class="input" style="flex:1;min-width:160px" placeholder="Комментарий при отклонении" />
            <button type="button" class="btn btn-primary btn-sm" onclick="decidePrKpOffer('${data.pr_id}','${o.id}','approved')">Согласовать</button>
            <button type="button" class="btn btn-danger btn-sm" onclick="decidePrKpOffer('${data.pr_id}','${o.id}','rejected')">Отклонить</button>
          </div>` : "";
        const cancel = (o.can_cancel || (data.can_send && (o.status === "sent" || o.status === "pending"))) ? `
          <div class="toolbar" style="margin-top:8px">
            <button type="button" class="btn btn-danger btn-sm" onclick="cancelPrKpOffer('${data.pr_id}','${o.id}')">Отменить эту ТС</button>
          </div>` : "";
        return `<div style="padding:10px 0;border-top:1px solid var(--border)">
          <div><span class="pill pill-warn">Ожидает</span>
            <span class="muted" style="margin-left:8px">${formatNotifDate(o.created_at)} · ${esc(o.created_by?.short_name || o.created_by?.display_name || "—")}</span></div>
          <div class="muted" style="margin-top:4px">${(o.lines || []).map(l => esc(l.item_name)).join(", ") || "—"}</div>
          ${o.kp_url ? `<div style="margin-top:4px"><a href="${esc(o.kp_url)}" target="_blank" rel="noopener">${esc(o.kp_url)}</a></div>` : ""}
          ${files ? `<div class="muted" style="margin-top:4px">${files}</div>` : ""}
          ${o.comment ? `<div class="muted" style="margin-top:4px">${esc(o.comment)}</div>` : ""}
          ${decide}${cancel}
        </div>`;
      }).join("")}
      ${pastOffers.length ? `<details style="margin-top:${pendingOffers.length ? "12" : "0"}px"><summary class="muted" style="cursor:pointer">История (${pastOffers.length})</summary>
      ${pastOffers.map(o => {
        const statusPill = o.status === "approved" ? "pill-ok" : (o.status === "rejected" || o.status === "cancelled") ? "pill-danger" : "pill-warn";
        const statusLabel = o.status === "approved" ? "Согласовано" : o.status === "rejected" ? "Отклонено" : o.status === "cancelled" ? "Отменено" : "Ожидает";
        const files = (o.attachments || []).map(a => fileActionLinks(a.url, a.name, a.name)).join(", ");
        return `<div style="padding:8px 0;border-top:1px solid var(--border)">
          <div><span class="pill ${statusPill}">${statusLabel}</span>
            <span class="muted" style="margin-left:8px">${formatNotifDate(o.created_at)}</span></div>
          <div class="muted" style="margin-top:4px">${(o.lines || []).map(l => esc(l.item_name)).join(", ") || "—"}</div>
          ${files ? `<div class="muted" style="margin-top:4px">${files}</div>` : ""}
          ${o.decision_comment ? `<div class="muted" style="margin-top:4px">${esc(o.decision_comment)}</div>` : ""}
          ${o.can_cancel ? `<div class="toolbar" style="margin-top:8px"><button type="button" class="btn btn-secondary btn-sm" onclick="cancelPrKpOffer('${data.pr_id}','${o.id}')">Отменить и заменить</button></div>` : ""}
        </div>`;
      }).join("")}</details>` : ""}
    </div>` : "";

  return sendBlock + offerCards;
}

function toggleKpDeliveryInput(cb) {
  const input = cb.closest("tr")?.querySelector(".kp-delivery-days");
  if (!input) return;
  input.disabled = !cb.checked;
  if (cb.checked) input.focus();
}

function setAllKpLineChecks(checked) {
  document.querySelectorAll("tr[data-kp-line] .kp-line-check").forEach((cb) => {
    cb.checked = !!checked;
    toggleKpDeliveryInput(cb);
  });
}

function setAllPayLineChecks(checked) {
  document.querySelectorAll("tr[data-pay-line] .pay-line-check").forEach((cb) => {
    cb.checked = !!checked;
  });
}

function setAllReviewDecisions(value) {
  document.querySelectorAll("tr[data-review-line]").forEach((row) => {
    row.setAttribute("data-decision", value);
    row.querySelectorAll("button[data-rev]").forEach((btn) => {
      const v = btn.getAttribute("data-rev");
      const active = v === value;
      btn.classList.toggle("btn-primary", v === "ok" && active);
      btn.classList.toggle("btn-danger", v === "reject" && active);
      btn.classList.toggle("btn-secondary", !active);
    });
  });
}

function onKpFilesSelected(input) {
  const picked = [...(input.files || [])];
  input.value = "";
  if (!picked.length) return;
  const cur = window._kpPendingFiles || [];
  const next = [...cur, ...picked].slice(0, 20);
  if (cur.length + picked.length > 20) toast("Не больше 20 файлов за раз", "error");
  window._kpPendingFiles = next;
  renderKpFilesPreview();
}

function removeKpPendingFile(idx) {
  const files = window._kpPendingFiles || [];
  files.splice(idx, 1);
  window._kpPendingFiles = files;
  renderKpFilesPreview();
}

function clearKpPendingFiles() {
  window._kpPendingFiles = [];
  renderKpFilesPreview();
}

function renderKpFilesPreview() {
  const el = document.getElementById("kpFilesPreview");
  const clearBtn = document.getElementById("kpFilesClearBtn");
  if (!el) return;
  const files = window._kpPendingFiles || [];
  if (clearBtn) clearBtn.hidden = !files.length;
  if (!files.length) {
    el.innerHTML = "";
    return;
  }
  el.innerHTML = files.map((f, i) =>
    `<span class="chat-attach-chip" title="${esc(f.name)}">${esc(f.name)}`
    + `<span class="muted" style="margin-left:4px">${formatFileSize(f.size || 0)}</span>`
    + `<button type="button" class="chat-attach-remove" title="Убрать" onclick="removeKpPendingFile(${i})">×</button></span>`
  ).join("");
}

async function submitPrKpOffer(prId) {
  const rows = [...document.querySelectorAll("tr[data-kp-line]")].filter(tr => tr.querySelector(".kp-line-check:checked"));
  if (!rows.length) return toast("Выберите позиции для ТС", "error");
  const ids = [];
  const daysMap = {};
  for (const tr of rows) {
    const id = tr.getAttribute("data-kp-line");
    const daysRaw = tr.querySelector(".kp-delivery-days")?.value.trim();
    const days = parseInt(daysRaw, 10);
    if (!daysRaw || !Number.isFinite(days) || days < 1 || days > 365) {
      return toast("У каждой выбранной позиции укажите срок доставки после оплаты (1–365 раб. дней)", "error");
    }
    ids.push(id);
    daysMap[id] = days;
  }
  const url = document.getElementById("kpOfferUrl")?.value.trim() || "";
  const comment = document.getElementById("kpOfferComment")?.value.trim() || "";
  const files = [...(window._kpPendingFiles || [])];
  if (!url && !files.length && !comment) {
    return toast("Укажите ссылку, прикрепите файл или напишите комментарий", "error");
  }
  const fd = new FormData();
  fd.append("line_ids", ids.join(","));
  fd.append("partner_id", document.getElementById("kpOfferPartner")?.value || "");
  fd.append("delivery_days_json", JSON.stringify(daysMap));
  fd.append("kp_url", url);
  fd.append("comment", comment);
  files.forEach(f => fd.append("files", f));
  try {
    await uploadWithProgress(`/api/pr/${prId}/kp-offers`, fd);
    toast("ТС отправлена инициатору", "success");
    window._kpPendingFiles = [];
    loadPrPayments(prId);
  } catch (e) {
    toast(e.message || "Не удалось отправить ТС", "error");
  }
}

async function togglePrKpSkip(prId, lineId, skip) {
  try {
    await api(`/api/pr/${prId}/kp-skip`, {
      method: "POST",
      body: JSON.stringify({ line_id: lineId, skip: !!skip }),
    });
    toast(skip ? "Позиция без ТС — можно оплачивать" : "Отметка «Без ТС» снята", "success");
    loadPrPayments(prId);
  } catch (e) {
    toast(e.message || "Не удалось изменить отметку", "error");
    loadPrPayments(prId);
  }
}

async function cancelPrKpOffer(prId, offerId) {
  if (!(await confirmModal("Отменить эту ТС? Позиции снова можно отправить или отметить «Без ТС»."))) return;
  try {
    await api(`/api/pr/${prId}/kp-offers/${offerId}/cancel`, { method: "POST", body: JSON.stringify({}) });
    toast("ТС отменена", "success");
    loadPrPayments(prId);
  } catch (e) {
    toast(e.message || "Не удалось отменить ТС", "error");
  }
}

async function decidePrKpOffer(prId, offerId, decision) {
  const comment = document.getElementById(`kpDecideComment-${offerId}`)?.value.trim() || "";
  if (decision === "rejected" && !comment) return toast("Укажите причину отклонения ТС", "error");
  try {
    await api(`/api/pr/${prId}/kp-offers/${offerId}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision, comment }),
    });
    toast(decision === "approved" ? "ТС согласована — можно оплачивать эти позиции" : "ТС отклонена", decision === "approved" ? "success" : "info");
    loadPrPayments(prId);
  } catch (e) {
    toast(e.message || "Не удалось решить по ТС", "error");
  }
}

function prParseQty(raw) {
  const n = parseFloat(String(raw || "0").replace(",", "."));
  return Number.isFinite(n) ? n : 0;
}

function linePaymentStatusBadge(status, qty) {
  if (status === "paid") return `<span class="pill pill-ok">Оплачено</span>`;
  if (status === "partial") {
    const label = qty ? `Частично ${qty.paid}/${qty.ordered}` : "Частично";
    return `<span class="pill pill-warn">${esc(label)}</span>`;
  }
  if (status === "sent") return `<span class="pill pill-warn">Ждёт файл оплаты</span>`;
  return `<span class="pill pill-muted">Не оплачено</span>`;
}

function prPaymentPhaseHtml(data) {
  if (!data) return "";
  if (data.pr_status !== "approved" && data.pr_status !== "closed") {
    return `<div class="card" style="padding:16px"><p class="muted">Сначала завершите этап 1 (согласование). Потом здесь: ТС → файл оплаты → логистика.</p></div>`;
  }
  const s = data.summary || {};
  const closedUnpaid = prParseQty(data.close_unpaid_units || "0");
  const closedBanner = data.pr_status === "closed"
    ? `<div class="card" style="margin-bottom:12px;padding:14px;border-left:4px solid #1f7a3f">
        <strong>PR закрыта.</strong> <span class="muted">Оплаченный объём на складе.${
          closedUnpaid > 0 ? ` Остаток ${esc(data.close_unpaid_units)} ед. закупать не стали.` : ""
        }</span></div>`
    : "";
  const doneBanner = (s.total > 0 && s.paid === s.total && s.open === 0 && s.sent === 0 && data.pr_status !== "closed")
    ? `<div class="card" style="margin-bottom:12px;padding:14px;border-left:4px solid #1f7a3f">
        <strong>Оплата завершена.</strong> <span class="muted">Все позиции оплачены — смотрите этап 3 «Доставка на склад».</span></div>`
    : "";
  const partialBanner = ((s.partial > 0 || (s.units_paid && s.units_ordered && s.units_paid !== s.units_ordered)) && data.pr_status !== "closed")
    ? `<div class="card" style="margin-bottom:12px;padding:12px;border-left:4px solid #c9851a">
        <strong>Частичная оплата</strong>
        <span class="muted"> — оплачено ${esc(s.units_paid || s.paid)} из ${esc(s.units_ordered || s.total)}${s.partial ? ` · позиций частично: ${s.partial}` : ""}</span></div>`
    : "";
  const summaryLine = `<div class="pr-pay-stats">
    <div><span class="muted">Без платёжки</span><strong>${s.open ?? "—"}</strong></div>
    <div><span class="muted">Ждут файл</span><strong>${s.sent ?? "—"}</strong></div>
    <div><span class="muted">Оплачено</span><strong>${s.paid ?? "—"}</strong></div>
  </div>`;
  const manageBlock = data.can_manage && data.pr_status !== "closed" ? `
    <div class="card" style="padding:16px">
      <h3 class="card-title">Оплата</h3>
      ${summaryLine}
      <p class="muted" style="margin-bottom:10px">Только с согласованной ТС или отметкой «Без ТС». Можно оплатить часть количества — остаток останется к оплате.</p>
      <div class="toolbar" style="margin-bottom:8px">
        <button type="button" class="btn btn-secondary btn-sm" onclick="setAllPayLineChecks(true)">Отметить все</button>
      </div>
      <div class="table-wrap"><table class="table">
        <thead><tr><th style="width:36px"></th><th style="width:36px">№</th><th>Наименование</th><th style="width:110px">Кол-во</th><th style="width:140px">ТС</th><th style="width:150px">Оплата</th></tr></thead>
        <tbody>${(data.lines || []).map((l, i) => {
          const can = !!l.can_select;
          const qtyNote = l.qty
            ? `<div class="muted" style="font-size:11px;margin-top:2px">оплачено ${esc(l.qty.paid)} / ${esc(l.qty.ordered)}${l.qty_remaining && prParseQty(l.qty_remaining) > 0 ? ` · к оплате ${esc(l.qty_remaining)}` : ""}</div>`
            : "";
          return `<tr data-pay-line="${l.id}" class="${can ? "" : "row-muted"}">
          <td>${can ? `<input type="checkbox" class="pay-line-check" />` : ""}</td>
          <td>${i + 1}</td>
          <td><strong>${esc(l.item_name)}</strong>${l.specification ? `<div class="muted">${esc(l.specification)}</div>` : ""}
            ${can ? `<input class="input pay-line-comment" style="margin-top:6px" value="${esc(l.procurement_comment || "")}" placeholder="Комментарий (необязательно)" maxlength="2000" />` : (l.procurement_comment ? `<div class="muted" style="margin-top:4px">${esc(l.procurement_comment)}</div>` : "")}
          </td>
          <td style="white-space:nowrap">${esc(l.quantity || "")} ${esc(l.unit || "")}${qtyNote}</td>
          <td>${kpStatusBadge(l.kp_status || "none")}</td>
          <td>${linePaymentStatusBadge(l.payment_status || "open", l.qty)}</td>
        </tr>`;
        }).join("")}</tbody>
      </table></div>
      <div class="toolbar" style="margin-top:10px;gap:8px">
        <button type="button" class="btn btn-secondary btn-sm" onclick="savePrProcurementComments('${data.pr_id}')">Сохранить комментарии</button>
        <button type="button" class="btn btn-primary" onclick="openCreatePaymentModal('${data.pr_id}')">Загрузить файл оплаты</button>
      </div>
    </div>` : `<div class="card" style="padding:16px"><h3 class="card-title">Оплата</h3>${summaryLine}</div>`;
  const list = (data.payments || []).length ? `
    <div class="card" style="padding:16px;margin-top:12px">
      <h3 class="card-title">Платёжки</h3>
      ${data.payments.map(p => prPaymentCardHtml(p, { showPr: false })).join("")}
    </div>` : "";
  return closedBanner + doneBanner + partialBanner + manageBlock + list;
}

function prLogisticsPhaseHtml(data) {
  if (!data) return "";
  if (data.pr_status !== "approved" && data.pr_status !== "closed") {
    return `<div class="card" style="padding:16px"><p class="muted">Этап 3 откроется после первого чека. Каждая оплаченная позиция появляется здесь сразу — не нужно ждать всю заявку.</p></div>`;
  }
  const s = data.summary || {};
  const rows = data.logistics_lines || (data.lines || []).filter(l => l.logistics);
  if (!rows.length && data.pr_status !== "closed") {
    return `<div class="card" style="padding:16px"><p class="muted">Пока нет оплаченных позиций. Как только закупщик загрузит файл оплаты — товар появится здесь. К оплате: <strong>${s.open ?? 0}</strong>.</p></div>`;
  }
  const html = prLogisticsHtml(data);
  const pendingNote = (s.paid < s.total && data.pr_status !== "closed")
    ? `<p class="muted" style="margin:0 0 10px">В логистике только оплаченные позиции (${s.paid ?? rows.length} из ${s.total}). Остальные ещё на этапе оплаты.</p>`
    : "";
  return pendingNote + (html || `<div class="card" style="padding:16px"><p class="muted">Нет позиций в логистике.</p></div>`);
}

function prPaymentsHtml(data) {
  return prPaymentPhaseHtml(data) + prLogisticsPhaseHtml(data);
}

function logisticsTimerHtml(log) {
  if (!log || !log.timer_active) {
    if (log?.due_date && log.status !== "in_transit") {
      return `<span class="muted">срок: ${esc(log.due_date)}</span>`;
    }
    return `<span class="muted">—</span>`;
  }
  const left = log.days_left;
  if (left == null) return `<span class="muted">—</span>`;
  if (left < 0) return `<span class="pill pill-danger">Просрочено ${Math.abs(left)} дн.</span>`;
  if (left === 0) return `<span class="pill pill-warn">Сегодня</span>`;
  return `<span class="pill pill-warn">Осталось ${left} раб. дн.</span><div class="muted" style="font-size:11px">до ${esc(log.due_date || "")}</div>`;
}

function logisticsCandidateOptions(candidates, selectedId) {
  const proc = (candidates || []).filter(u => u.is_procurement);
  const logi = (candidates || []).filter(u => u.is_logistics && !u.is_procurement);
  const opt = (u) =>
    `<option value="${u.id}"${u.id === selectedId ? " selected" : ""}>${esc(u.short_name || u.display_name)}${u.job_title ? ` · ${esc(u.job_title)}` : ""}</option>`;
  let html = `<option value="">— выберите —</option>`;
  if (proc.length) {
    html += `<optgroup label="Закуп">${proc.map(opt).join("")}</optgroup>`;
  }
  if (logi.length) {
    html += `<optgroup label="Логистика">${logi.map(opt).join("")}</optgroup>`;
  }
  if (!proc.length && !logi.length) {
    html += (candidates || []).map(opt).join("");
  }
  return html;
}

function logisticsAllowedStatuses(log, allStatuses) {
  const status = log?.status || "paid";
  // Логист до забора: paid / in_transit / cargo_pickup
  if (log?.can_edit && log?.assignee_id && ["paid", "in_transit"].includes(status)) {
    return (allStatuses || []).filter(s => ["paid", "in_transit", "cargo_pickup"].includes(s.value));
  }
  // Закупщик после забора
  if (log?.can_edit && ["cargo_pickup", "customs", "warehouse"].includes(status)) {
    return (allStatuses || []).filter(s => ["cargo_pickup", "customs", "warehouse"].includes(s.value));
  }
  return allStatuses || [];
}

function prLogisticsHtml(data) {
  const rows = data.logistics_lines || (data.lines || []).filter(l => l.logistics);
  if (!rows.length) return "";
  const candidates = data.logistics_candidates || [];
  const allStatuses = data.logistics_statuses || [
    { value: "paid", label: "Оплачено" },
    { value: "in_transit", label: "В пути" },
    { value: "cargo_pickup", label: "Забор груза" },
    { value: "customs", label: "Таможня" },
    { value: "warehouse", label: "Склад" },
  ];
  const anyEdit = rows.some(l => l.logistics?.can_edit);
  const body = rows.map((l, i) => {
    const log = l.logistics || {};
    const statuses = logisticsAllowedStatuses(log, allStatuses);
    const statusOpts = statuses.map(s =>
      `<option value="${s.value}"${log.status === s.value ? " selected" : ""}>${esc(s.label)}</option>`
    ).join("");
    const assigneeLabel = log.assignee
      ? esc(log.assignee.short_name || log.assignee.display_name || "")
      : (log.needs_assignee ? `<span class="pill pill-warn">нужен логист</span>` : `<span class="muted">—</span>`);

    let assigneeCell = `<td>${assigneeLabel}</td>`;
    if (log.can_assign) {
      assigneeCell = `<td>
        <select class="select logistics-assignee" style="min-width:180px">${logisticsCandidateOptions(candidates, log.assignee_id || "")}</select>
        <button type="button" class="btn btn-secondary btn-sm" style="margin-top:4px" onclick="savePrLogisticsAssignee('${data.pr_id}','${l.id}')">Назначить</button>
      </td>`;
    }

    if (!log.can_edit) {
      return `<tr${log.can_assign ? ` data-logistics-line="${l.id}"` : ""}>
        <td>${i + 1}</td>
        <td><strong>${esc(l.item_name)}</strong>${l.specification ? `<div class="muted">${esc(l.specification)}</div>` : ""}</td>
        <td style="white-space:nowrap">${esc(l.quantity || "")} ${esc(l.unit || "")}
          ${log.qty_breakdown ? `<div class="muted" style="font-size:11px;margin-top:2px">${esc(log.qty_breakdown)}</div>` : ""}
        </td>
        ${assigneeCell}
        <td>${esc(log.status_label || log.status || "—")}</td>
        <td>${logisticsTimerHtml(log)}${l.delivery_days_after_payment != null ? `<div class="muted" style="font-size:11px;margin-top:2px">Из ТС: ${esc(String(l.delivery_days_after_payment))} раб. дн. после оплаты</div>` : ""}</td>
        <td></td>
      </tr>`;
    }
    return `<tr data-logistics-line="${l.id}">
      <td>${i + 1}</td>
      <td><strong>${esc(l.item_name)}</strong>${l.specification ? `<div class="muted">${esc(l.specification)}</div>` : ""}</td>
      <td style="white-space:nowrap">${esc(l.quantity || "")} ${esc(l.unit || "")}</td>
      ${assigneeCell}
      <td><select class="select logistics-status" style="min-width:140px">${statusOpts}</select>
        ${log.qty_breakdown ? `<div class="muted" style="font-size:11px;margin-top:4px">${esc(log.qty_breakdown)}</div>` : ""}
      </td>
      <td>
        <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">
          <input type="number" class="input logistics-days" min="0" max="365" placeholder="раб. дни" style="width:90px"
            value="${log.eta_days != null ? esc(String(log.eta_days)) : (l.delivery_days_after_payment != null ? esc(String(l.delivery_days_after_payment)) : "")}"
            title="Через сколько рабочих дней должно прийти (из ТС: ${l.delivery_days_after_payment != null ? l.delivery_days_after_payment + ' раб. дн.' : 'не задан'})" />
          <span class="muted">или</span>
          <input type="date" class="input logistics-due" value="${esc(log.due_date || "")}" style="width:150px" title="Дата в календаре" />
        </div>
        <div style="margin-top:4px">${logisticsTimerHtml(log)}</div>
        <div class="muted" style="font-size:11px;margin-top:2px">
          ${l.delivery_days_after_payment != null ? `Из ТС: ${esc(String(l.delivery_days_after_payment))} раб. дн. после оплаты. ` : ""}
          Таймер стартует на «В пути» (срок из ТС подставится сам, если поле пустое).
        </div>
      </td>
      <td><button type="button" class="btn btn-secondary btn-sm" onclick="savePrLogisticsLine('${data.pr_id}','${l.id}')">Сохранить</button></td>
    </tr>`;
  }).join("");
  return `<div class="card" style="padding:16px;margin-top:0">
    <h3 class="card-title">Этап 3 · Доставка на склад</h3>
    <p class="muted" style="margin-bottom:10px">
      Количество задаётся один раз — при оплате. Дальше <strong>оплаченный объём едет по этапам целиком</strong>
      (оплатили 2 из 5 — по этапам идут эти 2). Закупщик назначает логиста до «Забор груза».
      PR закрывается сама, когда весь заказанный объём оплачен и доехал до склада;
      если остаток закупать не будут — закройте PR кнопкой ниже.
    </p>
    <div class="table-wrap"><table class="table">
      <thead><tr>
        <th style="width:36px">№</th><th>Товар</th><th style="width:90px">Кол-во</th>
        <th style="min-width:200px">Ответственный логист</th>
        <th style="width:160px">Статус</th><th>Срок / таймер</th>
        <th style="width:100px"></th>
      </tr></thead>
      <tbody>${body}</tbody>
    </table></div>
    ${anyEdit || data.can_close ? `<div class="toolbar" style="margin-top:10px">
      ${anyEdit ? `<button type="button" class="btn btn-primary btn-sm" onclick="savePrLogisticsAll('${data.pr_id}')">Сохранить все строки</button>` : ""}
      ${data.can_close ? `<button type="button" class="btn btn-secondary btn-sm" onclick="closePrManually('${data.pr_id}')">Закрыть PR</button>` : ""}
    </div>` : ""}
  </div>`;
}

async function closePrManually(prId) {
  const data = window._prPaymentsData;
  const unpaid = prParseQty(data?.close_unpaid_units || "0");
  const question = unpaid > 0
    ? `Весь оплаченный объём на складе, но не оплачено ещё ${data.close_unpaid_units} ед. Закрыть PR без остатка?`
    : "Закрыть PR? Все оплаченные позиции на складе.";
  if (!await confirmModal(question, "Закрытие PR")) return;
  try {
    await api(`/api/pr/${prId}/close`, { method: "POST", body: JSON.stringify({}) });
    toast("PR закрыта", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

function collectLogisticsItem(tr) {
  const daysRaw = tr.querySelector(".logistics-days")?.value.trim();
  const due = tr.querySelector(".logistics-due")?.value || null;
  const item = {
    line_id: tr.getAttribute("data-logistics-line"),
    status: tr.querySelector(".logistics-status")?.value || null,
  };
  if (daysRaw !== "" && daysRaw != null) item.working_days = parseInt(daysRaw, 10);
  else if (due) item.due_date = due;
  return item;
}

async function savePrLogisticsAssignee(prId, lineId) {
  const tr = document.querySelector(`tr[data-logistics-line="${lineId}"]`);
  const assigneeId = tr?.querySelector(".logistics-assignee")?.value || "";
  if (!assigneeId) return toast("Выберите ответственного по логистике", "error");
  try {
    await api(`/api/pr/${prId}/logistics-assignee`, {
      method: "POST",
      body: JSON.stringify({ items: [{ line_id: lineId, assignee_id: assigneeId }] }),
    });
    toast("Логист назначен", "success");
    loadPrPayments(prId);
  } catch (e) {
    toast(e.message, "error");
  }
}

async function savePrLogisticsLine(prId, lineId) {
  const tr = document.querySelector(`tr[data-logistics-line="${lineId}"]`);
  if (!tr) return;
  const item = collectLogisticsItem(tr);
  if (item.status === "in_transit" && item.working_days == null && !item.due_date) {
    const prev = window._prPaymentsData;
    const line = (prev?.logistics_lines || []).find(l => l.id === lineId);
    // Срок из КП подставится на бэке при переходе «В пути»
    if (!line?.logistics?.due_date && line?.delivery_days_after_payment == null && !line?.logistics?.delivery_days_after_payment) {
      return toast("Для статуса «В пути» укажите рабочие дни или дату (либо задайте срок в ТС)", "error");
    }
  }
  if (item.status && item.status !== "paid") {
    const prev = window._prPaymentsData;
    const line = (prev?.logistics_lines || []).find(l => l.id === lineId);
    if (line?.logistics?.needs_assignee) {
      return toast("Сначала назначьте ответственного по логистике", "error");
    }
  }
  try {
    const data = await api(`/api/pr/${prId}/logistics`, { method: "POST", body: JSON.stringify({ items: [item] }) });
    if (data?.pr_just_closed) {
      toast("Все позиции на складе — PR закрыта полностью", "success");
      renderRoute();
      return;
    }
    toast("Сохранено", "success");
    loadPrPayments(prId);
  } catch (e) {
    toast(e.message, "error");
  }
}

async function savePrLogisticsAll(prId) {
  const items = [...document.querySelectorAll("tr[data-logistics-line]")]
    .filter(tr => tr.querySelector(".logistics-status"))
    .map(collectLogisticsItem);
  if (!items.length) return;
  try {
    const data = await api(`/api/pr/${prId}/logistics`, { method: "POST", body: JSON.stringify({ items }) });
    if (data?.pr_just_closed) {
      toast("Все позиции на складе — PR закрыта полностью", "success");
      renderRoute();
      return;
    }
    toast("Логистика сохранена", "success");
    loadPrPayments(prId);
  } catch (e) {
    toast(e.message, "error");
  }
}

async function savePrProcurementComments(prId) {
  const items = [...document.querySelectorAll("tr[data-pay-line]")].map(tr => ({
    line_id: tr.getAttribute("data-pay-line"),
    comment: tr.querySelector(".pay-line-comment")?.value.trim() || "",
  }));
  try {
    await api(`/api/pr/${prId}/payment-comments`, { method: "POST", body: JSON.stringify({ items }) });
    toast("Комментарии сохранены", "success");
    loadPrPayments(prId);
  } catch (e) {
    toast(e.message, "error");
  }
}

function openCreatePaymentModal(prId) {
  const data = window._prPaymentsData;
  if (!data) return;
  const selected = [...document.querySelectorAll("tr[data-pay-line]")]
    .filter(tr => tr.querySelector(".pay-line-check")?.checked)
    .map(tr => tr.getAttribute("data-pay-line"))
    .filter(id => {
      const line = (data.lines || []).find(l => l.id === id);
      return line && line.can_select;
    });
  if (!selected.length) return toast("Отметьте позиции с остатком к оплате", "error");
  const byId = Object.fromEntries((data.lines || []).map(l => [l.id, l]));
  window._payCreateCtx = { prId, lineIds: selected };
  const rows = selected.map(id => {
    const l = byId[id] || {};
    const maxQty = l.qty_remaining || l.quantity || "1";
    return `<li style="margin-bottom:8px">
      <strong>${esc(l.item_name || "")}</strong>
      <div class="muted">заказано ${esc(l.qty?.ordered || l.quantity || "")} ${esc(l.unit || "")}${l.qty ? ` · уже оплачено ${esc(l.qty.paid)}` : ""}</div>
      <label class="field" style="margin-top:4px"><span>Кол-во в этой платёжке</span>
        <input type="number" class="input pay-modal-qty" data-line-id="${id}" min="0.01" step="any" max="${esc(String(maxQty))}" value="${esc(String(maxQty))}" style="width:120px" />
        <span class="muted">${esc(l.unit || "шт.")}</span>
      </label>
    </li>`;
  }).join("");
  const body = `
    <p class="muted" style="margin-bottom:8px">Укажите, сколько единиц входит в эту платёжку. Остаток можно оплатить позже отдельным файлом.</p>
    <ul style="margin:0 0 12px;padding-left:18px;list-style:none">${rows}</ul>
    <label class="field"><span>Партнер</span>
      <select id="payPartner" class="select">${partnerSelectOptions("")}</select>
    </label>
    <label class="field"><span>Файл оплаты от бухгалтерии (обязательно)</span>
      <input type="file" id="payFile" multiple accept=".pdf,.png,.jpg,.jpeg,.webp,.gif,.docx,.xlsx,application/pdf,image/*" class="input" />
    </label>
    <label class="field" style="margin-top:8px"><span>Договор (опционально)</span>
      <input type="file" id="payContract" multiple accept=".pdf,.png,.jpg,.jpeg,.webp,.gif,.docx,.xlsx,application/pdf,image/*" class="input" />
    </label>
    <label class="field" style="margin-top:8px"><span>Комментарий (опционально)</span>
      <input id="payComment" class="input" placeholder="Комментарий" maxlength="2000" />
    </label>`;
  const foot = `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
    <button type="button" class="btn btn-primary" onclick="submitCreatePayment('${prId}')">Загрузить и отметить оплаченным</button>`;
  openModal("Файл оплаты", body, foot);
}

async function submitCreatePayment(prId) {
  const ctx = window._payCreateCtx;
  if (!ctx || !ctx.lineIds.length) return;
  const paymentFiles = [...(document.getElementById("payFile")?.files || [])];
    if (!paymentFiles.length) return toast("Прикрепите файл оплаты от бухгалтерии", "error");
  const contractFiles = [...(document.getElementById("payContract")?.files || [])];
  const comment = document.getElementById("payComment")?.value.trim() || "";
  const lineQuantities = {};
  for (const id of ctx.lineIds) {
    const inp = document.querySelector(`.pay-modal-qty[data-line-id="${id}"]`);
    const val = inp?.value?.trim();
    if (!val || prParseQty(val) <= 0) return toast("Укажите количество в платёжке для каждой позиции", "error");
    lineQuantities[id] = val;
  }
  const fd = new FormData();
  fd.append("line_ids", ctx.lineIds.join(","));
  fd.append("line_quantities", JSON.stringify(lineQuantities));
  fd.append("partner_id", document.getElementById("payPartner")?.value || "");
  fd.append("comment", comment);
  paymentFiles.forEach(file => fd.append("payment_files", file));
  contractFiles.forEach(file => fd.append("contract_files", file));
  try {
    await uploadWithProgress(`/api/pr/${prId}/payments`, fd);
    closeModal();
    toast("Оплата подтверждена — позиции в доставке", "success");
    loadPrPayments(prId);
  } catch (e) {
    toast(e.message, "error");
  }
}

async function attachPaymentReceipt(paymentId) {
  const input = document.getElementById(`receiptFile-${paymentId}`);
  const files = [...(input?.files || [])];
  if (!files.length) return toast("Выберите файл(ы) скана оплаты", "error");
  const fd = new FormData();
  files.forEach(file => fd.append("receipt_files", file));
  try {
    await uploadWithProgress(`/api/pr/payments/${paymentId}/receipt`, fd);
    toast("Скан оплаты прикреплён", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function renderAccountingPayments() {
  document.getElementById("pageTitle").textContent = "Платежи";
  const filter = sessionStorage.getItem("accPayFilter") || "sent";
  const isOm = !!currentUser?.is_office_manager || ["management", "admin"].includes(currentUser?.role);
  try {
    const rows = await api(`/api/accounting/payments${filter ? `?status=${filter}` : ""}`);
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head"><div>
        <h1 class="page-title">Платежи</h1>
        <p class="page-subtitle muted">${isOm
          ? "Старые платёжки без файла оплаты: можно догрузить скан. Новые оплаты закрывает закупщик на карточке PR."
          : "Оплаты по PR. Новые файлы оплаты грузит закупщик на карточке PR."}</p>
      </div></div>
      <div class="tabs" style="margin-bottom:12px">
        ${[["sent", "Ждут файл"], ["paid", "Оплаченные"], ["", "Все"]].map(([k, l]) =>
          `<button type="button" class="tab${filter === k ? " active" : ""}" onclick="sessionStorage.setItem('accPayFilter','${k}');renderRoute()">${l}</button>`
        ).join("")}
      </div>
      ${rows.length ? rows.map(p => prPaymentCardHtml(p, { showPr: true })).join("") : `<div class="empty-state card"><p>Платёжек нет.</p></div>`}`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p></div>`;
    toast(e.message, "error");
  }
}

async function renderNcrBoard() {
  document.getElementById("pageTitle").textContent = "NCR";
  const canCreate = canCreateNcrClient();
  document.getElementById("headerActions").innerHTML = canCreate
    ? `<button type="button" class="btn btn-primary btn-sm" onclick="navigate('#ncr/new')">+ Новый NCR</button>`
    : "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    if (currentUser && (currentUser.can_ncr == null || currentUser.can_create_ncr == null)) {
      try {
        const me = await api("/api/auth/me");
        currentUser = { ...currentUser, ...me };
        renderNav();
      } catch { /* ignore */ }
    }
    const rows = await api("/api/ncr");
    document.getElementById("pageContent").innerHTML = `
      <p class="muted" style="margin:0 0 12px">Канбан протоколов о несоответствии: открытие → технологи → согласование/закрытие → закрытые.</p>
      ${rows.length
        ? stageKanbanHtml(rows, NCR_KANBAN_COLS, ncrInboxCard)
        : `<div class="empty-state"><p>Пока нет NCR</p>
           ${canCreate ? `<button type="button" class="btn btn-primary" onclick="navigate('#ncr/new')">Создать первый</button>` : ""}</div>`}`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML =
      `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p></div>`;
    toast(e.message, "error");
  }
}

function ncrYnField(name, label, value, { disabled = false } = {}) {
  const dis = disabled ? " disabled" : "";
  return `<label class="field"><span>${esc(label)}</span>
    <select class="select ncr-field" data-ncr="${name}"${dis}>
      <option value="">— выберите —</option>
      <option value="yes"${value === "yes" ? " selected" : ""}>Да / Yes</option>
      <option value="no"${value === "no" ? " selected" : ""}>Нет / No</option>
    </select>
  </label>`;
}

function ncrCollectFields(root = document) {
  const body = {};
  root.querySelectorAll("[data-ncr]").forEach((el) => {
    const key = el.getAttribute("data-ncr");
    if (!key) return;
    body[key] = el.type === "file" ? null : (el.value || "").trim();
  });
  return body;
}

async function renderNcrEditor(ncrId) {
  const isNew = !ncrId || ncrId === "new";
  document.getElementById("pageTitle").textContent = isNew ? "Новый NCR" : "NCR";
  document.getElementById("headerActions").innerHTML = "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const meta = await api("/api/ncr/meta");
    const doc = isNew ? null : await api(`/api/ncr/${ncrId}`);
    if (isNew && !meta.can_create) {
      document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">NCR могут создавать только сотрудники ОТК.</p>
        <button type="button" class="btn btn-secondary" onclick="navigate('#inbox')">← Назад</button></div>`;
      return;
    }
    if (isNew) return renderNcrCreateForm(meta);
    return renderNcrDetail(doc, meta);
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p></div>`;
    toast(e.message, "error");
  }
}

function renderNcrCreateForm(meta) {
  const yy = meta.year_yy || String(new Date().getFullYear()).slice(-2);
  const nextSuffix = meta.next_number_suffix || "";
  const me = currentUser || {};
  const stages = (meta.detection_stages || []).map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
  const closers = (meta.otk_candidates || []).map((u) =>
    `<option value="${u.id}"${u.id === me.id ? " selected" : ""}>${esc(u.short_name || u.display_name)}</option>`
  ).join("");
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">Отмена</button>
     <button type="button" class="btn btn-primary btn-sm" onclick="submitNcrCreate()">Отправить технологам</button>`;
  document.getElementById("pageContent").innerHTML = `
    <div class="card form-stack" id="ncrCreateForm" style="padding:16px;max-width:920px">
      <h3 class="card-title">Регистрация</h3>
      <div class="grid-2">
        <label class="field"><span>Наименование проекта</span>
          <input class="input ncr-field" data-ncr="project_name" required maxlength="256" /></label>
        <label class="field"><span>Номер NCR</span>
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
            <span class="muted">WT-NCR-${esc(yy)}-</span>
            <input class="input ncr-field" data-ncr="number_suffix" value="${esc(nextSuffix)}" placeholder="${esc(nextSuffix || "0001")}" required maxlength="32" style="max-width:140px" />
            ${meta.next_display_number ? `<span class="muted" style="font-size:12px">следующий из регистра</span>` : ""}
          </div>
        </label>
        <label class="field"><span>Название детали</span>
          <textarea class="input ncr-field input-autosize" data-ncr="product_name" rows="1" required maxlength="512"></textarea></label>
        <label class="field"><span>Номер детали</span>
          <input class="input ncr-field" data-ncr="part_number" required maxlength="256" /></label>
        <label class="field"><span>Серийный номер</span>
          <input class="input ncr-field" data-ncr="serial_number" maxlength="256" /></label>
        <label class="field"><span>Инициатор</span>
          <input class="input" value="${esc(me.display_name || "")}" disabled /></label>
        <label class="field"><span>Дата</span>
          <input class="input" value="${esc(new Date().toISOString().slice(0, 10))}" disabled /></label>
        <label class="field"><span>Подпись</span>
          <input class="input" value="${esc(me.short_name || me.display_name || "")}" disabled /></label>
        <label class="field"><span>Ответственный на закрытие (п.6)</span>
          <select class="select ncr-field" data-ncr="closer_id" required>
            <option value="">— выберите —</option>${closers}
          </select></label>
      </div>
      <label class="field"><span>Описание несоответствия</span>
        <textarea class="input ncr-field" data-ncr="description" rows="4" required></textarea></label>
      <label class="field"><span>Изображения (можно несколько)</span>
        <input type="file" id="ncrIllustration" accept="image/*" class="input" multiple /></label>

      <h3 class="card-title" style="margin-top:18px">4. Выявление</h3>
      <div class="grid-2">
        ${ncrYnField("similar_defect", "Аналогичный дефект на складе?")}
        <label class="field"><span>Количество</span>
          <input class="input ncr-field" data-ncr="similar_qty" maxlength="64" /></label>
        <label class="field"><span>Стадия выявления</span>
          <select class="select ncr-field" data-ncr="detection_stage" required>
            <option value="">— выберите —</option>${stages}
          </select></label>
        ${ncrYnField("has_tag", "Бирка / стикер о несоответствии?")}
        ${ncrYnField("quarantine", "Перемещены в изолированную зону?")}
        ${ncrYnField("supplier_issue", "Ответственность поставщика?")}
        <label class="field"><span>№ ЗВИ / CAR №</span>
          <input class="input ncr-field" data-ncr="car_number" maxlength="128" /></label>
      </div>
      <label class="field"><span>Примечания</span>
        <textarea class="input ncr-field" data-ncr="identification_remarks" rows="2"></textarea></label>

      <h3 class="card-title" style="margin-top:18px">4.1 Классификация причин</h3>
      <div class="grid-2">
        ${ncrYnField("cause_operator", "Ошибка оператора")}
        ${ncrYnField("cause_equipment", "Сбой оборудования")}
        ${ncrYnField("cause_drawing", "Ошибка в чертеже / BOM")}
        ${ncrYnField("cause_supplier", "Несоответствие от поставщика")}
        ${ncrYnField("cause_storage", "Ненадлежащее хранение")}
        ${ncrYnField("cause_other", "Другое")}
      </div>
      <label class="field"><span>Примечания</span>
        <textarea class="input ncr-field" data-ncr="cause_remarks" rows="2"></textarea></label>
    </div>`;
  bindAutosizeFields(document.getElementById("pageContent"));
}

async function submitNcrCreate() {
  const root = document.getElementById("ncrCreateForm");
  if (!root) return;
  const body = ncrCollectFields(root);
  const fd = new FormData();
  fd.append("payload", JSON.stringify(body));
  const files = document.getElementById("ncrIllustration")?.files;
  if (files?.length) {
    for (const file of files) fd.append("illustrations", file);
  }
  try {
    const saved = await api("/api/ncr", { method: "POST", body: fd });
    toast("NCR отправлен начальнику технологов", "success");
    navigate(`#ncr/${saved.id}`);
  } catch (e) {
    toast(e.message, "error");
  }
}

async function uploadNcrAttachments(ncrId, fileList) {
  const files = [...(fileList || [])].filter(Boolean);
  if (!files.length) return;
  try {
    for (const file of files) {
      const fd = new FormData();
      fd.append("file", file);
      await api(`/api/ncr/${ncrId}/attachments`, { method: "POST", body: fd });
    }
    toast(files.length > 1 ? `Добавлено фото: ${files.length}` : "Фото добавлено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function deleteNcrAttachment(ncrId, attId) {
  try {
    await api(`/api/ncr/${ncrId}/attachments/${attId}`, { method: "DELETE" });
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function renderNcrDetail(doc, meta) {
  window._pageAiData = { kind: "ncr", ncr: doc, meta: { can_create: meta?.can_create, detection_stages: meta?.detection_stages } };
  const editHeaderBtns = doc.can_edit_initiator
    ? `<button type="button" class="btn btn-secondary btn-sm" onclick="saveNcrInitiatorEdit('${doc.id}')">Сохранить</button>
       <button type="button" class="btn btn-primary btn-sm" onclick="saveNcrInitiatorEdit('${doc.id}', { resubmit: true })">Отправить технологам заново</button>`
    : "";
  document.getElementById("headerActions").innerHTML = `
    <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">← Дашборд</button>
    ${editHeaderBtns}
    <button type="button" class="btn btn-secondary btn-sm" onclick="downloadNcrDocx('${doc.id}')">Скачать Word</button>
    ${doc.can_delete ? adminDeleteFormBtn(doc, "ncr", "display_number") : ""}`;

  let actions = "";
  if (doc.can_assign) {
    const opts = (meta.tech_candidates || []).map((u) =>
      `<option value="${u.id}">${esc(u.short_name || u.display_name)}</option>`
    ).join("");
    actions += `<div class="card" style="padding:16px;margin-top:12px">
      <h3 class="card-title">Назначить технолога</h3>
      <div class="toolbar" style="gap:8px;flex-wrap:wrap">
        <select id="ncrTechAssignee" class="select" style="min-width:220px">
          <option value="">— выберите —</option>${opts}
        </select>
        <button type="button" class="btn btn-primary" onclick="assignNcrTech('${doc.id}')">Назначить</button>
      </div>
    </div>`;
  }

    if (doc.can_tech_edit) {
    actions += `<div class="card form-stack" id="ncrTechForm" style="padding:16px;margin-top:12px">
      <h3 class="card-title">5. Рассмотрение / работа технолога</h3>
      <p class="muted">Ответственный: ${esc(doc.tech_assignee?.display_name || "—")} · назначен: ${formatDocDate(doc.tech_assigned_at)} · подпись: ${sigMarkHtml(doc.tech_assignee?.short_name || "", !!(doc.tech_submitted_at || ["otk_close", "closed"].includes(doc.status)))}${doc.tech_submitted_at ? ` · сдан: ${formatDocDate(doc.tech_submitted_at)}` : ""}</p>
      <p class="muted">ПЗ и Rework могут идти параллельно — NCR не ждёт их закрытия. Ссылка на документ и № подставятся как сейчас.</p>
      <label class="field"><span>5.1 Анализ источника причин</span>
        <textarea class="input ncr-field" data-ncr="root_cause_analysis" rows="4">${esc(doc.root_cause_analysis || "")}</textarea></label>
      <label class="field"><span>5.2 Требуемые корректирующие действия</span>
        <textarea class="input ncr-field" data-ncr="corrective_requirements" rows="3">${esc(doc.corrective_requirements || "")}</textarea></label>
      <h4 style="margin:12px 0 6px">5.3 Решение / Disposition</h4>
      ${ncrDispositionBlock(doc, false)}
      <div class="toolbar" style="margin-top:12px;gap:8px;flex-wrap:wrap;align-items:center">
        <button type="button" class="btn btn-secondary" onclick="saveNcrTech('${doc.id}', false)">Сохранить</button>
        <button type="button" class="btn btn-primary" onclick="saveNcrTech('${doc.id}', true)">Отправить на согласование</button>
      </div>
    </div>`;
  } else if (["tech_work", "otk_close", "closed"].includes(doc.status)) {
    actions += `<div class="card form-stack" style="padding:16px;margin-top:12px">
      <h3 class="card-title">5. Технологи</h3>
      <p><strong>Ответственный:</strong> ${esc(doc.tech_assignee?.display_name || "—")} · ${formatDocDate(doc.tech_assigned_at)}${doc.tech_submitted_at ? ` · сдан: ${formatDocDate(doc.tech_submitted_at)}` : ""}</p>
      <p><strong>5.1</strong><br>${esc(doc.root_cause_analysis || "—")}</p>
      <p><strong>5.2</strong><br>${esc(doc.corrective_requirements || "—")}</p>
      ${ncrDispositionBlock(doc, true)}
    </div>`;
  }

  if (doc.can_close) {
    actions += `<div class="card form-stack" id="ncrCloseForm" style="padding:16px;margin-top:12px">
      <h3 class="card-title">6. Закрытие</h3>
      ${ncrYnField("actions_completed", "Запрошенные действия завершены / внедрены?", doc.actions_completed)}
      ${ncrYnField("register_updated", "Регистр обновлен?", doc.register_updated)}
      <button type="button" class="btn btn-primary" style="margin-top:10px" onclick="closeNcrDoc('${doc.id}')">Закрыть NCR</button>
    </div>`;
  } else if (doc.status === "closed") {
    actions += `<div class="card" style="padding:16px;margin-top:12px">
      <h3 class="card-title">6. Закрытие</h3>
      <p>Действия завершены: <strong>${esc(doc.actions_completed === "yes" ? "Да/Yes" : "Нет/No")}</strong></p>
      <p>Регистр обновлён: <strong>${esc(doc.register_updated === "yes" ? "Да/Yes" : "Нет/No")}</strong></p>
      <p class="muted">Закрыл: ${esc(doc.closer?.display_name || "—")}${doc.closer?.short_name ? ` · подпись: ${sigMarkHtml(doc.closer.short_name, !!doc.closed_at)}` : ""} · ${formatDocDate(doc.closed_at)}</p>
    </div>`;
  }

  document.getElementById("pageContent").innerHTML = `
    <div class="pr-with-chat ncr-with-chat">
      <div class="pr-with-chat-main ncr-detail-page">
        ${doc.can_edit_initiator ? ncrInitiatorEditBlock(doc, meta) : ""}
        <div class="card" style="padding:16px">
          <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between">
            <div>
              <div class="muted">NCR</div>
              <h2 style="margin:0">${esc(doc.display_number)}</h2>
              ${doc.cost_code ? `<div class="muted" style="margin-top:4px">Cost Code: <strong>${esc(doc.cost_code)}</strong>${doc.cost_code_title ? " — " + esc(doc.cost_code_title) : ""}</div>` : ""}
              <div style="margin-top:6px">${ncrStatusBadge(doc.status)} <span class="muted">${esc(doc.status_label || "")}</span></div>
            </div>
            <div style="text-align:right">
              <button type="button" class="btn btn-primary btn-sm" onclick="downloadNcrDocx('${doc.id}')">Скачать Word</button>
              <div class="muted" style="font-size:13px;margin-top:8px">
                ${docMetaPersonLine("Инициатор", doc.creator?.display_name || doc.creator?.short_name, doc.created_at)}<br>
                ${doc.tech_assignee ? `${docMetaPersonLine("Технолог", doc.tech_assignee.display_name || doc.tech_assignee.short_name, doc.tech_assigned_at)}<br>` : ""}
                ${docMetaPersonLine("Закрытие", doc.closer?.display_name || doc.closer?.short_name || "—", doc.closed_at)}<br>
                Проект: ${esc(doc.project_name || "—")}
              </div>
            </div>
          </div>
          <div class="grid-2" style="margin-top:14px">
            <div><span class="muted">Деталь</span><div><strong>${esc(doc.product_name)}</strong></div></div>
            <div><span class="muted">Номер / S/N</span><div>${esc(doc.part_number)} · ${esc(doc.serial_number || "—")}</div></div>
          </div>
          ${doc.can_edit_initiator ? "" : `<p style="margin-top:12px">${esc(doc.description || "")}</p>`}
          ${(() => {
            const atts = doc.attachments && doc.attachments.length
              ? doc.attachments
              : (doc.illustration_url ? [{ id: "legacy", url: doc.illustration_url, original_name: doc.illustration_name || "" }] : []);
            const canUp = !!doc.can_upload_attachments;
            return `<h3 class="card-title" style="margin-top:16px">Изображения</h3>
              <div class="toolbar" style="gap:10px;flex-wrap:wrap;margin-bottom:8px">
                ${atts.map((a) => `
                  <div style="border:1px solid var(--border,#ddd);border-radius:8px;padding:8px;max-width:220px">
                    ${attachmentThumbLink(a.url, a.original_name || a.caption, 140)}
                    <div style="font-size:12px;margin-top:4px">${fileOpenLink(a.url, a.original_name, a.caption || a.original_name || "Открыть")}</div>
                    ${canUp && a.id !== "legacy" ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteNcrAttachment('${doc.id}','${a.id}')">Удалить</button>` : ""}
                  </div>`).join("") || `<span class="muted">Нет фото</span>`}
              </div>
              ${canUp ? `<label class="btn btn-secondary btn-sm" style="cursor:pointer;display:inline-flex;align-items:center;gap:6px">
                  + Фото
                  <input type="file" accept="image/*" multiple hidden onchange="uploadNcrAttachments('${doc.id}', this.files)" />
                </label>` : ""}`;
          })()}
          ${doc.can_edit_initiator ? "" : `
          <h3 class="card-title" style="margin-top:16px">4. Выявление</h3>
          <ul class="muted" style="margin:0;padding-left:18px;line-height:1.7">
            <li>Аналог на складе: <strong>${esc(doc.similar_defect === "yes" ? "Да/Yes" : "Нет/No")}</strong>${doc.similar_qty ? ` · ${esc(doc.similar_qty)}` : ""}</li>
            <li>Стадия: <strong>${esc(doc.detection_stage || "—")}</strong></li>
            <li>Бирка: <strong>${esc(doc.has_tag === "yes" ? "Да/Yes" : "Нет/No")}</strong></li>
            <li>Карантин: <strong>${esc(doc.quarantine === "yes" ? "Да/Yes" : "Нет/No")}</strong></li>
            <li>Поставщик: <strong>${esc(doc.supplier_issue === "yes" ? "Да/Yes" : "Нет/No")}</strong>${doc.car_number ? ` · ${esc(doc.car_number)}` : ""}</li>
          </ul>
          <h3 class="card-title" style="margin-top:16px">4.1 Причины</h3>
          <div class="muted" style="font-size:13px;line-height:1.7">
            Оператор: ${esc(doc.cause_operator === "yes" ? "Да" : "Нет")} ·
            Оборудование: ${esc(doc.cause_equipment === "yes" ? "Да" : "Нет")} ·
            Чертёж: ${esc(doc.cause_drawing === "yes" ? "Да" : "Нет")} ·
            Поставщик: ${esc(doc.cause_supplier === "yes" ? "Да" : "Нет")} ·
            Хранение: ${esc(doc.cause_storage === "yes" ? "Да" : "Нет")} ·
            Другое: ${esc(doc.cause_other === "yes" ? "Да" : "Нет")}
          </div>`}
        </div>
        ${actions}
      </div>
      ${entityHistoryBlockHtml("ncr", doc.id)}
      ${entitySideChatHtml("ncr", doc.id, doc.display_number, "Сообщение по NCR… Enter — отправить")}
    </div>`;
  bindAutosizeFields(document.getElementById("pageContent"));
  mountEntitySideChat("ncr", doc.id, doc.display_number);
  mountEntityHistory("ncr", doc.id);
  mountDeletionRequestControls("ncr", doc.id, doc.display_number);
  mountEditRequestControls("ncr", doc.id, doc.display_number);
}

function ncrInitiatorEditBlock(doc, meta) {
  const stages = (meta?.detection_stages || doc.detection_stages || []).map((s) =>
    `<option value="${esc(s)}"${s === doc.detection_stage ? " selected" : ""}>${esc(s)}</option>`
  ).join("");
  const closers = (meta?.otk_candidates || []).map((u) =>
    `<option value="${u.id}"${u.id === doc.closer?.id ? " selected" : ""}>${esc(u.short_name || u.display_name)}</option>`
  ).join("");
  return `<div class="card form-stack" id="ncrInitiatorEditForm" style="padding:16px;margin-bottom:12px;border:1px solid var(--warning,#e8a317)">
    <h3 class="card-title">Редактирование NCR</h3>
    <p class="muted" style="margin-top:0">Администратор одобрил правки. Измените нужные поля и отправьте NCR технологам заново — цикл согласования начнётся сначала.</p>
    <div class="grid-2">
      <label class="field"><span>Наименование проекта</span>
        <input class="input ncr-field" data-ncr="project_name" value="${esc(doc.project_name || "")}" required maxlength="256" /></label>
      <label class="field"><span>Номер NCR</span>
        <input class="input" value="${esc(doc.display_number || "")}" disabled /></label>
      <label class="field"><span>Название детали</span>
        <textarea class="input ncr-field input-autosize" data-ncr="product_name" rows="1" required maxlength="512">${esc(doc.product_name || "")}</textarea></label>
      <label class="field"><span>Номер детали</span>
        <input class="input ncr-field" data-ncr="part_number" value="${esc(doc.part_number || "")}" required maxlength="256" /></label>
      <label class="field"><span>Серийный номер</span>
        <input class="input ncr-field" data-ncr="serial_number" value="${esc(doc.serial_number || "")}" maxlength="256" /></label>
      <label class="field"><span>Ответственный на закрытие (п.6)</span>
        <select class="select ncr-field" data-ncr="closer_id" required>
          <option value="">— выберите —</option>${closers}
        </select></label>
    </div>
    <label class="field"><span>Описание несоответствия</span>
      <textarea class="input ncr-field" data-ncr="description" rows="4" required>${esc(doc.description || "")}</textarea></label>
    <h3 class="card-title" style="margin-top:18px">4. Выявление</h3>
    <div class="grid-2">
      ${ncrYnField("similar_defect", "Аналогичный дефект на складе?", doc.similar_defect)}
      <label class="field"><span>Количество</span>
        <input class="input ncr-field" data-ncr="similar_qty" value="${esc(doc.similar_qty || "")}" maxlength="64" /></label>
      <label class="field"><span>Стадия выявления</span>
        <select class="select ncr-field" data-ncr="detection_stage" required>
          <option value="">— выберите —</option>${stages}
        </select></label>
      ${ncrYnField("has_tag", "Бирка / стикер о несоответствии?", doc.has_tag)}
      ${ncrYnField("quarantine", "Перемещены в изолированную зону?", doc.quarantine)}
      ${ncrYnField("supplier_issue", "Ответственность поставщика?", doc.supplier_issue)}
      <label class="field"><span>№ ЗВИ / CAR №</span>
        <input class="input ncr-field" data-ncr="car_number" value="${esc(doc.car_number || "")}" maxlength="128" /></label>
    </div>
    <label class="field"><span>Примечания</span>
      <textarea class="input ncr-field" data-ncr="identification_remarks" rows="2">${esc(doc.identification_remarks || "")}</textarea></label>
    <h3 class="card-title" style="margin-top:18px">4.1 Классификация причин</h3>
    <div class="grid-2">
      ${ncrYnField("cause_operator", "Ошибка оператора", doc.cause_operator)}
      ${ncrYnField("cause_equipment", "Сбой оборудования", doc.cause_equipment)}
      ${ncrYnField("cause_drawing", "Ошибка в чертеже / BOM", doc.cause_drawing)}
      ${ncrYnField("cause_supplier", "Несоответствие от поставщика", doc.cause_supplier)}
      ${ncrYnField("cause_storage", "Ненадлежащее хранение", doc.cause_storage)}
      ${ncrYnField("cause_other", "Другое", doc.cause_other)}
    </div>
    <label class="field"><span>Примечания</span>
      <textarea class="input ncr-field" data-ncr="cause_remarks" rows="2">${esc(doc.cause_remarks || "")}</textarea></label>
  </div>`;
}

async function saveNcrInitiatorEdit(ncrId, { resubmit = false } = {}) {
  const root = document.getElementById("ncrInitiatorEditForm");
  if (!root) return;
  const body = ncrCollectFields(root);
  try {
    await api(`/api/ncr/${ncrId}/initiator`, { method: "PATCH", body: JSON.stringify(body) });
    if (resubmit) {
      await api(`/api/ncr/${ncrId}/initiator/resubmit`, { method: "POST" });
      toast("NCR отправлен технологам заново", "success");
    } else {
      toast("Сохранено", "success");
    }
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

function ncrDispositionBlock(doc, readonly) {
  const ynLabel = (v) => (v === "yes" ? "Да/Yes" : v === "no" ? "Нет/No" : "—");
  const simpleRows = [
    ["concession", "Разрешение на отступление"],
    ["scrap", "Утилизация"],
  ];

  if (readonly) {
    const actionRows = [
      ["rework", "Доработка", doc.linked_rw, doc.disp_rework_doc],
      ["mfg", "Запрос на производство", doc.linked_mr, doc.disp_mfg_doc],
      ["ecp", "Инженерное изменение", null, doc.disp_ecp_doc],
    ];
    const simpleHtml = simpleRows.map(([k, label]) => {
      const v = doc[`disp_${k}`];
      return `<li>${esc(label)}: <strong>${esc(ynLabel(v))}</strong>
        ${doc[`disp_${k}_qty`] ? ` · ${esc(doc[`disp_${k}_qty`])}` : ""}
        ${doc[`disp_${k}_doc`] ? ` · ${esc(doc[`disp_${k}_doc`])}` : ""}</li>`;
    }).join("");
    const actionHtml = actionRows.map(([k, label, linked, docNo]) => {
      const v = doc[`disp_${k}`];
      let extra = "";
      if (linked) {
        const hash = k === "rework" ? "rw" : k === "mfg" ? "mr" : "dr";
        extra = ` · <button type="button" class="btn btn-link btn-sm" onclick="navigate('#${hash}/${linked.id}')">${esc(linked.number)}</button>
          (${esc(linked.status_label || linked.status)}${linked.is_closed ? ", закрыто" : ""})`;
      } else if (docNo) {
        extra = ` · ${esc(docNo)}`;
      }
      return `<li>${esc(label)}: <strong>${esc(ynLabel(v))}</strong>${extra}</li>`;
    }).join("");
    return `<ul class="muted" style="padding-left:18px;line-height:1.7">${simpleHtml}${actionHtml}</ul>`;
  }

  const simpleHtml = simpleRows.map(([k, label]) => `
    <div class="ncr-disp-card" style="margin-bottom:10px;padding:12px;border:1px solid var(--border);border-radius:10px">
      <div class="grid-2" style="align-items:end;gap:10px">
        ${ncrYnField(`disp_${k}`, label, doc[`disp_${k}`])}
        <label class="field"><span>Количество</span>
          <input class="input ncr-field" data-ncr="disp_${k}_qty" value="${esc(doc[`disp_${k}_qty`] || "")}" /></label>
      </div>
    </div>`).join("");

  return `${simpleHtml}
    ${ncrDispActionCard(doc, {
      key: "rework",
      title: "Доработка / Rework",
      yesLabel: "Да — открыть Rework",
      onYes: `createRwFromNcr('${doc.id}')`,
      linked: doc.linked_rw,
      hash: "rw",
      hint: "Нажмите «Да» — откроется форма Rework. NCR можно сдавать параллельно; № подставится после закрытия Rework.",
    })}
    ${ncrDispActionCard(doc, {
      key: "mfg",
      title: "Запрос на производство / ПЗ",
      yesLabel: "Да — открыть ПЗ",
      onYes: `createMrFromNcr('${doc.id}')`,
      linked: doc.linked_mr,
      hash: "mr",
      hint: "Нажмите «Да» — откроется форма ПЗ. NCR можно сдавать параллельно; № подставится после закрытия ПЗ.",
    })}
    ${ncrDispActionCard(doc, {
      key: "ecp",
      title: "Инженерное изменение",
      yesLabel: "Да, это изменение",
      onYes: `ncrSetDisp('${doc.id}','ecp','yes')`,
      linked: null,
      hash: "",
      hint: "Модуль DevCon пока не подключён — достаточно отметить «Да». Форма и № документа появятся позже.",
      yesOnly: true,
    })}`;
}

function ncrDispActionCard(doc, cfg) {
  const v = doc[`disp_${cfg.key}`];
  const qty = doc[`disp_${cfg.key}_qty`] || "";
  const docNo = doc[`disp_${cfg.key}_doc`] || "";
  const linked = cfg.linked;
  let body = "";
  if (linked) {
    body = `<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
      <span class="pill pill-ok">Да</span>
      <button type="button" class="btn btn-link btn-sm" onclick="navigate('#${cfg.hash}/${linked.id}')">${esc(linked.number)}</button>
      <span class="muted">${esc(linked.status_label || linked.status)}${linked.is_closed ? " · закрыто" : " · в работе"}</span>
      ${docNo ? `<span class="muted">· № в NCR: ${esc(docNo)}</span>` : `<span class="muted">· № подставится после закрытия</span>`}
    </div>`;
  } else {
    const yesActive = v === "yes" ? "btn-primary" : "btn-secondary";
    const noActive = v === "no" ? "btn-primary" : "btn-secondary";
    body = `<div class="toolbar" style="gap:8px;flex-wrap:wrap;align-items:center">
      <button type="button" class="btn ${yesActive} btn-sm" onclick="${cfg.onYes}">${esc(cfg.yesLabel)}</button>
      <button type="button" class="btn ${noActive} btn-sm" onclick="ncrSetDisp('${doc.id}','${cfg.key}','no')">Нет</button>
      ${v === "yes" && cfg.yesOnly ? `<span class="pill pill-ok">Отмечено: Да</span>` : ""}
      ${v === "no" ? `<span class="pill pill-muted">Отмечено: Нет</span>` : ""}
    </div>
    <p class="muted" style="margin:8px 0 0;font-size:13px">${esc(cfg.hint)}</p>
    <label class="field" style="margin-top:8px;max-width:200px"><span>Количество (необяз.)</span>
      <input class="input ncr-field" data-ncr="disp_${cfg.key}_qty" value="${esc(qty)}" /></label>`;
  }
  // hidden fields so saveNcrTech keeps Yes/No
  return `<div class="ncr-disp-card" style="margin-bottom:10px;padding:12px;border:1px solid var(--border);border-radius:10px">
    <div style="font-weight:700;margin-bottom:8px">${esc(cfg.title)}</div>
    <input type="hidden" class="ncr-field" data-ncr="disp_${cfg.key}" value="${esc(v || "")}" />
    ${body}
  </div>`;
}

async function ncrSetDisp(ncrId, key, value) {
  try {
    // сохранить текстовые поля §5, затем выставить Да/Нет
    const root = document.getElementById("ncrTechForm");
    const body = root ? ncrCollectFields(root) : {};
    body[`disp_${key}`] = value;
    if (value === "no") {
      body[`disp_${key}_doc`] = "";
    }
    await api(`/api/ncr/${ncrId}/tech`, { method: "POST", body: JSON.stringify(body) });
    toast(value === "yes" ? "Отмечено: Да" : "Отмечено: Нет", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function assignNcrTech(ncrId) {
  const assigneeId = document.getElementById("ncrTechAssignee")?.value;
  if (!assigneeId) return toast("Выберите технолога", "error");
  try {
    await api(`/api/ncr/${ncrId}/assign`, { method: "POST", body: JSON.stringify({ assignee_id: assigneeId }) });
    toast("Технолог назначен", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function saveNcrTech(ncrId, submit) {
  const root = document.getElementById("ncrTechForm");
  const body = ncrCollectFields(root);
  try {
    const path = submit ? `/api/ncr/${ncrId}/tech/submit` : `/api/ncr/${ncrId}/tech`;
    await api(path, { method: "POST", body: JSON.stringify(body) });
    toast(submit ? "Отправлено на согласование ОТК" : "Сохранено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function closeNcrDoc(ncrId) {
  const root = document.getElementById("ncrCloseForm");
  const body = ncrCollectFields(root);
  try {
    await api(`/api/ncr/${ncrId}/close`, { method: "POST", body: JSON.stringify(body) });
    toast("NCR закрыт", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function downloadNcrDocx(ncrId) {
  try {
    const res = await fetch(`/api/ncr/${ncrId}/export.docx`, { credentials: "same-origin", headers: authHeaders() });
    if (!res.ok) throw new Error("Не удалось скачать Word");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `NCR-${ncrId}.docx`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (e) {
    toast(e.message, "error");
  }
}

async function createMrFromNcr(ncrId) {
  try {
    const root = document.getElementById("ncrTechForm");
    if (root) {
      await api(`/api/ncr/${ncrId}/tech`, { method: "POST", body: JSON.stringify(ncrCollectFields(root)) });
    }
    const existing = window._pageAiData?.ncr?.linked_mr;
    if (existing?.id) {
      navigate(`#mr/${existing.id}`);
      return;
    }
    const doc = await api("/api/mr", {
      method: "POST",
      body: JSON.stringify({
        ncr_id: ncrId,
        sync_ncr_doc: true,
        assignee_id: currentUser?.id,
      }),
    });
    toast("ПЗ создано — заполните форму", "success");
    navigate(`#mr/${doc.id}`);
  } catch (e) {
    toast(e.message || "Не удалось создать ПЗ", "error");
  }
}

async function createRwFromNcr(ncrId) {
  try {
    const root = document.getElementById("ncrTechForm");
    if (root) {
      await api(`/api/ncr/${ncrId}/tech`, { method: "POST", body: JSON.stringify(ncrCollectFields(root)) });
    }
    const existing = window._pageAiData?.ncr?.linked_rw;
    if (existing?.id) {
      navigate(`#rw/${existing.id}`);
      return;
    }
    const doc = await api("/api/rw", {
      method: "POST",
      body: JSON.stringify({
        ncr_id: ncrId,
        sync_ncr_doc: true,
      }),
    });
    toast("Rework создан — заполните форму", "success");
    navigate(`#rw/${doc.id}`);
  } catch (e) {
    toast(e.message || "Не удалось создать Rework", "error");
  }
}

function ncrLinkedMrWidget(_doc) { return ""; }
function ncrLinkedDrWidget(_doc) { return ""; }
function ncrLinkedRwWidget(_doc) { return ""; }

async function createDrFromNcr(_ncrId) {
  toast("Модуль DevCon / инженерное изменение пока не подключён", "info");
}

function mrStatusBadge(status) {
  const map = {
    draft: "pill-muted",
    approval: "pill-warn",
    om_print: "pill-ok",
    closed: "pill-ok",
  };
  return `<span class="pill ${map[status] || "pill-muted"}">${esc(status || "")}</span>`;
}

async function renderMrBoard() {
  document.getElementById("pageTitle").textContent = "Производственные задания";
  const canCreate = canCreateMrClient();
  document.getElementById("headerActions").innerHTML = canCreate
    ? `<button type="button" class="btn btn-primary btn-sm" onclick="navigate('#mr/new')">+ Новое ПЗ</button>`
    : "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    if (currentUser && currentUser.can_mr == null) {
      try {
        const me = await api("/api/auth/me");
        Object.assign(currentUser, me);
        renderNav();
      } catch (_e) { /* ignore */ }
    }
    if (!canAccessMrNav()) {
      document.getElementById("pageContent").innerHTML = `<div class="card"><h3>Нет доступа</h3>
        <p class="muted">Раздел ПЗ недоступен.</p></div>`;
      return;
    }
    const rows = await api("/api/mr");
    if (!(rows || []).length) {
      document.getElementById("pageContent").innerHTML = `<div class="card bom-empty">
        <h3>ПЗ пока нет</h3>
        <p class="muted">Создайте производственное задание или откройте его из NCR (§5.3).</p>
        ${canCreate ? `<button type="button" class="btn btn-primary" onclick="navigate('#mr/new')">Создать первое</button>` : ""}
      </div>`;
      return;
    }
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head"><div>
        <h1 class="page-title">Производственные задания</h1>
        <p class="page-subtitle muted">MR / ПЗ: заполнение → согласование (PM, ОТК, цех) → инициатор печатает и грузит скан техдира</p>
      </div></div>
      <div class="card" style="padding:0;overflow:auto">
        <table class="data-table">
          <thead><tr>
            <th>Номер</th><th>Проект</th><th>Статус</th><th>Ответственный</th><th>NCR</th><th>Обновлено</th>
          </tr></thead>
          <tbody>
            ${(rows || []).map((r) => `<tr class="clickable" onclick="navigate('#mr/${r.id}')">
              <td><strong>${esc(r.number)}</strong></td>
              <td>${esc(r.cost_code_label || r.project_name || "—")}</td>
              <td>${mrStatusBadge(r.status)} ${esc(r.status_label || "")}</td>
              <td>${esc(r.assignee?.short_name || r.assignee?.display_name || "—")}</td>
              <td>${r.ncr ? esc(r.ncr.display_number) : "—"}</td>
              <td class="muted">${esc((r.updated_at || "").slice(0, 16).replace("T", " "))}</td>
            </tr>`).join("")}
          </tbody>
        </table>
      </div>`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p></div>`;
  }
}

async function renderMrEditor(mrId) {
  document.getElementById("pageTitle").textContent = mrId ? "ПЗ" : "Новое ПЗ";
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#mr')">← К списку</button>`;
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const meta = await api("/api/mr/meta");
    if (!mrId) {
      let assignees = meta.tech_candidates || [];
      try {
        assignees = await api("/api/users/directory");
      } catch (_e) { /* fallback to tech_candidates */ }
      return renderMrCreateForm({ ...meta, assignee_candidates: assignees });
    }
    const doc = await api(`/api/mr/${mrId}`);
    return renderMrDetail(doc, meta);
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#mr')">← Назад</button></div>`;
  }
}

function renderMrCreateForm(meta) {
  const candidates = meta.assignee_candidates || meta.tech_candidates || [];
  const assigneeOpts = candidates.map((u) =>
    `<option value="${u.id}"${u.id === currentUser?.id ? " selected" : ""}>${esc(u.short_name || u.display_name)}</option>`
  ).join("");
  const catOpts = (meta.category_options || [
    "Для цеха / Workshop need",
    "Технологический запас / Overconsumption",
  ]).map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
  document.getElementById("pageContent").innerHTML = `
    <div class="card form-stack" id="mrCreateForm" style="padding:16px;max-width:860px">
      <h2 style="margin-top:0">Новое производственное задание</h2>
      <div class="grid-2">
        <label class="field"><span>Номер ПЗ *</span><input id="mrNumber" class="input" placeholder="MR-WT-0001" required /></label>
        <label class="field"><span>Ответственный</span>
          <select id="mrAssignee" class="select">${assigneeOpts || `<option value="${currentUser?.id || ""}">Я</option>`}</select>
        </label>
      </div>
      <div class="grid-2">
      ${techProjectsMultiHtml(meta.tech_projects || window._techProjects || [], "", "mrProject", false)}
      <p class="field-hint">Список из «Регистры → Проекты». Можно несколько + дописка вручную.</p>
        <label class="field"><span>Rev</span><input id="mrRev" class="input" /></label>
      </div>
      <label class="field"><span>Категория задания *</span>
        <select id="mrCategory" class="select">
          <option value="">— выберите —</option>
          ${catOpts}
        </select>
      </label>
      <label class="field"><span>Основание</span><textarea id="mrBasis" class="input" rows="2"></textarea></label>
      <div class="toolbar" style="gap:8px">
        <button type="button" class="btn btn-secondary" onclick="navigate('#mr')">Отмена</button>
        <button type="button" class="btn btn-primary" onclick="saveMrCreate()">Создать</button>
      </div>
    </div>`;
}

async function saveMrCreate() {
  const proj = collectTechProjectFields("mrProject");
  const body = {
    number: document.getElementById("mrNumber")?.value.trim() || "",
    ...proj,
    rev: document.getElementById("mrRev")?.value.trim() || "",
    category: document.getElementById("mrCategory")?.value || "",
    basis: document.getElementById("mrBasis")?.value.trim() || "",
    assignee_id: document.getElementById("mrAssignee")?.value || currentUser?.id,
  };
  if (!body.number) return toast("Укажите номер", "error");
  const projErr = validateTechProjectFields(proj);
  if (projErr) return toast(projErr, "error");
  if (!body.category) return toast("Выберите категорию задания", "error");
  try {
    const doc = await api("/api/mr", { method: "POST", body: JSON.stringify(body) });
    toast("ПЗ создано", "success");
    navigate(`#mr/${doc.id}`);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function renderMrDetail(doc, meta) {
  window._mrDoc = doc;
  document.getElementById("pageTitle").textContent = doc.number;
  document.getElementById("headerActions").innerHTML = `
    <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#mr')">← К списку</button>
    <button type="button" class="btn btn-secondary btn-sm" onclick="openMrDocx('${doc.id}', false)">Открыть Word</button>
    <button type="button" class="btn btn-secondary btn-sm" onclick="openMrDocx('${doc.id}', true)">Скачать Word</button>
    ${editRequestHeaderBtn(doc, "mr", doc.number)}
    ${doc.can_delete ? adminDeleteFormBtn(doc, "mr") : ""}`;

  const canEdit = !!doc.can_edit;
  const canSubmit = !!doc.can_submit;
  const canFinishEdit = !!doc.can_finish_edit;
  const techOpts = (meta.tech_candidates || []).map((u) =>
    `<option value="${u.id}"${u.id === doc.assignee?.id ? " selected" : ""}>${esc(u.short_name || u.display_name)}</option>`
  ).join("");
  const catOpts = (meta.category_options || [
    "Для цеха / Workshop need",
    "Технологический запас / Overconsumption",
  ]).map((c) =>
    `<option value="${esc(c)}"${c === (doc.category || "") ? " selected" : ""}>${esc(c)}</option>`
  ).join("");

  const linesHtml = (doc.lines || []).map((ln, idx) => `
    <tr data-line-id="${ln.id}">
      <td>${idx + 1}</td>
      <td>${canEdit
        ? `<input class="input mr-line" data-f="name" value="${esc(ln.name || "")}" />`
        : esc(ln.name || "—")}</td>
      <td>${canEdit
        ? `<input class="input mr-line" data-f="drawing_no" value="${esc(ln.drawing_no || "")}" />`
        : esc(ln.drawing_no || "—")}</td>
      <td>${canEdit
        ? `<input class="input mr-line" data-f="edition" value="${esc(ln.edition || "")}" />`
        : esc(ln.edition || "—")}</td>
      <td>${canEdit
        ? `<input class="input mr-line" data-f="qty" value="${esc(ln.qty || "")}" />`
        : esc(ln.qty || "—")}</td>
      <td>${canEdit
        ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteMrLine('${doc.id}','${ln.id}')">×</button>`
        : ""}</td>
    </tr>`).join("");

  const steps = mrApprovalSteps(doc);
  const approvalsHtml = `<div class="card" style="padding:16px;margin-top:12px">
      <h3 class="card-title">Цепочка согласования · ${esc(doc.status_label || doc.status)}</h3>
      <div class="muted" style="margin-top:6px">Текущий этап: <strong>${esc(doc.status_label || doc.status)}</strong></div>
      ${docApprovalStepsHtml(steps, "mr")}
      ${formRevisionsHtml(doc.revisions)}
      ${doc.can_decide ? `<div class="card approval-action-card" style="margin-top:12px">
        <h3 class="card-title">Ваше решение</h3>
        <div class="toolbar" style="gap:8px;margin-top:8px;flex-wrap:wrap">
          <input id="mrDecideComment" class="input" placeholder="Комментарий (необяз.)" style="min-width:220px" />
          <button type="button" class="btn btn-primary" onclick="decideMr('${doc.id}','approved')">Согласовать</button>
          <button type="button" class="btn btn-danger" onclick="decideMr('${doc.id}','rejected')">Отклонить</button>
        </div>
      </div>` : ""}
    </div>`;

  const omHtml = doc.status === "om_print" || doc.status === "closed"
    ? `<div class="card" style="padding:16px;margin-top:12px">
        <h3 class="card-title">Печать и подпись техдира</h3>
        <p class="muted">Инициатор скачивает Word, относит на подпись техническому директору и загружает скан в WireFlow.</p>
        <p class="muted" style="margin:0 0 8px">${doc.om_print_at ? `На печати с: ${formatDocDate(doc.om_print_at)}` : ""}${doc.closed_at ? ` · закрыто: ${formatDocDate(doc.closed_at)}` : ""}</p>
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          <button type="button" class="btn btn-secondary btn-sm" onclick="openMrDocx('${doc.id}', true)">Скачать Word</button>
          ${doc.has_om_scan
            ? `<a class="btn btn-secondary btn-sm" href="/api/mr/${doc.id}/om-scan" target="_blank" rel="noopener">Открыть скан</a>`
            : ""}
          ${doc.can_om_upload ? `<label class="btn btn-primary btn-sm" style="cursor:pointer">
              Загрузить скан
              <input type="file" accept=".pdf,.png,.jpg,.jpeg,.webp,.gif" hidden onchange="uploadMrOmScan('${doc.id}', this.files[0])" />
            </label>` : ""}
        </div>
      </div>`
    : "";

  const whLinkedMr = doc.linked_wh_requests || [];
  const whListHtml = (doc.can_request_warehouse || whLinkedMr.length)
    ? `<div class="card" style="padding:16px;margin-top:12px">
        <h3 class="card-title">Запросы на склад</h3>
        <p class="muted" style="margin:0 0 8px">Цех может запросить материалы со склада по этому ПЗ (не блокирует согласование).</p>
        ${doc.can_request_warehouse
          ? `<div class="toolbar" style="gap:8px;margin-bottom:8px">
              <button type="button" class="btn btn-secondary" onclick="openWhRequestFromMr('${doc.id}')">Отправить запрос на склад</button>
            </div>`
          : ""}
        ${whLinkedMr.length
          ? `<ul style="padding-left:18px;line-height:1.8;margin:0">
              ${whLinkedMr.map((w) => `<li>
                <button type="button" class="btn btn-link btn-sm" onclick="navigate('#wh/${w.id}')">${esc(w.number)}</button>
                · ${esc(w.status_label || w.status)}
                · ${w.lines_count || 0} поз.
              </li>`).join("")}
            </ul>`
          : `<p class="muted" style="margin:0">Пока нет запросов.</p>`}
      </div>`
    : "";

  document.getElementById("pageContent").innerHTML = `
    <div class="pr-with-chat mr-with-chat">
    <div class="pr-with-chat-main">
    <div class="card form-stack" id="mrDetailForm" style="padding:16px">
      <div style="display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between;align-items:flex-start">
        <div>
          <div class="muted">Производственное задание</div>
          <h2 style="margin:0">${esc(doc.number)}</h2>
          <div style="margin-top:6px">${mrStatusBadge(doc.status)} <span class="muted">${esc(doc.status_label || "")}</span></div>
          ${doc.ncr ? `<div class="muted" style="margin-top:6px">NCR:
            <button type="button" class="btn btn-link btn-sm" onclick="navigate('#ncr/${doc.ncr.id}')">${esc(doc.ncr.display_number)}</button></div>` : ""}
          ${doc.reject_comment ? `<p class="muted" style="color:var(--danger,#b00020)">Возврат: ${esc(doc.reject_comment)}</p>` : ""}
        </div>
        <div class="muted" style="text-align:right;font-size:13px">
          ${docMetaPersonLine("Инициатор", doc.initiator_short_name || doc.creator?.short_name, doc.created_at)}<br>
          Ответственный: ${esc(doc.assignee?.display_name || doc.assignee?.short_name || "—")}<br>
          ${doc.submitted_at ? `На согласовании с: ${formatDocDate(doc.submitted_at)}<br>` : ""}
          ${doc.closed_at ? `Закрыто: ${formatDocDate(doc.closed_at)}` : ""}
        </div>
      </div>

      <div class="grid-2">
        <label class="field"><span>Номер</span>
          <input class="input" id="mrNumber" value="${esc(doc.number)}" ${canEdit ? "" : "disabled"} /></label>
        <label class="field"><span>Ответственный</span>
          <select class="select" id="mrAssignee" ${canEdit ? "" : "disabled"}>${techOpts}</select></label>
      </div>
      <div class="grid-2">
        <div>${techProjectsMultiHtml(meta.tech_projects || window._techProjects || [], doc.project_name || "", "mrProject", !canEdit)}</div>
        <label class="field"><span>Rev</span>
          <input class="input" id="mrRev" value="${esc(doc.rev || "")}" ${canEdit ? "" : "disabled"} /></label>
      </div>
      <label class="field"><span>Категория задания</span>
        <select class="select" id="mrCategory" ${canEdit ? "" : "disabled"}>
          <option value="">— выберите —</option>
          ${catOpts}
        </select>
      </label>
      <label class="field"><span>Основание</span>
        <textarea class="input" id="mrBasis" rows="2" ${canEdit ? "" : "disabled"}>${esc(doc.basis || "")}</textarea></label>

      <h3 class="card-title" style="margin-top:8px">Позиции</h3>
      <div style="overflow:auto">
        <table class="data-table mr-lines-table">
          <thead><tr><th>№</th><th>Наименование</th><th>Обозначение чертежа</th><th>Издание</th><th>Кол-во</th><th></th></tr></thead>
          <tbody id="mrLinesBody">${linesHtml}</tbody>
        </table>
      </div>
      ${canEdit ? `<div class="toolbar" style="gap:8px;margin-top:8px">
        <button type="button" class="btn btn-secondary btn-sm" onclick="addMrLine('${doc.id}')">+ Строка</button>
        <button type="button" class="btn btn-secondary" onclick="saveMrDetail('${doc.id}')">Сохранить</button>
        ${canSubmit ? `<button type="button" class="btn btn-primary" onclick="submitMr('${doc.id}')">На согласование</button>` : ""}
        ${canFinishEdit ? `<button type="button" class="btn btn-primary" onclick="finishMrEdit('${doc.id}')">Продолжить согласование</button>` : ""}
      </div>` : ""}
    </div>
    ${approvalsHtml}
    ${omHtml}
    ${whListHtml}
    ${entityHistoryBlockHtml("mr", doc.id)}
    </div>
    ${entitySideChatHtml("mr", doc.id, doc.number, "Сообщение по ПЗ… Enter — отправить")}
    </div>`;
  mountEntitySideChat("mr", doc.id, doc.number);
  mountEntityHistory("mr", doc.id);
  mountDeletionRequestControls("mr", doc.id, doc.number);
}

function mrCollectHeader() {
  const proj = collectTechProjectFields("mrProject");
  return {
    number: document.getElementById("mrNumber")?.value.trim() || "",
    ...proj,
    rev: document.getElementById("mrRev")?.value.trim() || "",
    category: document.getElementById("mrCategory")?.value || "",
    basis: document.getElementById("mrBasis")?.value.trim() || "",
    assignee_id: document.getElementById("mrAssignee")?.value || null,
  };
}

async function saveMrLines(mrId) {
  const rows = [...document.querySelectorAll("#mrLinesBody tr[data-line-id]")];
  for (const tr of rows) {
    const lineId = tr.getAttribute("data-line-id");
    const body = {};
    tr.querySelectorAll(".mr-line").forEach((el) => {
      body[el.getAttribute("data-f")] = el.value;
    });
    await api(`/api/mr/${mrId}/lines/${lineId}`, { method: "PATCH", body: JSON.stringify(body) });
  }
}

async function saveMrDetail(mrId) {
  const body = mrCollectHeader();
  const projErr = validateTechProjectFields(body);
  if (projErr) return toast(projErr, "error");
  try {
    await api(`/api/mr/${mrId}`, { method: "PATCH", body: JSON.stringify(body) });
    await saveMrLines(mrId);
    toast("Сохранено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function addMrLine(mrId) {
  try {
    await api(`/api/mr/${mrId}`, { method: "PATCH", body: JSON.stringify(mrCollectHeader()) });
    await saveMrLines(mrId);
    await api(`/api/mr/${mrId}/lines`, { method: "POST", body: JSON.stringify({}) });
    toast("Строка добавлена", "info");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function deleteMrLine(mrId, lineId) {
  try {
    await api(`/api/mr/${mrId}/lines/${lineId}`, { method: "DELETE" });
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function submitMr(mrId) {
  const body = mrCollectHeader();
  const projErr = validateTechProjectFields(body);
  if (projErr) return toast(projErr, "error");
  try {
    await api(`/api/mr/${mrId}`, { method: "PATCH", body: JSON.stringify(body) });
    await saveMrLines(mrId);
    await api(`/api/mr/${mrId}/submit`, { method: "POST", body: "{}" });
    toast("Отправлено на согласование", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function finishMrEdit(mrId) {
  try {
    await saveMrDetail(mrId);
    await saveMrLines(mrId);
    await api(`/api/mr/${mrId}/finish-edit`, { method: "POST", body: "{}" });
    toast("Согласование продолжено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function decideMr(mrId, decision) {
  const comment = document.getElementById("mrDecideComment")?.value || "";
  try {
    await api(`/api/mr/${mrId}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision, comment }),
    });
    toast(decision === "approved" ? "Согласовано" : "Отклонено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function uploadMrOmScan(mrId, file) {
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    await api(`/api/mr/${mrId}/om-scan`, { method: "POST", body: fd });
    toast("ПЗ закрыто", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function uploadDrTdScan(drId, file) {
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    await api(`/api/dr/${drId}/td-scan`, { method: "POST", body: fd });
    toast("Скан загружен — документ у главного конструктора", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function uploadRwTdScan(rwId, file) {
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    await api(`/api/rw/${rwId}/td-scan`, { method: "POST", body: fd });
    toast("Скан загружен — документ у начальника цеха", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function openMrDocx(mrId, download) {
  try {
    const res = await fetch(`/api/mr/${mrId}/export.docx`, { credentials: "same-origin", headers: authHeaders() });
    if (!res.ok) throw new Error("Не удалось получить Word");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    if (download) {
      const a = document.createElement("a");
      a.href = url;
      a.download = `MR-${mrId}.docx`;
      a.click();
    } else {
      window.open(url, "_blank", "noopener");
    }
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function drStatusBadge(status) {
  const map = {
    draft: "pill-muted",
    await_pm: "pill-warn",
    await_tech_dir: "pill-warn",
    await_lead_designer: "pill-warn",
    await_responsible: "pill-ok",
    await_lead_review: "pill-warn",
    await_initiator: "pill-ok",
    await_configurator: "pill-warn",
    closed: "pill-ok",
  };
  return `<span class="pill ${map[status] || "pill-muted"}">${esc(status || "")}</span>`;
}

function drBoardItems(rows) {
  return (rows || []).map((r) => ({
    ...r,
    kind: "dr",
    initiator_name: r.initiator_short_name || r.creator?.short_name || r.creator?.display_name || "",
    my_pending: !!r.my_pending,
    current_stage: r.status_label || "",
  }));
}

async function renderDrBoard() {
  document.getElementById("pageTitle").textContent = "Запросы на разработку КТД";
  const canCreate = canCreateDrClient();
  document.getElementById("headerActions").innerHTML = canCreate
    ? `<button type="button" class="btn btn-primary btn-sm" onclick="navigate('#dr/new')">+ Новый ЗР КТД</button>`
    : "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    if (currentUser && currentUser.can_dr == null) {
      try {
        const me = await api("/api/auth/me");
        Object.assign(currentUser, me);
        renderNav();
      } catch (_e) { /* ignore */ }
    }
    if (!canAccessDrNav()) {
      document.getElementById("pageContent").innerHTML = `<div class="card"><h3>Нет доступа</h3>
        <p class="muted">ЗР КТД доступны технологам, конструкторам и согласующим.</p></div>`;
      return;
    }
    const rows = await api("/api/dr");
    const items = drBoardItems(rows);
    document.getElementById("pageContent").innerHTML = `
      <p class="muted" style="margin:0 0 12px">ЗР КТД: согласование (до подписи техдира) → в работе → закрытые.</p>
      ${items.length
        ? stageKanbanHtml(items, DR_KANBAN_COLS, drInboxCard)
        : `<div class="empty-state"><p>ЗР КТД пока нет</p>
           <p class="muted">Создайте запрос или откройте его из NCR (§5.3 ECP).</p>
           ${canCreate ? `<button type="button" class="btn btn-primary" onclick="navigate('#dr/new')">Создать первый</button>` : ""}</div>`}`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p></div>`;
  }
}

async function renderDrEditor(drId) {
  document.getElementById("pageTitle").textContent = drId ? "ЗР КТД" : "Новый ЗР КТД";
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#dr')">← К списку</button>`;
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const meta = await api("/api/dr/meta");
    if (!drId) return renderDrCreateForm(meta);
    const doc = await api(`/api/dr/${drId}`);
    return renderDrDetail(doc, meta);
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#dr')">← Назад</button></div>`;
  }
}

function renderDrCreateForm(_meta) {
  document.getElementById("pageContent").innerHTML = `
    <div class="card form-stack" id="drCreateForm" style="padding:16px;max-width:860px">
      <h2 style="margin-top:0">Новый запрос на разработку КТД</h2>
      <div class="grid-2">
        <label class="field"><span>Номер ЗР КТД *</span><input id="drNumber" class="input" placeholder="DR-00001" required /></label>
        <label class="field"><span>Rev</span><input id="drRev" class="input" /></label>
      </div>
      ${techProjectsMultiHtml(_meta.tech_projects || window._techProjects || [], "", "drProject", false)}
      <p class="field-hint">Список из «Регистры → Проекты». Можно несколько + дописка вручную.</p>
      <label class="field"><span>NCR № (если есть)</span><input id="drNcrRef" class="input" placeholder="авто из NCR или вручную" /></label>
      <label class="bom-dept-check"><input type="checkbox" id="drHasAppA" onchange="document.getElementById('drCreateAppA').style.display=this.checked?'':'none'" /> Есть приложение A (фото / иллюстрации)</label>
      <div id="drCreateAppA" style="display:none">
        <label class="field"><span>Фото приложения A (можно несколько)</span>
          <input id="drCreateFiles" type="file" accept=".png,.jpg,.jpeg,.webp,.gif" class="input" multiple /></label>
      </div>
      <label class="field"><span>Техническое задание / описание</span><textarea id="drSpec" class="input" rows="4"></textarea></label>
      <div class="toolbar" style="gap:8px">
        <button type="button" class="btn btn-secondary" onclick="navigate('#dr')">Отмена</button>
        <button type="button" class="btn btn-primary" onclick="saveDrCreate()">Создать</button>
      </div>
    </div>`;
}

async function saveDrCreate() {
  const proj = collectTechProjectFields("drProject");
  const body = {
    number: document.getElementById("drNumber")?.value.trim() || "",
    ...proj,
    rev: document.getElementById("drRev")?.value.trim() || "",
    ncr_ref_text: document.getElementById("drNcrRef")?.value.trim() || "",
    has_appendix_a: !!document.getElementById("drHasAppA")?.checked,
    spec_text: document.getElementById("drSpec")?.value.trim() || "",
  };
  if (!body.number) return toast("Укажите номер", "error");
  const projErr = validateTechProjectFields(proj);
  if (projErr) return toast(projErr, "error");
  try {
    const doc = await api("/api/dr", { method: "POST", body: JSON.stringify(body) });
    const files = document.getElementById("drCreateFiles")?.files;
    if (body.has_appendix_a && files?.length) {
      for (const file of files) {
        const fd = new FormData();
        fd.append("file", file);
        await api(`/api/dr/${doc.id}/attachments`, { method: "POST", body: fd });
      }
    }
    toast("ЗР КТД создан", "success");
    navigate(`#dr/${doc.id}`);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function renderDrDetail(doc, meta) {
  window._drDoc = doc;
  document.getElementById("pageTitle").textContent = doc.number;
  document.getElementById("headerActions").innerHTML = `
    <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#dr')">← К списку</button>
    <button type="button" class="btn btn-secondary btn-sm" onclick="openDrDocx('${doc.id}', false)">Открыть Word</button>
    <button type="button" class="btn btn-secondary btn-sm" onclick="openDrDocx('${doc.id}', true)">Скачать Word</button>
    ${editRequestHeaderBtn(doc, "dr", doc.number)}
    ${doc.can_delete ? adminDeleteFormBtn(doc, "dr") : ""}`;

  const canEdit = !!doc.can_edit;
  const canSubmit = !!doc.can_submit;
  const canFinishEdit = !!doc.can_finish_edit || !!doc.can_finish_responsible_edit;
  const canAppB = !!doc.can_edit_app_b;
  const editReqFlags = doc.edit_request || {};
  const attachmentsHtml = `
    <h3 class="card-title" style="margin-top:8px">Приложение A</h3>
    <div class="toolbar" style="gap:10px;flex-wrap:wrap;margin-bottom:8px">
      ${(doc.attachments || []).map((a) => `
        <div style="border:1px solid var(--border,#ddd);border-radius:8px;padding:8px;max-width:220px">
          ${attachmentThumbLink(a.url, a.original_name || a.caption)}
          <div style="font-size:12px;margin-top:4px">${fileOpenLink(a.url, a.original_name, a.caption || a.original_name || "Открыть")}</div>
          ${canEdit ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteDrAttachment('${doc.id}','${a.id}')">Удалить</button>` : ""}
        </div>`).join("") || `<span class="muted">Нет фото</span>`}
    </div>
    ${canEdit ? `<label class="btn btn-secondary btn-sm" style="cursor:pointer;display:inline-flex;align-items:center;gap:6px">
        + Фото
        <input type="file" accept=".png,.jpg,.jpeg,.webp,.gif" multiple hidden onchange="uploadDrAttachments('${doc.id}', this.files)" />
      </label>` : ""}`;

  const canUploadPdf = !!doc.can_upload_deliverables;

  const deliverablesHtml = `
    <h3 class="card-title" style="margin-top:12px">PDF чертежей</h3>
    <p class="muted" style="margin:0 0 8px">Ответственный конструктор загружает готовые PDF (можно несколько).</p>
    <div class="approval-attach-list" style="display:flex;flex-direction:column;gap:6px;margin-bottom:8px">
      ${(doc.deliverables || []).map((a) => `
        <div class="approval-attach-item" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <span class="pill pill-ok">${fileOpenLink(a.url, a.original_name, a.original_name || "PDF")}</span>
          ${canUploadPdf ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteDrDeliverable('${doc.id}','${a.id}')">Удалить</button>` : ""}
        </div>`).join("") || `<span class="muted">PDF ещё не загружены</span>`}
    </div>
    ${canUploadPdf ? `<label class="btn btn-secondary btn-sm" style="cursor:pointer;display:inline-flex;align-items:center;gap:6px">
        + PDF
        <input type="file" accept=".pdf,application/pdf" multiple hidden onchange="uploadDrDeliverables('${doc.id}', this.files)" />
      </label>` : ""}`;

  const linesHtml = (doc.lines || []).map((ln, idx) => `
    <tr data-line-id="${ln.id}">
      <td>${idx + 1}</td>
      <td>${canAppB
        ? `<input class="input dr-line" data-f="drawing_no" value="${esc(ln.drawing_no || "")}" />`
        : esc(ln.drawing_no || "—")}</td>
      <td>${canAppB
        ? `<input class="input dr-line" data-f="division" value="${esc(ln.division || "")}" />`
        : esc(ln.division || "—")}</td>
      <td>${canAppB
        ? `<input class="input dr-line" data-f="revision" value="${esc(ln.revision || "")}" />`
        : esc(ln.revision || "—")}</td>
      <td>${canAppB
        ? `<input class="input dr-line" data-f="checked_note" value="${esc(ln.checked_note || "")}" />`
        : esc(ln.checked_note || "—")}</td>
      <td>${canAppB
        ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteDrLine('${doc.id}','${ln.id}')">×</button>`
        : ""}</td>
    </tr>`).join("");

  const designOpts = (meta.design_candidates || []).map((u) =>
    `<option value="${u.id}"${u.id === (doc.responsible_designer?.id || currentUser?.id) ? " selected" : ""}>${esc(u.short_name || u.display_name)}</option>`
  ).join("");

  const steps = drApprovalSteps(doc);
  const approvalsHtml = `<div class="card" style="padding:16px;margin-top:12px">
      <h3 class="card-title">Цепочка согласования · ${esc(doc.status_label || doc.status)}</h3>
      <div class="muted" style="margin-top:6px">Текущий этап: <strong>${esc(doc.status_label || doc.status)}</strong></div>
      ${docApprovalStepsHtml(steps, "dr")}
      ${formRevisionsHtml(doc.revisions)}
      ${doc.can_decide && !doc.can_assign_responsible ? `<div class="card approval-action-card" style="margin-top:12px">
        <h3 class="card-title">Ваше решение</h3>
        <div class="toolbar" style="gap:8px;margin-top:8px;flex-wrap:wrap">
          <input id="drDecideComment" class="input" placeholder="Комментарий (необяз.)" style="min-width:220px" />
          <button type="button" class="btn btn-primary" onclick="decideDr('${doc.id}','approved')">Согласовать</button>
          <button type="button" class="btn btn-danger" onclick="decideDr('${doc.id}','revision')">На доработку</button>
        </div>
      </div>` : ""}
      ${doc.can_assign_responsible ? `<div class="card approval-action-card" style="margin-top:12px">
        <h3 class="card-title">Назначить ответственного и согласовать</h3>
        <div class="toolbar" style="gap:8px;margin-top:8px;flex-wrap:wrap;align-items:center">
          <label class="field" style="margin:0"><span>Ответственный конструктор *</span>
            <select id="drResponsible" class="select">${designOpts || "<option value=\"\">— нет кандидатов —</option>"}</select>
          </label>
          <input id="drDecideComment" class="input" placeholder="Комментарий" style="min-width:180px" />
          <button type="button" class="btn btn-primary" onclick="decideDr('${doc.id}','approved')">Назначить и согласовать</button>
          <button type="button" class="btn btn-danger" onclick="decideDr('${doc.id}','revision')">На доработку</button>
        </div>
      </div>` : ""}
    </div>`;

  const editReqDecideHtml = editReqFlags.can_decide_edit_request && editReqFlags.pending_edit_request_id
    ? `<div class="card approval-action-card" style="padding:16px;margin-top:12px">
        <h3 class="card-title">Запрос на редактирование PDF</h3>
        <p class="muted" style="margin:0 0 8px">Ответственный конструктор просит дополнить PDF до вашего согласования.</p>
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          <button type="button" class="btn btn-primary btn-sm" onclick="decideEditRequest('${editReqFlags.pending_edit_request_id}','approved')">Разрешить редактирование</button>
          <button type="button" class="btn btn-danger btn-sm" onclick="decideEditRequest('${editReqFlags.pending_edit_request_id}','rejected')">Отклонить</button>
        </div>
      </div>`
    : "";

  const appBActions = canAppB
    ? `<div class="toolbar" style="gap:8px;margin-top:8px">
        <button type="button" class="btn btn-secondary btn-sm" onclick="addDrLine('${doc.id}')">+ Строка</button>
        <button type="button" class="btn btn-secondary" onclick="saveDrAppB('${doc.id}')">Сохранить</button>
        ${doc.can_submit_app_b ? `<button type="button" class="btn btn-primary" onclick="submitDrAppB('${doc.id}')">Отправить ведущему конструктору</button>` : ""}
        ${doc.can_finish_responsible_edit ? `<button type="button" class="btn btn-primary" onclick="finishDrEdit('${doc.id}')">Продолжить согласование</button>` : ""}
      </div>`
    : "";

  const confirmHtml = doc.can_confirm_initiator || doc.can_return_app_b
    ? `<div class="card" style="padding:16px;margin-top:12px">
        <h3 class="card-title">Подтверждение технологом</h3>
        <p class="muted">Проверьте приложение B и PDF. Подтвердите передачу конфигуратору или верните конструктору на доработку.</p>
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          <input id="drCloseComment" class="input" placeholder="Комментарий" style="min-width:220px" />
          ${doc.can_confirm_initiator ? `<button type="button" class="btn btn-primary" onclick="confirmDr('${doc.id}')">Подтвердить и передать конфигуратору</button>` : ""}
          ${doc.can_return_app_b ? `<button type="button" class="btn btn-danger" onclick="returnDrAppB('${doc.id}')">Вернуть на доработку</button>` : ""}
        </div>
      </div>`
    : "";

  const tdScanHtml = (doc.status === "await_tech_dir" || doc.has_td_scan)
    ? `<div class="card" style="padding:16px;margin-top:12px">
        <h3 class="card-title">Печать и подпись техдира</h3>
        <p class="muted">Инициатор скачивает Word, относит на подпись техническому директору и загружает скан в WireFlow.</p>
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          <button type="button" class="btn btn-secondary btn-sm" onclick="openDrDocx('${doc.id}', true)">Скачать Word</button>
          ${doc.has_td_scan
            ? `<a class="btn btn-secondary btn-sm" href="/api/dr/${doc.id}/td-scan" target="_blank" rel="noopener">Открыть скан</a>`
            : ""}
          ${doc.can_td_scan_upload ? `<label class="btn btn-primary btn-sm" style="cursor:pointer">
              Загрузить скан
              <input type="file" accept=".pdf,.png,.jpg,.jpeg,.webp,.gif" hidden onchange="uploadDrTdScan('${doc.id}', this.files[0])" />
            </label>` : ""}
        </div>
      </div>`
    : "";

  document.getElementById("pageContent").innerHTML = `
    <div class="pr-with-chat dr-with-chat">
    <div class="pr-with-chat-main">
    <div class="card form-stack" id="drDetailForm" style="padding:16px">
      <div style="display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between;align-items:flex-start">
        <div>
          <div class="muted">Запрос на разработку КТД</div>
          <h2 style="margin:0">${esc(doc.number)}</h2>
          <div style="margin-top:6px">${drStatusBadge(doc.status)} <span class="muted">${esc(doc.status_label || "")}</span></div>
          ${doc.ncr ? `<div class="muted" style="margin-top:6px">NCR:
            <button type="button" class="btn btn-link btn-sm" onclick="navigate('#ncr/${doc.ncr.id}')">${esc(doc.ncr.display_number)}</button></div>` : ""}
          ${doc.revision_comment ? `<p class="muted" style="color:var(--danger,#b00020)">Возврат: ${esc(doc.revision_comment)}</p>` : ""}
        </div>
        <div class="muted" style="text-align:right;font-size:13px">
          ${docMetaPersonLine("Инициатор", doc.initiator_short_name || doc.creator?.short_name, doc.created_at)}<br>
          Ответственный: ${esc(doc.responsible_designer?.display_name || doc.responsible_designer?.short_name || "—")}<br>
          ${doc.submitted_at ? `На согласовании с: ${formatDocDate(doc.submitted_at)}<br>` : ""}
          ${doc.closed_at ? `Закрыто: ${formatDocDate(doc.closed_at)}` : ""}
        </div>
      </div>

      <div class="grid-2">
        <label class="field"><span>Номер</span>
          <input class="input" id="drNumber" value="${esc(doc.number)}" ${canEdit ? "" : "disabled"} /></label>
        <label class="field"><span>Rev</span>
          <input class="input" id="drRev" value="${esc(doc.rev || "")}" ${canEdit ? "" : "disabled"} /></label>
      </div>
      ${techProjectsMultiHtml(meta.tech_projects || window._techProjects || [], doc.project_name || "", "drProject", !canEdit)}
      <label class="field"><span>NCR №</span>
        <input class="input" id="drNcrRef" value="${esc(doc.ncr_ref_text || "")}" ${canEdit ? "" : "disabled"} /></label>
      <label class="bom-dept-check"><input type="checkbox" id="drHasAppA" ${doc.has_appendix_a ? "checked" : ""} ${canEdit ? "" : "disabled"} /> Есть приложение A</label>
      <label class="field"><span>Техническое задание / описание</span>
        <textarea class="input" id="drSpec" rows="4" ${canEdit ? "" : "disabled"}>${esc(doc.spec_text || "")}</textarea></label>

      ${attachmentsHtml}

      <h3 class="card-title" style="margin-top:12px">Приложение B (результаты)</h3>
      <div style="overflow:auto">
        <table class="data-table dr-lines-table">
          <thead><tr><th>№</th><th>Обозначение чертежа</th><th>Дивизия</th><th>Ревизия</th><th>Отметка / примечание</th><th></th></tr></thead>
          <tbody id="drLinesBody">${linesHtml || `<tr><td colspan="6" class="muted">Нет строк</td></tr>`}</tbody>
        </table>
      </div>
      ${deliverablesHtml}
      ${appBActions}
      ${canEdit ? `<div class="toolbar" style="gap:8px;margin-top:12px">
        <button type="button" class="btn btn-secondary" onclick="saveDrDetail('${doc.id}')">Сохранить</button>
        ${canSubmit ? `<button type="button" class="btn btn-primary" onclick="submitDr('${doc.id}')">На согласование</button>` : ""}
        ${canFinishEdit ? `<button type="button" class="btn btn-primary" onclick="finishDrEdit('${doc.id}')">Продолжить согласование</button>` : ""}
      </div>` : ""}
    </div>
    ${approvalsHtml}
    ${editReqDecideHtml}
    ${tdScanHtml}
    ${confirmHtml}
    ${entityHistoryBlockHtml("dr", doc.id)}
    </div>
    ${entitySideChatHtml("dr", doc.id, doc.number, "Сообщение по ЗР КТД… Enter — отправить")}
    </div>`;
  mountEntitySideChat("dr", doc.id, doc.number);
  mountEntityHistory("dr", doc.id);
  mountDeletionRequestControls("dr", doc.id, doc.number);
}

function drCollectHeader() {
  const proj = collectTechProjectFields("drProject");
  return {
    number: document.getElementById("drNumber")?.value.trim() || "",
    ...proj,
    rev: document.getElementById("drRev")?.value.trim() || "",
    ncr_ref_text: document.getElementById("drNcrRef")?.value.trim() || "",
    has_appendix_a: !!document.getElementById("drHasAppA")?.checked,
    spec_text: document.getElementById("drSpec")?.value.trim() || "",
  };
}

async function saveDrLines(drId) {
  const rows = [...document.querySelectorAll("#drLinesBody tr[data-line-id]")];
  for (const tr of rows) {
    const lineId = tr.getAttribute("data-line-id");
    const body = {};
    tr.querySelectorAll(".dr-line").forEach((el) => {
      body[el.getAttribute("data-f")] = el.value;
    });
    await api(`/api/dr/${drId}/lines/${lineId}`, { method: "PATCH", body: JSON.stringify(body) });
  }
}

async function saveDrDetail(drId) {
  const body = drCollectHeader();
  const projErr = validateTechProjectFields(body);
  if (projErr) return toast(projErr, "error");
  try {
    await api(`/api/dr/${drId}`, { method: "PATCH", body: JSON.stringify(body) });
    toast("Сохранено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function saveDrAppB(drId) {
  try {
    await saveDrLines(drId);
    toast("Сохранено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function addDrLine(drId) {
  try {
    await saveDrLines(drId);
    await api(`/api/dr/${drId}/lines`, { method: "POST", body: JSON.stringify({}) });
    toast("Строка добавлена", "info");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function deleteDrLine(drId, lineId) {
  try {
    await api(`/api/dr/${drId}/lines/${lineId}`, { method: "DELETE" });
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function uploadDrDeliverables(drId, fileList) {
  const files = [...(fileList || [])].filter(Boolean);
  if (!files.length) return;
  try {
    for (const file of files) {
      const fd = new FormData();
      fd.append("file", file);
      await api(`/api/dr/${drId}/deliverables`, { method: "POST", body: fd });
    }
    toast(files.length > 1 ? `Добавлено PDF: ${files.length}` : "PDF добавлен", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function deleteDrDeliverable(drId, attId) {
  try {
    await api(`/api/dr/${drId}/deliverables/${attId}`, { method: "DELETE" });
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function uploadDrAttachment(drId, file) {
  if (!file) return;
  await uploadDrAttachments(drId, [file]);
}

async function uploadDrAttachments(drId, fileList) {
  const files = [...(fileList || [])].filter(Boolean);
  if (!files.length) return;
  try {
    for (const file of files) {
      const fd = new FormData();
      fd.append("file", file);
      await api(`/api/dr/${drId}/attachments`, { method: "POST", body: fd });
    }
    toast(files.length > 1 ? `Добавлено фото: ${files.length}` : "Фото добавлено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function deleteDrAttachment(drId, attId) {
  try {
    await api(`/api/dr/${drId}/attachments/${attId}`, { method: "DELETE" });
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function submitDr(drId) {
  const body = drCollectHeader();
  const projErr = validateTechProjectFields(body);
  if (projErr) return toast(projErr, "error");
  try {
    await api(`/api/dr/${drId}`, { method: "PATCH", body: JSON.stringify(body) });
    await api(`/api/dr/${drId}/submit`, { method: "POST", body: "{}" });
    toast("Отправлено на согласование", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function finishDrEdit(drId) {
  try {
    await saveDrDetail(drId);
    await api(`/api/dr/${drId}/finish-edit`, { method: "POST", body: "{}" });
    toast("Согласование продолжено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function decideDr(drId, decision) {
  const comment = document.getElementById("drDecideComment")?.value || "";
  const body = { decision, comment };
  if (decision === "approved") {
    const rid = document.getElementById("drResponsible")?.value;
    if (rid) body.responsible_id = rid;
  }
  try {
    await api(`/api/dr/${drId}/decide`, { method: "POST", body: JSON.stringify(body) });
    toast(decision === "approved" ? "Согласовано" : "Возвращено на доработку", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function submitDrAppB(drId) {
  try {
    await saveDrLines(drId);
    await api(`/api/dr/${drId}/submit-app-b`, { method: "POST", body: "{}" });
    toast("Отправлено ведущему конструктору", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function confirmDr(drId) {
  const comment = document.getElementById("drCloseComment")?.value || "";
  try {
    await api(`/api/dr/${drId}/confirm`, { method: "POST", body: JSON.stringify({ comment }) });
    toast("Передано конфигуратору", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function closeDr(drId) {
  return confirmDr(drId);
}

async function returnDrAppB(drId) {
  const comment = document.getElementById("drCloseComment")?.value || "";
  if (!comment.trim()) return toast("Укажите комментарий для возврата", "error");
  try {
    await api(`/api/dr/${drId}/return-app-b`, { method: "POST", body: JSON.stringify({ comment }) });
    toast("Приложение B возвращено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function openDrDocx(drId, download) {
  try {
    const label = window._drDoc?.number || drId;
    const res = await fetch(`/api/dr/${drId}/export.docx?_=${Date.now()}`, {
      credentials: "same-origin",
      headers: authHeaders(),
      cache: "no-store",
    });
    if (!res.ok) throw new Error("Не удалось получить Word");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    if (download) {
      const a = document.createElement("a");
      a.href = url;
      a.download = `${label}.docx`;
      a.click();
    } else {
      window.open(url, "_blank", "noopener");
    }
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function dwgStatusBadge(status) {
  const map = {
    draft: "pill-muted",
    await_lead: "pill-warn",
    await_tech: "pill-warn",
    await_configurator: "pill-accent",
    closed: "pill-ok",
  };
  const labels = {
    draft: "Черновик",
    await_lead: "У ведущего",
    await_tech: "У технолога",
    await_configurator: "У конфигуратора",
    closed: "Принято",
  };
  return `<span class="pill ${map[status] || "pill-muted"}">${esc(labels[status] || status)}</span>`;
}

const DWG_STATUS_RANK = {
  draft: 0,
  await_lead: 1,
  await_tech: 2,
  await_configurator: 3,
  closed: 4,
};

function dwgSortState() {
  const key = sessionStorage.getItem("dwgSortKey") || "";
  const dir = sessionStorage.getItem("dwgSortDir") === "desc" ? "desc" : "asc";
  const allowed = ["number", "title", "part_number", "drawing_type", "status", "author"];
  return { key: allowed.includes(key) ? key : "", dir };
}

function dwgSortValue(row, key) {
  if (key === "status") return DWG_STATUS_RANK[row.status] ?? 99;
  if (key === "author") return row.initiator_short_name || row.creator?.short_name || "";
  return row[key] || "";
}

function sortedDwgRows(rows) {
  const { key, dir } = dwgSortState();
  if (!key) return rows || [];
  const mul = dir === "desc" ? -1 : 1;
  return [...(rows || [])].sort((a, b) => {
    const av = dwgSortValue(a, key);
    const bv = dwgSortValue(b, key);
    if (typeof av === "number" && typeof bv === "number") return (av - bv) * mul;
    return String(av).localeCompare(String(bv), "ru", { numeric: true, sensitivity: "base" }) * mul;
  });
}

function dwgSortTh(key, label) {
  const { key: active, dir } = dwgSortState();
  const on = active === key;
  const mark = on ? (dir === "asc" ? "↑" : "↓") : "↕";
  return `<th><button type="button" class="sort-btn${on ? " is-active" : ""}" onclick="toggleDwgSort('${key}')">${esc(label)}<span class="sort-mark" aria-hidden="true">${mark}</span></button></th>`;
}

function toggleDwgSort(key) {
  const cur = dwgSortState();
  if (cur.key === key) {
    sessionStorage.setItem("dwgSortDir", cur.dir === "asc" ? "desc" : "asc");
  } else {
    sessionStorage.setItem("dwgSortKey", key);
    sessionStorage.setItem("dwgSortDir", "asc");
  }
  paintDwgBoard(window._dwgBoardRows || []);
}

function paintDwgBoard(rows) {
  const sorted = sortedDwgRows(rows);
  document.getElementById("pageContent").innerHTML = `
    <div class="page-head">
      <p class="page-subtitle muted">Лёгкая цепочка: конструктор → ведущий → технолог → конфигуратор. Нажмите заголовок колонки, чтобы отсортировать.</p>
    </div>
    <div class="card" style="padding:0;overflow:auto">
      <table class="data-table">
        <thead><tr>
          ${dwgSortTh("number", "Номер")}
          ${dwgSortTh("title", "Наименование")}
          ${dwgSortTh("part_number", "Парт-номер")}
          ${dwgSortTh("drawing_type", "Тип")}
          ${dwgSortTh("status", "Статус")}
          ${dwgSortTh("author", "Автор")}
        </tr></thead>
        <tbody>
          ${sorted.map((r) => `<tr class="clickable" onclick="openHashInNewWindow('#dwg/${r.id}')">
            <td>${esc(r.number)}</td>
            <td>${esc(r.title || "—")}</td>
            <td>${esc(r.part_number || "—")}</td>
            <td>${esc(r.drawing_type || "—")}</td>
            <td>${dwgStatusBadge(r.status)}</td>
            <td>${esc(r.initiator_short_name || r.creator?.short_name || "—")}</td>
          </tr>`).join("")}
        </tbody>
      </table>
    </div>`;
}

async function renderDwgBoard() {
  document.getElementById("pageTitle").textContent = "Чертежи";
  const canCreate = canCreateDwgClient();
  document.getElementById("headerActions").innerHTML = canCreate
    ? `<button type="button" class="btn btn-primary btn-sm" onclick="navigate('#dwg/new')">+ Новый чертёж</button>`
    : "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    if (currentUser && currentUser.can_dwg == null) {
      /* flags may appear after re-login */
    }
    const rows = await api("/api/dwg");
    window._dwgBoardRows = rows || [];
    if (!window._dwgBoardRows.length) {
      document.getElementById("pageContent").innerHTML = `<div class="empty-state">
        <h3>Чертежей пока нет</h3>
        <p class="muted">Конструктор создаёт заявку с PDF → ведущий → технолог → конфигуратор принимает.</p>
        ${canCreate ? `<button type="button" class="btn btn-primary" onclick="navigate('#dwg/new')">Создать первый</button>` : ""}
      </div>`;
      return;
    }
    paintDwgBoard(window._dwgBoardRows);
  } catch (e) {
    document.getElementById("pageContent").innerHTML =
      `<div class="empty-state"><p class="muted">${esc(e.message || "Нет доступа к чертежам")}</p></div>`;
  }
}

async function renderDwgEditor(dwgId) {
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const meta = await api("/api/dwg/meta");
    document.getElementById("pageTitle").textContent = dwgId ? "Чертёж" : "Новый чертёж";
    if (!dwgId) return renderDwgCreateForm(meta);
    const doc = await api(`/api/dwg/${dwgId}`);
    return renderDwgDetail(doc, meta);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
    navigate("#dwg");
  }
}

function dwgTechOptionsHtml(candidates, selectedId) {
  const list = candidates || [];
  if (!list.length) return `<option value="">— нет технологов —</option>`;
  return `<option value="">— выберите технолога —</option>${list.map((u) =>
    `<option value="${u.id}"${u.id === selectedId ? " selected" : ""}>${esc(u.short_name || u.display_name)}</option>`
  ).join("")}`;
}

function renderDwgCreateForm(meta) {
  window._dwgMeta = meta || {};
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#dwg')">← К списку</button>`;
  const skipsLead = !!meta?.skips_lead;
  const nextName = skipsLead
    ? (meta?.tech?.short_name || meta?.tech?.display_name || "технологу")
    : (meta?.lead?.short_name || meta?.lead?.display_name || "ведущему конструктору");
  const commentLabel = skipsLead ? "Комментарий технологу (необяз.)" : "Комментарий ведущему (необяз.)";
  const techPicker = skipsLead
    ? `<label class="field"><span>Технолог для проверки *</span>
        <select id="dwgTechAssignee" class="select">${dwgTechOptionsHtml(meta?.tech_candidates || [])}</select>
      </label>`
    : "";
  document.getElementById("pageContent").innerHTML = `
    <div class="card form-stack max-w-form" style="padding:16px">
      <p class="muted">${skipsLead
        ? `Вы ведущий / начальник отдела — после отправки документ сразу увидит ${esc(nextName)}.`
        : `После отправки документ увидит ${esc(nextName)}.`} PDF обязателен.</p>
      <label class="field"><span>Наименование *</span>
        <input id="dwgTitle" class="input" required placeholder="Например: Корпус блока питания" /></label>
      <div class="grid-2">
        <label class="field"><span>Парт-номер *</span>
          <input id="dwgPart" class="input" required placeholder="PN-…" /></label>
        <label class="field"><span>Тип *</span>
          <input id="dwgType" class="input" required placeholder="деталь / сборка / схема…" /></label>
      </div>
      <label class="field"><span>${esc(commentLabel)}</span>
        <textarea id="dwgComment" class="input" rows="3" placeholder="Коротко, если нужно что-то пояснить"></textarea></label>
      ${techPicker}
      <label class="field"><span>PDF *</span>
        <input id="dwgPdf" type="file" accept=".pdf,application/pdf" class="input" multiple />
        <span class="muted">Можно выбрать сразу несколько файлов.</span></label>
      <div class="toolbar" style="gap:8px">
        <button type="button" class="btn btn-primary" onclick="createDwgAndUpload(false)">Сохранить черновик</button>
        <button type="button" class="btn btn-secondary" onclick="createDwgAndUpload(true)">Создать и отправить</button>
      </div>
    </div>`;
}

async function createDwgAndUpload(submitAfter) {
  const title = document.getElementById("dwgTitle")?.value?.trim() || "";
  const part_number = document.getElementById("dwgPart")?.value?.trim() || "";
  const drawing_type = document.getElementById("dwgType")?.value?.trim() || "";
  const creator_comment = document.getElementById("dwgComment")?.value?.trim() || "";
  const files = [...(document.getElementById("dwgPdf")?.files || [])];
  if (!title || !part_number || !drawing_type) {
    toast("Заполните наименование, парт-номер и тип", "error");
    return;
  }
  if (!files.length) {
    toast("Выберите PDF", "error");
    return;
  }
  try {
    const doc = await api("/api/dwg", {
      method: "POST",
      body: JSON.stringify({ title, part_number, drawing_type, creator_comment }),
    });
    for (const file of files) {
      const fd = new FormData();
      fd.append("file", file);
      await api(`/api/dwg/${doc.id}/pdf`, { method: "POST", body: fd });
    }
    if (submitAfter) {
      const submitBody = { comment: creator_comment };
      if (window._dwgMeta?.skips_lead) {
        const techId = document.getElementById("dwgTechAssignee")?.value;
        if (!techId) return toast("Выберите технолога для проверки", "error");
        submitBody.tech_id = techId;
      }
      const submitted = await api(`/api/dwg/${doc.id}/submit`, {
        method: "POST",
        body: JSON.stringify(submitBody),
      });
      toast(
        submitted?.status === "await_tech" ? "Чертёж отправлен технологу" : "Чертёж отправлен ведущему",
        "success"
      );
    } else {
      toast("Черновик создан", "success");
    }
    navigate(`#dwg/${doc.id}`);
  } catch (e) {
    toast(e.message || "Не удалось создать", "error");
  }
}

function renderDwgDetail(doc, meta) {
  window._dwgDoc = doc;
  window._dwgMeta = meta || window._dwgMeta || {};
  const techCandidates = meta?.tech_candidates || window._dwgMeta?.tech_candidates || [];
  document.getElementById("pageTitle").textContent = doc.number;
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#dwg')">← К списку</button>
    ${doc.can_delete ? adminDeleteFormBtn(doc, "dwg") : ""}`;
  const canEdit = !!doc.can_edit;
  const dwgStatusText = { approved: "согласовано", revision: "на доработку", pending: "ожидает" };
  const approvalsHtml = (doc.approvals || []).length
    ? `<ul style="padding-left:18px;line-height:1.8;margin:0">
        ${(doc.approvals || []).map((a) => {
          const st = a.status === "approved" ? "✓" : a.status === "revision" ? "↺" : "…";
          const person = a.user?.short_name || a.user?.display_name || "—";
          return `<li><strong>${esc(a.role_label)}</strong>: ${sigMarkHtml(person, a.status === "approved")}
            · ${st} ${esc(dwgStatusText[a.status] || a.status)}
            · ${formatDocDate(a.decided_at)}
            ${a.comment ? `<div style="margin:2px 0 6px${a.status === "revision" ? ";color:var(--danger,#b00020)" : ""}">${esc(a.comment)}</div>` : ""}
            ${a.can_admin_reset ? `<button type="button" class="btn btn-link btn-sm" onclick="adminResetSignature('dwg','${esc(a.id)}','${esc(a.role_label)}')">Снять подпись</button>` : ""}</li>`;
        }).join("")}
      </ul>`
    : `<p class="muted" style="margin:0">Согласований пока нет</p>`;
  const revisionsHtml = formRevisionsHtml(doc.revisions);

  const decideRole = doc.can_decide_role;
  const decideLabel = decideRole === "configurator" ? "Принять" : (decideRole === "lead" ? "Передать технологу" : "Согласовать");
  const techPicker = doc.requires_tech_assignee
    ? `<label class="field" style="margin:0;min-width:260px;flex:1">
        <span>Технолог для проверки *</span>
        <select id="dwgTechAssignee" class="select">${dwgTechOptionsHtml(techCandidates, doc.tech?.id || "")}</select>
      </label>`
    : "";
  document.getElementById("pageContent").innerHTML = `
    <div class="pr-with-chat dwg-with-chat">
    <div class="pr-with-chat-main">
    <div class="card form-stack" id="dwgDetailForm" style="padding:16px">
      <div style="display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between;align-items:flex-start">
        <div>
          <div class="muted">Согласование чертежа</div>
          <h2 style="margin:0">${esc(doc.number)}</h2>
          <div style="margin-top:6px">${dwgStatusBadge(doc.status)} <span class="muted">${esc(doc.status_label || "")}</span></div>
          ${doc.revision_comment ? `<p class="muted" style="color:var(--danger,#b00020);margin:8px 0 0">Доработка: ${esc(doc.revision_comment)}</p>` : ""}
        </div>
        <div class="muted" style="text-align:right;font-size:13px">
          ${docMetaPersonLine("Автор", doc.initiator_short_name || doc.creator?.short_name, doc.created_at)}<br>
          Ведущий: ${esc(doc.lead?.short_name || doc.lead?.display_name || "—")}<br>
          Технолог: ${esc(doc.tech?.short_name || doc.tech?.display_name || "—")}<br>
          Конфигуратор: ${esc(doc.configurator?.short_name || doc.configurator?.display_name || "—")}<br>
          ${doc.submitted_at ? `Отправлено: ${formatDocDate(doc.submitted_at)}` : ""}
        </div>
      </div>

      <label class="field"><span>Наименование</span>
        <input class="input" id="dwgTitle" value="${esc(doc.title || "")}" ${canEdit ? "" : "disabled"} /></label>
      <div class="grid-2">
        <label class="field"><span>Парт-номер</span>
          <input class="input" id="dwgPart" value="${esc(doc.part_number || "")}" ${canEdit ? "" : "disabled"} /></label>
        <label class="field"><span>Тип</span>
          <input class="input" id="dwgType" value="${esc(doc.drawing_type || "")}" ${canEdit ? "" : "disabled"} /></label>
      </div>
      ${canEdit && (doc.status === "draft" || doc.status === "await_lead") ? `<label class="field"><span>${doc.skips_lead_on_submit ? "Комментарий технологу (необяз.)" : "Комментарий ведущему (необяз.)"}</span>
        <textarea class="input" id="dwgComment" rows="2">${esc(doc.creator_comment || "")}</textarea></label>` : ""}
      ${doc.status === "await_lead" && canEdit ? `<p class="muted" style="margin:0">Пока ведущий не согласовал, можно поправить наименование, парт-номер, тип, комментарий и PDF.</p>` : ""}
      ${doc.creator_comment && !(canEdit && (doc.status === "draft" || doc.status === "await_lead")) ? `<p class="muted"><strong>От конструктора:</strong> ${esc(doc.creator_comment)}</p>` : ""}
      ${doc.lead_comment ? `<p class="muted"><strong>От ведущего:</strong> ${esc(doc.lead_comment)}</p>` : ""}
      ${doc.tech_comment ? `<p class="muted"><strong>От технолога:</strong> ${esc(doc.tech_comment)}</p>` : ""}

      <div class="card" style="padding:12px;background:var(--surface-muted,#f6f7f9)">
        <h3 class="card-title" style="margin-top:0">PDF</h3>
        ${(doc.pdfs || []).length
          ? (doc.pdfs || []).map((file) => `<div class="toolbar" style="gap:8px;flex-wrap:wrap;margin-bottom:6px">
              <button type="button" class="btn btn-secondary btn-sm" onclick='openDwgFile(${JSON.stringify(file.url)}, ${JSON.stringify(file.name || "drawing.pdf")}, false)'>Открыть</button>
              <button type="button" class="btn btn-secondary btn-sm" onclick='openDwgFile(${JSON.stringify(file.url)}, ${JSON.stringify(file.name || "drawing.pdf")}, true)'>Скачать</button>
              <span class="muted">${esc(file.name || "drawing.pdf")}</span>
              ${doc.can_upload_pdf && file.id ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteDwgPdf('${doc.id}','${file.id}')">Удалить</button>` : ""}
            </div>`).join("")
          : `<p class="muted" style="margin:0">Файлы ещё не загружены</p>`}
        ${doc.can_upload_pdf ? `<label class="btn btn-secondary btn-sm" style="margin-top:10px;cursor:pointer">
            Добавить PDF
            <input type="file" accept=".pdf,application/pdf" multiple hidden onchange="uploadDwgPdf('${doc.id}', this.files)" />
          </label>` : ""}
      </div>

      <div class="card" style="padding:12px">
        <h3 class="card-title" style="margin-top:0">Цепочка</h3>
        ${approvalsHtml}
        ${revisionsHtml}
      </div>

      <div class="toolbar" style="gap:8px;flex-wrap:wrap;align-items:flex-end">
        ${canEdit ? `<button type="button" class="btn btn-secondary" onclick="saveDwg('${doc.id}')">Сохранить</button>` : ""}
        ${doc.can_submit ? `<button type="button" class="btn btn-primary" onclick="submitDwg('${doc.id}')">${doc.skips_lead_on_submit ? "Отправить технологу" : "Отправить ведущему"}</button>` : ""}
        ${doc.can_recall ? `<button type="button" class="btn btn-secondary" onclick="recallDwg('${doc.id}')">Отозвать у технолога</button>` : ""}
        ${techPicker}
        ${doc.can_decide ? `
          <input id="dwgDecideComment" class="input" placeholder="Комментарий (необяз.; для доработки — обязателен)" style="min-width:240px;flex:1" />
          <button type="button" class="btn btn-primary" onclick="decideDwg('${doc.id}','approved')">${decideLabel}</button>
          <button type="button" class="btn btn-danger" onclick="decideDwg('${doc.id}','revision')">На доработку</button>` : ""}
      </div>
    </div>
    ${entityHistoryBlockHtml("dwg", doc.id)}
    </div>
    ${entitySideChatHtml("dwg", doc.id, doc.number, "Сообщение по чертежу… Enter — отправить")}
    </div>`;
  mountEntitySideChat("dwg", doc.id, doc.number);
  mountEntityHistory("dwg", doc.id);
  mountDeletionRequestControls("dwg", doc.id, doc.number);
  mountEditRequestControls("dwg", doc.id, doc.number);
}

async function saveDwg(id) {
  try {
    const body = {
      title: document.getElementById("dwgTitle")?.value || "",
      part_number: document.getElementById("dwgPart")?.value || "",
      drawing_type: document.getElementById("dwgType")?.value || "",
    };
    const c = document.getElementById("dwgComment");
    if (c) body.creator_comment = c.value || "";
    await api(`/api/dwg/${id}`, { method: "PATCH", body: JSON.stringify(body) });
    toast("Сохранено", "success");
    renderDwgEditor(id);
  } catch (e) {
    toast(e.message || "Ошибка сохранения", "error");
  }
}

async function uploadDwgPdf(id, fileList) {
  const files = [...(fileList || [])].filter(Boolean);
  if (!files.length) return;
  try {
    for (const file of files) {
      const fd = new FormData();
      fd.append("file", file);
      await api(`/api/dwg/${id}/pdf`, { method: "POST", body: fd });
    }
    toast(files.length > 1 ? `Добавлено PDF: ${files.length}` : "PDF добавлен", "success");
    renderDwgEditor(id);
  } catch (e) {
    toast(e.message || "Не удалось загрузить PDF", "error");
  }
}

async function deleteDwgPdf(id, pdfId) {
  if (!await confirmModal("Удалить этот PDF из чертежа?", "Удалить", true)) return;
  try {
    await api(`/api/dwg/${id}/pdf/${pdfId}`, { method: "DELETE" });
    toast("PDF удалён", "success");
    renderDwgEditor(id);
  } catch (e) {
    toast(e.message || "Не удалось удалить PDF", "error");
  }
}

async function submitDwg(id) {
  try {
    await saveDwgSilent(id);
    const comment = document.getElementById("dwgComment")?.value || "";
    const body = { comment };
    if (window._dwgDoc?.requires_tech_assignee) {
      const techId = document.getElementById("dwgTechAssignee")?.value;
      if (!techId) return toast("Выберите технолога для проверки", "error");
      body.tech_id = techId;
    }
    const submitted = await api(`/api/dwg/${id}/submit`, { method: "POST", body: JSON.stringify(body) });
    toast(
      submitted?.status === "await_tech" ? "Отправлено технологу" : "Отправлено ведущему",
      "success"
    );
    renderDwgEditor(id);
  } catch (e) {
    toast(e.message || "Не удалось отправить", "error");
  }
}

async function saveDwgSilent(id) {
  const form = document.getElementById("dwgDetailForm");
  if (!form || !window._dwgDoc?.can_edit) return;
  const body = {
    title: document.getElementById("dwgTitle")?.value || "",
    part_number: document.getElementById("dwgPart")?.value || "",
    drawing_type: document.getElementById("dwgType")?.value || "",
  };
  const c = document.getElementById("dwgComment");
  if (c) body.creator_comment = c.value || "";
  await api(`/api/dwg/${id}`, { method: "PATCH", body: JSON.stringify(body) });
}

async function recallDwg(id) {
  if (!await confirmModal("Забрать чертёж у технолога? Его согласование снимется, можно будет заменить PDF и отправить снова.", "Отозвать", true)) return;
  try {
    await api(`/api/dwg/${id}/recall`, { method: "POST", body: "{}" });
    toast("Чертёж возвращён вам", "success");
    renderDwgEditor(id);
  } catch (e) {
    toast(e.message || "Не удалось отозвать", "error");
  }
}

async function decideDwg(id, decision) {
  const comment = document.getElementById("dwgDecideComment")?.value || "";
  if (decision === "revision" && !comment.trim()) {
    toast("Для доработки укажите комментарий", "error");
    return;
  }
  try {
    if (window._dwgDoc?.can_edit) await saveDwgSilent(id);
    const body = { decision, comment };
    if (decision === "approved" && document.getElementById("dwgTechAssignee")) {
      const techId = document.getElementById("dwgTechAssignee")?.value;
      if (!techId) return toast("Выберите технолога для проверки", "error");
      body.tech_id = techId;
    }
    await api(`/api/dwg/${id}/decide`, {
      method: "POST",
      body: JSON.stringify(body),
    });
    toast(decision === "approved" ? "Решение сохранено" : "Возвращено на доработку", "success");
    renderDwgEditor(id);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

/** Модалка веб-камеры → POST /api/face/verify → face_token. Возвращает token или null. */
function openFaceVerifyModal({ title, hint } = {}) {
  return new Promise((resolve) => {
    let stream = null;
    let settled = false;
    const prevClose = window.closeModal;

    const finish = (token) => {
      if (settled) return;
      settled = true;
      try {
        (stream?.getTracks?.() || []).forEach((t) => t.stop());
      } catch (_) {}
      window.closeModal = prevClose;
      prevClose();
      resolve(token || null);
    };

    const camHelp = `Если камера не открылась:
1) в адресной строке нажмите на замок → «Камера» → Разрешить;
2) Windows → Параметры → Конфиденциальность → Камера — доступ включён;
3) закройте Teams/Zoom, если камера занята.`;

    openModal(
      title || "Проверка лица",
      `<div class="form-stack">
        <p class="muted" style="margin:0">${esc(hint || "Посмотрите в камеру и нажмите «Проверить».")}</p>
        <div style="position:relative;background:#111;border-radius:10px;overflow:hidden;aspect-ratio:4/3;max-height:320px">
          <video id="faceCamVideo" autoplay playsinline muted style="width:100%;height:100%;object-fit:cover;transform:scaleX(-1)"></video>
          <canvas id="faceCamCanvas" hidden></canvas>
        </div>
        <p id="faceCamStatus" class="muted" style="margin:0;min-height:1.2em;white-space:pre-line">Включение камеры…</p>
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          <button type="button" class="btn btn-secondary btn-sm" id="faceCamRetry">Запросить камеру снова</button>
          <label class="btn btn-secondary btn-sm" style="cursor:pointer;margin:0">
            Загрузить фото с диска
            <input id="faceCamFile" type="file" accept="image/*" capture="user" hidden />
          </label>
        </div>
      </div>`,
      `<button type="button" class="btn btn-secondary" id="faceCamCancel">Отмена</button>
       <button type="button" class="btn btn-primary" id="faceCamCapture" disabled>Проверить и подписать</button>`
    );

    const video = document.getElementById("faceCamVideo");
    const statusEl = document.getElementById("faceCamStatus");
    const btnCap = document.getElementById("faceCamCapture");
    const btnCancel = document.getElementById("faceCamCancel");
    const btnRetry = document.getElementById("faceCamRetry");
    const fileInput = document.getElementById("faceCamFile");

    const setStatus = (msg) => {
      if (statusEl) statusEl.textContent = msg;
    };

    const faceErrorText = (err) => {
      const name = err?.name || "";
      const msg = String(err?.message || err || "");
      if (name === "NotAllowedError" || /permissiondenied|permission denied|notallowed/i.test(msg)) {
        return `Доступ к камере запрещён.\n${camHelp}`;
      }
      if (name === "NotFoundError" || /notfound|requested device not found/i.test(msg)) {
        return "Камера не найдена. Подключите веб-камеру.";
      }
      if (name === "NotReadableError" || /could not start|in use|занят/i.test(msg)) {
        return "Камера занята другим приложением. Закройте Teams/Zoom и нажмите «Запросить камеру снова».";
      }
      if (name === "SecurityError" || /secure context|https/i.test(msg)) {
        return "Камера доступна только по HTTPS.";
      }
      return msg || "Не удалось открыть камеру";
    };

    const startCamera = async () => {
      try {
        try {
          (stream?.getTracks?.() || []).forEach((t) => t.stop());
        } catch (_) {}
        stream = null;
        if (!navigator.mediaDevices?.getUserMedia) {
          throw new Error("Камера недоступна в этом браузере (нужен HTTPS)");
        }
        setStatus("Запрос доступа к камере…");
        stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: "user", width: { ideal: 1280 }, height: { ideal: 720 } },
          audio: false,
        });
        if (video) {
          video.srcObject = stream;
          await video.play().catch(() => {});
        }
        setStatus("Камера готова. Смотрите прямо в объектив.");
        if (btnCap) btnCap.disabled = false;
      } catch (e) {
        setStatus(faceErrorText(e));
        toast("Разрешите доступ к камере для этого сайта", "error");
        if (btnCap) btnCap.disabled = true;
      }
    };

    const verifyDataUrl = async (dataUrl) => {
      if (btnCap) btnCap.disabled = true;
      setStatus("Проверка…");
      try {
        const res = await api("/api/face/verify", {
          method: "POST",
          body: JSON.stringify({ image_base64: dataUrl }),
          timeout: 45000,
        });
        if (!res.face_token) throw new Error("Сервер не выдал face_token");
        setStatus("Лицо подтверждено");
        toast("Лицо подтверждено", "success");
        finish(res.face_token);
      } catch (e) {
        setStatus(e.message || "Не удалось подтвердить");
        toast(e.message || "Лицо не подтверждено", "error");
        if (btnCap) btnCap.disabled = !(stream && video?.videoWidth);
      }
    };

    btnCancel?.addEventListener("click", () => finish(null));
    btnRetry?.addEventListener("click", () => startCamera());
    fileInput?.addEventListener("change", async () => {
      const file = fileInput.files?.[0];
      if (!file) return;
      try {
        const dataUrl = await new Promise((res, rej) => {
          const reader = new FileReader();
          reader.onload = () => res(String(reader.result || ""));
          reader.onerror = () => rej(new Error("Не удалось прочитать файл"));
          reader.readAsDataURL(file);
        });
        await verifyDataUrl(dataUrl);
      } catch (e) {
        toast(e.message || "Файл не принят", "error");
      } finally {
        fileInput.value = "";
      }
    });

    window.closeModal = function faceAwareClose() {
      window.closeModal = prevClose;
      if (!settled) {
        try { (stream?.getTracks?.() || []).forEach((t) => t.stop()); } catch (_) {}
        settled = true;
        prevClose();
        resolve(null);
        return;
      }
      prevClose();
    };

    startCamera();

    btnCap?.addEventListener("click", async () => {
      try {
        const canvas = document.getElementById("faceCamCanvas");
        if (!video || !canvas) throw new Error("Нет камеры");
        if (!video.videoWidth) throw new Error("Сначала разрешите камеру");
        const w = video.videoWidth || 640;
        const h = video.videoHeight || 480;
        canvas.width = w;
        canvas.height = h;
        canvas.getContext("2d").drawImage(video, 0, 0, w, h);
        await verifyDataUrl(canvas.toDataURL("image/jpeg", 0.92));
      } catch (e) {
        setStatus(e.message || "Не удалось снять кадр");
        toast(e.message || "Ошибка камеры", "error");
        if (btnCap) btnCap.disabled = false;
      }
    });
  });
}

async function openDwgFile(url, name, download) {
  try {
    const filename = name || "drawing.pdf";
    if (download) {
      await downloadBlob(url, filename);
      return;
    }
    const res = await fetch(url, { credentials: "same-origin", headers: authHeaders() });
    if (!res.ok) throw new Error("Не удалось открыть PDF");
    const blob = await res.blob();
    const blobUrl = URL.createObjectURL(blob);
    window.open(blobUrl, "_blank", "noopener");
    setTimeout(() => URL.revokeObjectURL(blobUrl), 60_000);
  } catch (e) {
    toast(e.message || "Ошибка PDF", "error");
  }
}

async function openDwgPdf(id, download) {
  const file = (window._dwgDoc?.pdfs || [])[0];
  const url = file?.url || `/api/dwg/${id}/pdf`;
  const name = file?.name || window._dwgDoc?.pdf_name || `DWG-${id}.pdf`;
  return openDwgFile(url, name, download);
}

function rlStatusBadge(status) {
  const map = {
    draft: "pill-muted",
    await_lead: "pill-warn",
    await_configurator: "pill-accent",
    closed: "pill-ok",
  };
  return `<span class="pill ${map[status] || "pill-muted"}">${esc(status || "")}</span>`;
}

async function renderRedlineBoard() {
  document.getElementById("pageTitle").textContent = "Red Line";
  const canCreate = canCreateRedlineClient();
  document.getElementById("headerActions").innerHTML = canCreate
    ? `<button type="button" class="btn btn-primary btn-sm" onclick="navigate('#redline/new')">+ Новый Red Line</button>`
    : "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const rows = await api("/api/redline");
    if (!(rows || []).length) {
      document.getElementById("pageContent").innerHTML = `<div class="empty-state">
        <h3>Red Line пока нет</h3>
        <p class="muted">Технолог создаёт заявку с PDF → ведущий конструктор → конфигуратор принимает.</p>
        ${canCreate ? `<button type="button" class="btn btn-primary" onclick="navigate('#redline/new')">Создать первый</button>` : ""}
      </div>`;
      return;
    }
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head">
        <p class="page-subtitle muted">Технолог → ведущий конструктор → конфигуратор</p>
      </div>
      <div class="card" style="padding:0;overflow:auto">
        <table class="table">
          <thead><tr>
            <th>Номер</th><th>Наименование</th><th>Парт-номер</th><th>Тип</th><th>Статус</th><th>Автор</th>
          </tr></thead>
          <tbody>
            ${(rows || []).map((r) => `<tr class="clickable" onclick="navigate('#redline/${r.id}')">
              <td>${esc(r.number)}</td>
              <td>${esc(r.title || "—")}</td>
              <td>${esc(r.part_number || "—")}</td>
              <td>${esc(r.drawing_type || "—")}</td>
              <td>${rlStatusBadge(r.status)}</td>
              <td>${esc(r.initiator_short_name || r.creator?.short_name || "—")}</td>
            </tr>`).join("")}
          </tbody>
        </table>
      </div>`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML =
      `<div class="empty-state"><p class="muted">${esc(e.message || "Нет доступа")}</p></div>`;
  }
}

async function renderRedlineEditor(rlId) {
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const meta = await api("/api/redline/meta");
    document.getElementById("pageTitle").textContent = rlId ? "Red Line" : "Новый Red Line";
    if (!rlId) return renderRedlineCreateForm(meta);
    const doc = await api(`/api/redline/${rlId}`);
    return renderRedlineDetail(doc, meta);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
    navigate("#redline");
  }
}

function renderRedlineCreateForm(meta) {
  window._rlMeta = meta || {};
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#redline')">← К списку</button>`;
  const nextName = meta?.lead?.short_name || meta?.lead?.display_name || "ведущему конструктору";
  document.getElementById("pageContent").innerHTML = `
    <div class="card form-stack max-w-form" style="padding:16px">
      <p class="muted">После отправки документ увидит ${esc(nextName)}. В конец наименования автоматически добавится «redline». PDF обязателен.</p>
      <label class="field"><span>Наименование чертежа *</span>
        <input id="rlTitle" class="input" required placeholder="Например: Корпус блока питания" /></label>
      <div class="grid-2">
        <label class="field"><span>Парт-номер *</span>
          <input id="rlPart" class="input" required placeholder="PN-…" /></label>
        <label class="field"><span>Тип *</span>
          <input id="rlType" class="input" required placeholder="деталь / сборка / схема…" /></label>
      </div>
      <label class="field"><span>Комментарий ведущему (необяз.)</span>
        <textarea id="rlComment" class="input" rows="3" placeholder="Коротко, если нужно что-то пояснить"></textarea></label>
      <label class="field"><span>PDF *</span>
        <input id="rlPdf" type="file" accept=".pdf,application/pdf" class="input" /></label>
      <div class="toolbar" style="gap:8px">
        <button type="button" class="btn btn-primary" onclick="createRedlineAndUpload(false)">Сохранить черновик</button>
        <button type="button" class="btn btn-secondary" onclick="createRedlineAndUpload(true)">Создать и отправить</button>
      </div>
    </div>`;
}

async function createRedlineAndUpload(submitAfter) {
  const title = document.getElementById("rlTitle")?.value?.trim() || "";
  const part_number = document.getElementById("rlPart")?.value?.trim() || "";
  const drawing_type = document.getElementById("rlType")?.value?.trim() || "";
  const creator_comment = document.getElementById("rlComment")?.value?.trim() || "";
  const file = document.getElementById("rlPdf")?.files?.[0];
  if (!title || !part_number || !drawing_type) {
    toast("Заполните наименование, парт-номер и тип", "error");
    return;
  }
  if (!file) {
    toast("Выберите PDF", "error");
    return;
  }
  try {
    const doc = await api("/api/redline", {
      method: "POST",
      body: JSON.stringify({ title, part_number, drawing_type, creator_comment }),
    });
    const fd = new FormData();
    fd.append("file", file);
    await api(`/api/redline/${doc.id}/pdf`, { method: "POST", body: fd });
    if (submitAfter) {
      await api(`/api/redline/${doc.id}/submit`, {
        method: "POST",
        body: JSON.stringify({ comment: creator_comment }),
      });
      toast("Red Line отправлен ведущему", "success");
    } else {
      toast("Черновик создан", "success");
    }
    navigate(`#redline/${doc.id}`);
  } catch (e) {
    toast(e.message || "Не удалось создать", "error");
  }
}

function renderRedlineDetail(doc, meta) {
  window._rlDoc = doc;
  window._rlMeta = meta || window._rlMeta || {};
  document.getElementById("pageTitle").textContent = doc.number;
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#redline')">← К списку</button>
    ${doc.can_delete ? `<button type="button" class="btn btn-danger btn-sm" onclick="deleteRedline('${doc.id}')">Удалить</button>` : ""}`;
  const canEdit = !!doc.can_edit;
  const approvalsHtml = (doc.approvals || []).length
    ? `<ul style="padding-left:18px;line-height:1.8;margin:0">
        ${(doc.approvals || []).map((a) => {
          const st = a.status === "approved" ? "✓" : a.status === "revision" ? "↺" : "…";
          const person = a.user?.short_name || a.user?.display_name || "—";
          return `<li><strong>${esc(a.role_label)}</strong>: ${sigMarkHtml(person, a.status === "approved")}
            · ${st} ${esc(a.status)}
            · ${formatDocDate(a.decided_at)}
            ${a.comment ? ` · ${esc(a.comment)}` : ""}</li>`;
        }).join("")}
      </ul>`
    : `<p class="muted" style="margin:0">Согласований пока нет</p>`;

  const decideRole = doc.can_decide_role;
  const decideLabel = decideRole === "configurator" ? "Принять" : "Согласовать";
  document.getElementById("pageContent").innerHTML = `
    <div class="pr-with-chat rl-with-chat">
    <div class="pr-with-chat-main">
    <div class="card form-stack" id="rlDetailForm" style="padding:16px">
      <div style="display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between;align-items:flex-start">
        <div>
          <div class="muted">Red Line</div>
          <h2 style="margin:0">${esc(doc.number)}</h2>
          <div style="margin-top:6px">${rlStatusBadge(doc.status)} <span class="muted">${esc(doc.status_label || "")}</span></div>
          ${doc.revision_comment ? `<p class="muted" style="color:var(--danger,#b00020);margin:8px 0 0">Доработка: ${esc(doc.revision_comment)}</p>` : ""}
        </div>
        <div class="muted" style="text-align:right;font-size:13px">
          ${docMetaPersonLine("Автор", doc.initiator_short_name || doc.creator?.short_name, doc.created_at)}<br>
          Ведущий: ${esc(doc.lead?.short_name || doc.lead?.display_name || "—")}<br>
          Конфигуратор: ${esc(doc.configurator?.short_name || doc.configurator?.display_name || "—")}<br>
          ${doc.submitted_at ? `Отправлено: ${formatDocDate(doc.submitted_at)}` : ""}
        </div>
      </div>

      <label class="field"><span>Наименование</span>
        <input class="input" id="rlTitle" value="${esc(doc.title || "")}" ${canEdit ? "" : "disabled"} /></label>
      <div class="grid-2">
        <label class="field"><span>Парт-номер</span>
          <input class="input" id="rlPart" value="${esc(doc.part_number || "")}" ${canEdit ? "" : "disabled"} /></label>
        <label class="field"><span>Тип</span>
          <input class="input" id="rlType" value="${esc(doc.drawing_type || "")}" ${canEdit ? "" : "disabled"} /></label>
      </div>
      ${doc.status === "draft" ? `<label class="field"><span>Комментарий ведущему (необяз.)</span>
        <textarea class="input" id="rlComment" rows="2">${esc(doc.creator_comment || "")}</textarea></label>` : ""}
      ${doc.creator_comment && doc.status !== "draft" ? `<p class="muted"><strong>От технолога:</strong> ${esc(doc.creator_comment)}</p>` : ""}
      ${doc.lead_comment ? `<p class="muted"><strong>От ведущего:</strong> ${esc(doc.lead_comment)}</p>` : ""}

      <div class="card" style="padding:12px;background:var(--surface-muted,#f6f7f9)">
        <h3 class="card-title" style="margin-top:0">PDF</h3>
        ${doc.has_pdf
          ? `<div class="toolbar" style="gap:8px;flex-wrap:wrap">
              <button type="button" class="btn btn-secondary btn-sm" onclick="openRedlinePdf('${doc.id}', false)">Открыть</button>
              <button type="button" class="btn btn-secondary btn-sm" onclick="openRedlinePdf('${doc.id}', true)">Скачать</button>
              <span class="muted">${esc(doc.pdf_name || "redline.pdf")}</span>
            </div>`
          : `<p class="muted" style="margin:0">Файл ещё не загружен</p>`}
        ${doc.can_upload_pdf ? `<label class="btn btn-secondary btn-sm" style="margin-top:10px;cursor:pointer">
            ${doc.has_pdf ? "Заменить PDF" : "Загрузить PDF"}
            <input type="file" accept=".pdf,application/pdf" hidden onchange="uploadRedlinePdf('${doc.id}', this.files[0])" />
          </label>` : ""}
      </div>

      <div class="card" style="padding:12px">
        <h3 class="card-title" style="margin-top:0">Цепочка</h3>
        ${approvalsHtml}
        ${formRevisionsHtml(doc.revisions)}
      </div>

      <div class="toolbar" style="gap:8px;flex-wrap:wrap;align-items:flex-end">
        ${canEdit ? `<button type="button" class="btn btn-secondary" onclick="saveRedline('${doc.id}')">Сохранить</button>` : ""}
        ${doc.can_submit ? `<button type="button" class="btn btn-primary" onclick="submitRedline('${doc.id}')">Отправить ведущему</button>` : ""}
        ${doc.can_decide ? `
          <input id="rlDecideComment" class="input" placeholder="Комментарий (необяз.; для доработки — обязателен)" style="min-width:240px;flex:1" />
          <button type="button" class="btn btn-primary" onclick="decideRedline('${doc.id}','approved')">${decideLabel}</button>
          <button type="button" class="btn btn-danger" onclick="decideRedline('${doc.id}','revision')">На доработку</button>` : ""}
      </div>
    </div>
    ${entityHistoryBlockHtml("redline", doc.id)}
    </div>
    ${entitySideChatHtml("redline", doc.id, doc.number, "Сообщение по Red Line… Enter — отправить")}
    </div>`;
  mountEntitySideChat("redline", doc.id, doc.number);
  mountEntityHistory("redline", doc.id);
}

async function saveRedline(id) {
  try {
    const body = {
      title: document.getElementById("rlTitle")?.value || "",
      part_number: document.getElementById("rlPart")?.value || "",
      drawing_type: document.getElementById("rlType")?.value || "",
    };
    const c = document.getElementById("rlComment");
    if (c) body.creator_comment = c.value || "";
    await api(`/api/redline/${id}`, { method: "PATCH", body: JSON.stringify(body) });
    toast("Сохранено", "success");
    renderRedlineEditor(id);
  } catch (e) {
    toast(e.message || "Ошибка сохранения", "error");
  }
}

async function uploadRedlinePdf(id, file) {
  if (!file) return;
  try {
    const fd = new FormData();
    fd.append("file", file);
    await api(`/api/redline/${id}/pdf`, { method: "POST", body: fd });
    toast("PDF загружен", "success");
    renderRedlineEditor(id);
  } catch (e) {
    toast(e.message || "Не удалось загрузить PDF", "error");
  }
}

async function submitRedline(id) {
  try {
    await saveRedlineSilent(id);
    const comment = document.getElementById("rlComment")?.value || "";
    await api(`/api/redline/${id}/submit`, { method: "POST", body: JSON.stringify({ comment }) });
    toast("Отправлено ведущему", "success");
    renderRedlineEditor(id);
  } catch (e) {
    toast(e.message || "Не удалось отправить", "error");
  }
}

async function saveRedlineSilent(id) {
  const form = document.getElementById("rlDetailForm");
  if (!form || !window._rlDoc?.can_edit) return;
  const body = {
    title: document.getElementById("rlTitle")?.value || "",
    part_number: document.getElementById("rlPart")?.value || "",
    drawing_type: document.getElementById("rlType")?.value || "",
  };
  const c = document.getElementById("rlComment");
  if (c) body.creator_comment = c.value || "";
  await api(`/api/redline/${id}`, { method: "PATCH", body: JSON.stringify(body) });
}

async function decideRedline(id, decision) {
  const comment = document.getElementById("rlDecideComment")?.value || "";
  if (decision === "revision" && !comment.trim()) {
    toast("Для доработки укажите комментарий", "error");
    return;
  }
  try {
    await api(`/api/redline/${id}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision, comment }),
    });
    toast(decision === "approved" ? "Решение сохранено" : "Возвращено на доработку", "success");
    renderRedlineEditor(id);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function deleteRedline(id) {
  if (!await confirmModal("Удалить черновик Red Line?", "Удалить", true)) return;
  try {
    await api(`/api/redline/${id}`, { method: "DELETE" });
    toast("Удалено", "success");
    navigate("#redline");
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function openRedlinePdf(id, download) {
  try {
    const name = window._rlDoc?.pdf_name || `RL-${id}.pdf`;
    if (download) {
      await downloadBlob(`/api/redline/${id}/pdf`, name);
      return;
    }
    const res = await fetch(`/api/redline/${id}/pdf`, { credentials: "same-origin", headers: authHeaders() });
    if (!res.ok) throw new Error("Не удалось открыть PDF");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    window.open(url, "_blank", "noopener");
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (e) {
    toast(e.message || "Ошибка PDF", "error");
  }
}

function rwStatusBadge(status) {
  const map = {
    draft: "pill-muted",
    await_otk_head: "pill-warn",
    await_pm: "pill-warn",
    await_tech_dir: "pill-warn",
    await_workshop: "pill-warn",
    await_master: "pill-accent",
    await_qc: "pill-accent",
    closed: "pill-ok",
  };
  const labels = {
    draft: "Черновик",
    await_otk_head: "Глава ОТК",
    await_pm: "ПМ",
    await_tech_dir: "Техдир",
    await_workshop: "Нач. цеха",
    await_master: "Мастер",
    await_qc: "ОТК",
    closed: "Закрыто",
  };
  return `<span class="pill ${map[status] || "pill-muted"}">${esc(labels[status] || status)}</span>`;
}

function rwBoardItems(rows) {
  return (rows || []).map((r) => {
    const holder = r.current_holder || {};
    const holderLabel = holder.label || (holder.role && holder.name ? `${holder.role} / ${holder.name}` : (holder.role || holder.name || ""));
    return {
      ...r,
      kind: "rw",
      initiator_name: r.initiator_short_name || r.creator?.short_name || r.creator?.display_name || "",
      my_pending: !!r.my_pending,
      current_stage: r.status_label || "",
      holder_label: holderLabel,
      current_holder: holder.label ? holder : { ...holder, label: holderLabel },
    };
  });
}

async function renderRwBoard() {
  document.getElementById("pageTitle").textContent = "Rework / Переделки";
  const canCreate = canCreateRwClient();
  document.getElementById("headerActions").innerHTML = canCreate
    ? `<button type="button" class="btn btn-primary btn-sm" onclick="navigate('#rw/new')">+ Новая переделка</button>`
    : "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    if (currentUser && currentUser.can_rw == null) {
      try {
        const me = await api("/api/auth/me");
        Object.assign(currentUser, me);
        renderNav();
      } catch (_e) { /* ignore */ }
    }
    if (!canAccessRwNav()) {
      document.getElementById("pageContent").innerHTML = `<div class="card"><h3>Нет доступа</h3>
        <p class="muted">Переделки доступны технологам и участникам согласования.</p></div>`;
      return;
    }
    const rows = await api("/api/rw");
    const items = rwBoardItems(rows);
    document.getElementById("pageContent").innerHTML = `
      <p class="muted" style="margin:0 0 12px">Переделки: согласование (до подписи техдира) → в работе → закрытые. На карточке — у кого сейчас.</p>
      ${items.length
        ? stageKanbanHtml(items, RW_KANBAN_COLS, rwInboxCard)
        : `<div class="empty-state"><p>Переделок пока нет</p>
           ${canCreate ? `<button type="button" class="btn btn-primary" onclick="navigate('#rw/new')">Создать первую</button>` : ""}</div>`}`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p></div>`;
  }
}

async function renderRwEditor(rwId) {
  document.getElementById("pageTitle").textContent = rwId ? "Переделка" : "Новая переделка";
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#rw')">← К списку</button>`;
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const meta = await api("/api/rw/meta");
    window._rwMeta = meta;
    if (!rwId) return renderRwCreateForm(meta);
    const doc = await api(`/api/rw/${rwId}`);
    return renderRwDetail(doc, meta);
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#rw')">← Назад</button></div>`;
  }
}

function renderRwCreateForm(_meta) {
  const today = localDateValue(new Date());
  const projects = _meta?.tech_projects || window._techProjects || [];
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#rw')">← К списку</button>`;
  document.getElementById("pageContent").innerHTML = `
    <div class="card form-stack" id="rwCreateForm" style="padding:16px;max-width:920px">
      <h2 style="margin-top:0">Новая переделка (Rework)</h2>
      ${techProjectsMultiHtml(projects, "", "rwProject", false)}
      <p class="field-hint">Попадёт в шапку Word. Несколько проектов + опциональная дописка.</p>
      <div class="grid-2">
        <label class="field"><span>Дата *</span>
          <input id="rwFormDate" type="date" class="input" value="${esc(today)}" required /></label>
        <label class="field"><span>Номер продукции *</span>
          <input id="rwProduct" class="input" required placeholder="PN / серийный / заказ" /></label>
      </div>
      <label class="field"><span>Ссылочный документ</span>
        <input id="rwRefDoc" class="input" placeholder="Чертёж, ПЗ, NCR…" /></label>
      <label class="field"><span>Причина переделки *</span>
        <textarea id="rwReason" class="input" rows="3" required></textarea></label>
      <label class="field"><span>Что необходимо изменить *</span>
        <textarea id="rwWhat" class="input" rows="3" required></textarea></label>
      <label class="bom-dept-check"><input type="checkbox" id="rwHasAppA" onchange="document.getElementById('rwCreateAppA').style.display=this.checked?'':'none'" /> Есть приложение A (фото)</label>
      <div id="rwCreateAppA" style="display:none">
        <label class="field"><span>Изображения приложения A</span>
          <input id="rwCreateFiles" type="file" accept=".png,.jpg,.jpeg,.webp,.gif" class="input" multiple /></label>
      </div>
      <h3 class="card-title" style="margin-top:8px">Первая строка мероприятий</h3>
      <div class="grid-2">
        <label class="field"><span>Действие</span><input id="rwLineAction" class="input" /></label>
        <label class="field"><span>Кол-во</span><input id="rwLineQty" class="input" /></label>
      </div>
      <div class="grid-2">
        <label class="field"><span>Сборочный чертёж</span><input id="rwLineAsm" class="input" /></label>
        <label class="field"><span>Rev сборки</span><input id="rwLineAsmRev" class="input" /></label>
      </div>
      <div class="grid-2">
        <label class="field"><span>Компонент</span><input id="rwLineComp" class="input" /></label>
        <label class="field"><span>Rev компонента</span><input id="rwLineCompRev" class="input" /></label>
      </div>
      <div class="toolbar" style="gap:8px">
        <button type="button" class="btn btn-secondary" onclick="navigate('#rw')">Отмена</button>
        <button type="button" class="btn btn-primary" onclick="saveRwCreate()">Создать</button>
      </div>
    </div>`;
}

async function saveRwCreate() {
  const proj = collectTechProjectFields("rwProject");
  const body = {
    form_date: document.getElementById("rwFormDate")?.value || "",
    ...proj,
    product_number: document.getElementById("rwProduct")?.value.trim() || "",
    reference_document: document.getElementById("rwRefDoc")?.value.trim() || "",
    reason: document.getElementById("rwReason")?.value.trim() || "",
    what_to_change: document.getElementById("rwWhat")?.value.trim() || "",
    has_appendix_a: !!document.getElementById("rwHasAppA")?.checked,
    seed_line: true,
  };
  const projErr = validateTechProjectFields(proj);
  if (projErr) return toast(projErr, "error");
  if (!body.product_number) return toast("Укажите номер продукции", "error");
  if (!body.reason) return toast("Укажите причину", "error");
  if (!body.what_to_change) return toast("Укажите, что изменить", "error");
  try {
    const doc = await api("/api/rw", { method: "POST", body: JSON.stringify(body) });
    const line = (doc.lines || [])[0];
    if (line) {
      await api(`/api/rw/${doc.id}/lines/${line.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          action: document.getElementById("rwLineAction")?.value.trim() || "",
          assembly_drawing: document.getElementById("rwLineAsm")?.value.trim() || "",
          assembly_rev: document.getElementById("rwLineAsmRev")?.value.trim() || "",
          component_no: document.getElementById("rwLineComp")?.value.trim() || "",
          component_rev: document.getElementById("rwLineCompRev")?.value.trim() || "",
          qty: document.getElementById("rwLineQty")?.value.trim() || "",
        }),
      });
    }
    const files = document.getElementById("rwCreateFiles")?.files;
    if (body.has_appendix_a && files?.length) {
      for (const file of files) {
        const fd = new FormData();
        fd.append("file", file);
        await api(`/api/rw/${doc.id}/attachments`, { method: "POST", body: fd });
      }
    }
    toast("Переделка создана", "success");
    navigate(`#rw/${doc.id}`);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function rwLineRowHtml(rwId, ln, idx, { canEdit = false, canMaster = false, canQc = false } = {}) {
  return `
    <tr data-line-id="${ln.id}">
      <td>${idx + 1}</td>
      <td>${canEdit
        ? `<input class="input rw-line" data-f="action" value="${esc(ln.action || "")}" />`
        : esc(ln.action || "—")}</td>
      <td>${canEdit
        ? `<input class="input rw-line" data-f="assembly_drawing" value="${esc(ln.assembly_drawing || "")}" />`
        : esc(ln.assembly_drawing || "—")}</td>
      <td>${canEdit
        ? `<input class="input rw-line" data-f="assembly_rev" value="${esc(ln.assembly_rev || "")}" style="width:70px" />`
        : esc(ln.assembly_rev || "—")}</td>
      <td>${canEdit
        ? `<input class="input rw-line" data-f="component_no" value="${esc(ln.component_no || "")}" />`
        : esc(ln.component_no || "—")}</td>
      <td>${canEdit
        ? `<input class="input rw-line" data-f="component_rev" value="${esc(ln.component_rev || "")}" style="width:70px" />`
        : esc(ln.component_rev || "—")}</td>
      <td>${canEdit
        ? `<input class="input rw-line" data-f="qty" value="${esc(ln.qty || "")}" style="width:70px" />`
        : esc(ln.qty || "—")}</td>
      <td>${canMaster
        ? `<input class="input rw-master-line" data-f="completed_prod" value="${esc(ln.completed_prod || "")}" />`
        : esc(ln.completed_prod || "—")}</td>
      <td>${canQc
        ? `<input class="input rw-qc-line" data-f="signed_qc" value="${esc(ln.signed_qc || "")}" />`
        : (ln.signed_qc ? sigMarkHtml(ln.signed_qc, true) : "—")}</td>
      <td>${canEdit
        ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteRwLine('${rwId}','${ln.id}')">×</button>`
        : ""}</td>
    </tr>`;
}

function reindexRwLineRows() {
  const tbody = document.getElementById("rwLinesBody");
  if (!tbody) return;
  [...tbody.querySelectorAll("tr[data-line-id]")].forEach((tr, i) => {
    if (tr.cells[0]) tr.cells[0].textContent = String(i + 1);
  });
}

function renderRwDetail(doc, meta) {
  window._rwDoc = doc;
  document.getElementById("pageTitle").textContent = doc.number;
  document.getElementById("headerActions").innerHTML = `
    <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#rw')">← К списку</button>
    <button type="button" class="btn btn-secondary btn-sm" onclick="openRwDocx('${doc.id}', false)">Открыть Word</button>
    <button type="button" class="btn btn-secondary btn-sm" onclick="openRwDocx('${doc.id}', true)">Скачать Word</button>
    ${doc.can_delete ? adminDeleteFormBtn(doc, "rw") : ""}`;

  const canEdit = !!doc.can_edit;
  const canUpload = !!(doc.can_upload_attachments || canEdit);
  const canMaster = !!doc.can_edit_master;
  const canQc = !!doc.can_edit_qc;
  const defaultQcId = (meta.otk_candidates || []).find((u) => u.login === "yerlikhan.s")?.id
    || doc.qc_engineer?.id
    || (meta.otk_candidates || [])[0]?.id
    || "";
  const otkOpts = (meta.otk_candidates || []).map((u) =>
    `<option value="${u.id}"${u.id === defaultQcId ? " selected" : ""}>${esc(u.short_name || u.display_name)}</option>`
  ).join("");

  const attachmentsHtml = `
    <h3 class="card-title" style="margin-top:8px">Приложение A</h3>
    <div class="toolbar" style="gap:10px;flex-wrap:wrap;margin-bottom:8px">
      ${(doc.attachments || []).map((a) => `
        <div style="border:1px solid var(--border,#ddd);border-radius:8px;padding:8px;max-width:220px">
          ${attachmentThumbLink(a.url, a.original_name || a.caption)}
          <div style="font-size:12px;margin-top:4px">${fileOpenLink(a.url, a.original_name, a.caption || a.original_name || "Открыть")}</div>
          ${canUpload ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteRwAttachment('${doc.id}','${a.id}')">Удалить</button>` : ""}
        </div>`).join("") || `<span class="muted">Нет фото</span>`}
    </div>
    ${canUpload ? `<label class="btn btn-secondary btn-sm" style="cursor:pointer;display:inline-flex;align-items:center;gap:6px">
        + Фото
        <input type="file" accept=".png,.jpg,.jpeg,.webp,.gif" multiple hidden onchange="uploadRwAttachments('${doc.id}', this.files)" />
      </label>` : ""}`;

  const lineFlags = { canEdit, canMaster, canQc };
  const linesHtml = (doc.lines || []).map((ln, idx) => rwLineRowHtml(doc.id, ln, idx, lineFlags)).join("");

  const approvalsHtml = (doc.approvals || []).length
    ? `<div class="card" style="padding:16px;margin-top:12px">
        <h3 class="card-title">Согласование</h3>
        <ul style="padding-left:18px;line-height:1.8">
          ${(doc.approvals || []).map((a) => {
            const st = a.status === "approved" ? "✓" : a.status === "revision" ? "↩" : "…";
            const person = a.user?.short_name || a.user?.display_name || "—";
            return `<li><strong>${esc(a.role_label)}</strong>: ${sigMarkHtml(person, a.status === "approved")}
              · ${st} ${esc(a.status)}
              · ${formatDocDate(a.decided_at)}
              ${a.comment ? ` · ${esc(a.comment)}` : ""}
              ${a.can_admin_reset ? `<button type="button" class="btn btn-link btn-sm" onclick="adminResetSignature('rw','${esc(a.id)}','${esc(a.role_label)}')">Снять подпись</button>` : ""}</li>`;
          }).join("")}
        </ul>
        ${formRevisionsHtml(doc.revisions)}
        ${doc.can_decide && (doc.can_assign_qc || doc.status === "await_otk_head") ? `<div class="toolbar" style="gap:8px;margin-top:10px;flex-wrap:wrap;align-items:center">
          <label class="field" style="margin:0"><span>Инженер ОТК *</span>
            <select id="rwQcEngineer" class="select">${otkOpts || "<option value=\"\">— нет кандидатов —</option>"}</select>
          </label>
          <input id="rwDecideComment" class="input" placeholder="Комментарий" style="min-width:180px" />
          <button type="button" class="btn btn-primary" onclick="decideRw('${doc.id}','approved')">Согласовать</button>
          <button type="button" class="btn btn-danger" onclick="decideRw('${doc.id}','revision')">На доработку</button>
        </div>` : ""}
        ${doc.can_decide && !(doc.can_assign_qc || doc.status === "await_otk_head") ? `<div class="toolbar" style="gap:8px;margin-top:10px;flex-wrap:wrap">
          <input id="rwDecideComment" class="input" placeholder="Комментарий (необяз.)" style="min-width:220px" />
          <button type="button" class="btn btn-primary" onclick="decideRw('${doc.id}','approved')">Согласовать</button>
          <button type="button" class="btn btn-danger" onclick="decideRw('${doc.id}','revision')">На доработку</button>
        </div>` : ""}
      </div>`
    : "";

  const tdScanHtml = (doc.status === "await_tech_dir" || doc.has_td_scan)
    ? `<div class="card" style="padding:16px;margin-top:12px">
        <h3 class="card-title">Печать и подпись техдира</h3>
        <p class="muted">Инициатор скачивает Word, относит на подпись техническому директору и загружает скан в WireFlow.</p>
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          <button type="button" class="btn btn-secondary btn-sm" onclick="openRwDocx('${doc.id}', true)">Скачать Word</button>
          ${doc.has_td_scan
            ? `<a class="btn btn-secondary btn-sm" href="/api/rw/${doc.id}/td-scan" target="_blank" rel="noopener">Открыть скан</a>`
            : ""}
          ${doc.can_td_scan_upload ? `<label class="btn btn-primary btn-sm" style="cursor:pointer">
              Загрузить скан
              <input type="file" accept=".pdf,.png,.jpg,.jpeg,.webp,.gif" hidden onchange="uploadRwTdScan('${doc.id}', this.files[0])" />
            </label>` : ""}
        </div>
      </div>`
    : "";

  const masterHtml = canMaster
    ? `<div class="card" style="padding:16px;margin-top:12px">
        <h3 class="card-title">Выполнение мастером</h3>
        <p class="muted">Заполните «Выполнено произв-во» по всем строкам, затем передайте в ОТК. При необходимости запросите материалы со склада.</p>
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          <button type="button" class="btn btn-secondary" onclick="saveRwMasterLines('${doc.id}')">Сохранить</button>
          <button type="button" class="btn btn-secondary" onclick="markAllRwMaster('${doc.id}')">Выполнено на всех</button>
          ${doc.can_request_warehouse ? `<button type="button" class="btn btn-secondary" onclick="openWhRequestFromRw('${doc.id}')">Отправить запрос на склад</button>` : ""}
          ${doc.can_submit_master ? `<button type="button" class="btn btn-primary" onclick="submitRwMaster('${doc.id}')">Передать в ОТК</button>` : ""}
        </div>
      </div>`
    : "";

  const whLinked = (doc.linked_wh_requests || []);
  const whListHtml = (canMaster || whLinked.length)
    ? `<div class="card" style="padding:16px;margin-top:12px">
        <h3 class="card-title">Запросы на склад</h3>
        ${whLinked.length
          ? `<ul style="padding-left:18px;line-height:1.8;margin:0">
              ${whLinked.map((w) => `<li>
                <button type="button" class="btn btn-link btn-sm" onclick="navigate('#wh/${w.id}')">${esc(w.number)}</button>
                · ${esc(w.status_label || w.status)}
                · ${w.lines_count || 0} поз.
              </li>`).join("")}
            </ul>`
          : `<p class="muted" style="margin:0">Пока нет запросов</p>`}
      </div>`
    : "";

  const qcHtml = canQc
    ? `<div class="card" style="padding:16px;margin-top:12px">
        <h3 class="card-title">Подпись ОТК</h3>
        <p class="muted">Заполните «Подписано контролем качества» по всем строкам.</p>
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          <button type="button" class="btn btn-secondary" onclick="saveRwQcLines('${doc.id}')">Сохранить</button>
          <button type="button" class="btn btn-secondary" onclick="markAllRwQc('${doc.id}')">Подписать все (мои инициалы)</button>
          ${doc.can_submit_qc ? `<button type="button" class="btn btn-primary" onclick="submitRwQc('${doc.id}')">Закрыть</button>` : ""}
        </div>
      </div>`
    : "";

  document.getElementById("pageContent").innerHTML = `
    <div class="pr-with-chat rw-with-chat">
    <div class="pr-with-chat-main">
    <div class="card form-stack" id="rwDetailForm" style="padding:16px">
      <div style="display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between;align-items:flex-start">
        <div>
          <div class="muted">Переделка / Rework</div>
          <h2 style="margin:0">${esc(doc.number)}</h2>
          <div style="margin-top:6px">${rwStatusBadge(doc.status)} <span class="muted">${esc(doc.status_label || "")}</span></div>
          ${doc.revision_comment ? `<p class="muted" style="color:var(--danger,#b00020)">Возврат: ${esc(doc.revision_comment)}</p>` : ""}
          ${doc.ncr ? `<div class="muted" style="margin-top:6px">NCR:
            <button type="button" class="btn btn-link btn-sm" onclick="navigate('#ncr/${doc.ncr.id}')">${esc(doc.ncr.display_number)}</button></div>` : ""}
        </div>
        <div class="muted" style="text-align:right;font-size:13px">
          ${docMetaPersonLine("Инициатор", doc.initiator_short_name || doc.creator?.short_name, doc.created_at)}<br>
          Проект: ${esc(doc.project_name || doc.cost_code_label || "—")}<br>
          Инженер ОТК: ${esc(doc.qc_engineer?.short_name || doc.qc_engineer?.display_name || "—")}<br>
          Мастер: ${esc(doc.master?.short_name || doc.master?.display_name || "—")}<br>
          ${doc.submitted_at ? `На согласовании с: ${formatDocDate(doc.submitted_at)}<br>` : ""}
          ${doc.closed_at ? `Закрыто: ${formatDocDate(doc.closed_at)}` : ""}
        </div>
      </div>

      ${techProjectsMultiHtml(meta.tech_projects || window._techProjects || [], doc.project_name || "", "rwProject", !canEdit)}
      <div class="grid-2">
        <label class="field"><span>Дата</span>
          <input class="input" id="rwFormDate" type="date" value="${esc((doc.form_date || "").slice(0, 10))}" ${canEdit ? "" : "disabled"} /></label>
        <label class="field"><span>Номер продукции</span>
          <input class="input" id="rwProduct" value="${esc(doc.product_number || "")}" ${canEdit ? "" : "disabled"} /></label>
      </div>
      <label class="field"><span>Ссылочный документ</span>
        <input class="input" id="rwRefDoc" value="${esc(doc.reference_document || "")}" ${canEdit ? "" : "disabled"} /></label>
      <label class="field"><span>Причина переделки</span>
        <textarea class="input" id="rwReason" rows="3" ${canEdit ? "" : "disabled"}>${esc(doc.reason || "")}</textarea></label>
      <label class="field"><span>Что необходимо изменить</span>
        <textarea class="input" id="rwWhat" rows="3" ${canEdit ? "" : "disabled"}>${esc(doc.what_to_change || "")}</textarea></label>
      <label class="bom-dept-check"><input type="checkbox" id="rwHasAppA" ${doc.has_appendix_a ? "checked" : ""} ${canEdit ? "" : "disabled"} /> Есть приложение A</label>

      ${canUpload || doc.has_appendix_a || (doc.attachments || []).length ? attachmentsHtml : ""}

      <h3 class="card-title" style="margin-top:12px">Мероприятия</h3>
      <div style="overflow:auto">
        <table class="data-table rw-lines-table">
          <thead><tr>
            <th>№</th><th>Действие</th><th>Сб. чертёж</th><th>Rev</th><th>Компонент</th><th>Rev</th><th>Кол-во</th>
            <th>Выполнено произв-во</th><th>Подписано ОТК</th><th></th>
          </tr></thead>
          <tbody id="rwLinesBody">${linesHtml || `<tr><td colspan="10" class="muted">Нет строк</td></tr>`}</tbody>
        </table>
      </div>
      ${canEdit ? `<div class="toolbar" style="gap:8px;margin-top:8px">
        <button type="button" class="btn btn-secondary btn-sm" onclick="addRwLine('${doc.id}')">+ Строка</button>
        <button type="button" class="btn btn-secondary" onclick="saveRwDetail('${doc.id}')">Сохранить</button>
        ${doc.can_submit ? `<button type="button" class="btn btn-primary" onclick="submitRw('${doc.id}')">${doc.resume_status === "await_master" ? "Продолжить к мастеру" : doc.resume_status ? "Продолжить согласование" : "На согласование"}</button>` : ""}
      </div>` : ""}
    </div>
    ${approvalsHtml}
    ${tdScanHtml}
    ${masterHtml}
    ${whListHtml}
    ${qcHtml}
    ${entityHistoryBlockHtml("rw", doc.id)}
    </div>
    ${entitySideChatHtml("rw", doc.id, doc.number, "Сообщение по переделке… Enter — отправить")}
    </div>`;
  mountEntitySideChat("rw", doc.id, doc.number);
  mountEntityHistory("rw", doc.id);
  mountDeletionRequestControls("rw", doc.id, doc.number);
  mountEditRequestControls("rw", doc.id, doc.number);
}

function rwCollectHeader() {
  const proj = collectTechProjectFields("rwProject");
  return {
    form_date: document.getElementById("rwFormDate")?.value || "",
    ...proj,
    product_number: document.getElementById("rwProduct")?.value.trim() || "",
    reference_document: document.getElementById("rwRefDoc")?.value.trim() || "",
    reason: document.getElementById("rwReason")?.value.trim() || "",
    what_to_change: document.getElementById("rwWhat")?.value.trim() || "",
    has_appendix_a: !!document.getElementById("rwHasAppA")?.checked,
  };
}

async function saveRwLines(rwId) {
  const rows = [...document.querySelectorAll("#rwLinesBody tr[data-line-id]")];
  for (const tr of rows) {
    const lineId = tr.getAttribute("data-line-id");
    const body = {};
    tr.querySelectorAll(".rw-line").forEach((el) => {
      body[el.getAttribute("data-f")] = el.value;
    });
    if (Object.keys(body).length) {
      await api(`/api/rw/${rwId}/lines/${lineId}`, { method: "PATCH", body: JSON.stringify(body) });
    }
  }
}

async function saveRwDetail(rwId) {
  const body = rwCollectHeader();
  const projErr = validateTechProjectFields(body);
  if (projErr) return toast(projErr, "error");
  try {
    await api(`/api/rw/${rwId}`, { method: "PATCH", body: JSON.stringify(body) });
    await saveRwLines(rwId);
    toast("Сохранено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function addRwLine(rwId) {
  try {
    const tbody = document.getElementById("rwLinesBody");
    const existingIds = new Set(
      [...(tbody?.querySelectorAll("tr[data-line-id]") || [])].map((tr) => tr.getAttribute("data-line-id"))
    );
    const doc = await api(`/api/rw/${rwId}/lines`, { method: "POST", body: JSON.stringify({}) });
    const newLine = (doc.lines || []).find((ln) => !existingIds.has(ln.id)) || (doc.lines || []).at(-1);
    if (!tbody || !newLine) {
      toast("Строка добавлена", "info");
      return;
    }
    tbody.querySelector("tr td[colspan]")?.closest("tr")?.remove();
    const rwDoc = window._rwDoc || {};
    const flags = {
      canEdit: !!rwDoc.can_edit,
      canMaster: !!rwDoc.can_edit_master,
      canQc: !!rwDoc.can_edit_qc,
    };
    const idx = tbody.querySelectorAll("tr[data-line-id]").length;
    tbody.insertAdjacentHTML("beforeend", rwLineRowHtml(rwId, newLine, idx, flags));
    reindexRwLineRows();
    toast("Строка добавлена", "info");
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function deleteRwLine(rwId, lineId) {
  try {
    await api(`/api/rw/${rwId}/lines/${lineId}`, { method: "DELETE" });
    const tbody = document.getElementById("rwLinesBody");
    tbody?.querySelector(`tr[data-line-id="${lineId}"]`)?.remove();
    if (tbody && !tbody.querySelector("tr[data-line-id]")) {
      tbody.innerHTML = `<tr><td colspan="10" class="muted">Нет строк</td></tr>`;
    } else {
      reindexRwLineRows();
    }
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function uploadRwAttachment(rwId, file) {
  if (!file) return;
  await uploadRwAttachments(rwId, [file]);
}

async function uploadRwAttachments(rwId, fileList) {
  const files = [...(fileList || [])].filter(Boolean);
  if (!files.length) return;
  try {
    for (const file of files) {
      const fd = new FormData();
      fd.append("file", file);
      await api(`/api/rw/${rwId}/attachments`, { method: "POST", body: fd });
    }
    toast(files.length > 1 ? `Добавлено фото: ${files.length}` : "Фото добавлено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function deleteRwAttachment(rwId, attId) {
  try {
    await api(`/api/rw/${rwId}/attachments/${attId}`, { method: "DELETE" });
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function submitRw(rwId) {
  const body = rwCollectHeader();
  const projErr = validateTechProjectFields(body);
  if (projErr) return toast(projErr, "error");
  try {
    await api(`/api/rw/${rwId}`, { method: "PATCH", body: JSON.stringify(body) });
    await saveRwLines(rwId);
    await api(`/api/rw/${rwId}/submit`, { method: "POST", body: "{}" });
    toast("Отправлено на согласование", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function decideRw(rwId, decision) {
  const comment = document.getElementById("rwDecideComment")?.value || "";
  const body = { decision, comment };
  if (decision === "approved") {
    const qid = document.getElementById("rwQcEngineer")?.value;
    if (qid) body.qc_engineer_id = qid;
  }
  if (decision === "revision" && !comment.trim()) {
    return toast("Для доработки укажите комментарий", "error");
  }
  try {
    await api(`/api/rw/${rwId}/decide`, { method: "POST", body: JSON.stringify(body) });
    toast(decision === "approved" ? "Согласовано" : "Возвращено на доработку", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function saveRwMasterLines(rwId) {
  const lines = [...document.querySelectorAll("#rwLinesBody tr[data-line-id]")].map((tr) => ({
    id: tr.getAttribute("data-line-id"),
    completed_prod: tr.querySelector(".rw-master-line")?.value || "",
  }));
  try {
    await api(`/api/rw/${rwId}/master-lines`, { method: "PATCH", body: JSON.stringify({ lines }) });
    toast("Сохранено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function markAllRwMaster(rwId) {
  try {
    await api(`/api/rw/${rwId}/master-lines`, { method: "PATCH", body: JSON.stringify({ mark_all: true }) });
    toast("Отмечено на всех строках", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function submitRwMaster(rwId) {
  try {
    const lines = [...document.querySelectorAll("#rwLinesBody tr[data-line-id]")].map((tr) => ({
      id: tr.getAttribute("data-line-id"),
      completed_prod: tr.querySelector(".rw-master-line")?.value || "",
    }));
    if (lines.length) {
      await api(`/api/rw/${rwId}/master-lines`, { method: "PATCH", body: JSON.stringify({ lines }) });
    }
    await api(`/api/rw/${rwId}/master/submit`, { method: "POST", body: "{}" });
    toast("Передано в ОТК", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function openWhRequestModal(sourceKind, sourceId) {
  const fromLabel = sourceKind === "mr" ? "ПЗ" : "Rework";
  const submitFn = sourceKind === "mr"
    ? `submitWhRequestFromMr('${sourceId}')`
    : `submitWhRequestFromRw('${sourceId}')`;
  openModal(
    "Запрос на склад",
    `<div class="form-stack">
      <p class="muted" style="margin:0">Укажите, что нужно со склада. Запрос уйдёт начальнику склада вместе со ссылкой на ${fromLabel}.</p>
      <label class="field"><span>Комментарий (необяз.)</span>
        <textarea id="whReqNote" class="input" rows="2" placeholder="Для чего / срочность…"></textarea></label>
      <div style="overflow:auto">
        <table class="data-table" id="whReqLinesTable">
          <thead><tr><th>Наименование *</th><th>Кол-во *</th><th>Ед.</th><th>Примечание</th><th></th></tr></thead>
          <tbody id="whReqLinesBody">
            <tr>
              <td><input class="input wh-req-name" placeholder="Кабель / крепёж / …" /></td>
              <td><input class="input wh-req-qty" style="width:90px" placeholder="10" /></td>
              <td><input class="input wh-req-unit" style="width:70px" placeholder="шт" /></td>
              <td><input class="input wh-req-note" placeholder="" /></td>
              <td></td>
            </tr>
          </tbody>
        </table>
      </div>
      <button type="button" class="btn btn-secondary btn-sm" onclick="addWhReqLineRow()">+ Позиция</button>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="${submitFn}">Отправить на склад</button>`
  );
}

function openWhRequestFromRw(rwId) {
  openWhRequestModal("rw", rwId);
}

function openWhRequestFromMr(mrId) {
  openWhRequestModal("mr", mrId);
}

function addWhReqLineRow() {
  const body = document.getElementById("whReqLinesBody");
  if (!body) return;
  const tr = document.createElement("tr");
  tr.innerHTML = `
    <td><input class="input wh-req-name" placeholder="Наименование" /></td>
    <td><input class="input wh-req-qty" style="width:90px" placeholder="1" /></td>
    <td><input class="input wh-req-unit" style="width:70px" placeholder="шт" /></td>
    <td><input class="input wh-req-note" /></td>
    <td><button type="button" class="btn btn-link btn-sm" onclick="this.closest('tr').remove()">×</button></td>`;
  body.appendChild(tr);
}

async function submitWhRequest(payload) {
  const lines = [...document.querySelectorAll("#whReqLinesBody tr")].map((tr) => ({
    name: tr.querySelector(".wh-req-name")?.value?.trim() || "",
    qty: tr.querySelector(".wh-req-qty")?.value?.trim() || "",
    unit: tr.querySelector(".wh-req-unit")?.value?.trim() || "",
    note: tr.querySelector(".wh-req-note")?.value?.trim() || "",
  })).filter((l) => l.name || l.qty);
  if (!lines.length) return toast("Добавьте позиции", "error");
  try {
    const doc = await api("/api/wh", {
      method: "POST",
      body: JSON.stringify({
        ...payload,
        note: document.getElementById("whReqNote")?.value?.trim() || "",
        lines,
      }),
    });
    closeModal();
    toast(`Запрос ${doc.number} отправлен на склад`, "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось отправить", "error");
  }
}

async function submitWhRequestFromRw(rwId) {
  return submitWhRequest({ rework_id: rwId });
}

async function submitWhRequestFromMr(mrId) {
  return submitWhRequest({ mr_id: mrId });
}

function whStatusBadge(status) {
  const map = { await_wh_head: "pill-warn", issued: "pill-ok" };
  const labels = { await_wh_head: "Ожидает склад", issued: "Выдано" };
  return `<span class="pill ${map[status] || "pill-muted"}">${esc(labels[status] || status)}</span>`;
}

async function renderWhBoard() {
  document.getElementById("pageTitle").textContent = "Склад — запросы";
  document.getElementById("headerActions").innerHTML = "";
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const rows = await api("/api/wh");
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">Запросы на склад</h1>
          <p class="page-subtitle muted">Цех из Rework / ПЗ запрашивает материалы → начальник склада выдаёт</p>
        </div>
      </div>
      ${rows.length
        ? stageKanbanHtml(rows.map((r) => ({ ...r, kind: "wh" })), WH_KANBAN_COLS, whInboxCard)
        : `<div class="empty-state card"><p>Запросов пока нет. Их создаёт цех из Rework или ПЗ.</p></div>`}`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML =
      `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p></div>`;
  }
}

async function renderWhDetail(whId) {
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const doc = await api(`/api/wh/${whId}`);
    window._whDoc = doc;
    document.getElementById("pageTitle").textContent = doc.number;
    document.getElementById("headerActions").innerHTML =
      `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#wh')">← К списку</button>
      ${doc.can_delete ? adminDeleteFormBtn(doc, "wh") : ""}`;
    const rw = doc.rework || {};
    const mr = doc.mr || {};
    const linesHtml = (doc.lines || []).map((ln, i) => `
      <tr>
        <td>${i + 1}</td>
        <td>${esc(ln.name || "—")}</td>
        <td>${esc(ln.qty || "—")}</td>
        <td>${esc(ln.unit || "—")}</td>
        <td>${esc(ln.note || "")}</td>
      </tr>`).join("");
    const rwLines = (rw.lines || []).map((ln, i) => `
      <tr>
        <td>${i + 1}</td>
        <td>${esc(ln.action || "—")}</td>
        <td>${esc(ln.assembly_drawing || "—")}</td>
        <td>${esc(ln.component_no || "—")}</td>
        <td>${esc(ln.qty || "—")}</td>
      </tr>`).join("") || `<tr><td colspan="5" class="muted">Нет строк</td></tr>`;
    const mrLines = (mr.lines || []).map((ln, i) => `
      <tr>
        <td>${i + 1}</td>
        <td>${esc(ln.name || "—")}</td>
        <td>${esc(ln.drawing_no || "—")}</td>
        <td>${esc(ln.edition || "—")}</td>
        <td>${esc(ln.qty || "—")}</td>
      </tr>`).join("") || `<tr><td colspan="5" class="muted">Нет строк</td></tr>`;
    const sourceBlock = mr.id
      ? `<div class="card" style="padding:12px;margin-top:8px;background:var(--surface-muted,#f6f7f9)">
          <h3 class="card-title" style="margin-top:0">ПЗ</h3>
          <p style="margin:0 0 8px">
            <button type="button" class="btn btn-link btn-sm" onclick="navigate('#mr/${mr.id}')">${esc(mr.number)}</button>
            · ${esc(mr.status_label || mr.status || "")}
            · ${esc(mr.project_name || mr.cost_code || "—")}
          </p>
          ${mr.basis ? `<p class="muted" style="margin:0 0 6px"><strong>Основание:</strong> ${esc(mr.basis)}</p>` : ""}
          <div style="overflow:auto;margin-top:8px">
            <table class="data-table">
              <thead><tr><th>№</th><th>Наименование</th><th>Чертёж</th><th>Изд.</th><th>Кол-во</th></tr></thead>
              <tbody>${mrLines}</tbody>
            </table>
          </div>
        </div>`
      : `<div class="card" style="padding:12px;margin-top:8px;background:var(--surface-muted,#f6f7f9)">
          <h3 class="card-title" style="margin-top:0">Rework</h3>
          ${rw.id
            ? `<p style="margin:0 0 8px">
                <button type="button" class="btn btn-link btn-sm" onclick="navigate('#rw/${rw.id}')">${esc(rw.number)}</button>
                · ${esc(rw.status_label || rw.status || "")}
                · изделие: <strong>${esc(rw.product_number || "—")}</strong>
              </p>
              ${rw.reason ? `<p class="muted" style="margin:0 0 6px"><strong>Причина:</strong> ${esc(rw.reason)}</p>` : ""}
              ${rw.what_to_change ? `<p class="muted" style="margin:0 0 6px"><strong>Что изменить:</strong> ${esc(rw.what_to_change)}</p>` : ""}
              <div style="overflow:auto;margin-top:8px">
                <table class="data-table">
                  <thead><tr><th>№</th><th>Действие</th><th>Сборка</th><th>Компонент</th><th>Кол-во</th></tr></thead>
                  <tbody>${rwLines}</tbody>
                </table>
              </div>`
            : `<p class="muted">Источник не найден</p>`}
        </div>`;
    document.getElementById("pageContent").innerHTML = `
      <div class="card form-stack" style="padding:16px">
        <div style="display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between">
          <div>
            <div class="muted">Запрос материалов со склада</div>
            <h2 style="margin:0">${esc(doc.number)}</h2>
            <div style="margin-top:6px">${whStatusBadge(doc.status)} <span class="muted">${esc(doc.status_label || "")}</span></div>
          </div>
          <div class="muted" style="text-align:right;font-size:13px">
            ${docMetaPersonLine("Запросил", doc.creator?.short_name || doc.creator?.display_name, doc.created_at)}<br>
            Склад: ${esc(doc.wh_head?.short_name || doc.wh_head?.display_name || "—")}<br>
            ${doc.issuer ? `${docMetaPersonLine("Выдал", doc.issuer.short_name || doc.issuer.display_name, doc.issued_at)}` : `Выдано: ${formatDocDate(doc.issued_at)}`}
          </div>
        </div>
        ${doc.note ? `<p><strong>Комментарий цеха:</strong> ${esc(doc.note)}</p>` : ""}
        ${doc.issue_comment ? `<p class="muted"><strong>Комментарий склада:</strong> ${esc(doc.issue_comment)}</p>` : ""}

        <h3 class="card-title">Нужно со склада</h3>
        <div style="overflow:auto">
          <table class="data-table">
            <thead><tr><th>№</th><th>Наименование</th><th>Кол-во</th><th>Ед.</th><th>Примечание</th></tr></thead>
            <tbody>${linesHtml || `<tr><td colspan="5" class="muted">Пусто</td></tr>`}</tbody>
          </table>
        </div>

        ${sourceBlock}

        ${doc.can_issue ? `<div class="toolbar" style="gap:8px;margin-top:12px;flex-wrap:wrap">
          <input id="whIssueComment" class="input" placeholder="Комментарий при выдаче (необяз.)" style="min-width:240px;flex:1" />
          <button type="button" class="btn btn-primary" onclick="issueWhRequest('${doc.id}')">Выдать</button>
        </div>` : ""}
      </div>
      ${entityHistoryBlockHtml("wh", doc.id)}`;
    mountEntityHistory("wh", doc.id);
    mountDeletionRequestControls("wh", doc.id, doc.number, `deletionReqBox-wh-${doc.id}`);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
    navigate("#wh");
  }
}

async function issueWhRequest(whId) {
  try {
    await api(`/api/wh/${whId}/issue`, {
      method: "POST",
      body: JSON.stringify({ comment: document.getElementById("whIssueComment")?.value || "" }),
    });
    toast("Выдано", "success");
    renderWhDetail(whId);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function tsStatusBadge(status) {
  const map = { open: "pill-warn", accepted: "pill-info", in_progress: "pill-info", closed: "pill-ok" };
  const labels = { open: "Новая", accepted: "Принята", in_progress: "В работе", closed: "Завершена" };
  return `<span class="pill ${map[status] || "pill-muted"}">${esc(labels[status] || status)}</span>`;
}

function tsInboxCard(r) {
  const stage = itemStageGroup(r);
  const who = r.creator?.short_name || r.creator?.display_name || "—";
  const search = esc([r.number, r.title, who, r.category_label].filter(Boolean).join(" "));
  const pending = r.can_manage && r.status === "open";
  return `<article class="req-card req-card-ts req-card-compact req-card--${esc(stage)}" role="link" tabindex="0" data-search="${search}" data-pending="${pending ? "1" : "0"}" data-stage="${esc(stage)}" onclick="navigate('#ts/${r.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#ts/${r.id}')}">
    <div class="req-card-top">
      <span class="req-number">${esc(r.number)}</span>
      <div class="req-card-badges">
        ${pending ? `<span class="pill pill-warn">новая</span>` : ""}
      </div>
    </div>
    <div class="req-title">${esc(r.title || "Без темы")}</div>
    <div class="req-meta">${esc([who, r.category_label || ""].filter(Boolean).join(" · "))}</div>
  </article>`;
}

async function renderTsBoard() {
  document.getElementById("pageTitle").textContent = "Тех поддержка";
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-primary btn-sm" onclick="navigate('#ts/new')">Новая заявка</button>`;
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const rows = await api("/api/ts");
    const subtitle = currentUser?.can_view_all_ts
      ? "Все заявки сотрудников — администратор принимает, берёт в работу и закрывает"
      : "Ваши обращения в техподдержку — общайтесь с администратором в чате заявки";
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">Тех поддержка</h1>
          <p class="page-subtitle muted">${subtitle}</p>
        </div>
        <button type="button" class="btn btn-primary" onclick="navigate('#ts/new')">Новая заявка</button>
      </div>
      ${rows.length
        ? stageKanbanHtml(rows.map((r) => ({ ...r, kind: "ts" })), TS_KANBAN_COLS, tsInboxCard)
        : `<div class="empty-state card"><p>Заявок пока нет. Нажмите «Новая заявка», чтобы описать проблему.</p></div>`}`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML =
      `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p></div>`;
  }
}

async function renderTsCreate() {
  document.getElementById("pageTitle").textContent = "Новая заявка · Тех поддержка";
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#ts')">← К списку</button>`;
  let meta = { categories: [] };
  try {
    meta = await api("/api/ts/meta");
  } catch (_) { /* ignore */ }
  const cats = meta.categories?.length ? meta.categories : [
    { code: "cartridge", label: "Картридж / расходники" },
    { code: "network", label: "Сеть / НХ" },
    { code: "equipment", label: "Оборудование" },
    { code: "software", label: "Программы" },
    { code: "other", label: "Прочее" },
  ];
  document.getElementById("pageContent").innerHTML = `
    <div class="card max-w-form">
      <form id="tsCreateForm" class="form-stack" onsubmit="event.preventDefault();submitTsRequest()">
        <label class="field">
          <span>Категория</span>
          <select id="tsCategory" class="select">
            ${cats.map((c) => `<option value="${esc(c.code)}">${esc(c.label)}</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>Тема</span>
          <input id="tsTitle" class="input" required placeholder="Например: замена картриджа в принтере" />
        </label>
        <label class="field">
          <span>Описание</span>
          <textarea id="tsDesc" class="textarea" rows="5" required placeholder="Опишите проблему или что требуется сделать"></textarea>
        </label>
        <label class="field">
          <span>Фото</span>
          <input id="tsPhotos" class="input" type="file" accept="image/*,.png,.jpg,.jpeg,.webp,.gif,.bmp" multiple />
          <span class="field-hint">JPEG, PNG, WebP, GIF или BMP. Можно несколько.</span>
        </label>
        <div class="flex-gap">
          <button type="button" class="btn btn-secondary" onclick="navigate('#ts')">Отмена</button>
          <button type="submit" class="btn btn-primary" id="tsSubmitBtn">Отправить</button>
        </div>
      </form>
    </div>`;
}

async function submitTsRequest() {
  const btn = document.getElementById("tsSubmitBtn");
  if (btn) btn.disabled = true;
  try {
    const doc = await api("/api/ts", {
      method: "POST",
      body: JSON.stringify({
        category: document.getElementById("tsCategory")?.value || "other",
        title: document.getElementById("tsTitle")?.value || "",
        description: document.getElementById("tsDesc")?.value || "",
      }),
    });
    const photos = [...(document.getElementById("tsPhotos")?.files || [])];
    if (photos.length) {
      const fd = new FormData();
      photos.forEach((file) => fd.append("files", file));
      try {
        await api(`/api/ts/${doc.id}/photos`, { method: "POST", body: fd });
      } catch (photoError) {
        toast(photoError.message || "Заявка создана, фото не загрузились", "error");
        navigate(`#ts/${doc.id}`);
        return;
      }
    }
    toast("Заявка отправлена", "success");
    navigate(`#ts/${doc.id}`);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
    if (btn) btn.disabled = false;
  }
}

async function renderTsDetail(tsId) {
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const doc = await api(`/api/ts/${tsId}`);
    document.getElementById("pageTitle").textContent = doc.number;
    document.getElementById("headerActions").innerHTML =
      `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#ts')">← К списку</button>`;
    document.getElementById("pageContent").innerHTML = `
      <div class="pr-with-chat">
        <div class="pr-with-chat-main">
          <div class="card form-stack" style="padding:16px">
            <div style="display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between">
              <div>
                <div class="muted">Тех поддержка · ${esc(doc.category_label || "")}</div>
                <h2 style="margin:0">${esc(doc.title || "—")}</h2>
                <div style="margin-top:6px">${tsStatusBadge(doc.status)} <span class="muted">${esc(doc.status_label || "")}</span></div>
              </div>
              <div class="muted" style="text-align:right;font-size:13px">
                ${docMetaPersonLine("Автор", doc.creator?.short_name || doc.creator?.display_name, doc.submitted_at || doc.created_at)}<br>
                ${doc.accepted_at ? `${docMetaPersonLine("Принята", doc.admin?.short_name || doc.admin?.display_name, doc.accepted_at)}<br>` : ""}
                ${doc.started_at ? `${docMetaPersonLine("В работе", doc.admin?.short_name || doc.admin?.display_name, doc.started_at)}<br>` : ""}
                ${doc.due_at ? `Срок: <strong>${formatDocDate(doc.due_at)}</strong><br>` : ""}
                ${doc.closed_at ? `Завершено: ${formatDocDate(doc.closed_at)}` : ""}
              </div>
            </div>
            <div class="card" style="padding:12px;margin-top:8px;background:var(--surface-muted,#f6f7f9)">
              <h3 class="card-title" style="margin-top:0">Описание</h3>
              <p style="margin:0;white-space:pre-wrap">${esc(doc.description || "—")}</p>
            </div>
            ${tsPhotosHtml(doc)}
            ${doc.resolution_comment ? `<p class="muted"><strong>Комментарий при закрытии:</strong> ${esc(doc.resolution_comment)}</p>` : ""}
            ${doc.can_accept ? `<div class="toolbar" style="gap:8px;margin-top:12px">
              <button type="button" class="btn btn-primary" onclick="acceptTsRequest('${doc.id}')">Принять (увидел)</button>
            </div>` : ""}
            ${doc.can_start ? `<div class="toolbar" style="gap:8px;margin-top:12px;flex-wrap:wrap;align-items:flex-end">
              <label class="field" style="margin:0;min-width:220px">
                <span>Ориентировочный срок</span>
                <input id="tsDueAt" type="datetime-local" class="input" step="900" value="${toDateTimeLocal(doc.due_at) || defaultDueLocal(1)}" />
              </label>
              <button type="button" class="btn btn-primary" onclick="startTsRequest('${doc.id}')">В работу</button>
            </div>` : ""}
            ${doc.can_close ? `<div class="toolbar" style="gap:8px;margin-top:12px;flex-wrap:wrap">
              <input id="tsCloseComment" class="input" placeholder="Комментарий (необяз.)" style="min-width:240px;flex:1" />
              <button type="button" class="btn btn-primary" onclick="closeTsRequest('${doc.id}')">Завершить</button>
            </div>` : ""}
            ${currentUser?.can_view_all_ts && !currentUser?.can_manage_ts ? `<p class="muted" style="margin-top:12px">Просмотр для руководства. Изменять статус и писать в чат может только администратор и автор заявки.</p>` : ""}
          </div>
        </div>
        ${entitySideChatHtml("ts", doc.id, doc.number, "Сообщение по заявке… Enter — отправить")}
      </div>`;
    mountTsSideChat(doc.id, doc.number, doc.can_chat);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
    navigate("#ts");
  }
}

function tsPhotosHtml(doc) {
  const photos = doc.photos || [];
  if (!photos.length && !doc.can_add_photos) return "";
  const thumbs = photos.map((photo) => `
    <div style="display:flex;flex-direction:column;gap:4px;align-items:flex-start">
      ${attachmentThumbLink(photo.url, photo.name || "photo", 160)}
      ${doc.can_add_photos ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteTsPhoto('${doc.id}','${photo.id}')">Удалить</button>` : ""}
    </div>`).join("");
  return `<div class="card" style="padding:12px;margin-top:8px">
    <h3 class="card-title" style="margin-top:0">Фото</h3>
    ${thumbs ? `<div style="display:flex;flex-wrap:wrap;gap:12px">${thumbs}</div>` : `<p class="muted" style="margin:0 0 8px">Фото пока нет.</p>`}
    ${doc.can_add_photos ? `<label class="btn btn-secondary btn-sm" style="margin-top:8px">Добавить фото
      <input type="file" accept="image/*,.png,.jpg,.jpeg,.webp,.gif,.bmp" multiple hidden onchange="uploadTsPhotos('${doc.id}', this.files)" />
    </label>` : ""}
  </div>`;
}

async function uploadTsPhotos(tsId, fileList) {
  const files = [...(fileList || [])];
  if (!files.length) return;
  const fd = new FormData();
  files.forEach((file) => fd.append("files", file));
  try {
    await api(`/api/ts/${tsId}/photos`, { method: "POST", body: fd });
    toast(files.length > 1 ? "Фото загружены" : "Фото загружено", "success");
    renderTsDetail(tsId);
  } catch (e) {
    toast(e.message || "Не удалось загрузить фото", "error");
  }
}

async function deleteTsPhoto(tsId, photoId) {
  if (!await confirmModal("Удалить это фото?", "Удалить", true)) return;
  try {
    await api(`/api/ts/${tsId}/photos/${photoId}`, { method: "DELETE" });
    renderTsDetail(tsId);
  } catch (e) {
    toast(e.message || "Не удалось удалить фото", "error");
  }
}

async function mountTsSideChat(tsId, title, canChat) {
  await mountEntitySideChat("ts", tsId, title);
  const input = document.getElementById("chatInput");
  const sendBtn = document.getElementById("chatSend");
  const attachInput = document.getElementById("chatAttachInput");
  const readOnly = !canChat;
  if (input) {
    input.disabled = readOnly;
    input.placeholder = readOnly ? "Чат закрыт или только просмотр" : "Сообщение по заявке… Enter — отправить";
  }
  if (sendBtn) sendBtn.disabled = readOnly;
  if (attachInput) attachInput.disabled = readOnly;
}

async function acceptTsRequest(tsId) {
  try {
    await api(`/api/ts/${tsId}/accept`, { method: "POST" });
    toast("Заявка принята", "success");
    renderTsDetail(tsId);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function startTsRequest(tsId) {
  const dueAt = fromDateTimeLocal(document.getElementById("tsDueAt")?.value || "");
  if (!dueAt) {
    toast("Укажите ориентировочный срок", "error");
    return;
  }
  try {
    await api(`/api/ts/${tsId}/start`, {
      method: "POST",
      body: JSON.stringify({ due_at: dueAt }),
    });
    toast("Заявка в работе", "success");
    renderTsDetail(tsId);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function closeTsRequest(tsId) {
  try {
    await api(`/api/ts/${tsId}/close`, {
      method: "POST",
      body: JSON.stringify({ resolution_comment: document.getElementById("tsCloseComment")?.value || "" }),
    });
    toast("Заявка завершена", "success");
    renderTsDetail(tsId);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function ackStatusBadge(status) {
  const map = { draft: "pill-muted", circulating: "pill-warn", closed: "pill-ok" };
  const labels = { draft: "Черновик", circulating: "На ознакомлении", closed: "Закрыто" };
  return `<span class="pill ${map[status] || "pill-muted"}">${esc(labels[status] || status)}</span>`;
}

async function renderAckBoard() {
  document.getElementById("pageTitle").textContent = "Лист ознакомления";
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-primary btn-sm" onclick="navigate('#ack/new')">Новый лист</button>`;
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const rows = await api("/api/ack");
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">Лист ознакомления</h1>
          <p class="page-subtitle muted">Укажите заголовок и сотрудников. Это может быть приказ, доп. соглашение или другой документ. Файл необязателен.</p>
        </div>
        <button type="button" class="btn btn-primary" onclick="navigate('#ack/new')">Новый лист</button>
      </div>
      ${rows.length
        ? stageKanbanHtml(rows.map((r) => ({ ...r, kind: "ack", title: r.heading || r.order_number || r.number })), ACK_KANBAN_COLS, ackInboxCard)
        : `<div class="empty-state card"><p>Листов пока нет. Нажмите «Новый лист».</p></div>`}`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML =
      `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p></div>`;
  }
}

async function renderAckCreate() {
  document.getElementById("pageTitle").textContent = "Новый лист ознакомления";
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#ack')">← К списку</button>`;
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Создание…</p></div>`;
  try {
    const doc = await api("/api/ack", { method: "POST", body: JSON.stringify({}) });
    navigate(`#ack/${doc.id}`);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
    navigate("#ack");
  }
}

function ackFileOpenCall(doc, file, index) {
  if (index === 0) {
    return `openFilePreview(${JSON.stringify(doc.order_file_url)}, ${JSON.stringify(file.name || doc.order_file_name || "Файл")})`;
  }
  return `openFilePreview(${JSON.stringify(file.url)}, ${JSON.stringify(file.name || "Файл")})`;
}

function ackPeopleOptions(people, selectedId) {
  return (people || []).map((u) => {
    const label = [u.short_name || u.display_name, u.job_title, u.department_name].filter(Boolean).join(" · ");
    return `<option value="${esc(u.id)}" data-job="${esc(u.job_title || "")}"${u.id === selectedId ? " selected" : ""}>${esc(label)}</option>`;
  }).join("");
}

async function renderAckDetail(ackId) {
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const [doc, meta] = await Promise.all([api(`/api/ack/${ackId}`), api("/api/ack/meta")]);
    window._ackDoc = doc;
    window._ackMeta = meta;
    const canEdit = !!doc.can_edit;
    document.getElementById("pageTitle").textContent = doc.number;
    document.getElementById("headerActions").innerHTML = `
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#ack')">← К списку</button>
      ${doc.can_export_pack ? `<button type="button" class="btn btn-primary btn-sm" onclick="openAckPackDocx('${doc.id}')">Скачать общий Word</button>` : ""}
      <button type="button" class="btn btn-secondary btn-sm" onclick="openAckDocx('${doc.id}', false)">Открыть лист</button>
      <button type="button" class="btn btn-secondary btn-sm" onclick="openAckDocx('${doc.id}', true)">Скачать лист</button>
      ${doc.can_delete ? `<button type="button" class="btn btn-danger btn-sm" onclick="deleteAckSheet('${doc.id}')">Удалить</button>` : ""}`;

    const currentStep = doc.current_step;
    const signersHtml = (doc.signers || []).map((s) => {
      const person = s.user?.short_name || s.short_name || s.user?.display_name || "—";
      const step = s.step || 1;
      const waiting = s.status === "approved"
        ? formatDocDate(s.decided_at)
        : (doc.status === "circulating" && currentStep && step !== currentStep ? "ждёт очередь" : "ожидает");
      return `<tr class="ack-signer-row" data-signer-id="${s.id}" ${canEdit ? 'draggable="true"' : ""}>
        ${canEdit ? `<td class="ack-drag-handle" title="Перетащите, чтобы изменить порядок">⠿</td>` : ""}
        <td>${canEdit
          ? `<input class="input ack-signer-step" data-signer-id="${s.id}" type="number" min="1" max="99" value="${step}" />`
          : esc(String(step))}</td>
        <td>${canEdit
          ? `<input class="input ack-signer-job" data-signer-id="${s.id}" value="${esc(s.job_title || "")}" placeholder="Должность *" maxlength="256" />`
          : esc(s.job_title || "—")}</td>
        <td>${s.status === "approved" ? sigMarkHtml(person, true) : `<span class="muted">—</span>`}</td>
        <td>${esc(s.short_name || person)}</td>
        <td class="muted">${waiting}</td>
        ${canEdit ? `<td><button type="button" class="btn btn-link btn-sm" onclick="deleteAckSigner('${doc.id}','${s.id}')">×</button></td>` : ""}
      </tr>`;
    }).join("");

    const addedIds = new Set((doc.signers || []).map((s) => s.user?.id).filter(Boolean));
    const addSignerHtml = canEdit
      ? `<div class="ack-people-picker" style="margin-top:8px">
          <p class="muted" style="margin:0 0 6px">Отметьте сотрудников и укажите должность около имени. Должность пишет инициатор — она пойдёт в Word.</p>
          <input id="ackPeopleSearch" class="input" type="search" placeholder="Поиск: фамилия, должность, отдел" oninput="filterAckPeople()" />
          <div id="ackPeopleList" class="ack-people-list">
            ${ackPeopleChecksHtml(meta.people || [], addedIds)}
          </div>
          <div class="toolbar" style="margin-top:8px">
            <button type="button" class="btn btn-secondary btn-sm" onclick="addAckSigner('${doc.id}')">Добавить отмеченных</button>
          </div>
        </div>`
      : "";

    const mySigner = (doc.signers || []).find((s) => s.can_approve && s.user?.id === currentUser?.id)
      || (doc.signers || []).find((s) => s.can_approve);

    document.getElementById("pageContent").innerHTML = `
      <div class="pr-with-chat ack-with-chat">
      <div class="pr-with-chat-main">
      <div class="card form-stack" id="ackDetailForm" style="padding:16px">
        <div style="display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between;align-items:flex-start">
          <div>
            <div class="muted">Лист ознакомления</div>
            <h2 style="margin:0">${esc(doc.number)}</h2>
            <div style="margin-top:6px">${ackStatusBadge(doc.status)} <span class="muted">${esc(doc.status_label || "")}</span>
              · подписали ${doc.signed_count || 0} из ${doc.signers_count || 0}</div>
          </div>
          <div class="muted" style="text-align:right;font-size:13px">
            ${docMetaPersonLine("Создал", doc.creator?.short_name || doc.creator?.display_name, doc.created_at)}<br>
            ${doc.submitted_at ? `На ознакомлении с: ${formatDocDate(doc.submitted_at)}<br>` : ""}
            ${doc.closed_at ? `Закрыто: ${formatDocDate(doc.closed_at)}` : ""}
          </div>
        </div>

        <div class="grid-2">
          <label class="field" style="grid-column:1 / -1"><span>Заголовок *</span>
            <input class="input" id="ackHeading" value="${esc(doc.heading || doc.order_number || "")}" ${canEdit ? "" : "disabled"} placeholder="Например: к приказу № 260922-1 от 22.09.2026 г." /></label>
        </div>
        <label class="field"><span>Текст (необязательно, Times New Roman 10)</span>
          <textarea class="input" id="ackBodyText" rows="3" ${canEdit ? "" : "disabled"} placeholder="Абзац к листу ознакомления">${esc(doc.body_text || "")}</textarea></label>

        ${doc.status === "closed" ? `<div class="card" style="margin:8px 0;padding:12px;background:#f4f8f4">
          <strong>Все ознакомились.</strong>
          ${doc.can_export_pack
            ? ` Скачайте один Word: приказ + лист ознакомления с подписями.`
            : ` Скачайте лист ознакомления с подписями.`}
          <div class="toolbar" style="margin-top:8px">
            ${doc.can_export_pack
              ? `<button type="button" class="btn btn-primary btn-sm" onclick="openAckPackDocx('${doc.id}')">Скачать общий Word</button>`
              : `<button type="button" class="btn btn-primary btn-sm" onclick="openAckDocx('${doc.id}', true)">Скачать лист</button>`}
          </div>
        </div>` : ""}

        <h3 class="card-title" style="margin-top:8px">Файлы <span class="muted" style="font-weight:400">(необязательно, можно несколько)</span></h3>
        <p class="muted" style="margin:0 0 8px">Можно не прикладывать: тогда это просто лист на подписи. Файлы — PDF, Word, Excel, PowerPoint, JPEG и другие изображения. Их видят все, кто получил лист.</p>
        ${doc.current_step ? `<p class="muted" style="margin:0 0 8px">Сейчас ступень <strong>${esc(String(doc.current_step))}</strong>.</p>` : ""}
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          ${(doc.files || []).length
            ? (doc.files || []).map((file, i) => `<span style="display:inline-flex;gap:4px;align-items:center">
                <button type="button" class="btn btn-secondary btn-sm" onclick='${ackFileOpenCall(doc, file, i)}'>Открыть ${esc(file.name || "файл")}</button>
                ${canEdit && file.id ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteAckOrderFile('${doc.id}','${file.id}')">убрать</button>` : ""}
              </span>`).join("")
            : `<span class="muted">Файлов нет — отправится только лист</span>`}
          ${canEdit ? `<label class="btn btn-primary btn-sm" style="cursor:pointer">
              Загрузить файлы
              <input type="file" accept=".pdf,.doc,.docx,.docm,.xls,.xlsx,.xlsm,.ppt,.pptx,.png,.jpg,.jpeg,.gif,.bmp,.tif,.tiff,.webp,.txt,.csv,.rtf,.zip,image/*" multiple hidden onchange="uploadAckOrder('${doc.id}', this.files)" />
            </label>` : ""}
        </div>

        <h3 class="card-title" style="margin-top:12px">Ознакомлены</h3>
        ${canEdit ? `<p class="muted" style="margin:0 0 6px">Ступень — кто за кем. Одинаковый номер получает лист вместе. Следующий номер — только когда все на текущей ступени нажали «Ознакомлен». Перетаскивание меняет порядок строк в печатном листе.</p>` : ""}
        <div style="overflow:auto">
          <table class="data-table">
            <thead><tr>${canEdit ? "<th></th>" : ""}<th>Ступень</th><th>Должность</th><th>Согласование</th><th>ФИО</th><th>Дата</th>${canEdit ? "<th></th>" : ""}</tr></thead>
            <tbody id="ackSignersBody">${signersHtml || `<tr><td colspan="${canEdit ? 7 : 5}" class="muted">Никого не добавили</td></tr>`}</tbody>
          </table>
        </div>
        ${addSignerHtml}

        ${canEdit ? `<div class="toolbar" style="gap:8px;margin-top:12px">
          <button type="button" class="btn btn-secondary" onclick="saveAckDetail('${doc.id}')">Сохранить</button>
          ${doc.can_submit ? `<button type="button" class="btn btn-primary" onclick="submitAckSheet('${doc.id}')">Отправить на ознакомление</button>` : ""}
        </div>` : ""}
      </div>
      ${mySigner ? `<div class="card approval-action-card" style="padding:16px;margin-top:12px">
        <h3 class="card-title">Ваше ознакомление</h3>
        <p class="muted">${(doc.files || []).length ? "Откройте файлы, ознакомьтесь и подтвердите подпись." : "Ознакомьтесь с листом и подтвердите подпись."}${mySigner.step ? ` Ваша ступень ${mySigner.step}.` : ""}</p>
        <div class="toolbar" style="gap:8px;flex-wrap:wrap">
          ${(doc.files || []).map((file) => `<a class="btn btn-secondary" href="${esc(file.url)}" target="_blank" rel="noopener">Скачать ${esc(file.name || "файл")}</a>`).join("")}
          <button type="button" class="btn btn-primary" onclick="approveAckSheet('${doc.id}','${mySigner.id}')">Ознакомлен</button>
        </div>
      </div>` : ""}
      ${entityHistoryBlockHtml("ack", doc.id)}
      </div>
      ${entitySideChatHtml("ack", doc.id, doc.number, "Сообщение по листу ознакомления… Enter — отправить")}
      </div>`;
    mountEntitySideChat("ack", doc.id, doc.number);
    mountEntityHistory("ack", doc.id);
    if (canEdit) bindAckSignerDrag(doc.id);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
    navigate("#ack");
  }
}

function ackPeopleChecksHtml(people, addedIds) {
  const have = addedIds instanceof Set ? addedIds : new Set(addedIds || []);
  return (people || []).map((u) => {
    const name = u.short_name || u.display_name || u.login || "Сотрудник";
    const dept = u.department_name || "";
    const search = `${name} ${u.display_name || ""} ${u.job_title || ""} ${dept}`.toLowerCase();
    const already = have.has(u.id);
    return `<label class="ack-person" data-search="${esc(search)}">
      <input type="checkbox" class="ack-person-check" value="${esc(u.id)}"${already ? " checked disabled" : ""} />
      <span class="ack-person-main">
        <span class="ack-person-name"><strong>${esc(name)}</strong>${dept ? ` <span class="muted">${esc(dept)}</span>` : ""}${already ? ` <span class="muted">· уже в списке</span>` : ""}</span>
        <input class="input ack-person-job" type="text" placeholder="Должность *" maxlength="256"
          value="${esc(u.job_title || "")}" ${already ? "disabled" : ""}
          onclick="event.stopPropagation()" onmousedown="event.stopPropagation()" />
      </span>
    </label>`;
  }).join("") || `<p class="muted">Нет сотрудников</p>`;
}

function filterAckPeople() {
  const q = (document.getElementById("ackPeopleSearch")?.value || "").trim().toLowerCase();
  document.querySelectorAll("#ackPeopleList .ack-person").forEach((row) => {
    row.style.display = !q || (row.dataset.search || "").includes(q) ? "" : "none";
  });
}

function pendingAckSigners() {
  return [...document.querySelectorAll(".ack-person-check:checked:not(:disabled)")].map((el) => {
    const job = el.closest(".ack-person")?.querySelector(".ack-person-job")?.value.trim() || "";
    return { user_id: el.value, job_title: job };
  }).filter((s) => s.user_id);
}

function collectAckSignerJobs() {
  return [...document.querySelectorAll(".ack-signer-job")].map((el) => {
    const id = el.getAttribute("data-signer-id") || "";
    const stepEl = document.querySelector(`.ack-signer-step[data-signer-id="${id}"]`);
    const step = Math.max(1, Math.min(99, parseInt(stepEl?.value, 10) || 1));
    return { id, job_title: el.value.trim(), step };
  }).filter((s) => s.id);
}

function ackJobsMissingMessage() {
  const missingInTable = collectAckSignerJobs().some((s) => !s.job_title);
  const missingPending = pendingAckSigners().some((s) => !s.job_title);
  if (missingInTable || missingPending) {
    return "Укажите должность для каждого сотрудника";
  }
  return "";
}

function bindAckSignerDrag(ackId) {
  const tbody = document.getElementById("ackSignersBody");
  if (!tbody) return;
  let dragged = null;
  let origin = "";
  const orderKey = () => [...tbody.querySelectorAll("tr[data-signer-id]")].map((tr) => tr.dataset.signerId).join(",");
  tbody.querySelectorAll("tr[data-signer-id]").forEach((row) => {
    row.addEventListener("dragstart", (e) => {
      if (e.target.closest("button, a, input")) {
        e.preventDefault();
        return;
      }
      dragged = row;
      origin = orderKey();
      row.classList.add("is-dragging");
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", row.dataset.signerId || "");
    });
    row.addEventListener("dragover", (e) => {
      e.preventDefault();
      if (!dragged || dragged === row) return;
      const rect = row.getBoundingClientRect();
      if (e.clientY > rect.top + rect.height / 2) row.after(dragged);
      else row.before(dragged);
    });
    row.addEventListener("dragend", async () => {
      row.classList.remove("is-dragging");
      const moved = dragged;
      dragged = null;
      if (!moved || orderKey() === origin) return;
      const ids = orderKey().split(",").filter(Boolean);
      try {
        await api(`/api/ack/${ackId}/signers/order`, {
          method: "PUT",
          body: JSON.stringify({ signer_ids: ids }),
        });
      } catch (err) {
        toast(err.message || "Не удалось сохранить порядок", "error");
        renderAckDetail(ackId);
      }
    });
  });
}

async function saveAckDetail(ackId) {
  try {
    await saveAckDetailSilent(ackId);
    toast("Сохранено", "success");
    renderAckDetail(ackId);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function uploadAckOrder(ackId, fileList) {
  const files = [...(fileList || [])];
  if (!files.length) return;
  try {
    for (const file of files) {
      const fd = new FormData();
      fd.append("file", file);
      await api(`/api/ack/${ackId}/order`, { method: "POST", body: fd });
    }
    toast(files.length > 1 ? `Загружено файлов: ${files.length}` : "Файл загружен", "success");
    renderAckDetail(ackId);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
    renderAckDetail(ackId);
  }
}

async function deleteAckOrderFile(ackId, fileId) {
  if (!await confirmModal("Убрать этот файл с листа?", "Убрать")) return;
  try {
    await api(`/api/ack/${ackId}/order/${fileId}`, { method: "DELETE" });
    toast("Файл убран", "success");
    renderAckDetail(ackId);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function addAckSigner(ackId) {
  const signers = pendingAckSigners();
  if (!signers.length) return toast("Отметьте сотрудников галочками", "error");
  if (signers.some((s) => !s.job_title)) {
    return toast("Укажите должность для каждого отмеченного сотрудника", "error");
  }
  try {
    await saveAckDetailSilent(ackId);
    for (const signer of signers) {
      await api(`/api/ack/${ackId}/signers`, {
        method: "POST",
        body: JSON.stringify(signer),
      });
    }
    toast(signers.length > 1 ? `Добавлено: ${signers.length}` : "Сотрудник добавлен", "success");
    renderAckDetail(ackId);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function saveAckDetailSilent(ackId) {
  await api(`/api/ack/${ackId}`, {
    method: "PATCH",
    body: JSON.stringify({
      heading: document.getElementById("ackHeading")?.value || "",
      body_text: document.getElementById("ackBodyText")?.value || "",
      signer_jobs: collectAckSignerJobs(),
    }),
  });
}

async function deleteAckSigner(ackId, signerId) {
  try {
    await api(`/api/ack/${ackId}/signers/${signerId}`, { method: "DELETE" });
    renderAckDetail(ackId);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function submitAckSheet(ackId) {
  const pending = pendingAckSigners();
  const already = document.querySelectorAll("tr[data-signer-id]").length;
  if (!pending.length && !already) {
    return toast("Отметьте хотя бы одного сотрудника галочкой в списке", "error");
  }
  const missing = ackJobsMissingMessage();
  if (missing) return toast(missing, "error");
  try {
    await saveAckDetailSilent(ackId);
    await api(`/api/ack/${ackId}/submit`, {
      method: "POST",
      body: JSON.stringify({ signers: pending }),
    });
    toast("Отправлено на ознакомление", "success");
    renderAckDetail(ackId);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function approveAckSheet(ackId, signerId) {
  try {
    await api(`/api/ack/${ackId}/approve`, {
      method: "POST",
      body: JSON.stringify({ signer_id: signerId }),
    });
    toast("Подпись поставлена", "success");
    renderAckDetail(ackId);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function deleteAckSheet(ackId) {
  if (!await confirmModal("Удалить черновик листа ознакомления?", "Удалить", true)) return;
  try {
    await api(`/api/ack/${ackId}`, { method: "DELETE" });
    toast("Удалено", "success");
    navigate("#ack");
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function openAckDocx(ackId, download) {
  try {
    const res = await fetch(`/api/ack/${ackId}/export.docx`, { credentials: "same-origin", headers: authHeaders() });
    if (!res.ok) throw new Error("Не удалось получить Word");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    if (download) {
      const a = document.createElement("a");
      a.href = url;
      a.download = `${window._ackDoc?.number || "LO"}.docx`;
      a.click();
    } else {
      window.open(url, "_blank", "noopener");
    }
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function openAckPackDocx(ackId) {
  try {
    const res = await fetch(`/api/ack/${ackId}/pack.docx`, { credentials: "same-origin", headers: authHeaders() });
    if (!res.ok) {
      let msg = "Не удалось собрать общий Word";
      try { const data = await res.json(); if (data?.detail) msg = data.detail; } catch (_) {}
      throw new Error(msg);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${window._ackDoc?.number || "LO"}_prikaz.docx`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function saveRwQcLines(rwId) {
  const lines = [...document.querySelectorAll("#rwLinesBody tr[data-line-id]")].map((tr) => ({
    id: tr.getAttribute("data-line-id"),
    signed_qc: tr.querySelector(".rw-qc-line")?.value || "",
  }));
  try {
    await api(`/api/rw/${rwId}/qc-lines`, { method: "PATCH", body: JSON.stringify({ lines }) });
    toast("Сохранено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function markAllRwQc(rwId) {
  try {
    await api(`/api/rw/${rwId}/qc-lines`, { method: "PATCH", body: JSON.stringify({ mark_all: true }) });
    toast("Подписано на всех строках", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function submitRwQc(rwId) {
  try {
    const lines = [...document.querySelectorAll("#rwLinesBody tr[data-line-id]")].map((tr) => ({
      id: tr.getAttribute("data-line-id"),
      signed_qc: tr.querySelector(".rw-qc-line")?.value || "",
    }));
    if (lines.length) {
      await api(`/api/rw/${rwId}/qc-lines`, { method: "PATCH", body: JSON.stringify({ lines }) });
    }
    await api(`/api/rw/${rwId}/qc/submit`, { method: "POST", body: "{}" });
    toast("Переделка закрыта", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function openRwDocx(rwId, download) {
  try {
    const res = await fetch(`/api/rw/${rwId}/export.docx`, { credentials: "same-origin", headers: authHeaders() });
    if (!res.ok) throw new Error("Не удалось получить Word");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    if (download) {
      const a = document.createElement("a");
      a.href = url;
      a.download = `RW-${window._rwDoc?.number || rwId}.docx`;
      a.click();
    } else {
      window.open(url, "_blank", "noopener");
    }
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

function defaultPrApprovalCustomization() {
  return { removed_step_keys: ["process_engineer"], custom_approvers: [] };
}

function prDefaultProjectManager() {
  const pos = (window._prApprovalPositions || []).find((p) => p.code === "project_manager");
  const user = pos?.default_user;
  if (!user?.id) return null;
  return {
    user_id: String(user.id),
    job_title: user.job_title || pos.title || "Проектный менеджер",
    display_name: user.short_name || user.display_name || "",
  };
}

function normalizePrApprovalCustomization(raw) {
  const base = defaultPrApprovalCustomization();
  if (!raw || typeof raw !== "object") return base;
  base.removed_step_keys = ["process_engineer"];
  base.custom_approvers = (raw.custom_approvers || [])
    .filter((c) => c && c.user_id)
    .slice(0, 10)
    .map((c) => ({
      user_id: String(c.user_id),
      job_title: String(c.job_title || ""),
      display_name: String(c.display_name || ""),
    }));
  return base;
}

function prApprovalCustomizationPayload() {
  return normalizePrApprovalCustomization(window._prApprovalCustomization);
}

function prMidApproversPreviewHtml() {
  const cust = prApprovalCustomizationPayload();
  const pm = prDefaultProjectManager();
  const rows = [];
  if (pm) {
    rows.push(`<li><strong>${esc(pm.job_title || "Проектный менеджер")}</strong> · ${esc(pm.display_name || "—")}</li>`);
  }
  const extra = (cust.custom_approvers || []).filter((c) => !pm || c.user_id !== pm.user_id);
  extra.forEach((c) => {
    rows.push(`<li><strong>${esc(c.job_title || "Согласующий")}</strong> · ${esc(c.display_name || "—")}</li>`);
  });
  if (!rows.length) {
    return '<p class="muted" style="margin:0">Никого не добавлено</p>';
  }
  return `<ul class="pr-approvers-preview">${rows.join("")}</ul>`;
}

function renderPrApproversPanel() {
  const box = document.getElementById("prApproversPreview");
  if (box) box.innerHTML = prMidApproversPreviewHtml();
}

async function openPrApproversModal(keepDraft = false) {
  const cust =
    keepDraft && window._prApproversDraft
      ? normalizePrApprovalCustomization(window._prApproversDraft)
      : structuredClone(prApprovalCustomizationPayload());
  window._prApproversDraft = cust;
  openModal(
    "Согласующие",
    `<div class="form-stack pr-approvers-modal">
      <div>
        <strong>Всегда в цепочке</strong>
        <div id="prDefaultApprover">${prDefaultApproverHtml()}</div>
      </div>
      <div>
        <div class="toolbar" style="margin-bottom:8px">
          <strong>Дополнительные согласующие</strong>
          <button type="button" class="btn btn-secondary btn-sm" onclick="openPrAddCustomApproverPicker()">+ Добавить</button>
        </div>
        <div id="prCustomApproversList">${prCustomApproversListHtml(cust.custom_approvers)}</div>
      </div>
      <p class="field-hint">Проектный менеджер согласует каждый PR. Дополнительных можно добавить до отправки.</p>
    </div>`,
    `<button class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button class="btn btn-primary" onclick="applyPrApproversModal()">Готово</button>`
  );
}

function prDefaultApproverHtml() {
  const pm = prDefaultProjectManager();
  if (!pm) return '<p class="muted">Проектный менеджер не назначен в справочнике должностей</p>';
  return `<ul class="pr-approvers-preview"><li><strong>${esc(pm.job_title || "Проектный менеджер")}</strong> · ${esc(pm.display_name || "—")}</li></ul>`;
}

function prCustomApproversListHtml(list) {
  const pm = prDefaultProjectManager();
  const extra = (list || []).filter((c) => !pm || c.user_id !== pm.user_id);
  if (!extra.length) return '<p class="muted" id="prCustomApproversEmpty">Никого не добавлено</p>';
  const items = extra.map((c) => {
    const i = list.indexOf(c);
    return `<li>
      <strong>${esc(c.job_title || "Согласующий")}</strong> · ${esc(c.display_name || "")}
      <button type="button" class="btn btn-link btn-sm" onclick="removePrCustomApprover(${i})">убрать</button>
    </li>`;
  }).join("");
  return `<ul class="pr-approvers-preview" id="prCustomApproversItems">${items}</ul>`;
}

function togglePrRemovableApprover(stepKey, keep) {
  const draft = window._prApproversDraft || defaultPrApprovalCustomization();
  const set = new Set(draft.removed_step_keys || []);
  if (keep) set.delete(stepKey);
  else set.add(stepKey);
  draft.removed_step_keys = [...set];
  window._prApproversDraft = draft;
}

function removePrCustomApprover(idx) {
  const draft = window._prApproversDraft || defaultPrApprovalCustomization();
  draft.custom_approvers = (draft.custom_approvers || []).filter((_, i) => i !== idx);
  window._prApproversDraft = draft;
  const box = document.getElementById("prCustomApproversList");
  if (box) box.innerHTML = prCustomApproversListHtml(draft.custom_approvers);
}

async function openPrAddCustomApproverPicker() {
  const users = await loadDmCandidates();
  if (!users.length) return;
  window._prApproverCandidates = users;
  const existing = new Set((window._prApproversDraft?.custom_approvers || []).map((c) => c.user_id));
  const pm = prDefaultProjectManager();
  if (pm) existing.add(pm.user_id);
  openModal(
    "Добавить согласующего",
    `<div class="form-stack">
      <label class="field"><span>Поиск по ФИО</span>
        <input id="prApproverSearch" class="input" type="search" placeholder="Фамилия, имя…" oninput="filterPrApproverOptions()" />
      </label>
      <div id="prApproverUserList" class="dm-user-list">${users
        .filter((u) => !existing.has(u.id))
        .map((u) => prApproverOptionHtml(u))
        .join("") || '<p class="muted" style="padding:12px">Нет доступных сотрудников</p>'}</div>
      <label class="field"><span>Должность в Excel (A25–A27)</span>
        <input id="prApproverJobTitle" class="input" placeholder="Подставится из профиля, можно изменить" />
      </label>
    </div>`,
    `<button class="btn btn-secondary" onclick="openPrApproversModal(true)">Назад</button>
     <button class="btn btn-primary" onclick="confirmPrCustomApprover()">Добавить</button>`
  );
}

function prApproverOptionHtml(u) {
  const search = esc(`${u.display_name || ""} ${u.login || ""} ${u.job_title || ""}`.toLowerCase());
  const short =
    u.short_name ||
    formatShortName(u.last_name, u.first_name, u.display_name) ||
    u.display_name ||
    "";
  return `<label class="dm-user-option" data-search="${search}" data-job="${esc(u.job_title || "")}" data-short="${esc(short)}">
    <input type="radio" name="prApproverUser" value="${esc(u.id)}" onchange="onPrApproverUserPicked(this)" />
    <span class="dm-user-option-body">
      <strong>${esc(u.display_name || u.login || "Сотрудник")}</strong>
      ${u.job_title ? `<span class="muted">${esc(u.job_title)}</span>` : ""}
    </span>
  </label>`;
}

function filterPrApproverOptions() {
  const q = (document.getElementById("prApproverSearch")?.value || "").trim().toLowerCase();
  document.querySelectorAll("#prApproverUserList .dm-user-option").forEach((opt) => {
    opt.style.display = !q || (opt.dataset.search || "").includes(q) ? "" : "none";
  });
}

function onPrApproverUserPicked(input) {
  const opt = input?.closest?.(".dm-user-option");
  const jobField = document.getElementById("prApproverJobTitle");
  // Всегда подставляем должность выбранного — иначе при смене человека
  // (сначала PM, потом ведущий) залипает старое название роли.
  if (jobField && opt) jobField.value = opt.dataset.job || "";
}

function confirmPrCustomApprover() {
  const input = document.querySelector('input[name="prApproverUser"]:checked');
  if (!input) return toast("Выберите сотрудника", "error");
  const pm = prDefaultProjectManager();
  if (pm && input.value === pm.user_id) {
    return toast("Проектный менеджер уже стоит в цепочке каждого PR", "error");
  }
  const opt = input.closest(".dm-user-option");
  const draft = window._prApproversDraft || defaultPrApprovalCustomization();
  if ((draft.custom_approvers || []).some((c) => c.user_id === input.value)) {
    return toast("Этот сотрудник уже добавлен", "error");
  }
  if ((draft.custom_approvers || []).length >= 10) {
    return toast("Не больше 10 дополнительных согласующих", "error");
  }
  const jobTitle = (document.getElementById("prApproverJobTitle")?.value || opt?.dataset.job || "").trim();
  draft.custom_approvers = [
    ...(draft.custom_approvers || []),
    {
      user_id: input.value,
      job_title: jobTitle || "Согласующий",
      display_name: opt?.dataset.short || "",
    },
  ];
  window._prApproversDraft = draft;
  openPrApproversModal(true);
}

function applyPrApproversModal() {
  window._prApprovalCustomization = normalizePrApprovalCustomization(window._prApproversDraft);
  closeModal();
  renderPrApproversPanel();
}

async function renderPrEditor(prId) {
  const isNew = !prId || prId === "new";
  document.getElementById("pageTitle").textContent = isNew ? "Новый PR" : "PR";
  try {
  const [managers, buyers, doc, positions] = await Promise.all([
    api("/api/pr/managers"),
    api("/api/pr/procurement"),
    isNew ? Promise.resolve(null) : api(`/api/pr/${prId}`),
    api("/api/approvals/positions").catch(() => []),
  ]);
  const buyerSetsPrices = isNew ? true : !!doc?.buyer_sets_prices;
  window._prEditBuyerSetsPrices = buyerSetsPrices;
  window._prApprovalPositions = Array.isArray(positions) ? positions : [];
  window._prApprovalCustomization = normalizePrApprovalCustomization(
    isNew ? defaultPrApprovalCustomization() : doc?.approval_customization
  );
  const canEditApprovers = isNew || (doc?.can_edit && doc?.creator?.id === currentUser?.id);
  if (!isNew && !doc?.can_edit) {
    window._prViewDoc = doc;
    window._pageAiData = {
      kind: "pr",
      pr: doc,
      payments: window._prPaymentsData || null,
      kp: window._prKpData || null,
      phases: window._prPhases || null,
    };
    const phases = prPhaseState(doc, null);
    const active = prDefaultPhase(phases);
    window._prActivePhase = active;
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head">
        <button type="button" class="btn btn-link" onclick="navigate('#inbox')">← На дашборд</button>
        <div>
          <h1 class="page-title">${esc(doc.display_number)} ${prStatusBadge(doc.status)}</h1>
        </div>
      </div>
      <div class="pr-with-chat">
        <div class="pr-with-chat-main">
          <div class="card" style="padding:20px">
            <div class="pr-meta-grid">
              <div><span class="muted">Исполнитель</span><div>${esc(doc.creator?.job_title || "—")} · ${esc(doc.creator?.short_name || "")}</div></div>
              <div><span class="muted">Руководитель</span><div>${esc(doc.direct_manager?.job_title || "—")} · ${esc(doc.direct_manager?.short_name || "—")}</div></div>
              <div><span class="muted">Приоритет</span><div>${esc(doc.priority_label || String(doc.priority || "—"))}</div></div>
              <div><span class="muted">Создано</span><div>${formatDocDate(doc.created_at)}</div></div>
              ${doc.total_amount ? `<div><span class="muted">Итого, ₸</span><div><strong>${esc(doc.total_amount)}</strong></div></div>` : ""}
            </div>
            ${prLinesTableHtml(doc.lines, false)}
            <div class="toolbar" style="margin-top:16px">
              <button type="button" class="btn btn-primary" onclick="downloadPrDocx('${doc.id}')">Скачать Word</button>
              <button type="button" class="btn btn-secondary" onclick="previewPrExport('${doc.id}')">Открыть превью</button>
              <button type="button" class="btn btn-secondary" onclick="openPrChangeRequestModal('${doc.id}')">Запросить изменение</button>
              <span id="deletionReqBox-pr-${doc.id}"></span>
              ${doc.can_delete ? `<button type="button" class="btn btn-danger" onclick="deletePrDocument('${doc.id}','${esc(doc.display_number)}')">Удалить PR навсегда</button>` : ""}
            </div>
            <div id="prChangeRequestsBox" style="margin-top:12px"></div>
          </div>
          ${prPhasesStripHtml(phases, active)}
          <div class="pr-phase-panel" data-pr-phase-panel="approval" ${active === "approval" ? "" : "hidden"}>
            ${prApprovalPanelHtml(doc, managers, buyers)}
          </div>
          <div class="pr-phase-panel" data-pr-phase-panel="payment" id="prPhasePayment" ${active === "payment" ? "" : "hidden"}>
            <div class="card" style="padding:16px"><p class="muted">Загрузка…</p></div>
          </div>
          <div class="pr-phase-panel" data-pr-phase-panel="logistics" id="prPhaseLogistics" ${active === "logistics" ? "" : "hidden"}>
            <div class="card" style="padding:16px"><p class="muted">Загрузка…</p></div>
          </div>
          ${entityHistoryBlockHtml("pr", doc.id)}
        </div>
        ${prSideChatHtml(doc.id, doc.display_number)}
      </div>`;
    hydrateSecureImages();
    loadPrPayments(doc.id);
    loadPrChangeRequests(doc.id);
    mountPrSideChat(doc.id);
    mountEntityHistory("pr", doc.id);
    mountDeletionRequestControls("pr", doc.id, doc.display_number, `deletionReqBox-pr-${doc.id}`);
    return;
  }
  window._prViewDoc = null;
  if (doc) {
    window._pageAiData = { kind: "pr", pr: doc, mode: "edit" };
  } else {
    window._pageAiData = { kind: "pr", mode: "new" };
  }
  const creator = currentUser || doc?.creator || {};
  const managerId = doc?.direct_manager?.id || "";
  const backNav = isNew
    ? `<button type="button" class="btn btn-link" onclick="navigate('#new-request')">← Выбор типа заявки</button>`
    : `<button type="button" class="btn btn-link" onclick="navigate('#inbox')">← На дашборд</button>`;
  const revisionTask = (doc?.approval?.tasks || [])
    .filter((t) => t.decision === "revision" || t.status === "revision")
    .sort((a, b) => String(b.decided_at || "").localeCompare(String(a.decided_at || "")))[0];
  const revisionBanner = (!isNew && doc?.status === "revision")
    ? `<div class="card" style="margin-bottom:12px;border-left:4px solid var(--warn, #e6a700);padding:14px">
        <strong>PR вернули на доработку.</strong>
        <div class="muted" style="margin-top:4px">Исправьте характеристики / позиции и нажмите «Отправить на согласование». Уже согласованные шаги сохраняются — снова решит только тот, кто запросил доработку, затем цепочка пойдёт дальше.</div>
        ${revisionTask?.comment ? `<div style="margin-top:8px"><strong>Что доработать:</strong> ${esc(revisionTask.comment)}</div>` : ""}
        ${revisionTask?.assignee ? `<div class="muted" style="margin-top:4px">Запросил: ${esc(revisionTask.assignee.short_name || revisionTask.assignee.display_name || "")}${revisionTask.decided_at ? ` · ${formatDocDate(revisionTask.decided_at)}` : ""}</div>` : ""}
      </div>`
    : "";
  document.getElementById("pageContent").innerHTML = `
    <div class="page-head">
      ${backNav}
      <h1 class="page-title">${isNew ? "Новый PR" : `${esc(doc.display_number)} ${prStatusBadge(doc.status)}`}</h1>
    </div>
    ${revisionBanner}
    <div class="${!isNew && doc ? "pr-with-chat" : ""}">
    <div class="${!isNew && doc ? "pr-with-chat-main" : ""}">
    <div class="card pr-editor-card">
      <h3 class="card-title">Титульный лист (Word)</h3>
      <div class="pr-meta-grid">
        <div class="pr-meta-block">
          <div class="muted">Исполнитель · A19 / B19</div>
          <strong>${esc(creator.job_title || "Укажите должность в профиле")}</strong>
          <div>${esc(creator.short_name || formatShortName(creator.last_name, creator.first_name, creator.display_name))}</div>
        </div>
        <div class="pr-meta-block">
          <label class="field"><span>Непосредственный руководитель · A22 / B22</span>
            <select id="prManager" class="select" onchange="updatePrManagerPreview()">
              <option value="">— не указан (если вы глава отдела) —</option>
              ${managers.map(m => `<option value="${m.id}" data-title="${esc(m.job_title || "")}" data-short="${esc(m.short_name)}"${managerId === m.id ? " selected" : ""}>${esc(prManagerOptionLabel(m))}</option>`).join("")}
            </select>
          </label>
          <p class="field-hint">Если руководитель не указан, шаг пропускается.</p>
          <div id="prManagerPreview" class="muted" style="margin-top:6px"></div>
        </div>
      </div>
      <label class="field" style="margin-top:12px"><span>Cost Code <span class="muted">(обязательно)</span></span>
        <select id="prCostCode" class="select" onchange="updatePrCostCodeHint()">${prCostCodeOptionsHtml(window._prCostCodes || [], doc?.cost_code || "")}</select>
      </label>
      <div id="prCostCodeHint" class="field-hint" style="margin-top:4px"></div>
      <label class="field" style="margin-top:12px"><span>Приоритет <span class="muted">(обязательно)</span></span>
        <select id="prPriority" class="select">
          <option value="1"${Number(doc?.priority) === 1 ? " selected" : ""}>1 — высший</option>
          <option value="2"${!doc?.priority || Number(doc?.priority) === 2 ? " selected" : ""}>2 — средний</option>
          <option value="3"${Number(doc?.priority) === 3 ? " selected" : ""}>3 — низший</option>
        </select>
      </label>
      <p class="field-hint">Отмечается в бланке Word (☑ 1 / 2 / 3).</p>
      <label class="field" style="margin-top:12px"><span>Причина / описание (опционально)</span>
        <textarea id="prReason" class="input input-autosize" rows="1" placeholder="Для производственных нужд">${esc(doc?.request_reason || "")}</textarea>
      </label>
      <div class="pr-approvers-block" style="margin-top:20px">
        <div class="toolbar" style="align-items:center;margin-bottom:8px">
          <h3 class="card-title" style="margin:0">Согласующие</h3>
          ${canEditApprovers ? `<button type="button" class="btn btn-secondary btn-sm" onclick="openPrApproversModal()">Редактировать согласующих</button>` : ""}
        </div>
        <div id="prApproversPreview">${prMidApproversPreviewHtml()}</div>
      </div>
      <h3 class="card-title" style="margin-top:20px">Запрашиваемая продукция</h3>
      <p class="muted" style="margin-bottom:10px">${buyerSetsPrices
        ? "Заполните состав заявки без цен. После согласующих технический директор назначит закупщика, который внесёт цены перед печатью."
        : "Строки попадут в бланк Word. Укажите цену до по каждой позиции."}</p>
      ${prLinesTableHtml(doc?.lines, true, !buyerSetsPrices)}
      <div class="toolbar" style="margin-top:16px">
        <button type="button" class="btn btn-primary" onclick="savePrDocument('${isNew ? "" : doc.id}')">Сохранить</button>
        ${isNew || !doc ? "" : `<button type="button" class="btn btn-primary" onclick="downloadPrDocx('${doc.id}')">Скачать Word</button>
        <button type="button" class="btn btn-secondary" onclick="previewPrExport('${doc.id}')">Открыть превью</button>
        <button type="button" class="btn btn-secondary" onclick="openPrChangeRequestModal('${doc.id}')">Запросить изменение</button>`}
        ${!isNew && doc?.can_submit ? `<button type="button" class="btn btn-primary" onclick="submitPrDocument('${doc.id}')">Отправить на согласование</button>` : ""}
        ${!isNew && doc?.can_delete ? `<button type="button" class="btn btn-danger" onclick="deletePrDocument('${doc.id}','${esc(doc.display_number)}')">Удалить PR навсегда</button>` : ""}
        ${!isNew && doc ? `<span id="deletionReqBox-pr-${doc.id}"></span>` : ""}
      </div>
      ${!isNew && doc ? `<div id="prChangeRequestsBox" style="margin-top:12px"></div>` : ""}
    </div>
    ${!isNew && doc ? prApprovalPanelHtml(doc, managers, buyers) : ""}
    ${!isNew && doc ? entityHistoryBlockHtml("pr", doc.id) : ""}
    </div>
    ${!isNew && doc ? prSideChatHtml(doc.id, doc.display_number) : ""}
    </div>`;
  updatePrManagerPreview();
  await loadPrCostCodes(doc?.cost_code || "");
  hydrateSecureImages();
  bindAutosizeFields(document.getElementById("pageContent"));
  if (!isNew && doc) {
    loadPrChangeRequests(doc.id);
    mountPrSideChat(doc.id);
    mountEntityHistory("pr", doc.id);
    mountDeletionRequestControls("pr", doc.id, doc.display_number, `deletionReqBox-pr-${doc.id}`);
  }
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка загрузки PR")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">← На дашборд</button></div>`;
    toast(e.message, "error");
  }
}

async function submitPrDocument(prId) {
  if (!(await confirmModal("Отправить PR на согласование? После отправки редактирование будет закрыто."))) return;
  try {
    // Сохраняем текущие правки формы, чтобы согласующим ушла актуальная версия.
    if (document.getElementById("prLinesBody")) {
      const lines = collectPrLinesFromDom();
      if (!lines.length) return toast("Добавьте хотя бы одну позицию", "error");
      if (!lines.every(l => l.item_name)) return toast("У каждой строки должно быть наименование", "error");
      if (!window._prEditBuyerSetsPrices && !lines.every(l => l.price_to)) {
        return toast("У каждой строки должна быть указана цена до", "error");
      }
      await api(`/api/pr/${prId}`, {
        method: "PATCH",
        body: JSON.stringify({
          direct_manager_id: document.getElementById("prManager")?.value || null,
          request_reason: document.getElementById("prReason")?.value.trim() || "",
          priority: Number(document.getElementById("prPriority")?.value || 2),
          cost_code: document.getElementById("prCostCode")?.value || undefined,
          lines,
          approval_customization: prApprovalCustomizationPayload(),
        }),
      });
    }
    await api(`/api/pr/${prId}/submit`, { method: "POST", body: "{}" });
    toast("PR отправлен на согласование", "success");
    navigate(`#pr/${prId}`);
  } catch (e) {
    toast(e.message, "error");
  }
}

async function deletePrDocument(prId, displayNumber) {
  const label = displayNumber || "PR";
  const ok = await confirmModal(
    `${label} будет удалён безвозвратно вместе с маршрутом согласования, вложениями и уведомлениями. Номер освободится для следующих PR. Продолжить?`,
    "Удалить PR",
    true
  );
  if (!ok) return;
  try {
    await api(`/api/pr/${prId}`, { method: "DELETE", dedupeKey: `delete-pr:${prId}` });
    closeModal();
    toast("PR удалён, номер освобождён", "success");
    const hash = String(location.hash || "");
    if (hash.includes("register") || window._prRegister) {
      navigate("#registers/pr");
    } else {
      navigate("#inbox");
    }
  } catch (e) {
    toast(e.message || "Не удалось удалить PR", "error");
  }
}

const FORM_DELETE_LABELS = {
  mr: "ПЗ",
  dr: "ЗР КТД",
  rw: "Rework",
  dwg: "Чертёж",
  ncr: "NCR",
  wh: "Запрос на склад",
};

const FORM_DELETE_ROUTES = {
  mr: "#mr",
  dr: "#dr",
  rw: "#rw",
  dwg: "#dwg",
  ncr: "#ncr",
  wh: "#wh",
};

function adminDeleteFormBtn(doc, formType, labelField = "number") {
  if (!doc?.can_delete) return "";
  const label = doc[labelField] || doc.display_number || doc.number || "";
  const route = FORM_DELETE_ROUTES[formType] || "#inbox";
  const typeLabel = FORM_DELETE_LABELS[formType] || formType.toUpperCase();
  return `<button type="button" class="btn btn-danger" onclick="deleteFormDocument('${formType}','${doc.id}','${esc(label)}','${route}')">Удалить ${esc(typeLabel)} навсегда</button>`;
}

async function deleteFormDocument(formType, docId, label, fallbackRoute) {
  const typeLabel = FORM_DELETE_LABELS[formType] || formType.toUpperCase();
  const display = label || typeLabel;
  const ok = await confirmModal(
    `${display} будет удалён безвозвратно вместе с маршрутом согласования, вложениями и уведомлениями. Продолжить?`,
    `Удалить ${typeLabel}`,
    true
  );
  if (!ok) return;
  try {
    await api(`/api/admin/documents/${formType}/${docId}`, {
      method: "DELETE",
      dedupeKey: `delete-${formType}:${docId}`,
    });
    closeModal();
    toast(`${typeLabel} удалён`, "success");
    navigate(fallbackRoute || FORM_DELETE_ROUTES[formType] || "#inbox");
  } catch (e) {
    toast(e.message || `Не удалось удалить ${typeLabel}`, "error");
  }
}

async function uploadApprovalStamp(taskId) {
  const input = document.getElementById("approvalStampFile");
  const file = input?.files?.[0];
  if (!file) return toast("Выберите файл печати", "error");
  const fd = new FormData();
  fd.append("file", file);
  try {
    await uploadWithProgress(`/api/approvals/tasks/${taskId}/stamp`, fd);
    toast("Печать загружена", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function uploadApprovalAttachment(taskId, { silent = false } = {}) {
  const input = document.getElementById("approvalAttachFile");
  const files = input?.files ? [...input.files] : [];
  if (!files.length) {
    if (!silent) toast("Выберите файл", "error");
    return false;
  }
  const fd = new FormData();
  files.forEach(f => fd.append("files", f));
  try {
    await uploadWithProgress(`/api/approvals/tasks/${taskId}/attachment`, fd);
    if (!silent) {
      toast(files.length > 1 ? "Файлы загружены" : "Файл загружен", "success");
      renderRoute();
    }
    return true;
  } catch (e) {
    toast(e.message, "error");
    return false;
  }
}

async function deleteApprovalAttachment(taskId, attachmentId) {
  if (!(await confirmModal("Удалить этот файл?"))) return;
  try {
    await api(`/api/approvals/tasks/${taskId}/attachments/${attachmentId}`, { method: "DELETE" });
    toast("Файл удалён", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function downloadApprovalAttachment(taskId, filename) {
  try {
    await downloadBlob(`/api/approvals/tasks/${taskId}/attachment`, filename || "attachment");
  } catch (e) {
    toast(e.message || "Не удалось скачать файл", "error");
  }
}

async function downloadApprovalAttachmentById(taskId, attachmentId, filename) {
  try {
    const url = attachmentId === "legacy"
      ? `/api/approvals/tasks/${taskId}/attachment`
      : `/api/approvals/tasks/${taskId}/attachments/${attachmentId}`;
    await downloadBlob(url, filename || "attachment");
  } catch (e) {
    toast(e.message || "Не удалось скачать файл", "error");
  }
}

async function adminResetSignature(formType, id, title) {
  const label = (title || "").trim() || "шаг";
  if (!(await confirmModal(`Снять подпись «${label}»?\n\nСотрудник сможет подписать заново. Последующие шаги будут откатаны.`))) return;
  const comment = window.prompt("Комментарий администратора (необязательно):") || "";
  const body = { form_type: formType, comment };
  if (formType === "pr") body.task_id = id;
  else body.approval_id = id;
  try {
    await api("/api/admin/signatures/reset", { method: "POST", body: JSON.stringify(body) });
    toast("Подпись снята", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось снять подпись", "error");
  }
}

async function decideApprovalTask(taskId, decision) {
  const comment = document.getElementById("approvalComment")?.value.trim() || "";
  const next = document.getElementById("approvalNextAssignee")?.value || null;
  const urgencyEl = document.getElementById("approvalUrgency");
  const urgency = urgencyEl?.value ? parseInt(urgencyEl.value, 10) : null;
  if (decision === "approved" && document.getElementById("approvalNextAssignee") && !next) {
    return toast("Выберите ответственного закупщика или логиста", "error");
  }
  if (decision === "approved" && urgencyEl && !urgency) {
    return toast("Укажите срочность PR", "error");
  }
  if ((decision === "rejected" || decision === "revision") && !comment) {
    const field = document.getElementById("approvalComment");
    if (field) { field.focus(); field.classList.add("input-error"); }
    return toast(
      decision === "revision"
        ? "Напишите, что нужно доработать"
        : "Укажите причину: кто не согласовал и почему",
      "error"
    );
  }
  const priceRows = [...document.querySelectorAll("tr[data-price-line]")];
  const line_prices = priceRows.map((tr) => ({
    line_id: tr.getAttribute("data-price-line"),
    price_to: tr.querySelector(".pr-buyer-price")?.value.trim() || "",
  }));
  if (decision === "approved" && priceRows.length && line_prices.some((item) => !item.price_to)) {
    return toast("Укажите цену для каждой позиции", "error");
  }
  // Скан ОМ: файл часто только выбран в input, но ещё не загружен на сервер.
  // Перед «Подтвердить скан» сами отправляем выбранные файлы.
  if (decision === "approved" && document.getElementById("approvalAttachFile")) {
    const pending = document.getElementById("approvalAttachFile")?.files?.length || 0;
    const hasServerAtt = !!document.querySelector(".approval-attach-item");
    if (pending) {
      const ok = await uploadApprovalAttachment(taskId, { silent: true });
      if (!ok) return;
    } else if (!hasServerAtt) {
      return toast("Сначала выберите скан подписей (PDF или фото)", "error");
    }
  }
  const remove_line_ids = [...document.querySelectorAll("tr[data-qty-line] .pr-remove-line:checked")]
    .map(cb => cb.closest("tr")?.getAttribute("data-qty-line"))
    .filter(Boolean);
  if (decision === "approved" && remove_line_ids.length) {
    const all = document.querySelectorAll("tr[data-qty-line]").length;
    if (remove_line_ids.length >= all) {
      return toast("Нельзя исключить все позиции — оставьте хотя бы одну", "error");
    }
    if (!(await confirmModal(`Исключить из PR ${remove_line_ids.length} поз.? Они будут удалены из документа.`))) return;
  }
  try {
    if (decision === "approved" && document.querySelector("tr[data-qty-line] .qty-input") && window._prQtyCtx?.prId) {
      const items = [...document.querySelectorAll("tr[data-qty-line]")].map(tr => ({
        line_id: tr.getAttribute("data-qty-line"),
        quantity: tr.querySelector(".qty-input")?.value.trim() || "",
      }));
      await api(`/api/pr/${window._prQtyCtx.prId}/quantities`, {
        method: "PATCH",
        body: JSON.stringify({ items }),
      });
    }
    await api(`/api/approvals/tasks/${taskId}/decide`, {
      method: "POST",
      body: JSON.stringify({
        decision,
        comment,
        next_assignee_id: next,
        urgency_days: urgency,
        line_prices: line_prices.length ? line_prices : null,
        remove_line_ids: remove_line_ids.length ? remove_line_ids : null,
      }),
    });
    const msg = decision === "approved"
      ? "Согласовано"
      : decision === "revision"
        ? "Отправлено инициатору на доработку"
        : "Отклонено";
    toast(msg, decision === "approved" ? "success" : "info");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

function openProcurementReview() {
  const ctx = window._prReviewCtx;
  if (!ctx) return toast("Нет данных PR для проверки", "error");
  const lines = ctx.lines || [];
  if (!lines.length) return toast("В PR нет позиций", "error");
  const rows = lines.map((l, i) => {
    const dec = l.review_decision || "";
    return `<tr data-review-line="${l.id}" data-decision="${esc(dec)}">
      <td>${i + 1}</td>
      <td><strong>${esc(l.item_name || "")}</strong>${l.specification ? `<div class="muted">${esc(l.specification)}</div>` : ""}</td>
      <td style="white-space:nowrap">${esc(l.quantity || "")} ${esc(l.unit || "")}</td>
      <td style="white-space:nowrap">
        <button type="button" class="btn btn-sm ${dec === "ok" ? "btn-primary" : "btn-secondary"}" data-rev="ok" onclick="setReviewDecision('${l.id}','ok')" title="В наличии">✓</button>
        <button type="button" class="btn btn-sm ${dec === "reject" ? "btn-danger" : "btn-secondary"}" data-rev="reject" onclick="setReviewDecision('${l.id}','reject')" title="Проблема / нет">✗</button>
      </td>
      <td><input class="input review-comment" value="${esc(l.review_comment || "")}" placeholder="Комментарий по позиции" maxlength="2000" /></td>
    </tr>`;
  }).join("");
  const body = `<p class="muted" style="margin-bottom:10px">Отметьте по каждой позиции наличие (✓/✗) и при необходимости оставьте комментарий инициатору.</p>
    <div class="toolbar" style="margin-bottom:8px">
      <button type="button" class="btn btn-secondary btn-sm" onclick="setAllReviewDecisions('ok')">Отметить все ✓</button>
    </div>
    <div class="table-wrap"><table class="table">
      <thead><tr><th style="width:36px">№</th><th>Позиция</th><th style="width:90px">Кол-во</th><th style="width:96px">Наличие</th><th>Комментарий</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  const foot = `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
    <button type="button" class="btn btn-danger" onclick="submitProcurementReview('revision')">Отправить на доработку</button>
    <button type="button" class="btn btn-primary" onclick="submitProcurementReview('approved')">Согласовать</button>`;
  openModal("Проверка позиций PR", body, foot);
  document.querySelector(".modal")?.classList.add("modal-wide");
}

function setReviewDecision(lineId, value) {
  const row = document.querySelector(`tr[data-review-line="${lineId}"]`);
  if (!row) return;
  const next = row.getAttribute("data-decision") === value ? "" : value;
  row.setAttribute("data-decision", next);
  row.querySelectorAll("button[data-rev]").forEach(btn => {
    const v = btn.getAttribute("data-rev");
    const active = v === next;
    btn.classList.toggle("btn-primary", v === "ok" && active);
    btn.classList.toggle("btn-danger", v === "reject" && active);
    btn.classList.toggle("btn-secondary", !active);
  });
}

function collectLineReviews() {
  return [...document.querySelectorAll("tr[data-review-line]")].map(row => ({
    line_id: row.getAttribute("data-review-line"),
    decision: row.getAttribute("data-decision") || null,
    comment: row.querySelector(".review-comment")?.value.trim() || "",
  }));
}

async function submitProcurementReview(decision) {
  const ctx = window._prReviewCtx;
  if (!ctx) return;
  const line_reviews = collectLineReviews();
  if (decision === "revision") {
    const hasFeedback = line_reviews.some(r => r.decision === "reject" || r.comment);
    if (!hasFeedback) {
      return toast("Отметьте проблемные позиции (✗) или добавьте комментарий перед отправкой на доработку", "error");
    }
  }
  try {
    await api(`/api/approvals/tasks/${ctx.taskId}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision, comment: "", line_reviews }),
    });
    closeModal();
    toast(decision === "approved" ? "Согласовано" : "Отправлено на доработку инициатору", decision === "approved" ? "success" : "info");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function assignApprovalTask(taskId) {
  const assigneeId = document.getElementById("approvalAssignUser")?.value;
  if (!assigneeId) return toast("Выберите сотрудника", "error");
  try {
    await api(`/api/approvals/tasks/${taskId}/assign`, {
      method: "POST",
      body: JSON.stringify({ assignee_id: assigneeId }),
    });
    toast("Исполнитель назначен", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function renderApprovalsInbox() {
  document.getElementById("pageTitle").textContent = "На согласовании";
  try {
    const rows = await api("/api/approvals/inbox");
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">На согласовании</h1>
          <p class="page-subtitle muted">Документы, где нужна ваша подпись или назначение исполнителя</p>
        </div>
      </div>
      ${rows.length ? `<div class="table-wrap card"><table class="table">
        <thead><tr><th>Документ</th><th>Шаг</th><th>Статус</th><th></th></tr></thead>
        <tbody>${rows.map(r => `
          <tr>
            <td><strong>${esc(r.document_number || r.document_type.toUpperCase())}</strong></td>
            <td>${esc(r.task.title)}</td>
            <td>${esc(approvalTaskStatusLabel(r.task.status))}</td>
            <td><button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#${r.document_type}/${r.document_id}')">Открыть</button></td>
          </tr>`).join("")}
        </tbody></table></div>`
        : `<div class="empty-state card"><p>Сейчас нет задач на согласование.</p></div>`}`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p></div>`;
    toast(e.message, "error");
  }
}

async function renderAdminApprovals() {
  if (!requireAdminClient()) return;
  document.getElementById("pageTitle").textContent = "Согласования";
  try {
    const [positions, users, route] = await Promise.all([
      api("/api/approvals/positions"),
      api("/api/users"),
      api("/api/approvals/routes/pr"),
    ]);
    state.users = users;
    window.__approvalRouteDraft = route.steps.map(s => ({ ...s }));
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head">
        <div>
          <h1 class="page-title">Маршруты согласования</h1>
          <p class="page-subtitle muted">Назначьте людей на должности. Новый маршрут PR: руководитель (опц.) → PM и доп. согласующие → техдир → закупщик заполняет цены → офис-менеджер загружает скан.</p>
        </div>
      </div>
      <div class="card-grid card-grid-2">
        <div class="card">
          <h3 class="card-title">Должности (держатели)</h3>
          <p class="muted" style="margin-bottom:12px">Имена в Excel подставятся из выбранных сотрудников. Меняете человека — меняется ФИО.</p>
          ${positions.map(p => `
            <div class="list-row approval-pos-row" data-pos="${p.id}">
              <span>
                <strong>${esc(p.title)}</strong><br>
                <span class="list-muted">${esc(p.code)}</span>
              </span>
              <select class="select" style="min-width:220px" onchange="saveApprovalPosition('${p.id}', this.value)">
                <option value="">— не назначен —</option>
                ${users.map(u => `<option value="${u.id}"${p.default_user_id === u.id ? " selected" : ""}>${esc(u.display_name)}${u.job_title ? ` · ${esc(u.job_title)}` : ""}</option>`).join("")}
              </select>
            </div>`).join("")}
        </div>
        <div class="card">
          <h3 class="card-title">Маршрут PR</h3>
          <p class="muted" style="margin-bottom:12px">Одинаковый parallel_group = параллельно (оба должны подписать). Ячейки Excel — куда писать ФИО/дату/APP.</p>
          <div id="approvalRouteSteps">${approvalRouteStepsEditorHtml(window.__approvalRouteDraft)}</div>
          <div class="toolbar" style="margin-top:12px">
            <button type="button" class="btn btn-primary" onclick="saveApprovalRoute('pr')">Сохранить маршрут</button>
          </div>
        </div>
      </div>`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p></div>`;
    toast(e.message, "error");
  }
}

function approvalRouteStepsEditorHtml(steps) {
  const sorted = [...steps].sort((a, b) => a.sort_order - b.sort_order || a.step_key.localeCompare(b.step_key));
  return `<div class="table-wrap"><table class="table">
    <thead><tr><th></th><th>Шаг</th><th>Порядок</th><th>Группа</th><th>Кто</th><th>Excel ФИО</th><th>Печать</th></tr></thead>
    <tbody>${sorted.map((s, idx) => `
      <tr data-step-id="${s.id}">
        <td>
          <button type="button" class="btn btn-link btn-sm" onclick="moveApprovalStep(${idx}, -1)" title="Выше">↑</button>
          <button type="button" class="btn btn-link btn-sm" onclick="moveApprovalStep(${idx}, 1)" title="Ниже">↓</button>
        </td>
        <td><strong>${esc(s.title)}</strong><br><span class="list-muted">${esc(s.step_key)}</span></td>
        <td><input class="input" style="width:70px" data-field="sort_order" value="${s.sort_order}" /></td>
        <td><input class="input" style="width:70px" data-field="parallel_group" value="${s.parallel_group}" /></td>
        <td>
          <select class="select" data-field="assignee_mode">
            ${[["creator","Исполнитель"],["direct_manager","Руководитель"],["position","Должность"],["manual","Назначить вручную"]].map(([v,l]) =>
              `<option value="${v}"${s.assignee_mode === v ? " selected" : ""}>${l}</option>`).join("")}
          </select>
        </td>
        <td><input class="input" style="width:70px" data-field="excel_name_cell" value="${esc(s.excel_name_cell || "")}" /></td>
        <td><input type="checkbox" data-field="requires_stamp"${s.requires_stamp ? " checked" : ""} /></td>
      </tr>`).join("")}
    </tbody></table></div>`;
}

function moveApprovalStep(index, delta) {
  const draft = window.__approvalRouteDraft || [];
  const sorted = [...draft].sort((a, b) => a.sort_order - b.sort_order || a.step_key.localeCompare(b.step_key));
  const j = index + delta;
  if (j < 0 || j >= sorted.length) return;
  const a = sorted[index];
  const b = sorted[j];
  const tmp = a.sort_order;
  a.sort_order = b.sort_order;
  b.sort_order = tmp;
  if (a.sort_order === b.sort_order) {
    a.sort_order = (index + 1) * 10;
    b.sort_order = (j + 1) * 10;
  }
  // re-number sequentially for clarity
  sorted.sort((x, y) => x.sort_order - y.sort_order || x.step_key.localeCompare(y.step_key));
  sorted.forEach((s, i) => { s.sort_order = (i + 1) * 10; });
  window.__approvalRouteDraft = sorted;
  const box = document.getElementById("approvalRouteSteps");
  if (box) box.innerHTML = approvalRouteStepsEditorHtml(sorted);
}

async function saveApprovalPosition(positionId, userId) {
  try {
    await api(`/api/approvals/positions/${positionId}`, {
      method: "PATCH",
      body: JSON.stringify({ default_user_id: userId || null }),
    });
    toast("Должность обновлена", "success");
  } catch (e) {
    toast(e.message, "error");
  }
}

async function saveApprovalRoute(documentType) {
  const draft = window.__approvalRouteDraft || [];
  const rows = [...document.querySelectorAll("#approvalRouteSteps tr[data-step-id]")];
  const steps = rows.map(tr => {
    const id = tr.dataset.stepId;
    const base = draft.find(s => s.id === id) || { id };
    const get = (field) => tr.querySelector(`[data-field="${field}"]`);
    return {
      id,
      title: base.title,
      step_key: base.step_key,
      position_id: base.position_id,
      sort_order: Number(get("sort_order")?.value || base.sort_order || 0),
      parallel_group: Number(get("parallel_group")?.value || base.parallel_group || 0),
      assignee_mode: get("assignee_mode")?.value || base.assignee_mode,
      excel_name_cell: get("excel_name_cell")?.value || null,
      excel_date_cell: base.excel_date_cell,
      excel_decision_cell: base.excel_decision_cell,
      requires_stamp: !!get("requires_stamp")?.checked,
      is_active: true,
    };
  });
  try {
    const saved = await api(`/api/approvals/routes/${documentType}/steps`, {
      method: "PUT",
      body: JSON.stringify({ steps }),
    });
    window.__approvalRouteDraft = saved.steps;
    toast("Маршрут сохранён", "success");
    const box = document.getElementById("approvalRouteSteps");
    if (box) box.innerHTML = approvalRouteStepsEditorHtml(saved.steps);
  } catch (e) {
    toast(e.message, "error");
  }
}

function formatShortName(lastName, firstName, displayName) {
  const last = (lastName || "").trim();
  const first = (firstName || "").trim();
  if (last && first) return `${last} ${first[0]}.`;
  if (last) return last;
  const parts = (displayName || "").trim().split(/\s+/);
  if (parts.length >= 2) return `${parts[0]} ${parts[1][0]}.`;
  if (parts.length) return parts[0];
  return "";
}


function parseTechProjectSelection(fullName, projects) {
  let rest = String(fullName || "").trim();
  const selected = [];
  const names = (projects || []).map((p) => p.name).filter(Boolean)
    .sort((a, b) => b.length - a.length);
  for (const n of names) {
    const idx = rest.toLowerCase().indexOf(n.toLowerCase());
    if (idx < 0) continue;
    selected.push(n);
    rest = (rest.slice(0, idx) + rest.slice(idx + n.length)).trim();
  }
  rest = rest.replace(/^[\s,;]+|[\s,;]+$/g, "").replace(/\s*,\s*/g, " ").replace(/\s+/g, " ").trim();
  return { selected, extra: rest };
}

function composeTechProjectLabel(names, extra) {
  const clean = (names || []).map((n) => String(n || "").trim()).filter(Boolean);
  const ex = String(extra || "").trim().replace(/\s+/g, " ");
  if (clean.length && ex) {
    if (/^(и|and|с|со)\s/i.test(ex)) return `${clean.join(", ")} ${ex}`;
    return `${clean.join(", ")}, ${ex}`;
  }
  if (clean.length) return clean.join(", ");
  return ex;
}

function techProjectsMultiHtml(projects, selectedFullName, fieldId, disabled) {
  const full = String(selectedFullName || "").trim();
  if (disabled) {
    return `<div class="field"><span>Наименование проекта</span>
      <div class="input" style="background:var(--surface-muted,#f6f7f9)" disabled>${esc(full || "—")}</div></div>`;
  }
  const parsed = parseTechProjectSelection(full, projects);
  const hasCatalog = parsed.selected.length > 0;
  const mode = hasCatalog || !full ? "list" : "custom";
  const checks = (projects || []).map((p) => {
    const on = parsed.selected.some((n) => n.toLowerCase() === String(p.name || "").toLowerCase());
    return `<label class="bom-dept-check" style="display:block;margin:4px 0">
      <input type="checkbox" class="tech-proj-check" data-field="${esc(fieldId)}" value="${esc(p.name)}"
        ${on ? "checked" : ""} /> ${esc(p.name)}
    </label>`;
  }).join("") || `<span class="muted">Список пуст — переключитесь на «Свой вариант» или добавьте проекты в «Регистры → Проекты»</span>`;
  return `
    <div class="field tech-project-either" data-field="${esc(fieldId)}">
      <span>Наименование проекта *</span>
      <div class="toolbar" style="gap:14px;margin:6px 0 10px;flex-wrap:wrap">
        <label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer">
          <input type="radio" name="${esc(fieldId)}Mode" value="list" ${mode === "list" ? "checked" : ""}
            onchange="toggleTechProjectMode('${esc(fieldId)}')" /> Из списка
        </label>
        <label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer">
          <input type="radio" name="${esc(fieldId)}Mode" value="custom" ${mode === "custom" ? "checked" : ""}
            onchange="toggleTechProjectMode('${esc(fieldId)}')" /> Свой вариант
        </label>
      </div>
      <div id="${esc(fieldId)}ListBlock" style="display:${mode === "list" ? "block" : "none"}">
        <div id="${esc(fieldId)}Box" class="tech-projects-multi" style="border:1px solid var(--border,#ddd);border-radius:8px;padding:10px;max-height:180px;overflow:auto;background:var(--surface,#fff)">
          ${checks}
        </div>
      </div>
      <div id="${esc(fieldId)}CustomBlock" style="display:${mode === "custom" ? "block" : "none"}">
        <input id="${esc(fieldId)}Custom" class="input" maxlength="512"
          placeholder="Введите наименование проекта"
          value="${esc(mode === "custom" ? full : "")}" />
      </div>
    </div>`;
}

function toggleTechProjectMode(fieldId) {
  const mode = document.querySelector(`input[name="${fieldId}Mode"]:checked`)?.value || "list";
  const listBlock = document.getElementById(`${fieldId}ListBlock`);
  const customBlock = document.getElementById(`${fieldId}CustomBlock`);
  if (listBlock) listBlock.style.display = mode === "list" ? "block" : "none";
  if (customBlock) customBlock.style.display = mode === "custom" ? "block" : "none";
}

function collectTechProjectFields(fieldId) {
  const mode = document.querySelector(`input[name="${fieldId}Mode"]:checked`)?.value || "list";
  if (mode === "custom") {
    const custom = document.getElementById(`${fieldId}Custom`)?.value.trim() || "";
    return {
      project_names: [],
      project_name_extra: custom,
      project_name: custom,
    };
  }
  const names = [...document.querySelectorAll(`.tech-proj-check[data-field="${fieldId}"]:checked`)]
    .map((el) => el.value)
    .filter(Boolean);
  const label = names.join(", ");
  return {
    project_names: names,
    project_name_extra: "",
    project_name: label,
  };
}

function validateTechProjectFields(proj) {
  const name = ((proj?.project_name || proj?.project_name_extra || "") + "").trim();
  if (name) return null;
  return "Выберите проект из списка или введите свой вариант";
}

function techProjectOptionsHtml(projects, selectedName) {
  const opts = [`<option value="">— выберите проект —</option>`];
  let found = false;
  for (const p of projects || []) {
    const sel = selectedName && selectedName === p.name ? " selected" : "";
    if (sel) found = true;
    opts.push(`<option value="${esc(p.name)}"${sel}>${esc(p.name)}</option>`);
  }
  if (selectedName && !found) {
    opts.push(`<option value="${esc(selectedName)}" selected>${esc(selectedName)}</option>`);
  }
  return opts.join("");
}

function prCostCodeOptionsHtml(codes, selected) {
  const opts = [`<option value="">— выберите Cost Code —</option>`];
  for (const c of codes || []) {
    const sel = selected && selected === c.code ? " selected" : "";
    opts.push(`<option value="${esc(c.code)}" data-desc="${esc(c.description || "")}"${sel}>${esc(c.label || (c.code + (c.title ? " — " + c.title : "")))}</option>`);
  }
  return opts.join("");
}

function updatePrCostCodeHint() {
  const sel = document.getElementById("prCostCode");
  const hint = document.getElementById("prCostCodeHint");
  if (!sel || !hint) return;
  const opt = sel.selectedOptions?.[0];
  hint.textContent = opt?.dataset?.desc || "";
}

async function loadPrCostCodes(selected) {
  const codes = await api("/api/pr/cost-codes");
  window._prCostCodes = codes;
  const sel = document.getElementById("prCostCode");
  if (sel) {
    sel.innerHTML = prCostCodeOptionsHtml(codes, selected || "");
    updatePrCostCodeHint();
  }
  return codes;
}

function updatePrManagerPreview() {
  const sel = document.getElementById("prManager");
  const preview = document.getElementById("prManagerPreview");
  if (!sel || !preview) return;
  const opt = sel.selectedOptions[0];
  if (!opt?.value) {
    preview.textContent = "Должность и ФИО подставятся в Excel после выбора";
    return;
  }
  preview.textContent = `${opt.dataset.title || "—"} · ${opt.dataset.short || opt.textContent}`;
}

async function savePrDocument(prId) {
  const managerId = document.getElementById("prManager")?.value || null;
  const lines = collectPrLinesFromDom();
  if (!lines.length) return toast("Добавьте хотя бы одну позицию", "error");
  if (!lines.every(l => l.item_name)) return toast("У каждой строки должно быть наименование", "error");
  if (!window._prEditBuyerSetsPrices && !lines.every(l => l.price_to)) {
    return toast("У каждой строки должна быть указана цена до", "error");
  }
  const costCode = document.getElementById("prCostCode")?.value || "";
  if (!costCode) return toast("Выберите Cost Code", "error");
  const priority = Number(document.getElementById("prPriority")?.value || 0);
  if (![1, 2, 3].includes(priority)) return toast("Выберите приоритет 1, 2 или 3", "error");
  const body = {
    direct_manager_id: managerId,
    request_reason: document.getElementById("prReason")?.value.trim() || "",
    priority,
    cost_code: costCode,
    lines,
    approval_customization: prApprovalCustomizationPayload(),
  };
  try {
    const saved = prId
      ? await api(`/api/pr/${prId}`, { method: "PATCH", body: JSON.stringify(body) })
      : await api("/api/pr", { method: "POST", body: JSON.stringify(body) });
    toast("PR сохранён", "success");
    navigate(`#pr/${saved.id}`);
  } catch (e) {
    toast(e.message, "error");
  }
}

async function downloadPrDocx(prId) {
  try {
    const res = await fetch(`/api/pr/${prId}/export.docx`, { credentials: "same-origin", headers: authHeaders() });
    if (!res.ok) {
      const text = await res.text();
      let msg = text;
      try { msg = JSON.parse(text).detail || text; } catch { /* ignore */ }
      throw new Error(typeof msg === "string" ? msg : "Не удалось скачать Word");
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `PR-${prId}.docx`;
    const cd = res.headers.get("Content-Disposition") || "";
    const match = cd.match(/filename="([^"]+)"/);
    if (match) a.download = match[1];
    a.click();
    URL.revokeObjectURL(url);
    toast("Word сформирован", "success");
  } catch (e) {
    toast(e.message, "error");
  }
}

async function mountDeletionRequestControls(entityType, entityId, label, targetId = null) {
  if (currentUser?.role === "admin") return;
  const boxId = targetId || `deletionReqBox-${entityType}-${entityId}`;
  let box = document.getElementById(boxId);
  if (!box) {
    const actions = document.getElementById("headerActions");
    if (!actions) return;
    box = document.createElement("span");
    box.id = boxId;
    box.style.display = "inline-flex";
    box.style.marginLeft = "8px";
    actions.appendChild(box);
  }
  try {
    const flags = await api(`/api/deletion-requests/flags/${encodeURIComponent(entityType)}/${encodeURIComponent(entityId)}`);
    if (flags.pending_deletion_request) {
      box.innerHTML = `<span class="muted" style="font-size:13px">Запрос на удаление на рассмотрении</span>`;
      return;
    }
    if (flags.can_request_deletion) {
      box.innerHTML = `<button type="button" class="btn btn-danger btn-sm" onclick="openDeletionRequestModal('${entityType}','${esc(entityId)}','${esc(label || entityId)}')">Запросить удаление</button>`;
    } else {
      box.innerHTML = "";
    }
  } catch {
    box.innerHTML = "";
  }
}

function deletionRequestStatusBadge(status) {
  const map = {
    pending: ["На рассмотрении", "warning"],
    approved: ["Одобрено", "success"],
    rejected: ["Отклонено", "danger"],
  };
  const [text, tone] = map[status] || [status, "muted"];
  return `<span class="badge badge-${tone}">${esc(text)}</span>`;
}

function deletionRequestRowHtml(r, { admin } = {}) {
  const who = r.requester?.short_name || r.requester?.display_name || "";
  const actions = admin && r.status === "pending"
    ? `<div class="row-actions" style="margin-top:8px">
        <button type="button" class="btn btn-primary btn-sm" onclick="decideDeletionRequest('${r.id}','approved')">Удалить</button>
        <button type="button" class="btn btn-danger btn-sm" onclick="decideDeletionRequest('${r.id}','rejected')">Отклонить</button>
      </div>`
    : "";
  const docLink = r.entity_link
    ? `<a href="${esc(r.entity_link)}" onclick="event.preventDefault();navigate('${esc(r.entity_link)}')">${esc(r.entity_label)}</a>`
    : esc(r.entity_label);
  return `<div class="list-row" style="align-items:flex-start;flex-direction:column;gap:4px">
    <div><strong>${esc(r.entity_type_label)}</strong> ${docLink} ${deletionRequestStatusBadge(r.status)}</div>
    <div class="muted">${esc(who)} · ${esc(formatDocDate(r.created_at) || "")}</div>
    ${r.comment ? `<div><span class="muted">Причина:</span> ${esc(r.comment)}</div>` : ""}
    ${r.decision_comment ? `<div><span class="muted">Ответ админа:</span> ${esc(r.decision_comment)}</div>` : ""}
    ${actions}
  </div>`;
}

function openDeletionRequestModal(entityType, entityId, label) {
  window._deletionReqEntityType = entityType;
  window._deletionReqEntityId = entityId;
  openModal(
    "Запросить удаление",
    `<p class="muted" style="margin-top:0">Запрос на удаление <strong>${esc(label || entityId)}</strong> будет отправлен администратору. Документ удалится только после одобрения.</p>
     <label class="field"><span>Причина <span class="muted">(желательно)</span></span>
       <textarea id="deletionReqComment" class="textarea" rows="4" maxlength="4000" placeholder="Почему нужно удалить документ"></textarea>
     </label>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-danger" onclick="submitDeletionRequest()">Отправить запрос</button>`
  );
}

async function submitDeletionRequest() {
  const entityType = window._deletionReqEntityType;
  const entityId = window._deletionReqEntityId;
  if (!entityType || !entityId) return;
  const comment = document.getElementById("deletionReqComment")?.value?.trim() || "";
  try {
    await api("/api/deletion-requests", {
      method: "POST",
      body: JSON.stringify({ entity_type: entityType, entity_id: entityId, comment }),
    });
    closeModal();
    toast("Запрос на удаление отправлен администратору", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function renderAdminDeletions() {
  if (!requireAdminClient()) return;
  document.getElementById("pageTitle").textContent = "Удаления";
  const status = window._deletionAdminStatus || "pending";
  document.getElementById("pageContent").innerHTML = `
    <div class="page-head">
      <div>
        <h1 class="page-title">Запросы на удаление</h1>
        <p class="page-subtitle muted">Одобрение безвозвратно удаляет документ и все связанные данные.</p>
      </div>
    </div>
    <div class="toolbar" style="margin-bottom:12px">
      <select id="deletionAdminStatus" class="select" onchange="window._deletionAdminStatus=this.value;renderAdminDeletions()">
        <option value="pending"${status === "pending" ? " selected" : ""}>На рассмотрении</option>
        <option value="approved"${status === "approved" ? " selected" : ""}>Одобренные</option>
        <option value="rejected"${status === "rejected" ? " selected" : ""}>Отклонённые</option>
        <option value="all"${status === "all" ? " selected" : ""}>Все</option>
      </select>
    </div>
    <div id="deletionAdminList" class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const rows = await api(`/api/admin/deletion-requests?status=${encodeURIComponent(status)}`);
    const box = document.getElementById("deletionAdminList");
    if (!box) return;
    if (!rows.length) {
      box.innerHTML = `<p class="muted" style="padding:12px">Нет запросов</p>`;
      return;
    }
    box.innerHTML = rows.map((r) => deletionRequestRowHtml(r, { admin: true })).join("");
  } catch (e) {
    const box = document.getElementById("deletionAdminList");
    if (box) box.innerHTML = `<p class="muted" style="padding:12px">${esc(e.message)}</p>`;
    toast(e.message, "error");
  }
}

async function decideDeletionRequest(id, decision) {
  const label = decision === "approved" ? "удалить документ безвозвратно" : "отклонить запрос";
  const comment = window.prompt(`Комментарий (необязательно), затем ${label}:`, "") ?? null;
  if (comment === null) return;
  try {
    await api(`/api/admin/deletion-requests/${id}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision, comment }),
    });
    toast(decision === "approved" ? "Документ удалён" : "Запрос отклонён", "success");
    if (location.hash === "#admin-deletions") renderAdminDeletions();
    else renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

const EDIT_REQUEST_ENTITY_TYPES = new Set(["ncr", "dr", "mr", "dwg", "rw"]);

function editRequestHeaderBtn(doc, entityType, label) {
  if (!EDIT_REQUEST_ENTITY_TYPES.has(entityType) || currentUser?.role === "admin") return "";
  const flags = doc.edit_request || {};
  const docLabel = label || doc.number || doc.display_number || doc.id;
  if (flags.pending_edit_request) {
    return `<span class="muted" style="font-size:13px;white-space:nowrap">Запрос на редактирование…</span>`;
  }
  if (flags.can_request_edit) {
    const routes = flags.routes_to_approver ? "true" : "false";
    return `<button type="button" class="btn btn-secondary btn-sm" onclick="openEditRequestModal('${entityType}','${esc(doc.id)}','${esc(docLabel)}', ${routes})">Запросить редактирование</button>`;
  }
  return "";
}

async function mountEditRequestControls(entityType, entityId, label, targetId = null) {
  if (currentUser?.role === "admin" || !EDIT_REQUEST_ENTITY_TYPES.has(entityType)) return;
  const boxId = targetId || `editReqBox-${entityType}-${entityId}`;
  let box = document.getElementById(boxId);
  if (!box) {
    const actions = document.getElementById("headerActions");
    if (!actions) return;
    box = document.createElement("span");
    box.id = boxId;
    box.style.display = "inline-flex";
    box.style.marginLeft = "8px";
    actions.appendChild(box);
  }
  try {
    const flags = await api(`/api/edit-requests/flags/${encodeURIComponent(entityType)}/${encodeURIComponent(entityId)}`);
    if (flags.pending_edit_request) {
      box.innerHTML = `<span class="muted" style="font-size:13px">Запрос на редактирование на рассмотрении</span>`;
      return;
    }
    if (flags.can_request_edit) {
      const routes = flags.routes_to_approver ? "true" : "false";
      box.innerHTML = `<button type="button" class="btn btn-secondary btn-sm" onclick="openEditRequestModal('${entityType}','${esc(entityId)}','${esc(label || entityId)}', ${routes})">Запросить редактирование</button>`;
    } else {
      box.innerHTML = "";
    }
  } catch {
    box.innerHTML = "";
  }
}

function editRequestStatusBadge(status) {
  const map = {
    pending: ["На рассмотрении", "warning"],
    approved: ["Одобрено", "success"],
    rejected: ["Отклонено", "danger"],
  };
  const [text, tone] = map[status] || [status, "muted"];
  return `<span class="badge badge-${tone}">${esc(text)}</span>`;
}

function editRequestRowHtml(r, { admin } = {}) {
  const who = r.requester?.short_name || r.requester?.display_name || "";
  const actions = admin && r.status === "pending"
    ? `<div class="row-actions" style="margin-top:8px">
        <button type="button" class="btn btn-primary btn-sm" onclick="decideEditRequest('${r.id}','approved')">Разрешить редактирование</button>
        <button type="button" class="btn btn-danger btn-sm" onclick="decideEditRequest('${r.id}','rejected')">Отклонить</button>
      </div>`
    : "";
  const docLink = r.entity_link
    ? `<a href="${esc(r.entity_link)}" onclick="event.preventDefault();navigate('${esc(r.entity_link)}')">${esc(r.entity_label)}</a>`
    : esc(r.entity_label);
  return `<div class="list-row" style="align-items:flex-start;flex-direction:column;gap:4px">
    <div><strong>${esc(r.entity_type_label)}</strong> ${docLink} ${editRequestStatusBadge(r.status)}</div>
    <div class="muted">${esc(who)} · ${esc(formatDocDate(r.created_at) || "")}</div>
    ${r.comment ? `<div><span class="muted">Причина:</span> ${esc(r.comment)}</div>` : ""}
    ${r.decision_comment ? `<div><span class="muted">Ответ админа:</span> ${esc(r.decision_comment)}</div>` : ""}
    ${actions}
  </div>`;
}

function openEditRequestModal(entityType, entityId, label, routesToApprover = false) {
  window._editReqEntityType = entityType;
  window._editReqEntityId = entityId;
  window._editReqRoutesToApprover = !!routesToApprover;
  const recipient = routesToApprover ? "ведущему конструктору" : "администратору";
  const hint = routesToApprover
    ? "После одобрения вы сможете дополнить PDF и приложение B без перезапуска всей цепочки."
    : "";
  openModal(
    "Запросить редактирование",
    `<p class="muted" style="margin-top:0">Запрос по <strong>${esc(label || entityId)}</strong> будет отправлен ${recipient}.</p>
     ${hint ? `<p class="muted">${esc(hint)}</p>` : ""}
     <label class="field"><span>Причина <span class="muted">(желательно)</span></span>
       <textarea id="editReqComment" class="textarea" rows="4" maxlength="4000" placeholder="Что нужно исправить"></textarea>
     </label>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="submitEditRequest()">Отправить запрос</button>`
  );
}

async function submitEditRequest() {
  const entityType = window._editReqEntityType;
  const entityId = window._editReqEntityId;
  if (!entityType || !entityId) return;
  const comment = document.getElementById("editReqComment")?.value?.trim() || "";
  try {
    await api("/api/edit-requests", {
      method: "POST",
      body: JSON.stringify({ entity_type: entityType, entity_id: entityId, comment }),
    });
    closeModal();
    toast(
      window._editReqRoutesToApprover
        ? "Запрос на редактирование отправлен ведущему конструктору"
        : "Запрос на редактирование отправлен администратору",
      "success"
    );
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function renderAdminEdits() {
  if (!requireAdminClient()) return;
  document.getElementById("pageTitle").textContent = "Редактирование";
  const status = window._editAdminStatus || "pending";
  document.getElementById("pageContent").innerHTML = `
    <div class="page-head">
      <div>
        <h1 class="page-title">Запросы на редактирование</h1>
        <p class="page-subtitle muted">После одобрения инициатор сможет изменить документ и отправить его на согласование заново.</p>
      </div>
    </div>
    <div class="toolbar" style="margin-bottom:12px">
      <select id="editAdminStatus" class="select" onchange="window._editAdminStatus=this.value;renderAdminEdits()">
        <option value="pending"${status === "pending" ? " selected" : ""}>На рассмотрении</option>
        <option value="approved"${status === "approved" ? " selected" : ""}>Одобренные</option>
        <option value="rejected"${status === "rejected" ? " selected" : ""}>Отклонённые</option>
        <option value="all"${status === "all" ? " selected" : ""}>Все</option>
      </select>
    </div>
    <div id="editAdminList" class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const rows = await api(`/api/admin/edit-requests?status=${encodeURIComponent(status)}`);
    const box = document.getElementById("editAdminList");
    if (!box) return;
    if (!rows.length) {
      box.innerHTML = `<p class="muted" style="padding:12px">Нет запросов</p>`;
      return;
    }
    box.innerHTML = rows.map((r) => editRequestRowHtml(r, { admin: true })).join("");
  } catch (e) {
    const box = document.getElementById("editAdminList");
    if (box) box.innerHTML = `<p class="muted" style="padding:12px">${esc(e.message)}</p>`;
    toast(e.message, "error");
  }
}

async function decideEditRequest(id, decision) {
  const label = decision === "approved" ? "разрешить редактирование" : "отклонить запрос";
  const comment = window.prompt(`Комментарий (необязательно), затем ${label}:`, "") ?? null;
  if (comment === null) return;
  try {
    await api(`/api/edit-requests/${id}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision, comment }),
    });
    toast(decision === "approved" ? "Редактирование разрешено" : "Запрос отклонён", "success");
    if (location.hash === "#admin-edits") renderAdminEdits();
    else renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

function prChangeStatusBadge(status) {
  const map = { pending: ["На рассмотрении", "warn"], approved: ["Одобрено", "ok"], rejected: ["Отклонено", "danger"] };
  const [label, tone] = map[status] || [status, "muted"];
  return `<span class="pill pill-${tone}">${esc(label)}</span>`;
}

function prChangeRequestRowHtml(r, { admin } = {}) {
  const who = r.requester?.short_name || r.requester?.display_name || "";
  const file = r.has_file
    ? `<a href="${esc(r.file_url)}" target="_blank" rel="noopener">Новый файл: ${esc(r.new_file_name || "скачать")}</a>`
    : "";
  const actions = admin && r.status === "pending"
    ? `<div class="row-actions" style="margin-top:8px">
        <button type="button" class="btn btn-primary btn-sm" onclick="decidePrChangeRequest('${r.id}','approved')">Одобрить</button>
        <button type="button" class="btn btn-danger btn-sm" onclick="decidePrChangeRequest('${r.id}','rejected')">Отклонить</button>
      </div>`
    : "";
  return `<div class="list-row" style="align-items:flex-start;flex-direction:column;gap:4px">
    <div><strong>${esc(r.change_type_label)}</strong> ${prChangeStatusBadge(r.status)}
      ${admin && r.pr_number ? ` · <a href="#pr/${r.requisition_id}" onclick="event.preventDefault();navigate('#pr/${r.requisition_id}')">${esc(r.pr_number)}</a>` : ""}
    </div>
    <div class="muted">${esc(who)} · ${esc(formatDocDate(r.created_at) || "")}</div>
    ${r.from_value ? `<div><span class="muted">Было:</span> ${esc(r.from_value)}</div>` : ""}
    ${r.to_value && !r.has_file ? `<div><span class="muted">Станет:</span> ${esc(r.to_value)}</div>` : ""}
    ${file ? `<div>${file}</div>` : ""}
    ${r.comment ? `<div><span class="muted">Комментарий:</span> ${esc(r.comment)}</div>` : ""}
    ${r.decision_comment ? `<div><span class="muted">Ответ админа:</span> ${esc(r.decision_comment)}</div>` : ""}
    ${actions}
  </div>`;
}

async function loadPrChangeRequests(prId) {
  const box = document.getElementById("prChangeRequestsBox");
  if (!box) return;
  try {
    const rows = await api(`/api/pr/${prId}/change-requests`);
    if (!rows?.length) {
      box.innerHTML = "";
      return;
    }
    box.innerHTML = `<div class="card" style="padding:12px"><h3 class="card-title" style="margin:0 0 8px">Запросы на изменение</h3>${rows.map((r) => prChangeRequestRowHtml(r, { admin: currentUser?.role === "admin" })).join("")}</div>`;
  } catch {
    box.innerHTML = "";
  }
}

function prChangeOptionGroupsHtml(groups) {
  return (groups || []).map((g) => {
    if (!g.items?.length) return "";
    return `<optgroup label="${esc(g.label)}">${g.items.map((it) =>
      `<option value="${esc(it.id)}" data-type="${esc(it.change_type)}" data-target="${esc(it.target_id || "")}" data-input="${esc(it.input || "text")}" data-from="${esc(it.from_value || "")}">${esc(it.label)}</option>`
    ).join("")}</optgroup>`;
  }).join("");
}

async function openPrChangeRequestModal(prId) {
  try {
    const data = await api(`/api/pr/${prId}/change-request-options`);
    window._prChangePrId = prId;
    window._prChangeOptions = data.groups || [];
    openModal(
      "Запросить изменение",
      `<p class="muted" style="margin-top:0">Выберите, что заменить, укажите новое значение и при необходимости комментарий. Запрос уйдёт администратору.</p>
       <label class="field"><span>Что изменить</span>
         <select id="prChangeWhat" class="select" onchange="syncPrChangeRequestFields()">
           <option value="">— выберите —</option>
           ${prChangeOptionGroupsHtml(data.groups)}
         </select>
       </label>
       <div id="prChangeFrom" class="muted" style="margin:8px 0"></div>
       <div id="prChangeValueWrap"></div>
       <label class="field" style="margin-top:10px"><span>Комментарий <span class="muted">(необязательно)</span></span>
         <textarea id="prChangeComment" class="textarea" rows="3" maxlength="4000" placeholder="Почему нужно поменять"></textarea>
       </label>`,
      `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
       <button type="button" class="btn btn-primary" onclick="submitPrChangeRequest()">Отправить админу</button>`
    );
    syncPrChangeRequestFields();
  } catch (e) {
    toast(e.message, "error");
  }
}

function selectedPrChangeOption() {
  const sel = document.getElementById("prChangeWhat");
  const opt = sel?.selectedOptions?.[0];
  if (!opt?.value) return null;
  return {
    id: opt.value,
    change_type: opt.dataset.type,
    target_id: opt.dataset.target || "",
    input: opt.dataset.input || "text",
    from_value: opt.dataset.from || "",
  };
}

async function syncPrChangeRequestFields() {
  const chosen = selectedPrChangeOption();
  const fromEl = document.getElementById("prChangeFrom");
  const wrap = document.getElementById("prChangeValueWrap");
  if (!fromEl || !wrap) return;
  if (!chosen) {
    fromEl.textContent = "";
    wrap.innerHTML = "";
    return;
  }
  fromEl.textContent = chosen.from_value ? `Сейчас: ${chosen.from_value}` : "";
  if (chosen.input === "file") {
    wrap.innerHTML = `<label class="field"><span>Новый файл</span><input id="prChangeFile" class="input" type="file" /></label>`;
    return;
  }
  if (chosen.input === "cost_code") {
    let codes = window._prCostCodes;
    if (!codes) {
      try { codes = await api("/api/pr/cost-codes"); window._prCostCodes = codes; } catch { codes = []; }
    }
    wrap.innerHTML = `<label class="field"><span>Новый Cost Code</span>
      <select id="prChangeTo" class="select">${prCostCodeOptionsHtml(codes || [], chosen.from_value)}</select></label>`;
    return;
  }
  if (chosen.input === "textarea") {
    wrap.innerHTML = `<label class="field"><span>На что заменить</span><textarea id="prChangeTo" class="textarea" rows="4" maxlength="4000">${esc(chosen.from_value)}</textarea></label>`;
    return;
  }
  if (chosen.input === "price" || chosen.change_type === "line_price") {
    wrap.innerHTML = `<label class="field"><span>Новая цена до, ₸</span><input id="prChangeTo" class="input" maxlength="64" placeholder="до, ₸" value="" /></label>`;
    return;
  }
  wrap.innerHTML = `<label class="field"><span>На что заменить</span><input id="prChangeTo" class="input" maxlength="512" value="${esc(chosen.from_value)}" /></label>`;
}

async function submitPrChangeRequest() {
  const prId = window._prChangePrId;
  const chosen = selectedPrChangeOption();
  if (!prId || !chosen) return toast("Выберите, что изменить", "error");
  const fd = new FormData();
  fd.append("change_type", chosen.change_type);
  fd.append("target_id", chosen.target_id);
  fd.append("comment", document.getElementById("prChangeComment")?.value || "");
  if (chosen.input === "file") {
    const file = document.getElementById("prChangeFile")?.files?.[0];
    if (!file) return toast("Прикрепите новый файл", "error");
    fd.append("file", file);
  } else {
    const toValue = document.getElementById("prChangeTo")?.value || "";
    if (chosen.change_type === "line_price") {
      if (!toValue.trim()) return toast("Укажите новую цену до", "error");
      if (prParseMoney(toValue) == null) return toast("Некорректная цена до", "error");
    }
    fd.append("to_value", toValue);
  }
  try {
    await api(`/api/pr/${prId}/change-requests`, { method: "POST", body: fd, timeout: 60000 });
    closeModal();
    toast("Запрос отправлен администратору", "success");
    loadPrChangeRequests(prId);
  } catch (e) {
    toast(e.message, "error");
  }
}

async function renderAdminPrChanges() {
  if (!requireAdminClient()) return;
  document.getElementById("pageTitle").textContent = "Правки PR";
  const status = window._prChangeAdminStatus || "pending";
  document.getElementById("pageContent").innerHTML = `
    <div class="page-head">
      <div>
        <h1 class="page-title">Запросы на изменение PR</h1>
        <p class="page-subtitle muted">Одобрение сразу применяет замену (текст или файл).</p>
      </div>
    </div>
    <div class="toolbar" style="margin-bottom:12px">
      <select id="prChangeAdminStatus" class="select" onchange="window._prChangeAdminStatus=this.value;renderAdminPrChanges()">
        <option value="pending"${status === "pending" ? " selected" : ""}>На рассмотрении</option>
        <option value="approved"${status === "approved" ? " selected" : ""}>Одобренные</option>
        <option value="rejected"${status === "rejected" ? " selected" : ""}>Отклонённые</option>
        <option value="all"${status === "all" ? " selected" : ""}>Все</option>
      </select>
    </div>
    <div id="prChangeAdminList" class="card"><p class="muted">Загрузка…</p></div>`;
  try {
    const rows = await api(`/api/admin/pr-change-requests?status=${encodeURIComponent(status)}`);
    const box = document.getElementById("prChangeAdminList");
    if (!box) return;
    if (!rows.length) {
      box.innerHTML = `<p class="muted" style="padding:12px">Нет запросов</p>`;
      return;
    }
    box.innerHTML = rows.map((r) => prChangeRequestRowHtml(r, { admin: true })).join("");
  } catch (e) {
    const box = document.getElementById("prChangeAdminList");
    if (box) box.innerHTML = `<p class="muted" style="padding:12px">${esc(e.message)}</p>`;
    toast(e.message, "error");
  }
}

async function decidePrChangeRequest(id, decision) {
  const label = decision === "approved" ? "одобрить и применить" : "отклонить";
  const comment = window.prompt(`Комментарий (необязательно), затем ${label}:`, "") ?? null;
  if (comment === null) return;
  try {
    await api(`/api/admin/pr-change-requests/${id}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision, comment }),
    });
    toast(decision === "approved" ? "Изменение применено" : "Запрос отклонён", "success");
    if (location.hash === "#admin-pr-changes") renderAdminPrChanges();
    else if (window._prViewDoc?.id) {
      const prId = window._prViewDoc.id;
      window._prViewDoc = await api(`/api/pr/${prId}`);
      renderRoute();
    }
  } catch (e) {
    toast(e.message, "error");
  }
}

function prPreviewEscape(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function buildPrPreviewHtml(doc) {
  const lines = doc.lines || [];
  const tasks = doc.approval?.tasks || [];
  const rows = lines.map((l, i) => `
    <tr>
      <td>${i + 1}</td>
      <td>${prPreviewEscape(l.item_name || "")}</td>
      <td>${prPreviewEscape(l.specification || "")}</td>
      <td>${prPreviewEscape(l.unit || "")}</td>
      <td>${prPreviewEscape(l.quantity || "")}</td>
      <td>${prPreviewEscape(l.price_to || l.price_from || "—")}</td>
      <td>${prPreviewEscape(l.line_amount || prFmtMoney(prLineAmount(l)))}</td>
      <td>${l.product_url ? `<a href="${prPreviewEscape(l.product_url)}" target="_blank" rel="noopener">Ссылка</a>` : "—"}</td>
    </tr>`).join("");
  const totalRow = prLinesTotalAmount(lines) != null
    ? `<tr><td colspan="6" style="text-align:right;font-weight:600">Итого, ₸</td><td style="font-weight:600">${prPreviewEscape(prFmtMoney(prLinesTotalAmount(lines)))}</td><td></td></tr>`
    : "";
  const approvalRows = tasks.map((t) => `
    <tr>
      <td>${prPreviewEscape(t.title || "")}</td>
      <td>${prPreviewEscape(t.assignee?.short_name || t.assignee?.display_name || "—")}</td>
      <td>${prPreviewEscape(approvalTaskStatusLabel(t.status))}</td>
      <td>${prPreviewEscape(t.decision === "approved" ? "APP" : t.decision === "rejected" ? "REJ" : (t.decision || "—"))}</td>
      <td>${t.decided_at ? prPreviewEscape(formatNotifDate(t.decided_at)) : "—"}</td>
    </tr>`).join("");
  return `<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8" />
<title>${prPreviewEscape(doc.display_number || "PR")} — превью</title>
<style>
  body{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#111;background:#f7f7f7}
  .sheet{max-width:1100px;margin:0 auto;background:#fff;padding:28px 32px;box-shadow:0 2px 16px rgba(0,0,0,.08)}
  h1{margin:0 0 6px;font-size:22px}
  .meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px 20px;margin:18px 0 22px}
  .meta div span{display:block;font-size:12px;color:#666;margin-bottom:2px}
  .meta strong{font-size:14px}
  table{width:100%;border-collapse:collapse;font-size:13px}
  th,td{border:1px solid #ccc;padding:6px 8px;vertical-align:top;text-align:left}
  th{background:#f0f0f0}
  h2{font-size:16px;margin:28px 0 10px}
  .hint{color:#666;font-size:12px;margin-top:20px}
  @media print{body{background:#fff;margin:0}.sheet{box-shadow:none;padding:0}.hint{display:none}}
</style></head><body>
<div class="sheet">
  <h1>Purchase Requisition · ${prPreviewEscape(doc.display_number || "")}</h1>
  <div class="meta">
    <div><span>Cost Code</span><strong>${prPreviewEscape(doc.cost_code || "—")}${doc.cost_code_title ? " — " + prPreviewEscape(doc.cost_code_title) : ""}</strong></div>
    <div><span>№ запроса</span><strong>${prPreviewEscape(doc.request_no || doc.number || "—")}</strong></div>
    <div><span>Статус</span><strong>${prPreviewEscape(doc.status || "—")}</strong></div>
    <div><span>Исполнитель</span><strong>${prPreviewEscape([doc.creator?.job_title, doc.creator?.short_name || doc.creator?.display_name].filter(Boolean).join(" · ") || "—")}</strong></div>
    <div><span>Руководитель</span><strong>${prPreviewEscape([doc.direct_manager?.job_title, doc.direct_manager?.short_name || doc.direct_manager?.display_name].filter(Boolean).join(" · ") || "—")}</strong></div>
    <div><span>Причина</span><strong>${prPreviewEscape(doc.request_reason || "—")}</strong></div>
  </div>
  <h2>Запрашиваемая продукция</h2>
  <table>
    <thead><tr><th>№</th><th>Наименование</th><th>Характеристика</th><th>Ед.</th><th>Кол-во</th><th>Цена до, ₸</th><th>Сумма, ₸</th><th>Ссылка</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="8">Нет позиций</td></tr>`}${totalRow}</tbody>
  </table>
  <h2>Согласование</h2>
  <table>
    <thead><tr><th>Шаг</th><th>Согласующий</th><th>Статус</th><th>Решение</th><th>Дата</th></tr></thead>
    <tbody>${approvalRows || `<tr><td colspan="5">Маршрут ещё не запущен</td></tr>`}</tbody>
  </table>
  <p class="hint">Превью для просмотра. Для бланка используйте «Скачать Word».</p>
</div>
</body></html>`;
}

async function previewPrExport(prId) {
  const win = window.open("about:blank", "_blank");
  if (!win) return toast("Разрешите всплывающие окна для превью", "error");
  try {
    win.document.write("<p style='font-family:sans-serif;padding:24px'>Загрузка превью…</p>");
    let doc = (window._prViewDoc && window._prViewDoc.id === prId) ? window._prViewDoc : null;
    if (!doc) doc = await api(`/api/pr/${prId}`);
    win.document.open();
    win.document.write(buildPrPreviewHtml(doc));
    win.document.close();
  } catch (e) {
    try {
      win.document.open();
      win.document.write(`<p style="font-family:sans-serif;padding:24px;color:#b00020">${prPreviewEscape(e.message || "Ошибка превью")}</p>`);
      win.document.close();
    } catch { /* ignore */ }
    toast(e.message || "Не удалось открыть превью", "error");
  }
}

function projectViewKey() {
  return sessionStorage.getItem("projectView") || "all";
}

function projectTabKey() {
  const tab = sessionStorage.getItem("projectTab") || "overview";
  if (tab === "tasks" || tab === "phases") return "work";
  return tab;
}

function projectMemberRoleLabel(role) {
  return PROJECT_MEMBER_ROLE_LABELS[role] || role || "—";
}

function projectDepartmentRoleLabel(role) {
  return PROJECT_DEPT_ROLE_LABELS[role] || role || "—";
}

function projectProgressHint(project) {
  return project?.progress_mode === "phases"
    ? "Прогресс считается по завершённым этапам с учётом их веса"
    : "Прогресс считается по завершённым задачам";
}

function canCreateProjects() {
  if (state.projectCapabilities && typeof state.projectCapabilities.can_create === "boolean") {
    return state.projectCapabilities.can_create;
  }
  return ["head", "management", "admin"].includes(currentUser?.role);
}

function projectProgressBar(percent, color = "blue") {
  const p = Math.max(0, Math.min(100, Number(percent) || 0));
  return `<div class="project-progress"><div class="project-progress-fill project-color-${color}" style="width:${p}%"></div></div><span class="project-progress-label">${p}%</span>`;
}

function projectCardHtml(p) {
  const deptNames = (p.departments || []).map(d => d.department?.name || "").filter(Boolean).join(", ");
  return `<article class="project-card card" role="link" tabindex="0" onclick="navigate('#project/${p.id}')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();navigate('#project/${p.id}')}">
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
  document.getElementById("headerActions").innerHTML = "";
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
  try {
    const [items, summary] = await Promise.all([
      api(`/api/projects?${params}`),
      api("/api/projects/summary"),
    ]);
    state.projectCapabilities = { can_create: !!summary.can_create };
    window._projectItems = items;
    document.getElementById("headerActions").innerHTML = summary.can_create
      ? `<button type="button" class="btn btn-primary btn-sm" onclick="openProjectCreateModal()">+ Новый проект</button>`
      : "";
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
      : `<div class="empty-state"><p>${summary.can_create ? "Проектов пока нет — создайте первый" : "Проектов пока нет"}</p></div>`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Не удалось загрузить проекты")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#projects')">Повторить</button></div>`;
    toast(e.message || "Не удалось загрузить проекты", "error");
  }
}

function applyProjectFilters() {
  sessionStorage.setItem("projectSearch", document.getElementById("projectSearch")?.value.trim() || "");
  sessionStorage.setItem("projectType", document.getElementById("projectTypeFilter")?.value || "");
  renderRoute();
}

async function openProjectCreateModal() {
  if (!canCreateProjects()) {
    return toast("Недостаточно прав для создания проекта", "error");
  }
  if (!state.departments.length) state.departments = await api("/api/departments");
  const templates = await api("/api/projects/templates");
  const role = currentUser?.role;
  let depts = state.departments;
  if (role === "head" && currentUser?.department_id) {
    depts = state.departments.filter(d => d.id === currentUser.department_id);
  }
  if (!depts.length) {
    return toast("Не удалось определить отдел для проекта", "error");
  }
  const deptOptions = depts.map(d =>
    `<option value="${d.id}"${currentUser?.department_id === d.id ? " selected" : ""}>${esc(d.name)}</option>`
  ).join("");
  const typeOptions = Object.entries(PROJECT_TYPE_LABELS)
    .filter(([k]) => role === "management" || role === "admin" || k !== "company")
    .map(([k, v]) => `<option value="${k}">${v}</option>`)
    .join("");
  openModal(
    "Новый проект",
    `<div class="form-stack">
      <p class="field-hint">Достаточно названия, типа и срока — остальное можно заполнить позже.</p>
      <label class="field"><span>Название</span><input id="projectCreateName" class="input" required placeholder="Например: Запуск линии CTIS" /></label>
      <label class="field"><span>Тип</span>
        <select id="projectCreateType" class="select">${typeOptions}</select>
      </label>
      <label class="field"><span>Срок</span><input id="projectCreateDue" type="date" class="input" /></label>
      <label class="field"><span>Отдел-владелец</span><select id="projectCreateDept" class="select">${deptOptions}</select></label>
      <details class="project-create-more">
        <summary>Ещё параметры</summary>
        <div class="form-stack" style="margin-top:12px">
          <label class="field"><span>Описание</span><textarea id="projectCreateDesc" class="textarea" rows="3" placeholder="Цель проекта в 1–2 предложениях"></textarea></label>
          <label class="field"><span>Приоритет</span>
            <select id="projectCreatePriority" class="select">${Object.entries(PRIORITY_LABELS).filter(([k]) => k !== "urgent").map(([k, v]) => `<option value="${k}"${k === "normal" ? " selected" : ""}>${v}</option>`).join("")}</select>
          </label>
          <label class="field"><span>Изделие</span><input id="projectCreateProduct" class="input" placeholder="SOVA, CTIS…" /></label>
          <label class="field"><span>Шаблон этапов</span>
            <select id="projectCreateTemplate" class="select"><option value="">Без шаблона</option>${templates.map(t => `<option value="${t.code}">${esc(t.name)}</option>`).join("")}</select>
          </label>
          <div class="field-hint">Шаблон сразу создаст типовые этапы — их можно править во вкладке «Работа».</div>
        </div>
      </details>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectCreate()">Создать</button>`
  );
}

async function saveProjectCreate() {
  try {
    const name = document.getElementById("projectCreateName").value.trim();
    if (!name) return toast("Укажите название", "error");
    const dueRaw = document.getElementById("projectCreateDue").value;
    const body = {
      name,
      description: document.getElementById("projectCreateDesc")?.value.trim() || "",
      type: document.getElementById("projectCreateType").value,
      owner_department_id: document.getElementById("projectCreateDept").value,
      priority: document.getElementById("projectCreatePriority")?.value || "normal",
      product_code: document.getElementById("projectCreateProduct")?.value.trim() || null,
      template_code: document.getElementById("projectCreateTemplate")?.value || null,
    };
    if (dueRaw) body.due_at = new Date(`${dueRaw}T18:00:00`).toISOString();
    const project = await api("/api/projects", { method: "POST", body: JSON.stringify(body), dedupeKey: "create-project" });
    closeModal();
    toast("Проект создан", "success");
    navigate(`#project/${project.id}`);
  } catch (e) {
    toast(e.message || "Не удалось создать проект", "error");
  }
}

async function renderProject(projectId) {
  const tab = projectTabKey();
  const project = await api(`/api/projects/${projectId}`);
  window._currentProject = project;
  window._pageAiData = { kind: "project", project };
  document.getElementById("pageTitle").textContent = project.name;
  document.getElementById("headerActions").innerHTML = project.can_manage
    ? `<div class="toolbar" style="gap:8px">
        <button type="button" class="btn btn-secondary btn-sm" onclick="openProjectEditModal('${project.id}')">Изменить</button>
        <button type="button" class="btn btn-secondary btn-sm" onclick="openProjectStatusModal('${project.id}')">Статус</button>
        ${project.status !== "archived" ? `<button type="button" class="btn btn-secondary btn-sm" onclick="archiveProject('${project.id}')">Архив</button>` : ""}
      </div>`
    : "";
  const tabs = [
    ["overview", "Обзор"], ["work", "План"],
    ["requests", "Заявки"], ["team", "Команда"], ["activity", "Обсуждение"],
  ];
  document.getElementById("pageContent").innerHTML = `
    <div class="pr-with-chat project-with-chat">
      <div class="pr-with-chat-main project-detail-page">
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
          <div class="project-detail-progress-wrap" title="${esc(projectProgressHint(project))}">${projectProgressBar(project.progress_percent, project.color)}</div>
        </div>
        <div class="project-quick-stats">
          <div class="project-quick-stat"><span class="muted">Срок</span><strong>${project.due_at ? formatDate(project.due_at) : "Не задан"}</strong></div>
          <div class="project-quick-stat"><span class="muted">Отдел-владелец</span><strong>${esc(project.owner_department?.name || "—")}</strong></div>
          <div class="project-quick-stat"><span class="muted">Руководитель</span><strong>${esc(project.owner_user?.display_name || "—")}</strong></div>
          <div class="project-quick-stat"><span class="muted">Изделие</span><strong>${esc(project.product_code || "—")}</strong></div>
        </div>
      </div>
      <div class="tabs project-tabs">${tabs.map(([k, l]) =>
        `<button type="button" class="tab${tab === k ? " active" : ""}" onclick="sessionStorage.setItem('projectTab','${k}');renderRoute()">${l}</button>`
      ).join("")}</div>
      <div id="projectTabBody" class="card project-tab-body"><p class="muted" style="padding:20px">Загрузка…</p></div>
      </div>
      ${entitySideChatHtml("project", project.id, project.code || project.name, "Сообщение по проекту… Enter — отправить")}
    </div>`;
  await loadProjectTab(projectId, tab);
  mountEntitySideChat("project", project.id, project.code || project.name);
}

async function loadProjectTab(projectId, tab) {
  const project = window._currentProject;
  const el = document.getElementById("projectTabBody");
  if (!el || !project) return;
  if (tab === "overview") {
    const [phases, tasks, activity] = await Promise.all([
      api(`/api/projects/${projectId}/phases`),
      api(`/api/projects/${projectId}/tasks`),
      api(`/api/projects/${projectId}/activity?limit=5`),
    ]);
    const blockedTasks = tasks.filter(t => t.blocked_reason && t.status !== "done");
    const unassignedTasks = tasks.filter(t => !t.assignee_id && t.status !== "done");
    const deadlines = [...phases.filter(p => p.due_at), ...tasks.filter(t => t.due_at && t.status !== "done")]
      .sort((a, b) => new Date(a.due_at) - new Date(b.due_at)).slice(0, 5);
    el.innerHTML = `
      <div class="project-overview-grid">
        <section>
          <h3>Описание</h3>
          <p>${esc(project.description || "—")}</p>
          <div class="project-overview-note muted">Прогресс: ${esc(projectProgressHint(project))}</div>
          <h3>Отделы</h3>
          <ul class="project-dept-list">${(project.departments || []).map(d =>
            `<li><strong>${esc(d.department?.name || "")}</strong> · ${esc(projectDepartmentRoleLabel(d.role))}${d.coordinator ? ` · ${esc(d.coordinator.display_name)}` : ""}</li>`
          ).join("") || "<li class='muted'>—</li>"}</ul>
        </section>
        <section>
          <h3>Ближайшие сроки</h3>
          <ul>${deadlines.map(item => `<li>${esc(item.name || item.title)} — ${formatDate(item.due_at)}</li>`).join("") || "<li class='muted'>Нет сроков</li>"}</ul>
          <h3>Блокеры</h3>
          <ul>${blockedTasks.map(t => `<li>${esc(t.title)}: ${esc(t.blocked_reason)}</li>`).join("") || "<li class='muted'>Нет явных блокеров</li>"}</ul>
          <h3>Без исполнителя</h3>
          <ul>${unassignedTasks.slice(0, 5).map(t => `<li>${esc(t.title)}</li>`).join("") || "<li class='muted'>Все ключевые задачи назначены</li>"}</ul>
        </section>
      </div>
      <div class="project-overview-events">
        <div class="toolbar">
          <h3>Последние события</h3>
          <button type="button" class="btn btn-link btn-sm" onclick="sessionStorage.setItem('projectTab','activity');renderRoute()">Открыть обсуждение</button>
        </div>
        <div class="project-activity-list">${activity.map(a =>
          `<div class="project-activity-item"><span class="muted">${formatNotifDate(a.created_at)}</span> · ${esc(a.message)}</div>`
        ).join("") || "<p class='muted'>Пока пусто</p>"}</div>
      </div>`;
    return;
  }
  if (tab === "work") return renderProjectWork(projectId, el);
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

function projectFeedAttachmentsHtml(projectId, comment, q) {
  const atts = comment.attachments || [];
  if (!atts.length) return "";
  return `<div class="project-feed-files">${atts.map(a => `
    <div class="project-feed-file" title="${esc(a.name)}">
      <span class="project-feed-file-ico">📎</span>
      <span class="project-feed-file-name">${fileOpenLinkHtml(`/api/projects/${projectId}/comments/${comment.id}/attachments/${a.id}`, a.name, highlightFeedText(a.name, q))} ${fileActionLinks(`/api/projects/${projectId}/comments/${comment.id}/attachments/${a.id}`, a.name, "")}</span>
      ${a.size ? `<span class="muted">${formatFileSize(a.size)}</span>` : ""}
    </div>`).join("")}</div>`;
}

function escapeRegExp(s) {
  return String(s).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function highlightFeedText(text, q) {
  const safe = esc(text || "");
  const needle = (q || "").trim();
  if (!needle) return safe;
  const needleEsc = esc(needle);
  try {
    return safe.replace(new RegExp(`(${escapeRegExp(needleEsc)})`, "gi"), '<mark class="feed-search-hit">$1</mark>');
  } catch {
    return safe;
  }
}

function projectFeedReplyNodeHtml(projectId, reply, opts = {}) {
  const isLast = !!opts.isLast;
  const q = opts.q || "";
  const connector = isLast ? "└" : "├";
  return `<div class="project-feed-tree-item ${isLast ? "is-last" : ""}">
    <div class="project-feed-tree-gutter" aria-hidden="true"><span class="project-feed-tree-branch">${connector}</span></div>
    <div class="project-feed-reply">
      <div class="project-feed-reply-head">
        ${userAvatarHtml(reply.author, "sm", true, reply.author?.id)}
        <strong>${esc(reply.author?.display_name || "—")}</strong>
        <span class="muted">${formatNotifDate(reply.created_at)}</span>
      </div>
      <div class="project-feed-reply-body">${highlightFeedText(reply.body, q)}</div>
      ${projectFeedAttachmentsHtml(projectId, reply, q)}
    </div>
  </div>`;
}

function projectFeedPostHtml(projectId, post, q) {
  const replies = post.replies || [];
  const total = post.reply_count ?? replies.length;
  const hidden = Math.max(0, total - replies.length);
  const needsExpand = hidden > 0 || !!post.replies_truncated || total > replies.length;
  const expandBtn = needsExpand
    ? `<button type="button" class="btn btn-link btn-sm project-feed-expand"
         onclick="openProjectFeedThread('${projectId}','${post.id}')">
         Раскрыть обсуждение · ещё ${Math.max(hidden, total - replies.length)} ${pluralRu(Math.max(hidden, total - replies.length) || total, "ответ", "ответа", "ответов")}
       </button>`
    : "";
  const tree = replies.length
    ? `<div class="project-feed-tree" id="feedReplies-${post.id}">
        ${replies.map((r, i) => projectFeedReplyNodeHtml(projectId, r, { isLast: i === replies.length - 1 && !expandBtn, q })).join("")}
        ${expandBtn ? `<div class="project-feed-tree-item is-last">
          <div class="project-feed-tree-gutter" aria-hidden="true"><span class="project-feed-tree-branch">└</span></div>
          <div class="project-feed-expand-wrap">${expandBtn}</div>
        </div>` : ""}
      </div>`
    : "";
  return `<article class="project-feed-post card${q ? " is-search-hit" : ""}" data-feed-post="${post.id}">
    <div class="project-feed-post-head">
      ${userAvatarHtml(post.author, "md", true, post.author?.id)}
      <div class="project-feed-post-meta">
        <strong>${esc(post.author?.display_name || "—")}</strong>
        <span class="muted">${formatNotifDate(post.created_at)}</span>
      </div>
    </div>
    <div class="project-feed-post-body">${highlightFeedText(post.body, q)}</div>
    ${projectFeedAttachmentsHtml(projectId, post, q)}
    ${tree}
    <form class="project-feed-reply-form" onsubmit="submitProjectFeedReply(event,'${projectId}','${post.id}')">
      <div class="project-feed-reply-row">
        <input id="feedReply-${post.id}" class="input" placeholder="Написать ответ…" required />
        <label class="btn btn-secondary btn-sm project-feed-attach-btn" title="Прикрепить файлы">
          📎
          <input type="file" id="feedReplyFiles-${post.id}" multiple hidden
            accept=".pdf,.png,.jpg,.jpeg,.webp,.gif,.docx,.xlsx,.pptx,.txt,.csv,.zip"
            onchange="previewFeedFiles('feedReplyFiles-${post.id}','feedReplyFilesLabel-${post.id}')" />
        </label>
        <button type="submit" class="btn btn-secondary btn-sm">Ответить</button>
      </div>
      <div class="project-feed-files-preview muted" id="feedReplyFilesLabel-${post.id}"></div>
    </form>
  </article>`;
}

function pluralRu(n, one, few, many) {
  const abs = Math.abs(n) % 100;
  const d = abs % 10;
  if (abs > 10 && abs < 20) return many;
  if (d === 1) return one;
  if (d >= 2 && d <= 4) return few;
  return many;
}

function previewFeedFiles(inputId, labelId) {
  const input = document.getElementById(inputId);
  const label = document.getElementById(labelId);
  if (!label) return;
  const files = [...(input?.files || [])];
  label.textContent = files.length
    ? `Выбрано файлов: ${files.length} — ${files.map(f => f.name).join(", ")}`
    : "";
}

async function uploadProjectFeedFiles(projectId, commentId, fileInput) {
  const files = [...(fileInput?.files || [])];
  if (!files.length) return;
  const fd = new FormData();
  for (const f of files) fd.append("files", f);
  await uploadWithProgress(`/api/projects/${projectId}/comments/${commentId}/attachments`, fd);
  if (fileInput) fileInput.value = "";
}

async function downloadProjectFeedAttachment(projectId, commentId, attachmentId, filename) {
  try {
    await downloadBlob(
      `/api/projects/${projectId}/comments/${commentId}/attachments/${attachmentId}`,
      filename || "file"
    );
  } catch (e) {
    toast(e.message || "Не удалось скачать файл", "error");
  }
}

async function openProjectFeedThread(projectId, postId) {
  try {
    const thread = await api(`/api/projects/${projectId}/comments/${postId}/thread`);
    const replies = thread.replies || [];
    const q = (sessionStorage.getItem(`projectFeedSearch:${projectId}`) || "").trim();
    const body = `<div class="project-feed-thread">
      <div class="project-feed-thread-root">
        <div class="project-feed-post-head">
          ${userAvatarHtml(thread.author, "md", true, thread.author?.id)}
          <div class="project-feed-post-meta">
            <strong>${esc(thread.author?.display_name || "—")}</strong>
            <span class="muted">${formatNotifDate(thread.created_at)}</span>
          </div>
        </div>
        <div class="project-feed-post-body">${highlightFeedText(thread.body, q)}</div>
        ${projectFeedAttachmentsHtml(projectId, thread, q)}
      </div>
      <div class="project-feed-tree project-feed-tree-full">
        ${replies.length
          ? replies.map((r, i) => projectFeedReplyNodeHtml(projectId, r, { isLast: i === replies.length - 1, q })).join("")
          : `<p class="muted">Пока нет ответов.</p>`}
      </div>
      <form class="project-feed-reply-form" style="margin-top:12px" onsubmit="submitProjectFeedReply(event,'${projectId}','${postId}',true)">
        <div class="project-feed-reply-row">
          <input id="feedReplyModal-${postId}" class="input" placeholder="Написать ответ…" required />
          <label class="btn btn-secondary btn-sm project-feed-attach-btn" title="Прикрепить файлы">
            📎
            <input type="file" id="feedReplyModalFiles-${postId}" multiple hidden
              accept=".pdf,.png,.jpg,.jpeg,.webp,.gif,.docx,.xlsx,.pptx,.txt,.csv,.zip"
              onchange="previewFeedFiles('feedReplyModalFiles-${postId}','feedReplyModalFilesLabel-${postId}')" />
          </label>
          <button type="submit" class="btn btn-primary btn-sm">Ответить</button>
        </div>
        <div class="project-feed-files-preview muted" id="feedReplyModalFilesLabel-${postId}"></div>
      </form>
    </div>`;
    openModal(`Обсуждение · ${replies.length} ${pluralRu(replies.length, "ответ", "ответа", "ответов")}`, body, `
      <button type="button" class="btn btn-secondary" onclick="closeModal()">Закрыть</button>`);
    document.querySelector(".modal")?.classList.add("modal-wide");
    window._feedThreadCtx = { projectId, postId };
  } catch (e) {
    toast(e.message || "Не удалось открыть обсуждение", "error");
  }
}

function projectFeedSearchKey(projectId) {
  return `projectFeedSearch:${projectId}`;
}

function applyProjectFeedSearch(projectId, immediate) {
  const input = document.getElementById("projectFeedSearch");
  const q = (input?.value || "").trim();
  sessionStorage.setItem(projectFeedSearchKey(projectId), q);
  clearTimeout(window._feedSearchTimer);
  const run = () => {
    const el = document.getElementById("projectTabBody");
    if (el) renderProjectFeed(projectId, el);
  };
  if (immediate) run();
  else window._feedSearchTimer = setTimeout(run, 280);
}

function clearProjectFeedSearch(projectId) {
  sessionStorage.removeItem(projectFeedSearchKey(projectId));
  const input = document.getElementById("projectFeedSearch");
  if (input) input.value = "";
  applyProjectFeedSearch(projectId, true);
}

function focusProjectFeedSearch(e) {
  if (!(e.ctrlKey || e.metaKey) || (e.key !== "f" && e.key !== "F" && e.key !== "а" && e.key !== "А")) return;
  const input = document.getElementById("projectFeedSearch");
  if (!input || !document.body.contains(input)) return;
  // Только когда открыта лента проекта
  if (!document.querySelector(".project-feed")) return;
  e.preventDefault();
  input.focus();
  input.select();
}

async function renderProjectFeed(projectId, el) {
  const q = (sessionStorage.getItem(projectFeedSearchKey(projectId)) || "").trim();
  const qs = new URLSearchParams({ limit: "50" });
  if (q) qs.set("q", q);
  const feed = await api(`/api/projects/${projectId}/feed?${qs}`);
  const user = state.user || {};
  const posts = feed.posts || [];
  el.innerHTML = `
    <div class="project-feed">
      <div class="project-feed-search card">
        <div class="project-feed-search-row">
          <input id="projectFeedSearch" class="input" type="search"
            placeholder="Поиск по ленте: текст постов, ответов и имена файлов… (Ctrl+F)"
            value="${esc(q)}"
            oninput="applyProjectFeedSearch('${projectId}')"
            onkeydown="if(event.key==='Enter'){event.preventDefault();applyProjectFeedSearch('${projectId}',true)}" />
          ${q ? `<button type="button" class="btn btn-secondary btn-sm" onclick="clearProjectFeedSearch('${projectId}')">Сбросить</button>` : ""}
        </div>
        <div class="muted project-feed-search-hint">
          ${q
            ? (posts.length
              ? `Найдено записей: <strong>${posts.length}</strong> · совпадения подсвечены`
              : `Ничего не найдено по «${esc(q)}»`)
            : "Ищет в постах, комментариях и названиях документов"}
        </div>
      </div>
      <div class="project-feed-composer card">
        <div class="project-feed-composer-head">
          ${userAvatarHtml(user, "md")}
          <div>
            <div class="project-feed-composer-title">Обсуждение проекта</div>
            <div class="muted">Поделитесь новостью, вопросом или идеей — увидят все участники</div>
          </div>
        </div>
        <textarea id="projectFeedInput" class="textarea" rows="3" placeholder="Что нового по проекту?"></textarea>
        <div class="project-feed-composer-actions">
          <label class="btn btn-secondary btn-sm project-feed-attach-btn">
            📎 Файлы
            <input type="file" id="projectFeedFiles" multiple hidden
              accept=".pdf,.png,.jpg,.jpeg,.webp,.gif,.docx,.xlsx,.pptx,.txt,.csv,.zip"
              onchange="previewFeedFiles('projectFeedFiles','projectFeedFilesLabel')" />
          </label>
          <button type="button" class="btn btn-primary btn-sm" onclick="submitProjectFeedPost('${projectId}')">Опубликовать</button>
        </div>
        <div class="project-feed-files-preview muted" id="projectFeedFilesLabel"></div>
      </div>
      <div class="project-feed-posts">
        ${posts.length
          ? posts.map(p => projectFeedPostHtml(projectId, p, q)).join("")
          : `<div class="empty-state"><p>${q ? "Нет совпадений. Измените запрос или сбросьте поиск." : "Пока нет записей. Напишите первое сообщение для команды."}</p></div>`}
      </div>
    </div>`;
  window._feedSearchProjectId = projectId;
}

async function submitProjectFeedPost(projectId) {
  const body = document.getElementById("projectFeedInput")?.value.trim();
  if (!body) return toast("Напишите сообщение", "error");
  const fileInput = document.getElementById("projectFeedFiles");
  try {
    const created = await api(`/api/projects/${projectId}/comments`, { method: "POST", body: JSON.stringify({ body }) });
    if (fileInput?.files?.length) {
      await uploadProjectFeedFiles(projectId, created.id, fileInput);
    }
    toast("Запись опубликована", "success");
    sessionStorage.setItem("projectTab", "activity");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось опубликовать", "error");
  }
}

async function submitProjectFeedReply(e, projectId, postId, fromModal) {
  e.preventDefault();
  const inputId = fromModal ? `feedReplyModal-${postId}` : `feedReply-${postId}`;
  const filesId = fromModal ? `feedReplyModalFiles-${postId}` : `feedReplyFiles-${postId}`;
  const input = document.getElementById(inputId);
  const fileInput = document.getElementById(filesId);
  const body = input?.value.trim();
  if (!body) return;
  try {
    const created = await api(`/api/projects/${projectId}/comments/${postId}/replies`, {
      method: "POST",
      body: JSON.stringify({ body }),
    });
    if (fileInput?.files?.length) {
      await uploadProjectFeedFiles(projectId, created.id, fileInput);
    }
    if (fromModal) {
      await openProjectFeedThread(projectId, postId);
      sessionStorage.setItem("projectTab", "activity");
      const el = document.getElementById("projectTabBody");
      if (el) renderProjectFeed(projectId, el).catch(() => {});
    } else {
      sessionStorage.setItem("projectTab", "activity");
      renderRoute();
    }
  } catch (err) {
    toast(err.message || "Не удалось отправить ответ", "error");
  }
}

async function renderProjectWork(projectId, el) {
  const project = window._currentProject;
  try {
  const [plan, members] = await Promise.all([
    api(`/api/projects/${projectId}/plan`),
    api(`/api/projects/${projectId}/members`).catch(() => []),
  ]);
  window._projectPlan = plan;
  window._projectChecklist = plan;
  window._projectMembers = members;
  window._pclCtx = { kind: "project", projectId, apiBase: `/api/projects/${projectId}/checklist` };
  const canEdit = !!(plan.can_edit_structure || project.can_edit_checklist);
  const blocks = plan.blocks || [];
  const activeId = sessionStorage.getItem(`projectPlanBlock:${projectId}`) || blocks[0]?.id || "";
  if (activeId && blocks.some((b) => b.id === activeId)) {
    window._activePlanBlock = activeId;
  } else {
    window._activePlanBlock = blocks[0]?.id || "";
    if (window._activePlanBlock) sessionStorage.setItem(`projectPlanBlock:${projectId}`, window._activePlanBlock);
  }
  const active = blocks.find((b) => b.id === window._activePlanBlock) || null;
  const pct = plan.progress_percent || 0;
  el.innerHTML = `
    <div class="plan-wrap">
      <div class="plan-head">
        <div>
          <h3 class="plan-title">План проекта</h3>
          <p class="muted plan-sub">Крупные блоки (проектирование, закупка…) идут цепочкой. Внутри каждого — чек-лист с ответственными, комментариями и файлами.</p>
        </div>
        <div class="plan-head-actions">
          <div class="plan-overall" title="${plan.done || 0} из ${plan.total || 0}">
            <div class="plan-overall-ring" style="--pct:${pct}">
              <span>${pct}%</span>
            </div>
            <div class="muted" style="font-size:12px">весь план</div>
          </div>
          ${canEdit ? `<button type="button" class="btn btn-primary btn-sm" onclick="openProjectPlanBlockModal('${projectId}')">+ Блок плана</button>` : ""}
        </div>
      </div>
      ${blocks.length ? `
      <div class="plan-strip" role="tablist">
        ${blocks.map((b, i) => `
          ${i ? `<div class="plan-arrow" aria-hidden="true">→</div>` : ""}
          <button type="button" class="plan-block plan-color-${esc(b.color || "teal")}${b.id === window._activePlanBlock ? " is-active" : ""}${b.progress_percent >= 100 ? " is-complete" : ""}"
            onclick="selectProjectPlanBlock('${projectId}','${b.id}')">
            <div class="plan-block-num">Блок ${i + 1}</div>
            <div class="plan-block-name">${esc(b.title)}</div>
            <div class="plan-block-pct">
              <div class="plan-block-bar"><div style="width:${b.progress_percent || 0}%"></div></div>
              <strong>${b.progress_percent || 0}%</strong>
            </div>
            <div class="plan-block-meta muted">${b.done || 0}/${b.total || 0} пунктов</div>
          </button>`).join("")}
      </div>` : `
      <div class="pcl-empty">
        <strong>План ещё не составлен</strong>
        <p class="muted">${canEdit ? "Добавьте первый блок — например «Проектирование», затем наполните его чек-листом." : "Инициатор ещё не прописал план."}</p>
        ${canEdit ? `<button type="button" class="btn btn-primary btn-sm" style="margin-top:10px" onclick="openProjectPlanBlockModal('${projectId}')">+ Блок плана</button>` : ""}
      </div>`}
      ${active ? `
      <div class="plan-panel plan-color-${esc(active.color || "teal")}">
        <div class="plan-panel-head">
          <div>
            <div class="plan-panel-kicker">Текущий блок</div>
            <h3 class="plan-panel-title">${esc(active.title)}</h3>
            ${active.description ? `<p class="muted">${esc(active.description)}</p>` : ""}
          </div>
          <div class="plan-panel-actions">
            <div class="plan-panel-pct">${active.progress_percent || 0}%</div>
            ${canEdit ? `
              <button type="button" class="btn btn-secondary btn-sm" onclick="openProjectChecklistItemModal('${projectId}',null,'${active.id}')">+ Пункт</button>
              <button type="button" class="btn btn-secondary btn-sm" onclick="openProjectPlanBlockModal('${projectId}','${active.id}')">Изменить блок</button>
              <button type="button" class="btn btn-danger btn-sm" onclick="deleteProjectPlanBlock('${projectId}','${active.id}')">Удалить</button>
            ` : ""}
          </div>
        </div>
        <div class="pcl-tree">
          ${(active.items || []).length
            ? (active.items || []).map((item) => projectChecklistNodeHtml(projectId, item, 0, canEdit, active.id)).join("")
            : `<div class="pcl-empty"><p class="muted">${canEdit ? "В этом блоке пока нет пунктов чек-листа." : "Пунктов нет."}</p></div>`}
        </div>
      </div>` : ""}
      ${(plan.unassigned_items || []).length ? `
      <div class="plan-unassigned">
        <h4>Без блока</h4>
        <div class="pcl-tree">${(plan.unassigned_items || []).map((item) => projectChecklistNodeHtml(projectId, item, 0, canEdit, null)).join("")}</div>
      </div>` : ""}
    </div>`;
  } catch (err) {
    el.innerHTML = `<div class="pcl-empty">
      <strong>Не удалось загрузить план</strong>
      <p class="muted">${esc(err.message || "Ошибка сервера")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="renderRoute()">Повторить</button>
    </div>`;
  }
}

function selectProjectPlanBlock(projectId, blockId) {
  sessionStorage.setItem(`projectPlanBlock:${projectId}`, blockId);
  window._activePlanBlock = blockId;
  renderRoute();
}

function openProjectPlanBlockModal(projectId, blockId) {
  const plan = window._projectPlan || {};
  const block = (plan.blocks || []).find((b) => b.id === blockId);
  const colors = [
    ["teal", "Бирюзовый"],
    ["blue", "Синий"],
    ["amber", "Янтарный"],
    ["rose", "Розовый"],
    ["violet", "Фиолетовый"],
    ["green", "Зелёный"],
    ["slate", "Серый"],
  ];
  openModal(
    block ? "Изменить блок плана" : "Новый блок плана",
    `<div class="form-stack">
      <label class="field"><span>Название</span><input id="planBlockTitle" class="input" value="${esc(block?.title || "")}" placeholder="Например: Проектирование" required /></label>
      <label class="field"><span>Описание</span><textarea id="planBlockDesc" class="textarea" rows="2">${esc(block?.description || "")}</textarea></label>
      <label class="field"><span>Цвет</span>
        <select id="planBlockColor" class="select">
          ${colors.map(([c, label]) => `<option value="${c}"${(block?.color || "teal") === c ? " selected" : ""}>${label}</option>`).join("")}
        </select>
      </label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectPlanBlock('${projectId}',${blockId ? `'${blockId}'` : "null"})">Сохранить</button>`
  );
}

async function saveProjectPlanBlock(projectId, blockId) {
  const title = document.getElementById("planBlockTitle")?.value.trim() || "";
  if (!title) return toast("Укажите название блока", "error");
  const body = {
    title,
    description: document.getElementById("planBlockDesc")?.value.trim() || "",
    color: document.getElementById("planBlockColor")?.value || "teal",
  };
  try {
    if (blockId) {
      await api(`/api/projects/${projectId}/plan/blocks/${blockId}`, { method: "PATCH", body: JSON.stringify(body) });
    } else {
      const created = await api(`/api/projects/${projectId}/plan/blocks`, { method: "POST", body: JSON.stringify(body) });
      if (created?.id) sessionStorage.setItem(`projectPlanBlock:${projectId}`, created.id);
    }
    closeModal();
    toast("Блок сохранён", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось сохранить блок", "error");
  }
}

async function deleteProjectPlanBlock(projectId, blockId) {
  if (!await confirmModal("Удалить блок вместе со всеми пунктами чек-листа внутри?", "Удаление", true)) return;
  try {
    await api(`/api/projects/${projectId}/plan/blocks/${blockId}`, { method: "DELETE" });
    sessionStorage.removeItem(`projectPlanBlock:${projectId}`);
    toast("Блок удалён", "info");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось удалить", "error");
  }
}

function projectChecklistNodeHtml(projectId, item, depth, canEdit, blockId) {
  const open = (window._pclOpen || {})[item.id] ? "is-open" : "";
  const doneCls = item.is_done ? "is-done" : "";
  const mineCls = item.is_mine ? "is-mine" : "";
  const kids = item.children || [];
  const comments = item.comments || [];
  const files = item.attachments || [];
  const assignee = item.assignee?.short_name || item.assignee?.display_name || "";
  const blockArg = blockId ? `'${blockId}'` : "null";
  return `<div class="pcl-node ${doneCls} ${mineCls}" data-pcl-id="${item.id}" style="--pcl-depth:${depth}">
    <div class="pcl-row">
      <label class="pcl-check" title="${item.is_done ? "Снять отметку" : "Отметить выполненным"}">
        <input type="checkbox" ${item.is_done ? "checked" : ""} onchange="toggleProjectChecklistItem('${projectId}','${item.id}',this.checked)" />
        <span class="pcl-check-ui"></span>
      </label>
      <div class="pcl-main">
        <div class="pcl-title-row">
          <button type="button" class="pcl-item-title ${doneCls}" onclick="toggleProjectChecklistExpand('${item.id}')">${esc(item.title)}</button>
          ${assignee ? `<span class="pcl-assignee" title="Ответственный">${esc(assignee)}</span>` : `<span class="pcl-assignee pcl-assignee-empty">без ответственного</span>`}
          ${item.is_done ? `<span class="pcl-status ok">Выполнено</span>` : `<span class="pcl-status">Открыто</span>`}
        </div>
        ${item.description ? `<div class="pcl-desc muted">${esc(item.description)}</div>` : ""}
        <div class="pcl-meta muted">
          ${comments.length ? `${comments.length} коммент.` : "нет комментариев"}
          ${files.length ? ` · ${files.length} файл.` : ""}
          ${kids.length ? ` · ${kids.length} подпункт.` : ""}
        </div>
      </div>
      <div class="pcl-actions">
        <button type="button" class="btn btn-link btn-sm" onclick="toggleProjectChecklistExpand('${item.id}')">${open ? "Свернуть" : "Открыть"}</button>
        ${canEdit ? `<button type="button" class="btn btn-secondary btn-sm" onclick="openProjectChecklistItemModal('${projectId}','${item.id}',${blockArg})">+ Подпункт</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="openProjectChecklistEditModal('${projectId}','${item.id}')">Изменить</button>
          <button type="button" class="btn btn-danger btn-sm" onclick="deleteProjectChecklistItem('${projectId}','${item.id}')">×</button>` : ""}
      </div>
    </div>
    <div class="pcl-detail ${open}" id="pclDetail-${item.id}">
      <div class="pcl-comments">
        ${comments.length ? comments.map((c) => `
          <div class="pcl-comment">
            <div class="pcl-comment-head"><strong>${esc(c.author?.short_name || c.author?.display_name || "—")}</strong>
              <span class="muted">${formatNotifDate(c.created_at)}</span></div>
            <div class="pcl-comment-body">${esc(c.body)}</div>
          </div>`).join("") : `<p class="muted pcl-comment-empty">Пока нет комментариев — напишите «сделано», уточнение или вопрос.</p>`}
        <div class="pcl-comment-form">
          <input id="pclComment-${item.id}" class="input" placeholder="Комментарий… например: сделано / в работе" maxlength="5000"
            onkeydown="if(event.key==='Enter'){event.preventDefault();submitProjectChecklistComment('${projectId}','${item.id}')}" />
          <button type="button" class="btn btn-secondary btn-sm" onclick="submitProjectChecklistComment('${projectId}','${item.id}')">Отправить</button>
        </div>
      </div>
      <div class="pcl-files">
        <div class="pcl-files-list">
          ${files.length ? files.map((a) => `
            <div class="pcl-file">
              <span>📎 ${fileOpenLink(a.url, a.name)}</span>
              <span class="pcl-file-actions">
                <button type="button" class="btn btn-link btn-sm" onclick='downloadBlob(${JSON.stringify(a.url)},${JSON.stringify(a.name)})'>Скачать</button>
                ${(a.uploaded_by?.id === currentUser?.id || canEdit)
                  ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteProjectChecklistAttachment('${projectId}','${item.id}','${a.id}')">Удалить</button>`
                  : ""}
              </span>
            </div>`).join("") : `<span class="muted">Файлов нет</span>`}
        </div>
        <label class="btn btn-secondary btn-sm pcl-file-add">
          + Файл
          <input type="file" multiple hidden accept=".png,.jpg,.jpeg,.webp,.gif,.pdf,.docx,.xlsx,.pptx,.txt,.csv,.zip,image/*"
            onchange="uploadProjectChecklistFiles('${projectId}','${item.id}',this)" />
        </label>
      </div>
    </div>
    ${kids.length ? `<div class="pcl-children">${kids.map((ch) => projectChecklistNodeHtml(projectId, ch, depth + 1, canEdit, blockId)).join("")}</div>` : ""}
  </div>`;
}

function toggleProjectChecklistExpand(itemId) {
  window._pclOpen = window._pclOpen || {};
  window._pclOpen[itemId] = !window._pclOpen[itemId];
  const detail = document.getElementById(`pclDetail-${itemId}`);
  if (detail) detail.classList.toggle("is-open", !!window._pclOpen[itemId]);
}

function projectChecklistMemberOptions(selectedId) {
  const members = window._projectMembers || [];
  const project = window._currentProject;
  const opts = [`<option value="">— без ответственного —</option>`];
  const seen = new Set();
  for (const m of members) {
    const id = m.user_id || m.user?.id;
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const name = m.user?.short_name || m.user?.display_name || m.display_name || id;
    opts.push(`<option value="${id}"${String(selectedId || "") === String(id) ? " selected" : ""}>${esc(name)}</option>`);
  }
  if (project?.owner_user?.id && !seen.has(project.owner_user.id)) {
    opts.push(`<option value="${project.owner_user.id}"${String(selectedId || "") === String(project.owner_user.id) ? " selected" : ""}>${esc(project.owner_user.short_name || project.owner_user.display_name)}</option>`);
  }
  return opts.join("");
}

function findProjectChecklistItem(itemId, nodes) {
  if (nodes) {
    for (const n of nodes) {
      if (n.id === itemId) return n;
      const found = findProjectChecklistItem(itemId, n.children || []);
      if (found) return found;
    }
    return null;
  }
  const plan = window._projectPlan || window._projectChecklist || {};
  for (const b of plan.blocks || []) {
    const found = findProjectChecklistItem(itemId, b.items || []);
    if (found) return found;
  }
  return findProjectChecklistItem(itemId, plan.unassigned_items || plan.items || []);
}

function openProjectChecklistItemModal(projectId, parentId, blockId) {
  const parent = parentId ? findProjectChecklistItem(parentId) : null;
  const activeBlock = blockId || window._activePlanBlock || null;
  openModal(
    parent ? "Подпункт чек-листа" : "Пункт чек-листа",
    `<div class="form-stack">
      ${parent ? `<p class="muted">Вложено в: <strong>${esc(parent.title)}</strong></p>` : ""}
      <label class="field"><span>Название</span><input id="pclTitle" class="input" required placeholder="Что нужно сделать" /></label>
      <label class="field"><span>Описание</span><textarea id="pclDesc" class="textarea" rows="2" placeholder="Необязательно"></textarea></label>
      <label class="field"><span>Ответственный</span><select id="pclAssignee" class="select">${projectChecklistMemberOptions("")}</select></label>
      <p class="field-hint">Ответственный получит уведомление и сможет отметить пункт выполненным.</p>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectChecklistItem('${projectId}',${parentId ? `'${parentId}'` : "null"},${activeBlock ? `'${activeBlock}'` : "null"})">Создать</button>`
  );
}

async function saveProjectChecklistItem(projectId, parentId, blockId) {
  const title = document.getElementById("pclTitle")?.value.trim() || "";
  if (!title) return toast("Укажите название", "error");
  try {
    await api(`/api/projects/${projectId}/checklist`, {
      method: "POST",
      body: JSON.stringify({
        title,
        description: document.getElementById("pclDesc")?.value.trim() || "",
        parent_id: parentId || null,
        block_id: blockId || null,
        assignee_id: document.getElementById("pclAssignee")?.value || null,
      }),
    });
    closeModal();
    toast("Пункт добавлен", "success");
    sessionStorage.setItem("projectTab", "work");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось создать пункт", "error");
  }
}

function openProjectChecklistEditModal(projectId, itemId) {
  const item = findProjectChecklistItem(itemId);
  if (!item) return toast("Пункт не найден", "error");
  openModal(
    "Изменить пункт",
    `<div class="form-stack">
      <label class="field"><span>Название</span><input id="pclEditTitle" class="input" value="${esc(item.title)}" required /></label>
      <label class="field"><span>Описание</span><textarea id="pclEditDesc" class="textarea" rows="2">${esc(item.description || "")}</textarea></label>
      <label class="field"><span>Ответственный</span><select id="pclEditAssignee" class="select">${projectChecklistMemberOptions(item.assignee_id || "")}</select></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectChecklistEdit('${projectId}','${itemId}')">Сохранить</button>`
  );
}

async function saveProjectChecklistEdit(projectId, itemId) {
  const title = document.getElementById("pclEditTitle")?.value.trim() || "";
  if (!title) return toast("Укажите название", "error");
  try {
    await api(`/api/projects/${projectId}/checklist/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify({
        title,
        description: document.getElementById("pclEditDesc")?.value.trim() || "",
        assignee_id: document.getElementById("pclEditAssignee")?.value || null,
      }),
    });
    closeModal();
    toast("Сохранено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось сохранить", "error");
  }
}

async function toggleProjectChecklistItem(projectId, itemId, isDone) {
  try {
    await api(`/api/projects/${projectId}/checklist/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify({ is_done: !!isDone }),
    });
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось обновить", "error");
    renderRoute();
  }
}

async function deleteProjectChecklistItem(projectId, itemId) {
  if (!await confirmModal("Удалить пункт вместе с подпунктами, комментариями и файлами?", "Удаление", true)) return;
  try {
    await api(`/api/projects/${projectId}/checklist/${itemId}`, { method: "DELETE" });
    toast("Удалено", "info");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось удалить", "error");
  }
}

async function submitProjectChecklistComment(projectId, itemId) {
  const input = document.getElementById(`pclComment-${itemId}`);
  const body = input?.value.trim() || "";
  if (!body) return toast("Напишите комментарий", "error");
  try {
    await api(`/api/projects/${projectId}/checklist/${itemId}/comments`, {
      method: "POST",
      body: JSON.stringify({ body }),
    });
    window._pclOpen = window._pclOpen || {};
    window._pclOpen[itemId] = true;
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось отправить", "error");
  }
}

async function uploadProjectChecklistFiles(projectId, itemId, input) {
  const files = [...(input.files || [])];
  input.value = "";
  if (!files.length) return;
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f));
  try {
    await uploadWithProgress(`/api/projects/${projectId}/checklist/${itemId}/attachments`, fd);
    window._pclOpen = window._pclOpen || {};
    window._pclOpen[itemId] = true;
    toast("Файлы загружены", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось загрузить", "error");
  }
}

async function deleteProjectChecklistAttachment(projectId, itemId, attachmentId) {
  if (!await confirmModal("Удалить файл?", "Удаление", true)) return;
  try {
    await api(`/api/projects/${projectId}/checklist/${itemId}/attachments/${attachmentId}`, { method: "DELETE" });
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось удалить", "error");
  }
}

function renderProjectLegacyBoard(projectId, el, tasks, phases) {
  const project = window._currentProject;
  const phaseFilter = sessionStorage.getItem("projectTaskPhaseFilter") || "";
  const filtered = phaseFilter ? tasks.filter((t) => t.phase_id === phaseFilter) : tasks;
  const cols = ["backlog", "todo", "in_progress", "review", "done"];
  el.innerHTML = `
    <div class="project-work" style="margin-top:12px">
      <div class="toolbar project-task-toolbar">
        <div class="project-work-actions">
          ${project.can_manage ? `<button type="button" class="btn btn-secondary btn-sm" onclick="openProjectPhaseModal('${projectId}')">+ Этап</button>` : ""}
          ${project.can_manage || project.my_role ? `<button type="button" class="btn btn-primary btn-sm" onclick="openProjectTaskModal('${projectId}')">+ Задача</button>` : ""}
        </div>
        <select id="projectTaskPhaseFilter" class="select" onchange="sessionStorage.setItem('projectTaskPhaseFilter',this.value);renderRoute()">
          <option value="">Все этапы</option>
          ${phases.map((p) => `<option value="${p.id}"${phaseFilter === p.id ? " selected" : ""}>${esc(p.name)}</option>`).join("")}
        </select>
      </div>
      <div class="project-timeline">${phases.length ? phases.map((p) => `
        <div class="project-phase-chip project-phase-${p.status}">
          <div class="project-phase-name">${esc(p.name)}</div>
          <div class="project-phase-meta">${esc(PROJECT_PHASE_STATUS_LABELS[p.status] || p.status)}</div>
        </div>`).join('<div class="project-timeline-arrow">→</div>') : `<p class="muted">Этапов нет</p>`}
      </div>
      <div class="grid-kanban project-kanban">${cols.map((st) => `
        <div class="kanban-col" data-status="${st}" ondragover="projectKanbanDragOver(event)" ondragleave="this.classList.remove('drag-over')" ondrop="projectKanbanDrop(event,'${projectId}','${st}')">
          <div class="kanban-col-title">${PROJECT_TASK_STATUS_LABELS[st]} · ${filtered.filter((t) => t.status === st).length}</div>
          <div class="kanban-items">${filtered.filter((t) => t.status === st).map((t) => `
            <article class="request-card project-task-card" draggable="true" ondragstart="window._projectTaskDragging=true;event.dataTransfer.setData('text/plain','${t.id}')" ondragend="setTimeout(()=>{window._projectTaskDragging=false},0)" onclick="if(window._projectTaskDragging)return;openProjectTaskPanel('${projectId}','${t.id}')">
              <div class="project-task-title">${esc(t.title)}</div>
              <div class="muted" style="font-size:12px">${esc(t.assignee?.display_name || "Без исполнителя")}</div>
            </article>`).join("") || '<p class="muted" style="font-size:12px">—</p>'}
          </div>
        </div>`).join("")}</div>
    </div>`;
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
  sessionStorage.setItem("projectTab", "work");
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
      <label class="field"><span>Вес для прогресса</span><input id="projectPhaseWeight" type="number" min="1" max="100" class="input" value="1" /></label>
      <div class="field-hint">Чем больше вес, тем сильнее этап влияет на общий % проекта.</div>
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
  sessionStorage.setItem("projectTab", "work");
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
  if (!state.users.length) state.users = await api("/api/users");
  const dueVal = task.due_at ? task.due_at.slice(0, 10) : "";
  const priorityOpts = Object.entries(PRIORITY_LABELS)
    .filter(([k]) => k !== "urgent")
    .map(([k, v]) => `<option value="${k}"${task.priority === k ? " selected" : ""}>${esc(v)}</option>`)
    .join("");
  openModal(
    task.can_edit ? "Задача" : task.title,
    `<div class="project-detail-panel">
      ${task.can_edit ? `
        <div class="form-stack">
          <label class="field"><span>Название</span>
            <input id="taskPanelTitle" class="input" value="${esc(task.title)}" required />
          </label>
          <label class="field"><span>Описание</span>
            <textarea id="taskPanelDesc" class="textarea" rows="3">${esc(task.description || "")}</textarea>
          </label>
          <div class="project-task-edit-grid">
            <label class="field"><span>Статус</span>
              <select id="taskPanelStatus" class="select">
                ${Object.entries(PROJECT_TASK_STATUS_LABELS).map(([k, v]) => `<option value="${k}"${task.status === k ? " selected" : ""}>${v}</option>`).join("")}
              </select>
            </label>
            <label class="field"><span>Приоритет</span>
              <select id="taskPanelPriority" class="select">${priorityOpts}</select>
            </label>
            <label class="field"><span>Этап</span>
              <select id="taskPanelPhase" class="select">
                <option value="">Без этапа</option>
                ${phases.map(p => `<option value="${p.id}"${task.phase_id === p.id ? " selected" : ""}>${esc(p.name)}</option>`).join("")}
              </select>
            </label>
            <label class="field"><span>Срок</span>
              <input id="taskPanelDue" type="date" class="input" value="${dueVal}" />
            </label>
          </div>
          <label class="field"><span>Исполнитель</span>
            <select id="taskPanelAssignee" class="select">
              <option value="">Не назначен</option>
              ${state.users.map(u => `<option value="${u.id}"${String(task.assignee_id || "") === String(u.id) ? " selected" : ""}>${esc(u.display_name)}</option>`).join("")}
            </select>
          </label>
          <label class="field"><span>Блокер</span>
            <input id="taskPanelBlocker" class="input" value="${esc(task.blocked_reason || "")}" placeholder="Если задача заблокирована — кратко почему" />
          </label>
        </div>` : `
        <div class="project-detail-meta-row">
          <span class="badge">${esc(PROJECT_TASK_STATUS_LABELS[task.status] || task.status)}</span>
          <span class="badge">${esc(PRIORITY_LABELS[task.priority] || task.priority)}</span>
          ${task.phase_name ? `<span class="badge badge-info">${esc(task.phase_name)}</span>` : ""}
        </div>
        <p>${esc(task.description || "Без описания")}</p>
        <div class="muted">Исполнитель: ${esc(task.assignee?.display_name || "не назначен")}${task.due_at ? ` · Срок: ${formatDate(task.due_at)}` : ""}</div>
        ${task.blocked_reason ? `<div class="badge badge-danger">Блокер: ${esc(task.blocked_reason)}</div>` : ""}`}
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
  document.querySelector(".modal")?.classList.add("modal-wide");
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
  const title = document.getElementById("taskPanelTitle")?.value.trim();
  if (!title) return toast("Укажите название задачи", "error");
  const dueRaw = document.getElementById("taskPanelDue")?.value || "";
  const body = {
    title,
    description: document.getElementById("taskPanelDesc")?.value.trim() || "",
    phase_id: document.getElementById("taskPanelPhase")?.value || null,
    status: document.getElementById("taskPanelStatus")?.value,
    priority: document.getElementById("taskPanelPriority")?.value || "normal",
    assignee_id: document.getElementById("taskPanelAssignee")?.value || null,
    blocked_reason: document.getElementById("taskPanelBlocker")?.value.trim() || null,
    due_at: dueRaw ? new Date(`${dueRaw}T18:00:00`).toISOString() : null,
  };
  await api(`/api/projects/${projectId}/tasks/${taskId}`, { method: "PATCH", body: JSON.stringify(body) });
  closeModal();
  toast("Задача сохранена", "success");
  sessionStorage.setItem("projectTab", "work");
  renderRoute();
}

async function deleteProjectTask(projectId, taskId, fromModal) {
  if (!await confirmModal("Удалить задачу?", "Удаление", true)) return;
  await api(`/api/projects/${projectId}/tasks/${taskId}`, { method: "DELETE" });
  if (fromModal) closeModal();
  sessionStorage.setItem("projectTab", "work");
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
      <label class="field"><span>Вес для прогресса</span><input id="projectPhaseEditWeight" type="number" min="1" max="100" class="input" value="${phase.weight || 1}" /></label>
      <div class="field-hint">Чем больше вес, тем сильнее этап влияет на общий % проекта.</div>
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
  sessionStorage.setItem("projectTab", "work");
  renderRoute();
}

async function deleteProjectPhase(projectId, phaseId, fromModal) {
  if (!await confirmModal("Удалить этап? Задачи останутся в проекте без этапа.", "Удаление", true)) return;
  await api(`/api/projects/${projectId}/phases/${phaseId}`, { method: "DELETE" });
  if (fromModal) closeModal();
  sessionStorage.setItem("projectTab", "work");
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
      <label class="field"><span>Срок</span><input id="prDue" type="datetime-local" class="input" step="900" /></label>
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
  if (!select) return;
  if (document.querySelector('input[name="prScope"]:checked')?.value !== "person") return;
  const typeId = document.getElementById("prType")?.value;
  const deptEl = document.getElementById("prDept");
  const useDirectory = isOtherRequestTypeId(typeId);
  select.innerHTML = '<option value="">Загрузка…</option>';
  try {
    const users = useDirectory
      ? await api("/api/users/directory")
      : await api(`/api/users/department/${deptEl?.value || ""}`);
    select.innerHTML = users.length
      ? `<option value="">Выберите сотрудника</option>${users.map(u => `<option value="${u.id}">${esc(useDirectory ? assigneeOptionLabel(u) : u.display_name)}</option>`).join("")}`
      : `<option value="">Нет сотрудников</option>`;
  } catch {
    select.innerHTML = '<option value="">Не удалось загрузить список</option>';
  }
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
          <tbody>${members.map(m => `<tr><td>${esc(m.user?.display_name || "")}</td><td>${esc(projectMemberRoleLabel(m.role))}</td><td>${m.workload_percent != null ? `${m.workload_percent}%` : "—"}</td>
            <td>${project.can_manage_members && m.role !== "owner" ? `<button type="button" class="btn btn-secondary btn-sm" onclick="removeProjectMember('${projectId}','${m.id}')">Удалить</button>` : ""}</td></tr>`).join("")}</tbody>
        </table></div>
      </section>
      <section>
        <div class="toolbar"><h3>Подключённые отделы</h3>${project.can_manage && project.type !== "department" ? `<button type="button" class="btn btn-primary btn-sm" onclick="openProjectDeptModal('${projectId}')">+ Отдел</button>` : ""}</div>
        <div class="table-wrap"><table class="table"><thead><tr><th>Отдел</th><th>Роль</th><th>Координатор</th><th></th></tr></thead>
          <tbody>${departments.map(d => `<tr><td>${esc(d.department?.name || "")}</td><td>${esc(projectDepartmentRoleLabel(d.role))}</td><td>${esc(d.coordinator?.display_name || "—")}</td>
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
  const statuses = [project.status, ...(project.available_statuses || [])];
  openModal(
    "Сменить статус",
    `<div class="form-stack">
      <label class="field"><span>Статус</span>
        <select id="projectStatusValue" class="select">${statuses.map(k => `<option value="${k}"${project.status === k ? " selected" : ""}>${esc(PROJECT_STATUS_LABELS[k] || k)}</option>`).join("")}</select>
      </label>
      <div class="field-hint">Показываются только текущий и доступные следующие статусы.</div>
      <label class="field"><span>Комментарий</span><textarea id="projectStatusComment" class="textarea" rows="3"></textarea></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectStatus('${projectId}')">Сохранить</button>`
  );
}

function openProjectEditModal(projectId) {
  const project = window._currentProject;
  const dueVal = project?.due_at ? project.due_at.slice(0, 10) : "";
  openModal(
    "Редактировать проект",
    `<div class="form-stack">
      <label class="field"><span>Название</span><input id="projectEditName" class="input" value="${esc(project?.name || "")}" required /></label>
      <label class="field"><span>Описание</span><textarea id="projectEditDesc" class="textarea" rows="4">${esc(project?.description || "")}</textarea></label>
      <label class="field"><span>Изделие / код</span><input id="projectEditProduct" class="input" value="${esc(project?.product_code || "")}" placeholder="Если проект связан с изделием" /></label>
      <label class="field"><span>Приоритет</span>
        <select id="projectEditPriority" class="select">${Object.entries(PRIORITY_LABELS).map(([k, v]) => `<option value="${k}"${project?.priority === k ? " selected" : ""}>${esc(v)}</option>`).join("")}</select>
      </label>
      <label class="field"><span>Срок</span><input id="projectEditDue" type="date" class="input" value="${dueVal}" /></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveProjectEdit('${projectId}')">Сохранить</button>`
  );
}

async function saveProjectEdit(projectId) {
  const dueRaw = document.getElementById("projectEditDue")?.value || "";
  await api(`/api/projects/${projectId}`, {
    method: "PATCH",
    body: JSON.stringify({
      name: document.getElementById("projectEditName")?.value.trim(),
      description: document.getElementById("projectEditDesc")?.value.trim(),
      product_code: document.getElementById("projectEditProduct")?.value.trim() || null,
      priority: document.getElementById("projectEditPriority")?.value,
      due_at: dueRaw ? new Date(`${dueRaw}T18:00:00`).toISOString() : null,
    }),
  });
  closeModal();
  renderRoute();
}

async function archiveProject(projectId) {
  if (!await confirmModal("Перевести проект в архив?", "Архивировать проект", true)) return;
  await api(`/api/projects/${projectId}`, { method: "DELETE" });
  toast("Проект отправлен в архив", "success");
  renderRoute();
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
  if (n.entity_type === "pr_change_request") return "#admin-pr-changes";
  if (n.entity_type === "deletion_request") return "#admin-deletions";
  if (n.entity_type === "edit_request") return "#admin-edits";
  if (n.entity_type === "pr" && n.entity_id) return `#pr/${n.entity_id}`;
  if (n.entity_type === "ncr" && n.entity_id) return `#ncr/${n.entity_id}`;
  if (n.entity_type === "mr" && n.entity_id) return `#mr/${n.entity_id}`;
  if (n.entity_type === "dr" && n.entity_id) return `#dr/${n.entity_id}`;
  if (n.entity_type === "dwg" && n.entity_id) return `#dwg/${n.entity_id}`;
  if (n.entity_type === "redline" && n.entity_id) return `#redline/${n.entity_id}`;
  if (n.entity_type === "rw" && n.entity_id) return `#rw/${n.entity_id}`;
  if (n.entity_type === "wh" && n.entity_id) return `#wh/${n.entity_id}`;
  if (n.entity_type === "ts" && n.entity_id) return `#ts/${n.entity_id}`;
  if (n.entity_type === "ack" && n.entity_id) return `#ack/${n.entity_id}`;
  if (n.entity_type === "chat" && n.entity_id) {
    return "#chat";
  }
  return null;
}

function notifLinkLabel(n) {
  switch (n.entity_type) {
    case "pr": return "Открыть PR";
    case "pr_change_request": return "Открыть запросы правок";
    case "deletion_request": return "Открыть запросы на удаление";
    case "edit_request": return "Открыть запросы на редактирование";
    case "ncr": return "Открыть NCR";
    case "mr": return "Открыть ПЗ";
    case "dr": return "Открыть ЗР КТД";
    case "dwg": return "Открыть чертёж";
    case "rw": return "Открыть Rework";
    case "ack": return "Открыть лист ознакомления";
    case "ts": return "Открыть техподдержку";
    case "chat": return "Открыть чат";
    case "project": return "Открыть проект";
    case "planner_task": return "Открыть мои задачи";
    default: return "Открыть заявку";
  }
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
      ${target ? `<div class="notif-link-hint">${esc(notifLinkLabel(n))} →</div>` : ""}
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
    if (n?.entity_type === "chat" && n.entity_id) sessionStorage.setItem("pendingChatChannel", n.entity_id);
    if (n?.entity_type === "project" && n.entity_id) {
      const feedTypes = new Set([
        "project.feed_post", "project.feed_reply", "project.comment", "project.attachment",
      ]);
      sessionStorage.setItem("projectTab", feedTypes.has(n.type) ? "activity" : "overview");
    }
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
  window._pageAiData = {
    kind: "reports",
    section,
    summary: data.summary,
    comparison: data.comparison,
    sla_by_department: data.sla_by_department,
    sla_by_type: data.sla_by_type,
    workload: data.workload,
  };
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
    await downloadBlob(`/api/reports/export.csv?${params}`, `wireflow-${section}.csv`);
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
  window._routeRenderToken = (window._routeRenderToken || 0) + 1;
  const routeToken = window._routeRenderToken;
  try {
    renderNav();
    document.getElementById("headerActions").innerHTML = "";
    await loadNotifications();
    if (routeToken !== window._routeRenderToken) return;
    const hash = location.hash || "#inbox";
    // Смена экрана — сбрасываем разовый ответ AI (историю не храним).
    window._pageAiData = null;
    clearPageAiAnswer();
    refreshPageAiChrome();
    const restricted = {
      "#kanban": ["head", "management", "admin"],
      "#dashboard": ["management", "admin"],
      "#archive": ["management", "admin"],
      "#kpi": ["management", "admin"],
      "#reports": ["management", "admin"],
    };
    if (hash === "#dept-workload" && !currentUser?.can_department_workload) {
      toast("Раздел доступен руководителям отделов", "error");
      document.getElementById("pageTitle").textContent = "Доступ ограничен";
      document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">У вас нет прав для этого раздела.</p>
        <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">← На дашборд</button></div>`;
      return;
    }
    if (hash.startsWith("#admin-") && currentUser?.role !== "admin") {
      toast("Раздел доступен только администратору", "error");
      if (location.hash !== "#inbox") location.hash = "#inbox";
      return renderInbox();
    }
    const allowedRoles = restricted[hash.split("/")[0]] || restricted[hash];
    if (allowedRoles && !allowedRoles.includes(currentUser?.role)) {
      toast("Недостаточно прав для этого раздела", "error");
      document.getElementById("pageTitle").textContent = "Доступ ограничен";
      document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">У вас нет прав для этого раздела.</p>
        <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">← На дашборд</button></div>`;
      return;
    }
    if (hash.startsWith("#request/")) return renderRequest(hash.slice(9));
    if (hash.startsWith("#project/")) return renderProject(hash.slice(9));
    if (hash.startsWith("#partner/")) return renderPartner(hash.slice(9));
    if (hash.startsWith("#bom/supplier/")) return renderBomSupplier(hash.slice("#bom/supplier/".length));
    if (hash === "#pr-register" || hash === "#registers/pr") return renderPrRegister();
    if (hash === "#registers/rw") return renderRwRegister();
    if (hash === "#registers/ncr") return renderNcrRegister();
    if (hash === "#registers/projects" || hash === "#registers/tech-projects") return renderTechProjectsRegister();
    if (hash === "#registers") return renderRegistersHub();
    if (hash.startsWith("#registers/")) {
      const kind = hash.slice("#registers/".length);
      if (kind === "pr") return renderPrRegister();
      if (kind === "ncr") return renderNcrRegister();
      toast("Этот регистр ещё не подключён", "info");
      return navigate("#registers");
    }
    if (hash.startsWith("#pr/")) {
      const prId = hash.slice(4);
      return prId === "new" ? renderPrEditor(null) : renderPrEditor(prId);
    }
    if (hash.startsWith("#ncr/")) {
      const ncrId = hash.slice(5);
      return ncrId === "new" ? renderNcrEditor(null) : renderNcrEditor(ncrId);
    }
    if (hash.startsWith("#mr/")) {
      const mrId = hash.slice(4);
      return mrId === "new" ? renderMrEditor(null) : renderMrEditor(mrId);
    }
    if (hash.startsWith("#dr/")) {
      const drId = hash.slice(4);
      return drId === "new" ? renderDrEditor(null) : renderDrEditor(drId);
    }
    if (hash.startsWith("#dwg/")) {
      const dwgId = hash.slice(5);
      return dwgId === "new" ? renderDwgEditor(null) : renderDwgEditor(dwgId);
    }
    if (hash.startsWith("#redline/")) {
      const rlId = hash.slice(9);
      return rlId === "new" ? renderRedlineEditor(null) : renderRedlineEditor(rlId);
    }
    if (hash.startsWith("#rw/")) {
      const rwId = hash.slice(4);
      return rwId === "new" ? renderRwEditor(null) : renderRwEditor(rwId);
    }
    if (hash.startsWith("#wh/")) {
      return renderWhDetail(hash.slice(4));
    }
    if (hash.startsWith("#ts/")) {
      const tsId = hash.slice(4);
      return tsId === "new" ? renderTsCreate() : renderTsDetail(tsId);
    }
    if (hash.startsWith("#ack/")) {
      const ackId = hash.slice(5);
      return ackId === "new" ? renderAckCreate() : renderAckDetail(ackId);
    }
    if (hash.startsWith("#new-request/")) {
      const kind = hash.slice("#new-request/".length);
      if (kind === "other") return renderOtherRequest();
      if (kind.startsWith("other/")) return navigate("#new-request/other");
      const known = DOCUMENT_CREATE_KINDS.find((k) => k.code === kind);
      if (known) return navigate(known.route);
      toast("Неизвестный тип заявки", "error");
      return navigate("#new-request");
    }
    if (hash.startsWith("#kpi/")) return renderKpiEmployee(hash.slice(5));
    switch (hash) {
      case "#inbox": return renderInbox();
      case "#forms": return renderFormsHub();
      case "#ncr": return renderNcrBoard();
      case "#mr": return renderMrBoard();
      case "#dr": return renderDrBoard();
      case "#dwg": return renderDwgBoard();
      case "#redline": return renderRedlineBoard();
      case "#rw": return renderRwBoard();
      case "#wh": return renderWhBoard();
      case "#ts": return renderTsBoard();
      case "#ack": return renderAckBoard();
      case "#new-request": return renderCreateRequestPicker();
      case "#kanban": return renderKanban();
      case "#dept-workload": return renderDeptWorkload();
      case "#calendar": return renderCalendar();
      case "#conference": return renderConference();
      case "#people": return renderPeople();
      case "#dashboard": return renderDashboard();
      case "#archive": return renderArchive();
      case "#kpi": return renderKpi();
      case "#reports": return renderReports();
      case "#chat": return renderChat();
      case "#dimash": return renderDimash();
      case "#notifications": return renderNotifications();
      case "#planner": return renderPlanner();
      case "#pr":
      case "#approvals":
        return navigate("#inbox");
      case "#projects": return renderProjects();
      case "#bom": return renderBomMatrix();
      case "#partners": return renderPartners();
      case "#registers": return renderRegistersHub();
      case "#pr-register": return renderPrRegister();
      case "#payments": return renderAccountingPayments();
      case "#profile": return renderProfile();
      case "#admin-users": return renderAdminUsers();
      case "#admin-departments": return renderAdminDepartments();
      case "#admin-positions": return renderAdminPositions();
      case "#admin-types": return renderAdminTypes();
      case "#admin-audit": return renderAdminAudit();
      case "#admin-sla": return renderAdminSla();
      case "#admin-approvals": return renderAdminApprovals();
      case "#admin-pr-changes": return renderAdminPrChanges();
      case "#admin-deletions": return renderAdminDeletions();
      case "#admin-edits": return renderAdminEdits();
      default: return renderInbox();
    }
  } catch (e) {
    if (routeToken !== window._routeRenderToken) return;
    const message = e?.message || "Ошибка загрузки раздела";
    document.getElementById("pageTitle").textContent = "Ошибка";
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(message)}</p>
      <div class="row-actions"><button type="button" class="btn btn-primary btn-sm" onclick="renderRoute()">Повторить</button>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">На дашборд</button></div></div>`;
    toast(message, "error");
  } finally {
    if (routeToken === window._routeRenderToken) {
      syncPageBackButton();
      refreshPageAiChrome();
      syncMobileTabBar();
    }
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

// Клики по ячейкам статусов комплектации (без inline onclick — иначе ломаются кавычки)
document.addEventListener("click", (e) => {
  const fillBtn = e.target.closest("[data-bom-fill]");
  if (fillBtn && document.getElementById("bomStatusFill")) {
    const hex = fillBtn.getAttribute("data-bom-fill") || "";
    document.getElementById("bomStatusFill").value = hex;
    document.querySelectorAll("[data-bom-fill]").forEach((b) => {
      b.classList.toggle("is-selected", (b.getAttribute("data-bom-fill") || "") === hex);
    });
    return;
  }
  const preset = e.target.closest("[data-bom-preset], [data-bom-preset-clear]");
  if (preset) {
    const statusEl = document.getElementById("bomStatusText");
    const noteEl = document.getElementById("bomStatusNote");
    if (preset.hasAttribute("data-bom-preset-clear")) {
      if (statusEl) statusEl.value = "";
      if (noteEl) noteEl.value = "";
    } else if (statusEl) {
      statusEl.value = preset.getAttribute("data-bom-preset") || "";
      statusEl.focus();
    }
    return;
  }
  const cell = e.target.closest("[data-bom-status-cell]");
  if (cell && !cell.disabled) {
    e.preventDefault();
    bomOpenStatusFromEl(cell);
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" && e.key !== " ") return;
  const cell = e.target.closest?.("[data-bom-status-cell].bom-cell-editable");
  if (!cell) return;
  e.preventDefault();
  bomOpenStatusFromEl(cell);
});

window.addEventListener("hashchange", renderRoute);

function pageAiDomText(maxLen = 8000) {
  const el = document.getElementById("pageContent");
  const text = (el?.innerText || "").replace(/\s+\n/g, "\n").replace(/[ \t]+/g, " ").trim();
  return text.length > maxLen ? `${text.slice(0, maxLen)}…` : text;
}

function collectPageAiContext() {
  const hash = location.hash || "#inbox";
  const pageTitle = document.getElementById("pageTitle")?.textContent?.trim() || "";
  const base = {
    hash,
    page_title: pageTitle,
    user: currentUser ? {
      id: currentUser.id,
      role: currentUser.role,
      display_name: currentUser.display_name,
      department_id: currentUser.department_id,
      department_name: currentUser.department_name,
    } : null,
  };
  const stored = window._pageAiData;
  if (stored && typeof stored === "object") {
    return { ...base, data: stored };
  }
  if (hash.startsWith("#request/") && window._currentRequest) {
    return { ...base, data: { kind: "request", request: window._currentRequest, stages: window._requestStages || [] } };
  }
  if (hash.startsWith("#pr/") && window._prViewDoc) {
    return { ...base, data: { kind: "pr", pr: window._prViewDoc, payments: window._prPaymentsData || null } };
  }
  if (hash.startsWith("#project/") && window._currentProject) {
    return { ...base, data: { kind: "project", project: window._currentProject, tasks: window._projectTasks || null } };
  }
  if (hash === "#kpi" && window._kpiItems) {
    return { ...base, data: { kind: "kpi", employees: window._kpiItems } };
  }
  if (hash.startsWith("#kpi/") && window._kpiRequestItems) {
    return { ...base, data: { kind: "kpi_employee", items: window._kpiRequestItems } };
  }
  if (hash === "#archive" && window._archiveItems) {
    return {
      ...base,
      data: {
        kind: "archive",
        total: window._archiveItems.length,
        items: (window._archiveItems || []).slice(0, 100).map(i => ({
          number: i.number,
          title: i.title,
          status: i.status,
          overdue: !!i.overdue,
          department_name: i.department_name || i.target_department_name,
          initiator_name: i.initiator_name,
          assignee_name: i.assignee_name,
        })),
        current: window._archiveCurrent || null,
      },
    };
  }
  if (hash === "#planner" && window._plannerItems) {
    return { ...base, data: { kind: "planner", items: window._plannerItems } };
  }
  return { ...base, data: { kind: "dom_snapshot", text: pageAiDomText() } };
}

function pageAiContextCaption() {
  const hash = location.hash || "#inbox";
  const title = document.getElementById("pageTitle")?.textContent?.trim() || "страница";
  if (hash.startsWith("#request/")) return `Контекст: заявка ${hash.slice(9)}`;
  if (hash.startsWith("#pr/")) return `Контекст: PR ${window._prViewDoc?.display_number || hash.slice(4)}`;
  if (hash.startsWith("#ncr/")) return `Контекст: NCR`;
  if (hash.startsWith("#project/")) return `Контекст: проект`;
  if (hash === "#inbox") return "Контекст: дашборд";
  if (hash === "#dashboard") return "Контекст: статистика";
  if (hash === "#kpi" || hash.startsWith("#kpi/")) return "Контекст: KPI";
  if (hash === "#reports") return "Контекст: отчёты";
  return `Контекст: ${title}`;
}

function clearPageAiAnswer() {
  const box = document.getElementById("pageAiAnswer");
  if (box) {
    box.classList.add("muted");
    box.textContent = "Задайте вопрос Димашу по этой странице.";
  }
  const input = document.getElementById("pageAiInput");
  if (input) input.value = "";
}

function closePageAiPanel(keepAnswer = false) {
  const panel = document.getElementById("pageAiPanel");
  const fab = document.getElementById("pageAiFab");
  panel?.classList.add("hidden");
  if (fab) fab.setAttribute("aria-expanded", "false");
  if (!keepAnswer) clearPageAiAnswer();
}

function togglePageAiPanel() {
  const panel = document.getElementById("pageAiPanel");
  const fab = document.getElementById("pageAiFab");
  if (!panel || panel.classList.contains("hidden")) {
    refreshPageAiChrome();
    panel?.classList.remove("hidden");
    if (fab) fab.setAttribute("aria-expanded", "true");
    document.getElementById("pageAiInput")?.focus();
  } else {
    closePageAiPanel(true);
  }
}

function refreshPageAiChrome() {
  const fab = document.getElementById("pageAiFab");
  const panel = document.getElementById("pageAiPanel");
  const label = document.getElementById("pageAiContextLabel");
  const hash = location.hash || "#inbox";
  const onLogin = !document.getElementById("appShell") || document.getElementById("appShell").classList.contains("hidden");
  const hide = onLogin || !currentUser || hash === "#dimash" || hash.startsWith("#dimash");
  if (fab) fab.classList.toggle("hidden", hide);
  if (hide) {
    panel?.classList.add("hidden");
    if (fab) fab.setAttribute("aria-expanded", "false");
    return;
  }
  if (label) label.textContent = pageAiContextCaption();
}

async function askPageAi() {
  const input = document.getElementById("pageAiInput");
  const box = document.getElementById("pageAiAnswer");
  const btn = document.getElementById("pageAiAskBtn");
  const question = input?.value.trim() || "";
  if (!question) {
    toast("Введите вопрос", "error");
    return;
  }
  const ctx = collectPageAiContext();
  if (btn) btn.disabled = true;
  if (box) {
    box.classList.add("muted");
    box.textContent = "Димаш ищет по WireFlow…";
  }
  try {
    const result = await api("/api/dimash/ask-page", {
      method: "POST",
      body: JSON.stringify({
        question,
        page: ctx.hash,
        page_title: ctx.page_title,
        context: ctx,
      }),
      timeout: 120000,
    });
    let answer = result?.answer || "Пустой ответ";
    answer = String(answer).split(/\n\s*(?:Источники|Sources)\s*:\s*\n/i)[0].trim();
    if (box) {
      box.classList.remove("muted");
      box.textContent = answer;
    }
  } catch (e) {
    if (box) {
      box.classList.add("muted");
      box.textContent = e.message || "AI не ответил";
    }
    toast(e.message || "AI не ответил", "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function bootstrapApp() {
  if (!(await ensureSession())) return;
  document.addEventListener("click", ensureNotificationAudio, { once: true });
  startNotificationPolling();
  refreshPageAiChrome();
  if (!location.hash) {
    location.hash = "#inbox";
    return;
  }
  await renderRoute();
  refreshPageAiChrome();
}

bootstrapApp();

function partnersCanManage() {
  const role = currentUser?.role;
  return ["admin", "management", "head"].includes(role) || currentUser?.department?.code === "procurement";
}

function partnerOptionLabel(p) {
  if (!p) return "—";
  return p.name + (p.bin_code ? (" · БИН " + p.bin_code) : "");
}

async function loadPartnerOptions(q = "") {
  const qs = q ? ("?q=" + encodeURIComponent(q)) : "";
  const items = await api("/api/partners/options" + qs).catch(() => []);
  window._partnerOptions = items || [];
  return window._partnerOptions;
}

function partnerSelectOptions(selectedId = "", items = null) {
  const rows = items || window._partnerOptions || [];
  return '<option value="">— не выбран —</option>' + rows.map((p) => {
    const sel = p.id === selectedId ? " selected" : "";
    return '<option value="' + p.id + '"' + sel + ">" + esc(partnerOptionLabel(p)) + "</option>";
  }).join("");
}

function partnerCardHtml(p) {
  return (
    '<article class="card" style="padding:16px;cursor:pointer" onclick="navigate(\'#partner/' + p.id + '\')">' +
      '<div style="display:flex;justify-content:space-between;gap:12px;align-items:flex-start">' +
        "<div>" +
          '<h3 class="card-title" style="margin:0 0 6px">' + esc(p.name) + "</h3>" +
          '<div class="muted">' + esc(p.email || "—") + "</div>" +
          '<div class="muted">' + esc(p.phone || "—") + "</div>" +
          '<div class="muted">' + esc(p.bin_code ? ("БИН " + p.bin_code) : "БИН не указан") + "</div>" +
        "</div>" +
        '<span class="pill ' + (p.is_active ? "pill-ok" : "pill-muted") + '">' +
          (p.is_active ? "Активен" : "Неактивен") + "</span>" +
      "</div>" +
      (p.address ? ('<div class="muted" style="margin-top:8px">' + esc(p.address) + "</div>") : "") +
      '<div class="muted" style="margin-top:8px">Контактов: ' + ((p.contacts && p.contacts.length) || 0) +
        " · Договоров: " + ((p.contracts && p.contracts.length) || 0) + "</div>" +
    "</article>"
  );
}

function bomStatusToneClass(tone) {
  return `bom-cell bom-cell-${tone || "empty"}`;
}

function bomCanEdit(data) {
  return !!(data?.can_edit ?? canAccessBom());
}

function bomAccessDeniedHtml() {
  return `<div class="card"><h3>Нет доступа</h3>
    <p class="muted">Комплектация доступна руководству, project manager и отделам, которым выдали доступ к столбцам.</p>
    <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#inbox')">На дашборд</button></div>`;
}

function bomStatusCellHtml(cell, supplierId, lotId, canEdit, lotLabel) {
  const main = cell?.status_text || cell?.note || "";
  const note = cell?.status_text && cell?.note ? cell.note : "";
  const tone = cell?.tone || (main ? "other" : "empty");
  const fill = cell?.fill || "";
  const toneClass = fill
    ? "bom-cell bom-cell-has-fill"
    : bomStatusToneClass(tone);
  const body = main
    ? `<span class="bom-cell-main">${esc(main)}</span>${note ? `<span class="bom-cell-note">${esc(note)}</span>` : ""}`
    : `<span class="bom-cell-placeholder">+ статус</span>`;
  const styleAttr = fill ? ` style="background:${esc(fill)}"` : "";
  if (!canEdit) {
    return `<td class="${toneClass}" title="${esc(note || main)}"${styleAttr}>${body}</td>`;
  }
  return `<td class="${toneClass} bom-cell-editable" role="button" tabindex="0"
    title="Клик — изменить статус / цвет"
    data-bom-status-cell="1"
    data-supplier="${esc(supplierId)}"
    data-lot="${esc(lotId)}"
    data-status="${esc(cell?.status_text || "")}"
    data-note="${esc(cell?.note || "")}"
    data-label="${esc(lotLabel || "")}"
    data-fill="${esc(fill)}"${styleAttr}>
    <span class="bom-cell-body">${body}</span>
    <span class="bom-cell-edit-hint" aria-hidden="true">✎</span>
  </td>`;
}

function bomOpenStatusFromEl(el) {
  if (!el) return;
  editBomStatus(
    el.getAttribute("data-supplier") || "",
    el.getAttribute("data-lot") || "",
    el.getAttribute("data-status") || "",
    el.getAttribute("data-note") || "",
    el.getAttribute("data-label") || "",
    el.getAttribute("data-fill") || ""
  );
}

const BOM_COLOR_PALETTE = [
  { hex: "", title: "Без заливки" },
  { hex: "#FFF2CC", title: "Жёлтый" },
  { hex: "#FCE4D6", title: "Оранжевый" },
  { hex: "#FFC7CE", title: "Розовый" },
  { hex: "#E2EFDA", title: "Зелёный" },
  { hex: "#DDEBF7", title: "Голубой" },
  { hex: "#BDD7EE", title: "Синий" },
  { hex: "#E4DFEC", title: "Фиолетовый" },
  { hex: "#F2F2F2", title: "Серый" },
];

async function editBomStatus(supplierId, lotId, currentStatus, currentNote, lotLabel, currentFill) {
  const title = lotLabel ? `Статус · ${lotLabel}` : "Статус закупки";
  const presets = [
    "APP 1 (100%)",
    "APP 2 (100%)",
    "PO (100%)",
    "KP135",
    "На СВХ",
    "В работе",
  ];
  const fill = currentFill || "";
  openModal(
    title,
    `<div class="form-stack">
      <div class="bom-status-presets">
        ${presets.map((p) =>
          `<button type="button" class="bom-status-preset" data-bom-preset="${esc(p)}">${esc(p)}</button>`
        ).join("")}
        <button type="button" class="bom-status-preset bom-status-preset-clear" data-bom-preset-clear="1">Очистить текст</button>
      </div>
      <label class="field"><span>Статус</span>
        <input id="bomStatusText" class="input" value="${esc(currentStatus || "")}" placeholder="APP 1 (100%) / PO / KP135 / На СВХ" autofocus />
      </label>
      <label class="field"><span>Заметка</span>
        <input id="bomStatusNote" class="input" value="${esc(currentNote || "")}" placeholder="Необязательно" />
      </label>
      <div class="field">
        <span>Цвет ячейки (как в Excel)</span>
        <input type="hidden" id="bomStatusFill" value="${esc(fill)}" />
        <div class="bom-status-colors">
          ${BOM_COLOR_PALETTE.map((p) =>
            `<button type="button" class="bom-fb-swatch${p.hex ? "" : " bom-fb-swatch-clear"}${fill === p.hex ? " is-selected" : ""}" data-bom-fill="${esc(p.hex)}" title="${esc(p.title)}" style="${p.hex ? `background:${esc(p.hex)}` : ""}"></button>`
          ).join("")}
        </div>
      </div>
      <div class="bom-status-apply-row">
        <button type="button" class="btn btn-secondary btn-sm" onclick="saveBomStatus('${supplierId}','${lotId}','cell')">Сохранить ячейку</button>
        <button type="button" class="btn btn-secondary btn-sm" onclick="saveBomStatus('${supplierId}','${lotId}','row')">Цвет на всю строку</button>
        <button type="button" class="btn btn-secondary btn-sm" onclick="saveBomStatus('${supplierId}','${lotId}','col')">Цвет на весь столбец</button>
      </div>
      <p class="field-hint">«Строка/столбец» меняют только цвет у других ячеек; текст статуса — только в этой.</p>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveBomStatus('${supplierId}','${lotId}','cell')">Сохранить</button>`
  );
  setTimeout(() => document.getElementById("bomStatusText")?.focus(), 0);
}

async function saveBomStatus(supplierId, lotId, scope) {
  const status_text = document.getElementById("bomStatusText")?.value || "";
  const note = document.getElementById("bomStatusNote")?.value || "";
  const fill = document.getElementById("bomStatusFill")?.value || "";
  const mode = scope || "cell";
  try {
    await api(`/api/bom/cells/${supplierId}/${lotId}`, {
      method: "PUT",
      body: JSON.stringify({ status_text, note, fill }),
    });
    if (mode === "row" || mode === "col") {
      const lots = window._bomLots || [];
      const suppliers = window._bomMatrixSuppliers || [];
      const cells = window._bomMatrixCells || {};
      if (mode === "col") {
        for (const s of suppliers) {
          if (s.id === supplierId) continue;
          const cur = cells[`${s.id}:${lotId}`] || {};
          await api(`/api/bom/cells/${s.id}/${lotId}`, {
            method: "PUT",
            body: JSON.stringify({
              status_text: cur.status_text || "",
              note: cur.note || "",
              fill,
            }),
          });
        }
      } else {
        for (const l of lots) {
          if (l.id === lotId) continue;
          if (l.can_edit_values === false) continue;
          const cur = cells[`${supplierId}:${l.id}`] || {};
          await api(`/api/bom/cells/${supplierId}/${l.id}`, {
            method: "PUT",
            body: JSON.stringify({
              status_text: cur.status_text || "",
              note: cur.note || "",
              fill,
            }),
          });
        }
      }
    }
    closeModal();
    toast(mode === "cell" ? "Статус сохранён" : "Цвет применён", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось сохранить", "error");
  }
}

async function importBomMvp() {
  if (!await confirmModal("Перезаписать комплектацию данными из Excel (MBD, AUTOTECHNIK, ROLETEKNIK)? Ручные правки по этим данным будут потеряны.", "Импорт Excel", true)) return;
  try {
    const res = await api("/api/bom/import-mvp", { method: "POST", body: "{}" });
    toast(`Импорт: ${res.suppliers} поставщика, ${res.lines} позиций, ${res.lots} партий`, "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось импортировать", "error");
  }
}

async function openBomLotModal(lot, insertOpts) {
  if (!state.departments.length) {
    try { state.departments = await api("/api/departments"); } catch (_e) { state.departments = []; }
  }
  const lots = window._bomLots || [];
  const insert = insertOpts && typeof insertOpts === "object" ? insertOpts : null;
  window._bomLotInsert = lot ? null : insert;
  const defaultIsPosition = insert?.defaultIsPosition !== undefined
    ? !!insert.defaultIsPosition
    : lot?.is_position !== false;
  const selectedEditDepts = new Set(lot?.edit_department_ids || []);
  const selectedViewDepts = new Set(lot?.view_department_ids || []);
  const baseOpts = [`<option value="">— нет —</option>`]
    .concat(lots.filter((l) => !lot || l.id !== lot.id).map((l) =>
      `<option value="${l.id}"${lot?.base_lot_id === l.id ? " selected" : ""}>${esc(l.short_label)}</option>`
    )).join("");
  const deptChecks = (cls, selected) => (state.departments || []).map((d) => `
    <label class="bom-dept-check">
      <input type="checkbox" class="${cls}" value="${d.id}"${selected.has(d.id) ? " checked" : ""} />
      ${esc(d.name)}
    </label>`).join("") || `<span class="muted">Отделы не заведены</span>`;
  const insertHint = !lot && (insert?.insertBeforeLotId || insert?.insertAfterLotId)
    ? `<p class="field-hint">Столбец будет вставлен ${insert.insertBeforeLotId ? "слева от выбранного" : "справа от выбранного"} — TOTAL QUANTITY пересоберётся автоматически.</p>`
    : "";
  const insertHiddens = !lot && (insert?.insertBeforeLotId || insert?.insertAfterLotId)
    ? `${insert.insertBeforeLotId ? `<input type="hidden" id="bomLotInsertBefore" value="${esc(insert.insertBeforeLotId)}" />` : ""}
       ${insert.insertAfterLotId ? `<input type="hidden" id="bomLotInsertAfter" value="${esc(insert.insertAfterLotId)}" />` : ""}
       <input type="hidden" id="bomLotIsPositionFixed" value="${defaultIsPosition ? "1" : "0"}" />`
    : "";
  openModal(
    lot ? "Столбец комплектации" : (insert?.insertBeforeLotId || insert?.insertAfterLotId ? "Вставить столбец" : "Новый столбец"),
    `<div class="form-stack">
      ${insertHint}
      ${insertHiddens}
      <label class="field"><span>Название (как угодно)</span><input id="bomLotLabel" class="input" value="${esc(lot?.label || "")}" placeholder="KP135 (50) BARYS 8X8" required /></label>
      <label class="field"><span>Тип столбца</span>
        <select id="bomLotIsPosition" class="select"${insert?.insertBeforeLotId || insert?.insertAfterLotId ? " disabled" : ""}>
          <option value="1"${defaultIsPosition ? " selected" : ""}>Позиция — входит в TOTAL QUANTITY</option>
          <option value="0"${!defaultIsPosition ? " selected" : ""}>Обычный — не суммируется</option>
        </select>
      </label>
      <div class="grid-2">
        <label class="field"><span>Код / заказ</span><input id="bomLotCode" class="input" value="${esc(lot?.code || "")}" placeholder="WT/26-020 или KP135" /></label>
        <label class="field"><span>Платформа</span><input id="bomLotPlatform" class="input" value="${esc(lot?.platform || "")}" placeholder="ARLAN / BARYS 8X8" /></label>
      </div>
      <div class="grid-2">
        <label class="field"><span>Число KIT / qty</span><input id="bomLotKits" class="input" type="number" min="0" value="${lot?.kits_qty ?? 0}" /></label>
        <label class="field"><span>Резерв</span>
          <select id="bomLotReserve" class="select"><option value="0"${lot?.is_reserve ? "" : " selected"}>Нет</option><option value="1"${lot?.is_reserve ? " selected" : ""}>Да</option></select>
        </label>
      </div>
      <label class="field"><span>Автоформула значений</span>
        <select id="bomLotCalc" class="select">
          <option value="manual"${(lot?.calc_mode || "manual") === "manual" ? " selected" : ""}>Вручную</option>
          <option value="scale"${lot?.calc_mode === "scale" ? " selected" : ""}>Масштаб от базы (× kits/base kits)</option>
          <option value="reserve"${lot?.calc_mode === "reserve" ? " selected" : ""}>Резерв = база × коэффициент</option>
        </select>
      </label>
      <label class="field"><span>Базовый столбец</span><select id="bomLotBase" class="select">${baseOpts}</select></label>
      <label class="field"><span>Коэф. резерва</span><input id="bomLotRatio" class="input" type="number" step="0.01" min="0" value="${lot?.reserve_ratio ?? ""}" placeholder="0.5 = половина базы" /></label>
      <div class="field">
        <span>Кто видит этот столбец</span>
        <div class="bom-dept-checks">${deptChecks("bomLotViewDept", selectedViewDepts)}</div>
        <p class="field-hint">Ничего не выбрано — столбец видят все с доступом к комплектации. Руководство / PM видят всегда. Отделу с правом «видеть» появляется пункт «Комплектация» в меню.</p>
      </div>
      <div class="field">
        <span>Кто может редактировать значения</span>
        <div class="bom-dept-checks">${deptChecks("bomLotEditDept", selectedEditDepts)}</div>
        <p class="field-hint">Ничего не выбрано — править может любой, кто видит столбец. Если список задан — только эти отделы (и они автоматически видят столбец). Руководство всегда может править.</p>
      </div>
      <p class="field-hint">Позиции складываются в TOTAL QUANTITY; TOTAL = TOTAL QUANTITY × PRICE. Обычные столбцы хранят данные отдельно и в сумму не входят.</p>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     ${lot ? `<button type="button" class="btn btn-danger" onclick="deleteBomLot('${lot.id}')">Удалить</button>` : ""}
     <button type="button" class="btn btn-primary" onclick="saveBomLot(${lot ? `'${lot.id}'` : "null"})">Сохранить</button>`
  );
}

async function saveBomLot(lotId) {
  const editDepts = [...document.querySelectorAll(".bomLotEditDept:checked")].map((el) => el.value);
  const viewDepts = [...document.querySelectorAll(".bomLotViewDept:checked")].map((el) => el.value);
  const insert = !lotId ? window._bomLotInsert : null;
  const body = {
    label: document.getElementById("bomLotLabel")?.value.trim() || "",
    code: document.getElementById("bomLotCode")?.value.trim() || "",
    platform: document.getElementById("bomLotPlatform")?.value.trim() || "",
    kits_qty: Number(document.getElementById("bomLotKits")?.value || 0),
    is_reserve: document.getElementById("bomLotReserve")?.value === "1",
    is_position: (document.getElementById("bomLotIsPositionFixed")?.value
      ?? document.getElementById("bomLotIsPosition")?.value) !== "0",
    calc_mode: document.getElementById("bomLotCalc")?.value || "manual",
    base_lot_id: document.getElementById("bomLotBase")?.value || null,
    reserve_ratio: document.getElementById("bomLotRatio")?.value === "" ? null : Number(document.getElementById("bomLotRatio")?.value),
    edit_department_ids: editDepts,
    view_department_ids: viewDepts,
  };
  if (insert?.insertBeforeLotId) body.insert_before_lot_id = insert.insertBeforeLotId;
  if (insert?.insertAfterLotId) body.insert_after_lot_id = insert.insertAfterLotId;
  const beforeEl = document.getElementById("bomLotInsertBefore")?.value;
  const afterEl = document.getElementById("bomLotInsertAfter")?.value;
  if (!lotId && beforeEl) body.insert_before_lot_id = beforeEl;
  if (!lotId && afterEl) body.insert_after_lot_id = afterEl;

  // Явный sort_order — чтобы вставка работала даже на старом API без insert_* полей
  const placeBefore = body.insert_before_lot_id || null;
  const placeAfter = body.insert_after_lot_id || null;
  if (!lotId && (placeBefore || placeAfter)) {
    const anchorId = placeBefore || placeAfter;
    const anchor = (window._bomLots || []).find((l) => l.id === anchorId);
    if (anchor) {
      body.sort_order = placeBefore
        ? Number(anchor.sort_order || 0)
        : Number(anchor.sort_order || 0) + 1;
    }
  }

  if (!body.label) return toast("Укажите название", "error");
  try {
    if (!lotId && window._bomSupplierId) {
      try { await bomSaveSheet(true); } catch (_e) { /* ignore — столбец важнее */ }
    }
    if (lotId) {
      await api(`/api/bom/lots/${lotId}`, { method: "PATCH", body: JSON.stringify(body) });
    } else {
      const created = await api("/api/bom/lots", { method: "POST", body: JSON.stringify(body) });
      // На случай если сервер проигнорировал insert_*/sort_order — принудительно расставить порядок
      if (placeBefore || placeAfter) {
        await bomApplyLotInsertOrder(created.id, {
          insertBeforeLotId: placeBefore,
          insertAfterLotId: placeAfter,
          isPosition: body.is_position,
        });
      }
    }
    window._bomLotInsert = null;
    closeModal();
    toast("Столбец сохранён", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось сохранить", "error");
  }
}

/** Расставить sort_order после создания, чтобы столбец встал между соседями. */
async function bomApplyLotInsertOrder(newLotId, opts) {
  const wantPos = opts.isPosition !== false;
  const peers = (window._bomLots || [])
    .filter((l) => (l.is_position !== false) === wantPos && l.id !== newLotId)
    .sort((a, b) => (a.sort_order || 0) - (b.sort_order || 0));
  const ids = peers.map((l) => l.id);
  if (opts.insertBeforeLotId) {
    const i = ids.indexOf(opts.insertBeforeLotId);
    if (i >= 0) ids.splice(i, 0, newLotId);
    else ids.push(newLotId);
  } else if (opts.insertAfterLotId) {
    const i = ids.indexOf(opts.insertAfterLotId);
    if (i >= 0) ids.splice(i + 1, 0, newLotId);
    else ids.push(newLotId);
  } else {
    return;
  }
  // Одним запросом, если API есть; иначе по одному PATCH
  try {
    await api("/api/bom/lots/reorder", {
      method: "POST",
      body: JSON.stringify({ lot_ids: ids, is_position: wantPos }),
    });
    return;
  } catch (_e) {
    /* fallback ниже */
  }
  for (let i = 0; i < ids.length; i++) {
    await api(`/api/bom/lots/${ids[i]}`, {
      method: "PATCH",
      body: JSON.stringify({ sort_order: (i + 1) * 10 }),
    });
  }
}

/** Вставка столбца из шапки Excel-сетки (между D/E/… или перед TOTAL). */
async function bomInsertColumnFromSheet(opts) {
  const o = opts || {};
  if (!o.insertBeforeLotId && !o.insertAfterLotId) {
    return openBomLotModal(null);
  }
  if (window._bomSupplierId) {
    try { await bomSaveSheet(true); } catch (_e) { /* ignore */ }
  }
  return openBomLotModal(null, {
    insertBeforeLotId: o.insertBeforeLotId || null,
    insertAfterLotId: o.insertAfterLotId || null,
    defaultIsPosition: o.defaultIsPosition !== false,
  });
}

async function deleteBomLot(lotId) {
  if (!await confirmModal("Удалить столбец вместе с количествами и статусами?", "Удаление", true)) return;
  try {
    if (window._bomSupplierId) {
      try { await bomSaveSheet(true); } catch (_e) { /* ignore */ }
    }
    await api(`/api/bom/lots/${lotId}`, { method: "DELETE" });
    closeModal();
    toast("Столбец удалён", "info");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось удалить", "error");
  }
}

async function recalcBomLot(lotId, force) {
  try {
    const res = await api("/api/bom/recalc", {
      method: "POST",
      body: JSON.stringify({ lot_id: lotId || null, force: !!force }),
    });
    if (lotId) toast(`Пересчёт: ${res.updated} ячеек, пропущено ручных: ${res.skipped}`, "success");
    else toast("Формулы пересчитаны", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось пересчитать", "error");
  }
}

async function addBomSupplier() {
  openModal(
    "Новый поставщик",
    `<div class="form-stack">
      <label class="field"><span>Название</span><input id="bomSupName" class="input" placeholder="NAVEA" required /></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveBomSupplier()">Создать</button>`
  );
}

async function saveBomSupplier() {
  const name = document.getElementById("bomSupName")?.value.trim() || "";
  if (!name) return toast("Укажите название", "error");
  try {
    const s = await api("/api/bom/suppliers", { method: "POST", body: JSON.stringify({ name }) });
    closeModal();
    toast("Поставщик добавлен", "success");
    navigate(`#bom/supplier/${s.id}`);
  } catch (e) {
    toast(e.message || "Не удалось создать", "error");
  }
}

async function renderBomMatrix() {
  document.getElementById("pageTitle").textContent = "Комплектация";
  document.getElementById("headerActions").innerHTML = "";
  if (!canAccessBom()) {
    document.getElementById("pageContent").innerHTML = bomAccessDeniedHtml();
    return;
  }
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка матрицы…</p></div>`;
  try {
    const data = await api("/api/bom/matrix");
    window._bomLots = data.lots || [];
    window._bomMatrixSuppliers = data.suppliers || [];
    window._bomMatrixCells = data.cells || {};
    const canEdit = bomCanEdit(data);
    document.getElementById("headerActions").innerHTML = `
      ${canEdit ? `<button type="button" class="btn btn-primary btn-sm" onclick="openBomLotModal(null)">+ Столбец</button>
        <button type="button" class="btn btn-secondary btn-sm" onclick="addBomSupplier()">+ Поставщик</button>` : ""}
      ${canEdit ? `<button type="button" class="btn btn-secondary btn-sm" onclick="importBomMvp()">Excel</button>` : ""}`;
    if (data.needs_import || !(data.suppliers || []).length) {
      document.getElementById("pageContent").innerHTML = `
        <div class="page-head"><div>
          <h1 class="page-title">Комплектация</h1>
          <p class="page-subtitle muted">Сводка закупок по поставщикам и партиям (KIT)</p>
        </div></div>
        <div class="card bom-empty">
          <h3>Данные ещё не загружены</h3>
          <p class="muted">Импортируйте Excel или добавьте поставщика вручную.</p>
          <div class="flex-gap">
            ${canEdit ? `<button type="button" class="btn btn-primary" onclick="importBomMvp()">Импортировать из Excel</button>` : ""}
            ${canEdit ? `<button type="button" class="btn btn-secondary" onclick="addBomSupplier()">+ Поставщик</button>` : ""}
          </div>
        </div>`;
      return;
    }
    const lots = data.lots || [];
    const suppliers = data.suppliers || [];
    const cells = data.cells || {};
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head bom-page-head">
        <div>
          <h1 class="page-title">Комплектация</h1>
          <p class="page-subtitle muted">Клик по цветной ячейке — изменить статус. ✎ в шапке — настройки столбца. Поставщик — открыть спецификацию.</p>
        </div>
        <div class="bom-legend">
          <span class="bom-pill bom-cell-app">APP</span>
          <span class="bom-pill bom-cell-po">PO</span>
          <span class="bom-pill bom-cell-kp">КП</span>
          <span class="bom-pill bom-cell-svh">СВХ</span>
        </div>
      </div>
      <div class="card bom-matrix-card">
        <div class="bom-matrix-scroll">
          <table class="bom-matrix-table">
            <thead>
              <tr>
                <th class="bom-sticky-col">Поставщик</th>
                <th class="bom-meta-col">Позиций</th>
                ${lots.map((l) => `<th title="${esc(l.label)}">
                  <div class="bom-lot-head">${esc(l.short_label)}</div>
                  ${l.is_position !== false ? `<span class="bom-lot-tag bom-lot-tag-pos">поз.</span>` : `<span class="bom-lot-tag">обычн.</span>`}
                  ${l.is_reserve ? `<span class="bom-lot-tag">reserve</span>` : ""}
                  ${l.calc_mode && l.calc_mode !== "manual" ? `<span class="bom-lot-tag">ƒ ${esc(l.calc_mode)}</span>` : ""}
                  ${(l.view_department_ids || []).length || (l.edit_department_ids || []).length
                    ? `<span class="bom-lot-tag" title="Ограничен по отделам (просмотр/редактирование)">🔒</span>` : ""}
                  ${canEdit ? `<button type="button" class="btn btn-link btn-sm" onclick="openBomLotModal(window._bomLots.find(x=>x.id==='${l.id}'))">✎</button>` : ""}
                </th>`).join("")}
              </tr>
            </thead>
            <tbody>
              ${suppliers.map((s) => `
                <tr>
                  <th class="bom-sticky-col">
                    <button type="button" class="bom-supplier-link" onclick="navigate('#bom/supplier/${s.id}')">${esc(s.name)}</button>
                    ${s.partner_id
                      ? `<button type="button" class="btn btn-link btn-sm bom-partner-link" onclick="navigate('#partner/${s.partner_id}')">Карточка партнёра →</button>`
                      : ""}
                  </th>
                  <td class="bom-meta-col">${s.lines_count || 0}</td>
                  ${lots.map((l) => bomStatusCellHtml(
                    cells[`${s.id}:${l.id}`],
                    s.id,
                    l.id,
                    !!l.can_edit_values,
                    l.short_label || l.label
                  )).join("")}
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>
      <p class="muted bom-footnote">TOTAL QUANTITY = сумма столбцов-позиций. Обычные столбцы в формулу не входят. Права на ячейки задаются в карточке столбца.</p>`;
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="renderRoute()">Повторить</button></div>`;
  }
}

function bomFmtNum(n, digits = 2) {
  if (n == null || n === "") return "—";
  const v = Number(n);
  if (Number.isNaN(v)) return "—";
  return Number.isInteger(v) ? String(v) : v.toLocaleString("ru", { maximumFractionDigits: digits });
}

function bomQtyCell(line, lot, canEditBom) {
  const qty = line.qtys?.[lot.id];
  const manual = !!(line.qty_manual?.[lot.id]);
  const empty = qty == null || qty === "" || Number(qty) === 0;
  const text = empty ? "—" : bomFmtNum(qty);
  const canEdit = !!(canEditBom && (lot.can_edit_values !== false));
  const locked = canEditBom && lot.can_edit_values === false;
  const cls = `bom-qty${empty ? " bom-qty-empty" : ""}${manual ? " bom-qty-manual" : " bom-qty-formula"}${canEdit ? " bom-qty-editable" : ""}${lot.is_position === false ? " bom-qty-nonpos" : ""}${locked ? " bom-qty-locked" : ""}`;
  if (!canEdit) {
    return `<td class="${cls}" title="${locked ? "Нет права отдела на этот столбец" : (lot.is_position === false ? "Обычный столбец" : "")}">${text}</td>`;
  }
  return `<td class="${cls}" title="${manual ? "Ручное значение" : "По формуле / пусто"} · клик — изменить"
    onclick="editBomQty('${line.id}','${lot.id}',${JSON.stringify(empty ? "" : String(qty))})">${text}</td>`;
}

function bomPriceCell(line, canEdit) {
  const price = line.unit_price;
  const text = bomFmtNum(price, 4);
  if (!canEdit) return `<td class="bom-qty bom-price-cell">${text}</td>`;
  return `<td class="bom-qty bom-price-cell bom-qty-editable" title="Клик — цена"
    onclick="editBomPrice('${line.id}',${JSON.stringify(price == null ? "" : String(price))})">${text}</td>`;
}

async function editBomQty(lineId, lotId, current) {
  openModal(
    "Количество",
    `<div class="form-stack">
      <label class="field"><span>Значение</span><input id="bomQtyVal" class="input" type="number" step="any" value="${esc(current || "")}" /></label>
      <label class="field"><span><input type="checkbox" id="bomQtyManual" checked /> Считать ручной правкой (не перезаписывать формулой)</span></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveBomQty('${lineId}','${lotId}')">Сохранить</button>`
  );
}

async function saveBomQty(lineId, lotId) {
  const raw = document.getElementById("bomQtyVal")?.value ?? "";
  const manual = !!document.getElementById("bomQtyManual")?.checked;
  try {
    await api(`/api/bom/lines/${lineId}/qtys/${lotId}`, {
      method: "PUT",
      body: JSON.stringify({ qty: raw === "" ? 0 : Number(raw), manual }),
    });
    closeModal();
    toast("Сохранено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function editBomPrice(lineId, current) {
  openModal(
    "PRICE",
    `<div class="form-stack">
      <label class="field"><span>Цена за единицу</span><input id="bomPriceVal" class="input" type="number" step="any" value="${esc(current || "")}" /></label>
      <p class="field-hint">TOTAL = TOTAL QUANTITY × PRICE</p>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveBomPrice('${lineId}')">Сохранить</button>`
  );
}

async function saveBomPrice(lineId) {
  const raw = document.getElementById("bomPriceVal")?.value ?? "";
  try {
    await api(`/api/bom/lines/${lineId}`, {
      method: "PATCH",
      body: JSON.stringify({ unit_price: raw === "" ? null : Number(raw) }),
    });
    closeModal();
    toast("Цена сохранена", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function openBomLineModal(supplierId, line) {
  openModal(
    line ? "Изменить позицию" : "Новая позиция",
    `<div class="form-stack">
      <label class="field"><span>Описание</span><input id="bomLineDesc" class="input" value="${esc(line?.description || "")}" required /></label>
      <div class="grid-2">
        <label class="field"><span>Part No</span><input id="bomLinePn" class="input" value="${esc(line?.part_number || "")}" /></label>
        <label class="field"><span>Supplier PN</span><input id="bomLineSpn" class="input" value="${esc(line?.supplier_part_number || "")}" /></label>
      </div>
      <div class="grid-2">
        <label class="field"><span>Cost code</span><input id="bomLineCost" class="input" value="${esc(line?.cost_code || "")}" /></label>
        <label class="field"><span>MOQ</span><input id="bomLineMoq" class="input" type="number" step="any" value="${line?.moq ?? ""}" /></label>
      </div>
      <label class="field"><span>PRICE</span><input id="bomLinePrice" class="input" type="number" step="any" value="${line?.unit_price ?? ""}" /></label>
      <label class="field"><span>Комментарий</span><input id="bomLineComments" class="input" value="${esc(line?.comments || "")}" /></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     ${line ? `<button type="button" class="btn btn-danger" onclick="deleteBomLine('${line.id}')">Удалить</button>` : ""}
     <button type="button" class="btn btn-primary" onclick="saveBomLine('${supplierId}',${line ? `'${line.id}'` : "null"})">Сохранить</button>`
  );
}

async function saveBomLine(supplierId, lineId) {
  const body = {
    description: document.getElementById("bomLineDesc")?.value.trim() || "",
    part_number: document.getElementById("bomLinePn")?.value.trim() || "",
    supplier_part_number: document.getElementById("bomLineSpn")?.value.trim() || "",
    cost_code: document.getElementById("bomLineCost")?.value.trim() || "",
    moq: document.getElementById("bomLineMoq")?.value === "" ? null : Number(document.getElementById("bomLineMoq")?.value),
    unit_price: document.getElementById("bomLinePrice")?.value === "" ? null : Number(document.getElementById("bomLinePrice")?.value),
    comments: document.getElementById("bomLineComments")?.value.trim() || "",
  };
  if (!body.description) return toast("Укажите описание", "error");
  try {
    if (lineId) await api(`/api/bom/lines/${lineId}`, { method: "PATCH", body: JSON.stringify(body) });
    else await api(`/api/bom/suppliers/${supplierId}/lines`, { method: "POST", body: JSON.stringify(body) });
    closeModal();
    toast("Позиция сохранена", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function deleteBomLine(lineId) {
  if (!await confirmModal("Удалить позицию?", "Удаление", true)) return;
  try {
    await api(`/api/bom/lines/${lineId}`, { method: "DELETE" });
    closeModal();
    toast("Удалено", "info");
    renderRoute();
  } catch (e) {
    toast(e.message || "Ошибка", "error");
  }
}

async function renderBomSupplier(supplierId) {
  document.getElementById("pageTitle").textContent = "Поставщик";
  document.getElementById("headerActions").innerHTML =
    `<button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#bom')">← К матрице</button>`;
  if (!canAccessBom()) {
    document.getElementById("pageContent").innerHTML = bomAccessDeniedHtml();
    return;
  }
  if (window._bomSheetEngine?.destroy) {
    try { window._bomSheetEngine.destroy(); } catch (_e) { /* ignore */ }
  }
  if (window.WireTechBomSheet?.destroy) {
    try { await window.WireTechBomSheet.destroy(); } catch (_e) { /* ignore */ }
  }
  window._bomSheetEngine = null;
  document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">Загрузка Excel-сетки…</p></div>`;
  try {
    const data = await api(`/api/bom/suppliers/${supplierId}`);
    let sheet;
    try {
      sheet = await api(`/api/bom/suppliers/${supplierId}/sheet`);
    } catch (sheetErr) {
      throw new Error(
        `Не удалось загрузить сетку: ${sheetErr.message || sheetErr}. Обновите страницу (Ctrl+F5); если снова ошибка — перезапустите веб-службу WireFlow.`
      );
    }
    window._bomLots = data.lots || sheet.lots || [];
    window._bomLines = data.lines || [];
    window._bomSheet = sheet;
    window._bomSupplierId = supplierId;
    const s = data.supplier;
    const lots = data.lots || [];
    const statuses = data.statuses || {};
    const canManage = bomCanEdit(data) || !!sheet.can_edit;
    const canEditCells = !!(sheet.can_edit_cells || canManage || (lots || []).some((l) => l.can_edit_values));
    const lastBy = sheet.last_saved_by ? esc(sheet.last_saved_by) : "";
    const lastAt = bomFormatSheetTime(sheet.last_saved_at);
    document.getElementById("pageTitle").textContent = s.name;
    document.getElementById("headerActions").innerHTML = `
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#bom')">← К матрице</button>
      <button type="button" class="btn btn-secondary btn-sm" onclick="bomExportSheet('${s.id}')">⬇ Excel</button>
      <button type="button" class="btn btn-secondary btn-sm" onclick="bomToggleHistoryPanel()">История</button>
      ${canEditCells ? `<button type="button" class="btn btn-secondary btn-sm" id="bomUndoBtn" onclick="bomSheetUndo()" disabled>↶ Отмена</button>
        <button type="button" class="btn btn-secondary btn-sm" id="bomRedoBtn" onclick="bomSheetRedo()" disabled>↷</button>
        <button type="button" class="btn btn-primary btn-sm" onclick="bomSaveSheet(true)">Сохранить</button>` : ""}
      <span id="bomSheetSaveState" class="bom-sheet-save-state muted">${lastBy ? `Сохранил ${lastBy}${lastAt ? " · " + lastAt : ""}` : "Готово к работе"}</span>`;
    document.getElementById("pageContent").innerHTML = `
      <div class="page-head bom-page-head">
        <div>
          <button type="button" class="btn btn-link bom-back" onclick="navigate('#bom')">← Комплектация</button>
          <h1 class="page-title">${esc(s.name)}</h1>
          <p class="page-subtitle muted">Общий Excel без диска: автосохранение, Ctrl+Z, история «кто что менял», выгрузка в .xlsx</p>
        </div>
        <div class="bom-supplier-actions">
          ${s.partner_id
            ? `<button type="button" class="btn btn-primary btn-sm" onclick="navigate('#partner/${s.partner_id}')">Открыть партнёра</button>`
            : `<span class="muted">Партнёр не привязан</span>`}
        </div>
      </div>
      <div class="card bom-sheet-toolbar">
        <div class="bom-sheet-toolbar-row">
          ${canManage ? `<button type="button" class="btn btn-secondary btn-sm" onclick="openBomLotModal(null)">+ Столбец</button>
            <button type="button" class="btn btn-secondary btn-sm" onclick="bomRebuildTotals('${s.id}')">ƒ Пересобрать TOTAL</button>` : ""}
          <button type="button" class="btn btn-secondary btn-sm" onclick="bomExportSheet('${s.id}')">⬇ Скачать Excel</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="bomToggleHistoryPanel(true)">⏱ История правок</button>
          <label class="bom-sheet-toggle"><input type="checkbox" id="bomHideNonPos" onchange="bomApplyLotFilter()" /> Скрыть обычные</label>
        </div>
        <div class="bom-project-filter">
          <div class="bom-project-filter-head">
            <strong>Проекты (столбцы)</strong>
            <span class="muted">нажмите — фильтр · ✎ — настройки · Ctrl/⌘+клик — несколько</span>
          </div>
          <div class="bom-sheet-col-chips" id="bomLotFilterChips">
            <button type="button" class="bom-col-chip bom-col-chip-all is-active" data-bom-lot-all="1" onclick="bomClearLotFilter()">Все</button>
            ${(sheet.columns || []).filter((c) => c.kind === "lot").map((c) => {
              return `<button type="button" class="bom-col-chip${c.is_position ? " bom-col-chip-pos" : ""}${c.can_edit ? "" : " bom-col-chip-locked"}"
                data-bom-lot-id="${esc(c.lot_id)}"
                onclick="bomToggleLotFilter('${c.lot_id}', event)"
                title="${esc(c.label)}">
                ${esc(c.short_label || c.label)}${c.is_position ? "" : " · обычн."}${c.can_edit ? "" : " · 🔒"}
                ${canManage ? `<span class="bom-col-chip-edit" title="Настройки столбца" onclick="event.stopPropagation(); openBomLotModal(window._bomLots.find(x=>x.id==='${c.lot_id}'))">✎</span>` : ""}
              </button>`;
            }).join("") || `<span class="muted">Столбцов пока нет</span>`}
          </div>
          <div id="bomLotFilterSums" class="bom-lot-filter-sums muted">Суммы появятся после выбора проектов</div>
        </div>
      </div>
      <div class="bom-sheet-layout">
      <div class="bom-sheet-main">
      ${lots.length ? `
      <div class="card bom-status-strip">
        <h3 class="card-title">Статусы по столбцам</h3>
        <div class="bom-status-chips">
          ${lots.map((l) => {
            const st = statuses[l.id] || {};
            const text = st.status_text || st.note || "+ статус";
            const cellEdit = !!l.can_edit_values;
            const chipTone = st.fill ? "bom-cell bom-cell-has-fill" : bomStatusToneClass(st.tone);
            return `<button type="button" class="bom-status-chip ${chipTone}"
              ${cellEdit ? `data-bom-status-cell="1" data-supplier="${esc(s.id)}" data-lot="${esc(l.id)}" data-status="${esc(st.status_text || "")}" data-note="${esc(st.note || "")}" data-label="${esc(l.short_label || l.label || "")}" data-fill="${esc(st.fill || "")}"` : "disabled"}
              ${st.fill ? `style="background:${esc(st.fill)}"` : ""}>
              <div class="bom-status-chip-lot">${esc(l.short_label)}${l.is_position === false ? " · обычн." : ""}${cellEdit ? " · ✎" : ""}</div>
              <div class="bom-status-chip-val">${esc(text)}</div>
            </button>`;
          }).join("")}
        </div>
      </div>` : ""}
      <div class="card bom-sheet-card">
        <div id="bomSheetHost" class="bom-sheet-host"></div>
      </div>
      </div>
      <aside id="bomHistoryPanel" class="card bom-history-panel hidden">
        <div class="bom-history-head">
          <h3 class="card-title">История правок</h3>
          <button type="button" class="btn btn-link btn-sm" onclick="bomToggleHistoryPanel(false)">Закрыть</button>
        </div>
        <p class="muted bom-history-lead">Кто менял сетку — видно всем.</p>
        <div id="bomHistoryList" class="bom-history-list"><p class="muted">Загрузка…</p></div>
      </aside>
      </div>`;

    const host = document.getElementById("bomSheetHost");
    const onDirty = (n) => {
      const el = document.getElementById("bomSheetSaveState");
      if (!el) return;
      if (n) {
        el.textContent = `Не сохранено · ${n} яч.`;
        el.classList.add("bom-sheet-dirty");
      } else {
        const sh = window._bomSheet || {};
        const by = sh.last_saved_by;
        const at = bomFormatSheetTime(sh.last_saved_at);
        el.textContent = by ? `Сохранил ${by}${at ? " · " + at : ""}` : "Сохранено";
        el.classList.remove("bom-sheet-dirty");
      }
    };
    const onSaveRequest = (force) => bomSaveSheet(!!force);
    const onUndoState = ({ undo, redo }) => {
      const u = document.getElementById("bomUndoBtn");
      const r = document.getElementById("bomRedoBtn");
      if (u) u.disabled = !undo;
      if (r) r.disabled = !redo;
    };

    let mounted = null;
    if (window.WireTechBomFallback?.mount) {
      mounted = await window.WireTechBomFallback.mount({
        container: host,
        sheet,
        onDirty,
        onSaveRequest,
        onUndoState,
        onInsertColumn: canManage ? (opts) => bomInsertColumnFromSheet(opts) : null,
        onDeleteColumn: canManage ? ({ lotId }) => deleteBomLot(lotId) : null,
      });
      window._bomSheetEngine = mounted;
    }
    // Univer CDN отключён: fallback даёт Ctrl+Z, историю и стабильный UX «как Excel»
    if (!mounted) {
      host.innerHTML = `<div class="card"><p class="muted">Не удалось инициализировать сетку</p></div>`;
    } else {
      window._bomLotFilter = new Set();
      bomApplyLotFilter();
    }
  } catch (e) {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p class="muted">${esc(e.message || "Ошибка")}</p>
      <button type="button" class="btn btn-secondary btn-sm" onclick="navigate('#bom')">← Назад</button></div>`;
  }
}

function bomFormatSheetTime(iso) {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleString("ru-RU", tzDateOpts({ day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }));
  } catch (_e) {
    return "";
  }
}

function bomLotFilterSet() {
  if (!(window._bomLotFilter instanceof Set)) window._bomLotFilter = new Set();
  return window._bomLotFilter;
}

function bomClearLotFilter() {
  bomLotFilterSet().clear();
  bomApplyLotFilter();
}

function bomToggleLotFilter(lotId, event) {
  if (!lotId) return;
  const set = bomLotFilterSet();
  const multi = !!(event && (event.ctrlKey || event.metaKey || event.shiftKey));
  if (!multi) {
    // single-select: if already only this one selected → clear (show all)
    if (set.size === 1 && set.has(lotId)) {
      set.clear();
    } else {
      set.clear();
      set.add(lotId);
    }
  } else if (set.has(lotId)) {
    set.delete(lotId);
  } else {
    set.add(lotId);
  }
  bomApplyLotFilter();
}

function bomApplyLotFilter() {
  const sheet = window._bomSheet || {};
  const cols = sheet.columns || [];
  const selected = bomLotFilterSet();
  const hideNonPos = !!document.getElementById("bomHideNonPos")?.checked;
  const lotCols = cols.filter((c) => c.kind === "lot");

  // Update chip active states
  document.querySelectorAll("#bomLotFilterChips .bom-col-chip[data-bom-lot-id]").forEach((el) => {
    const id = el.getAttribute("data-bom-lot-id");
    const meta = lotCols.find((c) => c.lot_id === id);
    el.classList.toggle("is-active", selected.size ? selected.has(id) : false);
    el.style.display = hideNonPos && meta && meta.is_position === false ? "none" : "";
  });
  const allBtn = document.querySelector("#bomLotFilterChips .bom-col-chip-all");
  if (allBtn) allBtn.classList.toggle("is-active", selected.size === 0);

  // Hide lot columns not in filter (and optionally non-position)
  const hidden = [];
  for (const c of lotCols) {
    const idx = Number(c.col_index);
    if (Number.isNaN(idx)) continue;
    if (hideNonPos && c.is_position === false) {
      hidden.push(idx);
      continue;
    }
    if (selected.size && !selected.has(c.lot_id)) {
      hidden.push(idx);
    }
  }
  const engine = window._bomSheetEngine;
  engine?.setHiddenCols?.(hidden);

  // Sums for visible/selected lot columns
  const sumEl = document.getElementById("bomLotFilterSums");
  if (!sumEl) return;
  if (!engine?.sumColumn) {
    sumEl.textContent = "";
    return;
  }
  const target = selected.size
    ? lotCols.filter((c) => selected.has(c.lot_id) && !(hideNonPos && c.is_position === false))
    : lotCols.filter((c) => c.is_position !== false && !(hideNonPos && c.is_position === false));
  if (!target.length) {
    sumEl.textContent = "Нет столбцов для сумм";
    return;
  }
  const parts = [];
  let grand = 0;
  for (const c of target) {
    const { total, count } = engine.sumColumn(Number(c.col_index), 1);
    grand += total;
    const label = c.short_label || c.label || c.lot_id;
    parts.push(`${label}: ${formatBomSum(total)}${count ? "" : " (пусто)"}`);
  }
  const scope = selected.size ? "выбранные" : "все позиции";
  sumEl.innerHTML = `<span class="bom-lot-sum-scope">Суммы (${scope}):</span> ${parts.map((p) => `<span class="bom-lot-sum-item">${esc(p)}</span>`).join(" · ")}`
    + (target.length > 1 ? ` · <strong>итого ${esc(formatBomSum(grand))}</strong>` : "");
}

function formatBomSum(n) {
  if (!Number.isFinite(n)) return "—";
  const t = Math.round(n * 1000) / 1000;
  return t.toLocaleString("ru-RU", { maximumFractionDigits: 3 });
}

function bomToggleNonPosColumns() {
  bomApplyLotFilter();
}

function bomSheetUndo() {
  window._bomSheetEngine?.undo?.();
}

function bomSheetRedo() {
  window._bomSheetEngine?.redo?.();
}

async function bomExportSheet(supplierId) {
  const id = supplierId || window._bomSupplierId;
  if (!id) return;
  try {
    await bomSaveSheet(true);
    const name = (window._bomSheet?.supplier_name || "bom").replace(/[^\w\-]+/g, "_");
    await downloadBlob(`/api/bom/suppliers/${id}/sheet/export.xlsx`, `${name}-komplektaciya.xlsx`);
    toast("Excel скачан", "success");
  } catch (e) {
    toast(e.message || "Ошибка экспорта", "error");
  }
}

async function bomToggleHistoryPanel(forceOpen) {
  const panel = document.getElementById("bomHistoryPanel");
  if (!panel) return;
  const open = forceOpen === true ? true : forceOpen === false ? false : panel.classList.contains("hidden");
  panel.classList.toggle("hidden", !open);
  if (open) await bomLoadHistory();
}

async function bomLoadHistory() {
  const list = document.getElementById("bomHistoryList");
  const id = window._bomSupplierId;
  if (!list || !id) return;
  list.innerHTML = `<p class="muted">Загрузка…</p>`;
  try {
    const data = await api(`/api/bom/suppliers/${id}/sheet/history?limit=40`);
    const items = data.items || [];
    if (!items.length) {
      list.innerHTML = `<p class="muted">Пока нет сохранений — начните править ячейки.</p>`;
      return;
    }
    list.innerHTML = items.map((it) => {
      const when = bomFormatSheetTime(it.created_at);
      const who = esc(it.actor_name || it.actor_login || "—");
      const sum = esc(it.summary || "");
      const canEdit = !!window._bomSheet?.can_edit;
      return `<div class="bom-history-item">
        <div class="bom-history-item-top">
          <strong>${who}</strong>
          <span class="muted">${when}</span>
        </div>
        <div class="bom-history-item-sum">${sum}</div>
        ${canEdit ? `<button type="button" class="btn btn-link btn-sm" onclick="bomRestoreHistory('${it.id}')">Вернуть как было</button>` : ""}
      </div>`;
    }).join("");
  } catch (e) {
    list.innerHTML = `<p class="muted">${esc(e.message || "Не удалось загрузить")}</p>`;
  }
}

async function bomRestoreHistory(eventId) {
  const id = window._bomSupplierId;
  if (!id || !eventId) return;
  if (!await confirmModal("Вернуть ячейки к состоянию до этого сохранения?", "Откат правки", true)) return;
  try {
    await bomSaveSheet(true);
    await api(`/api/bom/suppliers/${id}/sheet/history/${eventId}/restore`, { method: "POST", body: "{}" });
    toast("Откат выполнен", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось откатить", "error");
  }
}

async function bomSaveSheet(force) {
  const supplierId = window._bomSupplierId;
  if (!supplierId) return;
  const engine = window._bomSheetEngine || window.WireTechBomSheet?.getInstance?.();
  if (!engine) return;
  try {
    let cells = engine.getDirtyCells?.() || [];
    if (force && engine.flushAll) cells = await engine.flushAll();
    if (!cells.length) {
      const el = document.getElementById("bomSheetSaveState");
      const sh = window._bomSheet || {};
      if (el) {
        const by = sh.last_saved_by;
        const at = bomFormatSheetTime(sh.last_saved_at);
        el.textContent = by ? `Сохранил ${by}${at ? " · " + at : ""}` : "Сохранено";
        el.classList.remove("bom-sheet-dirty");
      }
      if (force) toast("Нет изменений", "info");
      return;
    }
    const el = document.getElementById("bomSheetSaveState");
    if (el) el.textContent = "Сохранение…";
    const res = await api(`/api/bom/suppliers/${supplierId}/sheet`, {
      method: "PUT",
      body: JSON.stringify({ cells }),
    });
    engine.markClean?.();
    window._bomSheet = res.sheet || window._bomSheet;
    bomApplyLotFilter();
    const sh = window._bomSheet || {};
    if (el) {
      const by = sh.last_saved_by;
      const at = bomFormatSheetTime(sh.last_saved_at);
      el.textContent = by ? `Сохранил ${by}${at ? " · " + at : ""}` : "Сохранено";
      el.classList.remove("bom-sheet-dirty");
    }
    if (force) toast(res.history_summary || "Сетка сохранена", "success");
    const hist = document.getElementById("bomHistoryPanel");
    if (hist && !hist.classList.contains("hidden")) bomLoadHistory();
  } catch (e) {
    const el = document.getElementById("bomSheetSaveState");
    if (el) {
      el.textContent = "Ошибка сохранения";
      el.classList.add("bom-sheet-dirty");
    }
    toast(e.message || "Не удалось сохранить сетку", "error");
  }
}

async function bomRebuildTotals(supplierId) {
  try {
    await bomSaveSheet(true);
    const sheet = await api(`/api/bom/suppliers/${supplierId}/sheet/rebuild-totals`, { method: "POST", body: "{}" });
    window._bomSheet = sheet;
    toast("Формулы TOTAL QUANTITY / TOTAL обновлены", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось пересобрать", "error");
  }
}

async function renderPartners() {
  document.getElementById("pageTitle").textContent = "Партнеры";
  const canManage = partnersCanManage();
  document.getElementById("headerActions").innerHTML = canManage
    ? '<button type="button" class="btn btn-primary btn-sm" onclick="openPartnerEditor()">+ Партнер</button>'
    : "";
  try {
    const rows = await api("/api/partners");
    let body =
      '<div class="page-head"><div>' +
      '<h1 class="page-title">Партнеры</h1>' +
      '<p class="page-subtitle muted">Поставщики, контакты, договоры и история закупок</p>' +
      "</div></div>";
    if (rows.length) {
      body += '<div class="cards-grid">' + rows.map(partnerCardHtml).join("") + "</div>";
    } else {
      body +=
        '<div class="empty-state card"><p>Партнеров пока нет.</p>' +
        (canManage
          ? '<button type="button" class="btn btn-primary" onclick="openPartnerEditor()">Создать первого</button>'
          : "") +
        "</div>";
    }
    document.getElementById("pageContent").innerHTML = body;
  } catch (e) {
    document.getElementById("pageContent").innerHTML =
      '<div class="card"><p class="muted">' + esc(e.message || "Ошибка загрузки партнеров") + "</p></div>";
  }
}

function partnerPayloadAttr(obj) {
  return encodeURIComponent(JSON.stringify(obj || null));
}

function partnerReadPayload(encoded) {
  try {
    return JSON.parse(decodeURIComponent(encoded || ""));
  } catch (_e) {
    return null;
  }
}

async function renderPartner(partnerId) {
  document.getElementById("pageTitle").textContent = "Партнер";
  const canManage = partnersCanManage();
  try {
    const p = await api("/api/partners/" + partnerId);
    const hist = p.history || {};
    const offers = hist.offers || [];
    const payments = hist.payments || [];
    document.getElementById("headerActions").innerHTML = canManage
      ? '<button type="button" class="btn btn-secondary btn-sm" onclick="openPartnerEditorFromAttr(this)" data-partner="' +
        partnerPayloadAttr(p) +
        '">Редактировать</button>'
      : "";

    let contactsHtml = '<p class="muted">Контактов пока нет.</p>';
    if ((p.contacts || []).length) {
      contactsHtml = (p.contacts || [])
        .map((c) => {
          let row =
            '<div style="padding:10px 0;border-top:1px solid var(--border)">' +
            "<div><strong>" +
            esc(c.full_name) +
            "</strong>" +
            (c.is_primary ? ' <span class="pill pill-ok">Основной</span>' : "") +
            "</div>" +
            '<div class="muted">' +
            esc(c.job_title || "—") +
            " · " +
            esc(c.phone || "—") +
            " · " +
            esc(c.email || "—") +
            "</div>" +
            (c.note ? '<div class="muted" style="margin-top:4px">' + esc(c.note) + "</div>" : "");
          if (canManage) {
            row +=
              '<div class="toolbar" style="margin-top:6px">' +
              '<button type="button" class="btn btn-secondary btn-sm" data-partner-id="' +
              esc(p.id) +
              '" data-contact="' +
              partnerPayloadAttr(c) +
              '" onclick="openPartnerContactEditor(this.dataset.partnerId, partnerReadPayload(this.dataset.contact))">Изменить</button>' +
              '<button type="button" class="btn btn-danger btn-sm" onclick="deletePartnerContact(\'' +
              p.id +
              "','" +
              c.id +
              "')\">Удалить</button></div>";
          }
          return row + "</div>";
        })
        .join("");
    }

    let contractsHtml = '<p class="muted">Договоров пока нет.</p>';
    if ((p.contracts || []).length) {
      contractsHtml = (p.contracts || [])
        .map((c) => {
          let row =
            '<div style="padding:10px 0;border-top:1px solid var(--border)">' +
            "<div><strong>" +
            esc(c.number || "Без номера") +
            "</strong>" +
            (c.title ? " · " + esc(c.title) : "") +
            "</div>" +
            '<div class="muted">Статус: ' +
            esc(c.status || "—") +
            " · " +
            (c.signed_at ? formatDate(c.signed_at) : "без даты") +
            (c.valid_until ? " · до " + formatDate(c.valid_until) : "") +
            "</div>" +
            (c.file_url
              ? '<div style="margin-top:4px">' +
                fileActionLinks(c.file_url, c.file_name || "Договор", c.file_name || "Договор") +
                "</div>"
              : "") +
            (c.notes ? '<div class="muted" style="margin-top:4px">' + esc(c.notes) + "</div>" : "");
          if (canManage) {
            row +=
              '<div class="toolbar" style="margin-top:6px">' +
              '<button type="button" class="btn btn-secondary btn-sm" data-partner-id="' +
              esc(p.id) +
              '" data-contract="' +
              partnerPayloadAttr(c) +
              '" onclick="openPartnerContractEditor(this.dataset.partnerId, partnerReadPayload(this.dataset.contract))">Изменить</button>' +
              '<button type="button" class="btn btn-danger btn-sm" onclick="deletePartnerContract(\'' +
              p.id +
              "','" +
              c.id +
              "')\">Удалить</button></div>";
          }
          return row + "</div>";
        })
        .join("");
    }

    const offersHtml = offers.length
      ? '<h4 style="margin-top:12px">КП</h4>' +
        offers
          .map(
            (o) =>
              '<div style="padding:8px 0;border-top:1px solid var(--border)">' +
              "<strong><a href=\"#pr/" +
              o.pr_id +
              "\" onclick=\"event.stopPropagation();navigate('#pr/" +
              o.pr_id +
              "')\">" +
              esc(o.pr_number || "PR") +
              "</a></strong>" +
              '<span class="muted"> · ' +
              formatNotifDate(o.created_at) +
              " · " +
              esc(o.status || "—") +
              "</span>" +
              (o.comment ? '<div class="muted">' + esc(o.comment) + "</div>" : "") +
              "</div>"
          )
          .join("")
      : '<p class="muted">КП по этому партнеру пока нет.</p>';

    const paymentsHtml = payments.length
      ? '<h4 style="margin-top:12px">Платежи</h4>' +
        payments
          .map(
            (o) =>
              '<div style="padding:8px 0;border-top:1px solid var(--border)">' +
              "<strong><a href=\"#pr/" +
              o.pr_id +
              "\" onclick=\"event.stopPropagation();navigate('#pr/" +
              o.pr_id +
              "')\">" +
              esc(o.pr_number || "PR") +
              "</a></strong>" +
              '<span class="muted"> · ' +
              formatNotifDate(o.created_at) +
              " · " +
              esc(o.status || "—") +
              "</span>" +
              (o.comment ? '<div class="muted">' + esc(o.comment) + "</div>" : "") +
              "</div>"
          )
          .join("")
      : "";

    document.getElementById("pageContent").innerHTML =
      '<div class="page-head">' +
      '<button type="button" class="btn btn-link" onclick="navigate(\'#partners\')">← Партнеры</button>' +
      '<h1 class="page-title">' +
      esc(p.name) +
      "</h1></div>" +
      '<div class="card" style="padding:16px;margin-bottom:12px">' +
      '<div class="pr-meta-grid">' +
      "<div><span class=\"muted\">Email</span><div>" +
      esc(p.email || "—") +
      "</div></div>" +
      "<div><span class=\"muted\">Телефон</span><div>" +
      esc(p.phone || "—") +
      "</div></div>" +
      "<div><span class=\"muted\">БИН</span><div>" +
      esc(p.bin_code || "—") +
      "</div></div>" +
      "<div><span class=\"muted\">Банк</span><div>" +
      esc(p.bank_name || "—") +
      "</div></div>" +
      "<div><span class=\"muted\">ИИК</span><div>" +
      esc(p.iik || "—") +
      "</div></div>" +
      "<div><span class=\"muted\">БИК</span><div>" +
      esc(p.bik || "—") +
      "</div></div></div>" +
      (p.address
        ? '<div style="margin-top:12px"><span class="muted">Адрес</span><div>' + esc(p.address) + "</div></div>"
        : "") +
      (p.description
        ? '<div style="margin-top:12px"><span class="muted">Описание</span><div>' +
          esc(p.description) +
          "</div></div>"
        : "") +
      (p.notes
        ? '<div style="margin-top:12px"><span class="muted">Заметки</span><div>' + esc(p.notes) + "</div></div>"
        : "") +
      "</div>" +
      '<div class="card" style="padding:16px;margin-bottom:12px">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">' +
      '<h3 class="card-title">Контакты</h3>' +
      (canManage
        ? '<button type="button" class="btn btn-secondary btn-sm" onclick="openPartnerContactEditor(\'' +
          p.id +
          "')\">+ Контакт</button>"
        : "") +
      "</div>" +
      contactsHtml +
      "</div>" +
      '<div class="card" style="padding:16px;margin-bottom:12px">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">' +
      '<h3 class="card-title">Договоры</h3>' +
      (canManage
        ? '<button type="button" class="btn btn-secondary btn-sm" onclick="openPartnerContractEditor(\'' +
          p.id +
          "')\">+ Договор</button>"
        : "") +
      "</div>" +
      contractsHtml +
      "</div>" +
      '<div class="card" style="padding:16px">' +
      '<h3 class="card-title">История закупок</h3>' +
      '<p class="muted">КП: ' +
      ((hist.summary && hist.summary.offers_count) || 0) +
      " · Платежей: " +
      ((hist.summary && hist.summary.payments_count) || 0) +
      " · Позиций: " +
      ((hist.summary && hist.summary.positions_count) || 0) +
      "</p>" +
      offersHtml +
      paymentsHtml +
      "</div>";
  } catch (e) {
    document.getElementById("pageContent").innerHTML =
      '<div class="card"><p class="muted">' + esc(e.message || "Ошибка загрузки партнера") + "</p></div>";
  }
}

function openPartnerEditorFromAttr(btn) {
  openPartnerEditor(partnerReadPayload(btn?.dataset?.partner));
}

function openPartnerEditor(row = null) {
  const body =
    '<label class="field"><span>Название</span><input id="partnerName" class="input" value="' +
    esc(row?.name || "") +
    '" /></label>' +
    '<label class="field"><span>Email</span><input id="partnerEmail" class="input" value="' +
    esc(row?.email || "") +
    '" /></label>' +
    '<label class="field"><span>Телефон</span><input id="partnerPhone" class="input" value="' +
    esc(row?.phone || "") +
    '" /></label>' +
    '<label class="field"><span>Адрес</span><textarea id="partnerAddress" class="input" rows="2">' +
    esc(row?.address || "") +
    "</textarea></label>" +
    '<label class="field"><span>БИН</span><input id="partnerBin" class="input" value="' +
    esc(row?.bin_code || "") +
    '" /></label>' +
    '<label class="field"><span>Банк</span><input id="partnerBank" class="input" value="' +
    esc(row?.bank_name || "") +
    '" /></label>' +
    '<label class="field"><span>ИИК</span><input id="partnerIik" class="input" value="' +
    esc(row?.iik || "") +
    '" /></label>' +
    '<label class="field"><span>БИК</span><input id="partnerBik" class="input" value="' +
    esc(row?.bik || "") +
    '" /></label>' +
    '<label class="field"><span>Описание</span><textarea id="partnerDesc" class="input" rows="2">' +
    esc(row?.description || "") +
    "</textarea></label>" +
    '<label class="field"><span>Заметки</span><textarea id="partnerNotes" class="input" rows="2">' +
    esc(row?.notes || "") +
    "</textarea></label>";
  const foot =
    '<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>' +
    '<button type="button" class="btn btn-primary" onclick="savePartner(' +
    (row ? JSON.stringify(row.id) : "null") +
    ')">Сохранить</button>';
  openModal(row ? "Редактировать партнера" : "Новый партнер", body, foot);
}

async function savePartner(partnerId) {
  const body = {
    name: document.getElementById("partnerName")?.value.trim() || "",
    email: document.getElementById("partnerEmail")?.value.trim() || "",
    phone: document.getElementById("partnerPhone")?.value.trim() || "",
    address: document.getElementById("partnerAddress")?.value.trim() || "",
    bin_code: document.getElementById("partnerBin")?.value.trim() || "",
    bank_name: document.getElementById("partnerBank")?.value.trim() || "",
    iik: document.getElementById("partnerIik")?.value.trim() || "",
    bik: document.getElementById("partnerBik")?.value.trim() || "",
    description: document.getElementById("partnerDesc")?.value.trim() || "",
    notes: document.getElementById("partnerNotes")?.value.trim() || "",
  };
  if (!body.name) return toast("Укажите название партнера", "error");
  try {
    const row = await api(partnerId ? "/api/partners/" + partnerId : "/api/partners", {
      method: partnerId ? "PUT" : "POST",
      body: JSON.stringify(body),
    });
    closeModal();
    toast("Партнер сохранен", "success");
    navigate("#partner/" + row.id);
  } catch (e) {
    toast(e.message || "Не удалось сохранить партнера", "error");
  }
}

function openPartnerContactEditor(partnerId, row = null) {
  const body =
    '<label class="field"><span>ФИО</span><input id="pcName" class="input" value="' +
    esc(row?.full_name || "") +
    '" /></label>' +
    '<label class="field"><span>Должность</span><input id="pcTitle" class="input" value="' +
    esc(row?.job_title || "") +
    '" /></label>' +
    '<label class="field"><span>Телефон</span><input id="pcPhone" class="input" value="' +
    esc(row?.phone || "") +
    '" /></label>' +
    '<label class="field"><span>Email</span><input id="pcEmail" class="input" value="' +
    esc(row?.email || "") +
    '" /></label>' +
    '<label class="field"><span>Примечание</span><textarea id="pcNote" class="input" rows="2">' +
    esc(row?.note || "") +
    "</textarea></label>" +
    '<label class="field"><span><input type="checkbox" id="pcPrimary"' +
    (row?.is_primary ? " checked" : "") +
    " /> Основной контакт</span></label>";
  const foot =
    '<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>' +
    '<button type="button" class="btn btn-primary" onclick="savePartnerContact(' +
    JSON.stringify(partnerId) +
    ", " +
    (row ? JSON.stringify(row.id) : "null") +
    ')">Сохранить</button>';
  openModal(row ? "Контакт партнера" : "Новый контакт", body, foot);
}

async function savePartnerContact(partnerId, contactId) {
  const body = {
    full_name: document.getElementById("pcName")?.value.trim() || "",
    job_title: document.getElementById("pcTitle")?.value.trim() || "",
    phone: document.getElementById("pcPhone")?.value.trim() || "",
    email: document.getElementById("pcEmail")?.value.trim() || "",
    note: document.getElementById("pcNote")?.value.trim() || "",
    is_primary: !!document.getElementById("pcPrimary")?.checked,
  };
  if (!body.full_name) return toast("Укажите ФИО контакта", "error");
  try {
    await api(
      contactId ? "/api/partners/" + partnerId + "/contacts/" + contactId : "/api/partners/" + partnerId + "/contacts",
      {
        method: contactId ? "PUT" : "POST",
        body: JSON.stringify(body),
      }
    );
    closeModal();
    renderPartner(partnerId);
  } catch (e) {
    toast(e.message || "Не удалось сохранить контакт", "error");
  }
}

async function deletePartnerContact(partnerId, contactId) {
  if (!(await confirmModal("Удалить контакт?", "Удаление"))) return;
  try {
    await api("/api/partners/" + partnerId + "/contacts/" + contactId, { method: "DELETE" });
    renderPartner(partnerId);
  } catch (e) {
    toast(e.message || "Не удалось удалить контакт", "error");
  }
}

function openPartnerContractEditor(partnerId, row = null) {
  const body =
    '<label class="field"><span>Номер договора</span><input id="pctNumber" class="input" value="' +
    esc(row?.number || "") +
    '" /></label>' +
    '<label class="field"><span>Название</span><input id="pctTitle" class="input" value="' +
    esc(row?.title || "") +
    '" /></label>' +
    '<label class="field"><span>Дата подписания</span><input id="pctSigned" type="date" class="input" value="' +
    (row?.signed_at ? String(row.signed_at).slice(0, 10) : "") +
    '" /></label>' +
    '<label class="field"><span>Действует до</span><input id="pctValid" type="date" class="input" value="' +
    (row?.valid_until ? String(row.valid_until).slice(0, 10) : "") +
    '" /></label>' +
    '<label class="field"><span>Статус</span><input id="pctStatus" class="input" value="' +
    esc(row?.status || "draft") +
    '" /></label>' +
    '<label class="field"><span>Файл</span><input id="pctFile" type="file" class="input" /></label>' +
    '<label class="field"><span>Примечание</span><textarea id="pctNotes" class="input" rows="2">' +
    esc(row?.notes || "") +
    "</textarea></label>";
  const foot =
    '<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>' +
    '<button type="button" class="btn btn-primary" onclick="savePartnerContract(' +
    JSON.stringify(partnerId) +
    ", " +
    (row ? JSON.stringify(row.id) : "null") +
    ')">Сохранить</button>';
  openModal(row ? "Договор" : "Новый договор", body, foot);
}

async function savePartnerContract(partnerId, contractId) {
  const fd = new FormData();
  fd.append("number", document.getElementById("pctNumber")?.value.trim() || "");
  fd.append("title", document.getElementById("pctTitle")?.value.trim() || "");
  const signed = document.getElementById("pctSigned")?.value || "";
  const valid = document.getElementById("pctValid")?.value || "";
  if (signed) fd.append("signed_at", signed + "T00:00:00");
  if (valid) fd.append("valid_until", valid + "T00:00:00");
  fd.append("status", document.getElementById("pctStatus")?.value.trim() || "draft");
  fd.append("notes", document.getElementById("pctNotes")?.value.trim() || "");
  const file = document.getElementById("pctFile")?.files?.[0];
  if (file) fd.append("file", file);
  try {
    await api(
      contractId
        ? "/api/partners/" + partnerId + "/contracts/" + contractId
        : "/api/partners/" + partnerId + "/contracts",
      {
        method: contractId ? "PUT" : "POST",
        body: fd,
      }
    );
    closeModal();
    renderPartner(partnerId);
  } catch (e) {
    toast(e.message || "Не удалось сохранить договор", "error");
  }
}

async function deletePartnerContract(partnerId, contractId) {
  if (!(await confirmModal("Удалить договор?", "Удаление"))) return;
  try {
    await api("/api/partners/" + partnerId + "/contracts/" + contractId, { method: "DELETE" });
    renderPartner(partnerId);
  } catch (e) {
    toast(e.message || "Не удалось удалить договор", "error");
  }
}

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

function requestTreeChecklistHtml(number, data, request) {
  const tree = data || { items: [], total: 0, done: 0, progress_percent: 0, can_edit_structure: false };
  const canEdit = !!(tree.can_edit_structure);
  const items = tree.items || [];
  const pct = tree.progress_percent || 0;
  window._pclCtx = { kind: "request", number, apiBase: `/api/requests/${number}/tree-checklist` };
  return `<div class="pcl-wrap rcl-wrap">
    <div class="pcl-head">
      <div>
        <h3 class="pcl-title">Чек-лист</h3>
        <p class="muted pcl-sub">Пункты может добавлять любой участник заявки; «выполнено» отмечает только назначенный исполнитель.</p>
      </div>
      <div class="pcl-head-actions">
        <div class="plan-overall" title="${tree.done || 0} из ${tree.total || 0}">
          <div class="plan-overall-ring" style="--pct:${pct}"><span>${pct}%</span></div>
          <div class="muted" style="font-size:12px">выполнено</div>
        </div>
        ${canEdit ? `<button type="button" class="btn btn-primary btn-sm" onclick="openRequestTreeItemModal('${number}')">+ Пункт</button>` : ""}
      </div>
    </div>
    <div class="pcl-tree">
      ${items.length
        ? items.map((item) => requestTreeNodeHtml(number, item, 0, canEdit)).join("")
        : `<div class="pcl-empty"><strong>Чек-лист пуст</strong><p class="muted">${canEdit ? "Добавьте первый пункт и назначьте исполнителя." : "Пунктов пока нет."}</p></div>`}
    </div>
  </div>`;
}

function requestTreeNodeHtml(number, item, depth, canEdit) {
  const open = (window._pclOpen || {})[item.id] ? "is-open" : "";
  const doneCls = item.is_done ? "is-done" : "";
  const mineCls = item.is_mine ? "is-mine" : "";
  const kids = item.children || [];
  const comments = item.comments || [];
  const files = item.attachments || [];
  const assignee = item.assignee?.short_name || item.assignee?.display_name || "";
  const canToggle = !!item.can_toggle;
  const toggleTitle = canToggle
    ? (item.is_done ? "Снять отметку" : "Отметить выполненным")
    : (item.assignee_id
      ? "Отметить может только исполнитель пункта"
      : "Сначала назначьте исполнителя");
  return `<div class="pcl-node ${doneCls} ${mineCls}" data-pcl-id="${item.id}" style="--pcl-depth:${depth}">
    <div class="pcl-row">
      <label class="pcl-check${!canToggle ? " is-locked" : ""}" title="${esc(toggleTitle)}">
        <input type="checkbox" ${item.is_done ? "checked" : ""} ${canToggle ? "" : "disabled"}
          onchange="toggleRequestTreeItem('${number}','${item.id}',this.checked)" />
        <span class="pcl-check-ui"></span>
      </label>
      <div class="pcl-main">
        <div class="pcl-title-row">
          <button type="button" class="pcl-item-title ${doneCls}" onclick="toggleProjectChecklistExpand('${item.id}')">${esc(item.title)}</button>
          ${assignee ? `<span class="pcl-assignee" title="Исполнитель">${esc(assignee)}</span>` : `<span class="pcl-assignee pcl-assignee-empty">без исполнителя</span>`}
          ${item.is_done ? `<span class="pcl-status ok">Выполнено</span>` : `<span class="pcl-status">Открыто</span>`}
        </div>
        ${item.description ? `<div class="pcl-desc muted">${esc(item.description)}</div>` : ""}
        <div class="pcl-meta muted">
          ${comments.length ? `${comments.length} коммент.` : "нет комментариев"}
          ${files.length ? ` · ${files.length} файл.` : ""}
          ${kids.length ? ` · ${kids.length} подпункт.` : ""}
        </div>
      </div>
      <div class="pcl-actions">
        <button type="button" class="btn btn-link btn-sm" onclick="toggleProjectChecklistExpand('${item.id}')">${open ? "Свернуть" : "Открыть"}</button>
        ${canEdit ? `<button type="button" class="btn btn-secondary btn-sm" onclick="openRequestTreeItemModal('${number}','${item.id}')">+ Подпункт</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="openRequestTreeEditModal('${number}','${item.id}')">Изменить</button>
          <button type="button" class="btn btn-danger btn-sm" onclick="deleteRequestTreeItem('${number}','${item.id}')">×</button>` : ""}
      </div>
    </div>
    <div class="pcl-detail ${open}" id="pclDetail-${item.id}">
      <div class="pcl-comments">
        ${comments.length ? comments.map((c) => `
          <div class="pcl-comment">
            <div class="pcl-comment-head"><strong>${esc(c.author?.short_name || c.author?.display_name || "—")}</strong>
              <span class="muted">${formatNotifDate(c.created_at)}</span></div>
            <div class="pcl-comment-body">${esc(c.body)}</div>
          </div>`).join("") : `<p class="muted pcl-comment-empty">Пока нет комментариев — напишите «сделано», уточнение или вопрос.</p>`}
        <div class="pcl-comment-form">
          <input id="rclComment-${item.id}" class="input" placeholder="Комментарий… например: сделано / в работе" maxlength="5000"
            onkeydown="if(event.key==='Enter'){event.preventDefault();submitRequestTreeComment('${number}','${item.id}')}" />
          <button type="button" class="btn btn-secondary btn-sm" onclick="submitRequestTreeComment('${number}','${item.id}')">Отправить</button>
        </div>
      </div>
      <div class="pcl-files">
        <div class="pcl-files-list">
          ${files.length ? files.map((a) => `
            <div class="pcl-file">
              <span>📎 ${fileOpenLink(a.url, a.name)}</span>
              <span class="pcl-file-actions">
                <button type="button" class="btn btn-link btn-sm" onclick='downloadBlob(${JSON.stringify(a.url)},${JSON.stringify(a.name)})'>Скачать</button>
                ${(a.uploaded_by?.id === currentUser?.id || canEdit)
                  ? `<button type="button" class="btn btn-link btn-sm" onclick="deleteRequestTreeAttachment('${number}','${item.id}','${a.id}')">Удалить</button>`
                  : ""}
              </span>
            </div>`).join("") : `<span class="muted">Файлов нет</span>`}
        </div>
        <label class="btn btn-secondary btn-sm pcl-file-add">
          + Файл
          <input type="file" multiple hidden accept=".png,.jpg,.jpeg,.webp,.gif,.pdf,.docx,.xlsx,.pptx,.txt,.csv,.zip,image/*"
            onchange="uploadRequestTreeFiles('${number}','${item.id}',this)" />
        </label>
      </div>
    </div>
    ${kids.length ? `<div class="pcl-children">${kids.map((ch) => requestTreeNodeHtml(number, ch, depth + 1, canEdit)).join("")}</div>` : ""}
  </div>`;
}

function findRequestTreeItem(itemId, nodes) {
  const list = nodes || window._requestTreeChecklist?.items || [];
  for (const n of list) {
    if (n.id === itemId) return n;
    const found = findRequestTreeItem(itemId, n.children || []);
    if (found) return found;
  }
  return null;
}

function requestTreeAssigneeOptions(selectedId, users) {
  const opts = [`<option value="">— без ответственного —</option>`];
  const seen = new Set();
  const r = window._currentRequest;
  const extras = [];
  if (r?.assignee_id) extras.push({ id: r.assignee_id, display_name: r.assignee_name, short_name: r.assignee_name });
  if (r?.initiator_id) extras.push({ id: r.initiator_id, display_name: r.initiator_name, short_name: r.initiator_name });
  for (const u of [...extras, ...(users || [])]) {
    const id = u.id || u.user_id;
    if (!id || seen.has(String(id))) continue;
    seen.add(String(id));
    const name = u.short_name || u.display_name || id;
    opts.push(`<option value="${id}"${String(selectedId || "") === String(id) ? " selected" : ""}>${esc(name)}</option>`);
  }
  return opts.join("");
}

async function openRequestTreeItemModal(number, parentId) {
  const parent = parentId ? findRequestTreeItem(parentId) : null;
  let users = [];
  try { users = await loadDmCandidates(); } catch { users = []; }
  openModal(
    parent ? "Подпункт чек-листа" : "Пункт чек-листа",
    `<div class="form-stack">
      ${parent ? `<p class="muted">Вложено в: <strong>${esc(parent.title)}</strong></p>` : ""}
      <label class="field"><span>Название</span><input id="rclTitle" class="input" required placeholder="Что нужно сделать" /></label>
      <label class="field"><span>Описание</span><textarea id="rclDesc" class="textarea" rows="2" placeholder="Необязательно"></textarea></label>
      <label class="field"><span>Исполнитель</span><select id="rclAssignee" class="select">${requestTreeAssigneeOptions("", users)}</select></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveRequestTreeItem('${number}',${parentId ? `'${parentId}'` : "null"})">Создать</button>`
  );
}

async function saveRequestTreeItem(number, parentId) {
  const title = document.getElementById("rclTitle")?.value.trim() || "";
  if (!title) return toast("Укажите название", "error");
  try {
    await api(`/api/requests/${number}/tree-checklist`, {
      method: "POST",
      body: JSON.stringify({
        title,
        description: document.getElementById("rclDesc")?.value.trim() || "",
        parent_id: parentId || null,
        assignee_id: document.getElementById("rclAssignee")?.value || null,
      }),
    });
    closeModal();
    toast("Пункт добавлен", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось создать пункт", "error");
  }
}

async function openRequestTreeEditModal(number, itemId) {
  const item = findRequestTreeItem(itemId);
  if (!item) return toast("Пункт не найден", "error");
  let users = [];
  try { users = await loadDmCandidates(); } catch { users = []; }
  openModal(
    "Изменить пункт",
    `<div class="form-stack">
      <label class="field"><span>Название</span><input id="rclEditTitle" class="input" value="${esc(item.title)}" required /></label>
      <label class="field"><span>Описание</span><textarea id="rclEditDesc" class="textarea" rows="2">${esc(item.description || "")}</textarea></label>
      <label class="field"><span>Исполнитель</span><select id="rclEditAssignee" class="select">${requestTreeAssigneeOptions(item.assignee_id || "", users)}</select></label>
    </div>`,
    `<button type="button" class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button type="button" class="btn btn-primary" onclick="saveRequestTreeEdit('${number}','${itemId}')">Сохранить</button>`
  );
}

async function saveRequestTreeEdit(number, itemId) {
  const title = document.getElementById("rclEditTitle")?.value.trim() || "";
  if (!title) return toast("Укажите название", "error");
  try {
    await api(`/api/requests/${number}/tree-checklist/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify({
        title,
        description: document.getElementById("rclEditDesc")?.value.trim() || "",
        assignee_id: document.getElementById("rclEditAssignee")?.value || null,
      }),
    });
    closeModal();
    toast("Сохранено", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось сохранить", "error");
  }
}

async function toggleRequestTreeItem(number, itemId, isDone) {
  try {
    await api(`/api/requests/${number}/tree-checklist/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify({ is_done: !!isDone }),
    });
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось обновить", "error");
    renderRoute();
  }
}

async function deleteRequestTreeItem(number, itemId) {
  if (!await confirmModal("Удалить пункт вместе с подпунктами, комментариями и файлами?", "Удаление", true)) return;
  try {
    await api(`/api/requests/${number}/tree-checklist/${itemId}`, { method: "DELETE" });
    toast("Удалено", "info");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось удалить", "error");
  }
}

async function submitRequestTreeComment(number, itemId) {
  const input = document.getElementById(`rclComment-${itemId}`);
  const body = input?.value.trim() || "";
  if (!body) return toast("Напишите комментарий", "error");
  try {
    await api(`/api/requests/${number}/tree-checklist/${itemId}/comments`, {
      method: "POST",
      body: JSON.stringify({ body }),
    });
    window._pclOpen = window._pclOpen || {};
    window._pclOpen[itemId] = true;
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось отправить", "error");
  }
}

async function uploadRequestTreeFiles(number, itemId, input) {
  const files = [...(input.files || [])];
  input.value = "";
  if (!files.length) return;
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f));
  try {
    await uploadWithProgress(`/api/requests/${number}/tree-checklist/${itemId}/attachments`, fd);
    window._pclOpen = window._pclOpen || {};
    window._pclOpen[itemId] = true;
    toast("Файлы загружены", "success");
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось загрузить", "error");
  }
}

async function deleteRequestTreeAttachment(number, itemId, attachmentId) {
  if (!await confirmModal("Удалить файл?", "Удаление", true)) return;
  try {
    await api(`/api/requests/${number}/tree-checklist/${itemId}/attachments/${attachmentId}`, { method: "DELETE" });
    renderRoute();
  } catch (e) {
    toast(e.message || "Не удалось удалить", "error");
  }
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
  return items.length ? items.map(a => `<div class="attachment-card" data-request-att="${a.id}"><div id="requestImg-${a.id}"></div><div class="attachment-name">${fileActionLinks(`/api/requests/${number}/attachments/${a.id}/file`, a.filename, a.filename)}</div><small class="muted">${formatFileSize(a.size)}</small>${editable && canDeleteAttachment(a) ? `<button class="btn btn-danger btn-sm attachment-delete" onclick="deleteRequestAttachment('${number}','${a.id}')">×</button>`:""}</div>`).join("") : '<p class="muted">Файлов нет</p>';
}
async function loadRequestAttachmentPreviews(number, items) {
  for (const a of items) {
    if (!String(a.mime||"").startsWith("image/")) continue;
    try { const url=await authBlobUrl(`/api/requests/${number}/attachments/${a.id}/file`); secureObjectUrls.add(url); const el=document.getElementById(`requestImg-${a.id}`); if(el)el.innerHTML=`<img src="${url}" class="attachment-preview" alt="${esc(a.filename)}" onclick="openStageImage('${url}')" />`; } catch {}
  }
}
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
function splitDisplayName(displayName) {
  const parts = (displayName || "").trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return { last_name: parts[0], first_name: parts.slice(1).join(" ") };
  if (parts.length === 1) return { last_name: parts[0], first_name: "" };
  return { last_name: "", first_name: "" };
}

function openEditUser(id) {
  const u = state.users.find(x => x.id === id);
  if (!u) return;
  const split = splitDisplayName(u.display_name);
  const lastName = u.last_name || split.last_name || "";
  const firstName = u.first_name || split.first_name || "";
  openModal(
    "Изменить пользователя",
    `<div class="form-stack">
      <label class="field"><span>Фамилия</span><input id="euLastName" class="input" value="${esc(lastName)}" required maxlength="64"></label>
      <label class="field"><span>Имя</span><input id="euFirstName" class="input" value="${esc(firstName)}" required maxlength="64"></label>
      <label class="field"><span>Email</span><input id="euEmail" class="input" type="email" value="${esc(u.email || "")}" maxlength="256" placeholder="name@company.kz"></label>
      <label class="checkbox-label"><input id="euEmailNotif" type="checkbox"${u.email_notifications !== false ? " checked" : ""}> Дублировать уведомления на email</label>
      <label class="field"><span>Роль</span><select id="euRole" class="select">${roleOptions(u.role)}</select></label>
      <label class="field"><span>Отдел</span><select id="euDept" class="select" onchange="refreshUserPositionOptions('eu')">${deptOptions(u.department_id)}</select></label>
      <label class="field"><span>Должность</span><select id="euTitle" class="select">${positionOptionsHtml(u.department_id || "", u.position_id || "")}</select></label>
      <label class="field"><span>Новый пароль (необязательно)</span><input id="euPass" type="password" class="input" minlength="8" autocomplete="new-password"></label>
      <label class="checkbox-label"><input id="euActive" type="checkbox"${u.is_active ? " checked" : ""}> Активен</label>
      <div style="border-top:1px solid var(--border);padding-top:12px;margin-top:4px">
        <strong>FaceID</strong>
        <p id="euFaceStatus" class="muted" style="margin:6px 0">Загрузка статуса…</p>
        <label class="field"><span>Фото сотрудника (1–5 шт., лучше разные ракурсы)</span>
          <input id="euFaceFiles" type="file" accept="image/*" multiple class="input" /></label>
        <button type="button" class="btn btn-secondary btn-sm" onclick="enrollUserFace('${id}')">Загрузить фото в FaceID</button>
      </div>
    </div>`,
    `<button class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button class="btn btn-primary" onclick="saveEditUser('${id}')">Сохранить</button>`
  );
  ensureStaffPositionsLoaded().then(() => refreshUserPositionOptions("eu", u.position_id || ""));
  refreshUserFaceStatus(id);
}

async function refreshUserFaceStatus(userId) {
  const el = document.getElementById("euFaceStatus");
  if (!el) return;
  try {
    const st = await api(`/api/face/users/${userId}/status`);
    if (!st.enabled && st.detail) {
      el.textContent = `FaceID недоступен: ${st.detail}`;
      return;
    }
    if (st.enrolled) {
      el.textContent = `Зарегистрирован · фото: ${st.samples_total || "есть"}`;
    } else {
      el.textContent = "Фото ещё не загружены — загрузите 2–3 снимка.";
    }
  } catch (e) {
    el.textContent = e.message || "Не удалось получить статус FaceID";
  }
}

async function enrollUserFace(userId) {
  const input = document.getElementById("euFaceFiles");
  const files = [...(input?.files || [])];
  if (!files.length) return toast("Выберите фото", "error");
  if (files.length > 8) return toast("Слишком много файлов (макс. 8)", "error");
  try {
    const fd = new FormData();
    files.forEach((f, i) => fd.append(`file${i}`, f));
    await api(`/api/face/users/${userId}/enroll`, { method: "POST", body: fd, timeout: 60000 });
    toast("Фото загружены в FaceID", "success");
    if (input) input.value = "";
    refreshUserFaceStatus(userId);
  } catch (e) {
    toast(e.message || "Не удалось зарегистрировать лицо", "error");
  }
}

async function saveEditUser(id) {
  const body = {
    last_name: document.getElementById("euLastName").value.trim(),
    first_name: document.getElementById("euFirstName").value.trim(),
    email: document.getElementById("euEmail").value.trim(),
    email_notifications: document.getElementById("euEmailNotif").checked,
    position_id: document.getElementById("euTitle").value || null,
    role: document.getElementById("euRole").value,
    department_id: document.getElementById("euDept").value || null,
    is_active: document.getElementById("euActive").checked,
  };
  const pass = document.getElementById("euPass").value;
  if (pass) body.password = pass;
  try {
    await api(`/api/users/${id}`, { method: "PATCH", body: JSON.stringify(body) });
    closeModal();
    toast("Пользователь обновлён", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}
async function deactivateUser(id){if(!await confirmModal("Деактивировать пользователя и завершить его сессии?","Деактивация",true))return;try{await api(`/api/users/${id}`,{method:"DELETE"});renderRoute();}catch(e){toast(e.message,"error");}}
async function reactivateUser(id){await api(`/api/users/${id}`,{method:"PATCH",body:JSON.stringify({is_active:true})});renderRoute();}

async function renderAdminDepartments(){if(!requireAdminClient())return;document.getElementById("pageTitle").textContent="Отделы";const [depts,users]=await Promise.all([api("/api/departments"),api("/api/users")]);state.departments=depts;state.users=users;document.getElementById("pageContent").innerHTML=`<div class="card-grid card-grid-2"><div class="card"><h3 class="card-title">Отделы</h3>${depts.map(d=>`<div class="list-row"><span><strong>${esc(d.name)}</strong><br><span class="list-muted">${esc(d.code)} · ${esc(d.head_name||"руководитель не назначен")}</span></span><span class="admin-actions"><button class="btn btn-secondary btn-sm" onclick="openDepartmentModal('${d.id}')">Изменить</button><button class="btn btn-danger btn-sm" onclick="deleteDepartment('${d.id}')">Удалить</button></span></div>`).join("")}</div><div class="card"><h3 class="card-title">Новый отдел</h3>${departmentFormHtml()}<button class="btn btn-primary" onclick="saveDepartment()">Создать</button></div></div>`;}
function departmentFormHtml(d = {}, prefix = "deptCreate") {
  const users = state.users.filter((u) => u.is_active && (!d.id || u.department_id === d.id));
  return `<div class="form-stack"><label class="field"><span>Код</span><input id="${prefix}Code" class="input" value="${esc(d.code || "")}" pattern="[A-Za-z0-9_-]+" required></label><label class="field"><span>Название</span><input id="${prefix}Name" class="input" value="${esc(d.name || "")}" required></label><label class="field"><span>Руководитель (из сотрудников отдела)</span><select id="${prefix}Head" class="select"><option value="">— не назначен —</option>${users.map((u) => `<option value="${u.id}"${u.id === d.head_id ? " selected" : ""}>${esc(u.display_name)}</option>`).join("")}</select></label></div>`;
}
function openDepartmentModal(id) {
  const d = state.departments.find((x) => x.id === id);
  openModal(
    "Изменить отдел",
    departmentFormHtml(d, "deptEdit"),
    `<button class="btn btn-secondary" onclick="closeModal()">Отмена</button><button class="btn btn-primary" onclick="saveDepartment('${id}')">Сохранить</button>`,
  );
}
async function saveDepartment(id = null) {
  const prefix = id ? "deptEdit" : "deptCreate";
  const body = {
    code: document.getElementById(`${prefix}Code`).value.trim(),
    name: document.getElementById(`${prefix}Name`).value.trim(),
    head_id: document.getElementById(`${prefix}Head`).value || null,
  };
  try {
    await api(id ? `/api/departments/${id}` : "/api/departments", {
      method: id ? "PUT" : "POST",
      body: JSON.stringify(body),
    });
    state.departments = [];
    closeModal();
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}
async function deleteDepartment(id){if(!await confirmModal("Удалить отдел? Используемые отделы удалить нельзя.","Удаление",true))return;try{await api(`/api/departments/${id}`,{method:"DELETE"});state.departments=[];renderRoute();}catch(e){toast(e.message,"error");}}

async function renderAdminPositions() {
  if (!requireAdminClient()) return;
  document.getElementById("pageTitle").textContent = "Должности";
  const [depts, positions] = await Promise.all([
    api("/api/departments"),
    api("/api/staff-positions?active_only=false"),
  ]);
  state.departments = depts;
  state.staffPositions = positions;
  const byDept = depts.map(d => ({
    dept: d,
    items: positions.filter(p => p.department_id === d.id).sort((a, b) => a.title.localeCompare(b.title, "ru")),
  })).filter(g => g.items.length);
  document.getElementById("pageContent").innerHTML = `
    <div class="card-grid card-grid-2">
      <div class="card">
        <h3 class="card-title">Справочник (${positions.length})</h3>
        ${positions.length ? byDept.map(g => `
          <div class="list-section">
            <div class="list-muted" style="margin:12px 0 6px"><strong>${esc(g.dept.name)}</strong></div>
            ${g.items.map(p => `
              <div class="list-row">
                <span><strong>${esc(p.title)}</strong><br><span class="list-muted">${p.is_active ? "активна" : "отключена"}</span></span>
                <span class="admin-actions">
                  <button class="btn btn-secondary btn-sm" onclick="openPositionModal('${p.id}')">Изменить</button>
                  <button class="btn btn-danger btn-sm" onclick="deleteStaffPosition('${p.id}')">Удалить</button>
                </span>
              </div>`).join("")}
          </div>`).join("") : '<p class="muted">Должностей пока нет — создайте справа</p>'}
      </div>
      <div class="card">
        <h3 class="card-title">Новая должность</h3>
        ${staffPositionFormHtml()}
        <button class="btn btn-primary" onclick="saveStaffPosition()">Создать</button>
        <p class="muted" style="margin-top:12px">Сначала выберите отдел — при создании пользователя должность берётся из этого списка.</p>
      </div>
    </div>`;
}

function staffPositionFormHtml(p = {}) {
  return `<div class="form-stack">
    <label class="field"><span>Отдел</span>
      <select id="spDept" class="select" required>
        <option value="">— выберите —</option>
        ${state.departments.map(d => `<option value="${d.id}"${d.id === p.department_id ? " selected" : ""}>${esc(d.name)}</option>`).join("")}
      </select>
    </label>
    <label class="field"><span>Название</span><input id="spTitle" class="input" value="${esc(p.title || "")}" maxlength="128" required placeholder="Например: Инженер-технолог" /></label>
    <label class="checkbox-label"><input id="spActive" type="checkbox"${p.is_active === false ? "" : " checked"}> Активна</label>
  </div>`;
}

function openPositionModal(id) {
  const p = state.staffPositions.find(x => x.id === id);
  if (!p) return;
  openModal(
    "Изменить должность",
    staffPositionFormHtml(p),
    `<button class="btn btn-secondary" onclick="closeModal()">Отмена</button>
     <button class="btn btn-primary" onclick="saveStaffPosition('${id}')">Сохранить</button>`
  );
}

async function saveStaffPosition(id = null) {
  const body = {
    department_id: document.getElementById("spDept").value || null,
    title: document.getElementById("spTitle").value.trim(),
    is_active: document.getElementById("spActive").checked,
  };
  if (!body.department_id || !body.title) {
    toast("Укажите отдел и название должности", "error");
    return;
  }
  try {
    await api(id ? `/api/staff-positions/${id}` : "/api/staff-positions", {
      method: id ? "PUT" : "POST",
      body: JSON.stringify(body),
    });
    state.staffPositions = [];
    closeModal();
    toast(id ? "Должность обновлена" : "Должность создана", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function deleteStaffPosition(id) {
  if (!await confirmModal("Удалить должность? Если она назначена активным сотрудникам — удалить нельзя.", "Удаление", true)) return;
  try {
    await api(`/api/staff-positions/${id}`, { method: "DELETE" });
    state.staffPositions = [];
    toast("Должность удалена", "success");
    renderRoute();
  } catch (e) {
    toast(e.message, "error");
  }
}

function slaFormHtml(r){const types=window._slaTypes||[];const statuses=["submitted","accepted","assigned","in_progress","review","revision","completed"];return `<div class="form-stack"><label class="field"><span>Тип заявки</span><select id="slaType" class="select"><option value="">Глобальное правило</option>${types.map(t=>`<option value="${t.id}"${r?.request_type_id===t.id?" selected":""}>${esc(t.name)}</option>`).join("")}</select></label><label class="field"><span>Статус</span><select id="slaStatus" class="select"><option value="">Все статусы</option>${statuses.map(s=>`<option value="${s}"${r?.status===s?" selected":""}>${STATUS_LABELS[s]}</option>`).join("")}</select></label><label class="field"><span>Лимит, часов</span><input id="slaLimit" type="number" class="input" min="1" max="8760" value="${r?.limit_hours||8}"></label><label class="field"><span>Предупреждение, %</span><input id="slaWarn" type="number" class="input" min="1" max="99" value="${r?.warning_pct||75}"></label><label class="field"><span>Эскалация, %</span><input id="slaEsc" type="number" class="input" min="100" max="1000" value="${r?.escalation_pct||150}"></label><label class="field"><span>Кому эскалировать</span><select id="slaRole" class="select">${roleOptions(r?.escalate_to_role||"management")}</select></label></div>`;}
function openSlaModal(id){const r=(window._slaRules||[]).find(x=>x.id===id);openModal("Изменить SLA",slaFormHtml(r),`<button class="btn btn-secondary" onclick="closeModal()">Отмена</button><button class="btn btn-primary" onclick="saveSla('${id}')">Сохранить</button>`);}
async function saveSla(id=null){const type=document.getElementById("slaType").value;const body={request_type_id:type||null,status:type?(document.getElementById("slaStatus").value||null):null,limit_hours:Number(document.getElementById("slaLimit").value),warning_pct:Number(document.getElementById("slaWarn").value),escalation_pct:Number(document.getElementById("slaEsc").value),escalate_to_role:document.getElementById("slaRole").value};try{await api(id?`/api/admin/sla/${id}`:"/api/admin/sla",{method:id?"PATCH":"POST",body:JSON.stringify(body)});closeModal();renderRoute();}catch(e){toast(e.message,"error");}}
async function deleteSla(id){if(!await confirmModal("Удалить правило SLA?","Удаление",true))return;await api(`/api/admin/sla/${id}`,{method:"DELETE"});renderRoute();}

function auditQuery(){const p=new URLSearchParams();const map={auditFrom:"from_date",auditTo:"to_date",auditActor:"actor",auditAction:"action",auditEntity:"entity_id"};for(const[id,key]of Object.entries(map)){const v=document.getElementById(id)?.value;if(v)p.set(key,id==="auditFrom"||id==="auditTo"?new Date(v).toISOString():v);}return p.toString();}
async function loadAuditRows(e){e?.preventDefault();try{const rows=await api(`/api/audit?${auditQuery()}`);const el=document.getElementById("auditRows");if(el)el.innerHTML=rows.length?rows.map(r=>`<tr><td>${formatDocDate(r.at)}</td><td>${esc(r.actor_login||"—")}</td><td><code>${esc(r.action)}</code></td><td>${esc(r.entity_id||"—")}</td></tr>`).join(""):'<tr><td colspan="4">Нет событий</td></tr>';}catch(err){toast(err.message,"error");}}
async function exportAuditCsv(){try{await downloadBlob(`/api/audit/export.csv?${auditQuery()}`,"audit.csv");}catch(e){toast(e.message,"error");}}

async function loadDmCandidates(){
  const endpoints=["/api/chats/dm-candidates","/api/users/directory"];
  if(currentUser?.role==="admin") endpoints.push("/api/users");
  let lastError=null;
  for(const url of endpoints){
    try{
      const users=await api(url);
      if(!Array.isArray(users)) throw new Error("Некорректный ответ сервера");
      return users.filter(u=>u && u.id && u.id!==currentUser?.id && u.is_active!==false);
    }catch(e){
      lastError=e;
      console.warn("dm-candidates fallback", url, e);
    }
  }
  toast(lastError?.message||"Не удалось загрузить список сотрудников","error");
  return [];
}
async function openDmModal(){
  openModal("Личное сообщение",'<p class="muted">Загрузка сотрудников…</p>','');
  const users=await loadDmCandidates();
  if(!users.length){
    openModal(
      "Личное сообщение",
      '<p class="muted">Список сотрудников пуст или недоступен. Обновите страницу (Ctrl+F5) и попробуйте снова.</p>',
      '<button class="btn btn-secondary" onclick="closeModal()">Закрыть</button>'
    );
    return;
  }
  window._dmCandidates=users;
  openModal(
    "Личное сообщение",
    `<div class="form-stack">
      <label class="field"><span>Поиск</span><input id="dmSearch" class="input" type="search" placeholder="Имя, логин или отдел…" oninput="filterDmOptions()" /></label>
      <div id="dmUserList" class="dm-user-list">${users.map(u=>dmUserOptionHtml(u)).join("")}</div>
    </div>`,
    '<button class="btn btn-secondary" onclick="closeModal()">Отмена</button><button class="btn btn-primary" onclick="createDm()">Открыть чат</button>'
  );
  const modal=document.querySelector(".modal");
  if(modal) modal.classList.add("modal-wide");
}
function dmUserOptionHtml(u){
  const search=esc(`${u.display_name||""} ${u.login||""} ${u.department_name||""} ${u.job_title||""}`.toLowerCase());
  const meta=[u.department_name,u.job_title].filter(Boolean).map(esc).join(" · ");
  return `<label class="dm-user-option" data-search="${search}">
    <input type="radio" name="dmUser" value="${esc(u.id)}" />
    <span class="dm-user-option-body">
      <strong>${esc(u.display_name||u.login||"Пользователь")}</strong>
      ${meta?`<span class="muted">${meta}</span>`:""}
    </span>
  </label>`;
}
function filterDmOptions(){
  const q=(document.getElementById("dmSearch")?.value||"").trim().toLowerCase();
  document.querySelectorAll("#dmUserList .dm-user-option").forEach(opt=>{
    opt.style.display=(!q||(opt.dataset.search||"").includes(q))?"":"none";
  });
}
async function createDm(){
  const user_id=document.querySelector('input[name="dmUser"]:checked')?.value;
  if(!user_id) return toast("Выберите сотрудника","error");
  await openDmChannel(user_id);
}
async function openDmChannel(user_id){
  if(!user_id) return;
  if(user_id===currentUser?.id) return toast("Это ваш профиль","info");
  try{
    const ch=await api("/api/chats/channels/dm",{method:"POST",body:JSON.stringify({user_id}),dedupeKey:"create-dm"});
    closeModal();
    if (document.getElementById("chatChannelList")) {
      if (!window._chatChannels) window._chatChannels = [];
      if (!window._chatChannels.some((c) => c.id === ch.id)) window._chatChannels.unshift(ch);
      else {
        window._chatChannels = window._chatChannels.map((c) => (c.id === ch.id ? ch : c));
      }
      renderChatChannelList();
      await openChat(ch.id, ch.name);
    } else {
      sessionStorage.setItem("pendingChatChannel", ch.id);
      navigate("#chat");
    }
  }catch(e){
    toast(e.message||"Не удалось открыть личный чат","error");
  }
}
function setChatStatus(text,online){const el=document.getElementById("chatStatus");if(el){el.textContent=text;el.classList.toggle("online",online);el.classList.toggle("offline",!online);}}
async function loadOlderChat(){
  const id=window._activeChat;
  const before=window._chatOldestAt;
  if(!id || !before) return;
  const seq=window._chatOpenSeq;
  const box=document.getElementById("chatMessages");
  const btn=box?.querySelector(".load-older");
  if(btn) btn.disabled=true;
  try{
    const msgs=await api(`/api/chats/channels/${id}/messages?limit=50&before=${encodeURIComponent(before)}`);
    if(seq!==window._chatOpenSeq || window._activeChat!==id || !box) return;
    if(msgs.length){
      window._chatOldestAt=msgs[0].created_at || before;
      const html=msgs.map(chatMessageHtml).join("");
      const prevHeight=box.scrollHeight;
      const prevTop=box.scrollTop;
      if(btn) btn.insertAdjacentHTML("afterend", html);
      else box.insertAdjacentHTML("afterbegin", html);
      box.scrollTop=box.scrollHeight-prevHeight+prevTop;
      hydrateSecureImages(box);
    }
    if(msgs.length<50 && btn) btn.remove();
    else if(btn) btn.disabled=false;
  }catch(e){
    if(btn) btn.disabled=false;
    toast(e.message||"Не удалось загрузить историю","error");
  }
}

function startNotificationPolling(){clearTimeout(notificationTimer);const tick=async()=>{if(document.visibilityState==="hidden"){notificationTimer=setTimeout(tick,60000);return;}await loadNotifications();notificationTimer=setTimeout(tick,notificationBackoff);};notificationTimer=setTimeout(tick,3000);}
document.addEventListener("visibilitychange",()=>{if(document.visibilityState==="visible"){ensureNotificationAudio();loadNotifications();startNotificationPolling();}});

function setSidebarOpen(open){document.getElementById("sidebar")?.classList.toggle("is-open",open);document.getElementById("sidebarBackdrop")?.classList.toggle("hidden",!open);document.getElementById("menuBtn")?.setAttribute("aria-expanded",String(open));}
document.getElementById("menuBtn")?.addEventListener("click",()=>setSidebarOpen(!document.getElementById("sidebar")?.classList.contains("is-open")));
document.getElementById("sidebarBackdrop")?.addEventListener("click",()=>setSidebarOpen(false));
document.getElementById("mainNav")?.addEventListener("click",e=>{if(e.target.closest("a"))setSidebarOpen(false);});
document.getElementById("modalOverlay")?.addEventListener("click",e=>{if(e.target.id==="modalOverlay")closeModal();});
document.addEventListener("keydown",e=>{
  if(e.key==="Escape"){closeModal();setSidebarOpen(false);hideUserProfile();}
  focusProjectFeedSearch(e);
});
window.addEventListener("beforeunload",()=>{secureObjectUrls.forEach(URL.revokeObjectURL);if(chatSocket)chatSocket.close();});
async function hydrateSecureImages(root=document){const images=[...(root.matches?.("img[data-secure-src]:not([data-secure-loaded])")?[root]:[]),...root.querySelectorAll("img[data-secure-src]:not([data-secure-loaded])")];for(const img of images){img.dataset.secureLoaded="1";try{const url=await authBlobUrl(img.dataset.secureSrc);secureObjectUrls.add(url);img.src=url;}catch{img.remove();}}}
new MutationObserver(records=>records.forEach(r=>r.addedNodes.forEach(n=>{if(n.nodeType===1)hydrateSecureImages(n);}))).observe(document.body,{childList:true,subtree:true});
hydrateSecureImages();
initAppTheme();
