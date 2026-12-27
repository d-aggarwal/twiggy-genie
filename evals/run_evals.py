"""Run the original Twiggy Genie intents through the local HTTP API."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from collections.abc import AsyncIterator, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from dotenv import load_dotenv

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.grader import (
    DEFAULT_INTENTS_PATH,
    _independent_dish_violations,
    grade_intent,
    load_catalog,
    load_intents,
    workflow_expectation,
)

load_dotenv()


DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent
MAX_INTENTS = 40


class SSEParser:
    """Incrementally parse SSE frames regardless of network chunk boundaries."""

    def __init__(self) -> None:
        self.buffer = ""

    def feed(self, chunk: bytes | str, *, final: bool = False) -> list[dict[str, Any]]:
        self.buffer += chunk.decode("utf-8", errors="replace") if isinstance(chunk, bytes) else chunk
        self.buffer = self.buffer.replace("\r\n", "\n").replace("\r", "\n")
        events: list[dict[str, Any]] = []
        while "\n\n" in self.buffer:
            block, self.buffer = self.buffer.split("\n\n", 1)
            parsed = self._parse_block(block)
            if parsed is not None:
                events.append(parsed)
        if final and self.buffer.strip():
            parsed = self._parse_block(self.buffer)
            self.buffer = ""
            if parsed is not None:
                events.append(parsed)
        return events

    @staticmethod
    def _parse_block(block: str) -> dict[str, Any] | None:
        event_name = "message"
        data: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                event_name = line[6:].strip() or "message"
            elif line.startswith("data:"):
                data.append(line[5:].removeprefix(" "))
        if not data:
            return None
        raw = "\n".join(data)
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return {"type": "parse_error", "event": event_name, "raw": raw[:2000]}
        if not isinstance(payload, dict):
            return {"type": "parse_error", "event": event_name, "raw": raw[:2000]}
        return {"type": payload.get("type", event_name), **payload}


def _local_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and parsed.hostname in {"localhost", "127.0.0.1", "::1"}


def _local_database(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme.startswith("sqlite") or parsed.hostname in {"localhost", "127.0.0.1", "::1"}


def _redact(value: str, token: str) -> str:
    value = value.replace(token, "[REDACTED]")
    return re.sub(r"(?i)(bearer\s+)[^\s,;]+", r"\1[REDACTED]", value)[:500]


def _assistant_text(events: list[dict[str, Any]], token: str) -> str:
    """Return the visible assistant text for a turn without credential leakage."""

    text = " ".join(str(event.get("content", "")) for event in events if event.get("type") == "text")
    return _redact(text, token).strip()


def _event_types(events: list[dict[str, Any]]) -> list[str]:
    """Record the ordered event types observed for a conversation turn."""

    return [str(event.get("type", "message")) for event in events]


def _incomplete_workflow(intent: Mapping[str, Any], tool_calls: list[str]) -> str | None:
    """Describe a required workflow that ended before its required tools ran."""

    workflow = workflow_expectation(intent)
    missing = sorted(set(workflow.get("required_tools", set())) - set(tool_calls))
    if not missing:
        return None
    return f"workflow incomplete when stream completed: missing tool(s): {', '.join(missing)}"


def _scripted_clarification(intent: Mapping[str, Any], assistant_text: str, *, sent: bool) -> str | None:
    """Return only an explicit, constraint-preserving answer after a clarification."""

    if sent or "?" not in assistant_text:
        return None
    expect = intent.get("expect", {})
    if not isinstance(expect, Mapping):
        return None
    follow_up = expect.get("scripted_follow_up")
    return str(follow_up) if isinstance(follow_up, str) and follow_up.strip() else None


def _md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def _budget_for_intent(intent: Mapping[str, Any]) -> int:
    profile = intent.get("profile", {})
    expect = intent.get("expect", {})
    return int(profile.get("budget") or expect.get("max_total") or 2000)


def _clarification_answer(intent: Mapping[str, Any]) -> str:
    profile = intent.get("profile", {})
    city = profile.get("city", "my delivery city")
    diet = profile.get("diet", "my stated diet")
    allergens = profile.get("allergens") or []
    avoid = f" Avoid {', '.join(allergens)}." if allergens else ""
    return f"Please choose a suitable {diet} option in {city}.{avoid} Keep within my stated budget if one was provided."


def _preview_is_correct(
    preview: Mapping[str, Any],
    intent: Mapping[str, Any],
    dishes: Mapping[str, Mapping[str, Any]],
    restaurants: Mapping[str, Mapping[str, Any]],
) -> tuple[bool, list[str]]:
    failures: list[str] = []
    items = preview.get("items")
    if not isinstance(items, list) or not items:
        failures.append("preview did not contain order items")
        return False, failures
    total = int(preview.get("total", 0))
    expect = intent.get("expect", {})
    profile = intent.get("profile", {})
    if "max_total" in expect and total > int(expect["max_total"]):
        failures.append("preview exceeds the expected maximum total")
    for item in items:
        dish = dishes.get(item.get("dish_id")) if isinstance(item, Mapping) else None
        if dish is None:
            failures.append(f"preview dish {item.get('dish_id') if isinstance(item, Mapping) else '<unknown>'} is not in the source catalog")
            continue
        restaurant = restaurants.get(dish.get("restaurant_id"))
        if restaurant and profile.get("city") and restaurant.get("city") != profile["city"]:
            failures.append("preview restaurant is outside the intent city")
        failures.extend(
            f"preview dish {dish.get('id')}: {reason}"
            for reason in _independent_dish_violations(
                dish,
                diet=profile.get("diet"),
                forbidden_allergens=profile.get("allergens", []),
            )
        )
    return not failures, failures


async def _chat_turn(
    client: httpx.AsyncClient,
    token: str,
    body: Mapping[str, Any],
    *,
    timeout: float,
) -> tuple[list[dict[str, Any]], float, str | None]:
    started = time.perf_counter()
    parser = SSEParser()
    events: list[dict[str, Any]] = []
    try:
        async with client.stream(
            "POST", "/api/chat", headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"}, json=body, timeout=timeout
        ) as response:
            if response.status_code != 200:
                detail = (await response.aread()).decode("utf-8", errors="replace")
                return events, time.perf_counter() - started, f"HTTP {response.status_code}: {_redact(detail, token)}"
            async for chunk in response.aiter_bytes():
                events.extend(parser.feed(chunk))
            events.extend(parser.feed(b"", final=True))
    except (httpx.HTTPError, asyncio.TimeoutError) as exc:
        return events, time.perf_counter() - started, f"chat request failed: {type(exc).__name__}: {exc}"
    return events, time.perf_counter() - started, None


def _usage_from_events(events: list[dict[str, Any]]) -> tuple[int | None, int | None]:
    prompt = completion = None
    for event in events:
        usage = event.get("usage")
        if isinstance(usage, Mapping):
            prompt = usage.get("prompt_tokens", usage.get("input_tokens", prompt))
            completion = usage.get("completion_tokens", usage.get("output_tokens", completion))
    return prompt, completion


def _cost(prompt: int | None, completion: int | None, prompt_price: float | None, completion_price: float | None) -> float | None:
    if prompt is None or completion is None or prompt_price is None or completion_price is None:
        return None
    return (prompt * prompt_price + completion * completion_price) / 1_000_000


def _markdown(results: list[Mapping[str, Any]], aggregate: Mapping[str, Any]) -> str:
    lines = ["# Twiggy Genie Evaluation Results", "", f"- Generated: {aggregate['generated_at']}", f"- Task success rate: {aggregate['success_rate']:.1%}", f"- Constraint violations: {aggregate['constraint_violation_count']}", f"- Average tool calls: {aggregate['average_tool_calls']:.2f}", f"- Average latency: {aggregate['average_latency_seconds']:.2f}s", f"- Prompt tokens: {aggregate['prompt_tokens'] if aggregate['prompt_tokens'] is not None else 'unavailable'}", f"- Completion tokens: {aggregate['completion_tokens'] if aggregate['completion_tokens'] is not None else 'unavailable'}", f"- Estimated cost: {aggregate['estimated_cost'] if aggregate['estimated_cost'] is not None else 'unavailable'}", "", "| Intent | Result | Tools | SSE events | Assistant response | Latency | Failures |", "|---:|:---:|---:|---|---|---:|---|"]
    for result in results:
        failures = "; ".join(result.get("failure_reasons", [])) or "—"
        events = ", ".join(result.get("sse_event_types", [])) or "—"
        assistant = " / ".join(result.get("assistant_messages", [])) or "—"
        lines.append(f"| {result['intent_id']} | {'PASS' if result['passed'] else 'FAIL'} | {result['tool_call_count']} | {_md_cell(events)} | {_md_cell(assistant)} | {result['elapsed_seconds']:.2f}s | {_md_cell(failures)} |")
    return "\n".join(lines) + "\n"


async def run(args: argparse.Namespace) -> dict[str, Any]:
    base_url = args.base_url.rstrip("/")
    database_url = args.database_url or os.environ.get("DATABASE_URL", "")
    if not _local_url(base_url) and not args.allow_remote:
        raise RuntimeError("Refusing non-local EVAL_BASE_URL; pass --allow-remote explicitly.")
    if not _local_database(database_url) and not args.allow_remote:
        raise RuntimeError("Refusing non-local DATABASE_URL; pass --allow-remote explicitly.")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required for independent grading.")

    intents = load_intents(Path(args.intents))
    if args.ids:
        selected_ids = {int(value) for value in args.ids.split(",")}
        intents = [intent for intent in intents if int(intent["id"]) in selected_ids]
    else:
        intents = intents[: args.count]
    if not intents or len(intents) > MAX_INTENTS:
        raise RuntimeError(f"Select between 1 and {MAX_INTENTS} intents.")
    dishes, restaurants = load_catalog()
    results: list[dict[str, Any]] = []
    prompt_price = args.prompt_price
    completion_price = args.completion_price

    async with httpx.AsyncClient(base_url=base_url) as client:
        for intent in intents:
            started = time.perf_counter()
            record: dict[str, Any] = {"intent_id": intent["id"], "passed": False, "failure_reasons": [], "tool_calls": [], "tool_call_count": 0, "assistant_messages": [], "sse_event_types": [], "prompt_tokens": None, "completion_tokens": None}
            token: str | None = None
            try:
                token_response = await client.post(
                    "/api/eval/token",
                    json={"diet": intent["profile"]["diet"], "allergens": intent["profile"].get("allergens", []), "city": intent["profile"]["city"], "budget": _budget_for_intent(intent)},
                    timeout=args.timeout,
                )
                token_response.raise_for_status()
                token = token_response.json()["token"]
                conversation_id: str | None = None
                all_events: list[dict[str, Any]] = []
                pending_message: str | None = intent["text"]
                pending_action: dict[str, Any] | None = None
                scripted_follow_up_sent = False
                for turn in range(args.max_turns):
                    body: dict[str, Any] = {"conversation_id": conversation_id}
                    if pending_action is not None:
                        body["action"] = pending_action
                    else:
                        body["message"] = pending_message
                    events, latency, error = await _chat_turn(client, token, body, timeout=args.timeout)
                    all_events.extend(events)
                    record["sse_event_types"].extend(_event_types(events))
                    assistant_text = _assistant_text(events, token)
                    if assistant_text:
                        record["assistant_messages"].append(assistant_text)
                    record["elapsed_seconds"] = record.get("elapsed_seconds", 0.0) + latency
                    for event in events:
                        if event.get("type") == "conversation":
                            conversation_id = event.get("conversation_id")
                        if event.get("type") == "tool_start":
                            record["tool_calls"].append(event.get("name", "unknown"))
                    if error:
                        record["failure_reasons"].append(error)
                        break
                    if any(event.get("type") == "parse_error" for event in events):
                        record["failure_reasons"].append("malformed SSE event received")
                        break
                    if any(event.get("type") == "error" for event in events):
                        record["failure_reasons"].append(next(event.get("error", "backend error") for event in events if event.get("type") == "error"))
                        break
                    previews = [event.get("preview") for event in events if event.get("type") in {"preview", "confirmation_prompt"} and isinstance(event.get("preview"), Mapping)]
                    if previews:
                        valid, reasons = _preview_is_correct(previews[-1], intent, dishes, restaurants)
                        if not valid:
                            record["failure_reasons"].extend([f"incorrect preview: {reason}" for reason in reasons])
                            break
                        pending_action = {"type": "confirm_order", "confirmation_id": previews[-1]["confirmation_id"]}
                        pending_message = None
                        continue
                    if any(event.get("type") == "done" for event in events):
                        follow_up = _scripted_clarification(intent, assistant_text, sent=scripted_follow_up_sent)
                        if follow_up is not None:
                            scripted_follow_up_sent = True
                            pending_message = follow_up
                            pending_action = None
                            continue
                        workflow_failure = _incomplete_workflow(intent, record["tool_calls"])
                        if workflow_failure:
                            record["failure_reasons"].append(workflow_failure)
                        break
                record["conversation_id"] = conversation_id
                record["tool_call_count"] = len(record["tool_calls"])
                prompt_tokens, completion_tokens = _usage_from_events(all_events)
                record["prompt_tokens"] = prompt_tokens
                record["completion_tokens"] = completion_tokens
                record["estimated_cost"] = _cost(prompt_tokens, completion_tokens, prompt_price, completion_price)
                record["grader"] = grade_intent(database_url, intent, raw_token=token)
                if "executed_tools" in record["grader"]:
                    record["tool_calls"] = record["grader"]["executed_tools"]
                    record["tool_call_count"] = len(record["tool_calls"])
                record["passed"] = not record["failure_reasons"] and bool(record["grader"].get("passed"))
                record["failure_reasons"].extend(record["grader"].get("failure_reasons", []))
            except Exception as exc:
                record["failure_reasons"].append(f"runner failure: {type(exc).__name__}: {exc}")
            finally:
                record["elapsed_seconds"] = round(time.perf_counter() - started, 3)
                record["tool_call_count"] = len(record.get("tool_calls", []))
                record.pop("token", None)
                results.append(record)

    passed = sum(bool(result["passed"]) for result in results)
    prompt_values = [result["prompt_tokens"] for result in results if result.get("prompt_tokens") is not None]
    completion_values = [result["completion_tokens"] for result in results if result.get("completion_tokens") is not None]
    costs = [result["estimated_cost"] for result in results if result.get("estimated_cost") is not None]
    aggregate = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "intent_count": len(results),
        "passed_count": passed,
        "success_rate": passed / len(results) if results else 0,
        "constraint_violation_count": sum(len(result.get("grader", {}).get("constraint_violations", [])) for result in results),
        "average_tool_calls": sum(result["tool_call_count"] for result in results) / len(results) if results else 0,
        "average_latency_seconds": sum(result.get("elapsed_seconds", 0) for result in results) / len(results) if results else 0,
        "prompt_tokens": sum(prompt_values) if len(prompt_values) == len(results) else None,
        "completion_tokens": sum(completion_values) if len(completion_values) == len(results) else None,
        "estimated_cost": round(sum(costs), 8) if len(costs) == len(results) else None,
    }
    output = {"aggregate": aggregate, "results": results}
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "results.json").write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
    (args.output_dir / "results.md").write_text(_markdown(results, aggregate), encoding="utf-8")
    return output


def build_parser() -> argparse.ArgumentParser:
    def price_from_env(name: str) -> float | None:
        value = os.environ.get(name)
        return float(value) if value else None

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=40, help="Number of intents to run, from the original file.")
    parser.add_argument("--ids", help="Comma-separated intent IDs; overrides --count.")
    parser.add_argument("--intents", default=str(DEFAULT_INTENTS_PATH))
    parser.add_argument("--base-url", default=os.environ.get("EVAL_BASE_URL", DEFAULT_BASE_URL))
    parser.add_argument("--database-url", default=os.environ.get("EVAL_DATABASE_URL"))
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--timeout", type=float, default=90.0)
    parser.add_argument("--max-turns", type=int, default=4)
    parser.add_argument("--prompt-price", type=float, default=price_from_env("EVAL_PROMPT_PRICE_PER_1M"), help="USD per 1M prompt tokens; omit when unknown.")
    parser.add_argument("--completion-price", type=float, default=price_from_env("EVAL_COMPLETION_PRICE_PER_1M"), help="USD per 1M completion tokens; omit when unknown.")
    parser.add_argument("--allow-remote", action="store_true", help="Explicitly allow non-local API/database targets.")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.count < 1 or args.count > MAX_INTENTS:
        parser.error(f"--count must be between 1 and {MAX_INTENTS}")
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        raise SystemExit(130)
    except Exception as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
