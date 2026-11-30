"""Compatibility constructors for evidence-backed skill extraction."""

from typing import Dict, List

from config.prompt_loader import load_prompt
from cpa_core.domains.document_intelligence.extraction.llm_skill_extractor import (
    LLMSkillExtractor as _DocumentSkillExtractor,
    SkillCandidate,
    SkillExtraction,
    SkillExtractionError,
    SkillMention,
    SkillMentions,
    SkillRelation,
)


def _default_llm_client():
    from ...utils.llm_client import get_llm_client

    return get_llm_client()


class LLMSkillExtractor(_DocumentSkillExtractor):
    def __init__(self, use_normalizer: bool = True):
        super().__init__(use_normalizer, prompt_loader=load_prompt, client_factory=_default_llm_client)


def extract_skills(text: str, use_llm: bool = True) -> List[Dict]:
    return LLMSkillExtractor().extract(text, use_llm=use_llm)


def extract_skills_with_relations(text: str, use_llm: bool = True) -> Dict:
    return LLMSkillExtractor().extract_document(text, use_llm=use_llm)
