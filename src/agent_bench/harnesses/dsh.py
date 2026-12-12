"""DeepSeek Harness CLI adapter."""

from pathlib import Path

import yaml

from agent_bench.harnesses.base import (
    BuiltCommand,
    HarnessAdapter,
    HarnessRequest,
    ParsedHarnessOutput,
)
from agent_bench.harnesses.stream import parse_stream


class DshAdapter(HarnessAdapter):
    name = "dsh"
    binary = "dsh"

    def build_command(self, request: HarnessRequest) -> BuiltCommand:
        options = request.target.options
        extra_args = request.extra_args
        argv = [self.binary, "--profile", options.get("profile", "headless")]
        model = request.target.model
        provider = options.get("provider")
        temp_files = []
        if model or provider:
            patch = request.artifacts_dir.resolve() / "dsh_model_patch.yml"
            patch.parent.mkdir(parents=True, exist_ok=True)
            config = {}
            if model:
                config["model"] = model
            if provider:
                config["provider"] = provider
            with patch.open("w", encoding="utf-8") as stream:
                yaml.safe_dump(
                    [{"id": "agent-default-model", "config": config}], stream
                )
            argv.extend(["--patch", str(patch)])
            temp_files.append(patch)
        argv.extend(
            [
                "--json",
                "--permission-mode",
                options.get("permission_mode", "workspace-write"),
                "--approval-policy",
                options.get("approval_policy", "never"),
            ]
        )
        return BuiltCommand(
            [*argv, *extra_args, "-"], request.prompt, temp_files=temp_files
        )

    def parse_output(
        self, stdout_text: str, stderr_text: str, artifacts: dict[str, Path]
    ) -> ParsedHarnessOutput:
        return parse_stream(stdout_text)
