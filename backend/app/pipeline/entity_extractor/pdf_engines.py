"""Compatibility import for the canonical document intelligence pdf_engines module."""

import sys

from cpa_core.domains.document_intelligence.parsing import pdf_engines as _implementation

sys.modules[__name__] = _implementation
