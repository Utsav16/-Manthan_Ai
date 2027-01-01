/* Manthan desktop UI. Talks to Python only through window.pywebview.api (no network). */
(function () {
  "use strict";
  const api = () => window.pywebview.api;
  const $ = (sel, root) => (root || document).querySelector(sel);

  /* ---------- tiny DOM helper (text is always set as text, never as HTML) ---------- */
  function h(tag, props, ...kids) {
    const n = document.createElement(tag);
    props = props || {};
    for (const k in props) {
      const v = props[k];
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else if (k === "html") n.innerHTML = v;          // only ever given MD.render() output or static SVG
      else if (k === "on") for (const ev in v) n.addEventListener(ev, v[ev]);
      else if (k === "style") n.setAttribute("style", v);
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) {
      if (kid == null || kid === false) continue;
      n.appendChild(typeof kid === "string" ? document.createTextNode(kid) : kid);
    }
    return n;
  }
  const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); return n; };

  /* ---------- icons (static SVG strings) ---------- */
  const I = {
    churn: '<svg viewBox="0 0 256 256" class="churn" aria-hidden="true"><rect x="6" y="6" width="244" height="244" rx="58" fill="var(--accent)"/><path d="M136.9 110.4 L134.7 108.6 L132.2 107.0 L129.3 105.8 L126.2 105.0 L122.9 104.7 L119.4 104.8 L115.9 105.5 L112.4 106.6 L109.1 108.4 L105.9 110.6 L103.0 113.4 L100.5 116.7 L98.3 120.4 L96.7 124.4 L95.7 128.7 L95.3 133.3 L95.5 138.0 L96.4 142.7 L98.0 147.4 L100.3 151.8 L103.3 156.0 L106.9 159.8 L111.1 163.2 L115.9 166.0 L121.1 168.1 L126.6 169.5 L132.4 170.2 L138.3 170.0 L144.3 168.9 L150.2 167.0 L155.9 164.3 L161.2 160.7 L166.0 156.3 L170.3 151.3 L173.9 145.5 L176.6 139.3 L178.6 132.6 L179.6 125.5 L179.6 118.3 L178.5 111.1 L176.5 103.9 L173.4 97.0 L169.4 90.5 L164.4 84.6 L158.5 79.3 L151.9 74.8 L144.6 71.2 L136.8 68.6 L128.5 67.1 L120.1 66.8 L111.5 67.7 L103.1 69.7 L94.9 73.0 L87.1 77.4 L79.9 82.9 L73.5 89.4 L68.0 96.9 L63.5 105.1 L60.2 114.0 L58.1 123.4 L57.3 133.1 L57.8 143.0 L59.7 152.7 L63.0 162.3 L67.7 171.3 L73.6 179.8 L80.7 187.4 L88.9 194.1 L98.0 199.6 L107.9 203.9 L118.4 206.7 L129.3 208.2 L140.4 208.1 L151.5 206.4 L162.4 203.2 L172.8 198.5 L182.6 192.3 L191.6 184.8 L199.4 176.0 L206.1 166.1 L211.4 155.3 L215.2 143.7 L217.3 131.6 L217.8 119.3 L216.6 106.8 L213.6 94.6 L209.0 82.7 L202.6 71.5 L194.8 61.2" fill="none" stroke="#fff6e6" stroke-width="17" stroke-linecap="round" stroke-linejoin="round"/><circle cx="128" cy="128" r="15" fill="#f0a050"/><circle cx="194.8" cy="61.2" r="8.5" fill="#f0a050"/></svg>',
    spin: '<svg viewBox="0 0 256 256" class="churn" aria-hidden="true"><path d="M136.9 110.4 L134.7 108.6 L132.2 107.0 L129.3 105.8 L126.2 105.0 L122.9 104.7 L119.4 104.8 L115.9 105.5 L112.4 106.6 L109.1 108.4 L105.9 110.6 L103.0 113.4 L100.5 116.7 L98.3 120.4 L96.7 124.4 L95.7 128.7 L95.3 133.3 L95.5 138.0 L96.4 142.7 L98.0 147.4 L100.3 151.8 L103.3 156.0 L106.9 159.8 L111.1 163.2 L115.9 166.0 L121.1 168.1 L126.6 169.5 L132.4 170.2 L138.3 170.0 L144.3 168.9 L150.2 167.0 L155.9 164.3 L161.2 160.7 L166.0 156.3 L170.3 151.3 L173.9 145.5 L176.6 139.3 L178.6 132.6 L179.6 125.5 L179.6 118.3 L178.5 111.1 L176.5 103.9 L173.4 97.0 L169.4 90.5 L164.4 84.6 L158.5 79.3 L151.9 74.8 L144.6 71.2 L136.8 68.6 L128.5 67.1 L120.1 66.8 L111.5 67.7 L103.1 69.7 L94.9 73.0 L87.1 77.4 L79.9 82.9 L73.5 89.4 L68.0 96.9 L63.5 105.1 L60.2 114.0 L58.1 123.4 L57.3 133.1 L57.8 143.0 L59.7 152.7 L63.0 162.3 L67.7 171.3 L73.6 179.8 L80.7 187.4 L88.9 194.1 L98.0 199.6 L107.9 203.9 L118.4 206.7 L129.3 208.2 L140.4 208.1 L151.5 206.4 L162.4 203.2 L172.8 198.5 L182.6 192.3 L191.6 184.8 L199.4 176.0 L206.1 166.1 L211.4 155.3 L215.2 143.7 L217.3 131.6 L217.8 119.3 L216.6 106.8 L213.6 94.6 L209.0 82.7 L202.6 71.5 L194.8 61.2" fill="none" stroke="var(--accent)" stroke-width="20" stroke-linecap="round" stroke-linejoin="round"/><circle cx="128" cy="128" r="18" fill="var(--saffron)"/></svg>',
    plus: '<svg width="16" height="16" viewBox="0 0 16 16"><path d="M8 3v10M3 8h10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
    send: '<svg width="18" height="18" viewBox="0 0 18 18"><path d="M9 14V4M4.5 8.5 9 4l4.5 4.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    stop: '<svg width="14" height="14" viewBox="0 0 14 14"><rect x="2" y="2" width="10" height="10" rx="2" fill="currentColor"/></svg>',
    gear: '<svg width="16" height="16" viewBox="0 0 16 16"><circle cx="8" cy="8" r="2.4" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2M3.4 3.4l1.4 1.4M11.2 11.2l1.4 1.4M3.4 12.6l1.4-1.4M11.2 4.8l1.4-1.4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
    gem: '<svg width="16" height="16" viewBox="0 0 16 16"><path d="M4 2.5h8l2.5 3.5L8 14 1.5 6z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M1.5 6h13M6 2.5 5 6l3 8 3-8-1-3.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></svg>',
    drop: '<svg width="16" height="16" viewBox="0 0 16 16"><path d="M8 1.8s4.5 5 4.5 8.1A4.5 4.5 0 0 1 3.5 9.9C3.5 6.8 8 1.8 8 1.8z" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>',
    panel: '<svg width="18" height="18" viewBox="0 0 18 18"><rect x="2" y="3" width="14" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M11.5 3v12" stroke="currentColor" stroke-width="1.5"/></svg>',
    sun: '<svg width="16" height="16" viewBox="0 0 16 16"><circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 1v1.6M8 13.4V15M1 8h1.6M13.4 8H15M3 3l1.1 1.1M11.9 11.9 13 13M3 13l1.1-1.1M11.9 4.1 13 3" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>',
    up: '<svg width="15" height="15" viewBox="0 0 16 16"><path d="M5 14V7.5M5 7.5 8.3 2c1 0 1.7.8 1.5 1.8L9.3 6.5h3.6c.9 0 1.6.8 1.4 1.7l-.9 4.6c-.2.7-.8 1.2-1.5 1.2H5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/><path d="M2 7.5h3V14H2z" fill="none" stroke="currentColor" stroke-width="1.4"/></svg>',
    copy: '<svg width="15" height="15" viewBox="0 0 16 16"><rect x="5" y="5" width="9" height="9" rx="2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M11 5V3.5A1.5 1.5 0 0 0 9.5 2h-6A1.5 1.5 0 0 0 2 3.5v6A1.5 1.5 0 0 0 3.5 11H5" fill="none" stroke="currentColor" stroke-width="1.4"/></svg>',
    chev: '<svg class="chev" width="12" height="12" viewBox="0 0 12 12"><path d="M4.5 2.5 8 6l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  };
  const icon = (name, cls) => h("span", { class: cls || null, html: I[name], style: "display:inline-flex" });

  /* ---------- state ---------- */
  const S = {
    chats: [], chatId: null, messages: [], busy: false, live: null, insights: [], tab: "ratna",
    status: null, settings: {}, style: "international", memory: [], sources: [], filter: "",
    panelOpen: true, pulls: {}, exam: null, sampleDir: null,
  };

  /* ---------- numbers ---------- */
  function groupIndian(intPart) {
    if (intPart.length <= 3) return intPart;
    let head = intPart.slice(0, -3); const tail = intPart.slice(-3); const groups = [];
    while (head.length > 2) { groups.unshift(head.slice(-2)); head = head.slice(0, -2); }
    if (head) groups.unshift(head);
    return groups.join(",") + "," + tail;
  }
  const fmt = {
    full(v) {
      if (typeof v !== "number" || !isFinite(v)) return String(v);
      const neg = v < 0; const a = Math.abs(v);
      const text = Number.isInteger(a) ? String(a) : a.toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
      const [ip, fp] = text.split(".");
      const g = S.style === "indian" ? groupIndian(ip) : ip.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
      return (neg ? "-" : "") + g + (fp ? "." + fp : "");
    },
    compact(v) {
      if (typeof v !== "number" || !isFinite(v)) return String(v);
      const a = Math.abs(v), s = v < 0 ? "-" : "";
      const trim = (n) => { const t = n < 10 ? n.toFixed(2) : n < 100 ? n.toFixed(1) : n.toFixed(0); return t.includes(".") ? t.replace(/0+$/, "").replace(/\.$/, "") : t; };
      if (S.style === "indian") {
        if (a >= 1e7) return s + trim(a / 1e7) + " cr";
        if (a >= 1e5) return s + trim(a / 1e5) + " L";
        return fmt.full(v);
      }
      if (a >= 1e9) return s + trim(a / 1e9) + "B";
      if (a >= 1e6) return s + trim(a / 1e6) + "M";
      if (a >= 1e4) return s + trim(a / 1e3) + "K";
      return fmt.full(v);
    },
  };

  /* ---------- toasts ---------- */
  function toast(text, ms) {
    const t = h("div", { class: "toast", text });
    $("#toasts").appendChild(t);
    setTimeout(() => t.remove(), ms || 3200);
  }
  async function call(name, ...args) {
    try { return await api()[name](...args); }
    catch (e) { toast((e && e.message) || String(e), 5000); throw e; }
  }

  /* ---------- theme ---------- */
  function applyTheme() {
    const pref = S.settings.theme || "auto";
    const dark = pref === "dark" || (pref === "auto" && window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches);
    document.body.setAttribute("data-theme", dark ? "dark" : "light");
  }

  /* ---------- boot ---------- */
  async function boot() {
    const d = await call("init");
    S.settings = d.settings; S.style = d.number_style; S.status = d.status; S.chats = d.chats;
    S.insights = d.insights; S.memory = d.memory; S.sampleDir = d.sample_dir;
    applyTheme();
    renderShell();
    renderChats();
    renderInsights();
    renderSide();
    showWelcome();
    setInterval(refreshStatus, 6000);
    if (window.matchMedia) matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme);
  }
  async function refreshStatus() {
    try { S.status = await api().status(); renderSide(); renderTopbar(); if (!S.chatId) refreshWelcomeChecks(); } catch (e) { /* window closing */ }
  }

  /* ---------- shell ---------- */
  function renderShell() {
    const app = clear($("#app"));
    const side = h("aside", { id: "sidebar" },
      h("div", { class: "brand" }, h("span", { html: I.churn, style: "display:inline-flex" }),
        h("div", null, h("div", { class: "word", text: "Manthan" }), h("div", { class: "tag", text: "your data, churned into answers" }))),
      h("button", { class: "new-chat", on: { click: newChat }, title: "New chat (Ctrl+N)" }, icon("plus"), "New chat"),
      h("div", { class: "chat-filter" }, h("input", { type: "search", placeholder: "Search chats", "aria-label": "Search chats",
        on: { input: (e) => { S.filter = e.target.value.toLowerCase(); renderChats(); } } })),
      h("nav", { id: "chat-list", "aria-label": "Chats" }),
      h("div", { class: "side-foot" },
        h("div", { class: "data-pill", id: "data-pill" }),
        h("div", { class: "foot-row" },
          h("button", { class: "ghost-btn", on: { click: () => openSettings("data") } }, icon("plus"), "Add data"),
          h("button", { class: "ghost-btn", on: { click: () => openSettings("model") } }, icon("gear"), "Settings"),
          h("button", { class: "ghost-btn", style: "flex:0 0 auto", title: "Light / dark", "aria-label": "Switch theme", on: { click: toggleTheme } }, icon("sun")))));
    const main = h("main", { id: "main" },
      h("div", { class: "topbar", id: "topbar" }),
      h("div", { id: "scroller" }, h("div", { id: "thread" })),
      h("div", { class: "composer-wrap" }, composer()));
    const panel = h("aside", { id: "insights", class: S.panelOpen ? "open" : "" },
      h("div", { class: "head" }, h("h2", null, icon("gem"), "Churned from your data"),
        h("p", { text: "Found on their own, before you ask. Every finding has its proof query." })),
      h("div", { class: "tabs", id: "insight-tabs" }),
      h("div", { id: "insight-list" }));
    app.append(side, main, panel);
    renderTopbar();
  }

  function toggleTheme() {
    const cur = document.body.getAttribute("data-theme");
    const next = cur === "dark" ? "light" : "dark";
    S.settings.theme = next;
    applyTheme();
    call("set_setting", "theme", next);
  }

  function renderTopbar() {
    const bar = $("#topbar");
    if (!bar) return;
    clear(bar);
    const chat = S.chats.find((c) => c.id === S.chatId);
    const st = S.status || {};
    const ready = st.chat_ready, up = st.ollama && st.ollama.up;
    const cls = ready ? "ok" : up ? "warn" : "bad";
    const label = ready ? shortModel(st.chat_model) : up ? "model not downloaded" : "AI offline";
    bar.append(...[
      h("div", { class: "title", text: chat ? chat.title : "Manthan" }),
      chat ? h("button", { class: "icon-btn", title: "Export this chat as Markdown", "aria-label": "Export chat", on: { click: async () => {
        const r = await call("export_chat", chat.id); if (r && r.path) toast("Saved " + r.path); } } }, icon("copy")) : null,
      h("button", { class: "chip", title: "Model settings", on: { click: () => openSettings("model") } }, h("span", { class: "dot " + cls }), label),
      h("button", { class: "icon-btn" + (S.panelOpen ? " on" : ""), title: "Ratna & Vish panel", "aria-label": "Toggle findings panel",
        on: { click: () => { S.panelOpen = !S.panelOpen; $("#insights").classList.toggle("open", S.panelOpen); renderTopbar(); } } }, icon("panel")),
    ].filter(Boolean));   // Element.append(null) would print the text "null"
  }
  const shortModel = (m) => String(m || "").replace("-instruct-2507-q4_K_M", "").replace(":latest", "");

  function renderSide() {
    const pill = $("#data-pill");
    if (!pill || !S.status) return;
    clear(pill);
    const ix = S.status.index || {}, c = ix.counts || {};
    if (ix.busy) {
      const pct = ix.phase === "embedding" ? null : (ix.total ? Math.round((ix.done / ix.total) * 100) : 0);
      pill.append(h("span", { text: ix.phase === "embedding" ? `Learning meaning… ${ix.embed_pending} left` : `Reading ${ix.current || "files"}…` }),
        h("span", { class: "bar" }, h("i", { style: `width:${pct == null ? 60 : pct}%` })));
    } else if (c.files) {
      pill.append(h("span", { class: "dot ok" }), h("span", { text: `${c.files} file${c.files === 1 ? "" : "s"} · ${c.tables} table${c.tables === 1 ? "" : "s"} · ${c.chunks} passages` }));
    } else {
      pill.append(h("span", { class: "dot" }), h("span", { text: "No data yet" }));
    }
  }

  /* ---------- chat list ---------- */
  function renderChats() {
    const list = $("#chat-list");
    if (!list) return;
    clear(list);
    const now = Date.now() / 1000, day = 86400;
    const groups = [["Today", []], ["Yesterday", []], ["Previous 7 days", []], ["Older", []]];
    for (const c of S.chats) {
      if (S.filter && !String(c.title).toLowerCase().includes(S.filter)) continue;
      const age = now - c.updated_at;
      (age < day ? groups[0] : age < 2 * day ? groups[1] : age < 7 * day ? groups[2] : groups[3])[1].push(c);
    }
    for (const [label, items] of groups) {
      if (!items.length) continue;
      list.append(h("div", { class: "group-label", text: label }));
      for (const c of items) {
        list.append(h("div", { class: "chat-item" + (c.id === S.chatId ? " active" : ""), role: "button", tabindex: "0",
          on: { click: () => openChat(c.id), keydown: (e) => { if (e.key === "Enter") openChat(c.id); } } },
          h("span", { class: "t", text: c.title || "New chat" }),
          h("button", { class: "x", title: "Delete chat", "aria-label": "Delete chat", text: "×",
            on: { click: (e) => { e.stopPropagation(); deleteChat(c.id); } } })));
      }
    }
    if (!S.chats.length) list.append(h("div", { class: "empty", text: "Your chats will appear here." }));
  }
  async function newChat() {
    if (S.busy) return;
    S.chatId = null; S.messages = [];
    renderChats(); renderTopbar(); showWelcome();
    $("#composer-input").focus();
  }
  async function openChat(id) {
    if (S.busy) { toast("Wait for the current answer, or press Stop."); return; }
    S.chatId = id;
    S.messages = await call("messages", id);
    renderChats(); renderTopbar(); renderThread();
  }
  async function deleteChat(id) {
    await call("delete_chat", id);
    S.chats = S.chats.filter((c) => c.id !== id);
    if (S.chatId === id) { S.chatId = null; showWelcome(); }
    renderChats(); renderTopbar();
  }

  /* ---------- welcome ---------- */
  function showWelcome() {
    const th = clear($("#thread"));
    const counts = (S.status && S.status.index && S.status.index.counts) || {};
    const w = h("div", { class: "welcome" },
      h("div", { class: "hero" }, h("span", { html: I.churn, style: "display:inline-flex" }),
        h("div", null, h("h1", { text: "Manthan" }), h("p", { text: "Ask your own files anything. Tables, notes, PDFs and Word files, all on this computer." }))),
      h("div", { class: "checklist", id: "checks" }));
    if (!counts.files) {
      w.append(h("div", { class: "cards", style: "grid-template-columns:repeat(2,1fr)" },
        card("Add a folder", "Manthan reads every file inside and keeps watching it for changes.", () => addFolder()),
        card("Add files", "CSV, Excel, PDF, Word, PowerPoint, text, Markdown.", () => addFiles()),
        card("Connect a database", "PostgreSQL, MySQL, SQLite or DuckDB. Read-only; you choose what the AI may see.",
          () => { openSettings("data"); setTimeout(() => settingsPane && dbWizard(settingsPane), 60); }),
        card("Try sample data", "A made-up tea-stall chain with a year of sales and notes.", () => loadSamples())));
    }
    w.append(h("div", { class: "suggest", id: "suggest" }));
    th.append(w);
    refreshWelcomeChecks();
    renderSuggestions();
  }
  const card = (k, d, fn) => h("button", { class: "card", on: { click: fn } }, h("div", { class: "k", text: k }), h("div", { class: "d", text: d }));

  function refreshWelcomeChecks() {
    const box = $("#checks");
    if (!box || !S.status) return;
    clear(box);
    const st = S.status, o = st.ollama || {};
    const c = (st.index && st.index.counts) || {};
    const row = (state, title, sub, action) => h("div", { class: "check" }, h("span", { class: "dot " + state }),
      h("div", { class: "txt" }, title, sub ? h("small", { text: sub }) : null), action || null);
    box.append(
      o.up ? row("ok", `Ollama is running (v${o.version})`, "The local engine that runs the AI model.")
        : o.installed ? row("bad", "Ollama is installed but not running", "Manthan can start it for you.",
          h("button", { class: "btn primary", on: { click: startOllama }, text: "Start Ollama" }))
          : row("bad", "Ollama is not installed", "It runs the AI model on this computer (free, about 1 GB). Search, Ratna and Vish work meanwhile.",
            h("div", { style: "display:flex;gap:6px" },
              h("button", { class: "btn primary", text: "Install Ollama", on: { click: (e) => { e.target.disabled = true; e.target.textContent = "Installing…"; call("install_ollama"); } } }),
              h("button", { class: "btn", text: "ollama.com", on: { click: () => call("open_url", "https://ollama.com/download") } }))),
      st.chat_ready ? row("ok", `Thinking model ready: ${shortModel(st.chat_model)}`)
        : row(o.up ? "warn" : "", `Thinking model: ${shortModel(st.chat_model)}`, "One-time download.",
          o.up ? h("button", { class: "btn primary", text: "Download", on: { click: () => openSettings("model") } }) : null),
      st.embed_ready ? row("ok", `Search model ready: ${st.embed_model}`)
        : row(o.up ? "warn" : "", `Search model: ${st.embed_model}`, "Finds passages by meaning, not just keywords. Keyword search works without it.",
          o.up ? h("button", { class: "btn", text: "Download", on: { click: () => pull(st.embed_model) } }) : null),
      c.files ? row("ok", `${c.files} files read: ${c.tables} tables, ${c.chunks} passages`, `${c.ratna || 0} findings and ${c.vish || 0} data problems in the panel on the right.`,
        h("button", { class: "btn", text: "Manage", on: { click: () => openSettings("data") } }))
        : row("", "No data yet", "Add a folder or files to begin, or try the sample data."));
  }

  function renderSuggestions() {
    const box = $("#suggest");
    if (!box) return;
    clear(box);
    const qs = [];
    for (const i of S.insights.filter((x) => x.kind === "ratna").slice(0, 3)) qs.push(`Explain this finding: ${i.title}`);
    const v = S.insights.find((x) => x.kind === "vish");
    if (v) qs.push(`What should I fix first in my data?`);
    if (S.insights.length) qs.push("Summarise what my files say, in five bullet points.");
    for (const q of qs) box.append(h("button", { text: q, on: { click: () => ask(q) } }));
  }

  /* ---------- thread ---------- */
  function renderThread() {
    const th = clear($("#thread"));
    if (!S.messages.length) { showWelcome(); return; }
    for (const m of S.messages) th.append(m.role === "user" ? userMsg(m.content) : botMsg(m).root);
    scrollDown(true);
  }
  const userMsg = (text) => h("div", { class: "msg user" }, h("div", { class: "bubble", text }));

  function scrollDown(force) {
    const sc = $("#scroller");
    if (!sc) return;
    const near = sc.scrollHeight - sc.scrollTop - sc.clientHeight < 160;
    if (force || near) sc.scrollTop = sc.scrollHeight;
  }

  function botMsg(m) {
    const meta = m.meta || {};
    const v = {
      root: h("div", { class: "msg bot" }),
      steps: h("details", { class: "steps" }),
      stepsBody: h("div", { class: "body" }),
      churn: h("div", { class: "churning" }),
      answer: h("div", { class: "answer" }),
      charts: h("div"),
      sources: h("div", { class: "sources" }),
      verify: h("div"),
      actions: h("div", { class: "msg-actions" }),
      sourceItems: meta.sources || [],
      text: m.content || "",
      id: m.id,
    };
    v.steps.append(h("summary", null, icon("chev"), h("span", { class: "steps-label", text: "How I got this" })), v.stepsBody);
    v.root.append(h("div", { class: "who" }, h("span", { html: I.churn, style: "display:inline-flex" }), "Manthan"),
      v.steps, v.churn, v.answer, v.charts, v.sources, v.verify, v.actions);
    v.steps.style.display = "none";
    v.churn.style.display = "none";
    if (m.content) { v.answer.innerHTML = MD.render(m.content); v.final = true; }
    wireAnswer(v);
    if (meta.tools && meta.tools.length) for (const t of meta.tools) addToolStep(v, t);
    if (meta.search_mode || (meta.sources && meta.sources.length)) addSearchStep(v, meta.sources || [], meta.search_mode);
    renderSources(v);
    if (meta.verify) renderVerify(v, meta.verify);
    if (m.id) renderActions(v, m, meta);
    return v;
  }

  function wireAnswer(v) {
    v.answer.querySelectorAll("button.cite").forEach((b) => b.addEventListener("click", () => showSource(v, b.dataset.cite)));
    v.answer.querySelectorAll("a[data-url]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); call("open_url", a.dataset.url); }));
  }

  function addSearchStep(v, sources, mode) {
    v.steps.style.display = "";
    const existing = v.stepsBody.querySelector(".step.search");
    const txt = sources.length ? `Searched your files (${mode === "hybrid" ? "meaning + keywords" : "keywords"}): ${sources.length} passage${sources.length === 1 ? "" : "s"}`
      : "Searched your files: nothing matched";
    const node = h("div", { class: "step search" }, h("span", { class: "label", text: "Search. " }), txt);
    if (existing) existing.replaceWith(node); else v.stepsBody.prepend(node);
  }

  function addToolStep(v, rec, pending) {
    v.steps.style.display = "";
    const args = rec.args || {};
    let node;
    if (rec.name === "run_sql") {
      node = h("div", { class: "step" + (rec.ok === false ? " bad" : "") },
        h("span", { class: "label", text: pending ? "Running SQL…" : rec.ok === false ? "SQL failed" : "Ran SQL" }),
        h("pre", { text: args.sql || "" }));
      if (rec.ok === false) node.append(h("div", { class: "err", text: rec.error || "" }));
      for (const f of rec.fixes || []) node.append(h("div", { class: "note", text: "Manthan fixed: " + f }));
      if (rec.result && rec.result.columns) {
        node.append(h("div", { class: "note", text: `${rec.result.row_count}${rec.result.truncated ? "+" : ""} row${rec.result.row_count === 1 ? "" : "s"} · ${rec.result.seconds}s` }));
        node.append(resultTable(rec.result));
        const chart = Charts.make(rec.result, fmt);
        if (chart) { clear(v.charts).append(chart); }
      }
    } else if (rec.name === "calculate") {
      node = h("div", { class: "step" + (rec.ok === false ? " bad" : "") }, h("span", { class: "label", text: "Calculated " }),
        h("code", { text: `${args.expression || ""}${rec.result != null ? " = " + rec.result : ""}` }),
        rec.ok === false ? h("div", { class: "err", text: rec.error }) : null);
    } else if (rec.name === "search_documents") {
      node = h("div", { class: "step" }, h("span", { class: "label", text: "Searched again: " }), `“${args.query || ""}”`,
        rec.result ? ` → ${rec.result.found} more passage(s)` : "");
    } else if (rec.name === "remember") {
      node = h("div", { class: "step" }, h("span", { class: "label", text: "Saved to memory: " }), `“${args.fact || ""}”`);
    } else {
      node = h("div", { class: "step bad" }, h("span", { class: "label", text: rec.name }), " ", rec.error || "");
    }
    node.dataset.tool = rec.name;
    return v.stepsBody.appendChild(node);
  }

  function resultTable(res, max) {
    const rows = res.rows.slice(0, max || 200);
    const num = res.columns.map((_, i) => rows.length && rows.every((r) => r[i] == null || typeof r[i] === "number"));
    const t = h("table", null,
      h("thead", null, h("tr", null, res.columns.map((c, i) => h("th", { class: num[i] ? "num" : null, text: c })))),
      h("tbody", null, rows.map((r) => h("tr", null, r.map((c, i) => h("td", { class: num[i] ? "num" : null, text: c == null ? "—" : num[i] ? fmt.full(c) : String(c) }))))));
    const box = h("details", { class: "result-wrap" }, h("summary", { class: "linkish", text: "Show table" }), h("div", { class: "result" }, t));
    return box;
  }

  function renderSources(v) {
    clear(v.sources);
    let items = v.sourceItems;
    if (v.final) {  // once the answer is written, show only the passages it actually cites
      const cited = new Set((v.text.match(/\[S\d{1,2}\]/g) || []).map((t) => t.slice(1, -1)));
      items = items.filter((s) => cited.has(s.tag));
    }
    for (const s of items) {
      v.sources.append(h("button", { class: "source", title: s.path, on: { click: () => showSource(v, s.tag) } },
        h("b", { text: s.tag }), h("span", { text: `${s.file}${s.locator ? " · " + s.locator : ""}` })));
    }
  }

  function showSource(v, tag) {
    const s = v.sourceItems.find((x) => x.tag === tag);
    if (!s) { toast(`${tag} is not one of the passages used here.`); return; }
    modal((pane) => {
      pane.append(h("h4", { text: `${s.tag} · ${s.file}` }), h("p", { class: "sub", text: `${s.locator || ""} ${s.path}` }),
        h("div", { class: "answer", html: MD.render(s.snippet + (s.snippet.length >= 320 ? "…" : "")) }),
        h("div", { style: "margin-top:14px; display:flex; gap:8px" },
          h("button", { class: "btn primary", text: "Open the file", on: { click: () => call("open_file", s.file_id) } }),
          h("button", { class: "btn", text: "Show full passage", on: { click: async () => {
            const full = await call("chunk_text", s.chunk_id);
            pane.querySelector(".answer").innerHTML = MD.render(full || "");
          } } })));
    }, true);
  }

  function renderVerify(v, r) {
    clear(v.verify);
    if (!r || !r.checked) return;
    const ok = !r.unverified.length;
    const derived = r.derived.length ? ` (${r.derived.length} worked out from them)` : "";
    const label = ok ? `✓ ${r.checked} number${r.checked === 1 ? "" : "s"} checked against your data${derived}`
      : `⚠ ${r.unverified.length} number${r.unverified.length === 1 ? "" : "s"} not found in your data: ${r.unverified.slice(0, 4).join(", ")}`;
    const detail = h("div", { class: "verify-detail" });
    detail.style.display = "none";
    const parts = [];
    if (r.found.length) parts.push("Found in your data: " + r.found.slice(0, 12).join(", "));
    for (const d of r.derived.slice(0, 6)) parts.push(`${d.number} = ${d.how}`);
    if (r.unverified.length) parts.push("Not found anywhere in the passages, tables or tool results: " + r.unverified.join(", ") + ". Treat these with care.");
    if (r.rechecked) parts.push("Manthan already asked the model to re-check once.");
    detail.textContent = parts.join(" · ");
    v.verify.append(h("button", { class: "verify " + (ok ? "ok" : "warn"), text: label, title: "Details",
      on: { click: () => { detail.style.display = detail.style.display === "none" ? "" : "none"; } } }), detail);
  }

  function renderActions(v, m, meta) {
    clear(v.actions);
    const rating = m.rating || 0;
    const up = h("button", { class: "icon-btn" + (rating > 0 ? " on" : ""), title: "Good answer (helps Manthan learn)", "aria-label": "Good answer",
      on: { click: async () => { await call("feedback", v.id, 1, null); m.rating = 1; renderActions(v, m, meta); toast("Thanks. Saved as a good example."); } } }, icon("up"));
    const down = h("button", { class: "icon-btn" + (rating < 0 ? " on" : ""), title: "Wrong or poor: correct it", "aria-label": "Poor answer",
      style: "transform: scaleY(-1)", on: { click: () => correctionBox(v, m, meta) } }, icon("up"));
    const copy = h("button", { class: "icon-btn", title: "Copy answer", "aria-label": "Copy answer", on: { click: () => copyText(v.text) } }, icon("copy"));
    const bits = [];
    if (meta.seconds != null) bits.push(`${meta.seconds}s`);
    if (meta.tok_per_s) bits.push(`${meta.tok_per_s} tok/s`);
    if (meta.model) bits.push(shortModel(meta.model));
    if (meta.deep) bits.push("deep");
    v.actions.append(up, down, copy, h("span", { class: "meta", text: bits.join(" · ") }));
  }

  function correctionBox(v, m, meta) {
    if (v.root.querySelector(".correction")) return;
    const ta = h("textarea", { placeholder: "What is the right answer? Manthan will learn from it (used in training data and as a style example)." });
    const box = h("div", { class: "correction" }, ta, h("div", { style: "display:flex; gap:8px" },
      h("button", { class: "btn primary", text: "Save correction", on: { click: async () => {
        await call("feedback", v.id, -1, ta.value.trim() || null); m.rating = -1; box.remove(); renderActions(v, m, meta); toast("Correction saved.");
      } } }),
      h("button", { class: "btn", text: "Cancel", on: { click: () => box.remove() } })));
    v.actions.after(box);
    ta.focus();
  }

  function copyText(text) {
    const ta = h("textarea", { style: "position:fixed; left:-9999px" });
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); toast("Copied."); } catch (e) { toast("Could not copy."); }
    ta.remove();
  }

  /* ---------- composer & sending ---------- */
  function composer() {
    const ta = h("textarea", { id: "composer-input", rows: "1", placeholder: "Ask about your data…  (Hinglish works too)", "aria-label": "Message",
      on: {
        input: () => { ta.style.height = "auto"; ta.style.height = Math.min(220, ta.scrollHeight) + "px"; updateSend(); },
        keydown: (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); } },
      } });
    const deep = h("label", { class: "switch", title: "Slower, more careful: plans, checks every number, re-checks if needed." },
      h("input", { type: "checkbox", id: "deep" }), h("span", { class: "track" }), "Think deeply");
    const send = h("button", { class: "send", id: "send-btn", title: "Send (Enter)", "aria-label": "Send", html: I.send, on: { click: () => (S.busy ? stop() : submit()) } });
    return h("div", { class: "composer" }, ta, h("div", { class: "row" }, deep, h("span", { class: "hint", text: "Enter to send · Shift+Enter for a new line · answers stay on this computer" }), send));
  }
  function updateSend() {
    const b = $("#send-btn"), ta = $("#composer-input");
    if (!b) return;
    b.classList.toggle("stop", S.busy);
    b.innerHTML = S.busy ? I.stop : I.send;
    b.title = S.busy ? "Stop (Esc)" : "Send (Enter)";
    b.disabled = !S.busy && !ta.value.trim();
  }
  function ask(text) { const ta = $("#composer-input"); ta.value = text; ta.dispatchEvent(new Event("input")); submit(); }
  async function submit() {
    const ta = $("#composer-input");
    const text = ta.value.trim();
    if (!text || S.busy) return;
    ta.value = ""; ta.style.height = "auto";
    if (!S.chatId) { clear($("#thread")); }
    $("#thread").append(userMsg(text));
    const v = botMsg({ content: "", meta: {} });
    v.churn.style.display = "";
    v.churn.innerHTML = I.spin;
    v.churn.append(h("span", { class: "ctext", text: "Churning…" }));
    v.answer.classList.add("cursor");
    $("#thread").append(v.root);
    S.live = v;
    S.busy = true; updateSend(); scrollDown(true);
    const deep = $("#deep").checked;
    try {
      const r = await api().send(S.chatId, text, deep);
      if (r && r.error) { finishLive(); toast(r.error, 5000); return; }
      if (r && r.chat_id && S.chatId !== r.chat_id) {
        S.chatId = r.chat_id;
        S.chats = await api().chats(); renderChats(); renderTopbar();
      }
    } catch (e) { finishLive(); toast(String(e.message || e), 5000); }
  }
  function stop() { api().stop(); }
  function finishLive() {
    S.busy = false;
    if (S.live) { S.live.answer.classList.remove("cursor"); S.live.churn.style.display = "none"; }
    S.live = null; updateSend();
  }

  let rafPending = false;
  function paintLive() {
    if (rafPending) return;
    rafPending = true;
    requestAnimationFrame(() => {
      rafPending = false;
      const v = S.live;
      if (!v) return;
      v.answer.innerHTML = MD.render(v.text);
      wireAnswer(v);
      scrollDown();
    });
  }

  /* ---------- events from Python ---------- */
  function onEvent(e) {
    const v = S.live;
    switch (e.type) {
      case "status":
        if (v) { const t = v.churn.querySelector(".ctext"); if (t) t.textContent = e.text; }
        break;
      case "sources":
        if (v) { v.sourceItems = e.items; renderSources(v); addSearchStep(v, e.items, e.mode); }
        break;
      case "thinking":
        if (v) {
          if (!v.thinkEl) {
            v.steps.style.display = "";
            v.thinkEl = h("div", { class: "thinking" });
            v.stepsBody.append(h("div", { class: "step" }, h("span", { class: "label", text: "Thinking" }), v.thinkEl));
          }
          v.thinkEl.textContent += e.text;
        }
        break;
      case "token":
        if (v) { v.text += e.text; paintLive(); }
        break;
      case "step_end":
        if (v) {
          if (v.text.trim()) { v.steps.style.display = ""; v.stepsBody.append(h("div", { class: "step" }, h("span", { class: "note", text: v.text.trim() }))); }
          v.text = ""; v.answer.innerHTML = "";
        }
        break;
      case "tool_start":
        if (v) { v.pendingStep = addToolStep(v, { name: e.name, args: e.args }, true); v.steps.open = true; scrollDown(); }
        break;
      case "tool":
        if (v) {
          const node = addToolStep(v, e.record);
          if (v.pendingStep) { v.pendingStep.replaceWith(node); v.pendingStep = null; }
          scrollDown();
        }
        break;
      case "redo":
        if (v) {
          if (v.text.trim()) v.stepsBody.append(h("div", { class: "step bad" }, h("span", { class: "label", text: "First draft had numbers not in your data. Re-checking. " }),
            h("span", { class: "note", text: v.text.trim().slice(0, 400) })));
          v.text = ""; v.answer.innerHTML = "";
        }
        break;
      case "verify":
        if (v) renderVerify(v, e.result);
        break;
      case "memory":
        S.memory = e.items;
        break;
      case "offline":
        refreshStatus();
        break;
      case "error":
        toast(e.text, 6000);
        break;
      case "done":
        if (v) {
          v.text = e.content || v.text;
          v.answer.innerHTML = MD.render(v.text);
          wireAnswer(v);
          v.id = e.message_id;
          v.final = true;
          renderSources(v);
          v.steps.open = false;
          if (e.message_id) renderActions(v, { id: e.message_id, rating: 0 }, e.meta || {});
        }
        finishLive();
        api().chats().then((c) => { S.chats = c; renderChats(); renderTopbar(); });
        break;
      case "index":
        if (S.status) { S.status.index = e.state; renderSide(); }
        if (!e.state.busy) debounceInsights();
        break;
      case "pull":
        S.pulls[e.model] = e;
        renderPullProgress(e);
        if (e.status === "success") { toast(`${shortModel(e.model)} is ready.`); refreshStatus(); }
        if (e.error) toast(`Download failed: ${e.error}`, 6000);
        break;
      case "exam":
        examEvent(e);
        break;
      case "dropped":
        toast(e.added ? `Added ${e.added} item${e.added === 1 ? "" : "s"}. Reading now…` : (e.error || "Nothing to add."));
        break;
      case "toast":
        toast(e.text);
        break;
      default:
        break;
    }
  }
  window.Manthan = { onEvents(list) { for (const e of list) { try { onEvent(e); } catch (err) { console.error(err); } } } };

  let insightTimer = null;
  function debounceInsights() {
    clearTimeout(insightTimer);
    insightTimer = setTimeout(async () => {
      S.insights = await api().insights();
      renderInsights();
      if (!S.chatId) { refreshWelcomeChecks(); renderSuggestions(); }
    }, 400);
  }

  /* ---------- Ratna & Vish panel ---------- */
  function renderInsights() {
    const tabs = $("#insight-tabs"), list = $("#insight-list");
    if (!tabs) return;
    clear(tabs); clear(list);
    const ratna = S.insights.filter((i) => i.kind === "ratna"), vish = S.insights.filter((i) => i.kind === "vish");
    tabs.append(
      h("button", { class: "tab ratna" + (S.tab === "ratna" ? " on" : ""), on: { click: () => { S.tab = "ratna"; renderInsights(); } } }, icon("gem"), ` Ratna · ${ratna.length}`),
      h("button", { class: "tab vish" + (S.tab === "vish" ? " on" : ""), on: { click: () => { S.tab = "vish"; renderInsights(); } } }, icon("drop"), ` Vish · ${vish.length}`));
    const items = S.tab === "ratna" ? ratna : vish;
    if (!items.length) {
      list.append(h("div", { class: "empty", text: S.tab === "ratna" ? "Findings (trends, top contributors, spikes) appear here once you add a table."
        : "Data problems (duplicates, blanks, typos, missing days) appear here. None found yet." }));
      return;
    }
    for (const i of items) list.append(insightCard(i));
  }
  function insightCard(i) {
    const proofBox = h("div");
    const node = h("div", { class: "insight " + i.kind },
      h("div", { class: "it", text: i.title }),
      h("div", { class: "idt", text: i.detail }),
      h("div", { class: "src", text: `${i.file_name || ""}${i.table_name ? " · table " + i.table_name : ""}` }),
      h("div", { class: "acts" },
        h("button", { class: "linkish", text: "Proof", on: { click: async () => {
          if (proofBox.firstChild) { clear(proofBox); return; }
          const res = await call("proof", i.id);
          if (res.error) { proofBox.append(h("div", { class: "err", text: res.error })); return; }
          const chart = Charts.make(res, fmt);
          if (chart) proofBox.append(chart);
          const tb = resultTable(res, 60); tb.open = !chart; proofBox.append(tb);
          proofBox.append(h("details", null, h("summary", { class: "linkish muted", text: "Show the query" }), h("pre", { text: res.sql })));
        } } }),
        h("button", { class: "linkish", text: "Ask about it", on: { click: () => ask(i.kind === "ratna" ? `Explain this finding and what might be behind it: ${i.title}`
          : `Show me the rows behind this data problem and how to fix it: ${i.title}`) } }),
        h("button", { class: "linkish muted", text: "Dismiss", on: { click: async () => { await call("dismiss_insight", i.id); S.insights = S.insights.filter((x) => x.id !== i.id); renderInsights(); } } })),
      proofBox);
    return node;
  }

  /* ---------- data actions ---------- */
  async function addFolder() { const r = await call("add_folder"); if (r && r.added) toast(`Added ${r.added}. Reading now…`); if (r && r.error) toast(r.error, 5000); refreshSettingsPane(); }
  async function addFiles() { const r = await call("add_files"); if (r && r.added) toast(`Added ${r.added} file${r.added === 1 ? "" : "s"}. Reading now…`); if (r && r.error) toast(r.error, 5000); refreshSettingsPane(); }
  async function loadSamples() { const r = await call("load_samples"); if (r && r.ok) toast("Sample data added. Reading it now…"); refreshSettingsPane(); }
  async function startOllama() { toast("Starting Ollama…"); const r = await call("start_ollama"); toast(r.ok ? "Ollama is running." : `Could not start Ollama: ${r.state}`, 4000); refreshStatus(); }
  async function pull(model) { toast(`Downloading ${shortModel(model)}… you can keep working.`); await call("pull", model); openSettings("model"); }

  /* ---------- modal & settings ---------- */
  let settingsPane = null, settingsTab = "data";
  function modal(build, small) {
    const root = $("#modal-root");
    clear(root);
    const pane = h("div", { class: "pane" });
    const close = () => { clear(root); settingsPane = null; document.removeEventListener("keydown", esc); };
    const esc = (e) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", esc);
    const box = small ? h("div", { class: "modal", style: "grid-template-columns:1fr; width:min(640px,92vw); height:auto; max-height:80vh" }, pane)
      : h("div", { class: "modal" });
    const bd = h("div", { class: "backdrop", on: { mousedown: (e) => { if (e.target === bd) close(); } } }, box);
    pane.append(h("button", { class: "icon-btn close", text: "✕", "aria-label": "Close", on: { click: close } }));
    root.append(bd);
    build(pane, box, close);
    return { pane, close };
  }

  function openSettings(tab) {
    settingsTab = tab || settingsTab;
    modal((pane, box) => {
      const nav = h("nav", null, h("h3", { text: "Settings" }));
      const tabs = [["data", "Your data"], ["model", "Model"], ["memory", "Memory"], ["train", "Pariksha & training"], ["about", "Look & privacy"]];
      for (const [k, label] of tabs) nav.append(h("button", { class: k === settingsTab ? "on" : null, text: label, on: { click: () => openSettings(k) } }));
      box.append(nav, pane);
      settingsPane = pane;
      refreshSettingsPane();
    });
  }
  async function refreshSettingsPane() {
    const pane = settingsPane;
    if (!pane) return;
    const closeBtn = pane.querySelector(".close");
    clear(pane); if (closeBtn) pane.append(closeBtn);
    if (settingsTab === "data") await paneData(pane);
    else if (settingsTab === "model") await paneModel(pane);
    else if (settingsTab === "memory") paneMemory(pane);
    else if (settingsTab === "train") paneTrain(pane);
    else paneAbout(pane);
  }

  async function paneData(pane) {
    const src = await call("sources");
    pane.append(h("h4", { text: "Your data" }), h("p", { class: "sub", text: "Manthan only reads these. It never changes, moves or uploads your files. New and edited files are picked up automatically." }),
      h("div", { style: "display:flex; gap:8px; flex-wrap:wrap" },
        h("button", { class: "btn primary", text: "Add folder", on: { click: addFolder } }),
        h("button", { class: "btn", text: "Add files", on: { click: addFiles } }),
        h("button", { class: "btn", text: "Connect a database", on: { click: () => dbWizard(pane) } }),
        h("button", { class: "btn", text: "Re-scan now", on: { click: async () => { await call("rescan"); toast("Re-scanning…"); } } }),
        S.sampleDir ? h("button", { class: "btn", text: "Add sample data", on: { click: loadSamples } }) : null));
    const list = h("div", { class: "row-list" });
    if (!src.length) list.append(h("div", { class: "empty", text: "Nothing added yet. Tip: you can also drag files or folders onto the window." }));
    for (const s of src) {
      const errs = h("div");
      if (s.db) { list.append(dbRow(pane, s)); continue; }
      list.append(h("div", { class: "row-item" },
        h("div", { class: "grow" }, h("div", { text: s.path, title: s.path }),
          h("small", { text: `${s.n_files} file${s.n_files === 1 ? "" : "s"} · ${s.n_tables || 0} table file${s.n_tables === 1 ? "" : "s"} · ${s.n_chunks} passages${s.n_errors ? ` · ${s.n_errors} could not be read` : ""}` }), errs),
        s.n_errors ? h("button", { class: "linkish", text: "Why?", on: { click: async () => {
          clear(errs);
          const files = await call("files", s.id);
          for (const f of files.filter((x) => x.status === "error")) errs.append(h("div", { class: "err", text: `${f.name}: ${f.error}` }));
        } } }) : null,
        h("button", { class: "btn danger", text: "Remove", on: { click: async () => { await call("remove_source", s.id); toast("Removed. Its index was deleted too."); refreshSettingsPane(); debounceInsights(); } } })));
    }
    pane.append(list, h("p", { class: "sub", text: "Reads: CSV, TSV, Excel (.xlsx), PDF (with text), Word (.docx), PowerPoint (.pptx), Markdown, text, HTML, JSON, and databases (PostgreSQL, MySQL/MariaDB, SQLite, DuckDB). Scanned PDFs (images only) are skipped." }),
      h("button", { class: "linkish", text: "Show the query log (every SQL query the AI ran)", on: { click: () => auditView(pane) } }));
  }

  function dbRow(pane, s) {
    const d = s.db;
    const status = d.connected ? h("span", { class: "chip" }, h("span", { class: "dot ok" }), "connected · read-only")
      : h("span", { class: "chip" }, h("span", { class: "dot bad" }), "not connected");
    const extra = h("div");
    const server = d.kind === "postgres" || d.kind === "mysql";
    if (!d.connected) {
      const pw = h("input", { type: "password", placeholder: "Password", "aria-label": "Password", style: "border:1px solid var(--line-strong);border-radius:8px;padding:4px 8px" });
      extra.append(h("div", { class: "err", text: d.error || "" }), h("div", { style: "display:flex;gap:6px;margin-top:6px" }, server ? pw : null,
        h("button", { class: "btn", text: "Reconnect", on: { click: async () => {
          const r = await call("db_reconnect", d.id, pw.value || null);
          if (r.error) toast(r.error, 6000); else { toast("Connected."); refreshSettingsPane(); debounceInsights(); }
        } } })));
    }
    return h("div", { class: "row-item", style: "align-items:flex-start" },
      h("div", { class: "grow" }, h("div", null, h("b", { text: d.name }), " ", status),
        h("small", { text: `${d.label} · ${d.tables.length} table${d.tables.length === 1 ? "" : "s"} · ${d.allow_training ? "allowed" : "not used"} in training exports${server ? ` · password ${d.password === "saved" ? "in your keychain" : "not saved"}` : ""}` }), extra),
      d.connected ? h("button", { class: "btn", text: "Tables & privacy", on: { click: () => dbTablesStep(pane, { editId: d.id }) } }) : null,
      h("button", { class: "btn danger", text: "Remove", on: { click: async () => {
        await call("remove_source", s.id); toast("Disconnected. Its tables, findings and saved password were removed."); refreshSettingsPane(); debounceInsights();
      } } }));
  }

  async function dbWizard(pane) {
    const kinds = await call("db_kinds");
    const closeBtn = pane.querySelector(".close");
    clear(pane); if (closeBtn) pane.append(closeBtn);
    pane.append(h("h4", { text: "Connect a database" }),
      h("p", { class: "sub", text: "Manthan becomes an AI for your database, on this computer. It opens the database read-only, the AI sees only the tables and columns you tick, sensitive columns can be masked or hidden, and every query is checked before it runs and written to a log." }));
    const form = h("div");
    const typeRow = h("div", { class: "cards", style: "grid-template-columns:repeat(4,1fr);margin:6px 0 16px" });
    let kind = "postgres";
    const draw = () => {
      clear(form);
      const k = kinds[kind];
      const field = (label, input) => h("div", { class: "field" }, h("label", { text: label }), input);
      const inp = (attrs) => h("input", Object.assign({ type: "text", style: "border:1px solid var(--line-strong);border-radius:8px;padding:6px 8px" }, attrs));
      const f = {
        name: inp({ placeholder: "shop" }),
        host: inp({ value: "127.0.0.1" }), port: inp({ value: String(k.port || "") }), database: inp({ placeholder: "database name" }),
        user: inp({ placeholder: "a read-only user" }), password: inp({ type: "password" }), path: inp({ placeholder: "C:\\path\\to\\file.sqlite" }),
      };
      form.append(field("Name in Manthan (used as a prefix, e.g. shop__orders)", f.name));
      if (k.server) {
        form.append(h("div", { style: "display:grid;grid-template-columns:2fr 1fr;gap:10px" }, field("Host", f.host), field("Port", f.port)),
          field("Database", f.database), h("div", { style: "display:grid;grid-template-columns:1fr 1fr;gap:10px" }, field("User", f.user), field("Password", f.password)),
          h("p", { class: "sub", text: "Tip: create a read-only database user for Manthan. The password is kept in your system's keychain, never in Manthan's files, and never shown to the AI." }));
      } else {
        form.append(field("File", h("div", { style: "display:flex;gap:6px" }, f.path,
          h("button", { class: "btn", text: "Browse", on: { click: async () => { const p = await call("db_pick_file"); if (p) { f.path.value = p; if (!f.name.value) f.name.value = p.split(/[\\/]/).pop().replace(/\.[^.]+$/, ""); } } } }))));
      }
      const err = h("div", { class: "err" });
      const go = h("button", { class: "btn primary", text: "Connect and list tables", on: { click: async () => {
        clear(err); go.disabled = true; go.textContent = "Connecting…";
        const params = k.server ? { host: f.host.value.trim(), port: parseInt(f.port.value, 10) || k.port, database: f.database.value.trim(), user: f.user.value.trim() }
          : { path: f.path.value.trim() };
        const r = await call("db_inspect", kind, params, f.password.value || null);
        go.disabled = false; go.textContent = "Connect and list tables";
        if (r.error) { err.textContent = r.error; return; }
        dbTablesStep(pane, { kind, name: f.name.value.trim() || params.database || "db", params, password: f.password.value || null, tables: r.tables });
      } } });
      form.append(go, err);
    };
    for (const [key, k] of Object.entries(kinds)) {
      typeRow.append(h("button", { class: "card" + (key === kind ? " on" : ""), style: key === kind ? "border-color:var(--accent)" : null,
        on: { click: () => { kind = key; typeRow.querySelectorAll(".card").forEach((c) => { c.style.borderColor = ""; }); typeRow.querySelector(`[data-k="${key}"]`).style.borderColor = "var(--accent)"; draw(); } },
        "data-k": key }, h("div", { class: "k", text: k.label }), h("div", { class: "d", text: k.server ? "server" : "file on this computer" })));
    }
    pane.append(typeRow, form);
    draw();
  }

  async function dbTablesStep(pane, ctx) {
    let tables = ctx.tables, allow = false, name = ctx.name, label = "";
    if (ctx.editId) {
      const r = await call("db_tables", ctx.editId);
      if (r.error) { toast(r.error, 6000); return; }
      tables = r.tables; allow = r.allow_training; name = r.name; label = r.label;
    }
    const closeBtn = pane.querySelector(".close");
    clear(pane); if (closeBtn) pane.append(closeBtn);
    pane.append(h("h4", { text: ctx.editId ? `Tables & privacy: ${name}` : "Choose what the AI may see" }),
      h("p", { class: "sub", text: (label ? label + ". " : "") + "Tick tables. For each column choose Show, Mask (shown as a stable pseudonym like masked-3f2a9c1e, so counts and joins still work) or Hide. Sensitive-looking columns are already masked or hidden." }));
    const rows = [];
    const list = h("div", { class: "row-list" });
    for (const t of tables) {
      const tick = h("input", { type: "checkbox", checked: (ctx.editId ? t.selected : tables.length <= 12) ? true : null });
      const cols = h("div", { style: "display:none;margin-top:8px;display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:6px" });
      cols.style.display = "none";
      const selects = {};
      for (const c of t.columns) {
        const sel = h("select", { style: "border:1px solid var(--line);border-radius:6px;padding:2px 4px;font-size:12px" });
        for (const [v, l] of [["show", "Show"], ["mask", "Mask"], ["hide", "Hide"]]) sel.append(h("option", { value: v, text: l, selected: c.policy === v ? true : null }));
        selects[c.name] = sel;
        cols.append(h("div", { style: "display:flex;align-items:center;gap:6px;font-size:12.5px" }, sel, h("span", { text: `${c.name}` }), h("small", { style: "color:var(--ink-3)", text: c.type })));
      }
      const masked = t.columns.filter((c) => c.policy !== "show").length;
      rows.push({ t, tick, selects });
      list.append(h("div", { class: "row-item", style: "display:block" },
        h("div", { style: "display:flex;align-items:center;gap:10px" }, tick, h("div", { class: "grow" }, h("div", { text: t.table }),
          h("small", { text: `${t.columns.length} columns${masked ? ` · ${masked} masked or hidden` : ""}` })),
          h("button", { class: "linkish", text: "Columns", on: { click: () => { cols.style.display = cols.style.display === "none" ? "grid" : "none"; } } })),
        cols));
    }
    const allowBox = h("input", { type: "checkbox", checked: allow ? true : null });
    const err = h("div", { class: "err" });
    const save = h("button", { class: "btn primary", text: ctx.editId ? "Save" : "Connect these tables", on: { click: async () => {
      const selections = rows.filter((r) => r.tick.checked).map((r) => ({ table: r.t.table, columns: Object.fromEntries(Object.entries(r.selects).map(([k, s]) => [k, s.value])) }));
      if (!selections.length) { err.textContent = "Tick at least one table."; return; }
      save.disabled = true; save.textContent = "Reading the tables…";
      const r = ctx.editId ? await call("db_update", ctx.editId, selections, allowBox.checked)
        : await call("db_add", ctx.kind, name, ctx.params, ctx.password, selections, allowBox.checked);
      save.disabled = false; save.textContent = ctx.editId ? "Save" : "Connect these tables";
      if (r.error) { err.textContent = r.error; return; }
      toast(ctx.editId ? "Saved." : `Connected ${r.tables} table${r.tables === 1 ? "" : "s"}. Ratna & Vish are on their way.`);
      debounceInsights(); settingsTab = "data"; refreshSettingsPane();
    } } });
    pane.append(list, h("label", { class: "switch", style: "margin:6px 0 14px" }, allowBox, h("span", { class: "track" }), "Allow these tables in training exports (off = they never leave this computer, even if you train on Kaggle)"),
      h("div", { style: "display:flex;gap:8px" }, save, h("button", { class: "btn", text: "Cancel", on: { click: () => refreshSettingsPane() } })), err);
  }

  async function auditView(pane) {
    const rows = await call("db_audit", 200);
    const closeBtn = pane.querySelector(".close");
    clear(pane); if (closeBtn) pane.append(closeBtn);
    pane.append(h("h4", { text: "Query log" }), h("p", { class: "sub", text: "Every SQL query the AI wrote, newest first, with where it ran and whether Manthan allowed it. Stored in logs/queries.jsonl in Manthan's data folder." }));
    if (!rows.length) pane.append(h("div", { class: "empty", text: "No queries yet." }));
    for (const e of rows) {
      pane.append(h("div", { class: "step" + (e.ok ? "" : " bad"), style: "margin-bottom:8px" },
        h("div", { class: "note", text: `${e.time} · ${e.source} · ${e.ok ? `${e.rows} rows · ${e.seconds}s` : "blocked: " + (e.error || "")}` }),
        h("pre", { text: e.sql })));
    }
    pane.append(h("button", { class: "btn", text: "Back", on: { click: () => refreshSettingsPane() } }));
  }

  function renderPullProgress(e) {
    const bar = document.querySelector(`[data-pull="${CSS.escape(e.model)}"]`);
    if (!bar) return;
    const pct = e.total ? Math.round((e.completed / e.total) * 100) : null;
    bar.querySelector("i").style.width = (pct == null ? 5 : pct) + "%";
    const t = bar.parentElement.querySelector(".pull-text");
    if (t) t.textContent = e.error ? `Failed: ${e.error}` : e.status === "success" ? "Ready" : `${e.status || ""}${pct != null ? " · " + pct + "%" : ""}`;
  }

  async function paneModel(pane) {
    const m = await call("models");
    S.status = m.status;
    const o = m.status.ollama;
    pane.append(h("h4", { text: "Model" }), h("p", { class: "sub", text: `Runs on this computer with Ollama. This machine: ${m.ram_gb} GB RAM. Recommended: ${shortModel(m.recommended)}.` }));
    const stat = h("div", { class: "row-item" }, h("span", { class: "dot " + (o.up ? "ok" : "bad") }),
      h("div", { class: "grow" }, h("div", { text: o.up ? `Ollama ${o.version} is running at ${o.url}` : o.installed ? "Ollama is installed but not running" : "Ollama is not installed" }),
        h("small", { text: o.up ? (o.started_by_us ? "Started by Manthan; it stops when you close Manthan." : "Started outside Manthan.") : "Needed for answers. Search, Ratna and Vish work without it." })),
      !o.up && o.installed ? h("button", { class: "btn primary", text: "Start", on: { click: async () => { await startOllama(); refreshSettingsPane(); } } }) : null,
      !o.installed && !o.up ? h("button", { class: "btn", text: "Get Ollama", on: { click: () => call("open_url", "https://ollama.com/download") } }) : null);
    pane.append(stat);
    if (o.up) {
      const chatSel = h("select", { on: { change: async (e) => { await call("set_setting", "chat_model", e.target.value); toast("Model changed."); refreshStatus(); } } });
      const installed = m.installed.filter((n) => !/embed/i.test(n));
      for (const n of installed) chatSel.append(h("option", { value: n, text: n, selected: n === m.chat_model ? true : null }));
      if (!installed.length) chatSel.append(h("option", { text: "No chat model downloaded yet" }));
      pane.append(h("div", { class: "field" }, h("label", { text: "Thinking model (used for answers)" }), chatSel));
      pane.append(h("p", { class: "sub", text: "Download models (one time):" }));
      const list = h("div", { class: "row-list" });
      for (const r of m.catalog) {
        const have = m.installed.some((n) => n === r.name || n === r.name + ":latest");
        list.append(h("div", { class: "row-item" },
          h("div", { class: "grow" }, h("div", { text: `${r.label}` }), h("small", { text: `${r.name} · ${r.size_gb} GB${r.kind === "embed" ? " · search model" : ""}${r.min_ram_gb ? ` · best with ${r.min_ram_gb} GB+ RAM` : ""}` }),
            h("div", { class: "progress", "data-pull": r.name, style: S.pulls[r.name] ? "" : "display:none" }, h("i")), h("small", { class: "pull-text" })),
          have ? h("span", { class: "chip", text: "Downloaded" })
            : h("button", { class: "btn", text: "Download", on: { click: async (ev) => {
              ev.target.disabled = true; const bar = list.querySelector(`[data-pull="${CSS.escape(r.name)}"]`); bar.style.display = "";
              await call("pull", r.name);
            } } }),
          have && r.kind !== "embed" && r.name !== m.chat_model ? h("button", { class: "btn", text: "Use", on: { click: async () => { await call("set_setting", "chat_model", r.name); refreshSettingsPane(); refreshStatus(); } } }) : null,
          have && r.kind === "embed" && r.name !== m.embed_model ? h("button", { class: "btn", text: "Use", on: { click: async () => { await call("set_setting", "embed_model", r.name); toast("Search model changed; passages will be re-learned."); refreshSettingsPane(); } } }) : null));
        if (S.pulls[r.name]) setTimeout(() => renderPullProgress(S.pulls[r.name]), 0);
      }
      pane.append(list);
    }
  }

  function paneMemory(pane) {
    pane.append(h("h4", { text: "Memory" }), h("p", { class: "sub", text: "What Manthan knows about you. It is added to every chat. Say “remember that …” in a chat, or add it here." }));
    const list = h("div", { class: "row-list" });
    const draw = () => {
      clear(list);
      if (!S.memory.length) list.append(h("div", { class: "empty", text: "Nothing yet." }));
      for (const m of S.memory) {
        const inp = h("input", { type: "text", value: m.text, "aria-label": "Memory", on: { change: async (e) => { await call("memory_update", m.id, e.target.value); toast("Updated."); } } });
        list.append(h("div", { class: "row-item mem-item" }, inp, h("small", { text: m.source === "auto" ? "noted by Manthan" : "" }),
          h("button", { class: "btn danger", text: "Forget", on: { click: async () => { S.memory = await call("memory_delete", m.id); draw(); } } })));
      }
    };
    draw();
    const add = h("input", { type: "text", placeholder: "e.g. I manage the Delhi and Jaipur outlets. Keep answers short.", style: "flex:1", "aria-label": "New memory" });
    pane.append(list, h("div", { class: "row-item" }, add, h("button", { class: "btn primary", text: "Add", on: { click: async () => {
      if (!add.value.trim()) return; S.memory = await call("memory_add", add.value.trim()); add.value = ""; draw();
    } } })));
  }

  function paneTrain(pane) {
    pane.append(h("h4", { text: "Pariksha: how good is the model on YOUR data?" }),
      h("p", { class: "sub", text: "Manthan writes an exam from your tables. The right answers come from SQL, so grading is exact. Takes a few minutes on a laptop." }));
    const out = h("div", { id: "exam-out" });
    const last = S.settings.last_exam;
    pane.append(h("div", { style: "display:flex; gap:8px; align-items:center" },
      h("button", { class: "btn primary", id: "exam-btn", text: S.exam && S.exam.running ? "Running…" : "Run the exam (10 questions)", disabled: S.exam && S.exam.running ? true : null,
        on: { click: async () => { S.exam = { running: true, rows: [] }; examRender(); await call("exam_run", 10); } } })), out);
    examRender(last);
    pane.append(h("h4", { text: "Teach the model your data", style: "margin-top:26px" }),
      h("p", { class: "sub", text: "Optional. 👍 answers, your corrections and exam questions with the exact SQL become training examples. You fine-tune on a free Kaggle GPU, then import the result here. Pariksha only suggests the new model if it scores higher." }));
    const tout = h("div");
    pane.append(h("div", { style: "display:flex; gap:8px; flex-wrap:wrap" },
      h("button", { class: "btn", text: "1. Export training data", on: { click: async () => {
        const r = await call("train_export"); clear(tout);
        tout.append(h("p", { text: `Wrote ${r.examples} examples (${r.from_feedback} from your feedback, ${r.from_exam} from the exam) to ${r.folder}` }),
          h("button", { class: "btn", text: "Open the folder", on: { click: () => call("open_home", "training") } }),
          h("p", { class: "sub", text: "Then follow HOW_TO_TRAIN.md in that folder (about 1 hour on Kaggle). Only upload data you are allowed to upload." }));
      } } }),
      h("button", { class: "btn", text: "2. Import tuned model (.gguf)", on: { click: async () => {
        clear(tout).append(h("p", { class: "sub", text: "Importing… then Pariksha compares old and new. This takes a while." }));
        const r = await call("train_import");
        clear(tout);
        if (!r || r.cancelled) return;
        if (r.error) { tout.append(h("div", { class: "err", text: r.error })); return; }
        tout.append(h("p", { text: `New model ${r.name}: ${r.new_score}/${r.total}. Current ${shortModel(r.old_model)}: ${r.old_score}/${r.total}.` }),
          r.new_score > r.old_score ? h("button", { class: "btn primary", text: `Use ${r.name}`, on: { click: async () => { await call("set_setting", "chat_model", r.name); toast("Switched."); refreshStatus(); } } })
            : h("p", { class: "sub", text: "The new model did not score higher, so Manthan keeps the current one." }));
      } } })), tout);
  }
  function examRender(last) {
    const out = $("#exam-out");
    if (!out) return;
    clear(out);
    const ex = S.exam;
    if (ex && ex.running) {
      out.append(h("p", { text: `Question ${Math.min(ex.i + 1 || 1, ex.n || 10)} of ${ex.n || 10}: ${ex.q || ""}` }),
        h("div", { class: "progress" }, h("i", { style: `width:${ex.n ? Math.round(((ex.i || 0) / ex.n) * 100) : 3}%` })));
    }
    const sum = (ex && ex.summary) || last;
    if (sum) {
      out.append(h("div", { class: "score", text: `${sum.score} / ${sum.total}` }),
        h("p", { class: "sub", text: `${shortModel(sum.model)} · ${sum.seconds}s · ${sum.date}` }));
      const rows = (sum.results || []).map((r) => h("tr", null, h("td", { text: r.correct ? "✓" : "✗" }), h("td", { text: r.question }),
        h("td", { class: "num", text: typeof r.expected === "number" ? fmt.full(r.expected) : String(r.expected) }), h("td", { class: "num", text: `${r.seconds}s` })));
      if (rows.length) out.append(h("div", { class: "result" }, h("table", null, h("thead", null, h("tr", null, h("th"), h("th", { text: "Question" }), h("th", { class: "num", text: "Right answer" }), h("th", { class: "num", text: "Time" }))), h("tbody", null, rows))));
    }
  }
  function examEvent(e) {
    S.exam = S.exam || { running: true };
    if (e.phase === "question") { S.exam.i = e.i; S.exam.n = e.n; S.exam.q = e.question; }
    if (e.phase === "done") { S.exam = { running: false, summary: e.summary }; S.settings.last_exam = e.summary; toast(`Pariksha: ${e.summary.score}/${e.summary.total}`); }
    if (e.phase === "error") { S.exam = { running: false }; toast(e.text, 6000); }
    const btn = $("#exam-btn");
    if (btn) { btn.disabled = S.exam.running; btn.textContent = S.exam.running ? "Running…" : "Run the exam (10 questions)"; }
    examRender();
  }

  function paneAbout(pane) {
    const sel = (key, opts) => {
      const s = h("select", { on: { change: async (e) => { S.settings[key] = e.target.value; await call("set_setting", key, e.target.value);
        if (key === "theme") applyTheme(); if (key === "number_style") { S.style = await call("number_style"); } toast("Saved."); } } });
      for (const [v, l] of opts) s.append(h("option", { value: v, text: l, selected: S.settings[key] === v ? true : null }));
      return s;
    };
    const st = S.status || {};
    pane.append(h("h4", { text: "Look" }),
      h("div", { class: "field" }, h("label", { text: "Theme" }), sel("theme", [["auto", "Follow the system"], ["light", "Light"], ["dark", "Dark"]])),
      h("div", { class: "field" }, h("label", { text: "Numbers" }), sel("number_style", [["auto", "Automatic"], ["indian", "Indian (12,34,567 · lakh, crore)"], ["international", "International (1,234,567 · K, M)"]])),
      h("div", { style: "display:flex;gap:8px;margin:4px 0 8px" },
        h("button", { class: "btn danger", text: "Delete all chats", on: { click: async (e) => {
          if (e.target.dataset.sure !== "1") { e.target.dataset.sure = "1"; e.target.textContent = "Click again to delete every chat"; return; }
          await call("delete_all_chats"); S.chats = []; S.chatId = null; renderChats(); showWelcome(); toast("All chats deleted.");
          e.target.dataset.sure = ""; e.target.textContent = "Delete all chats"; } } })),
      h("h4", { text: "Privacy", style: "margin-top:22px" }),
      h("p", { class: "sub", text: "Everything stays on this computer: your files are read where they are, the index, chats and memory are stored in the folder below, and the AI model runs in Ollama on this machine. Manthan opens no network ports and sends nothing anywhere." }),
      h("div", { class: "kv" },
        h("div", { text: "Version" }), h("div", { text: st.version || "" }),
        h("div", { text: "Data folder" }), h("div", null, h("button", { class: "linkish", text: st.home || "", on: { click: () => call("open_home", "") } })),
        h("div", { text: "This computer" }), h("div", { text: st.machine ? `${st.machine.os} · ${st.machine.ram_gb} GB RAM · Python ${st.machine.python}` : "" }),
        h("div", { text: "Search index" }), h("div", { text: st.fts ? "SQLite FTS5 + embeddings" : "basic (FTS5 not available)" }),
        h("div", { text: "Source code" }), h("div", null, h("button", { class: "linkish", text: "github.com/Utsav16/-Manthan_Ai", on: { click: () => call("open_url", "https://github.com/Utsav16/-Manthan_Ai") } }))));
  }

  /* ---------- keyboard & drag-drop cosmetics ---------- */
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "n") { e.preventDefault(); newChat(); }
    if (e.key === "Escape" && S.busy) stop();
  });
  let dragDepth = 0;
  document.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; document.body.classList.add("dragging"); });
  document.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) document.body.classList.remove("dragging"); });
  document.addEventListener("dragover", (e) => e.preventDefault());
  document.addEventListener("drop", (e) => { e.preventDefault(); dragDepth = 0; document.body.classList.remove("dragging"); });

  if (window.pywebview && window.pywebview.api) boot();
  else window.addEventListener("pywebviewready", boot);
})();
