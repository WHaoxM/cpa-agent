"""Silver fact extractor: deterministic rule extractor (zero-key) + optional LLM mode."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone

from contracts.config import IntelConfig
from contracts.facts import JobPosting, LearningProject, MarketSignal
from contracts.source import RawDocument, SourceType
from processors.normalizer import TaxonomyNormalizer

# Salary patterns: "20-35k", "25K-40K·16薪", "30k~50k", "$150,000 - $200,000"
_CN_SALARY_RE = re.compile(r"(\d{1,3})\s*[kK]\s*[-~至到]\s*(\d{1,3})\s*[kK]")
_USD_SALARY_RE = re.compile(r"\$\s*(\d{2,3}),?000\s*[-~to]+\s*\$?\s*(\d{2,3}),?000", re.IGNORECASE)

_POSITIVE_HINTS = ("扩招", "hc多", "涨薪", "急招", "高薪", "机会多", "爆发", "增长", "hiring", "growing", "raise")
_NEGATIVE_HINTS = ("裁员", "冻hc", "卷", "内卷", "降薪", "难找", "寒冬", "layoff", "freeze", "hard")


class FactExtractor:
    def __init__(self, config: IntelConfig, normalizer: TaxonomyNormalizer) -> None:
        self.config = config
        self.normalizer = normalizer
        self.llm_enabled = bool(config.extract_base_url and config.extract_api_key)

    def extract_job(self, doc: RawDocument) -> JobPosting:
        payload = doc.raw_payload or {}
        title = doc.title or str(payload.get("title") or "Untitled Position")
        company = str(payload.get("company") or "").strip()
        location_text = f"{payload.get('location', '')} {title} {doc.raw_text[:200]}"
        role_text = f"{title} {payload.get('keyword', '')} {payload.get('category', '')} {payload.get('department', '')}"

        region = self.normalizer.normalize_region(location_text)
        role = self.normalizer.normalize_role(role_text)

        explicit_tags = [str(t) for t in (payload.get("tags") or [])]
        norm_skills = self.normalizer.normalize_skills(
            text=doc.raw_text,
            explicit_terms=explicit_tags,
            source_name=doc.source_name,
        )

        sal_min, sal_max, currency = self._extract_salary(
            doc.raw_text + " " + str(payload.get("salary") or ""),
            explicit_min=payload.get("salary_min_k"),
            explicit_max=payload.get("salary_max_k"),
        )
        published_at = doc.published_at or doc.fetched_at
        now = datetime.now(timezone.utc)
        expires_at = published_at + timedelta(days=self.config.job_expiry_days)
        status = "expired" if expires_at < now else "active"

        job_key = f"{doc.source_name}|{company}|{title}|{doc.url}"
        job_id = "job_" + hashlib.sha256(job_key.encode("utf-8")).hexdigest()[:16]

        return JobPosting(
            job_id=job_id,
            doc_id=doc.doc_id,
            title=title,
            company=company,
            role_family_id=role.entity_id,
            role_family_name=role.canonical_name,
            region_id=region.entity_id,
            region_name=region.canonical_name,
            salary_min_k=sal_min,
            salary_max_k=sal_max,
            salary_currency=currency,
            stage_tags=_extract_stage_tags(f"{title} {doc.raw_text[:400]}"),
            skill_ids=norm_skills.matched_ids,
            skill_names=norm_skills.matched_names,
            raw_skills=norm_skills.unmatched_terms,
            summary=doc.raw_text[:360].replace("\n", " ").strip(),
            source_name=doc.source_name,
            source_url=doc.url,
            extractor="rule",
            published_at=published_at,
            last_seen_at=now,
            expires_at=expires_at,
            status=status,
        )

    def extract_signal(self, doc: RawDocument) -> MarketSignal:
        payload = doc.raw_payload or {}
        region_hint = str(payload.get("region_hint") or payload.get("default_region") or "")
        role_hint = str(payload.get("role_hint") or "")
        combined = f"{doc.title} {doc.raw_text}"

        region = self.normalizer.normalize_region(f"{region_hint} {combined[:300]}")
        role = self.normalizer.normalize_role(f"{role_hint} {doc.title}", default_id="")
        role_id = role.entity_id if role.entity_id else None

        norm_skills = self.normalizer.normalize_skills(
            text=combined,
            source_name=doc.source_name,
        )

        sentiment = _classify_sentiment(combined)
        signal_id = "sig_" + hashlib.sha256(f"{doc.doc_id}|{doc.url}".encode("utf-8")).hexdigest()[:16]
        return MarketSignal(
            signal_id=signal_id,
            doc_id=doc.doc_id,
            region_id=region.entity_id,
            region_name=region.canonical_name,
            role_family_id=role_id,
            topic=doc.title[:120] or "市场动态",
            sentiment=sentiment,
            summary=doc.raw_text[:360].replace("\n", " ").strip(),
            skill_ids=norm_skills.matched_ids,
            confidence=0.72,
            source_name=doc.source_name,
            source_url=doc.url,
            extractor="rule",
            published_at=doc.published_at or doc.fetched_at,
        )

    def extract_project(self, doc: RawDocument) -> LearningProject:
        payload = doc.raw_payload or {}
        full_name = str(payload.get("full_name") or doc.title)
        desc = str(payload.get("description") or "").strip()
        language = str(payload.get("language") or "").strip()
        stars = int(payload.get("stars") or 0)
        topics = [str(t) for t in (payload.get("topics") or [])]

        explicit_terms = list(topics)
        if language:
            explicit_terms.append(language)

        norm_skills = self.normalizer.normalize_skills(
            text=f"{full_name} {desc}",
            explicit_terms=explicit_terms,
            source_name=doc.source_name,
        )

        combined_proj = f"{full_name} {desc} {' '.join(topics)}"
        difficulty, est_hours = _estimate_project_difficulty(combined_proj, stars)
        anti_template_score = _score_anti_template(combined_proj)
        project_id = "proj_" + hashlib.sha256(doc.url.encode("utf-8")).hexdigest()[:16]
        return LearningProject(
            project_id=project_id,
            doc_id=doc.doc_id,
            repo_url=doc.url,
            name=full_name,
            description=desc[:400],
            language=language,
            stars=stars,
            difficulty=difficulty,
            est_hours=est_hours,
            anti_template_score=anti_template_score,
            weekend_buildable=(est_hours <= 20),
            skill_ids=norm_skills.matched_ids,
            skill_names=norm_skills.matched_names,
            topics=topics[:12],
            source_name=doc.source_name or SourceType.GITHUB_PROJECT.value,
            updated_at=doc.published_at or doc.fetched_at,
        )

    def _extract_salary(
        self,
        text: str,
        *,
        explicit_min: float | None = None,
        explicit_max: float | None = None,
    ) -> tuple[float | None, float | None, str]:
        if explicit_min is not None or explicit_max is not None:
            return explicit_min, explicit_max, "CNY"
        cn = _CN_SALARY_RE.search(text)
        if cn:
            lo, hi = float(cn.group(1)), float(cn.group(2))
            if 3 <= lo <= 200 and lo <= hi <= 300:
                return lo, hi, "CNY"
        usd = _USD_SALARY_RE.search(text)
        if usd:
            # Convert annual USD k to approximate monthly CNY k (~7.2 / 12 = 0.6)
            lo = round(float(usd.group(1)) * 0.6, 1)
            hi = round(float(usd.group(2)) * 0.6, 1)
            return lo, hi, "USD_EQ_CNY"
        return None, None, "CNY"


def _classify_sentiment(text: str) -> str:
    low = text.lower()
    pos = sum(1 for w in _POSITIVE_HINTS if w in low)
    neg = sum(1 for w in _NEGATIVE_HINTS if w in low)
    if pos > neg:
        return "positive"
    if neg > pos:
        return "negative"
    return "neutral"


def _extract_stage_tags(text: str) -> list[str]:
    low = text.lower()
    tags: list[str] = []
    if any(w in low for w in ("实习", "intern", "暑期实习", "日常实习")):
        tags.append("intern")
    if any(w in low for w in ("校招", "应届", "秋招", "春招", "new grad", "graduate", "2026届", "2027届")):
        tags.append("campus_grad")
    if not tags or any(w in low for w in ("社招", "senior", "staff", "资深", "3年以上", "5年以上")):
        if "experienced" not in tags:
            tags.append("experienced")
    return tags


def _score_anti_template(text: str) -> float:
    low = text.lower()
    template_penalties = (
        "ruoyi", "admin-template", "vue-admin", "crud-demo", "mall-admin",
        "后台管理模板", "商城管理系统", "图书管理系统", "学生管理系统",
    )
    hits = sum(1 for kw in template_penalties if kw in low)
    if hits == 0:
        return 1.0
    return max(0.15, round(1.0 - 0.45 * hits, 2))


def _estimate_project_difficulty(text: str, stars: int) -> tuple[str, int]:
    low = text.lower()
    if any(w in low for w in ("tutorial", "starter", "beginner", "101", "learn", "入门")):
        return "beginner", 8
    if any(w in low for w in ("distributed", "production", "kernel", "compiler", "cluster", "分布式")):
        return "advanced", 32
    if stars >= 5000:
        return "intermediate", 20
    return "intermediate", 16
