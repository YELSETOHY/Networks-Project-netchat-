"""Render docs/DESIGN.md into docs/design.html and docs/design-document.pdf.

    pip install markdown
    python docs/build_pdf.py

If the `playwright` package and its Chromium are installed, the PDF is written
directly. Otherwise open docs/design.html in Chrome and use Print -> Save as PDF
(the page size, margins and 11 pt font are already set in the HTML).
"""

from pathlib import Path

import markdown

DOCS = Path(__file__).resolve().parent
SOURCE = DOCS / "DESIGN.md"
HTML_OUT = DOCS / "design.html"
PDF_OUT = DOCS / "design-document.pdf"

STYLE = """
@page { size: A4; margin: 12mm 13mm; }
body { font-family: "Helvetica Neue", Arial, sans-serif; font-size: 11pt; line-height: 1.18; color: #111; margin: 0; }
h1 { font-size: 15pt; margin: 0 0 1mm; color: #0f5f59; }
h1 + p { margin: 0 0 2mm; color: #444; }
h2 { font-size: 12.5pt; margin: 3mm 0 1mm; padding-bottom: 0.5mm; border-bottom: 1px solid #0f766e; color: #0f5f59; }
p { margin: 1mm 0; }
ul { margin: 0.5mm 0 1mm; padding-left: 5mm; }
li { margin: 0.3mm 0; }
code { font-family: "DejaVu Sans Mono", Consolas, monospace; font-size: 1em; background: #f1f3f5; padding: 0 1px; }
table { border-collapse: collapse; width: 100%; margin: 1mm 0 1.5mm; font-size: 11pt; }
th, td { border: 1px solid #c9ced4; padding: 0.4mm 1.5mm; text-align: left; vertical-align: top; }
th { background: #e6f4f1; }
strong { color: #0b3d39; }
"""


def build_html() -> str:
    body = markdown.markdown(SOURCE.read_text(encoding="utf-8"), extensions=["tables"])
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>LAN Chat: Design Document</title>
<style>{STYLE}</style></head><body>{body}</body></html>"""
    HTML_OUT.write_text(html, encoding="utf-8")
    return html


def build_pdf() -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.goto(HTML_OUT.as_uri())
        page.pdf(path=str(PDF_OUT), format="A4", prefer_css_page_size=True, print_background=True)
        browser.close()
    return True


if __name__ == "__main__":
    build_html()
    print(f"wrote {HTML_OUT}")
    if build_pdf():
        print(f"wrote {PDF_OUT}")
    else:
        print("playwright not installed: open design.html in Chrome and print it to PDF")
