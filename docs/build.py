"""Builds the two PDFs with headless Chrome:  python docs/build.py"""
import base64
import json
import re
import subprocess
import tempfile
from html import escape
from pathlib import Path

import charts

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
CHROME = next(p for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                          "/usr/bin/google-chrome", "/usr/bin/chromium") if Path(p).exists())
TMP = Path(tempfile.mkdtemp(prefix="crossmatch-docs-"))

# Ratings read from figures 10-6, 11-3, 12-8, 13-9, 14-22, 15-15 and 17-13 in Richards & Ford 2020.
STYLES = ["Layered", "Pipeline", "Microkernel", "Service-based", "Event-driven", "Space-based", "Microservices"]
STARS = {"Deployability": (1, 2, 3, 4, 3, 3, 4), "Fault tolerance": (1, 1, 1, 4, 5, 3, 4), "Modularity": (1, 3, 3, 4, 4, 3, 5),
         "Overall cost": (5, 5, 5, 4, 3, 2, 1), "Reliability": (3, 3, 3, 4, 3, 4, 4), "Simplicity": (5, 5, 4, 3, 1, 1, 1),
         "Testability": (2, 3, 3, 4, 2, 1, 4), "Evolutionary": (1, 3, 3, 3, 5, 3, 5), "Performance": (2, 2, 3, 3, 5, 5, 2),
         "Scalability": (1, 1, 1, 3, 5, 5, 5), "Elasticity": (1, 1, 1, 2, 3, 5, 5)}
DRIVING = list(STARS)[:7]


def scorecard() -> str:
    def row(name, values, kind):
        cells = "".join(f'<td class="{f"s{v} " if kind != "sum" else ""}{"us" if i == 3 else ""}">{v}</td>' for i, v in enumerate(values))
        return f'<tr class="{kind}"><th>{name}</th>{cells}</tr>'
    rows = [row(n, v, "drive" if n in DRIVING else "other") for n, v in STARS.items()]
    rows.insert(7, row("Sum of the seven that matter here", [sum(STARS[d][i] for d in DRIVING) for i in range(7)], "sum"))
    head = "".join(f'<th class="{"us" if i == 3 else ""}">{s}</th>' for i, s in enumerate(STYLES))
    return f'<table class="score"><thead><tr><th></th>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>'


def faults() -> str:
    e3 = json.loads((ROOT / "bench.json").read_text())["e3"]
    cols = {"book": "Book a time", "collect": "Register donor", "test": "Laboratory", "see stock": "See stock", "order": "Order blood"}
    names = {"stock-1": "One Stock instance", "stock (both)": "Both Stock instances", "clinical side": "The whole clinical side"}
    rows = "".join(
        f'<tr><th>{names.get(v, v.capitalize())}</th>' + "".join(
            '<td class="ok">works</td>' if e3[v][c] else '<td class="no">down</td>' for c in cols) + "</tr>"
        for v in ("appointments", "donation", "laboratory", "orders", "stock-1", "stock (both)", "clinical side"))
    return (f'<table class="faults"><thead><tr><th>Stopped part</th>{"".join(f"<th>{c}</th>" for c in cols.values())}'
            f'</tr></thead><tbody>{rows}</tbody></table>')


def code(m) -> str:
    lines = (ROOT / m[1]).read_text("utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(m[2]))
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end].startswith(" ")):
        end += 1
    return "<pre><code>" + escape("\n".join(lines[start:end]).rstrip(), quote=False) + "</code></pre>"


def expand(name: str) -> str:
    html = (DOCS / name).read_text("utf-8")
    html = re.sub(r"\{\{img:([\w.]+)\|(.*?)\}\}", lambda m: f'<img alt="{m[2]}" src="data:image/png;base64,'
                  + base64.b64encode((DOCS / "img" / m[1]).read_bytes()).decode() + '">', html)
    html = re.sub(r"\{\{fig:(\w+)\}\}", lambda m: charts.ALL[m[1]](), html)
    html = re.sub(r"\{\{code:([\w/.]+):([\w ]+)\}\}", code, html)
    return html.replace("{{scorecard}}", scorecard()).replace("{{faults}}", faults())


def to_pdf(html: str, target: Path) -> None:
    page, made = TMP / (target.stem + ".html"), TMP / target.name
    page.write_text(html, "utf-8")
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", f"--user-data-dir={TMP / 'p'}", "--no-pdf-header-footer",
                    f"--print-to-pdf={made}", page.as_uri()], check=True, capture_output=True, timeout=120)
    target.write_bytes(made.read_bytes())


def report() -> None:
    """Two passes: print, look up the page of every chapter, print again with a table of contents."""
    html, target = expand("report.html"), ROOT / "Project_Explained.pdf"
    heads = re.findall(r'<h1 class="ch[^"]*">(.*?)</h1>', html)

    def toc(pages):
        return "".join(f'<div class="tocrow"><span>{h}</span><i></i><b>{pages.get(h, "")}</b></div>' for h in heads)
    to_pdf(html.replace("{{toc}}", toc({})), target)
    text = subprocess.run(["pdftotext", "-enc", "UTF-8", "-layout", str(target), "-"], capture_output=True).stdout.decode()
    pages = text.replace("\r", "").split("\f")
    found = {h: next((i for i, p in enumerate(pages, 1) if i > 2 and re.search(rf"^ *{re.escape(h)}( {{3,}}|$)", p, re.M)), 0) for h in heads}
    assert all(found.values()), found
    to_pdf(html.replace("{{toc}}", toc(found)), target)


if __name__ == "__main__":
    report()
    to_pdf(expand("slides.html"), ROOT / "Presentation.pdf")
    print("built Project_Explained.pdf and Presentation.pdf")
