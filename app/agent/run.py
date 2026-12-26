"""Command-line entry point for exercising the deployed Twiggy agent."""

from __future__ import annotations

import asyncio
import os

from app.agent.loop import run_agent


MCP_ENDPOINT = "https://twiggy-genie-kq98.onrender.com/mcp"
USER_MESSAGE = (
    "Find a vegetarian spicy dish in Bengaluru under INR 500, "
    "add one suitable dish to my cart, and preview the order. "
    "Do not call place_order."
)


async def main() -> None:
    token = os.environ.get("TWIGGY_MCP_TOKEN")
    if not token:
        raise SystemExit(
            "Missing TWIGGY_MCP_TOKEN. Set it to a fresh eval bearer token "
            "before running this command."
        )

    async for event in run_agent(
        user_message=USER_MESSAGE,
        conversation_history=[],
        bearer_token=token,
        mcp_endpoint=MCP_ENDPOINT,
    ):
        print(event)


if __name__ == "__main__":
    asyncio.run(main())
