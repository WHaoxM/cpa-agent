"""Compatibility import for the canonical document intelligence skill_extractor module."""

import sys

from cpa_core.domains.document_intelligence.extraction import skill_extractor as _implementation

sys.modules[__name__] = _implementation
