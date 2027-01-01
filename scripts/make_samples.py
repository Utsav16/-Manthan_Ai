"""Generate the sample data shipped with Manthan (a made-up tea-stall chain, "Kulhad & Co.").

Everything here is fictional. Some problems are planted on purpose so Vish has
something to find: duplicate rows, blank revenue, an extra-zero typo, 'delhi' vs
'Delhi', numbers written as text ("1,240") and two closed days with no rows.

Run:  python scripts/make_samples.py
"""

from __future__ import annotations

import csv
import datetime as dt
import random
import zipfile
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "manthan" / "samples"
rnd = random.Random(2025)

CITIES = {"Delhi": 170, "Mumbai": 140, "Bengaluru": 115, "Jaipur": 80}
ITEMS = {"Masala chai": (20, 1.0), "Ginger chai": (25, 0.55), "Samosa": (15, 0.7), "Bun maska": (30, 0.35)}
CLOSED = {dt.date(2025, 3, 14), dt.date(2025, 3, 15)}  # Holi: all outlets closed
BENGALURU_OPEN = dt.date(2025, 6, 1)


def demand(day: dt.date, city: str, item: str) -> int:
    base = CITIES[city] * ITEMS[item][1]
    m = day.month
    season = 1.25 if m in (11, 12, 1, 2) and "chai" in item.lower() else 1.0
    if m in (7, 8):
        season *= 0.68 if city == "Mumbai" else 1.0
        season *= 1.2 if item == "Samosa" else 1.0
    if city == "Jaipur":
        season *= 1 + 0.045 * (m - 1)  # steady growth through the year
    if city == "Bengaluru":
        season *= 0.75 + 0.05 * min(6, (day - BENGALURU_OPEN).days // 30)
    if dt.date(2025, 10, 18) <= day <= dt.date(2025, 10, 21):
        season *= 2.5  # Diwali week
    weekday = 1.12 if day.weekday() >= 5 else 1.0
    noise = rnd.gauss(1.0, 0.08)
    return max(0, int(round(base * season * weekday * noise)))


def price(day: dt.date, item: str) -> int:
    p = ITEMS[item][0]
    if day >= dt.date(2025, 8, 1) and "chai" in item.lower():
        p += 2  # milk price rise passed on to customers
    return p


def make_sales() -> None:
    rows = []
    day = dt.date(2025, 1, 1)
    while day <= dt.date(2025, 12, 31):
        if day not in CLOSED:
            for city in CITIES:
                if city == "Bengaluru" and day < BENGALURU_OPEN:
                    continue
                for item in ITEMS:
                    cups = demand(day, city, item)
                    rows.append([day.strftime("%d/%m/%Y"), city, item, cups, cups * price(day, item)])
        day += dt.timedelta(days=1)
    # planted problems
    for i in rnd.sample(range(len(rows)), 6):
        if rows[i][1] == "Delhi":
            rows[i][1] = "delhi"
    for i in rnd.sample(range(len(rows)), 3):
        rows[i][4] = ""                                  # blank revenue
    typo = next(i for i, r in enumerate(rows) if r[0] == "12/06/2025" and r[1] == "Mumbai")
    rows[typo][4] = int(rows[typo][4]) * 10              # extra zero
    text_rows = rnd.sample(range(len(rows)), 40)
    for i in text_rows:
        if rows[i][4] != "" and int(rows[i][4]) >= 1000:
            rows[i][4] = f"{int(rows[i][4]):,}"           # "1,240" written as text
    rows.insert(500, list(rows[499]))                    # duplicate rows
    rows.insert(2000, list(rows[1999]))
    with open(OUT / "sales.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Date", "City", "Item", "Cups", "Revenue (₹)"])
        w.writerows(rows)


def make_expenses() -> None:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Monthly costs"
    ws.append(["Kulhad & Co. — monthly costs (₹)"])
    ws.append([])
    ws.append(["Month", "City", "Rent", "Milk", "Tea leaves", "Staff", "Electricity"])
    rent = {"Delhi": 85000, "Mumbai": 110000, "Bengaluru": 72000, "Jaipur": 38000}
    for month in range(1, 13):
        first = dt.datetime(2025, month, 1)
        for city in CITIES:
            if city == "Bengaluru" and first.date() < BENGALURU_OPEN:
                continue
            r = rent[city] * (1.05 if month >= 4 else 1.0)
            litres = CITIES[city] * 30 * 0.12
            milk_price = 62 if month < 8 else 66
            ws.append([first, city, round(r), round(litres * milk_price), round(CITIES[city] * 30 * 0.9),
                       {"Delhi": 96000, "Mumbai": 104000, "Bengaluru": 78000, "Jaipur": 52000}[city],
                       round(rnd.uniform(9000, 16000) * (1.3 if month in (5, 6) else 1.0))])
    for cell in ws["A"][3:]:
        cell.number_format = "mmm-yy"
    wb.save(OUT / "expenses.xlsx")


