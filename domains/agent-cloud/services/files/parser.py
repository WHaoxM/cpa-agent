"""Multi-format document parser with explicit parse_status (complete / partial / failed) and page accounting.

Supported formats:
- PDF (`pypdf`)
- DOCX (`python-docx`)
- XLSX (`openpyxl`)
- HTML / HTM (stdlib HTMLParser text extraction)
- Plain text, Markdown, CSV, JSON, YAML, source code (UTF-8 with fallback warning)
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal

ParseStatus = Literal["complete", "partial", "failed"]

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
IMAGE_MIME_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})


def is_image_file(filename: str, content_type: str = "") -> bool:
    ext = Path(filename).suffix.lower()
    mime = content_type.split(";", 1)[0].strip().lower()
    return ext in IMAGE_EXTENSIONS or mime in IMAGE_MIME_TYPES


@dataclass(slots=True)
class ParsedDocument:
    text: str
    content_type: str
    parse_status: ParseStatus = "complete"
    page_count: int = 1
    warnings: list[str] = field(default_factory=list)


class _TextHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = False
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag in {"script", "style", "noscript"}:
            self._skip = True
        elif tag in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"}:
            self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip and data.strip():
            self._parts.append(data.strip())

    def text(self) -> str:
        return "\n".join(line for line in "".join(self._parts).splitlines() if line.strip())


def parse_document_bytes(
    *,
    filename: str,
    data: bytes,
    content_type: str = "",
) -> ParsedDocument:
    """Extract readable text from uploaded document bytes with honest parse_status & warnings."""
    ext = Path(filename).suffix.lower()
    mime = (content_type or "").split(";", 1)[0].strip().lower()

    if ext == ".pdf" or mime == "application/pdf":
        return _parse_pdf(data)
    if ext == ".docx" or mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        return _parse_docx(data)
    if ext == ".xlsx" or mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
        return _parse_xlsx(data)
    if ext in {".html", ".htm"} or mime == "text/html":
        return _parse_html(data)

    return _parse_text(data, mime or "text/plain")


def _parse_pdf(data: bytes) -> ParsedDocument:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:
        return ParsedDocument(
            text="",
            content_type="application/pdf",
            parse_status="failed",
            page_count=0,
            warnings=[f"PDF parse failed: {exc}"],
        )

    pages: list[str] = []
    empty_pages = 0
    for idx, page in enumerate(reader.pages, start=1):
        extracted = (page.extract_text() or "").strip()
        if not extracted:
            empty_pages += 1
        pages.append(f"## Page {idx}\n{extracted}" if extracted else f"## Page {idx}\n[no extractable text]")

    total = len(reader.pages)
    warnings: list[str] = []
    status: ParseStatus = "complete"
    if total == 0:
        status = "failed"
        warnings.append("PDF contains 0 pages.")
    elif empty_pages == total:
        status = "partial"
        warnings.append(
            f"All {total} PDF page(s) had no extractable text (likely scanned/image-only PDF; OCR or vision needed)."
        )
    elif empty_pages > 0:
        status = "partial"
        warnings.append(f"{empty_pages}/{total} PDF page(s) contained no extractable text.")

    return ParsedDocument(
        text="\n\n".join(pages),
        content_type="application/pdf",
        parse_status=status,
        page_count=total,
        warnings=warnings,
    )


def _parse_docx(data: bytes) -> ParsedDocument:
    import docx

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        return ParsedDocument(
            text="",
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            parse_status="failed",
            page_count=0,
            warnings=[f"DOCX parse failed: {exc}"],
        )

    blocks: list[str] = []
    for para in document.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style_name = (para.style.name or "").lower() if para.style else ""
        if style_name.startswith("heading"):
            level = "".join(ch for ch in style_name if ch.isdigit()) or "2"
            hashes = "#" * min(4, max(1, int(level)))
            blocks.append(f"{hashes} {text}")
        else:
            blocks.append(text)

    for t_idx, table in enumerate(document.tables, start=1):
        rows_md: list[str] = [f"### Table {t_idx}"]
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            rows_md.append("| " + " | ".join(cells) + " |")
        blocks.append("\n".join(rows_md))

    return ParsedDocument(
        text="\n\n".join(blocks),
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        parse_status="complete" if blocks else "partial",
        page_count=1,
        warnings=[] if blocks else ["DOCX contained no extractable paragraphs or tables."],
    )


def _parse_xlsx(data: bytes) -> ParsedDocument:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        return ParsedDocument(
            text="",
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            parse_status="failed",
            page_count=0,
            warnings=[f"XLSX parse failed: {exc}"],
        )

    sheets: list[str] = []
    warnings: list[str] = []
    max_rows_per_sheet = 500
    truncated = False
    for name in wb.sheetnames:
        ws = wb[name]
        lines: list[str] = [f"## Sheet: {name}"]
        row_count = 0
        for row in ws.iter_rows(values_only=True):
            if all(v is None for v in row):
                continue
            row_count += 1
            if row_count > max_rows_per_sheet:
                truncated = True
                warnings.append(f"Sheet '{name}' exceeded {max_rows_per_sheet} non-empty rows; remaining rows omitted.")
                break
            vals = ["" if v is None else str(v).replace("\n", " ") for v in row]
            lines.append("| " + " | ".join(vals) + " |")
        sheets.append("\n".join(lines))
    wb.close()

    return ParsedDocument(
        text="\n\n".join(sheets),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        parse_status="partial" if truncated else "complete",
        page_count=len(sheets),
        warnings=warnings,
    )


def _parse_html(data: bytes) -> ParsedDocument:
    raw = data.decode("utf-8", errors="replace")
    parser = _TextHTMLParser()
    parser.feed(raw)
    return ParsedDocument(
        text=parser.text(),
        content_type="text/html",
        parse_status="complete",
        page_count=1,
    )


def _parse_text(data: bytes, content_type: str) -> ParsedDocument:
    warnings: list[str] = []
    try:
        text = data.decode("utf-8")
        status: ParseStatus = "complete"
    except UnicodeDecodeError:
        text = data.decode("utf-8", errors="replace")
        status = "partial"
        warnings.append("Input contained non-UTF-8 bytes; decoded with replacement characters.")
    return ParsedDocument(
        text=text,
        content_type=content_type,
        parse_status=status,
        page_count=1,
        warnings=warnings,
    )
