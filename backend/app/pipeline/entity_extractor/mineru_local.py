"""Compatibility import for the canonical document intelligence mineru_local module."""

import sys

from cpa_core.domains.document_intelligence.parsing import mineru_local as _implementation

sys.modules[__name__] = _implementation
