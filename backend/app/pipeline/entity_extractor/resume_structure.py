"""Existing resume structure imports with explicit host dependencies."""

from config.loader import get_rules_config
from config.prompt_loader import load_prompt
from cpa_core.domains.document_intelligence.extraction import resume_structure as _impl
from cpa_core.domains.document_intelligence.extraction.resume_structure import (
    CHARS_CHUNK,
    CHARS_CHUNK_OVERLAP,
    STRUCTURE_OUTPUT_TOKENS,
    SemanticFact,
    _canonical_response_format,
    _chunk_text,
    _normalize_profile,
    _parse_json,
    confirmed_semantic_fact,
    structure_windows,
    validate_structure_truth,
)


def _scoring_tables():
    return get_rules_config().scoring_tables


def _link_mentions(*args):
    from ...services.resume_entity_linking import link_resume_mentions

    return link_resume_mentions(*args)


def _mention_extractor():
    from .llm_skill_extractor import LLMSkillExtractor

    return LLMSkillExtractor()


def _runtime():
    return _impl.StructureRuntime(load_prompt, _scoring_tables, _link_mentions, _mention_extractor)


def _ground_semantic_facts(profile, data, text):
    return _impl._ground_semantic_facts(profile, data, text, _scoring_tables)


def _semantic_fact_instruction():
    return _impl._semantic_fact_instruction(_scoring_tables)


def _merge_grounded_facts(profile, partials, text):
    return _impl._merge_grounded_facts(profile, partials, text, _scoring_tables)


def extract_canonical_profile(llm_client, raw_text: str, *, link_entities: bool = True):
    return _impl.extract_canonical_profile(llm_client, raw_text, runtime=_runtime(), link_entities=link_entities)


def link_profile_entities(profile, llm_client, raw_text):
    return _impl.link_profile_entities(profile, llm_client, raw_text, runtime=_runtime())
