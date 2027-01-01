"""Turn files into plain text blocks. Light on dependencies: DOCX and PPTX are read
straight from their XML, PDF uses pypdf. Tables (CSV/Excel) are handled in tables.py."""

from __future__ import annotations

import html
import html.parser
import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

DOC_EXTS = {".txt", ".md", ".markdown", ".rst", ".log", ".json", ".html", ".htm", ".pdf", ".docx", ".pptx"}
TABLE_EXTS = {".csv", ".tsv", ".xlsx", ".xlsm"}
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "env", ".tox", ".idea",
             ".vscode", "site-packages", "$recycle.bin", "appdata", ".cache", ".manthan"}


@dataclass
class Block:
    text: str
    locator: str = ""   # "page 3", "slide 2", "" for plain files
    heading: str = ""   # nearest heading, if the format has them


def kind_of(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in TABLE_EXTS:
        return "table"
    if ext in DOC_EXTS:
        return "doc"
    return None


def read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _markdown_blocks(text: str) -> list[Block]:
    blocks: list[Block] = []
    heading = ""
    buf: list[str] = []

    def flush():
        if buf and "".join(buf).strip():
            blocks.append(Block("\n".join(buf).strip(), "", heading))
        buf.clear()

    for line in text.splitlines():
        m = re.match(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if m:
            flush()
            heading = m.group(2).strip()
            continue
        buf.append(line)
    flush()
    return blocks


class _HTMLText(html.parser.HTMLParser):
    BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def _html_text(text: str) -> str:
    parser = _HTMLText()
    parser.feed(text)
    joined = "".join(parser.parts)
    return re.sub(r"\n\s*\n+", "\n\n", joined).strip()


W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _docx_blocks(path: Path) -> list[Block]:
    with zipfile.ZipFile(path) as zf:
        root = ElementTree.fromstring(zf.read("word/document.xml"))
    body = root.find(f"{W_NS}body")
    blocks: list[Block] = []
    heading = ""
    buf: list[str] = []

    def para_text(p) -> str:
        out = []
        for node in p.iter():
            if node.tag == f"{W_NS}t" and node.text:
                out.append(node.text)
            elif node.tag == f"{W_NS}tab":
                out.append("\t")
            elif node.tag in (f"{W_NS}br", f"{W_NS}cr"):
                out.append("\n")
        return "".join(out).strip()

    def flush():
        if buf:
            blocks.append(Block("\n".join(buf).strip(), "", heading))
        buf.clear()

    if body is None:
        return blocks
    for child in body:
        if child.tag == f"{W_NS}p":
            style = child.find(f"{W_NS}pPr/{W_NS}pStyle")
            style_val = (style.get(f"{W_NS}val") or "").lower() if style is not None else ""
            text = para_text(child)
            if not text:
                continue
            if style_val.startswith("heading") or style_val == "title":
                flush()
                heading = text
            else:
                buf.append(text)
        elif child.tag == f"{W_NS}tbl":
            for row in child.iter(f"{W_NS}tr"):
                cells = [para_text(c) for c in row.iter(f"{W_NS}tc")]
                if any(cells):
                    buf.append(" | ".join(cells))
    flush()
    return blocks


def _pptx_blocks(path: Path) -> list[Block]:
    blocks = []
    with zipfile.ZipFile(path) as zf:
        slides = [n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)]
        slides.sort(key=lambda n: int(re.findall(r"\d+", n)[-1]))
        for i, name in enumerate(slides, 1):
            root = ElementTree.fromstring(zf.read(name))
            paras = []
            for p in root.iter(f"{A_NS}p"):
                t = "".join(n.text or "" for n in p.iter(f"{A_NS}t")).strip()
                if t:
                    paras.append(t)
            if paras:
                blocks.append(Block("\n".join(paras[1:]) or paras[0], f"slide {i}", paras[0]))
    return blocks


def _pdf_blocks(path: Path) -> list[Block]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:  # pragma: no cover - depends on the file
            raise ValueError("PDF is password protected") from exc
    blocks = []
    for i, page in enumerate(reader.pages, 1):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        text = re.sub(r"[ \t]+\n", "\n", text).strip()
        if text:
            blocks.append(Block(text, f"page {i}", ""))
    if not blocks:
        raise ValueError("no text found (scanned PDF? Manthan does not do OCR yet)")
    return blocks


def _json_text(text: str) -> str:
    try:
        data = json.loads(text)
    except ValueError:
        return text
    lines: list[str] = []

    def walk(node, prefix=""):
        if len(lines) > 20000:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{prefix}{k}." if isinstance(v, (dict, list)) else f"{prefix}{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{prefix}{i}.")
        else:
            lines.append(f"{prefix.rstrip('.')}: {node}")

    walk(data)
    return "\n".join(lines)


def read_document(path: Path) -> list[Block]:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return _pdf_blocks(path)
    if ext == ".docx":
        return _docx_blocks(path)
    if ext == ".pptx":
        return _pptx_blocks(path)
    text = read_text_file(path)
    if ext in (".html", ".htm"):
        return [Block(_html_text(text))]
    if ext == ".json":
        return [Block(_json_text(text))]
    if ext in (".md", ".markdown"):
        return _markdown_blocks(text)
    return [Block(html.unescape(text) if ext == ".rst" else text)]


# ---- chunking ------------------------------------------------------------------

def _split_long(text: str, size: int) -> list[str]:
    """Split text at paragraph, then sentence, then word boundaries into pieces <= size."""
    if len(text) <= size:
        return [text]
    parts: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if len(para) <= size:
            parts.append(para)
            continue
        sentences = re.split(r"(?<=[.!?।])\s+", para)
        cur = ""
        for s in sentences:
            while len(s) > size:
                cut = s.rfind(" ", 0, size)
                cut = cut if cut > size // 2 else size
                if cur:
                    parts.append(cur)
                    cur = ""
                parts.append(s[:cut].strip())
                s = s[cut:].strip()
            if len(cur) + len(s) + 1 > size and cur:
                parts.append(cur)
                cur = s
            else:
                cur = f"{cur} {s}".strip()
        if cur:
            parts.append(cur)
    return parts


def chunk_blocks(blocks: list[Block], file_name: str, size: int = 900, overlap: int = 120) -> list[tuple[str, str, str]]:
    """Group blocks into ~size-character chunks. Chunks never cross a page/slide boundary,
    so every citation points at one place. Returns (header, text, locator)."""
    out: list[tuple[str, str, str]] = []
    for block in blocks:
        header = file_name + (f" › {block.heading}" if block.heading else "")
        pieces = _split_long(block.text.strip(), size)
        merged: list[str] = []
        cur = ""
        for piece in pieces:
            if cur and len(cur) + len(piece) + 2 > size:
                merged.append(cur)
                tail = cur[-overlap:]
                tail = tail[tail.find(" ") + 1:] if " " in tail else tail
                cur = f"{tail}\n{piece}" if overlap else piece
            else:
                cur = f"{cur}\n\n{piece}" if cur else piece
        if cur.strip():
            merged.append(cur)
        for text in merged:
            out.append((header, text.strip(), block.locator))
    # Merge tiny neighbouring chunks from the same header & locator.
    compact: list[tuple[str, str, str]] = []
    for item in out:
        if compact and compact[-1][0] == item[0] and compact[-1][2] == item[2] \
                and len(compact[-1][1]) + len(item[1]) < size // 2:
            compact[-1] = (item[0], compact[-1][1] + "\n\n" + item[1], item[2])
        else:
            compact.append(item)
    return compact
