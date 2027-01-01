"""Ratna & Vish: what Manthan finds in a table on its own, before you ask.

In the story of Samudra Manthan the churning first brought up poison (vish), then
treasures (ratna). Here:
  * Vish  = data problems: duplicates, blanks, outliers, missing dates, "Delhi" vs "delhi"...
  * Ratna = findings: totals, month-on-month change, best/worst period, top contributors,
            biggest movers, spikes.

Everything is plain SQL on DuckDB (no language model), so it is fast, repeatable and every
finding carries the query that proves it.
"""

from __future__ import annotations

import datetime as dt
import re
import statistics

from manthan.numbers import fmt_compact, fmt_number, fmt_pct
from manthan.tables import QueryError, TableStore, lit, quote

MONEY = re.compile(r"(revenue|sales|amount|total|value|gmv|income|turnover|profit|spend|cost|expense|rupee|inr|usd)")
QUANTITY = re.compile(r"(qty|quantity|units|volume|orders|count|cups|shipments|packages|pieces|items)")
CURRENCY_SIGN = re.compile(r"(₹|\$|€|£|\binr\b|\brs\b|rupees?)", re.I)
NON_ADDITIVE = re.compile(r"(price|rate|pct|percent|ratio|avg|average|mean|score|rating|temp|age|margin|share|"
                          r"speed|lat|lon|latitude|longitude|index|rank|balance|stock_level|per_)")
SIGNED_OK = re.compile(r"(profit|change|diff|delta|growth|variance|pnl|margin|balance|net|adjust|return|refund|"
                       r"gain|loss|temp)")
FUTURE_OK = re.compile(r"(due|expir|deadline|plan|eta|target|forecast|schedule|end|until|valid)")


def _label_month(d) -> str:
    d = _as_date(d)
    return d.strftime("%b %Y") if d else "?"


def _label_day(d) -> str:
    d = _as_date(d)
    return d.strftime("%d %b %Y").lstrip("0") if d else "?"


def _as_date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, str):
        try:
            return dt.date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


