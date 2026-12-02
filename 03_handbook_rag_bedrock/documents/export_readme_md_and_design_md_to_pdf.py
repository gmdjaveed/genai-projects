from pathlib import Path
import textwrap
from fpdf import FPDF


def _sanitize_text(text: str) -> str:
    replacements = {
        "\u2014": "--",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "*",
        "\u2192": "->",
        "\u2500": "-",
        "\u2502": "|",
        "\u250c": "+",
        "\u2510": "+",
        "\u2514": "+",
        "\u2518": "+",
        "\u251c": "+",
        "\u2524": "+",
        "\u252c": "+",
        "\u2534": "+",
        "\u253c": "+",
        "\u2550": "=",
        "\u2551": "|",
        "\u25b2": "^",
        "\u25bc": "v",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text.encode("latin-1", errors="replace").decode("latin-1")


def md_to_pdf(md_path: Path, pdf_path: Path) -> None:
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_margins(left=12, top=12, right=12)
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    usable_width = pdf.w - pdf.l_margin - pdf.r_margin
    raw_lines = md_path.read_text(encoding="utf-8").splitlines()
    in_code_block = False

    for raw_line in raw_lines:
        clean_line = _sanitize_text(raw_line)
        stripped = clean_line.strip()

        if stripped.startswith("```"):
            in_code_block = not in_code_block
            pdf.ln(2)
            continue

        if in_code_block:
            pdf.set_font("Courier", size=8)
            wrapped_lines = textwrap.wrap(
                clean_line if clean_line else " ",
                width=92,
                replace_whitespace=False,
                drop_whitespace=False,
                break_long_words=True,
                break_on_hyphens=False,
            ) or [""]
            for wline in wrapped_lines:
                pdf.set_x(pdf.l_margin)
                pdf.cell(usable_width, 4.2, wline, new_x="LMARGIN", new_y="NEXT")
            continue

        if stripped.startswith("# "):
            pdf.ln(3)
            pdf.set_font("Helvetica", style="B", size=15)
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(usable_width, 7, stripped[2:].strip())
            pdf.ln(2)
        elif stripped.startswith("## "):
            pdf.ln(2.5)
            pdf.set_font("Helvetica", style="B", size=12.5)
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(usable_width, 6, stripped[3:].strip())
            pdf.ln(1.5)
        elif stripped.startswith("### "):
            pdf.ln(2)
            pdf.set_font("Helvetica", style="B", size=11)
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(usable_width, 5.5, stripped[4:].strip())
            pdf.ln(1)
        elif not stripped:
            pdf.ln(2.5)
        else:
            pdf.set_font("Helvetica", size=10)
            wrapped_lines = textwrap.wrap(
                clean_line,
                width=95,
                replace_whitespace=True,
                drop_whitespace=True,
                break_long_words=True,
                break_on_hyphens=False,
            ) or [""]
            for wline in wrapped_lines:
                pdf.set_x(pdf.l_margin)
                pdf.cell(usable_width, 5, wline, new_x="LMARGIN", new_y="NEXT")

    pdf.output(str(pdf_path))


def main() -> None:
    docs_dir = Path(__file__).resolve().parent
    for name in ("README", "DESIGN"):
        md_file = docs_dir / f"{name}.md"
        pdf_file = docs_dir / f"{name}.pdf"
        if md_file.exists():
            md_to_pdf(md_file, pdf_file)
            print(f"Generated: {pdf_file}")
        else:
            print(f"Skipped (missing): {md_file}")


if __name__ == "__main__":
    main()