/* Manthan Lite: Vish (data problems) and Ratna (findings) for one CSV or Excel file, computed
   entirely in the browser. A JavaScript port of manthan/insights.py; nothing is uploaded. */
(function (root) {
  "use strict";
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  /* ---------- reading ---------- */
  function parseCSV(text) {
    text = text.replace(/^﻿/, "");
    const first = text.slice(0, 5000).split(/\r?\n/)[0] || "";
    const delims = [",", ";", "\t", "|"];
    const delim = delims.reduce((a, b) => (first.split(b).length > first.split(a).length ? b : a), ",");
    const rows = [];
    let row = [], cell = "", q = false;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (q) {
        if (c === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else q = false; }
        else cell += c;
      } else if (c === '"') q = true;
      else if (c === delim) { row.push(cell); cell = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && text[i + 1] === "\n") i++;
        row.push(cell); rows.push(row); row = []; cell = "";
      } else cell += c;
    }
    if (cell !== "" || row.length) { row.push(cell); rows.push(row); }
    return rows.filter((r) => r.some((v) => v.trim() !== ""));
  }

  async function unzip(buf) {
    const dv = new DataView(buf), u8 = new Uint8Array(buf), files = {};
    let eocd = -1;
    for (let i = u8.length - 22; i >= Math.max(0, u8.length - 66000); i--) if (dv.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    if (eocd < 0) throw new Error("not a valid .xlsx file");
    let p = dv.getUint32(eocd + 16, true);
    const n = dv.getUint16(eocd + 10, true);
    for (let k = 0; k < n; k++) {
      const method = dv.getUint16(p + 10, true), size = dv.getUint32(p + 20, true);
      const nameLen = dv.getUint16(p + 28, true), extra = dv.getUint16(p + 30, true), comment = dv.getUint16(p + 32, true);
      const local = dv.getUint32(p + 42, true);
      const name = new TextDecoder().decode(u8.subarray(p + 46, p + 46 + nameLen));
      const lStart = local + 30 + dv.getUint16(local + 26, true) + dv.getUint16(local + 28, true);
      files[name] = { method, data: u8.subarray(lStart, lStart + size) };
      p += 46 + nameLen + extra + comment;
    }
    return async (name) => {
      const f = files[name];
      if (!f) return null;
      if (f.method === 0) return new TextDecoder().decode(f.data);
      const ds = new Blob([f.data]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
      return await new Response(ds).text();
    };
  }

  async function parseXLSX(buf) {
    const get = await unzip(buf);
    const xml = (s) => new DOMParser().parseFromString(s, "application/xml");
    const shared = [];
    const ss = await get("xl/sharedStrings.xml");
    if (ss) for (const si of xml(ss).getElementsByTagName("si")) shared.push([...si.getElementsByTagName("t")].map((t) => t.textContent).join(""));
    const dateStyles = new Set();
    const st = await get("xl/styles.xml");
    if (st) {
      const doc = xml(st), custom = {};
      for (const f of doc.getElementsByTagName("numFmt")) custom[f.getAttribute("numFmtId")] = f.getAttribute("formatCode") || "";
      const xfs = doc.getElementsByTagName("cellXfs")[0];
      if (xfs) [...xfs.getElementsByTagName("xf")].forEach((xf, i) => {
        const id = +xf.getAttribute("numFmtId");
        if ((id >= 14 && id <= 22) || (custom[id] && /[dmy]/i.test(custom[id].replace(/"[^"]*"/g, "")) && !/0\.0/.test(custom[id]))) dateStyles.add(i);
      });
    }
    const sheet = (await get("xl/worksheets/sheet1.xml")) || "";
    const rows = [];
    const colIndex = (ref) => { let n = 0; for (const ch of ref.replace(/\d+/g, "")) n = n * 26 + ch.charCodeAt(0) - 64; return n - 1; };
    for (const r of xml(sheet).getElementsByTagName("row")) {
      const out = [];
      for (const c of r.getElementsByTagName("c")) {
        const t = c.getAttribute("t"), s = +(c.getAttribute("s") || 0), v = c.getElementsByTagName("v")[0];
        let val = "";
        if (t === "s" && v) val = shared[+v.textContent] || "";
        else if (t === "inlineStr") val = [...c.getElementsByTagName("t")].map((x) => x.textContent).join("");
        else if (v) {
          val = v.textContent;
          if (dateStyles.has(s) && /^\d+(\.\d+)?$/.test(val)) {
            const d = new Date(Math.round((+val - 25569) * 86400000));
            val = d.toISOString().slice(0, 10);
          }
        }
        out[colIndex(c.getAttribute("r") || "A")] = val;
      }
      rows.push(Array.from(out, (x) => (x == null ? "" : String(x))));
    }
    const filled = rows.filter((r) => r.some((v) => v.trim() !== ""));
    if (!filled.length) return [];
    const width = Math.max(...filled.slice(0, 50).map((r) => r.filter((v) => v.trim()).length));
    const start = filled.slice(0, 10).findIndex((r) => r.filter((v) => v.trim()).length >= Math.max(2, width * 0.5));
    return filled.slice(Math.max(0, start));
  }

  /* ---------- typing ---------- */
  const NUM_CLEAN = /(rs\.?|inr|usd|eur|₹|\$|€|£|,|\s|%)/gi;
  function toNumber(s) {
    let t = s.trim();
    if (!t) return null;
    let neg = false;
    const m = t.match(/^\((.*)\)$/);
    if (m) { t = m[1]; neg = true; }
    t = t.replace(NUM_CLEAN, "");
    if (!/^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(t)) return null;
    const v = parseFloat(t);
    return neg ? -v : v;
  }
  const DATE_RX = [
    ["ymd", /^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?$/, (m) => [+m[1], +m[2], +m[3]]],
    ["dmy", /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$/, (m) => [+m[3], +m[2], +m[1]]],
    ["mdy", /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$/, (m) => [+m[3], +m[1], +m[2]]],
    ["ym", /^(\d{4})-(\d{1,2})$/, (m) => [+m[1], +m[2], 1]],
  ];
  const valid = ([y, mo, d]) => y > 1800 && y < 2300 && mo >= 1 && mo <= 12 && d >= 1 && d <= new Date(Date.UTC(y, mo, 0)).getUTCDate();
  const iso = ([y, m, d]) => `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;

  function decide(values, name) {
    const nn = values.filter((v) => v.trim() !== "");
    if (!nn.length) return { type: "text", parsed: values.map(() => null), fix: null };
    const nums = nn.map(toNumber);
    const okNum = nums.filter((v) => v !== null).length;
    const lead0 = nn.filter((v) => /^0\d+$/.test(v.trim())).length;
    if (okNum >= 0.95 * nn.length && lead0 <= 0.2 * nn.length) {
      const plain = nn.filter((v) => /^[-+]?\d+(\.\d+)?$/.test(v.trim())).length;
      const cleaned = okNum - plain;
      const pct = nn.some((v) => v.includes("%"));
      return { type: "number", parsed: values.map((v) => (v.trim() ? toNumber(v) : null)),
        fix: cleaned > 0 ? `${name}: ${cleaned} value(s) had ${pct ? "percent signs" : "commas or currency signs"} (e.g. "${pct ? "85%" : "1,200"}") and were read as numbers.` : null };
    }
    let best = null;
    for (const [fmt, rx, pick] of DATE_RX) {
      const ok = nn.filter((v) => { const m = v.trim().match(rx); return m && valid(pick(m)); }).length;
      if (!best || ok > best.ok || (ok === best.ok && fmt === "dmy")) best = { fmt, rx, pick, ok };
    }
    if (best && best.ok >= 0.95 * nn.length) {
      const parsed = values.map((v) => { const m = v.trim().match(best.rx); return m && valid(best.pick(m)) ? iso(best.pick(m)) : null; });
      return { type: "date", parsed, fix: best.fmt === "ymd" ? null : `${name}: dates read as ${best.fmt === "dmy" ? "day/month/year" : best.fmt === "mdy" ? "month/day/year" : "year-month"}.` };
    }
    const spaced = nn.filter((v) => v !== v.trim()).length;
    return { type: "text", parsed: values.map((v) => (v.trim() ? v.trim() : null)), fix: spaced ? `${name}: removed extra spaces around ${spaced} value(s).` : null };
  }

  const TOTAL_RX = /^\s*(grand\s*|sub\s*-?\s*)?totals?\s*:?\s*$/i;
  function table(rows) {
    const header = rows[0].map((h, i) => (h && h.trim()) || `Column ${i + 1}`);
    let body = rows.slice(1).map((r) => header.map((_, i) => (r[i] == null ? "" : String(r[i]))));
    const isTotal = (r) => r.slice(0, 3).some((v) => TOTAL_RX.test(v));
    const nTotal = body.filter(isTotal).length;
    let skipped = null;
    if (nTotal && nTotal <= Math.max(3, 0.02 * body.length)) {
      body = body.filter((r) => !isTotal(r));
      skipped = `Skipped ${nTotal} total row${nTotal === 1 ? "" : "s"} (like "Total") so sums are not counted twice.`;
    }
    const cols = header.map((name, i) => {
      const d = decide(body.map((r) => r[i]), name);
      const vals = d.parsed;
      const nonNull = vals.filter((v) => v !== null);
      const distinct = new Set(nonNull).size;
      let role = "text";
      if (d.type === "date") role = "date";
      else if (d.type === "number") role = /(^|[_ ])(id|code|no|num|number|pin|zip|phone|mobile)$/i.test(name) ? "id" : /(year|month|week|day|quarter)$/i.test(name) ? "period" : "measure";
      else if ((distinct >= 1 && distinct <= Math.max(60, 0.3 * nonNull.length) && distinct < nonNull.length) || distinct <= 12) role = "category";
      return { name, type: d.type, role, values: vals, fix: d.fix, nNull: vals.length - nonNull.length, distinct };
    });
    return { n: body.length, cols, raw: body, skipped };
  }

  /* ---------- helpers ---------- */
  const q = (arr, p) => { const s = arr.slice().sort((a, b) => a - b); const i = (s.length - 1) * p, lo = Math.floor(i), hi = Math.ceil(i); return s[lo] + (s[hi] - s[lo]) * (i - lo); };
  const median = (a) => q(a, 0.5);
  const fmtN = (v) => { const a = Math.abs(v); const t = Number.isInteger(v) ? String(a) : a.toFixed(2).replace(/0+$/, "").replace(/\.$/, ""); const [i, f] = t.split("."); return (v < 0 ? "-" : "") + i.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (f ? "." + f : ""); };
  const big = (v) => { const a = Math.abs(v), s = v < 0 ? "-" : ""; const tr = (n) => { const t = n < 10 ? n.toFixed(2) : n < 100 ? n.toFixed(1) : n.toFixed(0); return t.includes(".") ? t.replace(/0+$/, "").replace(/\.$/, "") : t; }; if (a >= 1e9) return s + tr(a / 1e9) + "B"; if (a >= 1e6) return s + tr(a / 1e6) + "M"; if (a >= 1e4) return s + tr(a / 1e3) + "K"; return fmtN(v); };
  const pct = (p) => { const v = p * 100; const t = Math.abs(v) < 100 ? v.toFixed(1) : v.toFixed(0); return (t.includes(".") ? t.replace(/0+$/, "").replace(/\.$/, "") : t) + "%"; };
  const day = (s) => { const [y, m, d] = s.split("-").map(Number); return `${d} ${MONTHS[m - 1]} ${y}`; };
  const month = (s) => { const [y, m] = s.split("-").map(Number); return `${MONTHS[m - 1]} ${y}`; };
  const plural = (n, w) => `${fmtN(n)} ${w}${n === 1 ? "" : "s"}`;
  const MONEY = /(revenue|sales|amount|total|value|gmv|income|turnover|profit|spend|cost|expense)/i;
  const QTY = /(qty|quantity|units|volume|orders|count|cups|shipments|packages|pieces|items)/i;
  const NON_ADD = /(price|rate|pct|percent|ratio|avg|average|mean|score|rating|temp|age|margin|share|index|rank|balance)/i;
  const SIGNED = /(profit|change|diff|delta|growth|variance|pnl|margin|balance|net|adjust|return|refund|gain|loss|temp)/i;

  /* ---------- the churn ---------- */
  function analyse(rows) {
    const t = table(rows);
    const out = [];
    const add = (kind, code, severity, title, detail) => out.push({ kind, code, severity, title, detail });
    const by = (...roles) => t.cols.filter((c) => roles.includes(c.role));
    if (!t.n) return { table: t, items: [] };

    // duplicates
    if (t.cols.length >= 2) {
      const seen = new Map();
      t.raw.forEach((_, r) => { const k = JSON.stringify(t.cols.map((c) => c.values[r])); seen.set(k, (seen.get(k) || 0) + 1); });
      let extra = 0; for (const v of seen.values()) if (v > 1) extra += v - 1;
      if (extra) add("vish", "duplicates", extra / t.n >= 0.01 ? 0.9 : 0.72, `${plural(extra, "duplicate row")}`, "The exact same row appears more than once, so totals may count it twice.");
    }
    // blanks
    const blanks = [];
    for (const c of t.cols) {
      if (!c.nNull) continue;
      const share = c.nNull / t.n;
      if (share > 0.9) blanks.push([0.3, c, true]);
      else if (c.role === "measure" || c.role === "date") blanks.push([0.6 + 0.3 * Math.min(1, share * 5), c, false]);
      else if (c.role === "category" || c.role === "id") blanks.push([0.4 + 0.2 * Math.min(1, share * 5), c, false]);
    }
    blanks.sort((a, b) => b[0] - a[0]).slice(0, 4).forEach(([sev, c, mostly]) => {
      const share = c.nNull / t.n;
      add("vish", "blanks", sev, mostly ? `${c.name} is ${pct(share)} empty` : `${c.name} is blank in ${plural(c.nNull, "row")} (${pct(share)})`,
        mostly ? "Almost every row is blank here." : c.role === "measure" ? "Blank numbers are left out of sums and averages." : "Rows with a blank here drop out of any breakdown by this column.");
    });
    // outliers, compared like with like
    const cats = t.cols.filter((c) => c.role === "category" && c.distinct >= 2 && c.distinct <= 30).sort((a, b) => a.distinct - b.distinct);
    let groups = [];
    outer: for (let i = 0; i < cats.length; i++) {
      if (!groups.length && cats[i].distinct <= 200 && t.n / cats[i].distinct >= 20) groups = [cats[i]];
      for (let j = i + 1; j < cats.length; j++) { const g = cats[i].distinct * cats[j].distinct; if (g <= 200 && t.n / g >= 20) { groups = [cats[i], cats[j]]; break outer; } }
    }
    const keyOf = (r) => groups.map((g) => g.values[r]).join("\u0001");
    for (const m of by("measure").slice(0, 6)) {
      const buckets = new Map();
      m.values.forEach((v, r) => { if (v === null) return; const k = keyOf(r); if (!buckets.has(k)) buckets.set(k, []); buckets.get(k).push([v, r]); });
      const flagged = [];
      for (const list of buckets.values()) {
        if (list.length < 20) continue;
        const vals = list.map((x) => x[0]); const q1 = q(vals, 0.25), q3 = q(vals, 0.75), med = q(vals, 0.5), iqr = q3 - q1;
        if (iqr <= 0) continue;
        for (const [v, r] of list) if ((v > q3 + 6 * iqr && v >= 4 * med) || (v < q1 - 6 * iqr && v * 4 <= med)) flagged.push([v, r, med]);
      }
      const cnt = t.n - m.nNull;
      if (!flagged.length || flagged.length > Math.max(3, 0.01 * cnt)) continue;
      flagged.sort((a, b) => b[0] - a[0]);
      const [top, , typ] = flagged[0], ratio = typ ? top / typ : null;
      const within = groups.length ? ` compared with other rows of the same ${groups.map((g) => g.name).join(" and ")}` : "";
      let hint = "";
      if (ratio && ratio >= 7 && ratio <= 14) hint = " Divided by 10 it would look normal, so an extra zero may have been typed.";
      else if (ratio && ratio >= 70 && ratio <= 140) hint = " Divided by 100 it would look normal: two extra zeros, or a decimal point lost?";
      add("vish", "outliers", 0.8, `${plural(flagged.length, "suspicious value")} in ${m.name}`,
        ratio && ratio >= 2 ? `The largest is ${fmtN(top)}, about ${Math.round(ratio)}× the typical ${fmtN(typ)}${within}.${hint}` : `Far outside the usual range${within}.`);
    }
    // negatives
    for (const m of by("measure").slice(0, 8)) {
      if (SIGNED.test(m.name)) continue;
      const vals = m.values.filter((v) => v !== null), neg = vals.filter((v) => v < 0).length;
      if (neg && neg <= 0.05 * vals.length) add("vish", "negatives", 0.55, `${plural(neg, "negative value")} in ${m.name}`, "Almost all values are positive, so these few negatives may be returns, corrections or typos.");
    }
    // date gaps (daily data)
    for (const d of by("date").slice(0, 2)) {
      const days = [...new Set(d.values.filter(Boolean))].sort();
      if (days.length < 2) continue;
      const t0 = Date.parse(days[0]), t1 = Date.parse(days[days.length - 1]), span = Math.round((t1 - t0) / 864e5) + 1;
      if (span > 3700 || days.length < 0.6 * span) continue;
      const have = new Set(days), missing = [];
      for (let x = t0; x <= t1; x += 864e5) { const s = new Date(x).toISOString().slice(0, 10); if (!have.has(s)) missing.push(s); }
      if (missing.length && missing.length <= 0.2 * span) add("vish", "date_gaps", 0.62, `${plural(missing.length, "day")} missing in ${d.name}`,
        `No rows at all for ${missing.slice(0, 3).map(day).join(", ")}${missing.length > 3 ? " and more" : ""}. Closed days, or data that never arrived?`);
    }
    // case variants
    for (const c of by("category").slice(0, 6)) {
      const forms = new Map();
      c.values.forEach((v) => { if (v === null) return; const k = v.toLowerCase(); if (!forms.has(k)) forms.set(k, new Set()); forms.get(k).add(v); });
      const groupsV = [...forms.values()].filter((s) => s.size > 1);
      if (groupsV.length) add("vish", "case_variants", 0.66, `${[...groupsV[0]].sort().join(" / ")} look like the same ${c.name}`,
        `Spelled with different capital letters, so they are counted separately (${plural(groupsV.length, "group")} like this).`);
    }
    // constant + cleaning notes
    for (const c of t.cols) if (t.n >= 10 && c.distinct === 1 && !c.nNull) add("vish", "constant", 0.2, `${c.name} is always ${c.values[0]}`, "Every row has the same value, so it cannot explain any differences.");
    const fixes = (t.skipped ? [t.skipped] : []).concat(t.cols.map((c) => c.fix).filter(Boolean));
    if (fixes.length) add("vish", "cleaned", 0.25, `Cleaned ${plural(fixes.length, "thing")} while reading`, fixes.join(" "));

    // ----- Ratna -----
    const measures = by("measure").slice().sort((a, b) => score(b) - score(a));
    function score(c) { return (MONEY.test(c.name) || /(₹|\$|€|£|\binr\b|\brs\b)/i.test(c.name) ? 3 : QTY.test(c.name) ? 2 : 0) + (NON_ADD.test(c.name) ? 0 : 1); }
    const dcol = by("date").find((c) => /(^|[_ ])(date|day|dt|time|created|order)/i.test(c.name)) || by("date")[0];
    if (measures.length) {
      const m = measures[0], additive = !NON_ADD.test(m.name);
      const vals = m.values.filter((v) => v !== null);
      const total = additive ? vals.reduce((a, b) => a + b, 0) : vals.reduce((a, b) => a + b, 0) / (vals.length || 1);
      let when = "";
      if (dcol) { const ds = dcol.values.filter(Boolean).sort(); if (ds.length) when = ` from ${day(ds[0])} to ${day(ds[ds.length - 1])}`; }
      add("ratna", "headline", 0.35, `${additive ? "Total" : "Average"} ${m.name}: ${big(total)}`, `${fmtN(Math.round(total * 100) / 100)} across ${fmtN(t.n)} rows${when}.`);
      if (dcol && additive) {
        const byMonth = new Map(), daysIn = new Map();
        m.values.forEach((v, r) => { const d = dcol.values[r]; if (!d || v === null) return; const k = d.slice(0, 7); byMonth.set(k, (byMonth.get(k) || 0) + v); if (!daysIn.has(k)) daysIn.set(k, new Set()); daysIn.get(k).add(d); });
        let series = [...byMonth.entries()].sort((a, b) => a[0].localeCompare(b[0]));
        const ds = dcol.values.filter(Boolean).sort();
        const spanDays = ds.length ? (Date.parse(ds[ds.length - 1]) - Date.parse(ds[0])) / 864e5 : 0;
        if (series.length >= 3 && spanDays >= 80) {
          const counts = series.map(([k]) => daysIn.get(k).size);
          let note = "";
          const typical = median(counts);
          if (counts[counts.length - 1] < 0.8 * typical && series.length >= 4) { note = ` (${month(series[series.length - 1][0])} is not complete yet, so it is left out.)`; series = series.slice(0, -1); }
          if (counts[0] < 0.8 * typical && series.length >= 4) series = series.slice(1);
          const [lk, lv] = series[series.length - 1], [pk, pv] = series[series.length - 2];
          if (pv) {
            const ch = (lv - pv) / Math.abs(pv);
            add("ratna", "trend", Math.abs(ch) >= 0.01 ? 0.5 + Math.min(0.4, Math.abs(ch)) : 0.28,
              Math.abs(ch) < 1e-9 ? `${m.name} held steady in ${month(lk)}` : `${m.name} ${ch > 0 ? "rose" : "fell"} ${pct(Math.abs(ch))} in ${month(lk)}`,
              `${big(lv)} against ${big(pv)} in ${month(pk)}.${note}`);
          }
          if (series.length >= 4) {
            const best = series.reduce((a, b) => (b[1] > a[1] ? b : a)), worst = series.reduce((a, b) => (b[1] < a[1] ? b : a));
            if (best !== worst) add("ratna", "best_worst", 0.45, `Best month: ${month(best[0])}; weakest: ${month(worst[0])}`,
              `${big(best[1])} at the top against ${big(worst[1])} at the bottom (${(best[1] / worst[1]).toFixed(1)}× apart).`);
          }
          // biggest mover by the first category
          const cat = cats[0];
          if (cat) {
            const cur = new Map(), prev = new Map();
            m.values.forEach((v, r) => { const d = dcol.values[r], c = cat.values[r]; if (!d || v === null || c === null) return; const k = d.slice(0, 7); if (k === lk) cur.set(c, (cur.get(c) || 0) + v); if (k === pk) prev.set(c, (prev.get(c) || 0) + v); });
            const totalPrev = [...prev.values()].reduce((a, b) => a + b, 0) || 1;
            let best = null;
            for (const [c, b] of prev) { if (b <= 0 || b < 0.05 * totalPrev) continue; const a = cur.get(c) || 0, ch = (a - b) / b; if (!best || Math.abs(ch) > Math.abs(best[1])) best = [c, ch, a, b]; }
            if (best && Math.abs(best[1]) >= 0.1) add("ratna", "mover", 0.55 + Math.min(0.3, Math.abs(best[1]) / 2),
              `${best[0]} ${best[1] > 0 ? "grew fastest" : "fell the most"}: ${best[1] > 0 ? "+" : "−"}${pct(Math.abs(best[1]))} in ${month(lk)}`,
              `${m.name} went from ${big(best[3])} in ${month(pk)} to ${big(best[2])}.`);
          }
        }
        // spike day
        const byDay = new Map();
        m.values.forEach((v, r) => { const d = dcol.values[r]; if (d && v !== null) byDay.set(d, (byDay.get(d) || 0) + v); });
        const dayVals = [...byDay.entries()];
        if (dayVals.length >= 20) {
          const vs = dayVals.map((x) => x[1]), med = median(vs), mad = median(vs.map((v) => Math.abs(v - med)));
          const top = dayVals.reduce((a, b) => (b[1] > a[1] ? b : a));
          if (med > 0 && mad > 0 && (top[1] - med) / (1.4826 * mad) > 4 && top[1] > 1.5 * med)
            add("ratna", "spike", 0.52, `Biggest day: ${day(top[0])}`, `${big(top[1])} of ${m.name}, ${(top[1] / med).toFixed(1)}× a normal day (${big(med)}).`);
        }
      }
      if (additive) for (const c of cats.slice(0, 2)) {
        const sums = new Map();
        m.values.forEach((v, r) => { const k = c.values[r]; if (k === null || v === null) return; sums.set(k, (sums.get(k) || 0) + v); });
        const list = [...sums.entries()].sort((a, b) => b[1] - a[1]), tot = list.reduce((a, b) => a + b[1], 0);
        if (list.length >= 2 && tot) add("ratna", "top_share", 0.45 + (list[0][1] / tot >= 0.5 ? 0.15 : 0), `${list[0][0]} brings ${pct(list[0][1] / tot)} of ${m.name}`,
          `By ${c.name}: ${list.slice(0, 3).map(([k, v]) => `${k} ${pct(v / tot)}`).join(", ")}.`);
      }
    } else if (cats.length) {
      const c = cats[0], counts = new Map();
      c.values.forEach((v) => { if (v !== null) counts.set(v, (counts.get(v) || 0) + 1); });
      const list = [...counts.entries()].sort((a, b) => b[1] - a[1]), tot = list.reduce((a, b) => a + b[1], 0);
      if (list.length >= 2) add("ratna", "top_share", 0.4, `Most common ${c.name}: ${list[0][0]} (${pct(list[0][1] / tot)} of rows)`, `Top 3: ${list.slice(0, 3).map(([k, v]) => `${k} ${pct(v / tot)}`).join(", ")}.`);
    }
    const vish = out.filter((i) => i.kind === "vish").sort((a, b) => b.severity - a.severity).slice(0, 8);
    const ratna = out.filter((i) => i.kind === "ratna").sort((a, b) => b.severity - a.severity).slice(0, 8);
    return { table: t, items: vish.concat(ratna) };
  }

  async function readFile(file) {
    const name = file.name.toLowerCase();
    if (name.endsWith(".xlsx") || name.endsWith(".xlsm")) return parseXLSX(await file.arrayBuffer());
    return parseCSV(await file.text());
  }

  root.ManthanLite = { parseCSV, parseXLSX, analyse, readFile, table };
})(typeof window !== "undefined" ? window : globalThis);
