/* Small, safe Markdown renderer: everything is HTML-escaped first, then a limited set of
   formatting is added back. Raw HTML from the model or your files is never rendered. */
(function () {
  "use strict";
  const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");

  function inline(text) {
    // protect inline code first
    const codes = [];
    let t = text.replace(/`([^`\n]+)`/g, (_, c) => { codes.push(c); return "\u0000" + (codes.length - 1) + "\u0000"; });
    t = esc(t);
    t = t.replace(/\*\*([^*\n]+?)\*\*/g, "<strong>$1</strong>");
    t = t.replace(/(^|[^*\w])\*([^*\n]+?)\*(?!\w)/g, "$1<em>$2</em>");
    t = t.replace(/(^|[^_\w])_([^_\n]+?)_(?!\w)/g, "$1<em>$2</em>");
    t = t.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g,
      (_, label, url) => `<a href="#" data-url="${url}">${label}</a>`);
    t = t.replace(/\[(S\d{1,2})\]/g, '<button class="cite" data-cite="$1" title="Show source">$1</button>');
    t = t.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${esc(codes[+i])}</code>`);
    return t;
  }

  function isTableSep(line) { return /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line); }
  function cells(line) {
    let l = line.trim();
    if (l.startsWith("|")) l = l.slice(1);
    if (l.endsWith("|")) l = l.slice(0, -1);
    return l.split("|").map((c) => c.trim());
  }
  const numLike = (s) => /^[-+−]?[₹$€£]?\s?[\d,]+(\.\d+)?\s?(%|k|m|lakh|crore|cr)?$/i.test(s.trim());

  function render(src) {
    const lines = String(src || "").replace(/\r\n?/g, "\n").split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      // fenced code
      const fence = line.match(/^\s*```\s*([\w-]*)\s*$/);
      if (fence) {
        const buf = [];
        i++;
        while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) { buf.push(lines[i]); i++; }
        i++;
        out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`);
        continue;
      }
      if (/^\s*$/.test(line)) { i++; continue; }
      const h = line.match(/^\s{0,3}(#{1,6})\s+(.*)$/);
      if (h) { const lvl = Math.min(3, h[1].length); out.push(`<h${lvl}>${inline(h[2])}</h${lvl}>`); i++; continue; }
      if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { out.push("<hr>"); i++; continue; }
      // table
      if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        const head = cells(line);
        i += 2;
        const body = [];
        while (i < lines.length && lines[i].includes("|") && !/^\s*$/.test(lines[i])) { body.push(cells(lines[i])); i++; }
        const numCol = head.map((_, c) => body.length > 0 && body.every((r) => !r[c] || numLike(r[c])));
        let html = "<table><thead><tr>" + head.map((c, k) => `<th${numCol[k] ? ' class="num"' : ""}>${inline(c)}</th>`).join("") + "</tr></thead><tbody>";
        for (const r of body) html += "<tr>" + head.map((_, k) => `<td${numCol[k] ? ' class="num"' : ""}>${inline(r[k] || "")}</td>`).join("") + "</tr>";
        out.push(html + "</tbody></table>");
        continue;
      }
      // blockquote
      if (/^\s*>/.test(line)) {
        const buf = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) { buf.push(lines[i].replace(/^\s*>\s?/, "")); i++; }
        out.push(`<blockquote>${render(buf.join("\n"))}</blockquote>`);
        continue;
      }
      // lists (one level of nesting by indentation)
      const li = line.match(/^(\s*)([-*•]|\d+[.)])\s+(.*)$/);
      if (li) {
        const ordered = /\d/.test(li[2]);
        const items = [];
        while (i < lines.length) {
          const m = lines[i].match(/^(\s*)([-*•]|\d+[.)])\s+(.*)$/);
          if (m && m[1].length < 2) { items.push({ text: m[3], sub: [] }); i++; continue; }
          if (m && items.length) { items[items.length - 1].sub.push(m[3]); i++; continue; }
          if (/^\s{2,}\S/.test(lines[i]) && items.length) { items[items.length - 1].text += " " + lines[i].trim(); i++; continue; }
          break;
        }
        const tag = ordered ? "ol" : "ul";
        out.push(`<${tag}>` + items.map((it) => `<li>${inline(it.text)}${it.sub.length ? "<ul>" + it.sub.map((s) => `<li>${inline(s)}</li>`).join("") + "</ul>" : ""}</li>`).join("") + `</${tag}>`);
        continue;
      }
      // paragraph
      const buf = [line];
      i++;
      while (i < lines.length && !/^\s*$/.test(lines[i]) && !/^\s*(```|#{1,6}\s|>|[-*•]\s|\d+[.)]\s)/.test(lines[i])
        && !(lines[i].includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1]))) { buf.push(lines[i]); i++; }
      out.push(`<p>${buf.map(inline).join("<br>")}</p>`);
    }
    return out.join("\n");
  }

  window.MD = { render, esc, inline };
})();
