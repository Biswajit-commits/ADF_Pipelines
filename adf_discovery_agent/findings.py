"""Rule-based key findings generated from the shared metrics (Section 7.8).

findings.py writes the "Key findings" sentences for the report. 

It applies fixed rules to the shared Metrics object and returns up to six plain-English sentences.

"""

from __future__ import annotations

from .metrics import Metrics

REASON_TEXT = {"onprem_source": "on-prem sources", "deep_nesting": "deeply nested containers",
               "many_activities": "a large number of activities"}
MAX_FINDINGS = 6


def _reason(r: str) -> str:
    """Plain-language text for a complexity reason."""
    if r.startswith("complex_activity:"):
        return f"{r.split(':', 1)[1]} activities"
    return REASON_TEXT.get(r, r)


def _whole(p: float) -> str:
    """Percentage as a whole number."""
    return f"{round(p):,}%"


def _plural(n: int, one: str, many: str) -> str:
    """Pick singular or plural wording."""
    return one if n == 1 else many


def key_findings(m: Metrics) -> list[str]:
    """Return up to six factual sentences, in the fixed rule order."""
    out = [
        f"The factory contains {m.pipeline_count:,} pipelines and {m.activity_count:,} activities, which reduce "
        f"to {m.distinct_fingerprints:,} distinct structural patterns.",
        f"The {min(10, m.distinct_fingerprints):,} most common patterns cover {_whole(m.top10_coverage)} of "
        "pipelines, which indicates "
        + ("strong" if m.top10_coverage >= 50 else "limited")
        + " potential for pattern-based automated conversion.",
    ]
    n = len(m.onprem_pipelines)
    if n:
        out.append(f"{n:,} {_plural(n, 'pipeline', 'pipelines')} ({_whole(m.onprem_pct)}) read from on-premises "
                   "sources through a self-hosted integration runtime; these require an ingestion approach before "
                   "conversion.")
    n = len(m.possibly_unused)
    if n:
        out.append(f"{n:,} {_plural(n, 'pipeline is', 'pipelines are')} neither triggered nor called by other "
                   "pipelines and may be unused; confirming these could reduce migration scope.")
    high = next((c for c in m.complexity if c[0] == "High"), ("High", 0, 0.0))
    if high[1]:
        reasons = [_reason(r) for r, _ in m.high_reasons[:2]]
        out.append(f"{high[1]:,} {_plural(high[1], 'pipeline', 'pipelines')} ({_whole(high[2])}) "
                   f"{_plural(high[1], 'is', 'are')} rated High complexity, mainly due to "
                   + " and ".join(reasons) + ".")
    s, e = len(m.stopped_triggers), len(m.event_triggers)
    if s or e:
        out.append(f"{s:,} {_plural(s, 'trigger is', 'triggers are')} stopped in ADF and {e:,} "
                   f"{_plural(e, 'is', 'are')} event-based; both need confirmation of the intended schedule in "
                   "the target.")
    if m.warnings_total:
        top = m.warnings_by_type[0][0]
        out.append(f"The scan raised {m.warnings_total:,} {_plural(m.warnings_total, 'warning', 'warnings')}, "
                   f"mostly related to {top} objects; see the Warnings section.")
    return out[:MAX_FINDINGS]
