"""AI-era empirical effort & transition baseline calibrator (L2 processor).

Computes P25/P50/P75 effort hours from collected external samples (weekend_buildable repos,
real community transition logs, interview prep records) rather than LLM guesswork.
Enforces honest `insufficient_empirical_data` status when sample_count < 5.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


def _percentile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


@dataclass(frozen=True)
class ExternalEffortBaseline:
    target_id: str
    ai_era_tag: str
    calibration_status: str  # "calibrated" | "insufficient_empirical_data"
    sample_count: int
    ai_era_hours_p25: float
    ai_era_hours_p50: float
    ai_era_hours_p75: float
    provenance: list[str]


def compute_external_effort_baseline(
    target_id: str,
    sample_hours: Sequence[float],
    *,
    ai_era_tag: str = "ai_assisted_2026",
    min_samples: int = 5,
    provenance: Sequence[str] = (),
) -> ExternalEffortBaseline:
    """Aggregate empirical external effort samples into robust P25/P50/P75 hours."""
    clean = sorted(float(h) for h in sample_hours if h is not None and float(h) > 0.0)
    count = len(clean)
    if count == 0:
        return ExternalEffortBaseline(
            target_id=target_id,
            ai_era_tag=ai_era_tag,
            calibration_status="insufficient_empirical_data",
            sample_count=0,
            ai_era_hours_p25=0.0,
            ai_era_hours_p50=0.0,
            ai_era_hours_p75=0.0,
            provenance=list(provenance),
        )

    p25 = round(_percentile(clean, 0.25), 2)
    p50 = round(_percentile(clean, 0.50), 2)
    p75 = round(_percentile(clean, 0.75), 2)
    status = "calibrated" if count >= min_samples else "insufficient_empirical_data"

    return ExternalEffortBaseline(
        target_id=target_id,
        ai_era_tag=ai_era_tag,
        calibration_status=status,
        sample_count=count,
        ai_era_hours_p25=p25,
        ai_era_hours_p50=p50,
        ai_era_hours_p75=p75,
        provenance=list(provenance),
    )
