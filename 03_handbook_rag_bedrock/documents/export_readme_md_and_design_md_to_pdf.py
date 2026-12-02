"""
Convert `DESIGN.md` and `DESIGN.md` in `03_handbook_rag_bedrock/` into clean PDF files.

Usage:
    pip install fpdf2
    python 03_handbook_rag_bedrock/export_docs_to_pdf.py
"""

from pathlib import Path
import re

from fpdf import FPDF

APP_DIR = Path(__file__).resolve().parent
DOCS_TO_EXPORT = ["DESIGN.md", "DESIGN.md"]


def _sanitize_for_latin1(text: str) -> str:
    """Replace box-drawing/Unicode symbols with clean ASCII equivalents for built-in PDF fonts."""
    replacements = {
        "→": "->",
        "←": "<-",
        "—": "--",
        "–": "-",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "•": "*",
        "│": "|",
        "├": "+",
        "└": "+",
        "┌": "+",
        "┐": "+",
        "┘": "+",
        "─": "-",
        "▲": "^",
        "▼": "v",
        "►": ">",
        "◄": "<",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _strip_inline_md(text: str) -> str:
    """Remove simple inline Markdown markers (`**`, `` ` ``) for clean PDF paragraphs."""
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", text)
    return _sanitize_for_latin1(text)


def render_markdown_to_pdf(md_path: Path, pdf_path: Path) -> None:
    """Render a Markdown document with headings, lists, and ASCII diagrams to PDF."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    in_code_block = False

    for raw_line in md_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.rstrip()

        if line.strip().startswith("```"):
            in_code_block = not in_code_block
            pdf.ln(2)
            continue

        if in_code_block:
            pdf.set_font("Courier", size=8)
            safe_code = _sanitize_for_latin1(line) or " "
            pdf.multi_cell(0, 4.2, safe_code)
            continue

        stripped = line.strip()
        if not stripped:
            pdf.ln(3)
            continue

        if stripped == "---":
            y = pdf.get_y()
            pdf.line(10, y, 200, y)
            pdf.ln(3)
            continue

        if stripped.startswith("# "):
            pdf.set_font("Helvetica", style="B", size=16)
            pdf.multi_cell(0, 8, _strip_inline_md(stripped[2:]))
            pdf.ln(2)
        elif stripped.startswith("## "):
            pdf.ln(2)
            pdf.set_font("Helvetica", style="B", size=13)
            pdf.multi_cell(0, 7, _strip_inline_md(stripped[3:]))
            pdf.ln(1)
        elif stripped.startswith("### "):
            pdf.ln(1)
            pdf.set_font("Helvetica", style="B", size=11)
            pdf.multi_cell(0, 6, _strip_inline_md(stripped[4:]))
        elif stripped.startswith("#### "):
            pdf.set_font("Helvetica", style="B", size=10)
            pdf.multi_cell(0, 5.5, _strip_inline_md(stripped[5:]))
        elif stripped.startswith("> "):
            pdf.set_font("Helvetica", style="I", size=9.5)
            pdf.multi_cell(0, 5, _strip_inline_md(stripped[2:]))
        else:
            pdf.set_font("Helvetica", size=10)
            pdf.multi_cell(0, 5.2, _strip_inline_md(stripped))

    pdf.output(str(pdf_path))


def main() -> None:
    for filename in DOCS_TO_EXPORT:
        md_file = APP_DIR / filename
        if not md_file.exists():
            print(f"Skipping missing file: {md_file}")
            continue
        pdf_file = md_file.with_suffix(".pdf")
        render_markdown_to_pdf(md_file, pdf_file)
        print(f"Generated: {pdf_file}")


if __name__ == "__main__":
    main()