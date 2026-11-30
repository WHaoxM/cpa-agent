"""Compatibility import for the canonical document intelligence docx_text module."""

import sys

from cpa_core.domains.document_intelligence.parsing import docx_text as _implementation

sys.modules[__name__] = _implementation
