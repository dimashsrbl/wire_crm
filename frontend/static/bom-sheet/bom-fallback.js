/**
 * Excel-like BOM grid (local fallback).
 * Features: arrows, formula bar, paste/copy, range select, fill-handle series (1,2,3…),
 * Ctrl+D / Ctrl+R, Delete clear, formula autofill with relative refs.
 */
(function (global) {
  "use strict";

  function colLetter(idx) {
    let n = idx;
    let s = "";
    do {
      s = String.fromCharCode(65 + (n % 26)) + s;
      n = Math.floor(n / 26) - 1;
    } while (n >= 0);
    return s;
  }

  function parseRef(ref) {
    const m = String(ref).trim().toUpperCase().replace(/\$/g, "").match(/^([A-Z]+)(\d+)$/);
    if (!m) return null;
    let col = 0;
    for (const ch of m[1]) col = col * 26 + (ch.charCodeAt(0) - 64);
    return { r: Number(m[2]) - 1, c: col - 1 };
  }

  function shiftFormula(raw, dRow, dCol) {
    if (!raw || !String(raw).startsWith("=")) return raw;
    return String(raw).replace(/(\$?)([A-Z]+)(\$?)(\d+)/gi, (full, absC, letters, absR, rowStr) => {
      let col = 0;
      const L = letters.toUpperCase();
      for (const ch of L) col = col * 26 + (ch.charCodeAt(0) - 64);
      col -= 1;
      let row = Number(rowStr) - 1;
      if (!absC) col += dCol;
      if (!absR) row += dRow;
      if (col < 0 || row < 0) return full;
      return `${absC}${colLetter(col)}${absR}${row + 1}`;
    });
  }

  function toNum(v) {
    if (v == null || v === "") return NaN;
    if (typeof v === "number") return Number.isFinite(v) ? v : NaN;
    const n = Number(String(v).trim().replace(/\s/g, "").replace(",", "."));
    return Number.isFinite(n) ? n : NaN;
  }

  function splitArgs(argStr) {
    const out = [];
    let cur = "";
    let depth = 0;
    for (let i = 0; i < argStr.length; i++) {
      const ch = argStr[i];
      if (ch === "(") depth += 1;
      else if (ch === ")") depth -= 1;
      if (ch === "," && depth === 0) {
        if (cur.trim()) out.push(cur.trim());
        cur = "";
        continue;
      }
      cur += ch;
    }
    if (cur.trim()) out.push(cur.trim());
    return out;
  }

  function sumRange(rangeTok, getRaw, depth) {
    const [a, b] = String(rangeTok).split(":");
    const A = parseRef(a);
    const B = parseRef(b);
    if (!A || !B) throw new Error("ref");
    let total = 0;
    for (let r = Math.min(A.r, B.r); r <= Math.max(A.r, B.r); r++) {
      for (let c = Math.min(A.c, B.c); c <= Math.max(A.c, B.c); c++) {
        const n = toNum(evaluate(getRaw(r, c), getRaw, (depth || 0) + 1));
        if (!Number.isNaN(n)) total += n;
      }
    }
    return total;
  }

  function collectNums(arg, getRaw, depth) {
    if (arg.includes(":")) {
      const [a, b] = arg.split(":");
      const A = parseRef(a);
      const B = parseRef(b);
      if (!A || !B) return [];
      const nums = [];
      for (let r = Math.min(A.r, B.r); r <= Math.max(A.r, B.r); r++) {
        for (let c = Math.min(A.c, B.c); c <= Math.max(A.c, B.c); c++) {
          const n = toNum(evaluate(getRaw(r, c), getRaw, (depth || 0) + 1));
          if (!Number.isNaN(n)) nums.push(n);
        }
      }
      return nums;
    }
    const n = toNum(evalFormulaBody(arg, getRaw, (depth || 0) + 1));
    return Number.isNaN(n) ? [] : [n];
  }

  function callFn(fn, args, getRaw, depth) {
    const name = String(fn || "").toUpperCase();
    if (name === "SUM") {
      let total = 0;
      for (const a of args) {
        if (a.includes(":")) total += sumRange(a, getRaw, depth);
        else {
          const n = toNum(evalFormulaBody(a, getRaw, (depth || 0) + 1));
          if (!Number.isNaN(n)) total += n;
        }
      }
      return total;
    }
    if (name === "AVERAGE" || name === "AVG") {
      const nums = args.flatMap((a) => collectNums(a, getRaw, depth));
      if (!nums.length) return 0;
      return nums.reduce((s, n) => s + n, 0) / nums.length;
    }
    if (name === "MIN") {
      const nums = args.flatMap((a) => collectNums(a, getRaw, depth));
      return nums.length ? Math.min(...nums) : 0;
    }
    if (name === "MAX") {
      const nums = args.flatMap((a) => collectNums(a, getRaw, depth));
      return nums.length ? Math.max(...nums) : 0;
    }
    if (name === "ABS") {
      const n = toNum(evalFormulaBody(args[0] || "0", getRaw, (depth || 0) + 1));
      return Number.isNaN(n) ? 0 : Math.abs(n);
    }
    if (name === "ROUND") {
      const n = toNum(evalFormulaBody(args[0] || "0", getRaw, (depth || 0) + 1));
      const d = toNum(evalFormulaBody(args[1] || "0", getRaw, (depth || 0) + 1));
      if (Number.isNaN(n)) return 0;
      const digits = Number.isNaN(d) ? 0 : Math.max(0, Math.min(10, Math.floor(d)));
      const f = 10 ** digits;
      return Math.round(n * f) / f;
    }
    if (name === "IF") {
      const condRaw = (args[0] || "0").trim();
      const cond = evalCondition(condRaw, getRaw, depth);
      const branch = cond ? (args[1] || "0") : (args[2] != null ? args[2] : "0");
      return evalFormulaBody(branch, getRaw, (depth || 0) + 1);
    }
    throw new Error("fn");
  }

  function evalCondition(expr, getRaw, depth) {
    const s = String(expr || "").trim();
    const m = s.match(/^(.*?)(<=|>=|<>|=|<|>)(.*)$/);
    if (!m) {
      const n = toNum(evalFormulaBody(s, getRaw, (depth || 0) + 1));
      return !Number.isNaN(n) && n !== 0;
    }
    const left = toNum(evalFormulaBody(m[1].trim(), getRaw, (depth || 0) + 1));
    const right = toNum(evalFormulaBody(m[3].trim(), getRaw, (depth || 0) + 1));
    const op = m[2];
    if (Number.isNaN(left) || Number.isNaN(right)) return false;
    if (op === "=") return left === right;
    if (op === "<>") return left !== right;
    if (op === "<") return left < right;
    if (op === ">") return left > right;
    if (op === "<=") return left <= right;
    if (op === ">=") return left >= right;
    return false;
  }

  function evalArithmetic(expr) {
    const s = String(expr || "").replace(/\s+/g, "");
    if (!s) return 0;
    if (!/^[\d.+\-*/()]+$/.test(s)) throw new Error("bad");
    let i = 0;
    function peek() {
      return s[i];
    }
    function eat(ch) {
      if (peek() === ch) {
        i += 1;
        return true;
      }
      return false;
    }
    function parseNumber() {
      const start = i;
      while (i < s.length && /[0-9.]/.test(s[i])) i += 1;
      if (start === i) throw new Error("num");
      const n = Number(s.slice(start, i));
      if (!Number.isFinite(n)) throw new Error("nan");
      return n;
    }
    function parseFactor() {
      if (eat("+")) return parseFactor();
      if (eat("-")) return -parseFactor();
      if (eat("(")) {
        const v = parseExpr();
        if (!eat(")")) throw new Error(")");
        return v;
      }
      return parseNumber();
    }
    function parseTerm() {
      let v = parseFactor();
      while (peek() === "*" || peek() === "/") {
        const op = peek();
        i += 1;
        const r = parseFactor();
        v = op === "*" ? v * r : v / r;
      }
      return v;
    }
    function parseExpr() {
      let v = parseTerm();
      while (peek() === "+" || peek() === "-") {
        const op = peek();
        i += 1;
        const r = parseTerm();
        v = op === "+" ? v + r : v - r;
      }
      return v;
    }
    const val = parseExpr();
    if (i !== s.length) throw new Error("trail");
    if (!Number.isFinite(val)) throw new Error("nan");
    return val;
  }

  function evalFormulaBody(expr, getRaw, depth) {
    if ((depth || 0) > 40) return "#CYCLE";
    let s = String(expr || "").trim();
    if (!s) return 0;

    // Innermost functions first: SUM(...), ROUND(...), IF(...), ...
    for (let guard = 0; guard < 80; guard++) {
      const m = s.match(/(SUM|AVERAGE|AVG|MIN|MAX|ROUND|ABS|IF)\s*\(([^()]*)\)/i);
      if (!m) break;
      const val = callFn(m[1], splitArgs(m[2]), getRaw, depth);
      s = s.slice(0, m.index) + String(val) + s.slice(m.index + m[0].length);
    }

    const replaced = s.replace(/\$?[A-Z]+\$?\d+/gi, (ref) => {
      const p = parseRef(ref);
      if (!p) return "0";
      const v = toNum(evaluate(getRaw(p.r, p.c), getRaw, (depth || 0) + 1));
      return Number.isNaN(v) ? "0" : String(v);
    });
    return evalArithmetic(replaced);
  }

  function evaluate(raw, getRaw, depth) {
    if (raw == null) return "";
    const s = String(raw).trim();
    if (!s.startsWith("=")) return s;
    if ((depth || 0) > 40) return "#CYCLE";
    try {
      const val = evalFormulaBody(s.slice(1), getRaw, depth || 0);
      if (val === "#CYCLE") return "#CYCLE";
      if (typeof val === "number" && Number.isFinite(val)) {
        // trim float noise for display
        const t = Math.round(val * 1e10) / 1e10;
        return String(t);
      }
      return String(val);
    } catch (_e) {
      return "#ERR";
    }
  }

  /** Detect numeric series step from values along a line. */
  function seriesStep(values) {
    const nums = values.map((v) => {
      const t = String(v ?? "").trim().replace(",", ".");
      if (t === "" || t.startsWith("=")) return null;
      const n = Number(t);
      return Number.isFinite(n) ? n : null;
    });
    if (nums.some((n) => n == null)) return null;
    if (nums.length === 1) return 1;
    const steps = [];
    for (let i = 1; i < nums.length; i++) steps.push(nums[i] - nums[i - 1]);
    const first = steps[0];
    if (steps.every((s) => Math.abs(s - first) < 1e-9)) return first;
    return null;
  }

  function normalizeRange(a, b) {
    return {
      r0: Math.min(a.r, b.r),
      r1: Math.max(a.r, b.r),
      c0: Math.min(a.c, b.c),
      c1: Math.max(a.c, b.c),
    };
  }

  async function mount(opts) {
    const { container, sheet, onDirty, onSaveRequest, onInsertColumn, onDeleteColumn } = opts || {};
    const rowCount = Math.max(sheet.row_count || 40, 30);
    const colCount = Math.max(sheet.col_count || 20, 12);
    const canEditMap = sheet.can_edit_map || {};
    const canManageSheet = !!sheet.can_edit;
    const canEditCells = !!(sheet.can_edit_cells || sheet.can_edit);
    const canEditSheet = canEditCells; // cell edits / paint / save UX
    const hiddenCols = new Set((sheet.hidden_col_indices || []).map(Number));
    const colMeta = {};
    (sheet.columns || []).forEach((c) => {
      colMeta[Number(c.col_index)] = c;
    });
    function isColHidden(c) {
      return hiddenCols.has(Number(c));
    }
    function nextVisibleCol(from, dir) {
      let c = from;
      for (let i = 0; i < colCount; i++) {
        c += dir;
        if (c < 0 || c >= colCount) return from;
        if (!isColHidden(c)) return c;
      }
      return from;
    }
    const posLots = (sheet.columns || [])
      .filter((c) => c.kind === "lot" && c.is_position)
      .sort((a, b) => a.col_index - b.col_index);
    const otherLots = (sheet.columns || [])
      .filter((c) => c.kind === "lot" && !c.is_position)
      .sort((a, b) => a.col_index - b.col_index);
    const data = {};
    (sheet.cells || []).forEach((cell) => {
      data[`${cell.r}:${cell.c}`] = {
        raw: cell.raw || "",
        display: cell.display || "",
        fill: cell.fill || "",
      };
    });

    const COLOR_PALETTE = [
      { hex: "", title: "Без заливки" },
      { hex: "#FFF2CC", title: "Жёлтый" },
      { hex: "#FCE4D6", title: "Оранжевый" },
      { hex: "#F8CBAD", title: "Персик" },
      { hex: "#FFC7CE", title: "Розовый" },
      { hex: "#E2EFDA", title: "Зелёный" },
      { hex: "#C6EFCE", title: "Светло-зелёный" },
      { hex: "#DDEBF7", title: "Голубой" },
      { hex: "#BDD7EE", title: "Синий" },
      { hex: "#D9E2F3", title: "Сиреневый" },
      { hex: "#E4DFEC", title: "Фиолетовый" },
      { hex: "#F2F2F2", title: "Серый" },
    ];

    const dirty = new Map();
    let anchor = { r: 1, c: 0 };
    let focus = { r: 1, c: 0 };
    let editing = false;
    let selecting = false;
    let filling = null; // { from, pointer } — автозаполнение
    let clipboard = null;
    let suppressSaveTimer = false;
    const undoStack = [];
    const redoStack = [];
    const MAX_UNDO = 80;
    let undoGroup = null; // array while batching
    let onUndoState = typeof opts.onUndoState === "function" ? opts.onUndoState : null;
    let colorScope = "selection"; // selection | row | col
    let lastPaintColor = "#FFF2CC";

    function notifyUndoState() {
      if (onUndoState) onUndoState({ undo: undoStack.length, redo: redoStack.length });
    }

    function pushUndo(entries) {
      const cleaned = (entries || []).filter(
        (e) => (e.before || "") !== (e.after || "") || (e.beforeFill || "") !== (e.afterFill || "")
      );
      if (!cleaned.length) return;
      undoStack.push(cleaned);
      if (undoStack.length > MAX_UNDO) undoStack.shift();
      redoStack.length = 0;
      notifyUndoState();
    }

    function sel() {
      return normalizeRange(anchor, focus);
    }

    function inSel(r, c) {
      const s = sel();
      return r >= s.r0 && r <= s.r1 && c >= s.c0 && c <= s.c1;
    }

    function canWrite(r, c) {
      if (!canEditCells) return false;
      if (isColHidden(c)) return false;
      if (canEditMap[String(c)] === false) return false;
      if (canEditMap[String(c)] === true) return true;
      // Нет явной метки — только полные права на структуру (описание/PN и т.п.)
      return canManageSheet;
    }

    function getRaw(r, c) {
      return data[`${r}:${c}`]?.raw ?? "";
    }

    function getFill(r, c) {
      return data[`${r}:${c}`]?.fill || "";
    }

    function displayOf(r, c) {
      const raw = getRaw(r, c);
      if (!raw) return "";
      if (raw.startsWith("=")) return evaluate(raw, getRaw);
      return raw;
    }

    function markDirtyCell(r, c) {
      const key = `${r}:${c}`;
      const cell = data[key] || { raw: "", display: "", fill: "" };
      dirty.set(key, {
        r,
        c,
        raw: cell.raw || "",
        display: cell.display || "",
        fill: cell.fill || "",
      });
      if (typeof onDirty === "function") onDirty(dirty.size);
    }

    function setCell(r, c, raw, opts) {
      if (!canWrite(r, c)) return;
      const key = `${r}:${c}`;
      const prev = getRaw(r, c);
      const prevFill = getFill(r, c);
      const next = raw || "";
      if (!opts?.fromHistory && prev !== next) {
        const entry = {
          r,
          c,
          before: prev,
          after: next,
          beforeFill: prevFill,
          afterFill: prevFill,
        };
        if (undoGroup) undoGroup.push(entry);
        else pushUndo([entry]);
      }
      const display = next.startsWith("=")
        ? evaluate(next, (rr, cc) => (rr === r && cc === c ? next : getRaw(rr, cc)))
        : next;
      if (!next && !prevFill) {
        delete data[key];
      } else {
        data[key] = { raw: next, display, fill: prevFill };
      }
      markDirtyCell(r, c);
      if (!opts?.silent) scheduleSave();
    }

    function setCellFill(r, c, fill, opts) {
      if (!canWrite(r, c)) return;
      const key = `${r}:${c}`;
      const prevRaw = getRaw(r, c);
      const prevFill = getFill(r, c);
      const nextFill = fill || "";
      if (prevFill === nextFill) return;
      if (!opts?.fromHistory) {
        const entry = {
          r,
          c,
          before: prevRaw,
          after: prevRaw,
          beforeFill: prevFill,
          afterFill: nextFill,
        };
        if (undoGroup) undoGroup.push(entry);
        else pushUndo([entry]);
      }
      const display = data[key]?.display || prevRaw;
      if (!prevRaw && !nextFill) {
        delete data[key];
      } else {
        data[key] = { raw: prevRaw, display, fill: nextFill };
      }
      markDirtyCell(r, c);
      if (!opts?.silent) scheduleSave();
    }

    function targetsForColorScope() {
      const s = sel();
      const out = [];
      if (colorScope === "row") {
        for (let c = 0; c < colCount; c++) out.push({ r: focus.r, c });
      } else if (colorScope === "col") {
        for (let r = 0; r < rowCount; r++) out.push({ r, c: focus.c });
      } else {
        for (let r = s.r0; r <= s.r1; r++) {
          for (let c = s.c0; c <= s.c1; c++) out.push({ r, c });
        }
      }
      return out;
    }

    function applyColor(hex, forceScope) {
      if (!canEditSheet) return;
      const scope = forceScope || colorScope;
      lastPaintColor = hex || "";
      const targets = [];
      if (scope === "row") {
        for (let c = 0; c < colCount; c++) targets.push({ r: focus.r, c });
      } else if (scope === "col") {
        for (let r = 0; r < rowCount; r++) targets.push({ r, c: focus.c });
      } else {
        const s = sel();
        for (let r = s.r0; r <= s.r1; r++) {
          for (let c = s.c0; c <= s.c1; c++) targets.push({ r, c });
        }
      }
      batch(() => {
        targets.forEach(({ r, c }) => setCellFill(r, c, hex, { silent: true }));
      });
    }

    function paintWholeColumn(c) {
      if (!canEditSheet) return;
      focus = { r: focus.r, c };
      anchor = { ...focus };
      colorScope = "col";
      applyColor(lastPaintColor, "col");
    }

    function paintWholeRow(r) {
      if (!canEditSheet) return;
      focus = { r, c: focus.c };
      anchor = { ...focus };
      colorScope = "row";
      applyColor(lastPaintColor, "row");
    }

    function applyHistoryEntries(entries, fieldFrom, fieldTo, fillFrom, fillTo) {
      suppressSaveTimer = true;
      try {
        for (const e of entries) {
          setCell(e.r, e.c, e[fieldFrom] || "", { fromHistory: true, silent: true });
          setCellFill(e.r, e.c, e[fillFrom] || "", { fromHistory: true, silent: true });
        }
      } finally {
        suppressSaveTimer = false;
        scheduleSave();
        render();
      }
      notifyUndoState();
    }

    function undo() {
      if (editing) return;
      const entries = undoStack.pop();
      if (!entries) return;
      redoStack.push(entries);
      applyHistoryEntries(entries, "before", "after", "beforeFill", "afterFill");
    }

    function redo() {
      if (editing) return;
      const entries = redoStack.pop();
      if (!entries) return;
      undoStack.push(entries);
      applyHistoryEntries(entries, "after", "before", "afterFill", "beforeFill");
    }

    function scheduleSave() {
      if (suppressSaveTimer) return;
      if (mount._timer) clearTimeout(mount._timer);
      mount._timer = setTimeout(() => typeof onSaveRequest === "function" && onSaveRequest(), 900);
    }

    function batch(fn) {
      undoGroup = [];
      suppressSaveTimer = true;
      try {
        fn();
      } finally {
        const g = undoGroup || [];
        undoGroup = null;
        if (g.length) pushUndo(g);
        suppressSaveTimer = false;
        scheduleSave();
        render();
      }
    }

    function fillSeries(source, target) {
      // source & target are ranges; fill from source pattern into target extension
      const src = normalizeRange(source.a, source.b);
      const tgt = normalizeRange(target.a, target.b);
      const vertical = src.c0 === src.c1 && tgt.c0 === tgt.c1 && src.c0 === tgt.c0;
      const horizontal = src.r0 === src.r1 && tgt.r0 === tgt.r1 && src.r0 === tgt.r0;
      if (!vertical && !horizontal) {
        // block copy tile
        const h = src.r1 - src.r0 + 1;
        const w = src.c1 - src.c0 + 1;
        for (let r = tgt.r0; r <= tgt.r1; r++) {
          for (let c = tgt.c0; c <= tgt.c1; c++) {
            if (r >= src.r0 && r <= src.r1 && c >= src.c0 && c <= src.c1) continue;
            const sr = src.r0 + ((r - src.r0) % h + h) % h;
            const sc = src.c0 + ((c - src.c0) % w + w) % w;
            const raw0 = getRaw(sr, sc);
            const dR = r - sr;
            const dC = c - sc;
            const raw = raw0.startsWith("=") ? shiftFormula(raw0, dR, dC) : raw0;
            setCell(r, c, raw, { silent: true });
          }
        }
        return;
      }

      if (vertical) {
        const col = src.c0;
        const pattern = [];
        for (let r = src.r0; r <= src.r1; r++) pattern.push(getRaw(r, col));
        const step = seriesStep(pattern);
        const len = pattern.length;
        const lastNum = step != null ? Number(String(pattern[len - 1]).replace(",", ".")) : null;
        // fill below or above outside source
        for (let r = tgt.r0; r <= tgt.r1; r++) {
          if (r >= src.r0 && r <= src.r1) continue;
          const idx = r > src.r1 ? r - src.r1 - 1 : src.r0 - r - 1;
          const dir = r > src.r1 ? 1 : -1;
          let raw;
          if (step != null && lastNum != null) {
            const n = lastNum + step * (dir * (idx + 1));
            raw = Number.isInteger(n) ? String(n) : String(Number(n.toFixed(6)));
          } else {
            const base = pattern[((r - src.r0) % len + len) % len];
            const srcR = src.r0 + (((r - src.r0) % len + len) % len);
            raw = base.startsWith("=") ? shiftFormula(base, r - srcR, 0) : base;
          }
          setCell(r, col, raw, { silent: true });
        }
      }

      if (horizontal) {
        const row = src.r0;
        const pattern = [];
        for (let c = src.c0; c <= src.c1; c++) pattern.push(getRaw(row, c));
        const step = seriesStep(pattern);
        const len = pattern.length;
        const lastNum = step != null ? Number(String(pattern[len - 1]).replace(",", ".")) : null;
        for (let c = tgt.c0; c <= tgt.c1; c++) {
          if (c >= src.c0 && c <= src.c1) continue;
          const idx = c > src.c1 ? c - src.c1 - 1 : src.c0 - c - 1;
          const dir = c > src.c1 ? 1 : -1;
          let raw;
          if (step != null && lastNum != null) {
            const n = lastNum + step * (dir * (idx + 1));
            raw = Number.isInteger(n) ? String(n) : String(Number(n.toFixed(6)));
          } else {
            const base = pattern[((c - src.c0) % len + len) % len];
            const srcC = src.c0 + (((c - src.c0) % len + len) % len);
            raw = base.startsWith("=") ? shiftFormula(base, 0, c - srcC) : base;
          }
          setCell(row, c, raw, { silent: true });
        }
      }
    }

    function fillDown() {
      const s = sel();
      if (s.r1 <= s.r0) return;
      batch(() => {
        for (let c = s.c0; c <= s.c1; c++) {
          const top = getRaw(s.r0, c);
          for (let r = s.r0 + 1; r <= s.r1; r++) {
            const raw = top.startsWith("=") ? shiftFormula(top, r - s.r0, 0) : top;
            setCell(r, c, raw, { silent: true });
          }
        }
      });
    }

    function fillRight() {
      const s = sel();
      if (s.c1 <= s.c0) return;
      batch(() => {
        for (let r = s.r0; r <= s.r1; r++) {
          const left = getRaw(r, s.c0);
          for (let c = s.c0 + 1; c <= s.c1; c++) {
            const raw = left.startsWith("=") ? shiftFormula(left, 0, c - s.c0) : left;
            setCell(r, c, raw, { silent: true });
          }
        }
      });
    }

    function clearSelection() {
      const s = sel();
      batch(() => {
        for (let r = s.r0; r <= s.r1; r++) {
          for (let c = s.c0; c <= s.c1; c++) setCell(r, c, "", { silent: true });
        }
      });
    }

    function copySelection() {
      const s = sel();
      const lines = [];
      for (let r = s.r0; r <= s.r1; r++) {
        const row = [];
        for (let c = s.c0; c <= s.c1; c++) row.push(getRaw(r, c));
        lines.push(row.join("\t"));
      }
      clipboard = { text: lines.join("\n"), range: s };
      try {
        navigator.clipboard?.writeText?.(clipboard.text);
      } catch (_e) { /* ignore */ }
    }

    let editSeed = null; // { replace: bool, text?: string }
    let gridActive = false;

    function beginEdit(opts) {
      if (!canWrite(focus.r, focus.c)) return;
      editing = true;
      editSeed = opts || { replace: false };
      selecting = false;
      render();
    }

    function commitEdit(move) {
      const inp = container.querySelector(".bom-fb-cell-editor");
      if (inp) setCell(focus.r, focus.c, inp.value);
      editing = false;
      editSeed = null;
      if (move) {
        const nr = Math.max(0, Math.min(rowCount - 1, focus.r + (move.dr || 0)));
        let nc = focus.c;
        if (move.dc) nc = nextVisibleCol(focus.c, move.dc > 0 ? 1 : -1);
        anchor = focus = { r: nr, c: nc };
      }
      render();
      container.querySelector(".bom-fallback-wrap")?.focus({ preventScroll: true });
    }

    function cancelEdit() {
      editing = false;
      editSeed = null;
      render();
      container.querySelector(".bom-fallback-wrap")?.focus({ preventScroll: true });
    }

    function isMultiSel() {
      const s = sel();
      return s.r0 !== s.r1 || s.c0 !== s.c1;
    }

    function handleClearKeys(ev) {
      if (editing) return false;
      const isDel = ev.key === "Delete" || ev.code === "Delete";
      const isBs = ev.key === "Backspace" || ev.code === "Backspace";
      if (!isDel && !isBs) return false;
      // Delete — всегда очищает выделение; Backspace — тоже, если выделено несколько ячеек
      if (isDel || (isBs && isMultiSel())) {
        ev.preventDefault();
        clearSelection();
        container.querySelector(".bom-fallback-wrap")?.focus({ preventScroll: true });
        return true;
      }
      if (isBs) {
        ev.preventDefault();
        beginEdit({ replace: true, text: "" });
        return true;
      }
      return false;
    }

    function render() {
      const s = sel();
      const addr =
        s.r0 === s.r1 && s.c0 === s.c1
          ? `${colLetter(focus.c)}${focus.r + 1}`
          : `${colLetter(s.c0)}${s.r0 + 1}:${colLetter(s.c1)}${s.r1 + 1}`;

      let html = `<div class="bom-fallback-wrap" tabindex="0">
        ${canEditCells ? `<div class="bom-fb-paint-toolbar">
          <span class="bom-fb-paint-label">Заливка</span>
          <div class="bom-fb-color-scopes" role="group" aria-label="Область заливки">
            <button type="button" class="bom-fb-scope${colorScope === "selection" ? " is-active" : ""}" data-color-scope="selection">Ячейки</button>
            <button type="button" class="bom-fb-scope${colorScope === "row" ? " is-active" : ""}" data-color-scope="row">Вся строка ${focus.r + 1}</button>
            <button type="button" class="bom-fb-scope${colorScope === "col" ? " is-active" : ""}" data-color-scope="col">Весь столбец ${colLetter(focus.c)}</button>
          </div>
            <div class="bom-fb-colors" role="group" aria-label="Цвет">
            ${COLOR_PALETTE.map((p) =>
              `<button type="button" class="bom-fb-swatch${p.hex ? "" : " bom-fb-swatch-clear"}${lastPaintColor === (p.hex || "") ? " is-selected" : ""}" data-apply-color="${escapeAttr(p.hex)}" title="${escapeAttr(p.title)}" style="${p.hex ? `background:${p.hex}` : ""}"></button>`
            ).join("")}
          </div>
          <span class="bom-fb-paint-hint muted">Сначала выберите «Ячейки / Строка / Столбец», потом цвет</span>
        </div>` : ""}
        <div class="bom-fb-formula-bar">
          <span class="bom-fb-fx" title="Формула">fx</span>
          <span class="bom-fb-addr">${escapeHtml(addr)}</span>
          <span class="bom-fb-formula-preview muted">${escapeHtml(editing ? "редактирование…" : getRaw(focus.r, focus.c) || "—")}</span>
        </div>
        <p class="bom-fb-hint muted">Формулы как в Excel: начните с <code>=</code> · <code>=H3</code> · <code>=I3*8</code> · <code>=H2/7.5</code> · <code>=SUM(E3:P3)</code> · <code>=ROUND(A1*1.1,2)</code> · <code>=IF(A1&gt;0,B1,0)</code></p>
        <div class="bom-fallback-scroll"><table class="bom-fallback-table"><thead><tr><th class="bom-fb-corner"></th>`;
      for (let c = 0; c < colCount; c++) {
        if (isColHidden(c)) continue;
        const locked = canEditCells && !canWrite(1, c);
        const meta = colMeta[c];
        let ins = "";
        let del = "";
        let paintCol = "";
        if (canManageSheet && typeof onInsertColumn === "function") {
          if (meta?.kind === "lot" && meta.lot_id) {
            ins = `<button type="button" class="bom-fb-ins-col" data-ins-before="${escapeAttr(meta.lot_id)}" data-ins-pos="${meta.is_position ? "1" : "0"}" title="Вставить столбец слева">+</button>`;
            del = `<button type="button" class="bom-fb-del-col" data-del-lot="${escapeAttr(meta.lot_id)}" title="Удалить столбец">×</button>`;
          } else if (meta?.kind === "total_qty" && posLots.length) {
            const last = posLots[posLots.length - 1];
            ins = `<button type="button" class="bom-fb-ins-col" data-ins-after="${escapeAttr(last.lot_id)}" data-ins-pos="1" title="Вставить позицию перед TOTAL QUANTITY">+</button>`;
          } else if (!meta && otherLots.length && c === (otherLots[otherLots.length - 1].col_index + 1)) {
            const last = otherLots[otherLots.length - 1];
            ins = `<button type="button" class="bom-fb-ins-col" data-ins-after="${escapeAttr(last.lot_id)}" data-ins-pos="0" title="Вставить обычный столбец справа">+</button>`;
          }
        }
        if (canEditCells && !locked) {
          paintCol = `<button type="button" class="bom-fb-paint-col" data-paint-col="${c}" title="Залить весь столбец ${colLetter(c)} последним цветом">цв</button>`;
        }
        html += `<th class="bom-fb-col-h ${locked ? "bom-fb-locked-h" : ""} ${meta?.kind === "lot" ? "bom-fb-lot-h" : ""}">${ins}<span class="bom-fb-col-letter">${colLetter(c)}</span>${paintCol}${del}</th>`;
      }
      html += `</tr></thead><tbody>`;
      for (let r = 0; r < rowCount; r++) {
        const paintRow = canEditCells
          ? `<button type="button" class="bom-fb-paint-row" data-paint-row="${r}" title="Залить всю строку ${r + 1} последним цветом">цв</button>`
          : "";
        html += `<tr><th class="bom-fb-row-h">${r + 1}${paintRow}</th>`;
        for (let c = 0; c < colCount; c++) {
          if (isColHidden(c)) continue;
          const locked = canEditCells && !canWrite(r, c);
          const raw = getRaw(r, c);
          const shown = displayOf(r, c);
          const isFocus = focus.r === r && focus.c === c;
          const isSel = inSel(r, c);
          const isEditing = editing && isFocus;
          const cls = [
            "bom-fb-cell",
            r === 0 ? "bom-fb-header" : "",
            locked ? "bom-fb-locked" : "",
            isFocus ? "bom-fb-active" : "",
            isSel && !isEditing ? "bom-fb-selected" : "",
            isEditing ? "bom-fb-editing" : "",
            raw.startsWith("=") && !isEditing ? "bom-fb-formula" : "",
            c < 3 ? "bom-fb-freeze" : "",
          ]
            .filter(Boolean)
            .join(" ");
          const fill = getFill(r, c);
          const styleAttr = fill ? ` style="background:${escapeAttr(fill)}"` : "";
          const handle =
            isFocus && !isEditing && canWrite(r, c)
              ? `<span class="bom-fb-fill-handle" data-fill="1" title="Потяните для автозаполнения"></span>`
              : "";
          if (isEditing) {
            const startVal =
              editSeed?.text != null
                ? editSeed.text
                : editSeed?.replace
                  ? ""
                  : raw;
            html += `<td class="${cls}" data-r="${r}" data-c="${c}"${styleAttr}><input class="bom-fb-cell-editor" value="${escapeAttr(startVal)}" /></td>`;
          } else {
            html += `<td class="${cls}" data-r="${r}" data-c="${c}"${styleAttr} title="${raw.startsWith("=") ? escapeAttr(raw) : ""}">${escapeHtml(shown)}${handle}</td>`;
          }
        }
        html += `</tr>`;
      }
      html += `</tbody></table></div></div>`;

      const prevScroll = container.querySelector(".bom-fallback-scroll");
      const scrollLeft = prevScroll?.scrollLeft || 0;
      const scrollTop = prevScroll?.scrollTop || 0;

      container.innerHTML = html;
      const sc = container.querySelector(".bom-fallback-scroll");
      if (sc) {
        sc.scrollLeft = scrollLeft;
        sc.scrollTop = scrollTop;
      }

      const wrap = container.querySelector(".bom-fallback-wrap");
      const cellInp = container.querySelector(".bom-fb-cell-editor");
      if (cellInp) {
        cellInp.focus();
        if (editSeed?.replace || editSeed?.text != null) {
          cellInp.selectionStart = cellInp.value.length;
          cellInp.selectionEnd = cellInp.value.length;
        } else {
          cellInp.select();
        }
        cellInp.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter") {
            commitEdit({ dr: ev.shiftKey ? -1 : 1, dc: 0 });
            ev.preventDefault();
          } else if (ev.key === "Tab") {
            commitEdit({ dr: 0, dc: ev.shiftKey ? -1 : 1 });
            ev.preventDefault();
          } else if (ev.key === "Escape") {
            cancelEdit();
            ev.preventDefault();
          } else if (["ArrowUp", "ArrowDown"].includes(ev.key)) {
            commitEdit({ dr: ev.key === "ArrowDown" ? 1 : -1, dc: 0 });
            ev.preventDefault();
          } else if (ev.key === "ArrowLeft" && cellInp.selectionStart === 0 && cellInp.selectionEnd === 0) {
            commitEdit({ dr: 0, dc: -1 });
            ev.preventDefault();
          } else if (
            ev.key === "ArrowRight" &&
            cellInp.selectionStart === cellInp.value.length &&
            cellInp.selectionEnd === cellInp.value.length
          ) {
            commitEdit({ dr: 0, dc: 1 });
            ev.preventDefault();
          }
          ev.stopPropagation();
        });
        cellInp.addEventListener("blur", () => {
          if (!editing) return;
          // slight delay so click on another cell can win
          setTimeout(() => {
            if (editing && document.activeElement !== cellInp) commitEdit(null);
          }, 0);
        });
      } else {
        wrap?.focus({ preventScroll: true });
      }

      container.querySelectorAll(".bom-fb-cell").forEach((td) => {
        td.addEventListener("mousedown", (ev) => {
          if (ev.target.classList?.contains("bom-fb-cell-editor")) return;
          const r = Number(td.dataset.r);
          const c = Number(td.dataset.c);
          if (ev.target.closest("[data-fill]")) {
            if (editing) commitEdit(null);
            filling = { src: { a: { ...anchor }, b: { ...focus } }, start: { r, c } };
            ev.preventDefault();
            ev.stopPropagation();
            return;
          }
          if (editing) {
            const inp = container.querySelector(".bom-fb-cell-editor");
            if (inp) setCell(focus.r, focus.c, inp.value);
            editing = false;
            editSeed = null;
          }
          if (ev.shiftKey) {
            focus = { r, c };
          } else {
            anchor = { r, c };
            focus = { r, c };
            selecting = true;
          }
          render();
          ev.preventDefault();
        });
        td.addEventListener("mouseenter", () => {
          if (selecting || filling) {
            focus = { r: Number(td.dataset.r), c: Number(td.dataset.c) };
            render();
          }
        });
        td.addEventListener("dblclick", (ev) => {
          if (ev.target.closest("[data-fill]")) return;
          focus = { r: Number(td.dataset.r), c: Number(td.dataset.c) };
          anchor = { ...focus };
          beginEdit({ replace: false });
        });
      });

      container.querySelector("[data-fill]")?.addEventListener("dblclick", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        const s0 = sel();
        let end = s0.r1;
        const col = s0.c0;
        for (let r = s0.r1 + 1; r < rowCount; r++) {
          const leftHas = col > 0 && getRaw(r, col - 1);
          const rightHas = col < colCount - 1 && getRaw(r, col + 1);
          if (!leftHas && !rightHas && !getRaw(r, col)) break;
          end = r;
        }
        if (end > s0.r1) {
          batch(() => {
            fillSeries(
              { a: { r: s0.r0, c: s0.c0 }, b: { r: s0.r1, c: s0.c1 } },
              { a: { r: s0.r0, c: s0.c0 }, b: { r: end, c: s0.c1 } }
            );
          });
          focus = { r: end, c: s0.c1 };
        }
      });

      wrap?.addEventListener("keydown", onKey);
      wrap?.addEventListener("paste", onPaste);
      wrap?.addEventListener("copy", (ev) => {
        if (editing) return;
        copySelection();
        if (clipboard?.text) {
          ev.clipboardData?.setData("text/plain", clipboard.text);
          ev.preventDefault();
        }
      });

      container.querySelectorAll("[data-color-scope]").forEach((btn) => {
        btn.addEventListener("mousedown", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
        });
        btn.addEventListener("click", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          colorScope = btn.getAttribute("data-color-scope") || "selection";
          render();
        });
      });
      container.querySelectorAll("[data-apply-color]").forEach((btn) => {
        btn.addEventListener("mousedown", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
        });
        btn.addEventListener("click", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          applyColor(btn.getAttribute("data-apply-color") || "");
        });
      });
      container.querySelectorAll("[data-paint-col]").forEach((btn) => {
        btn.addEventListener("mousedown", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
        });
        btn.addEventListener("click", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          paintWholeColumn(Number(btn.getAttribute("data-paint-col")));
        });
      });
      container.querySelectorAll("[data-paint-row]").forEach((btn) => {
        btn.addEventListener("mousedown", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
        });
        btn.addEventListener("click", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          paintWholeRow(Number(btn.getAttribute("data-paint-row")));
        });
      });

      container.querySelectorAll(".bom-fb-ins-col").forEach((btn) => {
        btn.addEventListener("mousedown", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
        });
        btn.addEventListener("click", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          if (typeof onInsertColumn !== "function") return;
          const before = btn.getAttribute("data-ins-before");
          const after = btn.getAttribute("data-ins-after");
          onInsertColumn({
            insertBeforeLotId: before || null,
            insertAfterLotId: after || null,
            defaultIsPosition: btn.getAttribute("data-ins-pos") !== "0",
          });
        });
      });

      container.querySelectorAll(".bom-fb-del-col").forEach((btn) => {
        btn.addEventListener("mousedown", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
        });
        btn.addEventListener("click", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          const lotId = btn.getAttribute("data-del-lot");
          if (lotId && typeof global.deleteBomLot === "function") {
            global.deleteBomLot(lotId);
          } else if (lotId && typeof onDeleteColumn === "function") {
            onDeleteColumn({ lotId });
          }
        });
      });
    }

    function onPaste(ev) {
      if (editing) return;
      const text = ev.clipboardData?.getData("text/plain");
      if (!text) return;
      ev.preventDefault();
      const rows = text.replace(/\r/g, "").split("\n");
      if (rows.length && rows[rows.length - 1] === "") rows.pop();
      batch(() => {
        rows.forEach((line, i) => {
          const cols = line.split("\t");
          cols.forEach((val, j) => {
            const r = focus.r + i;
            const c = focus.c + j;
            if (r < rowCount && c < colCount) setCell(r, c, val, { silent: true });
          });
        });
      });
      const lastR = Math.min(rowCount - 1, focus.r + rows.length - 1);
      const lastC = Math.min(
        colCount - 1,
        focus.c + Math.max(...rows.map((l) => l.split("\t").length)) - 1
      );
      anchor = { ...focus };
      focus = { r: lastR, c: lastC };
      render();
    }

    function onKey(ev) {
      if (editing) return;
      if (handleClearKeys(ev)) return;
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "z" && !ev.shiftKey) {
        ev.preventDefault();
        undo();
        return;
      }
      if ((ev.ctrlKey || ev.metaKey) && (ev.key.toLowerCase() === "y" || (ev.key.toLowerCase() === "z" && ev.shiftKey))) {
        ev.preventDefault();
        redo();
        return;
      }
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s") {
        ev.preventDefault();
        if (typeof onSaveRequest === "function") onSaveRequest(true);
        return;
      }
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "c") {
        copySelection();
        return;
      }
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "d") {
        ev.preventDefault();
        fillDown();
        return;
      }
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "r") {
        ev.preventDefault();
        fillRight();
        return;
      }
      if (ev.key === "F2") {
        ev.preventDefault();
        beginEdit({ replace: false });
        return;
      }
      if (ev.key === "Enter") {
        ev.preventDefault();
        beginEdit({ replace: false });
        return;
      }
      if (["ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight"].includes(ev.key)) {
        const map = { ArrowDown: [1, 0], ArrowUp: [-1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
        const [dr, dc] = map[ev.key];
        const next = {
          r: Math.max(0, Math.min(rowCount - 1, focus.r + dr)),
          c: dc ? nextVisibleCol(focus.c, dc) : focus.c,
        };
        if (ev.shiftKey) focus = next;
        else anchor = focus = next;
        render();
        ev.preventDefault();
        return;
      }
      // печать символа → сразу в ячейку
      if (
        !ev.ctrlKey &&
        !ev.metaKey &&
        !ev.altKey &&
        ev.key.length === 1
      ) {
        ev.preventDefault();
        beginEdit({ replace: true, text: ev.key });
      }
    }

    function onDocKeyDown(ev) {
      if (!gridActive || editing) return;
      const t = ev.target;
      if (t?.classList?.contains("bom-fb-cell-editor")) return;
      if (t && t !== document.body && t !== document.documentElement && !container.contains(t)) return;
      if (t?.closest?.(".bom-fallback-wrap")) {
        // Ctrl+Z может не дойти, если фокус на wrap — onKey ок; но для body ловим ниже
        return;
      }
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "z" && !ev.shiftKey) {
        ev.preventDefault();
        undo();
        return;
      }
      if ((ev.ctrlKey || ev.metaKey) && (ev.key.toLowerCase() === "y" || (ev.key.toLowerCase() === "z" && ev.shiftKey))) {
        ev.preventDefault();
        redo();
        return;
      }
      handleClearKeys(ev);
    }

    function onDocMouseDown(ev) {
      gridActive = container.contains(ev.target);
    }

    function onDocMouseUp() {
      if (selecting) {
        selecting = false;
        gridActive = true;
        container.querySelector(".bom-fallback-wrap")?.focus({ preventScroll: true });
      }
      if (filling) {
        const src = filling.src;
        const tgt = { a: { ...anchor }, b: { ...focus } };
        const s = normalizeRange(src.a, src.b);
        const t = normalizeRange(tgt.a, tgt.b);
        const uni = {
          a: { r: Math.min(s.r0, t.r0), c: Math.min(s.c0, t.c0) },
          b: { r: Math.max(s.r1, t.r1), c: Math.max(s.c1, t.c1) },
        };
        batch(() => fillSeries(src, uni));
        anchor = { r: uni.a.r, c: uni.a.c };
        focus = { r: uni.b.r, c: uni.b.c };
        filling = null;
        gridActive = true;
        render();
      }
    }

    document.addEventListener("mouseup", onDocMouseUp);
    document.addEventListener("mousedown", onDocMouseDown, true);
    document.addEventListener("keydown", onDocKeyDown, true);

    function escapeHtml(s) {
      return String(s ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
    }
    function escapeAttr(s) {
      return escapeHtml(s).replace(/"/g, "&quot;");
    }

    render();
    notifyUndoState();

    return {
      engine: "fallback",
      undo,
      redo,
      canUndo: () => undoStack.length > 0,
      canRedo: () => redoStack.length > 0,
      setHiddenCols(indices) {
        hiddenCols.clear();
        for (const i of indices || []) hiddenCols.add(Number(i));
        // keep focus on a visible cell
        if (isColHidden(focus.c)) {
          const nc = nextVisibleCol(focus.c - 1, 1);
          focus = { r: focus.r, c: nc };
          anchor = { ...focus };
        }
        render();
      },
      getHiddenCols: () => [...hiddenCols],
      sumColumn(c, fromRow) {
        const start = fromRow == null ? 1 : Number(fromRow);
        let total = 0;
        let count = 0;
        for (let r = start; r < rowCount; r++) {
          const n = toNum(displayOf(r, c));
          if (!Number.isNaN(n)) {
            total += n;
            count += 1;
          }
        }
        return { total, count };
      },
      getDirtyCells() {
        return [...dirty.values()].map((x) => ({
          r: x.r,
          c: x.c,
          raw: x.raw || "",
          display: (x.raw || "").startsWith("=") ? evaluate(x.raw, getRaw) : x.display || "",
          fill: x.fill || "",
        }));
      },
      markClean() {
        dirty.clear();
        if (typeof onDirty === "function") onDirty(0);
      },
      async flushAll() {
        if (editing) {
          const inp = container.querySelector(".bom-fb-cell-editor");
          if (inp) setCell(focus.r, focus.c, inp.value);
          editing = false;
        }
        const out = [];
        for (const key of Object.keys(data)) {
          const [r, c] = key.split(":").map(Number);
          const cell = data[key];
          const raw = cell.raw || "";
          const fill = cell.fill || "";
          if (!raw && !fill) continue;
          out.push({
            r,
            c,
            raw,
            display: raw ? displayOf(r, c) : "",
            fill,
          });
        }
        // также отправить очищенные dirty (пусто)
        for (const [key, x] of dirty.entries()) {
          if (data[key]) continue;
          out.push({ r: x.r, c: x.c, raw: "", display: "", fill: "" });
        }
        return out;
      },
      destroy() {
        if (mount._timer) clearTimeout(mount._timer);
        document.removeEventListener("mouseup", onDocMouseUp);
        document.removeEventListener("mousedown", onDocMouseDown, true);
        document.removeEventListener("keydown", onDocKeyDown, true);
        container.innerHTML = "";
      },
    };
  }

  global.WireTechBomFallback = { mount };
})(window);
