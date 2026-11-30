"""Compatibility import for the canonical document intelligence schema_loader module."""

import sys

from cpa_core.domains.document_intelligence import schema_loader as _implementation

sys.modules[__name__] = _implementation
