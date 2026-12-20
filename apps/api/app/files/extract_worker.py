"""Standalone text extraction worker run in an isolated subprocess with a timeout."""

import csv
import io
import sys
from pathlib import Path


def extract_text(path: Path, ext: str) -> str:
    ext = ext.lower().lstrip(".")
    if ext == "pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n\n".join(p.strip() for p in pages if p.strip())

    if ext == "docx":
        from docx import Document

        doc = Document(str(path))
        paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        return "\n\n".join(paras)

    raw = path.read_bytes().decode("utf-8", errors="replace")
    if ext == "csv":
        csv_reader = csv.reader(io.StringIO(raw))
        rows = [" | ".join(cell.strip() for cell in row) for row in csv_reader]
        return "\n".join(rows)

    return raw


def main() -> int:
    if len(sys.argv) != 3:
        sys.stderr.write("usage: extract_worker <path> <ext>\n")
        return 2
    target = Path(sys.argv[1])
    ext = sys.argv[2]
    text = extract_text(target, ext)
    sys.stdout.buffer.write(text.encode("utf-8", errors="replace"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
