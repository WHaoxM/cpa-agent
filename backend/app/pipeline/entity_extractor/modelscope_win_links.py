"""Compatibility import for the canonical document intelligence modelscope_win_links module."""

import sys

from cpa_core.domains.document_intelligence.parsing import modelscope_win_links as _implementation

sys.modules[__name__] = _implementation
