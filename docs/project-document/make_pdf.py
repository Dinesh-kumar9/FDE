"""Turn document.html into the PDF in the project folder. Needs Playwright and Google Chrome.

Usage: python docs/project-document/make_pdf.py
Warns if a page is too full, because anything that doesn't fit would be cut off.
"""
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
PDF = HERE.parent.parent / "Alumnx-Assistant-Project-Document.pdf"

html = (HERE / "document.html").read_text(encoding="utf-8")
html = html.replace("<!--FLOWCHART-->", (HERE / "flowchart.svg.html").read_text(encoding="utf-8"))
built = HERE / "built.html"
built.write_text(html, encoding="utf-8")
with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome")
    page = browser.new_page(viewport={"width": 1123, "height": 794})
    page.goto(built.as_uri())
    page.wait_for_load_state("networkidle")
    page.evaluate("document.fonts.ready")
    print("fonts:", page.evaluate("[...document.fonts].filter(f => f.status === 'loaded').map(f => f.family + ' ' + f.weight).filter((x, i, a) => a.indexOf(x) === i)"))
    for n, (free, wide) in enumerate(page.locator(".page").evaluate_all("""pages => pages.map(p => {
        const foot = p.querySelector('.foot').getBoundingClientRect(), box = p.getBoundingClientRect();
        let bottom = 0, right = 0;
        p.querySelectorAll('*').forEach(e => { if (e.closest('.foot')) return; const r = e.getBoundingClientRect(); bottom = Math.max(bottom, r.bottom); right = Math.max(right, r.right); });
        return [Math.round((foot.top - bottom) / 3.78), Math.round((box.right - right) / 3.78)]; })"""), start=1):
        print(f"page {n}: {free} mm free above the footer, {wide} mm to the right edge" + ("   <-- TOO FULL" if free < 1 or wide < 10 else ""))
    page.pdf(path=str(PDF), prefer_css_page_size=True, print_background=True, tagged=True, outline=True)
    browser.close()
built.unlink()
print(PDF, f"{PDF.stat().st_size / 1e6:.1f} MB")
