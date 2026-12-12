"""Codex CLI adapter."""

from pathlib import Path

from agent_bench.harnesses.base import (
    BuiltCommand,
    HarnessAdapter,
    HarnessRequest,
    ParsedHarnessOutput,
    json_events,
    token_usage,
)

TOOL_ITEMS = {
    "command_execution",
    "command",
    "mcp_tool_call",
    "tool_call",
    "tool",
    "file_change",
    "web_search",
}


class CodexAdapter(HarnessAdapter):
    name = "codex"
    binary = "codex"

    def build_command(self, request: HarnessRequest) -> BuiltCommand:
        message = request.artifacts_dir.resolve() / "last_message.txt"
        argv = [
            self.binary,
            "exec",
            "--json",
            "-C",
            str(request.workspace_dir.resolve()),
            "-o",
            str(message),
            "--ephemeral",
            "--skip-git-repo-check",
            "-s",
            request.target.options.get("sandbox", "workspace-write"),
        ]
        if request.target.model:
            argv.extend(["-m", request.target.model])
        return BuiltCommand([*argv, *request.extra_args, "-"], request.prompt)

    def run(self, request: HarnessRequest):
        (request.artifacts_dir / "last_message.txt").unlink(missing_ok=True)
        return super().run(request)

    def parse_output(
        self, stdout_text: str, stderr_text: str, artifacts: dict[str, Path]
    ) -> ParsedHarnessOutput:
        parsed = ParsedHarnessOutput()
        for event in json_events(stdout_text):
            parsed.events_count += 1
            kind = event.get("type")
            parsed.token_usage = token_usage(event.get("usage"), parsed.token_usage)
            item = event.get("item")
            if kind == "item.completed" and isinstance(item, dict):
                item_type = item.get("type")
                if isinstance(item_type, str) and item_type in TOOL_ITEMS:
                    parsed.tool_calls_count += 1
                if item_type == "agent_message" and isinstance(item.get("text"), str):
                    parsed.final_response = item["text"]
            if kind in ("error", "turn.failed"):
                error = event.get("error", event.get("message"))
                if isinstance(error, dict):
                    error = error.get("message")
                if isinstance(error, str):
                    parsed.error = error
        path = artifacts.get("last_message")
        if path and path.is_file():
            final_message = path.read_text(encoding="utf-8", errors="replace").strip()
            if final_message:
                parsed.final_response = final_message
        parsed.final_response = parsed.final_response or stdout_text
        return parsed
