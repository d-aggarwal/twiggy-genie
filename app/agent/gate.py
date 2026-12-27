"""User-visible confirmation checks for order placement."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


_PLAIN_AFFIRMATIVES = frozenset({
    "yes",
    "y",
    "yeah",
    "yep",
    "haan",
    "han",
})


def is_plain_yes(message: str) -> bool:
    """Return whether *message* is exactly a supported affirmative response."""

    return message.strip().casefold() in _PLAIN_AFFIRMATIVES


@dataclass(frozen=True)
class GateDecision:
    """The result of checking whether an order tool call may proceed."""

    allowed: bool
    reason: str


def confirmation_gate(
    latest_user_message: str,
    saved_preview: Any,
    requested_confirmation_id: Any,
    *,
    structured_action: bool = False,
) -> GateDecision:
    """Check the user approval and the exact previously displayed confirmation.

    ``saved_preview`` is state created from a preview/confirmation event that was
    already emitted to the user. A tool result by itself is deliberately not a
    valid saved preview.
    """

    if not structured_action and not is_plain_yes(latest_user_message):
        return GateDecision(False, "A plain yes or haan is required to confirm the order.")
    if not isinstance(saved_preview, dict):
        return GateDecision(False, "No order preview was shown in an earlier turn.")

    saved_id = saved_preview.get("confirmation_id")
    if not saved_id:
        return GateDecision(False, "The saved preview has no confirmation ID.")
    if not isinstance(requested_confirmation_id, str) or requested_confirmation_id != saved_id:
        return GateDecision(False, "The requested confirmation ID does not match the displayed preview.")
    return GateDecision(True, "The displayed preview and confirmation match.")


# Explicit alias for callers that prefer a verb phrase.
check_confirmation_gate = confirmation_gate
