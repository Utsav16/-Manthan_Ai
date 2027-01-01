/* Charts for SQL results: one series, horizontal bars for categories, a line for dates.
   Thin marks, rounded data ends, hairline grid, selective labels, hover tooltips. */
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const isNumType = (t) => /INT|DOUBLE|FLOAT|DECIMAL|REAL|NUMERIC/i.test(t || "");
  const isDateType = (t) => /DATE|TIMESTAMP/i.test(t || "");
  const dateLike = (v) => typeof v === "string" && /^\d{4}-\d{2}(-\d{2})?([ T]\d{2}:\d{2}(:\d{2})?)?$/.test(v);

  function el(tag, attrs, parent) {
    const n = document.createElementNS(NS, tag);
    for (const k in attrs || {}) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }

  function niceStep(span, count) {
    const raw = span / Math.max(1, count);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    const step = norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10;
    return step * mag;
  }
  function ticks(lo, hi, count) {
    if (hi === lo) { hi = lo + 1; }
    const step = niceStep(hi - lo, count);
    const start = Math.floor(lo / step) * step;
    const out = [];
    for (let v = start; v <= hi + step * 0.5; v += step) out.push(+v.toPrecision(12));
    return out;
  }

  function parseDate(v) {
    const m = String(v).match(/^(\d{4})-(\d{2})(?:-(\d{2}))?/);
    return m ? { y: +m[1], m: +m[2], d: m[3] ? +m[3] : 1 } : null;
  }
  function dateLabel(v, monthly) {
    const d = parseDate(v);
    if (!d) return String(v);
    return monthly ? `${MONTHS[d.m - 1]} ${String(d.y).slice(2)}` : `${d.d} ${MONTHS[d.m - 1]}`;
  }
  function dateLabelLong(v, monthly) {
    const d = parseDate(v);
    if (!d) return String(v);
    return monthly ? `${MONTHS[d.m - 1]} ${d.y}` : `${d.d} ${MONTHS[d.m - 1]} ${d.y}`;
  }
  function textWidth(s) { return String(s).length * 6.4; }

  // rounded end away from the baseline, square at the baseline
  function hbarPath(x0, x1, y, h, r) {
    if (x1 >= x0) {
      const w = x1 - x0, rr = Math.min(r, w, h / 2);
      return `M${x0},${y}H${x1 - rr}Q${x1},${y} ${x1},${y + rr}V${y + h - rr}Q${x1},${y + h} ${x1 - rr},${y + h}H${x0}Z`;
    }
    const w = x0 - x1, rr = Math.min(r, w, h / 2);
    return `M${x0},${y}H${x1 + rr}Q${x1},${y} ${x1},${y + rr}V${y + h - rr}Q${x1},${y + h} ${x1 + rr},${y + h}H${x0}Z`;
  }

  function pick(result) {
    const cols = result.columns || [], types = result.types || [], rows = result.rows || [];
    if (rows.length < 2 || cols.length < 2) return null;
    const numeric = cols.map((_, i) => isNumType(types[i]) && rows.some((r) => typeof r[i] === "number"));
    let label = cols.findIndex((_, i) => !numeric[i]);
    if (label < 0 && /(year|month|week|day|period|quarter)/i.test(cols[0])) label = 0;
    if (label < 0) return null;
    const measure = cols.findIndex((_, i) => i !== label && numeric[i]);
    if (measure < 0) return null;
    const time = isDateType(types[label]) || rows.every((r) => r[label] == null || dateLike(r[label]));
    return { label, measure, time };
  }

  function make(result, fmt) {
    const p = pick(result);
    if (!p) return null;
    const rows = result.rows.filter((r) => typeof r[p.measure] === "number");
    if (rows.length < 2) return null;
    if (p.time && rows.length >= 3) return line(result, rows, p, fmt);
    if (!p.time && rows.length <= 60) return bars(result, rows, p, fmt);
    return null;
  }

  function wrap(title, svg) {
    const box = document.createElement("div");
    box.className = "chart";
    const t = document.createElement("div");
    t.className = "ctitle";
    t.textContent = title;
    box.appendChild(t);
    box.appendChild(svg);
    const tip = document.createElement("div");
    tip.className = "tip";
    tip.style.display = "none";
    box.appendChild(tip);
    return { box, tip };
  }
  function showTip(box, tip, svg, x, y, html, W) {
    const scale = svg.getBoundingClientRect().width / W;
    tip.innerHTML = html;
    tip.style.display = "block";
    tip.style.left = `${x * scale}px`;
    tip.style.top = `${y * scale + 22}px`;
  }

  function bars(result, allRows, p, fmt) {
    const rows = allRows.slice(0, 20);
    const W = 720, rowH = 28, barH = 16, top = 4;
    const labels = rows.map((r) => (r[p.label] == null ? "(blank)" : String(r[p.label])));
    const left = Math.min(190, Math.max(60, Math.max(...labels.map(textWidth)) + 14));
    const values = rows.map((r) => r[p.measure]);
    const lo = Math.min(0, ...values), hi = Math.max(0, ...values);
    const tk = ticks(lo, hi, 4);
    const d0 = Math.min(lo, tk[0]), d1 = Math.max(hi, tk[tk.length - 1]);
    const right = 64;
    const x = (v) => left + ((v - d0) / (d1 - d0 || 1)) * (W - left - right);
    const H = top + rows.length * rowH + 22;
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img" });
    const maxI = values.indexOf(Math.max(...values)), minI = values.indexOf(Math.min(...values));
    svg.setAttribute("aria-label", `Bar chart of ${result.columns[p.measure]} by ${result.columns[p.label]}. ` +
      `Highest: ${labels[maxI]} ${fmt.full(values[maxI])}.`);
    const g = el("g", { class: "grid" }, svg);
    const ax = el("g", { class: "axis" }, svg);
    for (const t of tk) {
      if (t < d0 - 1e-9 || t > d1 + 1e-9) continue;
      el("line", { x1: x(t), x2: x(t), y1: top, y2: top + rows.length * rowH }, g);
      const tx = el("text", { x: x(t), y: H - 6, "text-anchor": "middle" }, ax);
      tx.textContent = fmt.compact(t);
    }
    const { box, tip } = wrap(`${result.columns[p.measure]} by ${result.columns[p.label]}`, svg);
    const labelAll = rows.length <= 8;
    rows.forEach((r, i) => {
      const y = top + i * rowH + (rowH - barH) / 2;
      const v = values[i];
      const lt = el("text", { x: left - 8, y: y + barH / 2 + 4, "text-anchor": "end", class: "lbl" }, svg);
      lt.textContent = labels[i].length > 28 ? labels[i].slice(0, 27) + "…" : labels[i];
      const bar = el("path", { d: hbarPath(x(0), x(v), y, barH, 4), class: "bar" }, svg);
      if (labelAll || i === maxI || i === minI) {
        const vt = el("text", { x: v >= 0 ? x(v) + 6 : x(v) - 6, y: y + barH / 2 + 4, "text-anchor": v >= 0 ? "start" : "end",
          class: "lbl" + (i === maxI ? " strong" : "") }, svg);
        vt.textContent = fmt.compact(v);
      }
      const hit = el("rect", { x: 0, y: top + i * rowH, width: W, height: rowH, class: "hit" }, svg);
      hit.addEventListener("mousemove", () => {
        bar.classList.add("hover");
        showTip(box, tip, svg, Math.min(x(Math.max(v, 0)), W - 90), y, `${MD.esc(labels[i])}: <b>${fmt.full(v)}</b>`, W);
      });
      hit.addEventListener("mouseleave", () => { bar.classList.remove("hover"); tip.style.display = "none"; });
    });
    el("line", { x1: x(0), x2: x(0), y1: top, y2: top + rows.length * rowH, class: "base" }, svg);
    if (allRows.length > rows.length) {
      const more = document.createElement("div");
      more.className = "lbl";
      more.style.fontSize = "11.5px";
      more.style.color = "var(--ink-3)";
      more.textContent = `Showing the first ${rows.length} of ${allRows.length}; all rows are in the table.`;
      box.appendChild(more);
    }
    return box;
  }

  function line(result, rowsIn, p, fmt) {
    const rows = rowsIn.slice().sort((a, b) => String(a[p.label]).localeCompare(String(b[p.label])));
    const monthly = rows.every((r) => { const d = parseDate(r[p.label]); return d && d.d === 1; });
    const W = 720, H = 240, L = 56, R = 70, T = 14, B = 26;
    const values = rows.map((r) => r[p.measure]);
    let lo = Math.min(...values), hi = Math.max(...values);
    if (lo >= 0 && lo < 0.6 * hi) lo = 0;
    const tk = ticks(lo, hi, 4);
    const d0 = Math.min(lo, tk[0]), d1 = Math.max(hi, tk[tk.length - 1]);
    const n = rows.length;
    const x = (i) => L + (n === 1 ? 0 : (i / (n - 1)) * (W - L - R));
    const y = (v) => T + (1 - (v - d0) / (d1 - d0 || 1)) * (H - T - B);
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img" });
    const maxI = values.indexOf(Math.max(...values));
    svg.setAttribute("aria-label", `Line chart of ${result.columns[p.measure]} over time, ${n} points. Highest ` +
      `${dateLabelLong(rows[maxI][p.label], monthly)} at ${fmt.full(values[maxI])}; last ${fmt.full(values[n - 1])}.`);
    const g = el("g", { class: "grid" }, svg);
    const ax = el("g", { class: "axis" }, svg);
    for (const t of tk) {
      if (t < d0 - 1e-9 || t > d1 + 1e-9) continue;
      el("line", { x1: L, x2: W - R, y1: y(t), y2: y(t) }, g);
      const tx = el("text", { x: L - 8, y: y(t) + 4, "text-anchor": "end" }, ax);
      tx.textContent = fmt.compact(t);
    }
    const every = Math.max(1, Math.ceil(n / 7));
    for (let i = 0; i < n; i += every) {
      const tx = el("text", { x: x(i), y: H - 6, "text-anchor": "middle" }, ax);
      tx.textContent = dateLabel(rows[i][p.label], monthly);
    }
    const pts = values.map((v, i) => `${x(i)},${y(v)}`);
    el("path", { d: `M${x(0)},${y(Math.max(d0, 0))}L${pts.join("L")}L${x(n - 1)},${y(Math.max(d0, 0))}Z`, class: "area" }, svg);
    el("path", { d: `M${pts.join("L")}`, class: "line" }, svg);
    // labels: end value and the peak
    const endT = el("text", { x: x(n - 1) + 8, y: y(values[n - 1]) + 4, class: "lbl strong" }, svg);
    endT.textContent = fmt.compact(values[n - 1]);
    el("circle", { cx: x(n - 1), cy: y(values[n - 1]), r: 4, class: "pt" }, svg);
    if (maxI !== n - 1) {
      el("circle", { cx: x(maxI), cy: y(values[maxI]), r: 4, class: "pt" }, svg);
      const pk = el("text", { x: x(maxI), y: y(values[maxI]) - 9, "text-anchor": "middle", class: "lbl" }, svg);
      pk.textContent = fmt.compact(values[maxI]);
    }
    const { box, tip } = wrap(`${result.columns[p.measure]} by ${result.columns[p.label]}`, svg);
    const xh = el("line", { y1: T, y2: H - B, class: "xhair", visibility: "hidden" }, svg);
    const dot = el("circle", { r: 4, class: "pt", visibility: "hidden" }, svg);
    const hit = el("rect", { x: L, y: T, width: W - L - R, height: H - T - B, class: "hit" }, svg);
    hit.addEventListener("mousemove", (ev) => {
      const rect = svg.getBoundingClientRect();
      const px = ((ev.clientX - rect.left) / rect.width) * W;
      const i = Math.max(0, Math.min(n - 1, Math.round(((px - L) / (W - L - R)) * (n - 1))));
      xh.setAttribute("x1", x(i)); xh.setAttribute("x2", x(i)); xh.setAttribute("visibility", "visible");
      dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(values[i])); dot.setAttribute("visibility", "visible");
      showTip(box, tip, svg, Math.max(70, Math.min(x(i), W - 90)), y(values[i]) - 6,
        `${dateLabelLong(rows[i][p.label], monthly)}: <b>${fmt.full(values[i])}</b>`, W);
    });
    hit.addEventListener("mouseleave", () => {
      xh.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); tip.style.display = "none";
    });
    return box;
  }

  window.Charts = { make, pick };
})();
