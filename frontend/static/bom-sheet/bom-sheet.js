/**
 * WireTech BOM Excel-like sheet — Univer (CDN) wrapper.
 * Exposes window.WireTechBomSheet = { mount, destroy, getDirty, markClean }
 */
(function (global) {
  "use strict";

  const CDN = {
    react: "https://cdn.jsdelivr.net/npm/react@18.3.1/umd/react.production.min.js",
    reactDom: "https://cdn.jsdelivr.net/npm/react-dom@18.3.1/umd/react-dom.production.min.js",
    rxjs: "https://cdn.jsdelivr.net/npm/rxjs@7.8.1/dist/bundles/rxjs.umd.min.js",
    echarts: "https://cdn.jsdelivr.net/npm/echarts@5.6.0/dist/echarts.min.js",
    presets: "https://cdn.jsdelivr.net/npm/@univerjs/presets@0.10.10/lib/umd/index.js",
    sheetsCore: "https://cdn.jsdelivr.net/npm/@univerjs/preset-sheets-core@0.10.10/lib/umd/index.js",
    locale: "https://cdn.jsdelivr.net/npm/@univerjs/preset-sheets-core@0.10.10/lib/umd/locales/en-US.js",
    css: "https://cdn.jsdelivr.net/npm/@univerjs/preset-sheets-core@0.10.10/lib/index.css",
  };

  let loadPromise = null;
  let instance = null;

  function loadCss(href) {
    if (document.querySelector(`link[data-bom-univer="${href}"]`)) return;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = href;
    link.dataset.bomUniver = href;
    document.head.appendChild(link);
  }

  function loadScript(src, timeoutMs) {
    return new Promise((resolve, reject) => {
      if (document.querySelector(`script[data-bom-univer="${src}"]`)) {
        resolve();
        return;
      }
      const s = document.createElement("script");
      s.src = src;
      s.async = false;
      s.dataset.bomUniver = src;
      const t = setTimeout(() => {
        s.remove();
        reject(new Error("timeout " + src));
      }, timeoutMs || 12000);
      s.onload = () => { clearTimeout(t); resolve(); };
      s.onerror = () => { clearTimeout(t); reject(new Error("Не удалось загрузить " + src)); };
      document.head.appendChild(s);
    });
  }

  function ensureUniver() {
    if (global.UniverPresets && global.UniverPresetSheetsCore && global.UniverCore) {
      return Promise.resolve();
    }
    if (loadPromise) return loadPromise;
    loadCss(CDN.css);
    loadPromise = (async () => {
      await loadScript(CDN.react, 10000);
      await loadScript(CDN.reactDom, 10000);
      // React UMD helpers for Univer
      (function (g) {
        if (!g.ReactDOM) return;
        if (!g.ReactDOM.createRoot) {
          g.ReactDOM.createRoot = function (container) {
            return { render: (el) => g.ReactDOM.render(el, container) };
          };
        }
        if (g.React && (!g.React.jsx || !g.React.jsxs)) {
          const REACT_ELEMENT_TYPE = Symbol.for("react.element");
          const RESERVED = { key: true, ref: true, __self: true, __source: true };
          const owner = g.React.__SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED?.ReactCurrentOwner;
          function jsx(type, config, maybeKey) {
            const props = {};
            let key = maybeKey != null ? String(maybeKey) : null;
            let ref = null;
            if (config) {
              if (config.key !== undefined) key = String(config.key);
              if (config.ref !== undefined) ref = config.ref;
              for (const k in config) {
                if (Object.prototype.hasOwnProperty.call(config, k) && !RESERVED[k]) props[k] = config[k];
              }
            }
            return { $$typeof: REACT_ELEMENT_TYPE, type, key, ref, props, _owner: owner?.current || null };
          }
          g.React.jsx = jsx;
          g.React.jsxs = jsx;
        }
      })(global);
      await loadScript(CDN.rxjs);
      await loadScript(CDN.echarts);
      await loadScript(CDN.presets);
      await loadScript(CDN.sheetsCore);
      await loadScript(CDN.locale);
      if (!global.UniverPresets || !global.UniverPresetSheetsCore) {
        throw new Error("Univer CDN не инициализировался");
      }
    })();
    return loadPromise;
  }

  function cellsToCellData(cells) {
    const cellData = {};
    (cells || []).forEach((cell) => {
      const r = cell.r;
      const c = cell.c;
      if (!cellData[r]) cellData[r] = {};
      const raw = cell.raw == null ? "" : String(cell.raw);
      if (raw.startsWith("=")) {
        cellData[r][c] = { f: raw, v: cell.display || "" };
      } else if (raw !== "") {
        const num = Number(raw.replace(",", "."));
        if (raw.trim() !== "" && !Number.isNaN(num) && /^-?\d/.test(raw.trim())) {
          cellData[r][c] = { v: num };
        } else {
          cellData[r][c] = { v: raw };
        }
      }
    });
    return cellData;
  }

  function applyReadonly(fWorkbook, canEditMap, colCount, canEditSheet) {
    try {
      const sheet = fWorkbook.getActiveSheet();
      if (!sheet) return;
      for (let c = 0; c < colCount; c++) {
        const allowed = canEditSheet && canEditMap[String(c)] !== false;
        if (!allowed) {
          // protect column range (best-effort; API varies by version)
          try {
            sheet.getRange(0, c, 5000, 1)?.protectPermission?.({ allowEdit: false });
          } catch (_e) { /* ignore */ }
        }
      }
    } catch (_e) { /* ignore */ }
  }

  async function mount(opts) {
    const {
      container,
      sheet,
      onDirty,
      onSaveRequest,
    } = opts || {};
    if (!container) throw new Error("container required");
    await destroy();
    await ensureUniver();

    const { createUniver } = global.UniverPresets;
    const { LocaleType, mergeLocales } = global.UniverCore;
    const { UniverSheetsCorePreset } = global.UniverPresetSheetsCore;
    const localePack = global.UniverPresetSheetsCoreEnUS || {};

    container.innerHTML = "";
    const host = document.createElement("div");
    host.className = "bom-univer-host";
    host.style.width = "100%";
    host.style.height = "100%";
    host.style.minHeight = "520px";
    container.appendChild(host);

    const rowCount = Math.max(sheet.row_count || 50, 40);
    const colCount = Math.max(sheet.col_count || 20, 15);
    const cellData = cellsToCellData(sheet.cells);

    const { univerAPI, univer } = createUniver({
      locale: LocaleType.EN_US,
      locales: { [LocaleType.EN_US]: mergeLocales(localePack) },
      presets: [
        UniverSheetsCorePreset({
          container: host,
          header: false,
          footer: false,
          toolbar: true,
          formulaBar: true,
        }),
      ],
    });

    const workbookData = {
      id: "bom-" + (sheet.supplier_id || "sheet"),
      name: sheet.supplier_name || "BOM",
      appVersion: "1.0.0",
      sheets: {
        sheet1: {
          id: "sheet1",
          name: sheet.supplier_name || "Spec",
          rowCount,
          columnCount: colCount,
          cellData,
          freeze: { xSplit: 3, ySplit: 1, startRow: 1, startColumn: 3 },
        },
      },
      sheetOrder: ["sheet1"],
    };

    univerAPI.createWorkbook(workbookData);
    const fWorkbook = univerAPI.getActiveWorkbook();
    applyReadonly(fWorkbook, sheet.can_edit_map || {}, colCount, !!sheet.can_edit);

    const dirty = { cells: new Map(), timer: null };

    function queueDirty(r, c, raw, display) {
      dirty.cells.set(`${r}:${c}`, { r, c, raw, display });
      if (typeof onDirty === "function") onDirty(dirty.cells.size);
      if (dirty.timer) clearTimeout(dirty.timer);
      dirty.timer = setTimeout(() => {
        if (typeof onSaveRequest === "function") onSaveRequest();
      }, 900);
    }

    // Listen command / selection changes — Facade commandExecuted
    let disposable = null;
    try {
      disposable = univerAPI.addEvent(univerAPI.Event.CommandExecuted, (params) => {
        try {
          const id = params?.id || params?.command?.id || "";
          if (!/set-range|set.range|mutation|formula|clipboard|autofill|paste/i.test(String(id))) return;
          const active = fWorkbook?.getActiveSheet?.();
          const range = active?.getSelection?.()?.getActiveRange?.() || active?.getActiveRange?.();
          if (!range) return;
          const startRow = range.getRow?.() ?? range.startRow ?? 0;
          const startCol = range.getColumn?.() ?? range.startColumn ?? 0;
          const h = range.getHeight?.() ?? 1;
          const w = range.getWidth?.() ?? 1;
          for (let i = 0; i < h; i++) {
            for (let j = 0; j < w; j++) {
              const r = startRow + i;
              const c = startCol + j;
              const cell = active.getRange(r, c)?.getCellData?.() || active.getRange(r, c, 1, 1)?.getCellData?.();
              const raw = cell?.f ? cell.f : (cell?.v != null ? String(cell.v) : "");
              const display = cell?.v != null ? String(cell.v) : (cell?.t != null ? String(cell.t) : "");
              queueDirty(r, c, raw, display);
            }
          }
        } catch (_e) { /* ignore */ }
      });
    } catch (_e) {
      // Fallback: periodic snapshot of changed cells is handled by flushAll below
    }

    instance = {
      univer,
      univerAPI,
      fWorkbook,
      dirty,
      disposable,
      sheet,
      host,
      container,
      getDirtyCells() {
        return [...dirty.cells.values()];
      },
      markClean() {
        dirty.cells.clear();
        if (typeof onDirty === "function") onDirty(0);
      },
      async flushAll() {
        // Snapshot entire used range as safety net
        try {
          const active = fWorkbook.getActiveSheet();
          const maxR = sheet.row_count || 100;
          const maxC = sheet.col_count || 30;
          for (let r = 0; r < maxR; r++) {
            for (let c = 0; c < maxC; c++) {
              const cell = active.getRange(r, c)?.getCellData?.();
              if (!cell) continue;
              const raw = cell.f ? cell.f : (cell.v != null ? String(cell.v) : "");
              if (raw === "" && !cell.f) continue;
              const display = cell.v != null ? String(cell.v) : "";
              dirty.cells.set(`${r}:${c}`, { r, c, raw, display });
            }
          }
        } catch (_e) { /* ignore */ }
        return [...dirty.cells.values()];
      },
    };

    // Ctrl+S
    host.addEventListener("keydown", (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s") {
        ev.preventDefault();
        if (typeof onSaveRequest === "function") onSaveRequest(true);
      }
    });

    return instance;
  }

  async function destroy() {
    if (!instance) return;
    try {
      if (instance.dirty?.timer) clearTimeout(instance.dirty.timer);
      instance.disposable?.dispose?.();
      instance.univerAPI?.disposeUnit?.(instance.fWorkbook?.getId?.());
      instance.univer?.dispose?.();
    } catch (_e) { /* ignore */ }
    if (instance.container) instance.container.innerHTML = "";
    instance = null;
  }

  function getInstance() {
    return instance;
  }

  global.WireTechBomSheet = { mount, destroy, getInstance, ensureUniver };
})(window);
