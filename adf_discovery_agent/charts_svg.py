"""Inline SVG horizontal bar charts for the HTML report (no external resources).

Purpose
    Draws simple horizontal bar charts as SVG markup generated in Python, so the HTML
    report needs no charting library, no CDN and no network access.

Chart layout
    Category labels on the left, accent-coloured bars in the middle, values on the right.
    The height grows with the number of bars. Long labels are shortened with "..." and
    shown in full in each bar's tooltip.

Accessibility
    Every chart has a caption, an SVG <title> and an aria-label that lists all values.
"""

from __future__ import annotations

from html import escape


def _trunc(label: str, n: int = 28) -> str:
    """Truncate a label to n characters with '...' so it fits in the label column."""
    return label if len(label) <= n else label[: n - 3] + "..."


def bar_chart(title: str, items: list[tuple[str, float]], color: str = "#1F4E79", suffix: str = "",
              label_chars: int = 28) -> str:
    """Return an inline SVG horizontal bar chart with labels left and values right.

    Args:
        title: Chart caption, also used for the accessible description.
        items: (label, value) pairs in display order.
        color: Bar colour (the report accent colour).
        suffix: Text appended to values, for example "%".
        label_chars: Maximum label length before truncation.

    Returns:
        An HTML <figure> containing the SVG, or a short "no data" paragraph when items is empty.
        All labels are HTML-escaped, because they come from ADF data.
    """
    if not items:
        return f'<p class="muted">{escape(title)}: no data.</p>'

    # Fixed geometry in SVG units; the label column width depends on the label length.
    bar_h, gap, left, width, right = 18, 6, 8 * min(label_chars, 40) + 10, 360, 70
    height = len(items) * (bar_h + gap) + 10
    total_w = left + width + right

    # Bars are scaled to the largest value; "or 1" avoids division by zero when all values are 0.
    vmax = max(v for _, v in items) or 1
    desc = "; ".join(f"{k}: {v}{suffix}" for k, v in items)

    # No xmlns attribute: inline SVG in HTML5 does not need it, and the report must not
    # contain any http:// reference.
    parts = [f'<figure class="chart"><figcaption>{escape(title)}</figcaption>'
             f'<svg role="img" aria-label="{escape(title + ". " + desc)}" viewBox="0 0 {total_w} {height}" '
             f'width="100%" style="max-width:{total_w}px">',
             f"<title>{escape(title)}</title>"]
    for i, (label, value) in enumerate(items):
        y = 5 + i * (bar_h + gap)

        # A minimum width keeps zero-value bars visible.
        w = max(1.0, width * value / vmax)
        shown = f"{value:,.1f}" if isinstance(value, float) else f"{value:,}"
        parts.append(
            f'<g><title>{escape(str(label))}: {escape(shown)}{escape(suffix)}</title>'
            f'<text x="{left - 6}" y="{y + 13}" text-anchor="end" font-size="12" fill="#333">'
            f"{escape(_trunc(str(label), label_chars))}</text>"
            f'<rect x="{left}" y="{y}" width="{w:.1f}" height="{bar_h}" fill="{escape(color)}" rx="2"></rect>'
            f'<text x="{left + w + 5:.1f}" y="{y + 13}" font-size="12" fill="#333">{escape(shown)}{escape(suffix)}'
            "</text></g>")
    parts.append("</svg></figure>")
    return "".join(parts)
