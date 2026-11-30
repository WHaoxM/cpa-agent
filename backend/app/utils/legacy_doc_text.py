"""Compatibility import for the canonical document intelligence legacy_doc_text module."""

import sys

from cpa_core.domains.document_intelligence.parsing import legacy_doc_text as _implementation

sys.modules[__name__] = _implementation
