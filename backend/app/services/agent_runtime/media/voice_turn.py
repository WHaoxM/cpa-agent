"""Compatibility import for the host voice record service."""

import sys

from ... import voice_turns as _implementation

sys.modules[__name__] = _implementation
