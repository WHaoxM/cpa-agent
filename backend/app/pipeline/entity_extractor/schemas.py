"""Compatibility import for the canonical document intelligence schemas module."""

import sys

from cpa_core.domains.document_intelligence.extraction import schemas as _implementation

sys.modules[__name__] = _implementation
