"""Compatibility import for the canonical document intelligence pdf_sidecar module."""

import sys

from cpa_core.domains.document_intelligence.parsing import pdf_sidecar as _implementation

sys.modules[__name__] = _implementation
