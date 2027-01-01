// node lite_run.mjs site/lite.js data.csv  -> prints the Lite findings as JSON
import { readFileSync } from "node:fs";
import vm from "node:vm";
const ctx = { globalThis: {}, console, TextDecoder, Blob, Response, Date, JSON, Math, Map, Set };
ctx.globalThis = ctx;
vm.createContext(ctx);
vm.runInContext(readFileSync(process.argv[2], "utf8"), ctx);
const rows = ctx.ManthanLite.parseCSV(readFileSync(process.argv[3], "utf8"));
const res = ctx.ManthanLite.analyse(rows);
console.log(JSON.stringify({ n: res.table.n, items: res.items }));
