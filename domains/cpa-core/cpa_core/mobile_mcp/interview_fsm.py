"""Adaptive Interview Finite State Machine (FSM) for domains/cpa-core.

Enforces structured depth probing (max 2 pressure follow-ups), scaffolded hints after 2 stalls
to protect student confidence, and settlement into weaknesses & personal velocity updates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

InterviewState = Literal[
    "S0_CALIBRATE",
    "S1_DIAGNOSE",
    "S2_PRESSURE_FOLLOWUP",
    "S2_SCAFFOLD_HINT",
    "S3_SETTLE",
]
AnswerQuality = Literal["solid_experience", "rote_memorization", "logical_gap", "stalled"]


@dataclass
class InterviewSessionState:
    topic: str
    difficulty_level: int = 2  # 1..5
    state: InterviewState = "S0_CALIBRATE"
    followup_depth: int = 0
    consecutive_stalls: int = 0
    questions_asked: int = 0
    weaknesses: list[str] = field(default_factory=list)
    strengths: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class InterviewTransition:
    next_state: InterviewState
    action_directive: str
    difficulty_level: int
    settled: bool = False


class AdaptiveInterviewFSM:
    """Deterministic interview state machine; LLM only fills the question/hint prose within state bounds."""

    def __init__(self, *, max_followup_depth: int = 2, max_questions: int = 5) -> None:
        self._max_followup_depth = max_followup_depth
        self._max_questions = max_questions

    def step(
        self,
        session: InterviewSessionState,
        *,
        quality: AnswerQuality,
        concept_tag: str,
    ) -> InterviewTransition:
        session.questions_asked += 1

        if quality == "solid_experience":
            session.strengths.append(concept_tag)
            session.consecutive_stalls = 0
            session.followup_depth = 0
            session.difficulty_level = min(5, session.difficulty_level + 1)
            if session.questions_asked >= self._max_questions:
                session.state = "S3_SETTLE"
                return InterviewTransition("S3_SETTLE", "完成本轮模拟面试，输出复盘与下步训练计划。", session.difficulty_level, settled=True)
            session.state = "S1_DIAGNOSE"
            return InterviewTransition(
                "S1_DIAGNOSE",
                f"回答扎实，提升难度至 L{session.difficulty_level} 并切入下一个核心考点。",
                session.difficulty_level,
            )

        if quality in {"rote_memorization", "logical_gap"}:
            session.consecutive_stalls = 0
            if session.followup_depth < self._max_followup_depth:
                session.followup_depth += 1
                session.state = "S2_PRESSURE_FOLLOWUP"
                return InterviewTransition(
                    "S2_PRESSURE_FOLLOWUP",
                    f"第 {session.followup_depth} 轮深挖追问「{concept_tag}」的工程边界、故障权衡或真实项目细节。",
                    session.difficulty_level,
                )
            session.weaknesses.append(f"{concept_tag}:{quality}")
            session.followup_depth = 0
            if session.questions_asked >= self._max_questions:
                session.state = "S3_SETTLE"
                return InterviewTransition("S3_SETTLE", "已定位薄弱点，进入复盘结算并写入个人图谱。", session.difficulty_level, settled=True)
            session.state = "S1_DIAGNOSE"
            return InterviewTransition("S1_DIAGNOSE", f"记录「{concept_tag}」为薄弱点，切换下一考点。", session.difficulty_level)

        # quality == "stalled"
        session.consecutive_stalls += 1
        session.weaknesses.append(f"{concept_tag}:stalled")
        if session.consecutive_stalls >= 2:
            session.consecutive_stalls = 0
            session.followup_depth = 0
            session.difficulty_level = max(1, session.difficulty_level - 1)
            session.state = "S2_SCAFFOLD_HINT"
            return InterviewTransition(
                "S2_SCAFFOLD_HINT",
                f"连续卡壳触发止损引导：给出「{concept_tag}」的最小思路提示并降至 L{session.difficulty_level} 重建掌控感。",
                session.difficulty_level,
            )

        session.state = "S2_SCAFFOLD_HINT"
        return InterviewTransition(
            "S2_SCAFFOLD_HINT",
            f"给出「{concept_tag}」的 1 条拆解提示，引导候选人自主补全思路。",
            session.difficulty_level,
        )