NOTES = {
    "supplier_call_2025-07-28.md": """# Call with Sundar Dairy Co-op (28 July 2025)

Attendees: Meera (ops), Raju (Sundar Dairy).

## Milk prices
Raju said the milk price goes up by ₹4 per litre from 1 August 2025, from ₹62 to ₹66 per litre.
The reason is fodder costs after a weak monsoon in their area. He expects the new price to hold until March 2026.

## What we decided
- Pass on ₹2 per cup for masala chai and ginger chai from 1 August. Samosa and bun maska prices stay the same.
- Ask for a 3% discount if we sign a 12-month contract. Raju will reply by 5 August.
- Keep a backup supplier list ready in case deliveries slip again (two late deliveries in July in Mumbai).
""",
    "diwali_plan_2025.md": """# Diwali week plan (18–21 October 2025)

Last year Diwali week sold about 2.5 times a normal week, so we plan for that again.

## Staff
- Two extra staff per outlet from 17 to 21 October.
- Jaipur gets one extra person only (smaller store).

## Offers
- "Chai + samosa" combo for ₹40.
- Gift boxes of loose masala chai (250 g) for corporate orders; minimum order 20 boxes.

## Stock
- Order 3x the usual tea leaves by 10 October.
- Milk: confirm an extra 40% with Sundar Dairy by 12 October.
""",
    "bengaluru_launch.md": """# Bengaluru outlet launch

The Bengaluru outlet in Koramangala opened on 1 June 2025.
First month sales were lower than planned (about 75% of target) because the store was not yet on delivery apps.
We joined two delivery apps on 20 June; by September the outlet reached its target.

Target: 115 cups of masala chai per day by the end of 2025.
Rent: ₹72,000 per month (₹75,600 after the April increase clause, applied from the next April).
""",
    "customer_feedback.txt": """Customer feedback, collected at the counters (2025)

Mumbai, July: heavy rain kept people away; many asked for delivery instead.
Mumbai, August: still quiet on rainy days, samosa sold better than chai.
Jaipur, May: students love the bun maska, asked for a student discount.
Jaipur, November: queue outside in the evenings, consider a second counter.
Delhi, January: winter evenings are the busiest, 5 pm to 8 pm.
Delhi, October: Diwali combo was a hit, several corporate gift-box orders.
Bengaluru, June: people did not know we had opened; more signage needed.
Bengaluru, October: regulars now, ginger chai is the favourite.
""",
}


def make_docx() -> None:
    paragraphs = [
        ("Title", "Kulhad & Co. staff handbook"),
        ("Heading1", "Opening hours"),
        (None, "All outlets open from 7 am to 10 pm, every day except Holi."),
        (None, "The evening rush is from 5 pm to 8 pm; do not schedule breaks then."),
        ("Heading1", "Hygiene"),
        (None, "Wash kulhads before the morning shift. Milk must be boiled for at least 5 minutes."),
        ("Heading1", "Cash and refunds"),
        (None, "Refunds above ₹200 need the outlet manager's approval. Count the cash drawer at 3 pm and at closing."),
    ]

    def para(style, text):
        style_xml = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        safe = text.replace("&", "&amp;").replace("<", "&lt;")
        return f"<w:p>{style_xml}<w:r><w:t xml:space=\"preserve\">{safe}</w:t></w:r></w:p>"

    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           + "".join(para(s, t) for s, t in paragraphs) + "</w:body></w:document>")
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                     'wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'officeDocument" Target="word/document.xml"/></Relationships>')
    with zipfile.ZipFile(OUT / "notes" / "staff_handbook.docx", "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc)


def make_pdf() -> None:
    """A one-page PDF written by hand (no PDF library needed)."""
    lines = [
        "Lease summary - Delhi outlet (Connaught Place)",
        "",
        "Monthly rent: Rs 85,000 from January 2025.",
        "Rent rises by 5% every April (Rs 89,250 from April 2025).",
        "Security deposit: Rs 5,10,000 (six months of rent), refundable.",
        "Lease ends 31 December 2027; notice period is 3 months.",
    ]
    text_ops = ["BT", "/F1 13 Tf", "56 770 Td", "16 TL"]
    for line in lines:
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        text_ops.append(f"({safe}) Tj T*")
    text_ops.append("ET")
    stream = "\n".join(text_ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    (OUT / "notes" / "delhi_lease_summary.pdf").write_bytes(bytes(out))


def main() -> None:
    (OUT / "notes").mkdir(parents=True, exist_ok=True)
    make_sales()
    make_expenses()
    for name, text in NOTES.items():
        (OUT / "notes" / name).write_text(text, encoding="utf-8")
    make_docx()
    make_pdf()
    (OUT / "README.txt").write_text(
        "Sample data for Manthan. Kulhad & Co. is a made-up tea-stall chain; every number here is invented.\n"
        "Some problems are planted on purpose (duplicates, blanks, a typo, 'delhi' vs 'Delhi').\n",
        encoding="utf-8")
    print("samples written to", OUT)


if __name__ == "__main__":
    main()
