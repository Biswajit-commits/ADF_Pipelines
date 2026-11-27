"""Inline SVG horizontal bar charts for the HTML report (standard library only)."""
from __future__ import annotations

from html import escape

BAR_H = 22
GAP = 6
LABEL_W = 230
VALUE_W = 60
WIDTH = 720
MAX_LABEL = 34


def _truncate(label: str) -> str:
    return label if len(label) <= MAX_LABEL else label[: MAX_LABEL - 3] + "..."


def bar_chart(title: str, data: list[tuple[str, float]], color: str = "#1F4E79",
              value_format: str = "{:,.0f}", max_value: float | None = None) -> str:
    """Horizontal bar chart: labels left, values right, accent-coloured bars, accessible title."""
    title_e = escape(title)
    if not data:
        return f'<p class="muted">{title_e}: no data.</p>'
    peak = max_value if max_value is not None else max(v for _, v in data) or 1
    plot_w = WIDTH - LABEL_W - VALUE_W
    height = len(data) * (BAR_H + GAP) + 34
    desc = "; ".join(f"{label}: {value_format.format(v)}" for label, v in data)
    parts = [f'<figure class="chart"><svg role="img" aria-label="{title_e}. {escape(desc)}" '
             f'viewBox="0 0 {WIDTH} {height}" width="100%" preserveAspectRatio="xMinYMin meet">',
             f"<title>{title_e}</title>",
             f'<text x="0" y="16" class="chart-title" font-weight="600" font-size="14" fill="#333">{title_e}</text>']
    for i, (label, value) in enumerate(data):
        y = 30 + i * (BAR_H + GAP)
        w = max(1.0, plot_w * (value / peak)) if value else 0
        full = escape(str(label))
        parts.append(f'<g><title>{full}: {escape(value_format.format(value))}</title>'
                     f'<text x="{LABEL_W - 8}" y="{y + BAR_H * 0.7:.1f}" text-anchor="end" font-size="12" '
                     f'fill="#333">{escape(_truncate(str(label)))}</text>'
                     f'<rect x="{LABEL_W}" y="{y}" width="{w:.1f}" height="{BAR_H}" fill="{escape(color)}" rx="2"/>'
                     f'<text x="{LABEL_W + w + 6:.1f}" y="{y + BAR_H * 0.7:.1f}" font-size="12" fill="#333">'
                     f"{escape(value_format.format(value))}</text></g>")
    parts.append("</svg></figure>")
    return "".join(parts)
