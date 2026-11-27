"""Rule-based key findings generated from the shared metrics (Section 7.8)."""
from __future__ import annotations

from .metrics import Metrics, fmt_int, reason_text

MAX_FINDINGS = 6


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def key_findings(m: Metrics) -> list[str]:
    """Up to six neutral, factual sentences, in the fixed rule order."""
    out: list[str] = []
    n_pl = m.totals.get("pipelines", 0)
    n_act = m.totals.get("activities_total", 0)
    out.append(f"The factory contains {fmt_int(n_pl)} {_plural(n_pl, 'pipeline', 'pipelines')} and "
               f"{fmt_int(n_act)} {_plural(n_act, 'activity', 'activities')}, which reduce to "
               f"{fmt_int(m.distinct_fingerprints)} distinct structural "
               f"{_plural(m.distinct_fingerprints, 'pattern', 'patterns')}.")
    top = min(10, m.distinct_fingerprints)
    if m.top10_coverage >= 60:
        tail = "which indicates strong potential for pattern-based automated conversion"
    elif m.top10_coverage >= 30:
        tail = "which indicates moderate potential for pattern-based automated conversion"
    else:
        tail = "which indicates that many pipelines have individual structures"
    out.append(f"The {top} most common {_plural(top, 'pattern covers', 'patterns cover')} "
               f"{m.top10_coverage}% of pipelines, {tail}.")
    onprem = len(m.onprem_pipelines)
    if onprem:
        out.append(f"{fmt_int(onprem)} {_plural(onprem, 'pipeline', 'pipelines')} ({m.onprem_pct}%) read from "
                   "on-premises sources through a self-hosted integration runtime; these require an ingestion "
                   "approach before conversion.")
    unused = len(m.possibly_unused)
    if unused:
        out.append(f"{fmt_int(unused)} {_plural(unused, 'pipeline is', 'pipelines are')} neither triggered nor "
                   "called by other pipelines and may be unused; confirming these could reduce migration scope.")
    high = m.complexity.get("High", 0)
    if high:
        reasons = [reason_text(r) for r, _ in m.high_reasons[:2]]
        why = f", mainly due to {' and '.join(reasons)}" if reasons else ""
        out.append(f"{fmt_int(high)} {_plural(high, 'pipeline', 'pipelines')} ({m.complexity_pct['High']}%) "
                   f"{_plural(high, 'is', 'are')} rated High complexity{why}.")
    stopped, events = len(m.stopped_triggers), len(m.event_triggers)
    if stopped or events:
        parts = []
        if stopped:
            parts.append(f"{fmt_int(stopped)} {_plural(stopped, 'trigger is', 'triggers are')} stopped in ADF")
        if events:
            parts.append(f"{fmt_int(events)} {_plural(events, 'is', 'are')} event-based" if stopped
                         else f"{fmt_int(events)} {_plural(events, 'trigger is', 'triggers are')} event-based")
        both = "both need" if stopped and events else ("these need" if stopped + events > 1 else "this needs")
        out.append(f"{' and '.join(parts)}; {both} confirmation of the intended schedule in the target.")
    if m.warnings_total:
        kind = m.warnings_by_kind[0][0] if m.warnings_by_kind else "other issues"
        out.append(f"The scan raised {fmt_int(m.warnings_total)} {_plural(m.warnings_total, 'warning', 'warnings')}, "
                   f"mostly {kind}; see the Warnings section.")
    return out[:MAX_FINDINGS]
