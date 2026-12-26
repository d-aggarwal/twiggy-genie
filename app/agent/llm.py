"""Make one OpenAI-compatible LLM call that requests a restaurant search tool."""

from __future__ import annotations

import time
from typing import Any

from app.config import get_settings


TOOL_DEFINITION: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_restaurants",
        "description": "Find restaurants matching a city, price limit, and spice level.",
        "parameters": {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "City to search in."},
                "max_price": {
                    "type": "number",
                    "description": "Maximum dish price in INR.",
                },
                "spice_level": {
                    "type": "string",
                    "enum": ["mild", "medium", "spicy"],
                    "description": "Requested spice level.",
                },
            },
            "required": ["city", "max_price", "spice_level"],
            "additionalProperties": False,
        },
    },
}

MAX_RETRIES = 3


def _create_client() -> Any:
    """Create an OpenAI-compatible client from the application settings."""

    try:
        from openai import OpenAI
    except ImportError as exc:
        raise RuntimeError(
            "The OpenAI Python SDK is required for this demo. Install it with "
            "'pip install openai' before running python -m app.agent.llm."
        ) from exc

    settings = get_settings()
    return OpenAI(
        api_key=settings.llm_api_key.get_secret_value(),
        base_url=settings.llm_base_url,
    )


def main() -> None:
    """Request one tool call and print the model response metadata."""

    settings = get_settings()
    client = _create_client()
    started = time.perf_counter()

    for attempt in range(MAX_RETRIES + 1):
        try:
            response = client.chat.completions.create(
                model=settings.llm_model,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a food ordering assistant. When the user asks to "
                            "find restaurants or food, use the search_restaurants tool."
                        ),
                    },
                    {
                        "role": "user",
                        "content": "Find spicy food in Bengaluru under ₹500",
                    },
                ],
                tools=[TOOL_DEFINITION],
                tool_choice="auto",
            )
            break
        except Exception as exc:
            rate_limit_error = type(exc).__name__ == "RateLimitError" or (
                getattr(exc, "status_code", None) == 429
            )
            if not rate_limit_error or attempt == MAX_RETRIES:
                raise
            time.sleep(2**attempt)

    elapsed = time.perf_counter() - started
    tool_calls = response.choices[0].message.tool_calls or []
    if tool_calls:
        tool_call = tool_calls[0]
        print(f"tool call name: {tool_call.function.name}")
        print(f"JSON arguments: {tool_call.function.arguments}")
    else:
        print("tool call name: <none>")
        print("JSON arguments: <none>")

    usage = response.usage
    print(f"prompt tokens: {getattr(usage, 'prompt_tokens', 0)}")
    print(f"completion tokens: {getattr(usage, 'completion_tokens', 0)}")
    print(f"elapsed time: {elapsed:.3f}s")


if __name__ == "__main__":
    main()
