/* Перетаскивание файлов в существующие поля загрузки.
   Логику загрузки не меняет: файлы кладутся в тот же <input type="file">
   и вызывается его change — работают все прежние обработчики.
   Выключить: localStorage.setItem("wtDropzone", "off") или window.WT_DROPZONE_OFF = true. */
(function () {
  "use strict";

  const ZONE_CLASS = "wt-dz-zone";
  const BOX_CLASS = "wt-dz";
  const OVER_CLASS = "is-dz-over";
  const DRAGGING_CLASS = "wt-dz-dragging";

  function turnedOff() {
    try {
      if (window.WT_DROPZONE_OFF === true) return true;
      return localStorage.getItem("wtDropzone") === "off";
    } catch (_) {
      return false;
    }
  }

  function supported() {
    try {
      const desc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "files");
      if (!desc || typeof desc.set !== "function") return false;
      const dt = new DataTransfer();
      return !!dt && !!dt.items && typeof dt.items.add === "function";
    } catch (_) {
      return false;
    }
  }

  function notify(message, type) {
    if (typeof window.toast === "function") window.toast(message, type || "info");
  }

  function hasFiles(event) {
    const dt = event.dataTransfer;
    if (!dt) return false;
    const types = dt.types ? Array.from(dt.types) : [];
    return types.indexOf("Files") !== -1;
  }

  function asElement(node) {
    if (node instanceof Element) return node;
    return node && node.parentElement instanceof Element ? node.parentElement : null;
  }

  function zoneOf(node) {
    const el = asElement(node);
    return el ? el.closest("." + ZONE_CLASS) : null;
  }

  function isVisible(el) {
    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  }

  function acceptOk(input, file) {
    const raw = (input.getAttribute("accept") || "").trim();
    if (!raw) return true;
    const name = (file.name || "").toLowerCase();
    const mime = (file.type || "").toLowerCase();
    return raw
      .split(",")
      .map((s) => s.trim().toLowerCase())
      .filter(Boolean)
      .some((rule) => {
        if (rule.charAt(0) === ".") return name.endsWith(rule);
        if (rule.endsWith("/*")) return !!mime && mime.indexOf(rule.slice(0, -1)) === 0;
        return mime === rule;
      });
  }

  function hasFolder(dt) {
    if (!dt || !dt.items) return false;
    return Array.from(dt.items).some((item) => {
      if (item.kind !== "file" || typeof item.webkitGetAsEntry !== "function") return false;
      try {
        const entry = item.webkitGetAsEntry();
        return !!entry && entry.isDirectory;
      } catch (_) {
        return false;
      }
    });
  }

  function applyFiles(input, files) {
    const dropped = Array.from(files || []);
    if (!dropped.length) return;
    if (input.disabled) {
      notify("Сейчас нельзя прикрепить файл: поле недоступно", "error");
      return;
    }
    const good = dropped.filter((f) => acceptOk(input, f));
    if (!good.length) {
      const accept = input.getAttribute("accept") || "";
      notify(accept ? `Формат не подходит. Нужно: ${accept}` : "Формат файла не подходит", "error");
      return;
    }
    const use = input.multiple ? good : good.slice(0, 1);
    try {
      const dt = new DataTransfer();
      use.forEach((f) => dt.items.add(f));
      input.files = dt.files;
    } catch (_) {
      notify("Не удалось прикрепить перетаскиванием — выберите файл кнопкой", "error");
      return;
    }
    input.dispatchEvent(new Event("change", { bubbles: true }));
    const skipped = dropped.length - use.length;
    if (skipped > 0) {
      const names = use.map((f) => f.name).join(", ");
      notify(input.multiple
        ? `Часть файлов не подошла по формату (${skipped}). Взято: ${names}`
        : `Можно только один файл. Взято: ${names}`, "info");
    }
  }

  let hintEl = null;

  function showHint(text) {
    if (!hintEl) {
      hintEl = document.createElement("div");
      hintEl.className = "wt-dz-hint";
      document.body.appendChild(hintEl);
    }
    hintEl.textContent = text;
    hintEl.classList.add("is-on");
  }

  function hideHint() {
    if (hintEl) hintEl.classList.remove("is-on");
  }

  function bindZone(el, input, opts) {
    if (el.__dzBound) return;
    el.__dzBound = true;
    el.classList.add(ZONE_CLASS);
    let depth = 0;

    el.addEventListener("dragenter", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depth += 1;
      el.classList.add(OVER_CLASS);
      showHint(input.multiple ? "Отпустите файлы, чтобы прикрепить" : "Отпустите файл, чтобы прикрепить");
    });

    el.addEventListener("dragover", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
    });

    el.addEventListener("dragleave", (e) => {
      if (!hasFiles(e)) return;
      depth -= 1;
      if (depth <= 0) {
        depth = 0;
        el.classList.remove(OVER_CLASS);
      }
    });

    el.addEventListener("drop", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      e.stopPropagation();
      depth = 0;
      el.classList.remove(OVER_CLASS);
      hideHint();
      if (hasFolder(e.dataTransfer)) {
        notify("Папки не поддерживаются — перетащите сами файлы", "error");
        return;
      }
      applyFiles(input, e.dataTransfer ? e.dataTransfer.files : null);
    });

    if (opts && opts.clickable) {
      const openPicker = () => {
        if (!input.disabled) input.click();
      };
      el.addEventListener("click", openPicker);
      el.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          openPicker();
        }
      });
    }
  }

  function buildBox(input, clickable) {
    const box = document.createElement("div");
    box.className = BOX_CLASS;

    const icon = document.createElement("span");
    icon.className = "wt-dz-ico";
    icon.textContent = "⤓";

    const text = document.createElement("span");
    text.className = "wt-dz-text";
    text.textContent = input.multiple ? "Перетащите файлы сюда" : "Перетащите файл сюда";

    const hint = document.createElement("small");
    hint.textContent = "или нажмите, чтобы выбрать на диске";
    text.appendChild(hint);

    box.appendChild(icon);
    box.appendChild(text);
    box.title = "Перетащите файл или нажмите, чтобы выбрать";
    if (clickable) {
      box.setAttribute("role", "button");
      box.setAttribute("tabindex", "0");
    }
    return box;
  }

  function canInsertSibling(parent) {
    if (!parent || !(parent instanceof Element)) return false;
    if (/^(TR|TBODY|THEAD|TFOOT|TABLE|SELECT|UL|OL|DL)$/.test(parent.tagName)) return false;
    let display = "";
    try {
      display = getComputedStyle(parent).display || "";
    } catch (_) {
      return false;
    }
    return display.indexOf("grid") === -1 && display.indexOf("table") !== 0;
  }

  /* Компактные поля ввода: бокс не рисуем, зоной делаем весь блок вокруг. */
  const QUIET_ZONES = [
    { selector: ".chat-compose", up: true },
    { selector: ".dimash-compose", up: true },
    { selector: ".project-feed-reply-form", up: false },
    { selector: ".project-feed-composer", up: false },
  ];

  /* Куда цеплять зону и нужен ли статичный бокс. */
  function planFor(input) {
    for (const quiet of QUIET_ZONES) {
      const found = input.closest(quiet.selector);
      if (!found) continue;
      const zone = quiet.up ? found.parentElement || found : found;
      return { zone, box: false };
    }

    const label = input.closest("label");
    if (label) {
      const inputHidden = input.hidden || input.classList.contains("hidden") || !isVisible(input);
      if (!inputHidden) return { zone: label, box: true, boxParent: label, boxAfter: input, clickable: false };
      if (canInsertSibling(label.parentElement)) {
        return { zone: label, box: true, boxParent: label.parentElement, boxAfter: label, clickable: true };
      }
      return { zone: label, box: false };
    }

    const trigger = triggerFor(input);
    if (trigger) {
      if (canInsertSibling(trigger.parentElement)) {
        return { zone: trigger, box: true, boxParent: trigger.parentElement, boxAfter: trigger, clickable: true };
      }
      return { zone: trigger, box: false };
    }

    if (!isVisible(input)) return null;
    const parent = input.parentElement;
    if (!parent) return null;
    if (canInsertSibling(parent)) {
      return { zone: parent, box: true, boxParent: parent, boxAfter: input, clickable: false };
    }
    return { zone: parent, box: false };
  }

  /* Кнопка, которая открывает этот input (например onclick="...('id').click()"). */
  function triggerFor(input) {
    const id = input.id;
    if (!id || !input.parentElement) return null;
    try {
      const explicit = document.querySelector(`[data-dz-for="${id}"]`);
      if (explicit) return explicit;
    } catch (_) {
      /* нестандартный id — ищем дальше по onclick */
    }
    const buttons = input.parentElement.querySelectorAll("button, .btn");
    for (const btn of buttons) {
      const onclick = btn.getAttribute("onclick") || "";
      if (onclick.indexOf(id) !== -1) return btn;
    }
    return null;
  }

  function prettySize(bytes) {
    const n = Number(bytes) || 0;
    if (n < 1024) return n + " Б";
    if (n < 1024 * 1024) return (n / 1024).toFixed(0) + " КБ";
    return (n / 1024 / 1024).toFixed(1) + " МБ";
  }

  /* Список выбранных, но ещё не загруженных файлов: клик — посмотреть, что именно выбрано. */
  function renderSelected(input) {
    const list = input.__dzFiles;
    if (!list) return;
    const files = Array.from(input.files || []);
    list.textContent = "";
    if (!files.length) {
      list.classList.remove("is-on");
      return;
    }
    list.classList.add("is-on");
    const caption = document.createElement("span");
    caption.className = "wt-dz-files-cap";
    caption.textContent = files.length > 1 ? "Выбрано (нажмите, чтобы посмотреть):" : "Выбран файл (нажмите, чтобы посмотреть):";
    list.appendChild(caption);
    files.forEach((file) => {
      const row = document.createElement("div");
      row.className = "wt-dz-file";

      const link = document.createElement("button");
      link.type = "button";
      link.className = "wt-dz-file-name";
      link.title = "Открыть файл, чтобы проверить";
      link.textContent = "📄 " + file.name;
      link.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (typeof window.openLocalFilePreview === "function") window.openLocalFilePreview(file);
      });

      const size = document.createElement("small");
      size.className = "wt-dz-file-size";
      size.textContent = prettySize(file.size);

      row.appendChild(link);
      row.appendChild(size);
      list.appendChild(row);
    });
  }

  function attachSelectedList(input, afterNode, parent) {
    if (input.__dzFiles || !parent) return;
    const list = document.createElement("div");
    list.className = "wt-dz-files";
    /* Внутри label клик по имени не должен открывать выбор файла заново. */
    list.addEventListener("click", (e) => e.stopPropagation());
    list.__dzLive = true;
    parent.insertBefore(list, afterNode ? afterNode.nextSibling : null);
    input.__dzFiles = list;
    input.addEventListener("change", () => renderSelected(input));
    renderSelected(input);
  }

  const enhanced = new WeakSet();

  function enhance(input) {
    if (enhanced.has(input)) return;
    enhanced.add(input);
    if (input.hasAttribute("capture")) return;
    if (input.closest('[data-dz="off"]')) return;

    const plan = planFor(input);
    if (!plan || !plan.zone) return;
    bindZone(plan.zone, input, {});
    if (!plan.box || !plan.boxParent) {
      attachSelectedList(input, input, input.parentElement);
      return;
    }
    const box = buildBox(input, plan.clickable);
    plan.boxParent.insertBefore(box, plan.boxAfter ? plan.boxAfter.nextSibling : null);
    bindZone(box, input, { clickable: plan.clickable });
    attachSelectedList(input, box, plan.boxParent);
  }

  /* Разметка могла попасть в DOM копированием innerHTML — такие боксы мертвы, убираем. */
  function dropStaleMarkup() {
    for (const box of document.querySelectorAll("." + BOX_CLASS)) {
      if (!box.__dzBound) box.remove();
    }
    for (const list of document.querySelectorAll(".wt-dz-files")) {
      if (!list.__dzLive) list.remove();
    }
    for (const zone of document.querySelectorAll("." + ZONE_CLASS)) {
      if (!zone.__dzBound) zone.classList.remove(ZONE_CLASS, OVER_CLASS);
    }
  }

  function scan() {
    dropStaleMarkup();
    const inputs = document.querySelectorAll('input[type="file"]');
    for (const input of inputs) {
      try {
        enhance(input);
      } catch (_) {
        /* одно поле не помешает остальным */
      }
    }
  }

  let queued = false;
  function schedule() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      try {
        scan();
      } catch (_) {}
    });
  }

  let windowDepth = 0;
  let lastMiss = 0;

  function bindDocument() {
    document.addEventListener("dragenter", (e) => {
      if (!hasFiles(e)) return;
      windowDepth += 1;
      document.body.classList.add(DRAGGING_CLASS);
    });

    document.addEventListener("dragleave", (e) => {
      if (!hasFiles(e)) return;
      windowDepth -= 1;
      if (windowDepth <= 0) {
        windowDepth = 0;
        document.body.classList.remove(DRAGGING_CLASS);
        hideHint();
      }
    });

    document.addEventListener("dragend", () => {
      windowDepth = 0;
      document.body.classList.remove(DRAGGING_CLASS);
      hideHint();
    });

    /* Без preventDefault браузер открыл бы файл вместо страницы и потерял бы форму. */
    document.addEventListener("dragover", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = zoneOf(e.target) ? "copy" : "none";
    });

    document.addEventListener("drop", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      windowDepth = 0;
      document.body.classList.remove(DRAGGING_CLASS);
      hideHint();
      if (zoneOf(e.target)) return;
      const now = Date.now();
      if (now - lastMiss > 3000) {
        lastMiss = now;
        notify("Файл не прикреплён: перетащите его в область загрузки", "info");
      }
    });
  }

  function start() {
    if (turnedOff() || !supported()) return;
    bindDocument();
    scan();
    try {
      new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true });
    } catch (_) {}
    window.wtDropzone = { refresh: schedule };
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start, { once: true });
  } else {
    start();
  }
})();
