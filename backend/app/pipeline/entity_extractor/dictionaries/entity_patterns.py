"""Compatibility import for the canonical document intelligence entity_patterns module."""

import sys

from cpa_core.domains.document_intelligence.extraction import entity_patterns as _implementation

sys.modules[__name__] = _implementation
