"""Candlestick charts with swing points, as plain SVG in one HTML page (no plotting library).

For the owner to check that the harness reads a chart the way a trader would (T26 step 1).
"""

from __future__ import annotations

import html

import pandas as pd

from trademind.services.patterns.levels import Level
from trademind.services.patterns.swings import Pivot

W, H, PAD_L, PAD_R, PAD_T, PAD_B = 1100, 420, 60, 20, 20, 30

CSS = """:root { --bg:#fff; --fg:#1b1f24; --muted:#6b7280; --grid:#e5e7eb;
  --up:#1a7f37; --dn:#cf222e; --zz:#0969da; }
@media (prefers-color-scheme: dark) { :root { --bg:#0d1117; --fg:#e6edf3; --muted:#8b949e; --grid:#21262d;
  --up:#3fb950; --dn:#f85149; --zz:#58a6ff; } }
body { background:var(--bg); color:var(--fg); font:14px system-ui, sans-serif; margin:16px; }
.g { stroke:var(--grid); } .ax { fill:var(--muted); font-size:11px; }
.t { fill:var(--fg); font-weight:600; }
.up { stroke:var(--up); fill:var(--up); } .dn { stroke:var(--dn); fill:var(--dn); }
.zz { fill:none; stroke:var(--zz); stroke-width:1.6; } .ph { fill:var(--dn); } .pl { fill:var(--up); }
.lab { fill:var(--fg); font-size:11px; font-weight:600; } section { margin-bottom:28px; }
table { border-collapse:collapse; }
td, th { padding:4px 10px; border-bottom:1px solid var(--grid); text-align:left; }
.lv2 { stroke:var(--muted); stroke-dasharray:4 4; stroke-width:1; }
.lv3 { stroke:#bf8700; stroke-dasharray:6 3; stroke-width:1.8; } .lvl { fill:#bf8700; font-size:11px; }
"""


def chart_svg(daily: pd.DataFrame, pivots: list[Pivot], title: str, levels: list[Level] | None = None) -> str:
    """One chart: candles, the zigzag through the pivots, pivot markers with HH/HL/LH/LL labels, and
    support and resistance levels (dashed, from their first touch to the right edge, with touches)."""
    n = len(daily)
    o, h, lo, c = (daily[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    top, bot = float(h.max()), float(lo.min())
    span = (top - bot) or 1.0
    step = (W - PAD_L - PAD_R) / max(n, 1)

    def x(i: float) -> float:
        return PAD_L + (i + 0.5) * step

    def y(p: float) -> float:
        return PAD_T + (top - p) / span * (H - PAD_T - PAD_B)

    out = [
        f'<svg viewBox="0 0 {W} {H}" width="100%" role="img" aria-label="{html.escape(title)}">',
        f'<text x="{PAD_L}" y="14" class="t">{html.escape(title)}</text>',
    ]
    for k in range(5):  # price grid
        p = bot + span * k / 4
        out.append(
            f'<line x1="{PAD_L}" x2="{W - PAD_R}" y1="{y(p):.1f}" y2="{y(p):.1f}" class="g"/>'
            f'<text x="{PAD_L - 6}" y="{y(p) + 4:.1f}" class="ax" text-anchor="end">{p:,.0f}</text>'
        )
    dates = pd.to_datetime(daily["ts"]).reset_index(drop=True)
    for k in range(0, n, max(1, n // 8)):  # date axis
        out.append(
            f'<text x="{x(k):.1f}" y="{H - 8}" class="ax" text-anchor="middle">'
            f"{dates[k].strftime('%Y-%m-%d')}</text>"
        )
    bw = max(1.0, step * 0.6)
    for i in range(n):
        cls = "up" if c[i] >= o[i] else "dn"
        yb, yt = sorted((y(o[i]), y(c[i])))
        out.append(
            f'<line x1="{x(i):.1f}" x2="{x(i):.1f}" y1="{y(h[i]):.1f}" y2="{y(lo[i]):.1f}" class="{cls}"/>'
            f'<rect x="{x(i) - bw / 2:.1f}" y="{yb:.1f}" width="{bw:.1f}" height="{max(yt - yb, 0.8):.1f}" '
            f'class="{cls}"/>'
        )
    for lv in levels or []:
        x0, yl = x(max(lv.first, 0)), y(lv.price)
        cls = "lv3" if lv.strength >= 3 else "lv2"
        out.append(
            f'<line x1="{x0:.1f}" x2="{W - PAD_R:.1f}" y1="{yl:.1f}" y2="{yl:.1f}" class="{cls}"/>'
            f'<text x="{W - PAD_R - 2:.1f}" y="{yl - 3:.1f}" class="lvl" text-anchor="end">'
            f"{lv.strength}x {lv.price:,.0f}</text>"
        )
    if pivots:
        pts = " ".join(f"{x(p.i):.1f},{y(p.price):.1f}" for p in pivots)
        out.append(f'<polyline points="{pts}" class="zz"/>')
    for p in pivots:
        px, py = x(p.i), y(p.price)
        hi = p.kind == "H"
        dy = -10 if hi else 18
        out.append(
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.5" class="{"ph" if hi else "pl"}"/>'
            f'<text x="{px:.1f}" y="{py + dy:.1f}" class="lab" text-anchor="middle">'
            f"{p.label or p.kind}</text>"
        )
    out.append("</svg>")
    return "\n".join(out)


def page(title: str, charts: list[str], note: str) -> str:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{html.escape(title)}</title>
<style>
{CSS}</style></head><body><h1>{html.escape(title)}</h1><p>{html.escape(note)}</p>
{"".join(f"<section>{c}</section>" for c in charts)}
</body></html>"""
