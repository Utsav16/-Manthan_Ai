// Runs the UI's Markdown renderer and chart picker in Node (no browser needed).
// usage: node md_test.mjs path/to/md.js path/to/chart.js
import { readFileSync } from "node:fs";
import vm from "node:vm";

const ctx = { window: {}, console };
vm.createContext(ctx);
vm.runInContext(readFileSync(process.argv[2], "utf8"), ctx);
ctx.MD = ctx.window.MD;
vm.runInContext(readFileSync(process.argv[3], "utf8"), ctx);
const { MD, Charts } = ctx.window;

let failures = 0;
function check(name, ok) {
  if (!ok) { failures++; console.log("FAIL", name); } else console.log("ok  ", name);
}

const evil = [
  '<img src=x onerror="alert(1)">',
  '<script>alert(1)</script>',
  '[click](javascript:alert(1))',
  '**<b onmouseover=alert(1)>x</b>**',
  '| a | b |\n|---|---|\n| <svg onload=alert(1)> | 2 |',
  '```\n</code><script>alert(1)</script>\n```',
  '[S1"><img src=x onerror=alert(1)>]',
];
const ALLOWED = new Set(["p", "br", "strong", "em", "code", "pre", "h1", "h2", "h3", "ul", "ol", "li", "table", "thead",
  "tbody", "tr", "th", "td", "blockquote", "hr", "a", "button"]);
for (const s of evil) {
  const out = MD.render(s);
  const tags = [...out.matchAll(/<\/?([a-z0-9]+)/gi)].map((m) => m[1].toLowerCase());
  check(`only safe tags: ${s.slice(0, 30)}`, tags.every((t) => ALLOWED.has(t)));
  check(`no live handlers: ${s.slice(0, 30)}`, !/<[^>]*\son\w+\s*=/i.test(out));
  check(`no href/src: ${s.slice(0, 30)}`, !/<[^>]*\s(href|src)\s*=/i.test(out));
  const urls = [...out.matchAll(/data-url="([^"]*)"/g)].map((m) => m[1]);
  check(`links are http(s) only: ${s.slice(0, 30)}`, urls.every((u) => /^https?:\/\//.test(u)));
}

const md = MD.render("# Title\n\nSales **rose** 18% [S1].\n\n- one\n- two\n\n| City | Revenue |\n|---|---|\n| Delhi | 1,200 |\n\n[docs](https://example.com)");
check("heading", md.includes("<h1>Title</h1>"));
check("bold + cite", md.includes("<strong>rose</strong>") && md.includes('data-cite="S1"'));
check("list", md.includes("<ul><li>one</li><li>two</li></ul>"));
check("table numeric column", md.includes('<td class="num">1,200</td>'));
check("safe link", md.includes('data-url="https://example.com"') && !md.includes("href=\"https"));

const bar = Charts.pick({ columns: ["city", "total"], types: ["VARCHAR", "BIGINT"], rows: [["Delhi", 5], ["Pune", 3]] });
check("bar chart picked", bar && bar.label === 0 && bar.measure === 1 && !bar.time);
const ln = Charts.pick({ columns: ["month", "total"], types: ["DATE", "DOUBLE"], rows: [["2025-01-01", 5], ["2025-02-01", 3], ["2025-03-01", 4]] });
check("line chart picked", ln && ln.time);
check("single value: no chart", Charts.pick({ columns: ["total"], types: ["BIGINT"], rows: [[5]] }) === null);

if (failures) { console.log(`${failures} failure(s)`); process.exit(1); }
console.log("all markdown/chart checks passed");
