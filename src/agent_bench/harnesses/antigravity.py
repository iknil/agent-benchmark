"""Antigravity CLI adapter."""

from pathlib import Path

from agent_bench.harnesses.base import (
    BuiltCommand,
    HarnessAdapter,
    HarnessRequest,
    ParsedHarnessOutput,
)
from agent_bench.harnesses.stream import parse_stream


class AntigravityAdapter(HarnessAdapter):
    name = "antigravity"
    binary = "agy"

    def build_command(self, request: HarnessRequest) -> BuiltCommand:
        options = request.target.options
        argv = [
            self.binary,
            "-p",
            "--output-format",
            "stream-json",
            "--mode",
            options.get("mode", "auto"),
            "--disable-slash-commands",
        ]
        if request.target.model:
            argv.extend(["--model", request.target.model])
        if options.get("effort"):
            argv.extend(["--effort", options["effort"]])
        if options.get("sandbox"):
            argv.append("--sandbox")
        if options.get("dangerously_skip_permissions"):
            argv.append("--dangerously-skip-permissions")
        argv.extend(["--print-timeout", f"{request.timeout_seconds}s"])
        return BuiltCommand([*argv, *request.extra_args, request.prompt])

    def parse_output(
        self, stdout_text: str, stderr_text: str, artifacts: dict[str, Path]
    ) -> ParsedHarnessOutput:
        return parse_stream(stdout_text)
