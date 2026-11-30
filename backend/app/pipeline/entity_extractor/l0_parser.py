"""Compatibility import for the canonical document intelligence l0_parser module."""

import sys

from cpa_core.domains.document_intelligence.parsing import l0_parser as _implementation

sys.modules[__name__] = _implementation
