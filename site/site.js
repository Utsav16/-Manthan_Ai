/* Website behaviour: install tabs, the live CI proof, and the in-browser Vish & Ratna checker. */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  function el(tag, cls, text) { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }

  /* install tabs + copy */
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("on", x === t));
    document.querySelectorAll(".cmd").forEach((c) => { c.hidden = c.dataset.os !== t.dataset.os; });
  }));
  if (/Mac|Linux|X11/.test(navigator.userAgent) && !/Windows/.test(navigator.userAgent)) document.querySelector('.tab[data-os="nix"]').click();
  document.querySelectorAll(".copy").forEach((b) => b.addEventListener("click", async () => {
    const text = b.parentElement.querySelector("code").textContent;
    try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; } catch (e) { b.textContent = "Select and copy"; }
    setTimeout(() => { b.textContent = "Copy"; }, 1600);
  }));

  /* screenshots (shown only if present) */
  const SHOTS = [["img/answer.png", "A number question: the SQL it ran, the result, and the number checked against the data."],
    ["img/findings.png", "A ranking answered with SQL and a chart. The lowercase “delhi” bar is a real data problem that Vish flags."],
    ["img/dark.png", "Dark theme: a question about notes, answered from the cited passage."],
    ["img/db_privacy.png", "Connect a database: tick tables and choose Show, Mask or Hide per column (made-up shop database)."],
    ["img/query_log.png", "The query log: every AI query, allowed or refused, with the database it ran on."]];
  (async () => {
    const grid = $("#shot-grid");
    let any = false;
    for (const [src, cap] of SHOTS) {
      try {
        const r = await fetch(src, { method: "HEAD" });
        if (!r.ok) continue;
        const f = el("figure"); const img = el("img"); img.src = src; img.alt = cap; img.loading = "lazy";
        f.append(img, el("figcaption", null, cap)); grid.append(f); any = true;
      } catch (e) { /* offline */ }
    }
    if (any) $("#shots").hidden = false;
  })();

  /* live proof from CI */
  (async () => {
    const body = $("#proof-body");
    let data;
    try {
      const r = await fetch("data/ci-run.json", { cache: "no-store" });
      if (!r.ok) throw new Error(String(r.status));
      data = await r.json();
    } catch (e) {
      body.textContent = "The first real-model run is still in progress on GitHub. This section fills in by itself when it finishes.";
      return;
    }
    if (!data.runs || !data.runs.length) {
      body.textContent = "The latest real-model run is still in progress on GitHub. This section fills in by itself when it finishes.";
      return;
    }
    body.textContent = "";
    const runs = el("div", "runs");
    for (const run of data.runs || []) {
      const c = el("div", "run");
      c.append(el("div", "os", (run.os || run.runner) + (run.offline ? " · internet cut off" : "")));
      if (run.offline) c.append(el("small", null, run.internet_reachable === false ? "✓ verified: no internet during this run" : ""));
      if (run.exam) c.append(el("div", "score", `${run.exam.score} / ${run.exam.total}`), el("small", null, "Pariksha: exam questions written from the sample tables, graded against SQL"));
      const speeds = (run.questions || []).map((q) => q.tok_per_s).filter(Boolean);
      const avg = speeds.length ? (speeds.reduce((a, b) => a + b, 0) / speeds.length).toFixed(1) : "?";
      c.append(el("small", null, `${run.model} · Ollama ${run.ollama_version || "?"} · ${avg} tokens/s · ${run.started || ""}`));
      runs.append(c);
    }
    body.append(runs);
    const first = (data.runs || []).find((r) => /ubuntu/i.test(r.runner || "")) || (data.runs || [])[0];
    if (first) {
      body.append(el("p", "sub", `Answers from ${first.os}, exactly as the model wrote them:`));
      for (const q of first.questions || []) {
        const box = el("div", "qa");
        box.append(el("div", "q", q.question), el("div", "a", q.answer));
        for (const s of q.sql || []) if (s) box.append(el("pre", null, s));
        const v = q.verify || {};
        const meta = el("div", "meta");
        if (v.checked) {
          const b = el("span", "badge " + (v.ok ? "ok" : "warn"), v.ok ? `✓ ${v.checked} number(s) checked against the data` : `⚠ not found in the data: ${(v.unverified || []).join(", ")}`);
          meta.append(b, document.createTextNode(" "));
        }
        meta.append(document.createTextNode(`${q.seconds}s${q.tok_per_s ? ` · ${q.tok_per_s} tok/s` : ""}${q.sources && q.sources.length ? " · sources: " + q.sources.join(", ") : ""}`));
        box.append(meta);
        body.append(box);
      }
    }
    const link = el("p", "muted");
    const a = el("a", null, "Open this CI run on GitHub");
    a.href = data.run_url; link.append(a, document.createTextNode(` (commit ${String(data.commit || "").slice(0, 7)})`));
    body.append(link);
  })();

  /* Vish & Ratna in the browser */
  const out = $("#lite-out");
  function show(items, n, name) {
    out.textContent = "";
    const cols = [["vish", "Vish · data problems"], ["ratna", "Ratna · findings"]];
    for (const [kind, title] of cols) {
      const col = el("div");
      col.append(el("h3", null, title));
      const list = items.filter((i) => i.kind === kind);
      if (!list.length) col.append(el("p", "muted", kind === "vish" ? "No problems found." : "No findings (needs a numeric column)."));
      for (const i of list) { const f = el("div", "find " + kind); f.append(el("b", null, i.title), el("span", null, i.detail)); col.append(f); }
      out.append(col);
    }
    out.prepend(Object.assign(el("p", "muted", `${name}: ${n.toLocaleString()} rows checked in this browser.`), { style: "grid-column: 1 / -1; margin: 0" }));
  }
  async function run(file) {
    out.textContent = "Reading…";
    try {
      const rows = await ManthanLite.readFile(file);
      if (rows.length < 2) { out.textContent = "That file has no rows to check."; return; }
      const res = ManthanLite.analyse(rows);
      show(res.items, res.table.n, file.name);
    } catch (e) { out.textContent = "Could not read that file: " + e.message; }
  }
  const drop = $("#drop"), input = $("#file");
  input.addEventListener("change", () => input.files[0] && run(input.files[0]));
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files[0]) run(e.dataTransfer.files[0]); });
  async function runSample() {
    const r = await fetch("data/sample_sales.csv");
    const blob = await r.blob();
    run(new File([blob], "sample_sales.csv (made-up tea-stall chain)"));
  }
  $("#sample-btn").addEventListener("click", (e) => { e.preventDefault(); runSample(); });
  if (location.hash === "#try-sample") { runSample(); $("#try").scrollIntoView(); }
})();
