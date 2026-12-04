"""Write the GitHub profile README chart cards from the cached PR pull.

Usage: python3 scripts/profile_card.py [--out DIR]
Writes digital-home-{wide,compact}-{dark,light}.svg into cards/, which Pages serves to the profile README;
refresh.py writes them on every build. The wide card fills a desktop profile; the compact card stays
legible at the ~308 px a phone gives the README image. No network calls: run refresh.py first if the cache is stale.
"""
import argparse
import datetime as dt
import math
from pathlib import Path

from refresh import ROOT, last_complete_month, report_data

REPORT_URL = "https://greguezono.github.io/digital-home/"
FONT = '-apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif'
THEMES = {
    "dark": {"bg": "#0d1117", "edge": "#30363d", "text": "#e6edf3", "muted": "#8b949e", "grid": "#21262d",
             "pre": "#4b5468", "bigger": "rgba(255,179,71,.05)", "more": "rgba(255,107,61,.08)"},
    "light": {"bg": "#ffffff", "edge": "#d0d7de", "text": "#1f2328", "muted": "#59636e", "grid": "#eaeef2",
              "pre": "#afb8c1", "bigger": "rgba(255,179,71,.08)", "more": "rgba(255,107,61,.10)"},
}
AI = "#e8912d"


def month_label(month):
    return dt.date.fromisoformat(month + "-15").strftime("%b '%y")


def nice_ticks(top, target=5):
    """Ticks 0..axis top in 1/2/5 x 10^n steps, about `target` of them (same rule as niceTicks in template.html)."""
    raw = max(top, 1) / target
    mag = 10 ** math.floor(math.log10(raw))
    step = max(1, next(s for s in (m * mag for m in (1, 2, 5, 10)) if s >= raw - 1e-9))
    return [i * step for i in range(math.ceil(top / step - 1e-9) + 1)]


def fit_labels(candidates, slot, chars, font, must=()):
    """Indices that can carry a `chars`-wide label without touching a neighbour: `must` first, then candidates in order."""
    need = max(1, math.ceil((chars * font * .62 + 2) / slot))
    kept = []
    for i in [*must, *candidates]:
        if i >= 0 and all(abs(i - j) >= need for j in kept):
            kept.append(i)
    return set(kept)


def size_color(additions):
    # same scale as the report: log of median lines added, capped at 400
    t = min(1, math.log10(max(additions, 1)) / math.log10(400))

    def lerp(a, b):
        return round(a + (b - a) * t)
    return f"rgb({lerp(122, 255)},{lerp(90, 107)},{lerp(42, 61)})"


def esc(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class Svg:
    def __init__(self, w, h, label):
        self.w, self.h, self.parts = w, h, []
        self.head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
                     f'role="img" aria-label="{esc(label)}">\n<style>\n'
                     f'  text {{ font-family: {FONT}; }}\n'
                     '  .bar { transform-box: fill-box; transform-origin: bottom; '
                     'animation: grow .6s cubic-bezier(.2,.9,.3,1.2) backwards; }\n'
                     '  .fade { animation: fade .5s ease backwards; }\n'
                     '  @keyframes grow { from { transform: scaleY(0); } }\n'
                     '  @keyframes fade { from { opacity: 0; } }\n'
                     '  @media (prefers-reduced-motion: reduce) { .bar, .fade { animation: none; } }\n</style>\n'
                     '<defs>\n  <linearGradient id="hot" x1="0" y1="0" x2="1" y2="0">'
                     '<stop offset="0" stop-color="#d68c3c"/><stop offset="1" stop-color="#ff6b3d"/></linearGradient>\n</defs>\n')

    def add(self, tag, text=None, **attrs):
        a = " ".join(f'{k.rstrip("_").replace("_", "-")}="{v}"' for k, v in attrs.items())
        self.parts.append(f"<{tag} {a}>{esc(str(text))}</{tag}>" if text is not None else f"<{tag} {a}/>")

    def text(self, x, y, s, size, fill, anchor="start", weight=None, **extra):
        kw = {"x": f"{x:.1f}", "y": f"{y:.1f}", "fill": fill, "font_size": f"{size:.4g}", **extra}
        if weight:
            kw["font_weight"] = weight
        if anchor != "start":
            kw["text_anchor"] = anchor
        self.add("text", s, **kw)

    def render(self):
        return self.head + "".join(self.parts) + "\n</svg>\n"


