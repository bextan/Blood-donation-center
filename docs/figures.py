"""Drawing kit: a small SVG builder and a horizontal bar chart."""
from html import escape

K, M, G, RED = "#231a1c", "#6b5f61", "#c9bdbb", "#9b1528"


class Svg:
    def __init__(self, w, h, title):
        self.w, self.h, self.title, self.parts = w, h, title, []

    def add(self, s):
        self.parts.append(s)
        return self

    def rect(self, x, y, w, h, fill="#fff", stroke=K, r=3, dash="", sw=1.5):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        return self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" stroke="{stroke}" '
                        f'stroke-width="{sw}"{d}/>')

    def text(self, x, y, s, size=15, fill=K, anchor="middle", weight=400, lh=1.25):
        lines = s.split("\n")
        for i, line in enumerate(lines):
            yy = y + (i - (len(lines) - 1) / 2) * size * lh + size * 0.35
            self.add(f'<text x="{x}" y="{yy:.1f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
                     f'font-weight="{weight}">{escape(line)}</text>')
        return self

    def box(self, x, y, w, h, s, fill="#fff", stroke=K, size=15, color=K, weight=400, r=3, dash="", sw=1.5):
        return self.rect(x, y, w, h, fill, stroke, r, dash, sw).text(x + w / 2, y + h / 2, s, size, color, weight=weight)

    def line(self, x1, y1, x2, y2, color=M, sw=1.7, arrow=True, both=False, dash=""):
        a = f' marker-end="url(#a{color[1:]})"' if arrow else ""
        a += f' marker-start="url(#b{color[1:]})"' if both else ""
        d = f' stroke-dasharray="{dash}"' if dash else ""
        return self.add(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{sw}"{a}{d}/>')

    def path(self, d, color=M, sw=1.7, fill="none", arrow=True):
        a = f' marker-end="url(#a{color[1:]})"' if arrow else ""
        return self.add(f'<path d="{d}" fill="{fill}" stroke="{color}" stroke-width="{sw}"{a}/>')

    def db(self, x, y, w, h, s, fill):
        rx, ry = w / 2, 13
        self.add(f'<path d="M{x} {y + ry} V{y + h - ry} A{rx} {ry} 0 0 0 {x + w} {y + h - ry} V{y + ry}" fill="{fill}" '
                 f'stroke="{K}" stroke-width="1.5"/><ellipse cx="{x + rx}" cy="{y + ry}" rx="{rx}" ry="{ry}" '
                 f'fill="{fill}" stroke="{K}" stroke-width="1.5"/>')
        return self.text(x + rx, y + h / 2 + 10, s, 15, weight=600)

    def out(self):
        defs = "".join(
            f'<marker id="{n}{c[1:]}" viewBox="0 0 10 10" refX="{x}" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto"><path d="{d}" fill="{c}"/></marker>'
            for c in (K, M, RED) for n, x, d in (("a", 9, "M0 1L9 5L0 9z"), ("b", 1, "M10 1L1 5L10 9z")))
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" role="img" aria-label="'
                f'{escape(self.title)}" font-family="\'Segoe UI\',sans-serif"><defs>{defs}</defs>{"".join(self.parts)}</svg>')


def fmt(v):
    return f"{v:,.0f}" if v >= 100 else f"{v:g}"


def hbars(title, rows, unit, label=270, w=1000):
    s = Svg(w, 42 * len(rows) + 8, title)
    scale = (w - label - 190) / (max(v for _, v, _ in rows) or 1)
    for i, (name, v, strong) in enumerate(rows):
        y, bw = i * 42, max(v * scale, 3)
        s.text(label - 14, y + 20, name, 15, anchor="end")
        s.path(f"M{label} {y + 6} h{bw - min(4, bw / 2):.1f} q4 0 4 4 v20 q0 4 -4 4 h-{bw - min(4, bw / 2):.1f} z", "none", 0, RED if strong else G, False)
        s.text(label + bw + 10, y + 20, f"{fmt(v)} {unit}", 15, anchor="start", weight=600 if strong else 400)
    return s.line(label, 0, label, 42 * len(rows) + 4, M, 1.2, False).out()
