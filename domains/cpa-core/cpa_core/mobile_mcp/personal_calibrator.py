"""Personal empirical effort & velocity calibrator for domains/cpa-core.

Implements the AI-era calibrated calendar-day model:
    T_days(u, s) = (T_ai_era_hours(s) * gamma_migration(u, s)) / (alpha_u * (H_u / 7))

Ensures realistic schedules based on actual weekly student hours (H_u) and observed
personal completion velocity (EMA alpha_u), never unrealistic LLM full-time guesses.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


def update_personal_velocity_ema(
    current_alpha: float,
    observed_est_to_actual_ratios: Sequence[float],
    *,
    ema_weight: float = 0.30,
) -> float:
    """Update personal velocity factor alpha_u via clipped Exponential Moving Average."""
    alpha = max(0.4, min(2.0, float(current_alpha)))
    for ratio in observed_est_to_actual_ratios:
        clipped = max(0.4, min(2.0, float(ratio)))
        alpha = (1.0 - ema_weight) * alpha + ema_weight * clipped
    return round(alpha, 3)


def migration_discount_from_ppr(ppr_reachability: float) -> float:
    """Map PPR reachability in [0, 1] to migration discount gamma in [0.45, 1.20].

    Higher reachability (strong overlapping prerequisites) -> lower effort multiplier.
    Very low reachability (cold-start cross-domain jump) -> >1.0 ramp-up overhead.
    """
    r = max(0.0, min(1.0, float(ppr_reachability)))
    gamma = 1.20 - 0.75 * (r ** 0.5)
    return round(max(0.45, min(1.20, gamma)), 3)


@dataclass(frozen=True)
class PersonalEffortEstimate:
    target_id: str
    calibration_status: str  # "calibrated" | "insufficient_empirical_data"
    ai_era_tag: str
    sample_count: int
    ai_era_hours_p25: float
    ai_era_hours_p50: float
    ai_era_hours_p75: float
    migration_discount_gamma: float
    weekly_hours_assumed: float
    personal_velocity_alpha: float
    calendar_days_p25: float
    calendar_days_p50: float
    calendar_days_p75: float
    realism_note: str


def calibrate_personal_effort(
    *,
    target_id: str,
    ai_era_hours_p25: float,
    ai_era_hours_p50: float,
    ai_era_hours_p75: float,
    external_sample_count: int,
    cohort_sample_count: int = 0,
    ppr_reachability: float = 0.25,
    weekly_hours: float = 8.0,
    personal_velocity_alpha: float = 1.0,
    ai_era_tag: str = "ai_assisted_2026",
) -> PersonalEffortEstimate:
    """Convert AI-era empirical hours into realistic student calendar days."""
    h_u = max(1.0, min(50.0, float(weekly_hours)))
    alpha = max(0.4, min(2.0, float(personal_velocity_alpha)))
    gamma = migration_discount_from_ppr(ppr_reachability)
    daily_effective_hours = alpha * (h_u / 7.0)

    total_samples = max(0, int(external_sample_count)) + max(0, int(cohort_sample_count))
    status = "calibrated" if total_samples >= 5 and ai_era_hours_p50 > 0 else "insufficient_empirical_data"

    days_p25 = round((ai_era_hours_p25 * gamma) / daily_effective_hours, 1) if ai_era_hours_p25 > 0 else 0.0
    days_p50 = round((ai_era_hours_p50 * gamma) / daily_effective_hours, 1) if ai_era_hours_p50 > 0 else 0.0
    days_p75 = round((ai_era_hours_p75 * gamma) / daily_effective_hours, 1) if ai_era_hours_p75 > 0 else 0.0

    if status == "insufficient_empirical_data":
        note = (
            f"当前实证样本仅 {total_samples} 条（<5），以下天数为粗略参考区间，建议先做 2 小时探路验证后再锁定排期。"
        )
    else:
        note = (
            f"按每周真实可用 {h_u:.1f} 小时、个人速率系数 {alpha:.2f}、迁移折扣 {gamma:.2f} 校准，"
            f"现实完成区间约 {days_p25:.0f}~{days_p75:.0f} 天（中位 {days_p50:.0f} 天）。"
        )

    return PersonalEffortEstimate(
        target_id=target_id,
        calibration_status=status,
        ai_era_tag=ai_era_tag,
        sample_count=total_samples,
        ai_era_hours_p25=round(ai_era_hours_p25, 2),
        ai_era_hours_p50=round(ai_era_hours_p50, 2),
        ai_era_hours_p75=round(ai_era_hours_p75, 2),
        migration_discount_gamma=gamma,
        weekly_hours_assumed=round(h_u, 1),
        personal_velocity_alpha=round(alpha, 3),
        calendar_days_p25=days_p25,
        calendar_days_p50=days_p50,
        calendar_days_p75=days_p75,
        realism_note=note,
    )