def bars(svg, t, data, months, box, font, label_months, show_axis=True):
    """Monthly PR bars with the pre-AI baseline, the first-AI marker and the two phase bands.

    `months` is the visible window; `label_months` is the set of months that get a count label.
    A band wholly outside the window is skipped, a partial one is clipped, and the marker needs its month in view."""
    left, top, right, bottom = box
    iw, ih = right - left, bottom - top
    first_ai = data["firstAiDate"][:7]
    phases, base = data["phases"], data["phases"]["baseline"]["prsPerMonth"]
    peak = max(m["prs"] for m in months)
    ticks = nice_ticks(max(peak + 8, base + 4), 7)
    top_v = ticks[-1]
    slot = iw / len(months)
    bw = slot * 0.7

    def x_of(i):
        return left + i * slot + slot / 2

    def y_of(v):
        return bottom - v / top_v * ih
    idx = {m["month"]: i for i, m in enumerate(months)}

    for key, fill, row in (("bigger", t["bigger"], 0), ("more", t["more"], 1)):
        inside = [i for i, m in enumerate(months) if phases[key]["from"] <= m["month"] <= phases[key]["to"]]
        if not inside:
            continue
        lo, hi = inside[0], inside[-1]
        x1, x2 = left + lo * slot, left + (hi + 1) * slot
        svg.add("rect", x=f"{x1:.1f}", y=f"{top:.1f}", width=f"{x2 - x1:.1f}", height=f"{ih:.1f}", fill=fill)
        svg.text(x1 + font * .5, top + font * (1.2 + 1.15 * row), "Bigger PRs" if key == "bigger" else "More PRs",
                 font * .85, t["muted"])
    if show_axis:
        gap = (ticks[1] - ticks[0]) / top_v * ih
        keep = max(1, math.ceil(font * 2.2 / gap - 1e-9))   # thin ticks that would crowd each other
        for v in ticks[::keep]:
            if abs(v - base) < top_v * .06:
                continue
            svg.add("line", x1=left, x2=right, y1=f"{y_of(v):.1f}", y2=f"{y_of(v):.1f}", stroke=t["grid"],
                    stroke_dasharray="2 4")
            svg.text(left - 8, y_of(v) + font * .3, v, font * .85, t["muted"], "end")

    last = len(months) - 1
    for i, m in enumerate(months):
        ai = m["month"] >= first_ai
        h = m["prs"] / top_v * ih
        extra = {"opacity": "0.6"} if i == last and m.get("partial") else {}
        svg.add("rect", class_="bar", style=f"animation-delay:{.2 + i * .03:.2f}s", x=f"{x_of(i) - bw / 2:.1f}",
                y=f"{bottom - h:.1f}", width=f"{bw:.1f}", height=f"{max(h, .5):.1f}", rx="1.5",
                fill=size_color(m["medianAdditions"]) if ai else t["pre"], **extra)
        if m["month"] in label_months:
            svg.text(x_of(i), bottom - h - font * .4, m["prs"], font * .9, t["text"] if ai else t["muted"], "middle",
                     700 if ai else 500, class_="fade", style=f"animation-delay:{.6 + i * .03:.2f}s")

    svg.add("line", x1=left, x2=right, y1=f"{y_of(base):.1f}", y2=f"{y_of(base):.1f}", stroke=t["muted"],
            stroke_dasharray="5 4")
    if show_axis:
        svg.text(left - 8, y_of(base) + font * .3, base, font * .85, t["text"], "end")
    if first_ai in idx:
        ax = left + idx[first_ai] * slot
        svg.add("line", x1=f"{ax:.1f}", x2=f"{ax:.1f}", y1=f"{top - font * 1.0:.1f}", y2=bottom, stroke=AI,
                stroke_dasharray="3 3", stroke_width="1.5")
    return x_of, idx


BAR_MONTHS = 36   # same window as #barChart on the report


