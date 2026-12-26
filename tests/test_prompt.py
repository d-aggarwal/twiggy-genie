"""Focused tests for the Twiggy Genie system prompt."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.prompt import build_system_prompt


def test_prompt_includes_profile_and_cart_context_without_auth_secrets() -> None:
    prompt = build_system_prompt(
        {
            "diet": "veg",
            "allergens": ["peanut"],
            "city": "Bengaluru",
            "budget": 400,
            "delivery_address": "1 Test Street",
            "bearer_token": "do-not-include",
        },
        {
            "cart_id": "C1",
            "lines": [{"dish_name": "Paneer Chilli", "quantity": 1}],
            "subtotal": 320,
            "api_key": "do-not-include",
        },
    )

    assert '"diet": "veg"' in prompt
    assert '"allergens": ["peanut"]' in prompt
    assert '"city": "Bengaluru"' in prompt
    assert '"budget": 400' in prompt
    assert "Paneer Chilli" in prompt
    assert "do-not-include" not in prompt
    assert "1 Test Street" not in prompt


def test_prompt_contains_clear_and_ambiguous_request_policies() -> None:
    prompt = build_system_prompt()

    assert "ACT when there is enough information" in prompt
    assert "ASK when an essential choice is ambiguous" in prompt
    assert "Ask exactly ONE concise, relevant question" in prompt
    assert "Find vegetarian paneer dishes under ₹400 in Bengaluru" in prompt
    assert "Order something for dinner" in prompt
    assert "Would you prefer North Indian or South Indian food?" in prompt
