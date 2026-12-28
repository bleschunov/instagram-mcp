"""Safe JSON events with no arbitrary exception or request contents."""

import json
import logging
import sys
from typing import Literal


def event(
    name: Literal["started", "stopped", "refresh_failed", "operation_failed", "token_invalid"],
    *,
    account: str | None = None,
    action: str | None = None,
) -> None:
    """Emit only predefined events, never SDK request payloads."""
    payload: dict[str, str] = {"event": name}
    if account:
        payload["account"] = account
    if action:
        payload["action"] = action
    sys.stderr.write(json.dumps(payload) + "\n")


def configure_logging() -> None:
    """Suppress SDK diagnostics that may include token URLs."""
    logging.disable(logging.CRITICAL)
