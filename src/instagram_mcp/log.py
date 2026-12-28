"""Safe JSON events with no arbitrary exception or request contents."""

import json
import logging
import sys
from typing import Literal


def event(name: Literal["started", "stopped", "refresh_failed", "operation_failed"]) -> None:
    """Emit only predefined events, never SDK request payloads."""
    sys.stderr.write(json.dumps({"event": name}) + "\n")


def configure_logging() -> None:
    """Suppress SDK diagnostics that may include token URLs."""
    logging.disable(logging.CRITICAL)
