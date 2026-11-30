"""Compatibility import for the canonical document intelligence l0_full_parser module."""

import sys
from pathlib import Path

from cpa_core.domains.document_intelligence.parsing import l0_full_parser as _implementation

# Preserve the deployment-relative model path for existing backend callers.
_implementation._YOLO_MODEL_PATH = (
    Path(__file__).resolve().parents[4] / "models" / "yolo" / "SmartResume" / "yolov10" / "best.onnx"
)

sys.modules[__name__] = _implementation