class Churner:
    """Runs all checks for one table."""

    def __init__(self, tables: TableStore, table: dict, style: str = "international"):
        self.ts = tables
        self.t = table
        self.name = quote(table["name"])
        self.style = style
        self.n = int(table.get("n_rows") or 0)
        self.cols = table["columns"]
        self.out: list[dict] = []

    # ---- helpers -------------------------------------------------------------
    def q(self, sql: str, max_rows: int = 500) -> list[list]:
        return self.ts.query(sql, max_rows=max_rows, timeout=30).rows

    def num(self, v) -> str:
        return fmt_number(v, self.style)

    def big(self, v) -> str:
        return fmt_compact(v, self.style)

    def add(self, kind: str, code: str, severity: float, title: str, detail: str, sql: str) -> None:
        self.out.append({"kind": kind, "code": code, "severity": round(min(1.0, max(0.0, severity)), 3),
                         "title": title, "detail": detail, "sql": sql})

    def by_role(self, *roles) -> list[dict]:
        return [c for c in self.cols if c.get("role") in roles]

    # ---- main ----------------------------------------------------------------
    def run(self) -> list[dict]:
        if self.n == 0:
            return []
        for check in (self.duplicates, self.blanks, self.outliers, self.negatives, self.date_gaps,
                      self.case_variants, self.future_dates, self.constant_columns, self.cleaning_notes,
                      self.ratna):
            try:
                check()
            except QueryError:
                continue  # one failed check must not hide the others
        vish = sorted([i for i in self.out if i["kind"] == "vish"], key=lambda i: -i["severity"])[:8]
        ratna = sorted([i for i in self.out if i["kind"] == "ratna"], key=lambda i: -i["severity"])[:8]
        return vish + ratna

    # ---- Vish (problems) -------------------------------------------------------
    def duplicates(self):
        if len(self.cols) < 2:
            return
        cols = ", ".join(quote(c["name"]) for c in self.cols)
        extra = self.q(f"SELECT COALESCE(SUM(n - 1), 0) FROM (SELECT COUNT(*) AS n FROM {self.name} "
                       f"GROUP BY {cols} HAVING COUNT(*) > 1)")[0][0]
        if extra:
            share = extra / self.n
            self.add("vish", "duplicates", 0.9 if share >= 0.01 else 0.72,
                     f"{self.num(extra)} duplicate row{'s' if extra != 1 else ''}",
                     "The exact same row appears more than once, so totals may count it twice. "
                     "Check whether these are real repeats or copy-paste mistakes.",
                     f"SELECT {cols}, COUNT(*) AS copies FROM {self.name} GROUP BY {cols} "
                     f"HAVING COUNT(*) > 1 ORDER BY copies DESC LIMIT 50")

    def blanks(self):
        found = []
        for c in self.cols:
            nulls = int(c.get("n_null") or 0)
            if not nulls:
                continue
            share = nulls / self.n
            if share > 0.9:
                found.append((0.3, c, nulls, share, True))
            elif c["role"] in ("measure", "date"):
                found.append((0.6 + 0.3 * min(1.0, share * 5), c, nulls, share, False))
            elif c["role"] in ("category", "id"):
                found.append((0.4 + 0.2 * min(1.0, share * 5), c, nulls, share, False))
        for sev, c, nulls, share, mostly in sorted(found, key=lambda x: -x[0])[:4]:
            q = quote(c["name"])
            if mostly:
                title = f"{c['original']} is {fmt_pct(share)} empty"
                detail = "Almost every row is blank here, so this column carries little information."
            else:
                title = f"{c['original']} is blank in {self.num(nulls)} row{'s' if nulls != 1 else ''} ({fmt_pct(share)})"
                detail = ("Blank numbers are left out of sums and averages." if c["role"] == "measure"
                          else "Rows with a blank here drop out of any breakdown by this column.")
            self.add("vish", "blanks", sev, title, detail, f"SELECT * FROM {self.name} WHERE {q} IS NULL LIMIT 50")

    def _groups(self) -> list[dict]:
        """Category columns to compare like with like (e.g. item x city), at most ~200 groups."""
        cats = sorted([c for c in self.by_role("category") if 2 <= (c.get("n_distinct") or 0) <= 30],
                      key=lambda c: c["n_distinct"])
        best: list[dict] = []
        for i, a in enumerate(cats):
            if a["n_distinct"] <= 200 and self.n / a["n_distinct"] >= 20 and not best:
                best = [a]
            for b in cats[i + 1:]:
                groups = a["n_distinct"] * b["n_distinct"]
                if groups <= 200 and self.n / groups >= 20:
                    return [a, b]
        return best

    def outliers(self):
        groups = self._groups()
        part = ("PARTITION BY " + ", ".join(quote(g["name"]) for g in groups)) if groups else ""
        within = (" compared with other rows of the same " + " and ".join(g["original"] for g in groups)) if groups else ""
        for c in self.by_role("measure")[:6]:
            q = quote(c["name"])
            # A value is flagged only if it is far outside its own group (6 x IQR) AND at least 4x away
            # from the group's median, so busy days stay in and typing slips stand out.
            sql = (f"WITH s AS (SELECT *, quantile_cont({q}, 0.25) OVER w AS _q1, quantile_cont({q}, 0.5) OVER w AS _med, "
                   f"quantile_cont({q}, 0.75) OVER w AS _q3, COUNT({q}) OVER w AS _n FROM {self.name} WINDOW w AS ({part})) "
                   f"SELECT * EXCLUDE (_q1, _q3, _n) RENAME (_med AS typical) FROM s WHERE _n >= 20 AND _q3 > _q1 AND ("
                   f"({q} > _q3 + 6 * (_q3 - _q1) AND {q} >= 4 * _med) OR "
                   f"({q} < _q1 - 6 * (_q3 - _q1) AND {q} * 4 <= _med)) ORDER BY {q} DESC")
            rows = self.q(sql, 60)
            cnt = int(c.get("n_null") is not None and self.n - (c.get("n_null") or 0))
            if not rows or len(rows) > max(3, 0.01 * cnt):
                continue
            ci = [x["name"] for x in self.cols].index(c["name"])
            top, typical = rows[0][ci], rows[0][-1]
            ratio = (top / typical) if typical else None
            hint = ""
            if ratio and 7 <= ratio <= 14:
                hint = " Divided by 10 it would look normal, so an extra zero may have been typed."
            elif ratio and 70 <= ratio <= 140:
                hint = " Divided by 100 it would look normal: two extra zeros, or a decimal point lost?"
            detail = (f"The largest is {self.num(top)}, about {ratio:.0f}× the typical {self.num(typical)}{within}.{hint}"
                      if ratio and ratio >= 2 else f"Far outside the usual range{within}.")
            self.add("vish", "outliers", 0.8, f"{self.num(len(rows))} suspicious value{'s' if len(rows) != 1 else ''} in {c['original']}",
                     detail, sql + " LIMIT 50")

    def negatives(self):
        for c in self.by_role("measure")[:8]:
            if c.get("min") is None or c["min"] >= 0 or SIGNED_OK.search(c["name"]):
                continue
            q = quote(c["name"])
            neg, total = self.q(f"SELECT COUNT(*) FILTER (WHERE {q} < 0), COUNT({q}) FROM {self.name}")[0]
            if neg and neg <= 0.05 * total:
                self.add("vish", "negatives", 0.55, f"{self.num(neg)} negative value{'s' if neg != 1 else ''} in {c['original']}",
                         "Almost all values are positive, so these few negatives may be returns, corrections or typos.",
                         f"SELECT * FROM {self.name} WHERE {q} < 0 LIMIT 50")

    def date_gaps(self):
        for c in self.by_role("date")[:2]:
            q = quote(c["name"])
            lo, hi, days, months = self.q(
                f"SELECT MIN(CAST({q} AS DATE)), MAX(CAST({q} AS DATE)), COUNT(DISTINCT CAST({q} AS DATE)), "
                f"COUNT(DISTINCT date_trunc('month', {q})) FROM {self.name}")[0]
            lo, hi = _as_date(lo), _as_date(hi)
            if not lo or not hi or lo == hi:
                continue
            span = (hi - lo).days + 1
            if span > 3700:
                continue
            if days >= 0.6 * span:  # daily data
                missing = span - days
                if 0 < missing <= 0.2 * span:
                    sql = (f"SELECT CAST(g.d AS DATE) AS missing_day FROM generate_series(DATE {lit(lo)}, DATE {lit(hi)}, "
                           f"INTERVAL 1 DAY) AS g(d) WHERE CAST(g.d AS DATE) NOT IN "
                           f"(SELECT DISTINCT CAST({q} AS DATE) FROM {self.name} WHERE {q} IS NOT NULL) ORDER BY 1")
                    examples = [_label_day(r[0]) for r in self.q(sql, 5)]
                    self.add("vish", "date_gaps", 0.62, f"{self.num(missing)} day{'s' if missing != 1 else ''} missing in {c['original']}",
                             f"No rows at all for {', '.join(examples[:3])}{' and more' if missing > 3 else ''}. "
                             "Closed days, or data that never arrived?", sql)
            elif days <= months * 1.5:  # roughly one date per month
                span_m = (hi.year - lo.year) * 12 + hi.month - lo.month + 1
                missing = span_m - months
                if 0 < missing <= 0.3 * span_m:
                    sql = (f"SELECT CAST(g.m AS DATE) AS missing_month FROM generate_series(DATE {lit(lo.replace(day=1))}, "
                           f"DATE {lit(hi.replace(day=1))}, INTERVAL 1 MONTH) AS g(m) WHERE CAST(g.m AS DATE) NOT IN "
                           f"(SELECT DISTINCT CAST(date_trunc('month', {q}) AS DATE) FROM {self.name} WHERE {q} IS NOT NULL)")
                    examples = [_label_month(r[0]) for r in self.q(sql, 5)]
                    self.add("vish", "date_gaps", 0.6, f"{self.num(missing)} month{'s' if missing != 1 else ''} missing in {c['original']}",
                             f"Nothing recorded for {', '.join(examples[:3])}.", sql)

    def case_variants(self):
        for c in self.by_role("category")[:6]:
            q = quote(c["name"])
            rows = self.q(f"SELECT lower({q}) AS k, COUNT(DISTINCT {q}) AS v, string_agg(DISTINCT {q}, ' / ') AS forms "
                          f"FROM {self.name} WHERE {q} IS NOT NULL GROUP BY 1 HAVING COUNT(DISTINCT {q}) > 1 "
                          f"ORDER BY 2 DESC LIMIT 5")
            if not rows:
                continue
            forms = [r[2] for r in rows]
            keys = ", ".join(lit(r[0]) for r in rows)
            self.add("vish", "case_variants", 0.66,
                     f"{forms[0]} look like the same {c['original']}",
                     f"Spelled with different capital letters, so they are counted separately "
                     f"({len(rows)} group{'s' if len(rows) != 1 else ''} like this). Fix the spelling in the file "
                     "or ask Manthan to group them with lower().",
                     f"SELECT {q}, COUNT(*) AS rows FROM {self.name} WHERE lower({q}) IN ({keys}) GROUP BY 1 ORDER BY 1")

    def future_dates(self):
        for c in self.by_role("date")[:3]:
            if FUTURE_OK.search(c["name"]):
                continue
            q = quote(c["name"])
            n = self.q(f"SELECT COUNT(*) FROM {self.name} WHERE CAST({q} AS DATE) > current_date + 1")[0][0]
            if n:
                self.add("vish", "future_dates", 0.5, f"{self.num(n)} date{'s' if n != 1 else ''} in the future in {c['original']}",
                         "These rows are dated after today. A typing slip in the year is the usual cause.",
                         f"SELECT * FROM {self.name} WHERE CAST({q} AS DATE) > current_date + 1 ORDER BY {q} LIMIT 50")

    def constant_columns(self):
        for c in self.cols:
            if self.n >= 10 and c.get("n_distinct") == 1 and not c.get("n_null"):
                value = (c.get("examples") or [c.get("min")])[0]
                self.add("vish", "constant", 0.2, f"{c['original']} is always {value}",
                         "Every row has the same value, so it cannot explain any differences.",
                         f"SELECT {quote(c['name'])}, COUNT(*) FROM {self.name} GROUP BY 1")

    def cleaning_notes(self):
        fixes = self.t.get("fixes") or []
        if fixes:
            self.add("vish", "cleaned", 0.25, f"Cleaned {len(fixes)} thing{'s' if len(fixes) != 1 else ''} while reading",
                     " ".join(fixes[:6]), f"SELECT * FROM {self.name} LIMIT 20")

    # ---- Ratna (findings) ------------------------------------------------------
    def _main_measures(self) -> list[dict]:
        measures = self.by_role("measure")

        def score(c):
            s = 0
            if MONEY.search(c["name"]) or CURRENCY_SIGN.search(c.get("original") or ""):
                s += 3
            elif QUANTITY.search(c["name"]):
                s += 2
            if not NON_ADDITIVE.search(c["name"]):
                s += 1
            return -s
        return sorted(measures, key=score)

    def _date_col(self) -> dict | None:
        dates = self.by_role("date")
        if not dates:
            return None
        named = [c for c in dates if re.search(r"(^|_)(date|day|dt|time|timestamp|created|order)", c["name"])]
        return (named or dates)[0]

    def ratna(self):
        measures = self._main_measures()
        cats = [c for c in self.by_role("category") if 2 <= (c.get("n_distinct") or 0) <= 30]
        dcol = self._date_col()
        if not measures:
            if cats:
                self.category_counts(cats[0])
            return
        m = measures[0]
        additive = not NON_ADDITIVE.search(m["name"])
        agg = "SUM" if additive else "AVG"
        self.headline(m, dcol, additive)
        if dcol:
            self.trend(m, dcol, agg)
            if additive:
                self.spike_day(m, dcol)
        for c in cats[:2]:
            if additive:
                self.top_share(m, c)
        if dcol and cats and additive:
            self.mover(m, cats[0], dcol)
        if len(measures) >= 2:
            self.correlation(measures[:4])

    def headline(self, m, dcol, additive):
        qm = quote(m["name"])
        if dcol:
            qd = quote(dcol["name"])
            total, rows, lo, hi = self.q(f"SELECT {'SUM' if additive else 'AVG'}({qm}), COUNT(*), MIN(CAST({qd} AS DATE)), "
                                         f"MAX(CAST({qd} AS DATE)) FROM {self.name}")[0]
            when = f" from {_label_day(lo)} to {_label_day(hi)}" if lo and hi else ""
        else:
            total, rows = self.q(f"SELECT {'SUM' if additive else 'AVG'}({qm}), COUNT(*) FROM {self.name}")[0]
            when = ""
        if total is None:
            return
        word = "Total" if additive else "Average"
        self.add("ratna", "headline", 0.35, f"{word} {m['original']}: {self.big(total)}",
                 f"{self.num(total)} across {self.num(rows)} rows{when}.",
                 f"SELECT {'SUM' if additive else 'AVG'}({qm}) AS {quote(word.lower() + '_' + m['name'])}, COUNT(*) AS rows "
                 f"FROM {self.name}")

    def _series(self, m, dcol, agg: str, grain: str):
        qm, qd = quote(m["name"]), quote(dcol["name"])
        sql = (f"SELECT CAST(date_trunc('{grain}', {qd}) AS DATE) AS period, {agg}({qm}) AS value, "
               f"COUNT(DISTINCT CAST({qd} AS DATE)) AS days FROM {self.name} WHERE {qd} IS NOT NULL "
               f"GROUP BY 1 ORDER BY 1")
        return sql, self.q(sql, 400)

    def trend(self, m, dcol, agg):
        lo, hi = _as_date(dcol.get("min")), _as_date(dcol.get("max"))
        if not lo or not hi:
            return
        span = (hi - lo).days
        grain = "month" if span >= 80 else "week" if span >= 20 else None
        if not grain:
            return
        sql, rows = self._series(m, dcol, agg, grain)
        rows = [r for r in rows if r[1] is not None]
        if len(rows) < 3:
            return
        days = [r[2] for r in rows]
        typical = statistics.median(days)
        label = _label_month if grain == "month" else (lambda d: "week of " + _label_day(d))
        note = ""
        full = rows
        if days[-1] < 0.8 * typical and len(rows) >= 4:  # last period still running
            full = full[:-1]
            note = f" ({label(rows[-1][0])} is not complete yet, so it is left out.)"
        if days[0] < 0.8 * typical and len(full) >= 4:   # data starts part-way through the first period
            full = full[1:]
        last, prev = full[-1], full[-2]
        if prev[1]:
            change = (last[1] - prev[1]) / abs(prev[1])
            verb = "rose" if change > 0 else "fell" if change < 0 else "held steady"
            title = (f"{m['original']} {verb} {fmt_pct(abs(change))} in {label(last[0])}"
                     if verb != "held steady" else f"{m['original']} held steady in {label(last[0])}")
            self.add("ratna", "trend", 0.5 + min(0.4, abs(change)) if abs(change) >= 0.01 else 0.28,
                     title, f"{self.big(last[1])} against {self.big(prev[1])} in {label(prev[0])}.{note}", sql)
        if len(full) >= 4:
            best = max(full, key=lambda r: r[1])
            worst = min(full, key=lambda r: r[1])
            if best is not worst:
                self.add("ratna", "best_worst", 0.45,
                         f"Best {grain}: {label(best[0])}; weakest: {label(worst[0])}",
                         f"{self.big(best[1])} at the top against {self.big(worst[1])} at the bottom "
                         f"({(best[1] / worst[1]):.1f}× apart)." if worst[1] else
                         f"{self.big(best[1])} at the top.", sql)

    def spike_day(self, m, dcol):
        qm, qd = quote(m["name"]), quote(dcol["name"])
        sql = (f"SELECT CAST({qd} AS DATE) AS day, SUM({qm}) AS value FROM {self.name} WHERE {qd} IS NOT NULL "
               f"GROUP BY 1 ORDER BY 2 DESC")
        rows = [r for r in self.q(sql, 5000) if r[1] is not None]
        if len(rows) < 20:
            return
        values = [r[1] for r in rows]
        med = statistics.median(values)
        mad = statistics.median([abs(v - med) for v in values]) or 0
        top = rows[0]
        if med > 0 and mad > 0 and (top[1] - med) / (1.4826 * mad) > 4 and top[1] > 1.5 * med:
            self.add("ratna", "spike", 0.52, f"Biggest day: {_label_day(top[0])}",
                     f"{self.big(top[1])} of {m['original']}, {top[1] / med:.1f}× a normal day ({self.big(med)}).",
                     sql + " LIMIT 20")

    def top_share(self, m, c):
        qm, qc = quote(m["name"]), quote(c["name"])
        sql = (f"SELECT {qc}, SUM({qm}) AS value, SUM({qm}) / SUM(SUM({qm})) OVER () AS share FROM {self.name} "
               f"WHERE {qc} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC")
        rows = [r for r in self.q(sql, 50) if r[1] is not None]
        if len(rows) < 2 or rows[0][2] is None:
            return
        share = rows[0][2]
        top3 = ", ".join(f"{r[0]} {fmt_pct(r[2])}" for r in rows[:3])
        self.add("ratna", "top_share", 0.45 + (0.15 if share >= 0.5 else 0),
                 f"{rows[0][0]} brings {fmt_pct(share)} of {m['original']}",
                 f"By {c['original']}: {top3}.", sql)

    def mover(self, m, c, dcol):
        qm, qc, qd = quote(m["name"]), quote(c["name"]), quote(dcol["name"])
        lo, hi = _as_date(dcol.get("min")), _as_date(dcol.get("max"))
        if not lo or not hi or (hi - lo).days < 80:
            return
        _, series = self._series(m, dcol, "SUM", "month")
        if len(series) < 3:
            return
        days = [r[2] for r in series]
        full = series[:-1] if days[-1] < 0.8 * statistics.median(days) and len(series) >= 4 else series
        last_p, prev_p = full[-1][0], full[-2][0]
        sql = (f"SELECT {qc}, CAST(date_trunc('month', {qd}) AS DATE) AS month, SUM({qm}) AS value FROM {self.name} "
               f"WHERE {qc} IS NOT NULL AND CAST(date_trunc('month', {qd}) AS DATE) IN (DATE {lit(_as_date(prev_p))}, "
               f"DATE {lit(_as_date(last_p))}) GROUP BY 1, 2 ORDER BY 1, 2")
        rows = self.q(sql, 200)
        by: dict = {}
        for name, month, value in rows:
            by.setdefault(name, {})[str(month)[:10]] = value or 0
        total_prev = sum(v.get(str(prev_p)[:10], 0) for v in by.values()) or 1
        best = None
        for name, vals in by.items():
            a, b = vals.get(str(last_p)[:10], 0), vals.get(str(prev_p)[:10], 0)
            if b <= 0 or b < 0.05 * total_prev:
                continue
            change = (a - b) / b
            if best is None or abs(change) > abs(best[1]):
                best = (name, change, a, b)
        if best and abs(best[1]) >= 0.1:
            verb = "grew fastest" if best[1] > 0 else "fell the most"
            self.add("ratna", "mover", 0.55 + min(0.3, abs(best[1]) / 2),
                     f"{best[0]} {verb}: {'+' if best[1] > 0 else '−'}{fmt_pct(abs(best[1]))} in {_label_month(last_p)}",
                     f"{m['original']} went from {self.big(best[3])} in {_label_month(prev_p)} to {self.big(best[2])}.", sql)

    def correlation(self, measures):
        best = None
        for i, a in enumerate(measures):
            for b in measures[i + 1:]:
                r = self.q(f"SELECT corr({quote(a['name'])}, {quote(b['name'])}), COUNT(*) FROM {self.name} "
                           f"WHERE {quote(a['name'])} IS NOT NULL AND {quote(b['name'])} IS NOT NULL")[0]
                if r[0] is not None and r[1] >= 12 and abs(r[0]) >= 0.85 and (best is None or abs(r[0]) > abs(best[0])):
                    best = (r[0], a, b)
        if best:
            r, a, b = best
            self.add("ratna", "correlation", 0.3, f"{a['original']} and {b['original']} move {'together' if r > 0 else 'in opposite directions'}",
                     f"Correlation r = {r:.2f}: when one goes up, the other {'usually goes up too' if r > 0 else 'usually goes down'}.",
                     f"SELECT corr({quote(a['name'])}, {quote(b['name'])}) AS r FROM {self.name}")

    def category_counts(self, c):
        qc = quote(c["name"])
        sql = (f"SELECT {qc}, COUNT(*) AS rows, COUNT(*) / SUM(COUNT(*)) OVER () AS share FROM {self.name} "
               f"WHERE {qc} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC")
        rows = self.q(sql, 50)
        if len(rows) >= 2:
            self.add("ratna", "top_share", 0.4, f"Most common {c['original']}: {rows[0][0]} ({fmt_pct(rows[0][2])} of rows)",
                     "Top 3: " + ", ".join(f"{r[0]} {fmt_pct(r[2])}" for r in rows[:3]) + ".", sql)


def churn_table(tables: TableStore, table: dict, style: str = "international") -> list[dict]:
    return Churner(tables, table, style).run()
