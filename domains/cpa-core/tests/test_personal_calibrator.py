"""Tests for personal empirical time budget calibration in domains/cpa-core."""

from __future__ import annotations

from cpa_core.mobile_mcp.personal_calibrator import (
    calibrate_personal_effort,
    migration_discount_from_ppr,
    update_personal_velocity_ema,
)


def test_personal_calibrator_reflects_real_weekly_hours_and_velocity() -> None:
    # A 16h AI-assisted project at 8h/week with moderate reachability should take ~2 weeks, NOT 2 days
    est = calibrate_personal_effort(
        target_id="project:rag_eval_demo",
        ai_era_hours_p25=12.0,
        ai_era_hours_p50=16.0,
        ai_era_hours_p75=22.0,
        external_sample_count=12,
        ppr_reachability=0.36,
        weekly_hours=8.0,
        personal_velocity_alpha=0.85,
    )
    assert est.calibration_status == "calibrated"
    assert 10.0 <= est.calendar_days_p50 <= 18.0
    assert est.calendar_days_p25 < est.calendar_days_p50 < est.calendar_days_p75

    # Higher PPR reachability reduces effort multiplier
    assert migration_discount_from_ppr(0.8) < migration_discount_from_ppr(0.05)


def test_personal_calibrator_ema_and_insufficient_data_honesty() -> None:
    # Slower actual completion (est/actual = 0.6) lowers alpha smoothly
    alpha = update_personal_velocity_ema(1.0, [0.6, 0.7])
    assert 0.75 < alpha < 0.95

    low = calibrate_personal_effort(
        target_id="skill:quantum_ml",
        ai_era_hours_p25=20.0,
        ai_era_hours_p50=30.0,
        ai_era_hours_p75=45.0,
        external_sample_count=2,
        cohort_sample_count=1,
        weekly_hours=6.0,
    )
    assert low.calibration_status == "insufficient_empirical_data"
    assert "3 条" in low.realism_note
