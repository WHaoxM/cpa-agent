"""Compatibility import for the canonical document intelligence yolo_layout_detector module."""

import sys

from cpa_core.domains.document_intelligence.parsing.layout import yolo_layout_detector as _implementation

sys.modules[__name__] = _implementation
