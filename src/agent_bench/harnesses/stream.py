"""Shared parsing for stream-json CLI dialects."""

from typing import Any

from agent_bench.harnesses.base import ParsedHarnessOutput, json_events, token_usage

TOOL_TYPES = ("tool_use", "tool_call", "command_execution", "mcp_tool_call")


def _content(value: Any) -> tuple[str, int]:
    if isinstance(value, str):
        return value, 0
    if not isinstance(value, list):
        return "", 0
    texts = []
    tools = 0
    for block in value:
        if isinstance(block, dict):
            if block.get("type") in TOOL_TYPES:
                tools += 1
            elif isinstance(block.get("text"), str):
                texts.append(block["text"])
    return "\n".join(texts), tools


def parse_stream(stdout: str) -> ParsedHarnessOutput:
    parsed = ParsedHarnessOutput()
    assistant_text = ""
    final_text = ""
    for event in json_events(stdout):
        parsed.events_count += 1
        kind = event.get("type", event.get("event"))
        message = event.get("message")
        envelope = message if isinstance(message, dict) else event
        parsed.token_usage = token_usage(envelope.get("usage"), parsed.token_usage)
        parsed.token_usage = token_usage(event.get("usage"), parsed.token_usage)
        errored = kind in ("error", "turn.failed") or event.get("is_error") is True
        result = event.get("result")
        if errored:
            error = event.get("error") or message or result
            if isinstance(error, dict):
                error = error.get("message")
            parsed.error = (
                error if isinstance(error, str) else "Harness reported an error"
            )
        elif isinstance(result, str):
            final_text = result or final_text
        elif kind in ("result", "final"):
            text, _ = _content(envelope.get("content", envelope.get("text", message)))
            final_text = text or final_text
        elif (
            kind in ("assistant", "message", "assistant_message", "message.completed")
            or envelope.get("role") == "assistant"
        ) and envelope.get("role") in (None, "assistant"):
            text, tools = _content(
                envelope.get("content", envelope.get("text", message))
            )
            assistant_text = text or assistant_text
            parsed.tool_calls_count += tools
            calls = envelope.get("tool_calls")
            if isinstance(calls, list) and not tools:
                parsed.tool_calls_count += sum(isinstance(call, dict) for call in calls)
        elif kind in TOOL_TYPES:
            parsed.tool_calls_count += 1
    parsed.final_response = final_text or assistant_text or stdout
    return parsed