def wide(data, t):
    months, first_ai = data["monthly"][-BAR_MONTHS:], data["firstAiDate"][:7]
    base, post = data["phases"]["baseline"]["prsPerMonth"], data["phases"]["post"]["prsPerMonth"]
    start, end = month_label(months[0]["month"]).upper().replace("'", "20"), month_label(data["seriesEnd"]).upper().replace("'", "20")
    svg = Svg(880, 400, f"Pull requests opened per month, {month_label(months[0]['month'])} to {month_label(data['seriesEnd'])}. "
                        f"Monthly PRs rose from about {base} to {post} after the first Claude commit on {data['firstAiDate']}.")
    svg.add("rect", x="0.5", y="0.5", width="879", height="399", rx="12", fill=t["bg"], stroke=t["edge"])
    svg.text(32, 38, f"GITHUB OUTPUT · GREGUEZONO · {start} – {end}", 11, AI, weight=700, letter_spacing="1.6")
    svg.text(32, 64, "Every month, every PR", 20, t["text"], weight=700)
    slot = 800 / len(months)
    peak_i = max(range(len(months)), key=lambda i: months[i]["prs"])
    ai_i = next((i for i, m in enumerate(months) if m["month"] == first_ai), -1)
    digits = len(str(months[peak_i]["prs"]))
    labels = {months[i]["month"] for i in fit_labels(range(len(months) - 1, -1, -1), slot, digits, 10.5 * .9, [peak_i, ai_i, len(months) - 1])}
    x_of, idx = bars(svg, t, data, months, (56, 84, 856, 318), 10.5, labels)
    if ai_i >= 0:
        ax, label = 56 + ai_i * slot, f"{data['firstAiDate']} · first Claude commit"
        fits_left = ax - 6 - len(label) * 10.5 * .62 >= 0
        svg.text(ax - 6 if fits_left else ax + 6, 78, label, 10.5, AI, "end" if fits_left else "start")
    jan = [i for i, m in enumerate(months) if m["month"].endswith("-01")][::-1]
    for i in fit_labels(jan, slot, 6, 10, [len(months) - 1, ai_i]):
        svg.text(x_of(i), 336, month_label(months[i]["month"]), 10, AI if i == ai_i else t["muted"], "middle")
    svg.add("rect", x="32", y="369", width="10", height="10", rx="2", fill=t["pre"])
    svg.text(48, 378, "Pre-AI", 11, t["muted"])
    svg.add("rect", x="102", y="369", width="10", height="10", rx="2", fill="url(#hot)")
    svg.text(118, 378, "Post-AI, colored by median lines added", 11, t["muted"])
    svg.text(352, 378, f"- - - pre-AI baseline: {base} PRs/mo", 11, t["muted"])
    svg.text(848, 378, "Click for the full report →", 11, AI, "end")
    return svg.render()


def compact(data, t):
    """Phone card: a big multiplier and the last 18 months, with text ≥ 22 units so it reads at 308 px wide."""
    first_ai = data["firstAiDate"][:7]
    months = data["monthly"][-18:]
    base, post = data["phases"]["baseline"]["prsPerMonth"], data["phases"]["post"]["prsPerMonth"]
    x = data["multiplier"]["prsPerMonth"]
    svg = Svg(600, 600, f"Pull requests per month: {x}× since the first Claude commit on {data['firstAiDate']}, "
                        f"from {base} to {post} a month.")
    svg.add("rect", x="1", y="1", width="598", height="598", rx="20", fill=t["bg"], stroke=t["edge"], stroke_width="2")
    svg.text(36, 62, "GITHUB OUTPUT · GREGUEZONO", 22, AI, weight=700, letter_spacing="2")
    svg.text(36, 150, f"{x}×", 84, t["text"], weight=800)
    w = 84 * .6 * len(f"{x}×") + 18
    svg.text(36 + w, 116, "PRs a month since", 24, t["muted"])
    svg.text(36 + w, 148, "my first Claude commit", 24, t["muted"])
    peak = max(months, key=lambda m: m["prs"])["month"]
    labels = {first_ai, peak, months[-1]["month"]}
    x_of, idx = bars(svg, t, data, months, (36, 238, 564, 470), 26, labels, show_axis=False)
    svg.text(36, 200, f"from {base} to {post} PRs/mo · last 18 months", 22, t["muted"])
    for m in (months[0]["month"], first_ai, months[-1]["month"]):
        if m in idx:
            i = idx[m]
            anchor = "start" if i == 0 else "end" if i == len(months) - 1 else "middle"
            xx = 36 if anchor == "start" else 564 if anchor == "end" else x_of(i)
            svg.text(xx, 506, month_label(m), 22, AI if m == first_ai else t["muted"], anchor)
    svg.text(300, 566, "Tap for the full report →", 24, AI, "middle", 600)
    return svg.render()


CARDS = ROOT / "cards"


def write_cards(data, out=CARDS):
    out.mkdir(parents=True, exist_ok=True)
    for name, t in THEMES.items():
        for kind, render in (("wide", wide), ("compact", compact)):
            (out / f"digital-home-{kind}-{name}.svg").write_text(render(data, t))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=CARDS)
    args = parser.parse_args()
    write_cards(report_data(last_complete_month(dt.date.today())), args.out)
    print(args.out)


if __name__ == "__main__":
    main()
